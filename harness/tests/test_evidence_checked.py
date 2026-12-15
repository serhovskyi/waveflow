"""evidence-run --check in a scratch repo: a check runs only as its table row writes it, with
the busy check and the environment in its own record, and a raw run of a checked program is
refused."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from harness_support import BIN, GIT_ENV_OVERRIDES, SUBPROCESS_HANG_BUDGET_SECONDS, git_init

sys.path.insert(0, str(BIN))
from evidence_record import Record

IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
CONFIG = """\
[evidence]
key_paths = ["./"]
busy_check = ["tools/busy"]
environment = ["sh", "-c", "echo image sha256:0a1b"]
checked_programs = ["pytest"]

[evidence.checks.unit]
suite = true
argv = ["tools/pytest", "-q"]

[evidence.checks.pins]
argv = ["tools/pytest", "--no-cov"]
files = "api"

[evidence.checks.lint]
argv = ["sh", "-c", "echo clean"]
"""
PYTEST = """\
#!/bin/sh
if grep -q 'total = 2' api/orders.py; then echo 'E       assert [1] == [2]'; exit 1; fi
echo "3 passed $*"
"""


class Repo:
    def __init__(self, tmp_path: Path, config: str = CONFIG, busy: int = 0) -> None:
        self.root = git_init(tmp_path / "repo")
        self.records = self.root / ".local"
        self.records.mkdir()
        self.write(".gitignore", ".local/\n")
        self.write(".claude/harness.toml", config)
        self.write("api/orders.py", "total = 1\n")
        self.write("api/test_orders.py", "def test_total(): ...\n")
        self.write("tools/pytest", PYTEST, executable=True)
        self.write("tools/busy", f"#!/bin/sh\necho FREE\nexit {busy}\n", executable=True)
        self.head = self.committed()

    def write(self, path: str, text: str, *, executable: bool = False) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        if executable:
            target.chmod(0o755)

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *IDENTITY, *args],
            cwd=self.root,
            env={**os.environ, **GIT_ENV_OVERRIDES},
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def committed(self) -> str:
        self.git("add", "-A")
        self.git("commit", "-qm", "task")
        return self.git("rev-parse", "HEAD")

    def run(self, *args: str, expect: str = "", fixed: bool = False):
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("EVIDENCE_EXPECT", "EVIDENCE_EXPECT_FIXED", "WAVE_HARNESS_CONFIG")
        }
        if expect:
            env["EVIDENCE_EXPECT"] = expect
        if fixed:
            env["EVIDENCE_EXPECT_FIXED"] = "1"
        return subprocess.run(
            ["bash", str(BIN / "evidence-run"), *args],
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
            check=False,
        )

    def check(self, key: str, name: str, *arguments: str, **options):
        return self.run("--check", key, str(self.records / name), *arguments, **options)

    def record(self, name: str) -> Record:
        return Record.read(self.records / name)


@pytest.fixture
def repo(tmp_path) -> Repo:
    return Repo(tmp_path)


def _listed(result: subprocess.CompletedProcess[str]) -> str:
    lines = [line for line in result.stdout.splitlines() if line.startswith("records.list: ")]
    assert len(lines) == 1, result.stdout + result.stderr
    return lines[0].removeprefix("records.list: ")


def test_a_suite_records_the_busy_check_the_environment_and_itself_and_prints_its_line(repo):
    result = repo.check("unit", "t1-unit.txt")

    assert result.returncode == 0, result.stdout + result.stderr
    runs = repo.record("t1-unit.txt").runs
    assert [run.argv for run in runs] == [
        ["tools/busy"],
        ["sh", "-c", "echo image sha256:0a1b"],
        ["tools/pytest", "-q"],
    ]
    assert [run.exit for run in runs] == [0, 0, 0]
    assert _listed(result) == f"suite t1-unit {repo.head} tools/pytest -q"


def test_a_check_that_is_no_suite_has_the_environment_but_no_busy_check(repo):
    result = repo.check("pins", "t1-pins.txt", "test_orders.py::test_total")

    assert result.returncode == 0, result.stdout + result.stderr
    runs = repo.record("t1-pins.txt").runs
    assert [run.argv[0] for run in runs] == ["sh", "tools/pytest"]
    assert runs[-1].argv == ["tools/pytest", "--no-cov", "test_orders.py::test_total"]
    assert _listed(result).startswith("no line")


def test_a_red_suite_is_listed_as_suite_red(repo):
    repo.write("api/orders.py", "total = 2\n")
    repo.committed()

    result = repo.check("unit", "t1-unit.txt")

    assert result.returncode == 1
    assert _listed(result).startswith("suite-red t1-unit ")


def test_an_unknown_key_is_refused_with_the_known_ones(repo):
    result = repo.check("units", "t1-unit.txt")

    assert result.returncode == 2
    assert "lint, pins, unit" in result.stderr
    assert not (repo.records / "t1-unit.txt").exists()


@pytest.mark.parametrize(
    ("key", "arguments", "reason"),
    [
        ("pins", ("-q", "test_orders.py"), "-q is not a path under api/"),
        ("pins", ("test_missing.py",), "api/test_missing.py does not exist"),
        ("pins", ("../tools/pytest",), "is not a path under api/"),
        ("unit", ("api/test_orders.py",), "unit takes no arguments"),
    ],
)
def test_an_argument_beyond_the_table_is_refused(repo, key, arguments, reason):
    result = repo.check(key, "t1-run.txt", *arguments)

    assert result.returncode == 2
    assert reason in result.stderr
    assert not (repo.records / "t1-run.txt").exists()


def test_a_check_on_a_dirty_tree_is_refused(repo):
    repo.write("api/orders.py", "total = 3\n")

    result = repo.check("unit", "t1-unit.txt")

    assert result.returncode == 2
    assert "commit first" in result.stderr
    assert "api/orders.py" in result.stderr


@pytest.mark.parametrize(
    ("key", "name", "reason"),
    [
        ("pins", "link-pins.txt", "pins is no suite"),
        ("lint", "close-lint.txt", "lint is no suite"),
        ("unit", "t1-unit-diff.txt", "another record's part"),
        ("unit", "t1-unit-env.txt", "another record's part"),
        ("unit", "t1-unit-red.txt", "another record's part"),
        ("unit", "t1-unit", "a .txt file"),
    ],
)
def test_a_name_that_belongs_to_another_kind_of_record_is_refused(repo, key, name, reason):
    result = repo.check(key, name)

    assert result.returncode == 2
    assert reason in result.stderr


def test_a_name_already_used_is_refused(repo):
    repo.check("lint", "t1-lint.txt")

    result = repo.check("lint", "t1-lint.txt")

    assert result.returncode == 2
    assert "gets a new name" in result.stderr
    assert len(repo.record("t1-lint.txt").runs) == 2


def test_a_red_before_runs_on_the_dirty_tree_with_the_busy_check_and_prints_its_base_line(repo):
    repo.write("api/orders.py", "total = 2\n")

    result = repo.check("unit", "t1-g1-red.txt", expect=r"assert \[1\] == \[2\]")

    assert result.returncode == 1, result.stdout + result.stderr
    runs = repo.record("t1-g1-red.txt").runs
    assert [run.argv[0] for run in runs] == ["tools/busy", "sh", "tools/pytest"]
    assert [run.expect for run in runs[:2]] == [None, None]
    assert _listed(result) == rf"base t1-g1 {repo.head} assert \[1\] == \[2\]"


def test_a_fixed_red_text_is_listed_escaped(repo):
    repo.write("api/orders.py", "total = 2\n")

    result = repo.check("unit", "t1-g1-red.txt", expect="assert [1] == [2]", fixed=True)

    assert _listed(result) == rf"base t1-g1 {repo.head} assert \[1\] == \[2\]"


def test_a_red_that_missed_exits_99_and_is_listed_unclaimed(repo):
    repo.write("api/orders.py", "total = 2\n")

    result = repo.check("unit", "t1-g1-red.txt", expect="IntegrityError")

    assert result.returncode == 99
    assert _listed(result) == "unclaimed t1-g1 - the red text missed"


def test_a_red_needs_a_red_name(repo):
    result = repo.check("unit", "t1-g1.txt", expect="assert")

    assert result.returncode == 2
    assert "<red>-red.txt" in result.stderr


def test_a_busy_host_runs_nothing_after_the_busy_check(tmp_path):
    repo = Repo(tmp_path, busy=1)

    result = repo.check("unit", "t1-unit.txt")

    assert result.returncode == 1
    assert [run.argv for run in repo.record("t1-unit.txt").runs] == [["tools/busy"]]
    assert _listed(result) == "unclaimed t1-unit - stopped by tools/busy"


@pytest.mark.parametrize(
    "command",
    [
        ("tools/pytest", "-q"),
        ("bash", "-c", "tools/busy && tools/pytest -q"),
        ("sh", "-ec", "tools/busy; sh -c 'tools/pytest -q'"),
    ],
)
def test_a_raw_run_of_a_checked_program_is_refused_and_writes_nothing(repo, command):
    result = repo.run(str(repo.records / "t1-raw.txt"), *command)

    assert result.returncode == 2
    assert "evidence-run --check <key> <file>" in result.stderr
    assert not (repo.records / "t1-raw.txt").exists()


def test_raw_runs_the_checked_program_when_asked_by_name(repo):
    result = repo.run("--raw", str(repo.records / "t1-raw.txt"), "tools/pytest", "-q")

    assert result.returncode == 0, result.stderr
    assert repo.record("t1-raw.txt").last.argv == ["tools/pytest", "-q"]


def test_a_raw_run_of_another_program_is_not_refused(repo):
    result = repo.run(str(repo.records / "t1-diff.txt"), "git", "status", "--porcelain")

    assert result.returncode == 0, result.stderr


def test_without_checked_programs_a_raw_run_of_any_program_stands(tmp_path):
    repo = Repo(tmp_path, config='[evidence]\nkey_paths = ["./"]\n')

    result = repo.run(str(repo.records / "t1-raw.txt"), "tools/pytest", "-q")

    assert result.returncode == 0, result.stderr


COPY_CONFIG = (
    CONFIG
    + """
[evidence.checks.pins-copy]
argv = ["tools/in", "{copy}", "tools/pytest", "--rootdir={copy}"]
files = "api"

[evidence.checks.unit-copy]
suite = true
argv = ["tools/in", "{copy}", "tools/pytest", "-q"]
"""
)


class CopyRepo(Repo):
    """A repo whose code copy is a plain copy of its tree, and `tools/in <dir>` runs in it."""

    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path, COPY_CONFIG)
        self.write("tools/in", '#!/bin/sh\ncd "$1" || exit 1\nshift\nexec "$@"\n', executable=True)
        self.head = self.committed()
        self.copy = tmp_path / "copies" / "clean"
        shutil.copytree(self.root, self.copy, ignore=shutil.ignore_patterns(".git", ".local"))

    def in_copy(self, key: str, name: str, *arguments: str, copy: str | None = None):
        where = str(self.copy) if copy is None else copy
        return self.run("--check", key, "--copy", where, str(self.records / name), *arguments)


@pytest.fixture
def copy_repo(tmp_path) -> CopyRepo:
    return CopyRepo(tmp_path)


def test_a_copy_check_runs_its_row_with_the_copy_filled_in(copy_repo):
    result = copy_repo.in_copy("pins-copy", "t1-copy-pins.txt", "test_orders.py")

    assert result.returncode == 0, result.stdout + result.stderr
    copy = str(copy_repo.copy)
    assert copy_repo.record("t1-copy-pins.txt").last.argv == [
        "tools/in",
        copy,
        "tools/pytest",
        f"--rootdir={copy}",
        "test_orders.py",
    ]
    assert _listed(result).startswith("no line")


def test_a_copy_check_reads_the_copy_not_the_tree(copy_repo):
    (copy_repo.copy / "api/orders.py").write_text("total = 2\n", encoding="utf-8")

    result = copy_repo.in_copy("pins-copy", "t1-copy-pins.txt", "test_orders.py")

    assert result.returncode == 1, result.stdout + result.stderr
    assert copy_repo.git("status", "--porcelain") == ""


def test_a_copy_suite_is_listed_with_the_command_it_ran(copy_repo):
    result = copy_repo.in_copy("unit-copy", "t1-copy-unit.txt")

    assert result.returncode == 0, result.stdout + result.stderr
    command = f"tools/in {copy_repo.copy} tools/pytest -q"
    assert _listed(result) == f"suite t1-copy-unit {copy_repo.head} {command}"


@pytest.mark.parametrize(
    ("key", "copy", "reason"),
    [
        ("pins", None, "pins has no {copy} in its argv"),
        ("pins-copy", "copies/clean", "copies/clean is not an absolute directory"),
        ("pins-copy", "/tmp/copies/../clean", "/tmp/copies/../clean is not an absolute directory"),
        ("pins-copy", "/", "/ is not an absolute directory"),
    ],
)
def test_a_copy_the_row_cannot_take_is_refused(copy_repo, key, copy, reason):
    result = copy_repo.in_copy(key, "t1-run.txt", "test_orders.py", copy=copy)

    assert result.returncode == 2
    assert reason in result.stderr
    assert not (copy_repo.records / "t1-run.txt").exists()


def test_a_copy_check_without_its_copy_is_refused(copy_repo):
    result = copy_repo.check("pins-copy", "t1-run.txt", "test_orders.py")

    assert result.returncode == 2
    assert "pins-copy runs in a code copy: --copy <directory>" in result.stderr
    assert not (copy_repo.records / "t1-run.txt").exists()
