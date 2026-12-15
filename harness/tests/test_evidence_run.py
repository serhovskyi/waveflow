"""The fixtures are synthetic recordings of an invented shop app, shaped line for line like real
pytest, vitest, alembic and git output, escapes and reporter glyphs included.
"""

import os
import re
import subprocess
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from harness_support import BIN, GIT_ENV_OVERRIDES, SUBPROCESS_HANG_BUDGET_SECONDS, git_init

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "evidence_run"
ANSI = re.compile(r"\x1b\[[0-9;]*m")
NOTE = re.compile(
    r"^\[evidence-run\] dropped (?P<dropped>\d+) of (?P<total>\d+) output lines as runner "
    r"noise; full output: (?P<raw>\S+)$"
)
STAMP = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z"
RAN = re.compile(rf"^\[evidence-run\] ran (?P<start>{STAMP}) to (?P<end>{STAMP})$")
PYTEST_ARGV = ("compose", "exec", "-T", "backend", "pytest", "--no-cov", "-q", "-m", "pg")
VITEST_ARGV = ("compose", "exec", "-T", "frontend", "npx", "vitest", "run", "--project", "dom")
ALEMBIC_ARGV = ("compose", "exec", "-T", "backend", "alembic")
FILTER_FAILED = b"[evidence-run] the filter failed; the output above is whole\n"

EVIDENCE_RUN = BIN / "evidence-run"
SUITE_SUMMARY = BIN / "suite-summary"


def _out_of_order(needles: list[str], haystack: list[str]) -> list[str]:
    misplaced: list[str] = []
    position = 0
    for needle in needles:
        try:
            position = haystack.index(needle, position) + 1
        except ValueError:
            misplaced.append(needle)
    return misplaced


def _env_with(
    path_prefix: Path | None, expect: str | None = None, fixed: str | None = None
) -> dict[str, str] | None:
    if path_prefix is None and expect is None and fixed is None:
        return None
    env = {
        k: v for k, v in os.environ.items() if k not in ("EVIDENCE_EXPECT", "EVIDENCE_EXPECT_FIXED")
    }
    if path_prefix is not None:
        env["PATH"] = f"{path_prefix}:{env['PATH']}"
    if expect is not None:
        env["EVIDENCE_EXPECT"] = expect
    if fixed is not None:
        env["EVIDENCE_EXPECT_FIXED"] = fixed
    return env


class Recording:
    def __init__(
        self,
        tmp_path: Path,
        fixture: str,
        program: str,
        *args: str,
        exit_code: int = 0,
        path_prefix: Path | None = None,
        script: Path = EVIDENCE_RUN,
        expect: str | None = None,
        fixed: str | None = None,
    ) -> None:
        self.fixture = (FIXTURES / fixture).read_bytes()
        self.stand_in = tmp_path / "bin" / program
        self.stand_in.parent.mkdir(exist_ok=True)
        self.stand_in.write_text(f'#!/bin/sh\ncat "{FIXTURES / fixture}"\nexit {exit_code}\n')
        self.stand_in.chmod(0o755)
        self.args = args
        self.evidence = tmp_path / "evidence.txt"
        self.result = subprocess.run(
            ["bash", str(script), str(self.evidence), str(self.stand_in), *args],
            capture_output=True,
            timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
            env=_env_with(path_prefix, expect, fixed),
            check=False,
        )
        exists = self.evidence.exists()
        self.lines = self.evidence.read_text(encoding="utf-8").splitlines() if exists else []

    @property
    def body(self) -> list[str]:
        return [line for line in self.lines[1:-1] if not NOTE.match(line) and not RAN.match(line)]

    @property
    def recorded(self) -> bytes:
        after_command_line = self.evidence.read_bytes().split(b"\n", 1)[1]
        return after_command_line.rsplit(b"[evidence-run] ran ", 1)[0]

    @property
    def notes(self) -> list[re.Match[str]]:
        return [match for line in self.lines if (match := NOTE.match(line))]

    @property
    def fixture_lines(self) -> list[str]:
        return ANSI.sub("", self.fixture.decode("utf-8")).splitlines()

    def lost(self, expected: list[str]) -> list[str]:
        return list((Counter(expected) - Counter(self.body)).elements())

    def reordered(self) -> list[str]:
        return _out_of_order(self.body, self.fixture_lines)

    def leaked(self, *markers: str) -> list[str]:
        return [line for line in self.body if any(marker in line for marker in markers)]


def _pytest_red(tmp_path: Path) -> Recording:
    return Recording(
        tmp_path,
        "pytest-migration-red.txt",
        "docker",
        *PYTEST_ARGV,
        "tests/migrations/test_order_totals_migration.py",
        exit_code=1,
    )


def _vitest_red(tmp_path: Path) -> Recording:
    return Recording(
        tmp_path,
        "vitest-dump-red.txt",
        "docker",
        *VITEST_ARGV,
        exit_code=1,
    )


def test_the_runner_exit_code_command_line_and_exit_line_frame_the_evidence(tmp_path):
    run = _pytest_red(tmp_path)

    assert run.result.returncode == 1
    assert run.lines[0] == " ".join([str(run.stand_in), *run.args]) + " "
    assert run.lines[-1] == "EXIT=1"


def test_a_pytest_red_keeps_assertions_failed_lines_summary_and_the_test_frame(tmp_path):
    run = _pytest_red(tmp_path)
    expected = [
        line
        for line in run.fixture_lines
        if line.startswith(("E ", "FAILED ", ">       run_alembic"))
        or re.match(r"^=+ .+ =+$|^_{3,} test_\w+ _{3,}$|^tests/migrations/\S+:\d+: ", line)
    ]

    lost, reordered = run.lost(expected), run.reordered()
    assert not lost, f"{len(lost)} lines lost"
    assert not reordered, f"{len(reordered)} lines out of the fixture's order"


def test_a_short_traceback_under_a_long_test_name_loses_nothing(tmp_path):
    run = Recording(tmp_path, "pytest-long-name-red.txt", "docker", *PYTEST_ARGV, exit_code=1)

    lost = run.lost(run.fixture_lines)
    assert not lost, f"{len(lost)} lines lost"


def test_a_long_traceback_keeps_the_raising_line_before_its_assertion(tmp_path):
    run = Recording(tmp_path, "pytest-long-tb-red.txt", "docker", *PYTEST_ARGV, exit_code=1)
    expected = [
        ">       assert value == 7",
        "E       assert 6 == 7",
        "tests/test_orders_scratch.py:10: AssertionError",
    ]

    lost, reordered = run.lost(expected), run.reordered()
    assert not lost, f"{len(lost)} lines lost"
    assert not reordered, f"{len(reordered)} lines out of the fixture's order"
    assert run.leaked("value = _doubled(3)") == []


def test_the_warnings_summary_stays_whole(tmp_path):
    run = Recording(tmp_path, "pytest-long-tb-red.txt", "docker", *PYTEST_ARGV, exit_code=1)
    lines = run.fixture_lines
    start = next(i for i, line in enumerate(lines) if "warnings summary" in line)
    end = next(i for i, line in enumerate(lines) if "short test summary" in line)

    lost = run.lost([line for line in lines[start:end] if line])
    assert not lost, f"{len(lost)} lines lost"


def test_a_pytest_red_drops_captured_sections_alembic_logging_and_library_frames(tmp_path):
    run = _pytest_red(tmp_path)

    leaked = run.leaked("Captured", "INFO", "site-packages", "<frozen", "self = ", "_ _ _")
    assert not leaked, f"{len(leaked)} noise lines kept"
    assert len(run.body) < len(run.fixture_lines) // 10


def test_the_drop_note_counts_what_the_evidence_lacks_and_names_the_raw_log(tmp_path):
    run = _pytest_red(tmp_path)
    raw_log = tmp_path / "evidence.txt.raw.log"

    [note] = run.notes
    assert int(note["total"]) == len(run.fixture_lines)
    assert int(note["dropped"]) == len(run.fixture_lines) - len(run.body)
    assert note["raw"] == raw_log.name
    assert run.fixture in raw_log.read_bytes()


def test_a_vitest_red_keeps_results_failures_and_the_summary(tmp_path):
    run = _vitest_red(tmp_path)
    expected = [
        line
        for line in run.fixture_lines
        if re.match(r"^\s*(?:[✓\u00d7\u276f] |FAIL |Test Files |Tests |AssertionError)", line)
    ]

    assert run.result.returncode == 1
    lost, reordered = run.lost(expected), run.reordered()
    assert not lost, f"{len(lost)} lines lost"
    assert not reordered, f"{len(reordered)} lines out of the fixture's order"


def test_a_vitest_red_drops_its_stderr_dumps_and_every_escape(tmp_path):
    run = _vitest_red(tmp_path)

    leaked = run.leaked("stderr |", "ECONNREFUSED", "DOMException", "<VTUROOT>", "\x1b")
    assert not leaked, f"{len(leaked)} noise lines kept"


def test_a_vitest_stdout_dump_is_what_the_test_printed_and_stays(tmp_path):
    run = Recording(tmp_path, "vitest-stdout-green.txt", "docker", *VITEST_ARGV)
    printed = [line for line in run.fixture_lines if "old=" in line]

    assert len(printed) == 5
    lost = run.lost(printed)
    assert not lost, f"{len(lost)} lines lost"


def test_a_git_diff_reaches_the_evidence_byte_for_byte_without_a_note(tmp_path):
    run = Recording(tmp_path, "git-diff-trim.txt", "git", "diff", "HEAD~1", "HEAD")

    assert run.recorded == run.fixture
    assert run.notes == []


def test_the_argv_not_the_content_classifies_a_block_as_runner_output(tmp_path):
    run = Recording(tmp_path, "git-diff-trim.txt", "pytest")

    assert len(run.notes) == 1


def test_alembic_current_drops_its_preamble_and_keeps_its_answer(tmp_path):
    run = Recording(tmp_path, "alembic-current.txt", "docker", *ALEMBIC_ARGV, "current")

    assert run.body == ["012"]
    [note] = run.notes
    assert int(note["dropped"]) == 2


def test_alembic_upgrade_keeps_every_running_upgrade_line(tmp_path):
    run = Recording(tmp_path, "alembic-upgrade.txt", "docker", *ALEMBIC_ARGV, "upgrade", "head")

    assert run.body == run.fixture_lines[2:]
    assert run.leaked("Context impl", "Will assume") == []


def test_a_filter_that_fails_leaves_the_whole_output_and_the_runner_exit_code(tmp_path):
    shadow = tmp_path / "shadow"
    shadow.mkdir()
    broken_python = shadow / "python3"
    broken_python.write_text("#!/bin/sh\nexit 1\n")
    broken_python.chmod(0o755)
    run = Recording(
        tmp_path,
        "pytest-migration-red.txt",
        "docker",
        *PYTEST_ARGV,
        exit_code=1,
        path_prefix=shadow,
    )

    after_command_line = run.evidence.read_bytes().split(b"\n", 1)[1]
    undated = b"[evidence-run] ran unreadable to unreadable\n"
    assert after_command_line == run.fixture + FILTER_FAILED + undated + b"EXIT=1\n"
    assert run.result.returncode == 1


def _expect_lines(run: Recording) -> list[str]:
    return [line for line in run.lines if line.startswith("EXPECT=")]


def test_a_red_for_the_expected_reason_names_its_first_matching_line_before_the_exit(tmp_path):
    run = Recording(
        tmp_path,
        "pytest-migration-red.txt",
        "docker",
        *PYTEST_ARGV,
        exit_code=1,
        expect="CommandError: Can't locate revision",
    )

    assert run.lines[-2:] == [
        "EXPECT=hit CommandError: Can't locate revision :: "
        "E           alembic.util.exc.CommandError: Can't locate revision identified by '013'",
        "EXIT=1",
    ]
    assert run.result.returncode == 1


def test_a_red_for_another_reason_reads_miss_in_the_record_and_exits_99(tmp_path):
    run = Recording(
        tmp_path,
        "pytest-migration-red.txt",
        "docker",
        *PYTEST_ARGV,
        exit_code=1,
        expect="IntegrityError.*ck_orders_total_positive",
    )

    assert _expect_lines(run) == ["EXPECT=miss IntegrityError.*ck_orders_total_positive"]
    assert run.lines[-1] == "EXIT=1"
    assert run.result.returncode == 99
    assert b"EXPECT=miss IntegrityError.*ck_orders_total_positive" in run.result.stderr


def test_a_green_run_that_misses_its_red_text_exits_99_too(tmp_path):
    run = Recording(tmp_path, "pytest-long-tb-red.txt", "docker", *PYTEST_ARGV, expect="nowhere")

    assert run.lines[-1] == "EXIT=0"
    assert run.result.returncode == 99


@pytest.mark.parametrize(
    ("expect", "line"),
    [
        ("E       AssertionError: assert 6 == 7", "E       assert 6 == 7"),
        (
            r"E       assert \{'sku'\} == set\(\)",
            "E       AssertionError: assert {'sku'} == set()",
        ),
        (
            r"E       (AssertionError: )?assert \{'sku'\} == set\(\)",
            "E       AssertionError: assert {'sku'} == set()",
        ),
    ],
)
def test_a_bare_assert_matches_with_or_without_the_exception_name(tmp_path, expect, line):
    run = Recording(
        tmp_path, "pytest-assert-leads-red.txt", "docker", *PYTEST_ARGV, exit_code=1, expect=expect
    )

    assert _expect_lines(run) == [f"EXPECT=hit {expect} :: {line}"]
    assert run.result.returncode == 1


def test_an_assertion_error_with_a_message_is_not_a_bare_assert(tmp_path):
    run = Recording(
        tmp_path,
        "pytest-long-name-red.txt",
        "docker",
        *PYTEST_ARGV,
        exit_code=1,
        expect="E   assert 8 lines lost",
    )

    assert _expect_lines(run) == ["EXPECT=miss E   assert 8 lines lost"]


def test_a_fixed_red_text_is_matched_as_written_and_recorded_escaped(tmp_path):
    run = Recording(
        tmp_path,
        "pytest-long-name-red.txt",
        "docker",
        *PYTEST_ARGV,
        exit_code=1,
        expect='assert not ["E',
        fixed="1",
    )

    [line] = _expect_lines(run)
    assert line.startswith('EXPECT=hit assert not \\["E :: E   assert not ["E ')
    assert run.result.returncode == 1


def test_without_fixed_the_same_text_is_a_regex_that_cannot_be_read(tmp_path):
    run = Recording(
        tmp_path,
        "pytest-long-name-red.txt",
        "docker",
        *PYTEST_ARGV,
        exit_code=1,
        expect='assert not ["E',
    )

    [line] = _expect_lines(run)
    assert line.startswith('EXPECT=error assert not ["E :: ')
    assert run.result.returncode == 99


def test_fixed_takes_only_1(tmp_path):
    run = Recording(
        tmp_path, "pytest-long-tb-red.txt", "docker", *PYTEST_ARGV, expect="x", fixed="yes"
    )

    assert run.result.returncode == 2
    assert run.lines == []


def test_the_expected_text_is_matched_with_the_escapes_stripped(tmp_path):
    run = Recording(
        tmp_path,
        "vitest-dump-red.txt",
        "docker",
        *VITEST_ARGV,
        exit_code=1,
        expect="AssertionError: expected 'seven' to be '7'",
    )

    [line] = _expect_lines(run)
    assert line.startswith("EXPECT=hit ")
    assert "\x1b" not in line


def test_a_matching_line_the_filter_drops_still_reaches_the_evidence_on_the_expect_line(tmp_path):
    run = Recording(
        tmp_path,
        "pytest-migration-red.txt",
        "docker",
        *PYTEST_ARGV,
        exit_code=1,
        expect="Running upgrade 001 -> 002",
    )

    kept = [line for line in run.leaked("Running upgrade 001 -> 002") if "EXPECT=" not in line]
    assert kept == []
    [line] = _expect_lines(run)
    assert line.startswith("EXPECT=hit Running upgrade 001 -> 002 :: ")
    assert line.endswith("INFO     Running upgrade 001 -> 002, add    migration.py:611")


def test_an_expected_text_that_is_not_a_regex_reads_error_not_miss(tmp_path):
    run = Recording(
        tmp_path,
        "pytest-migration-red.txt",
        "docker",
        *PYTEST_ARGV,
        exit_code=1,
        expect="ck_orders_total(",
    )

    [line] = _expect_lines(run)
    assert line.startswith("EXPECT=error ck_orders_total( :: ")
    assert run.lines[-1] == "EXIT=1"
    assert run.result.returncode == 99


def test_without_an_expected_text_the_evidence_has_no_expect_line(tmp_path):
    run = _pytest_red(tmp_path)

    assert _expect_lines(run) == []


def _summary(log: Path, script: Path = SUITE_SUMMARY) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(script), str(log)],
        capture_output=True,
        text=True,
        timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
        check=False,
    )


def _logged(tmp_path: Path, fixture: str, status: int) -> Path:
    log = tmp_path / "suite.log"
    log.write_bytes((FIXTURES / fixture).read_bytes() + f"EXIT={status}\n".encode())
    return log


def _fixture_lines(fixture: str) -> list[str]:
    return ANSI.sub("", (FIXTURES / fixture).read_text(encoding="utf-8")).splitlines()


def test_a_vitest_log_reads_as_its_summary_without_escapes_and_a_labelled_exit():
    result = _summary(FIXTURES / "suite-vitest-green.txt")

    assert result.stdout.splitlines() == [
        " Test Files  1 passed (1)",
        "      Tests  3 passed (3)",
        "suite EXIT=0",
    ]
    assert result.returncode == 0


def test_a_pytest_log_reads_as_its_final_line_and_a_labelled_exit():
    result = _summary(FIXTURES / "suite-pytest-green.txt")

    assert result.stdout.splitlines() == [
        "============================= 14 passed in 26.20s ==============================",
        "suite EXIT=0",
    ]
    assert result.returncode == 0


def test_a_log_that_does_not_end_in_exit_is_not_a_quiet_green(tmp_path):
    whole = (FIXTURES / "suite-vitest-green.txt").read_text(encoding="utf-8")
    truncated = tmp_path / "suite.log"
    truncated.write_text(whole[: whole.rindex("EXIT=")], encoding="utf-8")

    result = _summary(truncated)

    assert result.returncode == os.EX_DATAERR
    assert "suite EXIT=" not in result.stdout
    assert "does not end in an EXIT= line" in result.stderr


def test_a_log_without_a_summary_line_is_not_a_quiet_green(tmp_path):
    result = _summary(_logged(tmp_path, "git-diff-trim.txt", 0))

    assert result.returncode == os.EX_DATAERR
    assert "has no summary line" in result.stderr


def test_a_red_pytest_suite_keeps_its_failed_lines_and_exits_with_its_status(tmp_path):
    lines = _fixture_lines("pytest-migration-red.txt")

    result = _summary(_logged(tmp_path, "pytest-migration-red.txt", 1))

    failed = [line for line in lines if line.startswith("FAILED ")]
    assert len(failed) == 4
    assert result.stdout.splitlines() == [*failed, lines[-1], "suite EXIT=1"]
    assert result.returncode == 1


def test_a_red_vitest_suite_keeps_its_failing_files_and_exits_with_its_status(tmp_path):
    lines = _fixture_lines("vitest-dump-red.txt")

    result = _summary(_logged(tmp_path, "vitest-dump-red.txt", 1))

    failing = [line.rstrip() for line in lines if re.match(r"^\s*(?:FAIL|\u00d7)\s", line)]
    assert len(failing) == 3
    assert result.stdout.splitlines() == [
        *failing,
        " Test Files  1 failed (1)",
        "      Tests  1 failed | 1 passed (2)",
        "suite EXIT=1",
    ]
    assert result.returncode == 1


def test_a_captured_error_log_record_is_not_a_summary_line():
    result = _summary(FIXTURES / "suite-pytest-setup-error.txt")

    assert result.stdout.splitlines() == [
        "ERROR ::test_errors_in_setup - RuntimeError: setup broke",
        "========================== 1 passed, 1 error in 4.15s ==========================",
        "suite EXIT=1",
    ]
    assert result.returncode == 1


def test_a_skipped_only_run_still_reads_as_a_summary():
    result = _summary(FIXTURES / "suite-pytest-skipped.txt")

    assert result.stdout.splitlines() == [
        "============================== 1 skipped in 4.16s ==============================",
        "suite EXIT=0",
    ]
    assert result.returncode == 0


def test_an_unhandled_error_count_precedes_the_suite_exit():
    result = _summary(FIXTURES / "suite-vitest-unhandled.txt")

    assert result.stdout.splitlines() == [
        " Test Files  1 passed (1)",
        "      Tests  1 passed (1)",
        "     Errors  1 error",
        "suite EXIT=1",
    ]
    assert result.returncode == 1


def _linked(tmp_path: Path, script: Path) -> Path:
    link = tmp_path / "linked" / script.name
    link.parent.mkdir(exist_ok=True)
    link.symlink_to(script)
    return link


def test_evidence_run_finds_its_filter_through_a_symlink(tmp_path):
    run = Recording(
        tmp_path,
        "pytest-migration-red.txt",
        "docker",
        *PYTEST_ARGV,
        exit_code=1,
        script=_linked(tmp_path, EVIDENCE_RUN),
    )

    assert FILTER_FAILED not in run.evidence.read_bytes()
    assert len(run.notes) == 1


def test_suite_summary_finds_its_reader_through_a_symlink(tmp_path):
    result = _summary(FIXTURES / "suite-pytest-skipped.txt", _linked(tmp_path, SUITE_SUMMARY))

    assert result.stdout.splitlines()[-1] == "suite EXIT=0"
    assert result.returncode == 0


def test_a_configured_runner_is_filtered_as_runner_output(tmp_path, configured):
    run = Recording(tmp_path, "git-diff-trim.txt", "make", "check-api")

    assert len(run.notes) == 1


def test_a_configured_runner_is_verbatim_without_a_config(tmp_path):
    run = Recording(tmp_path, "git-diff-trim.txt", "make", "check-api")

    assert run.recorded == run.fixture
    assert run.notes == []


@pytest.mark.parametrize("args", [[], ["evidence.txt"]])
def test_evidence_run_without_a_command_is_a_usage_error_not_an_exit_0(tmp_path, args):
    result = subprocess.run(
        ["bash", str(EVIDENCE_RUN), *args],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
        check=False,
    )

    assert result.returncode == 2
    assert "usage:" in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_an_appended_log_is_summarised_by_its_last_run_alone(tmp_path):
    log = tmp_path / "suite.log"
    log.write_bytes(
        (FIXTURES / "suite-pytest-green.txt").read_bytes()
        + (FIXTURES / "pytest-migration-red.txt").read_bytes()
        + b"EXIT=1\n"
    )
    (tmp_path / "red").mkdir()
    red = _summary(_logged(tmp_path / "red", "pytest-migration-red.txt", 1))

    result = _summary(log)

    assert result.stdout.splitlines() == red.stdout.splitlines()
    assert result.returncode == 1


def test_a_second_evidence_run_into_the_same_file_is_what_the_summary_reads(tmp_path):
    for fixture, status in (("suite-pytest-green.txt", 0), ("pytest-migration-red.txt", 1)):
        Recording(tmp_path, fixture, "pytest", exit_code=status)

    result = _summary(tmp_path / "evidence.txt")

    assert "14 passed" not in result.stdout
    assert result.stdout.splitlines()[-1] == "suite EXIT=1"
    assert result.returncode == 1


def test_a_run_appended_after_an_exit_and_cut_off_is_not_read_as_the_earlier_green(tmp_path):
    log = tmp_path / "suite.log"
    log.write_bytes((FIXTURES / "suite-pytest-green.txt").read_bytes() + b"pytest -q\n.....F\n")

    result = _summary(log)

    assert result.returncode == os.EX_DATAERR
    assert "suite EXIT=" not in result.stdout
    assert "does not end in an EXIT= line" in result.stderr


KEY_CONFIG = '[evidence]\nkey_paths = ["api", "compose.yml"]\n'


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=repo,
        env={**os.environ, **GIT_ENV_OVERRIDES},
        capture_output=True,
        text=True,
        timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
        check=True,
    )
    return result.stdout.strip()


@pytest.fixture
def shop_repo(tmp_path, monkeypatch) -> Path:
    repo = git_init(tmp_path / "shop")
    (repo / "api").mkdir()
    (repo / "api" / "orders.py").write_text("TOTAL = 1\n", encoding="utf-8")
    (repo / "compose.yml").write_text("services: {}\n", encoding="utf-8")
    (repo / "README.md").write_text("shop\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    monkeypatch.chdir(repo)
    return repo


def _keyed(monkeypatch, tmp_path_factory, config: str) -> None:
    path = tmp_path_factory.mktemp("keycfg") / "harness.toml"
    path.write_text(config, encoding="utf-8")
    monkeypatch.setenv("WAVE_HARNESS_CONFIG", str(path))


def _run_in(repo: Path, *argv: str) -> list[str]:
    evidence = repo / "evidence" / "t1-gate.txt"
    evidence.parent.mkdir(exist_ok=True)
    subprocess.run(
        ["bash", str(EVIDENCE_RUN), str(evidence), *argv],
        cwd=repo,
        capture_output=True,
        timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
        check=False,
    )
    return evidence.read_text(encoding="utf-8").splitlines()


def test_a_run_in_a_work_tree_opens_with_head_and_each_key_path_object(
    shop_repo, monkeypatch, tmp_path_factory
):
    _keyed(monkeypatch, tmp_path_factory, KEY_CONFIG)

    lines = _run_in(shop_repo, "true")

    head, api, compose = (
        _git(shop_repo, "rev-parse", r) for r in ("HEAD", "HEAD:api", "HEAD:compose.yml")
    )
    assert lines[0] == f"[evidence-run] tree HEAD={head} HEAD:api={api} HEAD:compose.yml={compose}"
    assert lines[1] == "[evidence-run] porcelain clean"
    assert lines[2] == "true "
    assert lines[-1] == "EXIT=0"


def test_the_porcelain_names_a_dirty_key_path_and_nothing_outside_the_key(
    shop_repo, monkeypatch, tmp_path_factory
):
    _keyed(monkeypatch, tmp_path_factory, KEY_CONFIG)
    (shop_repo / "api" / "orders.py").write_text("TOTAL = 2\n", encoding="utf-8")
    (shop_repo / "README.md").write_text("changed\n", encoding="utf-8")

    lines = _run_in(shop_repo, "true")

    porcelain = [line for line in lines if line.startswith("[evidence-run] porcelain")]
    assert porcelain == ["[evidence-run] porcelain  M api/orders.py"]


def test_without_key_paths_the_porcelain_is_the_whole_tree_but_the_evidence_itself(
    shop_repo, monkeypatch, tmp_path_factory
):
    _keyed(monkeypatch, tmp_path_factory, "[evidence]\nrunners = []\n")
    (shop_repo / "api" / "refunds.py").write_text("RATE = 0\n", encoding="utf-8")

    lines = _run_in(shop_repo, "true")

    assert lines[0] == f"[evidence-run] tree HEAD={_git(shop_repo, 'rev-parse', 'HEAD')}"
    porcelain = [line for line in lines if line.startswith("[evidence-run] porcelain")]
    assert porcelain == ["[evidence-run] porcelain ?? api/refunds.py"]


def test_a_run_that_left_the_tree_alone_says_so_after_its_dates(
    shop_repo, monkeypatch, tmp_path_factory
):
    _keyed(monkeypatch, tmp_path_factory, KEY_CONFIG)

    lines = _run_in(shop_repo, "true")

    assert RAN.match(lines[-3])
    assert lines[-2:] == ["[evidence-run] after tree unchanged", "EXIT=0"]
    raw = (shop_repo / "evidence" / "t1-gate.txt.raw.log").read_text(encoding="utf-8")
    assert raw.splitlines()[-3:] == lines[-3:]


def test_a_tree_that_changed_during_the_run_is_keyed_again_after_it(
    shop_repo, monkeypatch, tmp_path_factory
):
    _keyed(monkeypatch, tmp_path_factory, KEY_CONFIG)

    lines = _run_in(shop_repo, "sh", "-c", "echo TOTAL = 3 > api/orders.py")

    assert lines[1] == "[evidence-run] porcelain clean"
    after = lines[0].replace("[evidence-run] tree", "[evidence-run] after tree", 1)
    assert lines[-3:] == [after, "[evidence-run] after porcelain  M api/orders.py", "EXIT=0"]


def test_outside_a_work_tree_there_is_no_tree_after_a_run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("key", "[evidence-run] tree HEAD=inherited")

    subprocess.run(
        ["bash", str(EVIDENCE_RUN), "t1-gate.txt", "true"],
        timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
        check=True,
    )

    assert "after" not in (tmp_path / "t1-gate.txt").read_text(encoding="utf-8")


def test_a_key_path_absent_at_head_reads_missing_not_a_stale_object(
    shop_repo, monkeypatch, tmp_path_factory
):
    _keyed(monkeypatch, tmp_path_factory, '[evidence]\nkey_paths = ["web"]\n')

    lines = _run_in(shop_repo, "true")

    assert lines[0].endswith(" HEAD:web=missing")


def test_a_second_run_into_the_same_file_keys_the_tree_it_saw_again(
    shop_repo, monkeypatch, tmp_path_factory
):
    _keyed(monkeypatch, tmp_path_factory, KEY_CONFIG)
    _run_in(shop_repo, "true")
    (shop_repo / "compose.yml").write_text("services: {db: {}}\n", encoding="utf-8")

    lines = _run_in(shop_repo, "true")

    keys = [line for line in lines if line.startswith("[evidence-run] porcelain")]
    assert keys == ["[evidence-run] porcelain clean", "[evidence-run] porcelain  M compose.yml"]


def test_a_key_path_over_the_whole_tree_leaves_the_evidence_file_out_of_its_own_porcelain(
    shop_repo, monkeypatch, tmp_path_factory
):
    _keyed(monkeypatch, tmp_path_factory, '[evidence]\nkey_paths = ["api", "./"]\n')
    _run_in(shop_repo, "true")
    (shop_repo / "README.md").write_text("changed\n", encoding="utf-8")

    lines = _run_in(shop_repo, "true")

    assert lines[0].endswith(f" HEAD:./={_git(shop_repo, 'rev-parse', 'HEAD^{tree}')}")
    porcelain = [line for line in lines if line.startswith("[evidence-run] porcelain")]
    assert porcelain == ["[evidence-run] porcelain clean", "[evidence-run] porcelain  M README.md"]


def _utc(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def test_a_run_dates_its_start_and_end_after_its_output(tmp_path):
    evidence = tmp_path / "t1-gate.txt"
    before = datetime.now(UTC) - timedelta(milliseconds=1)

    subprocess.run(
        ["bash", str(EVIDENCE_RUN), str(evidence), "sleep", "0.3"],
        timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
        check=True,
    )

    after = datetime.now(UTC)
    lines = evidence.read_text(encoding="utf-8").splitlines()
    ran = RAN.match(lines[-2])
    assert ran, lines
    start, end = _utc(ran["start"]), _utc(ran["end"])
    assert before <= start and end <= after
    assert end - start >= timedelta(milliseconds=290)
    assert lines[-1] == "EXIT=0"
    assert lines[-2] in (tmp_path / "t1-gate.txt.raw.log").read_text(encoding="utf-8")


def test_each_run_in_one_file_has_its_own_dates(tmp_path):
    evidence = tmp_path / "t1-gate.txt"
    for _ in range(2):
        subprocess.run(
            ["bash", str(EVIDENCE_RUN), str(evidence), "true"],
            timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
            check=True,
        )

    lines = evidence.read_text(encoding="utf-8").splitlines()
    first, second = (m for line in lines if (m := RAN.match(line)))
    assert _utc(first["end"]) <= _utc(second["start"])


# A `<red>-cause.txt` record is read as the cause of `<red>-red.txt`.


def _record(directory: Path, name: str, *argv: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(EVIDENCE_RUN), name, *argv],
        cwd=directory,
        capture_output=True,
        text=True,
        timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
        env=_env_with(None, expect="assert 1 == 2") if name.endswith("-red.txt") else None,
        check=False,
    )


@pytest.fixture
def red_dir(tmp_path) -> Path:
    _record(tmp_path, "t1-red.txt", "sh", "-c", "echo 'assert 1 == 2'; exit 1")
    return tmp_path


def test_a_cause_that_reads_its_red_otherwise_than_by_a_grep_is_refused_unwritten(red_dir):
    result = _record(red_dir, "t1-cause.txt", "cat", "t1-red.txt")

    assert result.returncode == 2, result.stderr
    assert "t1-cause.txt" in result.stderr
    assert not (red_dir / "t1-cause.txt").exists()


def test_a_cause_of_a_red_that_was_not_recorded_is_refused_unwritten(tmp_path):
    result = _record(tmp_path, "t1-cause.txt", "grep", "-anF", "-e", "1 == 2", "t1-red.txt")

    assert result.returncode == 2, result.stderr
    assert "t1-red.txt" in result.stderr
    assert not (tmp_path / "t1-cause.txt").exists()


@pytest.mark.parametrize("read", ["t1-red.txt", "t1-red.txt.raw.log"])
def test_a_cause_grep_over_its_red_is_written_without_a_word(red_dir, read):
    result = _record(red_dir, "t1-cause.txt", "grep", "-anF", "-e", "1 == 2", read)

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert (red_dir / "t1-cause.txt").exists()


def test_a_cause_run_again_that_ends_green_is_written_with_a_warning(red_dir):
    result = _record(red_dir, "t1-cause.txt", "sh", "-c", "echo FREE")

    assert result.returncode == 0
    assert "t1-cause.txt" in result.stderr
    assert "did not go red" in result.stderr
    assert (red_dir / "t1-cause.txt").exists()


def test_a_cause_run_again_that_goes_red_is_written_without_a_word(red_dir):
    result = _record(red_dir, "t1-cause.txt", "sh", "-c", "echo 'assert 1 == 2'; exit 1")

    assert result.returncode == 1
    assert result.stderr == ""
