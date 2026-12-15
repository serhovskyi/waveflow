"""evidence-check over records that the real evidence-run writes in a scratch repo, so a case
cannot drift from the format it checks. Each violation case breaks one thing in a good set."""

import copy
import json
import os
import re
import shlex
import shutil
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from harness_support import BIN, GIT_ENV_OVERRIDES, SUBPROCESS_HANG_BUDGET_SECONDS, git_init

IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
SOURCE = "api/orders.py"
RED_TEXT = "assert 1 == 2"
HIDDEN_LINE = f"INFO  [alembic.runtime.migration] Context impl {RED_TEXT}"
COLOURED_LINE = r"assert \033[31m1\033[39m == 2"
PARTS = ("diff", "red", "restored")
SUITE = ("sh", "-c", "echo '3 passed'")
SUITE_COMMAND = "sh -c \"echo '3 passed'\""
COMPARE = ("diff", "-ruN", "-x", "__pycache__", "{clean}", "{planted}")
PATTERN = r"^\[evidence-run\]|passed|^image |EXIT="
ACCOUNT = "wave-test-account"
HOME = "/srv/wave-test-home"
HOST = {"LOGNAME": ACCOUNT, "USER": ACCOUNT, "HOME": HOME}
UID = os.getuid()
NOT_ROOT = pytest.mark.skipif(UID == 0, reason="uid 0 names no one")


class Link:
    """A repo with one committed task, its record directory and its list of records."""

    def __init__(self, tmp_path: Path) -> None:
        self.root = git_init(tmp_path / "repo")
        self.records = self.root / ".local" / "records"
        self.git_files = self.root / "evidence"
        self.copies = tmp_path / "copies"
        self.copies.mkdir()
        self.clean = self.copies / "clean"
        self.list = self.root / ".local" / "records.list"
        self.scratch = tmp_path / "scratch"
        self.scratch.mkdir()
        self.write(".gitignore", ".local/\n*.raw.log\n")
        self.write(".claude/harness.toml", '[evidence]\nkey_paths = ["api", "./"]\n')
        self.write(SOURCE, "total = 1\n")
        self.write("web/app.js", "let a = 1\n")
        self.records.mkdir(parents=True)
        self.git_files.mkdir()
        self.commit = self.committed("task")
        self.entries: list[str] = []

    def write(self, path: str, text: str) -> None:
        (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / path).write_text(text, encoding="utf-8")

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args],
            cwd=self.root,
            env={**os.environ, **GIT_ENV_OVERRIDES},
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def committed(self, message: str) -> str:
        self.git("add", "-A")
        self.git(*IDENTITY, "commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def record(self, name: str, *command: str, expect: str = "", into: Path | None = None) -> int:
        env = {k: v for k, v in os.environ.items() if k != "EVIDENCE_EXPECT"}
        if expect:
            env["EVIDENCE_EXPECT"] = expect
        return subprocess.run(
            ["bash", str(BIN / "evidence-run"), str((into or self.records) / name), *command],
            cwd=self.root,
            env=env,
            capture_output=True,
            timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
            check=False,
        ).returncode

    def renamed(self, name: str, *command: str) -> None:
        """A record that evidence-run would refuse under its name, as a hand-made file is."""
        self.record("made-by-hand.txt", *command)
        for suffix in ("", ".raw.log"):
            made = self.records / f"made-by-hand.txt{suffix}"
            made.rename(self.records / f"{name}{suffix}")

    def red(
        self,
        name: str,
        *,
        expect: str = RED_TEXT,
        where: str = "",
        text: str = RED_TEXT,
        hidden: bool = False,
        coloured: bool = False,
        gate: str = "",
    ) -> None:
        shown = f": pytest && echo '{HIDDEN_LINE}'" if hidden else f"echo '{text}'"
        if coloured:
            shown = f"printf '{COLOURED_LINE}\\n'"
        runs = f": {gate} && " if gate else ""
        command = f"cd {where or '.'} && {runs}{shown} && exit 1"
        self.record(f"{name}-red.txt", "sh", "-c", command, expect=expect)

    def plant(
        self,
        name: str = "t1-plant",
        *,
        hidden: bool = False,
        coloured: bool = False,
        gate: str = "",
        cause: tuple[tuple[str, ...], ...] = (),
    ) -> None:
        saved = self.scratch / "orders.py"
        shutil.copyfile(self.root / SOURCE, saved)
        self.write(SOURCE, "total = 2\n")
        self.record(f"{name}-diff.txt", "git", "status", "--porcelain")
        self.record(f"{name}-diff.txt", "git", "diff", "--", SOURCE)
        self.red(name, hidden=hidden, coloured=coloured, gate=gate)
        for command in cause:
            self.record(f"{name}-cause.txt", *command)
        shutil.copyfile(saved, self.root / SOURCE)
        self.record(f"{name}-restored.txt", "cmp", str(saved), SOURCE)
        self.record(f"{name}-restored.txt", "git", "diff", "--exit-code", "--stat", "--", SOURCE)
        self.entries.append(f"plant {name} {self.commit} {RED_TEXT}")

    def source(self, name: str = "t1-source", *, change: tuple[str, str] = ("", "")) -> None:
        script = (
            f"set -o pipefail; git archive {self.commit} | "
            f"sh -c 'mkdir {self.clean} && tar -x -C {self.clean}'"
        )
        self.record(f"{name}.txt", "bash", "-c", script.replace(*change) if change[0] else script)
        if not self.clean.exists() or not any(self.clean.iterdir()):
            shutil.copytree(
                self.root,
                self.clean,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns(".git", ".local", "evidence"),
            )
        self.entries.append(f"source {name} {self.commit} {self.clean}")

    def plant_in_copy(
        self,
        name: str = "t1-copy",
        *,
        ran_in: Path | None = None,
        diff: tuple[str, ...] = COMPARE,
        restored: tuple[str, ...] = COMPARE,
        blob: bytes = b"",
        left_over: bool = False,
        wrong_way: bool = False,
    ) -> None:
        planted = self.copies / name
        shutil.copytree(self.clean, planted)
        docker = self.scratch / "docker"
        docker.write_text('#!/bin/sh\nshift\nexec "$@"\n', encoding="utf-8")
        docker.chmod(0o755)

        def command(words: tuple[str, ...]) -> list[str]:
            return [word.format(clean=self.clean, planted=planted, docker=docker) for word in words]

        (planted / SOURCE).write_text("total = 2\n", encoding="utf-8")
        if blob:
            (planted / "web/app.js").write_bytes(blob)
        self.record(f"{name}-diff.txt", *command(diff))
        self.red(name, where=str(ran_in or planted))
        copies = (planted, self.clean) if wrong_way else (self.clean, planted)
        shutil.copyfile(copies[0] / SOURCE, copies[1] / SOURCE)
        shutil.copyfile(self.clean / "web/app.js", planted / "web/app.js")
        (planted / "api/__pycache__").mkdir()
        (planted / "api/__pycache__/orders.pyc").write_bytes(b"\0")
        if left_over:
            (planted / "web/app.js").write_text("let a = 7\n", encoding="utf-8")
        self.record(f"{name}-restored.txt", *command(restored))
        self.entries.append(f"copy {name} {self.commit} {RED_TEXT}")

    def clean_check(
        self,
        name: str = "t1-clean",
        *,
        second: str = "t1-source-2",
        change: tuple[str, str] = ("", ""),
    ) -> None:
        """Proves after the plants that the clean copy still is its commit."""
        first, self.clean = self.clean, self.copies / second
        self.source(second, change=change)
        second_copy, self.clean = self.clean, first
        self.record(
            f"{name}.txt", "diff", "-ruN", "-x", "__pycache__", str(first), str(second_copy)
        )
        self.entries.append(f"clean {name} {self.commit} {first}")

    def base(self, name: str = "t1-today", *, red_text: str = RED_TEXT, gate: str = "") -> None:
        self.write("api/test_new.py", "def test(): ...\n")
        self.red(name, expect="" if red_text == "-" else red_text, gate=gate)
        (self.root / "api/test_new.py").unlink()
        self.entries.append(f"base {name} {self.commit} {red_text}")

    def control(self, name: str = "ctl-t1-check", *, text: str = "2 files differ") -> None:
        self.record(f"{name}.txt", "sh", "-c", f"echo '{text}' && exit 1", expect="files differ")
        self.entries.append(f"control {name} {self.commit} files differ")

    def suite(self, name: str = "link-api") -> None:
        self.record(f"{name}.txt", "echo", "image sha256:1")
        self.record(f"{name}.txt", *SUITE)
        self.entries.append(f"suite {name} {self.commit} {SUITE_COMMAND}")

    def check(self, *args: str) -> subprocess.CompletedProcess[str]:
        self.list.write_text("\n".join([*self.entries, ""]), encoding="utf-8")
        return subprocess.run(
            ["bash", str(BIN / "evidence-check"), *args],
            cwd=self.root,
            env={**os.environ, **HOST},
            capture_output=True,
            text=True,
            timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
            check=False,
        )

    def lists(self) -> tuple[str, ...]:
        return ("--records", str(self.records), "--list", str(self.list))

    def reds(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self.check("reds", *self.lists(), "--head", "HEAD", *args)

    def edit(self, name: str, old: str, new: str, *, raw_too: bool = True) -> None:
        paths = [self.records / name]
        if raw_too:
            paths.append(self.records / f"{name}.raw.log")
        for path in paths:
            text = path.read_text(encoding="utf-8")
            assert old in text
            path.write_text(text.replace(old, new), encoding="utf-8")

    def drop(self, name: str) -> None:
        (self.records / name).unlink()
        (self.records / f"{name}.raw.log").unlink()

    def build(self) -> None:
        listed = self.check("files", *self.lists(), "--kind", "reds").stdout.split()
        self.record("reds.txt", "cat", *listed, into=self.git_files)
        listed = self.check("files", *self.lists(), "--kind", "suites").stdout.split()
        self.record("link-suites.txt", "grep", "-aHE", PATTERN, *listed, into=self.git_files)

    def built(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self.check(
            "built",
            *self.lists(),
            *("--reds", str(self.git_files / "reds.txt")),
            *("--suites", str(self.git_files / "link-suites.txt")),
            *("--suites-pattern", PATTERN),
            *args,
        )


class Snapshot:
    """A link made once. Each case gets a fresh copy at the path that its records name."""

    def __init__(self, directory: Path, make: Callable[[Link], None]) -> None:
        self._work = directory / "work"
        self._saved = directory / "saved"
        self._link = Link(self._work)
        make(self._link)
        shutil.copytree(self._work, self._saved, symlinks=True)

    def fresh(self) -> Link:
        shutil.rmtree(self._work)
        shutil.copytree(self._saved, self._work, symlinks=True)
        return copy.deepcopy(self._link)


def _every_kind(link: Link) -> None:
    link.base()
    link.plant()
    link.source()
    link.plant_in_copy()
    link.clean_check()
    link.control()
    link.suite()


@pytest.fixture(scope="module")
def snapshots(tmp_path_factory) -> dict[str, Snapshot]:
    return {
        "empty": Snapshot(tmp_path_factory.mktemp("empty"), lambda link: None),
        "full": Snapshot(tmp_path_factory.mktemp("full"), _every_kind),
    }


@pytest.fixture
def link(snapshots) -> Link:
    return snapshots["empty"].fresh()


@pytest.fixture
def full(snapshots) -> Link:
    return snapshots["full"].fresh()


def _says(
    result: subprocess.CompletedProcess[str], code: int, *texts: str, total: int | None = None
) -> None:
    """With exit 1, `total` (by default, one per text) counts every violation, so a false
    alarm cannot hide behind the expected one."""
    assert result.returncode == code, result.stdout + result.stderr
    for text in texts:
        assert text in result.stdout
    if code == 1:
        assert result.stdout.startswith(f"VIOLATIONS: {total or len(texts)}\n"), result.stdout


# reds: the good set


def test_a_complete_set_holds(full):
    _says(
        full.reds(),
        0,
        "OK",
        "1 plant",
        "2 source",
        "1 copy",
        "1 clean",
        "1 base",
        "1 control",
        "1 suite",
    )


def test_a_prefix_checks_one_task_only(full):
    full.plant("t2-plant")
    full.drop("t2-plant-restored.txt")

    _says(full.reds("--prefix", "t1-"), 0)
    _says(full.reds("--prefix", "t2-"), 1, "t2-plant-restored.txt: missing")


def test_a_base_red_without_a_red_text_is_named_for_reading(link):
    link.base(red_text="-")

    result = link.reds()

    _says(result, 0, "t1-today: no red text, so only a reader can judge its cause")
    assert result.stdout.startswith("OK: ")


def test_a_base_red_names_what_had_changed_in_its_tree(link):
    link.base()

    _says(link.reds(), 0, "NOTE: t1-today-red.txt: its tree had changes in api/test_new.py")


def test_an_unclaimed_red_needs_its_reason_only(link):
    link.plant()
    link.red("t1-first-try", text="another failure")
    link.entries.append("unclaimed t1-first-try - superseded by t1-plant")

    _says(link.reds(), 0)


def test_a_space_at_the_end_of_a_red_text_is_part_of_it(link):
    link.red("t1-space", expect="refused: ", text="refused: 2 rows")
    link.entries.append(f"base t1-space {link.commit} refused: ")

    _says(link.reds(), 0)


# reds: a record is missing, or not the runner's


@pytest.mark.parametrize("part", PARTS)
@pytest.mark.parametrize("name", ["t1-plant", "t1-copy"])
def test_each_record_of_a_planted_red_is_required(full, name, part):
    full.drop(f"{name}-{part}.txt")

    _says(full.reds(), 1, f"{name}-{part}.txt: missing")


def test_a_red_that_the_list_does_not_name_is_a_violation(full):
    full.red("t1-forgotten")

    _says(full.reds(), 1, "t1-forgotten-red.txt: not in the list")


def test_a_suite_run_that_the_list_does_not_name_is_a_violation(full):
    full.record("link-api-2.txt", *SUITE)

    _says(full.reds(), 1, "link-api-2.txt: not in the list")


def test_the_only_run_of_a_suite_left_out_of_the_list_is_a_violation(full):
    full.record("link-web.txt", "sh", "-c", "echo '3 failed' && exit 1")
    full.record("link-web-env.txt", "echo", "image sha256:1")

    _says(full.reds(), 1, "link-web.txt: not in the list")


def test_a_red_under_any_other_name_needs_a_list_line(full):
    full.record("t1-plant-red-2.txt", "sh", "-c", "echo no && exit 1", expect=RED_TEXT)

    _says(full.reds(), 1, "t1-plant-red-2.txt: not in the list")


def test_a_plant_called_a_base_red_is_a_violation(link):
    link.plant()
    link.entries[-1] = link.entries[-1].replace("plant ", "base ", 1)

    _says(link.reds(), 1, "t1-plant: listed as base, but t1-plant-diff.txt exists", total=2)


def test_a_line_added_by_hand_is_a_violation(full):
    path = full.records / "link-api.txt"
    path.write_text("checked by hand\n" + path.read_text(encoding="utf-8"), encoding="utf-8")

    _says(full.reds(), 1, "link-api.txt: line 1 is outside any run")


def test_an_exit_code_that_the_raw_log_does_not_have_is_a_violation(full):
    full.edit("link-api.txt", "EXIT=0", "EXIT=3", raw_too=False)
    full.edit("link-api.txt", "EXIT=3", "EXIT=0", raw_too=False)
    _says(full.reds(), 0)

    full.edit("link-api.txt.raw.log", "EXIT=0", "EXIT=3", raw_too=False)

    _says(full.reds(), 1, "link-api.txt: run 1 differs from its raw log", total=2)


def test_an_output_line_that_the_raw_log_does_not_have_is_a_violation(full):
    full.edit("link-api.txt", "3 passed\n[", "3 passed\n4 passed\n[", raw_too=False)

    _says(full.reds(), 1, "link-api.txt: the output of run 2 is not its raw log's")


def test_an_output_line_deleted_from_a_record_is_a_violation(full):
    full.edit("t1-plant-diff.txt", "-total = 1\n", "", raw_too=False)

    _says(full.reds(), 1, "t1-plant-diff.txt: the output of run 2 is not its raw log's")


def test_a_line_deleted_from_filtered_output_is_a_violation(link):
    (link.scratch / "pytest").write_text("#!/bin/sh\necho one\necho two\n", encoding="utf-8")
    (link.scratch / "pytest").chmod(0o755)
    command = str(link.scratch / "pytest")
    link.record("link-api.txt", command)
    link.entries.append(f"suite link-api {link.commit} {command}")
    _says(link.reds(), 0)

    link.edit("link-api.txt", "two\n", "", raw_too=False)

    _says(link.reds(), 1, "link-api.txt: the output of run 1 is not its raw log's")


def test_a_record_without_its_raw_log_is_a_violation(full):
    (full.records / "link-api.txt.raw.log").unlink()

    _says(full.reds(), 1, "link-api.txt: no raw log")


# reds: the exit, the red text, the key and the order


def test_a_red_that_exited_0_is_a_violation(full):
    full.edit("t1-plant-red.txt", "EXIT=1", "EXIT=0")

    _says(full.reds(), 1, "t1-plant-red.txt: EXIT=0, so nothing went red")


@pytest.mark.parametrize("name", ["t1-plant", "t1-copy", "t1-today"])
def test_a_red_for_another_reason_is_a_violation(full, name):
    full.drop(f"{name}-red.txt")
    full.red(name, text="ModuleNotFoundError: no such module")

    total = {"t1-plant": 3, "t1-copy": 3, "t1-today": 1}[name]
    text = f"{name}-red.txt: the red text did not match: EXPECT=miss"
    _says(full.reds(), 1, text, total=total)


def test_a_planted_red_without_an_expect_line_is_a_violation(link):
    link.plant()
    line = f"EXPECT=hit {RED_TEXT} :: {RED_TEXT}\n"
    link.edit("t1-plant-red.txt", line, "")

    _says(link.reds(), 1, "t1-plant-red.txt: no EXPECT line")


def test_a_red_text_other_than_the_lists_is_a_violation(link):
    link.plant()
    link.entries[-1] = f"plant t1-plant {link.commit} assert"

    _says(link.reds(), 1, "t1-plant-red.txt: the red text is not the list's")


def test_a_red_keyed_to_another_commit_is_a_violation(link):
    link.plant()
    link.write("web/app.js", "let a = 2\n")
    link.entries[-1] = f"plant t1-plant {link.committed('later')} {RED_TEXT}"

    _says(link.reds(), 1, *(f"t1-plant-{part}.txt: ran at" for part in PARTS))


def test_records_out_of_order_are_a_violation(link):
    link.plant()
    for name in ("t1-plant-restored.txt", "t1-plant-restored.txt.raw.log"):
        path = link.records / name
        text = path.read_text(encoding="utf-8")
        path.write_text(re.sub(r"\d{4}-\d\d-\d\dT", "2001-01-01T", text), encoding="utf-8")

    _says(link.reds(), 1, "t1-plant: the restore starts before the red ends")


def test_a_run_without_a_date_is_a_violation(link):
    link.plant()
    for name in ("t1-plant-red.txt", "t1-plant-red.txt.raw.log"):
        path = link.records / name
        text = path.read_text(encoding="utf-8")
        path.write_text(re.sub(r"ran \S+ to \S+", "ran unreadable to unreadable", text))

    _says(link.reds(), 1, "t1-plant-red.txt: a run has no date")


def test_overlapping_plants_are_a_violation(link):
    link.plant("t1-one")
    link.plant("t1-two")
    early = re.search(
        r"ran (\S+) to", (link.records / "t1-one-diff.txt").read_text(encoding="utf-8")
    )
    assert early
    for name in ("t1-two-diff.txt", "t1-two-diff.txt.raw.log"):
        path = link.records / name
        path.write_text(
            re.sub(r"ran \S+ to \S+", f"ran {early[1]} to {early[1]}", path.read_text()),
            encoding="utf-8",
        )

    _says(link.reds(), 1, "t1-one and t1-two overlap")


def _suite_during(link: Link, name: str, action: str) -> None:
    link.record(f"{name}.txt", "sh", "-c", action)
    link.entries.append(f"suite {name} {link.commit} {shlex.join(['sh', '-c', action])}")


def test_a_suite_that_overlaps_a_plant_or_another_suite_is_a_violation(link):
    link.plant()
    link.suite("link-api")
    link.suite("link-web")
    _says(link.reds(), 0)
    begun = re.search(
        r"ran (\S+) to", (link.records / "t1-plant-red.txt").read_text(encoding="utf-8")
    )
    assert begun
    for name in ("link-api.txt", "link-api.txt.raw.log"):
        path = link.records / name
        text = re.sub(r"ran \S+ to", f"ran {begun[1]} to", path.read_text(encoding="utf-8"))
        path.write_text(text, encoding="utf-8")
    _says(link.reds(), 1, "t1-plant and link-api overlap")

    for name in ("link-web.txt", "link-web.txt.raw.log"):
        path = link.records / name
        text = re.sub(r"ran \S+ to", f"ran {begun[1]} to", path.read_text(encoding="utf-8"))
        path.write_text(text, encoding="utf-8")
    _says(link.reds(), 1, "link-api and link-web overlap", total=3)


def test_a_tree_that_changed_while_a_suite_ran_is_a_note_for_its_run_check(link):
    _suite_during(link, "link-api", f"echo 'total = 3' > {SOURCE}")
    link.write(SOURCE, "total = 1\n")

    _says(link.reds(), 0, "NOTE: link-api.txt: the tree changed while it ran: api/orders.py")


def test_a_tree_that_changed_while_a_red_ran_is_a_violation(link):
    link.record(
        "t1-red-red.txt",
        *("sh", "-c", f"echo 'let a = 3' > web/app.js && echo '{RED_TEXT}' && exit 1"),
        expect=RED_TEXT,
    )
    link.write("web/app.js", "let a = 1\n")
    link.entries.append(f"base t1-red {link.commit} {RED_TEXT}")

    _says(link.reds(), 1, "t1-red-red.txt: the tree changed while it ran: web/app.js")


def test_a_suite_overlapping_a_base_red_or_a_control_is_a_violation(link):
    link.base()
    link.control()
    link.suite()
    begun = re.search(
        r"ran (\S+) to", (link.records / "t1-today-red.txt").read_text(encoding="utf-8")
    )
    assert begun
    for name in ("link-api.txt", "link-api.txt.raw.log"):
        path = link.records / name
        text = re.sub(r"ran \S+ to", f"ran {begun[1]} to", path.read_text(encoding="utf-8"))
        path.write_text(text, encoding="utf-8")

    _says(
        link.reds(),
        1,
        "t1-today and link-api overlap",
        "link-api and ctl-t1-check overlap",
    )


def test_a_commit_made_while_a_suite_ran_is_a_note(link):
    git = "git -c user.name=t -c user.email=t@example.invalid"
    _suite_during(link, "link-api", f"echo 'let a = 2' > web/app.js && {git} commit -qam other >&2")

    result = link.reds()

    _says(result, 0, "NOTE: link-api.txt: a commit landed while it ran", "web/app.js")


def test_a_record_without_the_tree_after_its_run_is_a_violation(link):
    link.suite()
    link.edit("link-api.txt", "[evidence-run] after tree unchanged\n", "")

    _says(link.reds(), 1, "link-api.txt: it does not show the tree after its run")


def test_each_red_made_before_the_head_is_named_with_what_changed(link):
    link.plant("t1-old")
    link.write("web/app.js", "let a = 5\n")
    link.commit = link.committed("a fix")
    link.plant("t1-new")

    result = link.reds()

    _says(result, 0, "NOTE: made at", "web/app.js", "t1-old")
    assert "t1-new" not in result.stdout


def test_a_plant_whose_planted_file_changed_since_is_a_violation(link):
    link.plant("t1-old")
    old = link.commit
    link.write(SOURCE, "total = 1\nmore = 0\n")
    link.commit = link.committed("a fix")

    _says(link.reds(), 1, f"t1-old: {SOURCE}, which it planted, changed after {old[:8]}")

    link.entries[0] = f"unclaimed t1-old - {SOURCE} changed; replaced by t1-new"
    link.plant("t1-new")
    _says(link.reds(), 0)


@pytest.mark.parametrize(
    "later",
    ["total = 1  # the seed\n", "# orders\n\ntotal = (\n    1\n)\n"],
)
def test_a_planted_file_changed_only_in_comments_or_layout_is_not_stale(link, later):
    link.plant("t1-old")
    link.write(SOURCE, later)
    link.committed("a comment")

    result = link.reds()

    _says(result, 0)
    assert "which it planted" not in result.stdout


def test_a_planted_file_changed_only_in_docstrings_is_a_note_not_a_violation(link):
    link.write(SOURCE, '"""Orders."""\n\n\ndef total():\n    """One."""\n    return 1\n')
    link.commit = link.committed("a function")
    link.plant("t1-old")
    old = link.commit
    link.write(SOURCE, '"""The orders."""\n\n\ndef total():\n    """The total."""\n    return 1\n')
    link.committed("docstrings")

    _says(
        link.reds(),
        0,
        f"NOTE: t1-old: {SOURCE}, which it planted, changed only in docstrings after {old[:8]}; "
        "if its gate reads them, plant it again at the head",
    )


@pytest.mark.parametrize("later", ["total = 1\nmore = 0\n", "total = (\n"])
def test_a_planted_file_whose_code_changed_or_no_longer_parses_is_stale(link, later):
    link.plant("t1-old")
    old = link.commit
    link.write(SOURCE, later)
    link.committed("a change")

    _says(link.reds(), 1, f"t1-old: {SOURCE}, which it planted, changed after {old[:8]}")


def test_a_copy_plant_whose_planted_file_changed_since_is_a_violation(link):
    link.source()
    link.plant_in_copy()
    link.clean_check()
    link.write(SOURCE, "total = 1\nmore = 0\n")
    link.committed("a fix")

    _says(link.reds(), 1, f"t1-copy: {SOURCE}, which it planted, changed after {link.commit[:8]}")


GATE = "api/tests/test_orders.py"


def _gate_committed(link: Link) -> None:
    link.write(GATE, "def test_total(): ...\n")
    link.commit = link.committed("the gate")


def test_a_plant_whose_gate_changed_since_is_a_violation(link):
    _gate_committed(link)
    link.plant("t1-old", gate=f"{GATE}::test_total")
    old = link.commit
    link.write(GATE, "def test_total(): assert True\n")
    link.committed("a gate fix")

    _says(
        link.reds(),
        1,
        f"t1-old: {GATE}, which its command runs, changed after {old[:8]}; "
        "plant it again at the head",
    )


def test_a_plant_whose_gate_changed_only_in_comments_is_not_stale(link):
    _gate_committed(link)
    link.plant("t1-old", gate=GATE)
    link.write(GATE, "# 3 -> 2: the ceiling history\ndef test_total(): ...\n")
    link.committed("a history line")

    result = link.reds()

    _says(result, 0)
    assert "which its command runs" not in result.stdout


def test_a_gate_outside_python_is_stale_on_any_change(link):
    gate = "api/tests/orders.test.js"
    link.write(gate, "test('total', () => {})\n")
    link.commit = link.committed("the gate")
    link.plant("t1-old", gate=gate)
    old = link.commit
    link.write(gate, "// totals\ntest('total', () => {})\n")
    link.committed("a comment")

    _says(link.reds(), 1, f"t1-old: {gate}, which its command runs, changed after {old[:8]}")


def test_a_plant_whose_gate_stayed_while_another_file_changed_has_a_note_only(link):
    _gate_committed(link)
    link.plant("t1-old", gate=GATE)
    link.write("web/app.js", "let a = 5\n")
    link.committed("a fix")

    _says(link.reds(), 0, "NOTE: made at", "web/app.js", "t1-old")


@pytest.mark.parametrize(
    "gate",
    [
        "tests/test_orders.py:3:1",
        "/app/tests/test_orders.py::test_total",
        "./test_orders.py",
        "docker compose exec app bash -lc 'pytest tests/test_orders.py -q'",
    ],
)
def test_a_gate_named_from_inside_a_container_matches_by_its_end(link, gate):
    _gate_committed(link)
    link.plant("t1-old", gate=gate)
    link.write(GATE, "def test_total(): assert True\n")
    link.committed("a gate fix")

    _says(link.reds(), 1, f"t1-old: {GATE}, which its command runs")


def test_an_absolute_gate_needs_more_than_its_file_name_to_match(link):
    _gate_committed(link)
    link.plant("t1-old", gate="/app/test_orders.py")
    link.write(GATE, "def test_total(): assert True\n")
    link.committed("a gate fix")

    _says(link.reds(), 0, "NOTE: made at", GATE)


def test_a_planted_file_that_the_command_names_is_reported_once(link):
    link.plant("t1-old", gate=SOURCE)
    old = link.commit
    link.write(SOURCE, "total = 1\nmore = 0\n")
    link.committed("a fix")

    _says(link.reds(), 1, f"t1-old: {SOURCE}, which it planted, changed after {old[:8]}")


@pytest.mark.parametrize(
    "title",
    [
        "-t 'web/app.js'",
        "-g web/app.js",
        "--ignore web/app.js",
        "--ignore-glob web/app.js",
        "--deselect web/app.js::test_a",
        "--exclude web/app.js",
    ],
)
def test_the_value_of_a_title_or_exclusion_option_is_not_a_gate(link, title):
    link.plant("t1-old", gate=title)
    link.write("web/app.js", "let a = 5\n")
    link.committed("a fix")

    _says(link.reds(), 0, "NOTE: made at", "web/app.js")


def test_a_base_red_whose_gate_changed_after_it_is_no_violation(link):
    link.base(gate="api/test_new.py")
    link.write("api/test_new.py", "def test(): ...\n")
    link.write(SOURCE, "total = 5\n")
    link.committed("the test and its fix")

    _says(link.reds(), 0, "NOTE: base reds made at", "api/test_new.py", "t1-today")


def test_a_base_red_before_its_fix_has_a_note_of_its_own(link):
    link.base()
    link.write(SOURCE, "total = 5\n")
    link.committed("the fix")

    _says(link.reds(), 0, "NOTE: base reds made at", "api/orders.py", "t1-today")


# reds: the plant itself


def test_a_second_change_beside_the_plant_is_a_violation(link):
    saved = link.scratch / "orders.py"
    shutil.copyfile(link.root / SOURCE, saved)
    link.write(SOURCE, "total = 2\n")
    link.write("web/app.js", "let a = 3\n")
    link.record("t1-plant-diff.txt", "git", "status", "--porcelain")
    link.record("t1-plant-diff.txt", "git", "diff", "--", SOURCE)
    link.red("t1-plant")
    shutil.copyfile(saved, link.root / SOURCE)
    link.write("web/app.js", "let a = 1\n")
    link.record("t1-plant-restored.txt", "cmp", str(saved), SOURCE)
    link.record("t1-plant-restored.txt", "git", "diff", "--exit-code", "--", SOURCE)
    link.entries.append(f"plant t1-plant {link.commit} {RED_TEXT}")

    _says(
        link.reds(),
        1,
        "t1-plant-diff.txt: git status lists api/orders.py, web/app.js; the diff has api/orders.py",
        "t1-plant-red.txt: the tree had api/orders.py, web/app.js; the diff has api/orders.py",
    )


def test_an_empty_diff_is_a_violation(link):
    link.plant()
    link.drop("t1-plant-diff.txt")
    link.record("t1-plant-diff.txt", "git", "status", "--porcelain")
    link.record("t1-plant-diff.txt", "git", "diff", "--", SOURCE)

    _says(link.reds(), 1, "t1-plant-diff.txt: no planted change", total=2)


def test_a_restore_without_a_byte_comparison_is_a_violation(link):
    link.plant()
    link.drop("t1-plant-restored.txt")
    link.record("t1-plant-restored.txt", "git", "diff", "--exit-code", "--", SOURCE)

    _says(link.reds(), 1, "t1-plant-restored.txt: no cmp of api/orders.py")


def test_a_restore_without_an_exit_code_diff_is_a_violation(link):
    link.plant()
    link.drop("t1-plant-restored.txt")
    link.record("t1-plant-restored.txt", "cmp", SOURCE, SOURCE)
    link.record("t1-plant-restored.txt", "git", "diff", "--stat", "--", SOURCE)

    _says(link.reds(), 1, "t1-plant-restored.txt: no git diff --exit-code of api/orders.py")


def test_a_failed_restore_is_a_violation(link):
    link.plant()
    link.write(SOURCE, "total = 2\n")
    link.record("t1-plant-restored.txt", "git", "diff", "--exit-code", "--", SOURCE)
    link.write(SOURCE, "total = 1\n")

    _says(link.reds(), 1, "t1-plant-restored.txt: a run has EXIT=1", total=2)


def test_a_red_that_ran_outside_the_planted_copy_is_a_violation(link):
    link.source()
    link.plant_in_copy(ran_in=link.root)
    link.clean_check()

    _says(link.reds(), 1, "t1-copy-red.txt: the command does not name the copy")


def test_a_red_in_a_copy_with_the_same_prefix_is_a_violation(link):
    link.source()
    other = link.copies / "t1-copy-2"
    other.mkdir()
    link.plant_in_copy(ran_in=other)
    link.clean_check()

    _says(link.reds(), 1, "t1-copy-red.txt: the command does not name the copy")


def test_a_copy_plant_beside_a_dirty_tree_is_a_violation(link):
    link.source()
    link.write("web/app.js", "let a = 9\n")
    link.plant_in_copy()
    link.write("web/app.js", "let a = 1\n")
    link.clean_check()

    _says(link.reds(), 1, *(f"t1-copy-{part}.txt: the shared tree" for part in PARTS))


def test_a_copy_plant_without_the_record_of_its_clean_copy_is_a_violation(link):
    link.source()
    link.plant_in_copy()
    link.clean_check()
    link.entries.pop(0)

    _says(
        link.reds(),
        1,
        "t1-copy: no source line makes",
        "t1-clean: it does not compare",
        "t1-source.txt: not in the list",
    )


def test_a_copy_made_before_a_later_commit_is_a_violation(link):
    link.source()
    link.write("web/app.js", "let a = 2\n")
    link.commit = link.committed("a fix")
    link.plant_in_copy()
    link.clean_check()

    _says(link.reds(), 1, "t1-copy: no source line makes", total=3)


def test_a_clean_copy_made_after_the_plant_is_a_violation(link):
    link.source()
    link.plant_in_copy()
    _moved(link, "t1-source.txt", timedelta(hours=1))
    link.clean_check()

    _says(link.reds(), 1, "t1-copy: its clean copy was made after its diff began")


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("mkdir ", "mkdir -p "),
        ("set -o pipefail; ", ""),
        (" && tar", "; tar"),
        ("git archive COMMIT", "tar -c .gitignore .claude api web"),
        ("git archive COMMIT", "git archive COMMIT ."),
    ],
    ids=["old-directory", "no-pipefail", "semicolon", "no-archive", "paths"],
)
def test_a_clean_copy_that_is_not_made_new_from_git_is_a_violation(link, old, new):
    link.source(change=(old.replace("COMMIT", link.commit), new.replace("COMMIT", link.commit)))
    link.plant_in_copy()
    link.clean_check()

    _says(link.reds(), 1, "t1-source.txt: it does not make")


def test_a_clean_copy_with_a_file_from_outside_git_is_a_violation(link):
    link.write(".local/extra.py", "x = 1\n")
    link.source(change=("git archive ", "git archive --add-file=.local/extra.py "))
    link.plant_in_copy()
    link.clean_check()

    _says(link.reds(), 1, "t1-source.txt: it does not make", total=2)


def test_a_clean_copy_of_another_commit_is_a_violation(link):
    first = link.commit
    link.write("web/app.js", "let a = 2\n")
    link.commit = link.committed("a fix")
    link.source(change=(link.commit, first))
    link.plant_in_copy()
    link.clean_check()

    _says(link.reds(), 1, "t1-source.txt: it does not make", total=2)


def test_a_clean_copy_that_changed_after_it_was_made_is_a_violation(link):
    """A restore copied in the wrong direction: both copies then hold the plant, and agree."""
    link.source()
    link.plant_in_copy(wrong_way=True)
    link.clean_check()

    _says(link.reds(), 1, "t1-clean.txt: EXIT=1, so the clean copy changed")


def test_a_clean_copy_needs_its_check_after_the_last_restore(link):
    link.source()
    link.plant_in_copy("t1-one")
    _says(link.reds(), 1, "no clean line checks")

    link.clean_check()
    _says(link.reds(), 0)

    link.plant_in_copy("t1-two")
    _says(link.reds(), 1, "its clean check began before t1-two was restored")


def _repaired_after_a_failed_check(link: Link) -> None:
    link.source()
    link.plant_in_copy(wrong_way=True)
    link.clean_check()
    second = link.copies / "t1-source-2"
    shutil.copyfile(second / SOURCE, link.clean / SOURCE)
    link.record("t1-clean-2.txt", "diff", "-ruN", "-x", "__pycache__", str(link.clean), str(second))
    link.entries.append(f"clean t1-clean-2 {link.commit} {link.clean}")


def test_a_failed_clean_check_cannot_be_left_off_the_list(link):
    _repaired_after_a_failed_check(link)
    link.entries = [entry for entry in link.entries if not entry.startswith("clean t1-clean ")]

    _says(link.reds(), 1, "t1-clean.txt: not in the list")


def test_a_failed_clean_check_cannot_be_left_off_with_its_second_copy(link):
    link.source()
    link.plant_in_copy(wrong_way=True)
    link.clean_check()
    shutil.copyfile(link.copies / "t1-source-2" / SOURCE, link.clean / SOURCE)
    link.clean_check("t1-clean-2", second="t1-source-3")
    hidden = ("clean t1-clean ", "source t1-source-2 ")
    link.entries = [entry for entry in link.entries if not entry.startswith(hidden)]

    _says(link.reds(), 1, "t1-clean.txt: not in the list", "t1-source-2.txt: not in the list")


def test_a_comparison_that_could_not_run_is_not_a_failed_clean_check(link):
    link.source()
    link.plant_in_copy()
    link.record("t1-typo.txt", "diff", "--no-such-option", str(link.clean), "/nowhere")
    link.clean_check()

    _says(link.reds(), 0)


def test_a_failed_clean_check_is_unclaimed_only_with_the_reds_of_its_copy(link):
    _repaired_after_a_failed_check(link)
    link.entries = [
        "unclaimed t1-clean - the clean copy had changed"
        if entry.startswith("clean t1-clean ")
        else entry
        for entry in link.entries
    ]
    _says(link.reds(), 1, "t1-clean: unclaimed, but t1-copy was made from that copy")

    link.entries = [
        "unclaimed t1-copy - its clean copy had changed" if entry.startswith("copy ") else entry
        for entry in link.entries
    ]
    _says(link.reds(), 0)


def test_a_clean_check_against_a_planted_copy_proves_nothing(link):
    link.source()
    link.plant_in_copy()
    planted = str(link.copies / "t1-copy")
    link.record("t1-clean.txt", "diff", "-ruN", "-x", "__pycache__", str(link.clean), planted)
    link.entries.append(f"clean t1-clean {link.commit} {link.clean}")

    _says(link.reds(), 1, "t1-clean: it does not compare")


COMPARED = "not `diff -ruN <clean copy> <planted copy>`"


@pytest.mark.parametrize(
    "command",
    [
        ("diff", "-u", "{clean}/api/orders.py", "{planted}/api/orders.py"),
        ("diff", "-ruN", "-x", "*.js", "{clean}", "{planted}"),
        ("diff", "-ruNw", "{clean}", "{planted}"),
        ("sh", "-c", "diff -ruN {clean} {planted} | head -20; exit 1"),
        ("bash", "-c", '"$@"; exit 1', "_", "diff", "-ruN", "{clean}", "{planted}"),
        ("sh", "-c", "echo $0 $@; exit 1", "exec", "diff", "-ruN", "{clean}", "{planted}"),
        ("env", "diff", "-ruN", "{clean}", "{planted}"),
        ("echo", "diff", "-ruN", "{clean}", "{planted}"),
        (
            "{docker}",
            "exec",
            "sh",
            "-c",
            '"$@"; exit 1',
            "_",
            "diff",
            "-ruN",
            "{clean}",
            "{planted}",
        ),
    ],
    ids=[
        "one-file",
        "hidden-files",
        "hidden-spaces",
        "shell",
        "shell-words",
        "shell-exec",
        "env",
        "echo",
        "container-shell",
    ],
)
def test_a_copy_diff_that_could_hide_a_change_is_a_violation(link, command):
    link.source()
    link.plant_in_copy(diff=command)
    link.clean_check()

    _says(link.reds(), 1, f"t1-copy-diff.txt: {COMPARED}")


def test_a_diff_inside_a_container_needs_no_shell(link):
    in_container = ("{docker}", "exec", *COMPARE)
    link.source()
    link.plant_in_copy(diff=in_container, restored=in_container)
    link.clean_check()

    _says(link.reds(), 0, "1 copy")


def test_a_copy_diff_that_failed_is_not_a_difference(link):
    link.source()
    link.plant_in_copy()
    link.edit("t1-copy-diff.txt", "EXIT=1", "EXIT=2")
    link.clean_check()

    _says(link.reds(), 1, "t1-copy-diff.txt: diff EXIT=2, not 1")


def test_a_diff_against_a_copy_that_does_not_exist_is_a_violation(link):
    """`diff -N` reads a missing directory as an empty one, and exits 1."""
    link.source()
    link.plant_in_copy(diff=("diff", "-ruN", "{clean}", "/nowhere"))
    link.clean_check()

    _says(
        link.reds(),
        1,
        "t1-copy-restored.txt: it compares other directories than the diff",
        "t1-copy-red.txt: the command does not name the copy /nowhere",
    )


def test_a_difference_that_is_not_text_is_a_violation(link):
    link.source()
    link.plant_in_copy(blob=b"\0\1")
    link.clean_check()

    _says(link.reds(), 1, "t1-copy-diff.txt: a difference without its lines: Binary files")


def test_a_copy_restore_that_hides_its_exit_is_a_violation(link):
    link.source()
    link.plant_in_copy(
        restored=("sh", "-c", "cp /nowhere {planted}/api/orders.py && cmp a b || true")
    )
    link.clean_check()

    _says(link.reds(), 1, f"t1-copy-restored.txt: {COMPARED}")


def test_a_copy_that_is_not_restored_as_a_whole_is_a_violation(link):
    link.source()
    link.plant_in_copy(left_over=True)
    link.clean_check()

    _says(link.reds(), 1, "t1-copy-restored.txt: a run has EXIT=1")


def test_a_copy_restored_against_another_copy_is_a_violation(link):
    link.source()
    shutil.copytree(link.clean, link.copies / "other")
    link.plant_in_copy(restored=("diff", "-ruN", "{clean}", str(link.copies / "other")))
    link.clean_check()

    _says(link.reds(), 1, "t1-copy-restored.txt: it compares other directories than the diff")


# reds: the cause record


def test_a_cause_line_that_the_red_record_lacks_needs_a_cause_record(link):
    link.plant(hidden=True)
    _says(link.reds(), 1, "t1-plant: its red record does not show the matched line")

    raw = link.records / "t1-plant-red.txt.raw.log"
    link.record("t1-plant-cause.txt", "grep", "-anF", "-e", RED_TEXT, str(raw))

    _says(link.reds(), 0)


def test_a_red_line_coloured_inside_shows_its_matched_line(link):
    link.plant(coloured=True)

    assert "\x1b[31m" in (link.records / "t1-plant-red.txt").read_text(encoding="utf-8")
    _says(link.reds(), 0)


def test_a_cause_record_that_shows_only_the_expect_line_is_a_violation(link):
    link.plant(hidden=True)
    raw = link.records / "t1-plant-red.txt.raw.log"
    link.record("t1-plant-cause.txt", "grep", "-anF", "-e", "EXPECT=", str(raw))

    _says(link.reds(), 1, "t1-plant: its red record does not show the matched line")


def test_the_text_of_a_cause_may_look_like_a_file_name(link):
    link.plant(hidden=True)
    raw = link.records / "t1-plant-red.txt.raw.log"
    link.record("t1-plant-cause.txt", "grep", "-anF", "-e", RED_TEXT, str(raw))
    link.record("t1-plant-cause.txt", "grep", "-anF", "-e", "harness.log", str(raw))

    result = link.reds()

    assert "t1-plant: a cause record has EXIT=1" in result.stdout
    assert "is not `grep" not in result.stdout


def test_a_cause_record_that_reads_another_file_is_a_violation(link):
    link.plant(hidden=True)
    other = link.scratch / "other.txt"
    other.write_text(f"{HIDDEN_LINE}\n", encoding="utf-8")
    link.renamed("t1-plant-cause.txt", "grep", "-anF", "-e", RED_TEXT, str(other))

    _says(
        link.reds(),
        1,
        "t1-plant: a cause record is not `grep -anF -e <text>` over the red's own file",
    )


def test_a_cause_grep_may_carry_several_texts(link):
    link.plant(hidden=True)
    raw = link.records / "t1-plant-red.txt.raw.log"
    link.record("t1-plant-cause.txt", "grep", "-anF", "-e", RED_TEXT, "-e", "INFO", str(raw))

    _says(link.reds(), 0)


def test_a_cause_grep_with_a_text_outside_an_e_is_a_violation(link):
    link.plant(hidden=True)
    raw = link.records / "t1-plant-red.txt.raw.log"
    link.renamed("t1-plant-cause.txt", "grep", "-anF", "-e", RED_TEXT, "INFO", str(raw))

    assert "is not `grep -anF -e <text>` over the red's own file" in link.reds().stdout


def test_a_cause_run_again_may_open_with_a_busy_check(link):
    rerun = ("sh", "-c", f"echo '{HIDDEN_LINE}' && exit 1")
    link.plant(hidden=True, cause=(("sh", "-c", "echo FREE"), rerun))

    _says(link.reds(), 0)


def test_a_cause_run_again_that_ends_green_is_a_violation(link):
    rerun = ("sh", "-c", f"echo '{HIDDEN_LINE}' && exit 1")
    link.plant(hidden=True, cause=(rerun, ("sh", "-c", "echo FREE")))

    _says(link.reds(), 1, "t1-plant: the cause was run again and did not go red")


def test_a_cause_that_was_run_again_after_the_restore_is_a_violation(link):
    link.plant()
    link.record("t1-plant-cause.txt", "sh", "-c", f"echo '{RED_TEXT}' && exit 1")

    _says(link.reds(), 1, "t1-plant: the cause was run again after the restore")


# reds: controls and suites


def test_a_crash_is_not_a_difference(link):
    link.record(
        "ctl-t1-check.txt",
        *("python3", "-c", "raise SystemError('2 files differ')"),
        expect="files differ",
    )
    link.entries.append(f"control ctl-t1-check {link.commit} files differ")

    _says(link.reds(), 1, "ctl-t1-check.txt: the command crashed")


def test_a_control_must_have_its_own_exit(link):
    link.record(
        "ctl-t1-check.txt",
        "sh",
        "-c",
        "echo 'usage: files differ' && exit 2",
        expect="files differ",
    )
    link.entries.append(f"control ctl-t1-check {link.commit} files differ")
    _says(link.reds(), 1, "ctl-t1-check.txt: EXIT=2, not the 1 of a difference")

    link.entries[-1] = f"control:2 ctl-t1-check {link.commit} files differ"
    _says(link.reds(), 0, "1 control")


def test_a_control_without_a_red_text_is_a_violation(link):
    link.record("ctl-t1-check.txt", "sh", "-c", "echo '2 files differ' && exit 1")
    link.entries.append(f"control ctl-t1-check {link.commit} files differ")

    _says(link.reds(), 1, "ctl-t1-check.txt: no EXPECT line")


def test_a_red_suite_listed_as_green_is_a_violation_and_listed_as_red_is_not(link):
    command = ("sh", "-c", "echo '1 failed' && exit 1")
    link.record("link-web.txt", *command)
    link.entries.append(f"suite link-web {link.commit} sh -c \"echo '1 failed' && exit 1\"")
    _says(link.reds(), 1, "link-web.txt: EXIT=1")

    link.entries[-1] = link.entries[-1].replace("suite ", "suite-red ", 1)
    _says(link.reds(), 0)


def test_a_suite_with_another_command_is_a_violation(link):
    link.suite()
    link.entries[-1] = f"suite link-api {link.commit} sh -c 'echo everything'"

    _says(link.reds(), 1, "link-api.txt: another command")


def test_a_dirty_tree_is_a_note_for_a_green_suite_and_a_violation_for_a_red_one(link):
    """`run` judges a green suite by its own paths. Nothing else judges a red one."""
    link.write("web/app.js", "let a = 9\n")
    link.suite()
    link.record("link-web.txt", "sh", "-c", "exit 1")
    link.write("web/app.js", "let a = 1\n")
    _says(link.reds("--prefix", "link-api"), 0, "NOTE: link-api.txt: its tree had changes")

    link.entries.append(f"suite-red link-web {link.commit} sh -c 'exit 1'")

    _says(link.reds(), 1, "link-web.txt: its tree had changes in web/app.js")


# reds: the check could not run


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        (None, "names nothing to check"),
        ("# only a comment", "names nothing to check"),
        ("plant t1-plant", "line 1"),
        ("seed t1-plant abc1234 text", "unknown kind"),
        ("plant ../t1-plant abc1234 text", "not a record name"),
        ("plant t1-plant 1234567 text", "not a commit"),
    ],
    ids=["empty", "comment", "short", "kind", "path", "commit"],
)
def test_a_list_that_cannot_be_checked_exits_2(link, entry, message):
    link.entries = [] if entry is None else [entry]

    _says(link.reds(), 2, "NOT CHECKED", message)


def test_a_name_listed_twice_exits_2(link):
    link.plant()
    link.entries *= 2

    _says(link.reds(), 2, "twice")


def test_a_missing_list_or_record_directory_exits_2(link):
    link.plant()
    missing = str(link.root / "nowhere")

    records = link.check("reds", "--records", missing, "--list", str(link.list))
    list_file = link.check("reds", "--records", str(link.records), "--list", missing)

    assert (records.returncode, list_file.returncode) == (2, 2)


def test_a_prefix_that_matches_nothing_exits_2(full):
    _says(full.reds("--prefix", "t9-"), 2, "names nothing to check")


def test_a_wrong_call_exits_2(link):
    assert link.check("reds").returncode == 2
    assert link.check("nothing").returncode == 2


def test_outside_a_repo_the_check_exits_2(tmp_path):
    result = subprocess.run(
        ["bash", str(BIN / "evidence-check"), "reds", "--records", ".", "--list", "x"],
        cwd=tmp_path,
        capture_output=True,
        timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
        check=False,
    )

    assert result.returncode == 2


def test_the_head_of_the_notes_must_be_given_and_exist(full):
    assert full.check("reds", *full.lists()).returncode == 2
    _says(full.check("reds", *full.lists(), "--head", "1234567"), 2, "not a commit")


# run: one record that stands for a run


def _run(link: Link, *args: str, command: str = SUITE_COMMAND, commit: str = "HEAD"):
    record = str(link.records / "base-api.txt")
    return link.check("run", record, "--commit", commit, "--command", command, *args)


def test_a_record_counts_while_its_inputs_are_the_same(link):
    link.record("base-api.txt", *SUITE)
    link.write("web/app.js", "let a = 2\n")
    link.committed("another layer")

    _says(_run(link, "--path", "api"), 0, "OK")
    _says(_run(link, "--path", "HEAD:api"), 0, "OK")
    _says(_run(link, "--path", "api", "--path", "web"), 1, "web differs")
    _says(_run(link, "--path", "HEAD:web"), 1, "web differs")
    _says(_run(link, "--path", "./"), 1, "./ differs")


def test_a_record_that_failed_or_ran_something_else_does_not_count(link):
    link.record("base-api.txt", "sh", "-c", "exit 1")
    _says(_run(link, "--path", "api", command="sh -c 'exit 1'"), 1, "EXIT=1")

    link.drop("base-api.txt")
    link.record("base-api.txt", "sh", "-c", "echo '2 passed'")
    _says(_run(link, "--path", "api"), 1, "another command")


def test_a_dirty_path_spoils_only_the_records_that_read_it(link):
    link.write("web/app.js", "let a = 2\n")
    link.record("base-api.txt", *SUITE)
    link.write("web/app.js", "let a = 1\n")

    _says(_run(link, "--path", "api"), 0)
    _says(_run(link, "--path", "web"), 1, "web/app.js")


def test_a_path_outside_the_recorded_porcelain_is_not_proven_clean(link):
    link.write(".claude/harness.toml", '[evidence]\nkey_paths = ["api"]\n')
    link.committed("a narrower key")
    link.record("base-api.txt", *SUITE)

    _says(_run(link, "--path", "web"), 1, "does not cover web")


def test_a_record_whose_paths_changed_during_the_run_does_not_count(link):
    action = f"echo 'total = 3' > {SOURCE}"
    link.record("base-api.txt", "sh", "-c", action)
    link.write(SOURCE, "total = 1\n")
    command = shlex.join(["sh", "-c", action])

    _says(_run(link, "--path", "api", command=command), 1, "api/orders.py")
    _says(_run(link, "--path", "web", command=command), 0)


def test_a_commit_to_the_paths_during_the_run_spoils_the_record(link):
    git = "git -c user.name=t -c user.email=t@example.invalid"
    action = f"echo 'let a = 2' > web/app.js && {git} commit -qam other >&2"
    link.record("base-api.txt", "sh", "-c", action)
    command = shlex.join(["sh", "-c", action])

    began_at = {"command": command, "commit": link.commit}
    _says(_run(link, "--path", "api", **began_at), 0)
    _says(_run(link, "--path", "web", **began_at), 1, "web differs")


def test_a_record_without_the_tree_after_its_run_does_not_count(link):
    link.record("base-api.txt", *SUITE)
    link.edit("base-api.txt", "[evidence-run] after tree unchanged\n", "")

    _says(_run(link, "--path", "api"), 1, "it does not show the tree after its run")


@pytest.mark.parametrize("path", ["nowhere", "", "HEAD:"])
def test_a_path_that_is_not_in_git_cannot_be_checked(link, path):
    link.record("base-api.txt", *SUITE)

    _says(_run(link, "--path", path), 2, "NOT CHECKED")


def test_a_dirty_path_now_means_the_record_does_not_describe_the_tree(link):
    link.record("base-api.txt", *SUITE)
    link.write(SOURCE, "total = 5\n")

    _says(_run(link, "--path", "api"), 1, "the tree has changes now: api/orders.py")


def test_the_environment_must_be_the_same_and_freshly_read(link):
    environment = ("sh", "-c", "cat .local/environment")
    link.write(".local/environment", "image sha256:1 container abc\n")
    link.record("base-api.txt", *environment)
    link.record("base-api.txt", *SUITE)
    now = str(link.records / "env.txt")

    link.record("env.txt", *environment)
    _says(_run(link, "--path", "api", "--env", now), 0)

    link.drop("env.txt")
    link.write(".local/environment", "image sha256:2 container abc\n")
    link.record("env.txt", *environment)
    _says(_run(link, "--path", "api", "--env", now), 1, "the environment differs")


def test_a_record_without_its_environment_does_not_count(link):
    link.record("base-api.txt", *SUITE)
    link.record("env.txt", "echo", "image sha256:1")

    result = _run(link, "--path", "api", "--env", str(link.records / "env.txt"))

    _says(result, 1, "does not record the environment")


@pytest.mark.parametrize("command", [("false",), ("true",)], ids=["failed", "printed-nothing"])
def test_an_environment_that_could_not_be_read_exits_2(link, command):
    link.record("base-api.txt", *command)
    link.record("base-api.txt", *SUITE)
    link.record("env.txt", *command)

    result = _run(link, "--path", "api", "--env", str(link.records / "env.txt"))

    _says(result, 2, "NOT CHECKED")


def _moved(link: Link, name: str, by: timedelta) -> None:
    for file in (name, f"{name}.raw.log"):
        path = link.records / file

        def shifted(match: re.Match[str]) -> str:
            stamp = datetime.fromisoformat(match[0]) + by
            return stamp.isoformat(timespec="milliseconds").replace("+00:00", "Z")

        text = path.read_text(encoding="utf-8")
        path.write_text(re.sub(r"\d{4}-\d\d-\d\dT[\d:.]+Z", shifted, text), encoding="utf-8")


def test_an_environment_read_long_ago_or_before_the_suite_exits_2(link):
    link.record("base-api.txt", "echo", "image sha256:1")
    link.record("base-api.txt", *SUITE)
    link.record("env.txt", "echo", "image sha256:1")
    env = ("--env", str(link.records / "env.txt"))

    _moved(link, "env.txt", -timedelta(hours=1))
    _says(_run(link, "--path", "api", *env), 2, "read it again")

    _moved(link, "base-api.txt", -timedelta(hours=2))
    _says(_run(link, "--path", "api", *env), 2, "read it again")


def test_a_run_from_another_day_does_not_count_for_a_suite_that_reads_the_date(link):
    link.record("base-api.txt", *SUITE)
    today = datetime.now(UTC).date()
    _says(_run(link, "--path", "api", "--same-day"), 0)

    _moved(link, "base-api.txt", -timedelta(days=1))

    assert datetime.now(UTC).date() == today
    _says(_run(link, "--path", "api"), 0)
    _says(_run(link, "--path", "api", "--same-day"), 1, "another UTC day")


def test_a_missing_record_cannot_be_checked(link):
    _says(_run(link, "--path", "api"), 2, "NOT CHECKED")


# built: the files git gets


def test_the_built_files_equal_their_records(full):
    full.build()

    _says(full.built(), 0, "OK")


def test_a_changed_byte_in_a_built_file_is_a_violation(full):
    full.build()
    reds = full.git_files / "reds.txt"
    reds.write_text(reds.read_text().replace(RED_TEXT, "assert 1 == 3", 1))

    _says(full.built(), 1, "reds.txt: build 1 differs from its records")


def test_a_record_that_changed_after_the_build_is_a_violation(full):
    full.build()
    full.record("link-api.txt", *SUITE)

    _says(full.built(), 1, "link-suites.txt: build 1 differs from its records")


def test_a_red_left_out_of_the_build_is_a_violation(full):
    full.build()
    full.plant("t2-plant")

    _says(full.built(), 1, "reds.txt: the records are not the list's")


def test_records_in_another_order_are_a_violation(full):
    full.build()
    full.entries = [full.entries[1], full.entries[0], *full.entries[2:]]

    _says(full.built(), 1, "reds.txt: the records are not the list's")


def test_text_outside_a_build_is_a_violation(full):
    full.build()
    with (full.git_files / "reds.txt").open("a") as stream:
        stream.write("one more line\n")

    _says(full.built(), 1, "reds.txt: text outside any build")


def test_a_failed_build_is_a_violation(full):
    full.build()
    (full.git_files / "reds.txt").unlink()
    listed = full.check("files", *full.lists(), "--kind", "reds").stdout.split()
    full.record("reds.txt", "cat", *listed, "/nowhere", into=full.git_files)

    _says(full.built(), 1, "reds.txt: build 1 failed")


def test_a_build_with_another_command_is_a_violation(full):
    full.build()
    (full.git_files / "reds.txt").unlink()
    full.record("reds.txt", "head", str(full.records / "t1-plant-red.txt"), into=full.git_files)

    _says(full.built(), 1, "reds.txt: build 1 is not a cat of records")


def test_a_suites_pattern_other_than_the_waves_is_a_violation(full):
    full.build()

    _says(full.built("--suites-pattern", "EXIT="), 1, "another pattern")


def test_a_missing_built_file_is_a_violation_while_the_list_has_its_records(full):
    full.build()
    (full.git_files / "reds.txt").unlink()

    _says(full.built(), 1, "reds.txt: missing")


def test_the_close_only_adds_lines(full):
    full.build()
    link_end = full.committed("docs(evidence)")
    full.suite("close-api")
    listed = full.check("files", *full.lists(), "--kind", "suites", "--prefix", "close-")
    full.record(
        "link-suites.txt", "grep", "-aHE", PATTERN, *listed.stdout.split(), into=full.git_files
    )
    _says(full.built("--committed", link_end), 0)

    for name in ("reds.txt", "link-suites.txt"):
        (full.git_files / name).unlink()
        (full.git_files / f"{name}.raw.log").unlink()
    full.build()
    _says(
        full.built("--committed", link_end), 1, "link-suites.txt: does not only add lines", total=2
    )


def _replanted_after_the_evidence_commit(full: Link) -> str:
    full.build()
    link_end = full.committed("docs(evidence)")
    full.write(SOURCE, "total = 1\nmore = 0\n")
    full.commit = full.committed("a fix")
    full.entries = [
        f"unclaimed {name} - {SOURCE} changed; replaced by t1-new"
        if (name := entry.split()[1]) in ("t1-plant", "t1-copy")
        else entry
        for entry in full.entries
    ]
    full.plant("t1-new")
    return link_end


def _appended(full: Link, *names: str) -> None:
    paths = [str(full.records / f"{name}.txt") for name in names]
    full.record("reds.txt", "cat", *paths, into=full.git_files)


def test_a_red_planted_again_after_the_evidence_commit_keeps_its_old_build(full):
    link_end = _replanted_after_the_evidence_commit(full)
    _appended(full, *(f"t1-new-{part}" for part in PARTS))

    _says(full.built("--committed", link_end), 0)
    _says(full.built(), 1, "reds.txt: the records are not the list's", "t1-plant-diff", total=1)


def test_an_unclaimed_red_in_a_build_after_the_evidence_commit_is_a_violation(full):
    link_end = _replanted_after_the_evidence_commit(full)
    _appended(full, *(f"t1-{red}-{part}" for red in ("plant", "new") for part in PARTS))

    _says(
        full.built("--committed", link_end),
        1,
        "reds.txt: the records are not the list's",
        "not listed: t1-plant-diff, t1-plant-red, t1-plant-restored",
        total=1,
    )


def test_the_record_of_a_clean_copy_goes_into_the_reds(full):
    listed = full.check("files", *full.lists(), "--kind", "reds").stdout

    assert "t1-source.txt" in listed


def test_a_commit_without_the_built_files_cannot_be_compared(full):
    full.build()

    _says(full.built("--committed", full.commit), 2, "has neither built file")


def test_a_commit_that_does_not_exist_cannot_be_checked(full):
    full.build()

    _says(full.built("--committed", "1234567"), 2, "NOT CHECKED")


@pytest.mark.parametrize(
    ("private", "kind"),
    [
        ("owner.name@mail.example.com", "an email address"),
        ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln", "a token"),
        ("postgresql://app:hunter2@db:5432/shop", "a URL with a password"),
        ("-----BEGIN OPENSSH PRIVATE KEY-----", "a private key"),
        ("customer: Smith", "the repo's pattern"),
        ("/home/someone/projects/shop", "a home path"),
        ("/Users/someone/shop", "a home path"),
        (f"CHROME_BIN={HOME}/.cache/chrome", "a home path"),
        (f"/tmp/pytest-of-{ACCOUNT}/x", "the account name"),
        pytest.param(f"OWNER={UID}:{UID}", "the host uid", marks=NOT_ROOT),
        pytest.param(f"uid={UID}({ACCOUNT}x)", "the host uid", marks=NOT_ROOT),
        pytest.param(f"/tmp/claude-{UID}/scratch", "the host uid", marks=NOT_ROOT),
        pytest.param(f"/run/user/{UID}/bus", "the host uid", marks=NOT_ROOT),
    ],
)
def test_private_data_is_a_violation_and_is_not_printed(full, private, kind):
    full.write(
        ".claude/harness.toml",
        '[evidence]\nkey_paths = ["api", "./"]\nprivate_patterns = ["customer: \\\\w+"]\n',
    )
    full.commit = full.committed("patterns")
    full.red("t3-leak", text=f"{RED_TEXT} {private}")
    full.entries.append(f"base t3-leak {full.commit} {RED_TEXT}")
    full.build()

    result = full.built()

    assert result.returncode == 1
    found = result.stdout.splitlines()[1:]
    assert found
    assert all(f" looks like {kind}" in line for line in found)
    assert private not in result.stdout


def test_private_data_in_a_red_is_a_violation_of_reds_before_any_build(full):
    full.red("t3-leak", text=f"{RED_TEXT} {HOME}/.cache")
    full.entries.append(f"base t3-leak {full.commit} {RED_TEXT}")

    result = full.reds()

    assert result.returncode == 1, result.stdout
    found = result.stdout.split("\nNOTE:")[0].splitlines()[1:]
    assert found
    assert all("t3-leak-red.txt: line " in line for line in found)
    assert all(line.endswith(" looks like a home path") for line in found)
    assert HOME not in result.stdout


def test_an_unclaimed_red_is_not_scanned_by_reds(full):
    full.red("t3-leak", text=f"{RED_TEXT} {HOME}/.cache")
    full.entries.append("unclaimed t3-leak - it printed a home path; replaced by nothing")

    _says(full.reds(), 0)


@pytest.mark.parametrize(
    "text",
    [f"{ACCOUNT}s and more", f"uid={UID}0", "users: 3", f"/srv/wave-test-homes/{UID}x"],
    ids=["longer-word", "longer-number", "no-uid", "longer-home"],
)
def test_what_only_resembles_the_host_is_not_private(full, text):
    full.red("t3-near", text=f"{RED_TEXT} {text}")
    full.entries.append(f"base t3-near {full.commit} {RED_TEXT}")
    full.build()

    _says(full.built(), 0)


def test_an_allowed_match_is_not_private(full):
    full.write(
        ".claude/harness.toml",
        '[evidence]\nkey_paths = ["api", "./"]\nprivate_allow = ["[a-z]+@example\\\\.com"]\n',
    )
    full.commit = full.committed("patterns")
    full.red("t3-mail", text=f"{RED_TEXT} user@example.com")
    full.entries.append(f"base t3-mail {full.commit} {RED_TEXT}")
    full.build()

    _says(full.built(), 0)


@pytest.mark.parametrize("value", ['["("]', '"text"', "[1]"], ids=["regex", "text", "number"])
def test_a_broken_private_pattern_cannot_be_checked(full, value):
    full.build()
    full.write(".claude/harness.toml", f"[evidence]\nprivate_patterns = {value}\n")

    _says(full.built(), 2, "private_patterns")


# sample: the reds a final audit reads again


def test_the_sample_is_fixed_by_the_head_and_the_list(link):
    for n in range(20):
        link.red(f"t1-red-{n}")
        link.entries.append(f"base t1-red-{n} {link.commit} {RED_TEXT}")
    link.red("t2-only")
    link.entries.append(f"base t2-only {link.commit} {RED_TEXT}")

    def sample(prefix: str) -> list[str]:
        result = link.check("sample", *lists, "--head", link.git("rev-parse", "HEAD"))
        assert result.returncode == 0, result.stdout
        return [line for line in result.stdout.split() if line.startswith(prefix)]

    lists = (*link.lists(), "--prefix", "t1-")
    first = sample("t1-")
    assert len(first) == 4
    assert sample("t1-") == first

    link.write("web/app.js", "let a = 2\n")
    link.committed("another head")
    assert sample("t1-") != first

    lists = (*link.lists(), "--prefix", "t2-")
    assert sample("t2-") == ["t2-only"]


def test_a_sample_is_never_smaller_than_three(link):
    for n in range(5):
        link.red(f"t1-red-{n}")
        link.entries.append(f"base t1-red-{n} {link.commit} {RED_TEXT}")

    result = link.check("sample", *link.lists(), "--prefix", "t1-", "--head", link.commit)

    assert len(result.stdout.split()) == 3


def test_a_sample_of_nothing_exits_2(full):
    _says(
        full.check("sample", *full.lists(), "--prefix", "t9-", "--head", full.commit),
        2,
        "NOT CHECKED",
    )


def test_a_sample_takes_its_share_and_floor_from_the_call(link):
    for n in range(12):
        link.red(f"t1-red-{n}")
        link.entries.append(f"base t1-red-{n} {link.commit} {RED_TEXT}")
    lists = (*link.lists(), "--prefix", "t1-", "--head", link.commit)

    assert len(link.check("sample", *lists).stdout.split()) == 3
    assert len(link.check("sample", *lists, "--share", "1/3", "--floor", "4").stdout.split()) == 4
    assert len(link.check("sample", *lists, "--share", "0.5").stdout.split()) == 6
    refused = link.check("sample", *lists, "--share", "3")
    assert refused.returncode == 2
    assert "3 is not between 0 and 1" in refused.stderr


# mutation: the tool's run, and the survivors it left on the changed lines


def test_a_mutation_record_is_a_finished_run_at_its_commit(link):
    link.record("t1-mutation.txt", "sh", "-c", "echo 'Mutation score 80' && exit 0")
    link.entries.append(f"mutation t1-mutation {link.commit} web/app.js")

    result = link.reds()

    assert result.returncode == 0, result.stdout
    assert result.stdout.startswith("OK: 1 mutation")


def test_a_mutation_run_that_did_not_finish_is_a_violation(link):
    link.record("t1-mutation.txt", "sh", "-c", "echo crashed && exit 1")
    link.entries.append(f"mutation t1-mutation {link.commit} web/app.js")

    _says(link.reds(), 1, "t1-mutation.txt: EXIT=1, so the run did not finish")


def _mutation_report(link, *mutants: tuple[int, str]) -> str:
    report = {
        "schemaVersion": "2",
        "files": {
            "app.js": {
                "language": "javascript",
                "source": "",
                "mutants": [
                    {
                        "id": str(n),
                        "mutatorName": "ConditionalExpression",
                        "replacement": "true",
                        "status": status,
                        "location": {
                            "start": {"line": line, "column": 1},
                            "end": {"line": line, "column": 5},
                        },
                    }
                    for n, (line, status) in enumerate(mutants)
                ],
            }
        },
    }
    link.write("web/reports/mutation.json", json.dumps(report))
    return str(link.root / "web/reports/mutation.json")


def test_survivors_on_changed_lines_are_violations_and_accepted_ones_are_named(link):
    base = link.commit
    link.write("web/app.js", "let a = 2\nlet b = 3\nlet c = 4\n")
    head = link.committed("the task")
    mutants = ((1, "Survived"), (2, "Killed"), (3, "NoCoverage"), (9, "Survived"))
    report = _mutation_report(link, *mutants)
    common = ("mutation", "--report", report, "--root", "web", "--base", base, "--head", head)

    result = link.check(*common)
    assert result.returncode == 1, result.stdout
    assert "web/app.js:1 Survived ConditionalExpression: true" in result.stdout
    assert "web/app.js:3 NoCoverage" in result.stdout
    assert "web/app.js:9" not in result.stdout
    assert "web/app.js:2" not in result.stdout

    accepted = link.check(*common, "--accept", "web/app.js:1", "--accept", "web/app.js:3")
    assert accepted.returncode == 0, accepted.stdout
    assert "accepted web/app.js:1 Survived" in accepted.stdout
    assert accepted.stdout.rstrip().endswith("changed")


def test_a_report_over_files_the_range_did_not_change_is_not_checked(link):
    base = link.commit
    link.write(SOURCE, "total = 5\n")
    head = link.committed("elsewhere")
    report = _mutation_report(link, (1, "Survived"))

    _says(
        link.check("mutation", "--report", report, "--root", "web", "--base", base, "--head", head),
        2,
        "no file of the report changed",
    )


def test_a_file_that_is_not_a_report_is_not_checked(link):
    link.write("web/reports/mutation.json", "[]")
    report = str(link.root / "web/reports/mutation.json")

    _says(
        link.check("mutation", "--report", report, "--base", link.commit, "--head", link.commit),
        2,
        "not a mutation-testing report",
    )
