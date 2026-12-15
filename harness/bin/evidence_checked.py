#!/usr/bin/env python3
"""Usage: evidence-run --check <key> [--copy <directory>] <file> [<file argument>...]
       evidence_checked.py --guard <command...>
       evidence_checked.py --cause <file> <command...>

A check is a command of `[evidence.checks.<key>]` in harness.toml, run as written. Its record
holds the busy check when the check is a suite or a red, then the environment command, then the
check, each its own run. A check whose argv holds `{copy}` runs in a code copy: `--copy` names
it, and every `{copy}` becomes that directory. `--guard` refuses a raw command that runs a
program of `[evidence] checked_programs`: those run only through their key, or with
`evidence-run --raw`. It exits 3 on a refusal, because Python itself exits 1 when it cannot start.
`--cause` judges a run into `<red>-cause.txt`, which `evidence-check reds` reads as the cause of
`<red>-red.txt`: it exits 3 on a refusal and 4 for a run of the red again, which must go red.
"""

import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks"))
import repo_config
from evidence_expect import literal
from evidence_key import TreeKey, key_paths
from evidence_record import READERS, is_cause_grep

BIN = Path(__file__).resolve().parent
REFUSED = 2
GUARD_REFUSED = 3
CAUSE_RUN_AGAIN = 4
NAME = re.compile(r"[\w.-]+")
COPY = "{copy}"
COPY_DIRECTORY = re.compile(r"(?:/[\w.-]+)+")
PART_SUFFIXES = ("-diff", "-red", "-cause", "-restored", "-env")
SUITE_PREFIXES = ("base-", "link-", "close-")
SHELLS = frozenset({"sh", "bash", "dash", "ash", "zsh", "busybox", "env"})
SHELL_SCRIPT_FLAG = re.compile(r"-[a-z]*c[a-z]*")
CLEAN = "[evidence-run] porcelain clean"


class Refused(Exception):
    """The check did not run, and nothing was written."""


@dataclass(frozen=True)
class Check:
    key: str
    argv: tuple[str, ...]
    files: str | None
    suite: bool
    busy: bool

    @property
    def in_copy(self) -> bool:
        return any(COPY in word for word in self.argv)

    @classmethod
    def read(cls, key: str, table: object) -> "Check":
        if not isinstance(table, dict):
            raise Refused(f"[evidence.checks.{key}] is not a table")
        argv, files = table.get("argv"), table.get("files")
        suite, busy = table.get("suite", False), table.get("busy", table.get("suite", False))
        if not (isinstance(argv, list) and argv and all(isinstance(word, str) for word in argv)):
            raise Refused(f"[evidence.checks.{key}] argv is not a list of words")
        if files is not None and not isinstance(files, str):
            raise Refused(f"[evidence.checks.{key}] files is not a directory")
        if not isinstance(suite, bool) or not isinstance(busy, bool):
            raise Refused(f"[evidence.checks.{key}] suite and busy are true or false")
        return cls(key, tuple(argv), files, suite, busy)

    def command(self, root: Path, arguments: list[str], copy: str | None) -> list[str]:
        if arguments and self.files is None:
            raise Refused(f"{self.key} takes no arguments; it runs as written")
        for argument in arguments:
            self._check_argument(root, argument)
        return [*self._argv_in(copy), *arguments]

    def _argv_in(self, copy: str | None) -> list[str]:
        if not self.in_copy:
            if copy is not None:
                raise Refused(f"{self.key} has no {COPY} in its argv; it runs in the tree")
            return list(self.argv)
        if copy is None:
            raise Refused(f"{self.key} runs in a code copy: --copy <directory>")
        if not COPY_DIRECTORY.fullmatch(copy) or ".." in PurePosixPath(copy).parts:
            raise Refused(f"{copy} is not an absolute directory of plain names, without ..")
        return [word.replace(COPY, copy) for word in self.argv]

    def _check_argument(self, root: Path, argument: str) -> None:
        path = argument.split("::", 1)[0]
        pure = PurePosixPath(path)
        if argument.startswith("-") or not path or pure.is_absolute() or ".." in pure.parts:
            raise Refused(f"{argument} is not a path under {self.files}/; flags are the table's")
        if not (root / (self.files or "") / path).exists():
            raise Refused(f"{self.files}/{path} does not exist")


class CheckTable:
    def __init__(self, config: dict) -> None:
        self._evidence = repo_config.section(config, "evidence")

    def check(self, key: str) -> Check:
        checks = self._evidence.get("checks", {})
        if not isinstance(checks, dict) or key not in checks:
            known = ", ".join(sorted(checks)) if isinstance(checks, dict) else ""
            raise Refused(f"no check {key} in [evidence.checks]; the keys: {known or 'none'}")
        return Check.read(key, checks[key])

    def step(self, name: str) -> list[str]:
        argv = self._evidence.get(name)
        if not (isinstance(argv, list) and argv and all(isinstance(word, str) for word in argv)):
            raise Refused(f"[evidence] {name} is not a list of words")
        return argv

    def refusal(self, argv: list[str]) -> str | None:
        programs = self._evidence.get("checked_programs", [])
        if not isinstance(programs, list):
            return None
        found = sorted({Path(word).name for word in self._words(argv)} & set(programs))
        if not found:
            return None
        return (
            f"{', '.join(found)} runs only through a check: evidence-run --check <key> <file>; "
            "the keys are [evidence.checks] in .claude/harness.toml"
        )

    def _words(self, argv: list[str]) -> list[str]:
        words = list(argv)
        for at, word in enumerate(argv):
            if Path(word).name not in SHELLS:
                continue
            for index, flag in enumerate(argv[at + 1 :], at + 1):
                if not flag.startswith("-"):
                    break
                if SHELL_SCRIPT_FLAG.fullmatch(flag) and index + 1 < len(argv):
                    words += self._words(self._tokens(argv[index + 1]))
                    break
        return words

    @staticmethod
    def _tokens(script: str) -> list[str]:
        lexer = shlex.shlex(script, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        try:
            return list(lexer)
        except ValueError:
            return script.split()


class RecordName:
    def __init__(self, file: Path, check: Check, expect: str | None) -> None:
        self.file = file
        self.name = file.name.removesuffix(".txt")
        self._check = check
        self._expect = expect

    def validate(self) -> None:
        if not self.file.name.endswith(".txt"):
            raise Refused(f"{self.file.name}: a record is a .txt file")
        if not NAME.fullmatch(self.name) or self.name.startswith("."):
            raise Refused(f"{self.name} is not a record name")
        if self.file.exists() or self.file.with_name(f"{self.file.name}.raw.log").exists():
            raise Refused(f"{self.file.name} exists: a run that is repeated gets a new name")
        if self._expect is not None and not self.name.endswith("-red"):
            raise Refused(f"{self.name}: a run with a red text is <red>-red.txt")
        red = self.name.removesuffix("-red") if self._expect is not None else self.name
        if red.endswith(PART_SUFFIXES):
            raise Refused(f"{self.name}: {', '.join(PART_SUFFIXES)} name another record's part")
        if not self._check.suite and self.name.startswith(SUITE_PREFIXES):
            raise Refused(
                f"{self.name}: {', '.join(SUITE_PREFIXES)} name suite records, "
                f"and {self._check.key} is no suite"
            )


class CauseRecord:
    SUFFIX = "-cause.txt"

    def __init__(self, file: Path, argv: list[str]) -> None:
        self._file = file
        self._argv = argv
        self._red = file.with_name(file.name.removesuffix(self.SUFFIX) + "-red.txt")

    def refusal(self) -> str | None:
        name, red = self._file.name, self._red.name
        if not self._red.exists():
            return f"{name} is the cause record of {red}, which does not exist"
        if self.runs_the_red_again() or is_cause_grep(self._argv, red):
            return None
        return (
            f"{name} is the cause record of {red}: `grep -anF -e <text> {red}` (or its raw log), "
            "or the red run again; another record takes another name"
        )

    def runs_the_red_again(self) -> bool:
        return Path(self._argv[0]).name not in READERS


class CheckedRun:
    def __init__(self, root: Path, table: CheckTable, check: Check, record: RecordName) -> None:
        self._root = root
        self._table = table
        self._check = check
        self._record = record
        self._expect = os.environ.get("EVIDENCE_EXPECT") or None
        self._fixed = os.environ.get("EVIDENCE_EXPECT_FIXED") == "1"
        self._command: list[str] = []

    def refuse_a_dirty_tree(self, config: dict) -> None:
        if self._expect is not None:
            return
        key = TreeKey(self._root, key_paths(config), self._record.file).lines()
        if key[1:] != [CLEAN]:
            changed = [line.removeprefix("[evidence-run] porcelain ") for line in key[1:]]
            raise Refused(
                f"the tree has changes ({'; '.join(changed)}): commit first, "
                "a check counts only at a commit"
            )

    def run(self, command: list[str]) -> int:
        self._command = command
        steps = [self._table.step("environment")]
        if self._check.busy or self._expect is not None:
            steps.insert(0, self._table.step("busy_check"))
        for step in steps:
            status = self._raw(step, expect=False)
            if status != 0:
                print(f"STOPPED: {step[0]} exited {status}, so {self._check.key} did not run")
                print(f"records.list: unclaimed {self._red_name()} - stopped by {step[0]}")
                return status
        status = self._raw(command, expect=True)
        print(f"records.list: {self._entry(status)}")
        return status

    def _raw(self, argv: list[str], *, expect: bool) -> int:
        env = {
            key: value
            for key, value in os.environ.items()
            if expect or key not in ("EVIDENCE_EXPECT", "EVIDENCE_EXPECT_FIXED")
        }
        return subprocess.run(
            ["bash", str(BIN / "evidence-run"), "--raw", str(self._record.file), *argv],
            cwd=self._root,
            env=env,
            check=False,
        ).returncode

    def _red_name(self) -> str:
        name = self._record.name
        return name.removesuffix("-red") if self._expect is not None else name

    def _entry(self, status: int) -> str:
        head = self._head()
        if self._expect is not None:
            if status == 99:
                return f"unclaimed {self._red_name()} - the red text missed"
            text = literal(self._expect) if self._fixed else self._expect
            return f"base {self._red_name()} {head} {text}"
        if self._check.suite:
            kind = "suite" if status == 0 else "suite-red"
            return f"{kind} {self._record.name} {head} {shlex.join(self._command)}"
        return "no line; a check that is no suite is read by evidence-check run"

    def _head(self) -> str:
        found = subprocess.run(
            ["git", "-C", str(self._root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        return found.stdout.strip() if found.returncode == 0 else "-"


def _checked(argv: list[str]) -> int:
    key, rest, copy = argv[0] if argv else "", argv[1:], None
    if rest[:1] == ["--copy"]:
        copy, rest = (rest[1], rest[2:]) if len(rest) > 1 else ("", [])
    if not rest:
        print(
            "usage: evidence-run --check <key> [--copy <directory>] <file> [<file argument>...]",
            file=sys.stderr,
        )
        return REFUSED
    file, arguments = Path(rest[0]).resolve(), rest[1:]
    root = repo_config.repo_root(os.getcwd())
    if root is None:
        raise Refused("not inside a git work tree")
    config = repo_config.load(os.getcwd())
    table = CheckTable(config)
    check = table.check(key)
    record = RecordName(file, check, os.environ.get("EVIDENCE_EXPECT") or None)
    record.validate()
    command = check.command(root, arguments, copy)
    run = CheckedRun(root, table, check, record)
    run.refuse_a_dirty_tree(config)
    return run.run(command)


def _guard(argv: list[str]) -> int:
    refusal = CheckTable(repo_config.load(os.getcwd())).refusal(argv)
    if refusal:
        print(f"evidence-run: {refusal}", file=sys.stderr)
        return GUARD_REFUSED
    return 0


def _cause(argv: list[str]) -> int:
    cause = CauseRecord(Path(argv[0]), argv[1:])
    if refusal := cause.refusal():
        print(f"evidence-run: {refusal}", file=sys.stderr)
        return GUARD_REFUSED
    return CAUSE_RUN_AGAIN if cause.runs_the_red_again() else 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--guard"]:
        return _guard(argv[1:])
    if argv[:1] == ["--cause"]:
        return _cause(argv[1:])
    try:
        return _checked(argv)
    except Refused as refused:
        print(f"REFUSED: {refused}", file=sys.stderr)
        return REFUSED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
