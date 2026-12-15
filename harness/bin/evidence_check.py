"""The mechanical half of an evidence audit. Why a red went red is for a reader."""

import argparse
import ast
import getpass
import hashlib
import json
import math
import os
import re
import shlex
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks"))
import repo_config
from evidence_record import (
    CannotCheck,
    Record,
    Run,
    Tree,
    contains,
    decoded,
    plain,
    porcelain_paths,
    read_bytes,
)

HELD, VIOLATED, NOT_CHECKED = 0, 1, 2

REDS = ("plant", "copy", "base")
SUITES = ("suite", "suite-red")
COPIES = ("source", "clean")
KINDS = (*REDS, *COPIES, "control", *SUITES, "mutation", "unclaimed")
SURVIVORS = frozenset({"Survived", "NoCoverage"})
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
CONTROL = re.compile(r"control:([1-9]\d*)")
SUITE_RECORD = re.compile(r"^(?:base|link|close)-")
READERS = frozenset({"grep", "cat", "sed", "head", "tail"})
COPY_MADE = re.compile(r"git archive .*\bmkdir ", re.DOTALL)
DIFF_FLAGS = re.compile(r"-[ruN]+")
CONTAINER_EXEC = frozenset({"docker", "docker-compose", "podman", "kubectl"})
SHELLS = frozenset({"sh", "bash", "dash", "ash", "zsh", "busybox", "env"})
NOT_GATES = frozenset(
    {"-t", "-g", "-k", "-m", "-e", "--grep", "--testNamePattern"}
    | {"--ignore", "--ignore-glob", "--deselect", "--exclude"}
)
SHELL_SCRIPT = re.compile(r"-[a-z]*c[a-z]*")
FILE_PATH = re.compile(r"[^\s:]*/[^\s:/]*\.[A-Za-z0-9]+")
PATH_END = re.compile(r"(?:::.*|:\d+(?::\d+)?)$")
CACHES = frozenset({"__pycache__", ".pytest_cache"})
CRASH = "Traceback (most recent call last):"
ENVIRONMENT_AGE = timedelta(minutes=15)
SUITE = "suite"
SAMPLE_SHARE, SAMPLE_FLOOR = 0.2, 3

PRIVATE = {
    "an email address": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}",
    "a token": r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}",
    "a URL with a password": r"[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@",
    "a private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "a home path": r"(?<![\w.-])/(?:home|Users)/[^/\s'\"]+",
}
NOT_AN_ACCOUNT = frozenset({"root"})


@dataclass(frozen=True)
class Entry:
    kind: str
    name: str
    commit: str
    text: str
    exit: int = 1


class Git:
    def __init__(self, root: Path) -> None:
        self.root = root

    @classmethod
    def here(cls) -> "Git":
        root = repo_config.repo_root(os.getcwd())
        if root is None:
            raise CannotCheck("not inside a git repository")
        return cls(root)

    def output(self, *args: str) -> bytes | None:
        try:
            result = subprocess.run(
                ["git", "-C", str(self.root), *args],
                capture_output=True,
                timeout=60,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise CannotCheck(f"git {args[0]}: {error}") from error
        return result.stdout if result.returncode == 0 else None

    def commit(self, rev: str) -> str:
        found = self.output("rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
        if found is None:
            raise CannotCheck(f"{rev} is not a commit here")
        return found.decode().strip()

    def object(self, commit: str, path: str) -> str:
        if not path:
            raise CannotCheck("an empty path")
        whole = contains(path, ".") and path.strip("/") in (".", "")
        rev = f"{commit}^{{tree}}" if whole else f"{commit}:{path.rstrip('/')}"
        found = self.output("rev-parse", "--verify", "--quiet", rev)
        if found is None:
            raise CannotCheck(f"{path} is not in {commit[:8]}")
        return found.decode().strip()

    def changed_now(self, paths: list[str]) -> list[str]:
        found = self.output("status", "--porcelain", "--", *paths)
        if found is None:
            raise CannotCheck("git status failed")
        return porcelain_paths([line for line in found.decode().split("\n") if line])

    def changed_between(self, old: str, new: str) -> list[str]:
        found = self.output("diff", "--name-only", "--no-renames", "-z", old, new)
        if found is None:
            raise CannotCheck(f"git diff {old[:8]} {new[:8]} failed")
        return [name for name in found.decode(errors="replace").split("\0") if name]


class CodeChange:
    """How a file changed between two commits as code. Comments and layout are not code; a
    change to docstrings alone is told apart, because a docstring can be behaviour."""

    NONE, DOCSTRINGS, CODE = "none", "docstrings", "code"
    DOCUMENTED = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)

    def __init__(self, git: Git) -> None:
        self._git = git

    def between(self, old: str, new: str, path: str) -> str:
        if not path.endswith(".py"):
            return self.CODE
        before, after = self._forms(old, path), self._forms(new, path)
        if before is None or after is None:
            return self.CODE
        if before[0] == after[0]:
            return self.NONE
        return self.DOCSTRINGS if before[1] == after[1] else self.CODE

    def _forms(self, commit: str, path: str) -> tuple[str, str] | None:
        source = self._git.output("show", f"{commit}:{path}")
        if source is None:
            return None
        try:
            whole = ast.dump(ast.parse(source))
            tree = ast.parse(source)
        except (SyntaxError, ValueError):
            return None
        for node in ast.walk(tree):
            if isinstance(node, self.DOCUMENTED) and self._starts_with_docstring(node.body):
                node.body = node.body[1:]
        return whole, ast.dump(tree)

    @staticmethod
    def _starts_with_docstring(body: list[ast.stmt]) -> bool:
        first = body[0] if body else None
        return (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        )


class RecordList:
    """The link's records and what each one proves, as the controller keeps it: one
    `<kind> <name> <commit> <text>` line each."""

    def __init__(self, entries: list[Entry]) -> None:
        self.entries = entries

    @classmethod
    def read(cls, path: Path, git: Git) -> "RecordList":
        entries: list[Entry] = []
        lines = read_bytes(path).decode("utf-8", errors="replace").split("\n")
        for number, line in enumerate(lines, 1):
            if line.strip() and not line.lstrip().startswith("#"):
                entries.append(cls._entry(number, line.lstrip(), git))
        twice = [name for name, n in Counter(e.name for e in entries).items() if n > 1]
        if twice:
            raise CannotCheck(f"the list names these twice: {', '.join(twice)}")
        return cls(entries)

    @staticmethod
    def _entry(number: int, line: str, git: Git) -> Entry:
        parts = line.split(None, 3)
        if len(parts) < 4:
            raise CannotCheck(f"list line {number} is not '<kind> <name> <commit> <text>'")
        kind, name, commit, text = parts
        control = CONTROL.fullmatch(kind)
        if control:
            kind = "control"
        if kind not in KINDS:
            raise CannotCheck(f"list line {number}: unknown kind {kind}")
        if not re.fullmatch(r"[\w.-]+", name) or name.startswith("."):
            raise CannotCheck(f"list line {number}: {name} is not a record name")
        full = commit if kind == "unclaimed" else git.commit(commit)
        return Entry(kind, name, full, text, int(control[1]) if control else 1)

    def named(self, prefix: str) -> "RecordList":
        chosen = [entry for entry in self.entries if entry.name.startswith(prefix)]
        if not any(entry.kind != "unclaimed" for entry in chosen):
            raise CannotCheck("the list names nothing to check")
        return RecordList(chosen)

    def of(self, kinds: tuple[str, ...]) -> list[Entry]:
        return [entry for entry in self.entries if entry.kind in kinds]

    def unclaimed(self) -> frozenset[str]:
        parts = ("", "-diff", "-red", "-cause", "-restored")
        return frozenset(entry.name + part for entry in self.of(("unclaimed",)) for part in parts)


class Records:
    def __init__(self, directory: Path) -> None:
        if not directory.is_dir():
            raise CannotCheck(f"{directory} is not a directory")
        self.directory = directory

    def path(self, name: str) -> Path:
        return self.directory / f"{name}.txt"

    def has(self, name: str) -> bool:
        return self.path(name).exists()

    def names(self) -> list[str]:
        files = self.directory.glob("*.txt")
        return sorted(file.stem for file in files if file.is_file())

    def reds_files(self, entry: Entry) -> list[str]:
        parts = ["red"] if entry.kind == "base" else ["diff", "red", "restored"]
        if self.has(f"{entry.name}-cause"):
            parts.insert(parts.index("red") + 1, "cause")
        return [f"{entry.name}-{part}" for part in parts]

    def files(self, listed: RecordList, kinds: tuple[str, ...]) -> list[str]:
        if kinds == SUITES:
            return [entry.name for entry in listed.of(SUITES)]
        names: list[str] = []
        for entry in listed.of((*REDS, *COPIES)):
            names += [entry.name] if entry.kind in COPIES else self.reds_files(entry)
        return names


class SetCheck:
    """Every record the list names, and every red or suite run it should have named."""

    def __init__(
        self,
        git: Git,
        records: Records,
        listed: RecordList,
        prefix: str,
        head: str,
        private: "Private",
    ) -> None:
        self._git = git
        self._records = records
        self._listed = listed
        self._prefix = prefix
        self._head = head
        self._private = private
        self._windows: list[tuple[datetime, datetime, str, str]] = []
        self._sources: dict[tuple[str, str], Run] = {}
        self._subtrees: dict[tuple[str, str], str] = {}
        self._changed_since: dict[str, set[str]] = {}
        self._code = CodeChange(git)
        self._planted_from: dict[tuple[str, str], list[tuple[str, Run]]] = {}
        self.problems: list[str] = []
        self.notes: list[str] = []

    def run(self) -> None:
        for entry in self._listed.of(("source",)):
            self._source(entry)
        for entry in self._listed.entries:
            match entry.kind:
                case "plant":
                    self._planted(entry, self._tree_plant)
                case "copy":
                    self._planted(entry, self._copy_plant)
                case "base":
                    self._base(entry)
                case "control":
                    self._control(entry)
                case "suite" | "suite-red":
                    self._suite(entry)
                case "mutation":
                    self._mutation(entry)
        self._clean_checks()
        self._overlaps()
        self._unlisted()
        self._older_than_head()
        self._private_data()

    def _say(self, problem: str) -> None:
        self.problems.append(problem)

    def _private_data(self) -> None:
        """What a build would copy whole into git, read before the build, while a red is
        still cheap to make again."""
        for name in self._records.files(self._listed, REDS):
            if self._records.has(name):
                data = read_bytes(self._records.path(name))
                for number, kind in self._private.lines(data):
                    self._say(f"{name}.txt: line {number} looks like {kind}")

    def _read(self, name: str, commit: str) -> Record | None:
        path = self._records.path(name)
        if not path.exists():
            self._say(f"{name}.txt: missing")
            return None
        record = Record.read(path)
        self.problems += record.problems(path.with_name(f"{name}.txt.raw.log"))
        if not record.runs:
            return None
        for run in record.runs:
            head = run.before.head
            if head != commit:
                self._say(f"{name}.txt: ran at {(head or 'no commit')[:8]}, not {commit[:8]}")
            if run.started() is None or run.ended() is None:
                self._say(f"{name}.txt: a run has no date")
        return record

    def _same_tree(self, name: str, run: Run, say: Callable[[str], None] | None = None) -> None:
        before, after = run.before, run.after
        if after is None:
            self._say(f"{name}: it does not show the tree after its run")
            return
        changed, changed_after = before.changed(), after.changed()
        if changed is None or changed_after is None:
            self._say(f"{name}: the tree was not readable before and after its run")
        elif before.lines[1:] != after.lines[1:]:
            moved = sorted(set(changed) ^ set(changed_after)) or changed
            (say or self._say)(f"{name}: the tree changed while it ran: {_names(moved)}")
        elif before.head != after.head:
            paths = self._git.changed_between(str(before.head), str(after.head))
            self.notes.append(
                f"{name}: a commit landed while it ran, with changes in {_names(paths)}"
            )

    def _planted(self, entry: Entry, plant_check) -> None:
        diff = self._read(f"{entry.name}-diff", entry.commit)
        red = self._read(f"{entry.name}-red", entry.commit)
        restored = self._read(f"{entry.name}-restored", entry.commit)
        planted: list[str] = []
        if red:
            self._same_tree(red.name, red.last)
            self._went_red(red, entry.text)
        if restored:
            for run in restored.runs:
                if run.exit != 0:
                    self._say(f"{restored.name}: a run has EXIT={run.exit}")
        if diff and red and restored:
            where, planted = plant_check(entry, diff, red, restored)
            self._order(entry.name, where, diff, red, restored)
            self._moved_since(entry, planted)
        if red:
            self._cause(entry, red, restored)
            self._gate_moved(entry, red, planted)

    def _changed_after(self, commit: str) -> set[str]:
        if commit not in self._changed_since:
            self._changed_since[commit] = set(self._git.changed_between(commit, self._head))
        return self._changed_since[commit]

    def _code_moved(self, commit: str, paths: list[str]) -> tuple[list[str], list[str]]:
        """The paths whose code changed after the commit, and those whose docstrings alone did."""
        kinds = {path: self._code.between(commit, self._head, path) for path in paths}
        code = [path for path, kind in kinds.items() if kind == CodeChange.CODE]
        docstrings = [path for path, kind in kinds.items() if kind == CodeChange.DOCSTRINGS]
        return code, docstrings

    def _stale(self, entry: Entry, paths: list[str], how: str) -> None:
        code, docstrings = self._code_moved(entry.commit, paths)
        if code:
            self._say(
                f"{entry.name}: {_names(code)}, {how}, changed after "
                f"{entry.commit[:8]}; plant it again at the head"
            )
        if docstrings:
            self.notes.append(
                f"{entry.name}: {_names(docstrings)}, {how}, changed only in docstrings after "
                f"{entry.commit[:8]}; if its gate reads them, plant it again at the head"
            )

    def _moved_since(self, entry: Entry, planted: list[str]) -> None:
        """A plant proves its gate against the code it changed, as that code was then."""
        if entry.commit == self._head or not planted:
            return
        moved = [path for path in planted if path in self._changed_after(entry.commit)]
        self._stale(entry, moved, "which it planted")

    def _gate_moved(self, entry: Entry, red: Record, planted: list[str]) -> None:
        if entry.commit == self._head:
            return
        named = _file_words(red.last.argv)
        moved = sorted(
            path
            for path in self._changed_after(entry.commit) - set(planted)
            if any(_runs(word, path) for word in named)
        )
        self._stale(entry, moved, "which its command runs")

    def _tree_plant(
        self, entry: Entry, diff: Record, red: Record, restored: Record
    ) -> tuple[str, list[str]]:
        shown = [run for run in diff.runs if run.argv[:2] == ["git", "diff"]]
        status = [run for run in diff.runs if run.argv[:2] == ["git", "status"]]
        if any(run.exit != 0 for run in diff.runs):
            self._say(f"{diff.name}: a run failed")
        planted = sorted(
            {path for run in shown for path in _diff_paths(run.output, ("--- a/", "+++ b/"))}
        )
        if not planted:
            self._say(f"{diff.name}: no planted change")
            return "tree", []
        listed = sorted({path for run in status for path in porcelain_paths(run.output)})
        if listed != planted:
            self._say(
                f"{diff.name}: git status lists {_names(listed)}; the diff has {_names(planted)}"
            )
        for run in red.runs:
            if run.changed() != planted:
                self._say(
                    f"{red.name}: the tree had {_names(run.changed())}; "
                    f"the diff has {_names(planted)}"
                )
        for path in planted:
            if not any(run.program == "cmp" and path in _ends(run.argv) for run in restored.runs):
                self._say(f"{restored.name}: no cmp of {path}")
            if not any(
                run.argv[:2] == ["git", "diff"] and "--exit-code" in run.argv and path in run.argv
                for run in restored.runs
            ):
                self._say(f"{restored.name}: no git diff --exit-code of {path}")
            states = [run.changed() for run in restored.runs]
            if any(state is None or path in state for state in states):
                self._say(f"{restored.name}: {path} was still changed")
        return "tree", planted

    def _source(self, entry: Entry) -> None:
        record = self._read(entry.name, entry.commit)
        if record is None:
            return
        run = record.last
        if any(each.exit != 0 for each in record.runs):
            self._say(f"{record.name}: a run failed")
        elif (made := self._makes_copy(run.argv, entry)) is None:
            self._say(
                f"{record.name}: it does not make {entry.text} new from {entry.commit[:8]}, as "
                "bash -c 'set -o pipefail; git archive <commit> | … mkdir <dir> && tar -x -C …'"
            )
        else:
            self._subtrees[entry.text, entry.commit] = made
        self._sources[entry.text, entry.commit] = run

    def _makes_copy(self, argv: list[str], entry: Entry) -> str | None:
        """The subtree the copy holds, "" for the whole tree, or None when it is no such copy."""
        if argv[:2] != ["bash", "-c"] or len(argv) != 3:
            return None
        directory = re.escape(entry.text)
        made = re.fullmatch(
            r"set -o pipefail; git archive (?P<rev>[0-9a-f]{7,64})(?::(?P<subtree>\S+))? "
            rf"\| [^;&|\n]*\bmkdir {directory} && tar (?:-x|-xf -) -C {directory}['\"]?",
            argv[2],
        )
        if made is None or self._git.commit(made["rev"]) != entry.commit:
            return None
        return (made["subtree"] or "").strip("/")

    def _copy_plant(
        self, entry: Entry, diff: Record, red: Record, restored: Record
    ) -> tuple[str, list[str]]:
        for record in (diff, red, restored):
            if any(run.changed() != [] for run in record.runs):
                self._say(f"{record.name}: the shared tree was not clean")
        clean_and_planted = self._compared(diff)
        compared_after = self._compared(restored)
        if clean_and_planted is None:
            return "copy", []
        clean, planted = clean_and_planted
        if any(run.exit != 0 for run in diff.runs[:-1]):
            self._say(f"{diff.name}: a run before the diff failed")
        if diff.last.exit != 1:
            self._say(f"{diff.name}: diff EXIT={diff.last.exit}, not 1")
        if not _diff_paths(diff.last.output, ("+++ ",)):
            self._say(f"{diff.name}: no planted change")
        for line in _outside_hunks(diff.last.output):
            if not line.startswith(("diff ", "--- ", "+++ ", "\\ ")):
                self._say(f"{diff.name}: a difference without its lines: {line}")
        if compared_after not in (None, clean_and_planted):
            self._say(f"{restored.name}: it compares other directories than the diff")
        if not re.search(rf"(?<![\w./-]){re.escape(planted)}(?![\w.-])", red.last.text):
            self._say(f"{red.name}: the command does not name the copy {planted}")
        source = self._sources.get((clean, entry.commit))
        if source is None:
            self._say(f"{entry.name}: no source line makes {clean} from {entry.commit[:8]}")
        else:
            made, began = source.ended(), diff.runs[0].started()
            if made and began and began < made:
                self._say(f"{entry.name}: its clean copy was made after its diff began")
        plants = self._planted_from.setdefault((clean, entry.commit), [])
        plants.append((entry.name, restored.last))
        subtree = self._subtrees.get((clean, entry.commit))
        changed = [
            path.removeprefix(f"{planted}/")
            for path in _diff_paths(diff.last.output, ("+++ ",))
            if path.startswith(f"{planted}/")
        ]
        in_repo = [f"{subtree}/{path}" if subtree else path for path in changed]
        return planted, in_repo if subtree is not None else []

    def _clean_checks(self) -> None:
        """A restore in the wrong direction leaves both copies planted, and equal. Only a
        second copy of the commit shows that the clean one is still clean."""
        checks: dict[tuple[str, str], list[tuple[str, Run]]] = {}
        for entry in self._listed.of(("clean",)):
            record = self._read(entry.name, entry.commit)
            if record is None:
                continue
            if any(run.exit != 0 for run in record.runs):
                self._say(f"{record.name}: EXIT={record.last.exit}, so the clean copy changed")
            compared = self._compared(record)
            if compared is None:
                continue
            made = all((directory, entry.commit) in self._sources for directory in compared)
            if not made or compared[0] != entry.text or compared[0] == compared[1]:
                self._say(
                    f"{entry.name}: it does not compare {entry.text} with a second source copy"
                )
            checks.setdefault((entry.text, entry.commit), []).append((entry.name, record.last))
        for (clean, commit), plants in self._planted_from.items():
            if not checks.get((clean, commit)):
                self._say(f"{clean}: no clean line checks it at {commit[:8]} after its plants")
                continue
            name, check = max(checks[clean, commit], key=lambda found: found[1].ran)
            for planted, restored in plants:
                began, ended = check.started(), restored.ended()
                if began and ended and began < ended:
                    self._say(f"{name}: its clean check began before {planted} was restored")
        for entry in self._listed.of(("unclaimed",)):
            for (clean, _), plants in self._planted_from.items():
                if clean in self._failed_comparison(entry.name):
                    used = _names([planted for planted, _ in plants])
                    self._say(f"{entry.name}: unclaimed, but {used} was made from that copy")

    def _failed_comparison(self, name: str) -> set[str]:
        """The clean copies that a run of this record showed to differ from something.
        Repairing a copy and checking it again would hide that its reds had a second change."""
        if not self._records.has(name):
            return set()
        made = {directory for directory, _ in self._sources}
        found: set[str] = set()
        for run in Record.read(self._records.path(name)).runs:
            differs = run.exit == 1 or _diff_paths(run.output, ("+++ ",))
            if "diff" in run.argv and differs:
                found |= made & {word.rstrip("/") for word in run.argv}
        return found

    def _makes_unlisted_copy(self, name: str) -> bool:
        runs = Record.read(self._records.path(name)).runs
        return any(run.exit == 0 and COPY_MADE.search(run.text) for run in runs)

    def _compared(self, record: Record) -> tuple[str, str] | None:
        """The clean and the planted directory of the record's last run. Any other form of
        `diff`, or a shell around it, could hide a difference or its exit."""
        argv = record.last.argv
        at = argv.index("diff") if "diff" in argv else 0
        before, words = argv[:at], argv[at + 1 :]
        programs = {Path(word).name for word in before}
        in_container = before[:1] and Path(before[0]).name in CONTAINER_EXEC and "exec" in before
        direct = argv[at : at + 1] == ["diff"] and (not before or in_container)
        directories = [word for word in words if word.startswith("/")]
        rest = words[: len(words) - len(directories)]
        flags = [word for word in rest if DIFF_FLAGS.fullmatch(word)]
        excluded = [word for word in rest if word not in flags]
        excludes_caches = len(excluded) % 2 == 0 and all(
            flag == "-x" and name in CACHES
            for flag, name in zip(excluded[::2], excluded[1::2], strict=True)
        )
        if (
            not direct
            or programs & SHELLS
            or len(directories) != 2
            or words[-2:] != directories
            or not excludes_caches
            or not set("ruN") <= set("".join(flags))
        ):
            self._say(f"{record.name}: not `diff -ruN <clean copy> <planted copy>`")
            return None
        return directories[0].rstrip("/"), directories[1].rstrip("/")

    def _base(self, entry: Entry) -> None:
        for part in ("diff", "restored"):
            if self._records.has(f"{entry.name}-{part}"):
                self._say(f"{entry.name}: listed as base, but {entry.name}-{part}.txt exists")
        red = self._read(f"{entry.name}-red", entry.commit)
        if red is None:
            return
        self._window(entry.name, entry.name, red.last)
        self._same_tree(red.name, red.last)
        if changed := red.last.changed():
            self.notes.append(f"{red.name}: its tree had changes in {_names(changed)}")
        if entry.text.strip() == "-":
            self.notes.append(f"{entry.name}: no red text, so only a reader can judge its cause")
            if red.last.exit == 0:
                self._say(f"{red.name}: EXIT=0, so nothing went red")
            return
        self._went_red(red, entry.text)
        self._cause(entry, red, None)

    def _control(self, entry: Entry) -> None:
        record = self._read(entry.name, entry.commit)
        if record is None:
            return
        self._window(entry.name, entry.name, record.last)
        self._same_tree(record.name, record.last)
        self._went_red(record, entry.text)
        if record.last.exit not in (0, entry.exit):
            self._say(
                f"{record.name}: EXIT={record.last.exit}, not the {entry.exit} of a difference"
            )
        raw = Record.read(self._records.path(entry.name).with_name(f"{entry.name}.txt.raw.log"))
        if any(line.strip() == CRASH for run in raw.runs for line in run.output):
            self._say(f"{record.name}: the command crashed, so its exit shows no difference")

    def _suite(self, entry: Entry) -> None:
        record = self._read(entry.name, entry.commit)
        if record is None:
            return
        if record.last.argv != decoded(entry.text):
            self._say(f"{record.name}: another command than the list's")
        # `run` judges a green suite by its own paths; nothing else judges a red one.
        say = self.notes.append if entry.kind == "suite" else self._say
        for run in record.runs:
            if run.changed() != []:
                say(f"{record.name}: its tree had changes in {_names(run.changed())}")
            self._same_tree(record.name, run, say)
        self._window(SUITE, entry.name, record.last)
        if any(run.exit != 0 for run in record.runs[:-1]):
            self._say(f"{record.name}: a run before the suite failed")
        if (record.last.exit != 0) != (entry.kind == "suite-red"):
            self._say(f"{record.name}: EXIT={record.last.exit}, but it is listed as {entry.kind}")

    def _mutation(self, entry: Entry) -> None:
        """The tool's run at the task's commit; which survivors it left is for `mutation`."""
        record = self._read(entry.name, entry.commit)
        if record is None:
            return
        self._window(SUITE, entry.name, record.last)
        self._same_tree(record.name, record.last)
        if record.last.changed():
            self._say(f"{record.name}: its tree had changes in {_names(record.last.changed())}")
        if record.last.exit != 0:
            self._say(f"{record.name}: EXIT={record.last.exit}, so the run did not finish")

    def _went_red(self, record: Record, red_text: str) -> None:
        run = record.last
        if any(earlier.exit != 0 for earlier in record.runs[:-1]):
            self._say(f"{record.name}: a run before the red failed")
        if run.exit == 0:
            self._say(f"{record.name}: EXIT=0, so nothing went red")
        if run.expect is None:
            self._say(f"{record.name}: no EXPECT line")
        elif not run.expect.startswith("EXPECT=hit "):
            self._say(f"{record.name}: the red text did not match: {run.expect}")
        elif not run.expect.startswith(f"EXPECT=hit {red_text} :: "):
            self._say(f"{record.name}: the red text is not the list's: {run.expect}")

    def _cause(self, entry: Entry, red: Record, restored: Record | None) -> None:
        shown = list(red.last.output)
        if self._records.has(f"{entry.name}-cause"):
            cause = self._read(f"{entry.name}-cause", entry.commit)
            runs = cause.runs if cause else []
            for run in runs:
                self._cause_time(entry.name, run, red, restored, last=run is runs[-1])
                shown += [line for line in run.output if not _is_frame(line, red.last)]
        hit = f"EXPECT=hit {entry.text} :: "
        if red.last.expect and red.last.expect.startswith(hit):
            line = red.last.expect.removeprefix(hit)
            if not any(line in plain(text) for text in shown):
                self._say(
                    f"{entry.name}: its red record does not show the matched line, "
                    "and no cause record does"
                )

    def _cause_time(
        self, name: str, run: Run, red: Record, restored: Record | None, *, last: bool
    ) -> None:
        if run.program in READERS:
            if run.exit != 0:
                self._say(f"{name}: a cause record has EXIT={run.exit}")
            *how, file = run.argv
            ours = (red.name, f"{red.name}.raw.log")
            if not _is_cause_grep(how) or Path(file).name not in ours:
                self._say(
                    f"{name}: a cause record is not `grep -anF -e <text>` over the red's own file"
                )
            return
        self._window(f"{name} cause", f"{name}-cause", run)
        if run.exit == 0 and last:
            self._say(f"{name}: the cause was run again and did not go red")
        before, after = red.last.ended(), run.started()
        if before and after and after < before:
            self._say(f"{name}: the cause ran before the red")
        begins = restored.runs[0].started() if restored else None
        if begins and (ended := run.ended()) and ended > begins:
            self._say(f"{name}: the cause was run again after the restore")

    def _order(self, name: str, where: str, diff: Record, red: Record, restored: Record) -> None:
        stamps = [
            (record.runs[0].started(), record.runs[-1].ended()) for record in (diff, red, restored)
        ]
        if any(start is None or end is None for start, end in stamps):
            return
        (begins, diff_end), (red_start, red_end), (restore_start, ends) = stamps
        assert begins and diff_end and red_start and red_end and restore_start and ends
        if red_start < diff_end:
            self._say(f"{name}: the red starts before the diff ends")
        if restore_start < red_end:
            self._say(f"{name}: the restore starts before the red ends")
        self._windows.append((begins, ends, where, name))

    def _window(self, where: str, name: str, run: Run) -> None:
        begins, ends = run.started(), run.ended()
        if begins and ends:
            self._windows.append((begins, ends, where, name))

    def _overlaps(self) -> None:
        windows = sorted(self._windows)
        for index, (_, ends, where, name) in enumerate(windows):
            for begins, _, other_where, other in windows[index + 1 :]:
                if begins < ends and (where == other_where or SUITE in (where, other_where)):
                    self._say(f"{name} and {other} overlap")

    def _unlisted(self) -> None:
        known = {entry.name for entry in self._listed.entries}
        for entry in self._listed.of((*REDS, "unclaimed")):
            known |= {f"{entry.name}-{part}" for part in ("diff", "red", "cause", "restored")}
        for name in self._records.names():
            if name in known or not name.startswith(self._prefix):
                continue
            is_suite = SUITE_RECORD.match(name) and not name.endswith("-env")
            if (
                is_suite
                or name.endswith("-red")
                or self._expects_red(name)
                or self._failed_comparison(name)
                or self._makes_unlisted_copy(name)
            ):
                self._say(f"{name}.txt: not in the list")

    def _expects_red(self, name: str) -> bool:
        return any(run.expect for run in Record.read(self._records.path(name)).runs)

    def _older_than_head(self) -> None:
        """Names what changed after each red. Whether that can move the red is for a reader."""
        older: dict[tuple[str, str], list[str]] = {}
        for entry in self._listed.of((*REDS, "control")):
            if entry.commit != self._head:
                what = "base reds made" if entry.kind == "base" else "made"
                older.setdefault((what, entry.commit), []).append(entry.name)
        for (what, commit), names in older.items():
            changed = self._git.changed_between(commit, self._head)
            self.notes.append(
                f"{what} at {commit[:8]}, before changes in {_names(changed)}: {_names(names)}"
            )


class RunCheck:
    """Whether a record can stand for a run of the command now."""

    def __init__(self, git: Git, record_path: Path) -> None:
        self._git = git
        self._record = Record.read(record_path)
        self._raw = record_path.with_name(record_path.name + ".raw.log")
        self.problems: list[str] = []

    def run(
        self, commit: str, command: str, paths: list[str], env: Path | None, same_day: bool
    ) -> None:
        self.problems += self._record.problems(self._raw)
        if not self._record.runs:
            return
        name, last = self._record.name, self._record.last
        if last.argv != decoded(command):
            self.problems.append(f"{name}: another command: {last.command}")
        for run in self._record.runs:
            if run.exit != 0:
                self.problems.append(f"{name}: EXIT={run.exit}")
        if last.ended() is None or last.started() is None:
            self.problems.append(f"{name}: a run has no date")
        paths = [path.removeprefix("HEAD:") for path in paths]
        for path in paths:
            self._path(name, last, commit, path)
        if changed := self._git.changed_now(paths):
            self.problems.append(f"the tree has changes now: {_names(changed)}")
        if env:
            self._environment(env)
        if same_day:
            today = datetime.now(UTC).date()
            stamps = (last.started(), last.ended())
            days = [stamp.astimezone(UTC).date() for stamp in stamps if stamp]
            if days != [today, today]:
                self.problems.append(f"{name}: it ran on another UTC day")

    def _path(self, name: str, last: Run, commit: str, path: str) -> None:
        now = self._git.object(commit, path)
        for tree in (last.before, last.after):
            if tree is None:
                continue
            if tree.head is None or not re.fullmatch(r"[0-9a-f]{40,64}", tree.head):
                self.problems.append(f"{name}: no commit in its key")
            elif self._git.object(self._git.commit(tree.head), path) != now:
                self.problems.append(f"{name}: {path} differs from {commit[:8]}")
        for run in self._record.runs:
            for tree in (run.before, run.after):
                self._clean(name, tree, path)

    def _clean(self, name: str, tree: Tree | None, path: str) -> None:
        if tree is None:
            self.problems.append(f"{name}: it does not show the tree after its run")
            return
        changed = tree.changed()
        if changed is None:
            self.problems.append(f"{name}: its porcelain could not be read")
        elif not tree.covers(path):
            self.problems.append(f"{name}: its porcelain does not cover {path}")
        elif dirty := [item for item in changed if contains(path, item)]:
            self.problems.append(f"{name}: the tree had changes: {_names(dirty)}")

    def _environment(self, env: Path) -> None:
        record = Record.read(env)
        if bad := record.problems(env.with_name(env.name + ".raw.log")):
            raise CannotCheck(bad[0])
        now, suite_end = record.last, self._record.last.ended()
        if now.exit != 0 or not any(line.strip() for line in now.output):
            raise CannotCheck(f"{record.name}: the environment could not be read")
        read_at = now.started()
        age = datetime.now(UTC) - read_at if read_at else None
        if (
            read_at is None
            or age is None
            or not timedelta(0) <= age <= ENVIRONMENT_AGE
            or (suite_end and read_at < suite_end)
        ):
            raise CannotCheck(
                f"{record.name}: the environment was not read in the last "
                f"{ENVIRONMENT_AGE.seconds // 60} minutes and after the suite; read it again"
            )
        then = [run for run in self._record.runs[:-1] if run.argv == now.argv]
        if not then:
            self.problems.append(f"{self._record.name}: it does not record the environment")
        elif any(run.output != now.output for run in then):
            self.problems.append(f"{self._record.name}: the environment differs")


class BuiltFile:
    """One file for git: evidence-run builds, each a copy that can be made again."""

    HEADER = re.compile(
        rb"\[evidence-run\] tree [^\n]*\n(?:\[evidence-run\] porcelain [^\n]*\n)+([^\n]*)\n"
    )
    TAIL = re.compile(
        rb"\[evidence-run\] ran \S+ to \S+\n(?:\[evidence-run\] after [^\n]*\n)+EXIT=(\d+)\n"
    )

    def __init__(self, git: Git, path: Path, records: Records) -> None:
        self._git = git
        self._path = path
        self._records = records
        self._data = read_bytes(path)
        self._builds: list[tuple[int, list[str]]] = []
        self._committed = 0
        self.problems: list[str] = []

    def check_builds(self, pattern: str | None, excerpts: list[str]) -> None:
        at = number = 0
        while at < len(self._data):
            number += 1
            header = self.HEADER.match(self._data, at)
            if header is None:
                self._say("text outside any build")
                return
            argv = decoded(header[1].decode("utf-8", errors="surrogateescape"))
            names = self._names(argv, pattern, excerpts)
            if names is None:
                self._say(f"build {number} is not a {self._form(pattern)}")
                return
            expected, failed = self._made_again(argv)
            tail = self.TAIL.match(self._data, header.end() + len(expected))
            if not self._data.startswith(expected, header.end()) or tail is None:
                self._say(f"build {number} differs from its records")
                return
            if failed or tail[1] != b"0":
                self._say(f"build {number} failed")
            at = tail.end()
            self._builds.append((at, names))

    def check_copied(self, expected: list[str], unclaimed: frozenset[str]) -> None:
        """The committed builds cannot change: they may copy records unclaimed since."""
        old = [name for end, names in self._builds if end <= self._committed for name in names]
        new = [name for end, names in self._builds if end > self._committed for name in names]
        kept = [name for name in old if name not in unclaimed]
        rest = [name for name in expected if name not in kept]
        if kept == [name for name in expected if name in kept] and new == rest:
            return
        copied = kept + new
        missing = [name for name in expected if name not in copied]
        extra = [name for name in copied if name not in expected]
        self._say(
            f"the records are not the list's, in its order; missing: {_names(missing)}; "
            f"not listed: {_names(extra)}"
        )

    def check_only_adds(self, commit: str) -> bool:
        """Whether the commit has this file at all."""
        try:
            relative = self._path.resolve().relative_to(self._git.root.resolve())
        except ValueError as error:
            raise CannotCheck(f"{self._path} is outside the repository") from error
        if self._git.output("cat-file", "-e", f"{commit}:{relative}") is None:
            return False
        old = self._git.output("show", f"{commit}:{relative}")
        if old is None:
            raise CannotCheck(f"git show {commit[:8]}:{relative} failed")
        if self._data.startswith(old):
            self._committed = len(old)
        else:
            self._say(f"does not only add lines to {commit[:8]}")
        return True

    def check_private(self, private: "Private") -> None:
        for number, kind in private.lines(self._data):
            self._say(f"line {number} looks like {kind}")

    def _say(self, problem: str) -> None:
        self.problems.append(f"{self._path.name}: {problem}")

    @staticmethod
    def _form(pattern: str | None) -> str:
        return "cat of records" if pattern is None else "grep with the wave's pattern"

    def _names(self, argv: list[str], pattern: str | None, excerpts: list[str]) -> list[str] | None:
        if pattern is not None:
            if argv[:2] != ["grep", "-aHE"] or len(argv) < 4:
                return None
            if argv[2] != pattern:
                self._say("another pattern than the wave's")
            return self._record_names(argv[3:])
        if argv[:1] == ["cat"] and len(argv) > 1:
            return self._record_names(argv[1:])
        if argv[:1] == ["grep"] and len(argv) > 2:
            names = self._record_names(argv[-1:])
            return names if names and names[0] in excerpts else None
        return None

    def _record_names(self, paths: list[str]) -> list[str] | None:
        names: list[str] = []
        for text in paths:
            path = Path(text) if Path(text).is_absolute() else self._git.root / text
            if path.suffix != ".txt":
                names.append(text)
            elif path.resolve().parent != self._records.directory.resolve():
                return None
            else:
                names.append(path.stem)
        return names

    def _made_again(self, argv: list[str]) -> tuple[bytes, bool]:
        try:
            result = subprocess.run(
                argv,
                cwd=self._git.root,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=120,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise CannotCheck(f"{argv[0]}: {error}") from error
        return result.stdout, result.returncode != 0


class Private:
    """Private data by pattern: the fixed kinds, this host's own, and the repo's."""

    def __init__(self, config: dict) -> None:
        kinds = {**PRIVATE, **_host()}
        self.patterns = {kind: re.compile(pattern) for kind, pattern in kinds.items()}
        for index, pattern in enumerate(_patterns(config, "private_patterns"), 1):
            self.patterns[f"the repo's pattern {index}"] = pattern
        self.allowed = _patterns(config, "private_allow")

    @classmethod
    def here(cls) -> "Private":
        config, problem = repo_config.load_checked(os.getcwd())
        if problem:
            raise CannotCheck(f".claude/harness.toml is {problem}")
        return cls(config)

    def lines(self, data: bytes) -> list[tuple[int, str]]:
        found: list[tuple[int, str]] = []
        text = data.decode("utf-8", errors="replace")
        for number, line in enumerate(text.split("\n"), 1):
            for kind, pattern in self.patterns.items():
                for match in pattern.finditer(line):
                    if not any(allow.fullmatch(match[0]) for allow in self.allowed):
                        found.append((number, kind))
                        break
        return found


def _host() -> dict[str, str]:
    """This host's home, account and uid, read when the check runs."""
    kinds: dict[str, str] = {}
    home = os.environ.get("HOME", "").rstrip("/")
    if home:
        kinds["a home path"] = rf"{PRIVATE['a home path']}|(?<![\w.-]){re.escape(home)}(?![\w.-])"
    try:
        account = getpass.getuser()
    except (OSError, KeyError):
        account = ""
    if len(account) >= 3 and account not in NOT_AN_ACCOUNT:
        kinds["the account name"] = rf"(?<![A-Za-z0-9]){re.escape(account)}(?![A-Za-z0-9])"
    uid = os.getuid()
    if uid:
        kinds["the host uid"] = (
            rf"(?i:\b[a-z_]*(?:uid|owner|user)[a-z_]*\s*[=:]\s*[\"']?){uid}(?!\d)"
            rf"|/(?:tmp/[^\s/]*?|run/user/)(?<![\d]){uid}(?!\d)"
        )
    return kinds


def _names(paths: list[str] | None) -> str:
    if paths is None:
        return "an unreadable state"
    return ", ".join(paths) or "nothing"


def _file_words(argv: list[str]) -> set[str]:
    """A shell's script is read too; a title or an excluded file names no gate."""
    found: set[str] = set()
    after_option = False
    for index, word in enumerate(argv):
        if after_option or word.startswith("-"):
            after_option = word in NOT_GATES
            continue
        shell = any(Path(earlier).name in SHELLS for earlier in argv[: max(index - 1, 0)])
        if index and SHELL_SCRIPT.fullmatch(argv[index - 1]) and shell:
            try:
                found |= _file_words(shlex.split(word))
            except ValueError:
                found |= _file_words(word.split())
            continue
        path = PATH_END.sub("", word, count=1)
        if FILE_PATH.fullmatch(path):
            found.add(path.removeprefix("./"))
    return found


def _runs(word: str, path: str) -> bool:
    """An absolute word matches by two parts at least: a file name alone recurs in a repo."""
    if not word.startswith("/"):
        return path == word or path.endswith(f"/{word}")
    tail = word.lstrip("/").split("/")
    return len(tail) >= 2 and path.split("/")[-2:] == tail[-2:]


def _ends(argv: list[str]) -> list[str]:
    return [word.removeprefix("./") for word in argv]


def _diff_paths(output: list[str], prefixes: tuple[str, ...]) -> list[str]:
    """The paths of a unified diff's file headers, which stand only before its hunks."""
    return [
        line.removeprefix(prefix).split("\t")[0]
        for line in _outside_hunks(output)
        for prefix in prefixes
        if line.startswith(prefix)
    ]


def _outside_hunks(output: list[str]) -> list[str]:
    outside: list[str] = []
    remaining = 0
    for line in output:
        hunk = re.match(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@", line)
        if hunk:
            remaining = sum(int(size) if size is not None else 1 for size in hunk.groups())
        elif remaining > 0:
            remaining -= {" ": 2, "-": 1, "+": 1}.get(line[:1], 2 if line == "" else 0)
        else:
            outside.append(line)
    return outside


def _is_frame(line: str, red: Run) -> bool:
    text = re.sub(r"^\d+[:-]", "", line)
    return text.startswith(("EXPECT=", "[evidence-run]")) or text == red.command


def _is_cause_grep(how: list[str]) -> bool:
    texts = how[2:]
    return (
        how[:2] == ["grep", "-anF"]
        and len(texts) >= 2
        and len(texts) % 2 == 0
        and all(flag == "-e" for flag in texts[::2])
    )


def _patterns(config: dict, key: str) -> list[re.Pattern]:
    value = repo_config.section(config, "evidence").get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise CannotCheck(f"[evidence] {key} is not a list of patterns")
    try:
        return [re.compile(item) for item in value]
    except re.error as error:
        raise CannotCheck(f"[evidence] {key}: {error}") from error


def _report(problems: list[str], summary: str, notes: tuple[str, ...] = ()) -> int:
    """The verdict comes first: a reader goes by how the output starts."""
    problems = list(dict.fromkeys(problems))
    print(f"VIOLATIONS: {len(problems)}" if problems else f"OK: {summary}")
    for problem in problems:
        print(f"- {problem}")
    for note in dict.fromkeys(notes):
        print(f"NOTE: {note}")
    return VIOLATED if problems else HELD


def _reds(args: argparse.Namespace) -> int:
    records = Records(args.records)
    git = Git.here()
    listed = RecordList.read(args.list, git).named(args.prefix)
    check = SetCheck(git, records, listed, args.prefix, git.commit(args.head), Private.here())
    check.run()
    counts = Counter(entry.kind for entry in listed.entries)
    summary = ", ".join(f"{n} {kind}" for kind, n in counts.items())
    return _report(check.problems, summary, tuple(check.notes))


def _run(args: argparse.Namespace) -> int:
    git = Git.here()
    check = RunCheck(git, args.record)
    check.run(git.commit(args.commit), args.command, args.path, args.env, args.same_day)
    return _report(check.problems, f"{args.record.name} stands for a run now")


def _files(args: argparse.Namespace) -> int:
    records = Records(args.records)
    listed = RecordList.read(args.list, Git.here())
    chosen = RecordList([e for e in listed.entries if e.name.startswith(args.prefix)])
    names = records.files(chosen, REDS if args.kind == "reds" else SUITES)
    if not names:
        raise CannotCheck("the list names no such record")
    print("\n".join(str(records.path(name).resolve()) for name in names))
    return HELD


def _built(args: argparse.Namespace) -> int:
    git = Git.here()
    private = Private.here()
    records = Records(args.records)
    listed = RecordList.read(args.list, git).named("")
    commit = git.commit(args.committed) if args.committed else None

    problems: list[str] = []
    in_commit: list[bool] = []
    for path, kinds, pattern in (
        (args.reds, REDS, None),
        (args.suites, SUITES, args.suites_pattern),
    ):
        expected = records.files(listed, kinds)
        if not path.exists():
            problems += [f"{path.name}: missing"] if expected else []
            continue
        built = BuiltFile(git, path, records)
        built.check_builds(pattern, args.excerpt if pattern is None else [])
        made_again = not built.problems
        if commit:
            in_commit.append(built.check_only_adds(commit))
        if made_again:
            built.check_copied(expected, listed.unclaimed())
        built.check_private(private)
        problems += built.problems
    if commit and not any(in_commit):
        raise CannotCheck(f"{commit[:8]} has neither built file; leave out --committed then")
    return _report(problems, "the built files equal their records")


def _share(text: str) -> float:
    """A share as `0.2` or as `1/3`."""
    try:
        if "/" in text:
            above, below = text.split("/", 1)
            value = float(above) / float(below)
        else:
            value = float(text)
    except (ValueError, ZeroDivisionError) as error:
        raise argparse.ArgumentTypeError(f"{text} is not a share") from error
    if not 0 < value <= 1:
        raise argparse.ArgumentTypeError(f"{text} is not between 0 and 1")
    return value


def _sample(args: argparse.Namespace) -> int:
    git = Git.here()
    head = git.commit(args.head)
    listed = RecordList.read(args.list, git).named(args.prefix)
    names = [entry.name for entry in listed.of(REDS)]
    if not names:
        raise CannotCheck("the list names no red")
    size = max(args.floor, math.ceil(len(names) * args.share))
    names.sort(key=lambda name: hashlib.sha256(f"{head} {name}".encode()).hexdigest())
    print("\n".join(sorted(names[:size])))
    return HELD


def _changed_lines(git: Git, base: str, head: str, path: str) -> set[int]:
    found = git.output("diff", "-U0", "--no-renames", base, head, "--", path)
    if found is None:
        raise CannotCheck(f"git diff {base[:8]} {head[:8]} -- {path} failed")
    lines: set[int] = set()
    for line in found.decode(errors="replace").split("\n"):
        hunk = HUNK.match(line)
        if hunk:
            start, count = int(hunk[1]), int(hunk[2]) if hunk[2] is not None else 1
            lines |= set(range(start, start + count))
    return lines


def _mutation_report(args: argparse.Namespace) -> int:
    """Survivors on the lines a range changed, from a mutation-testing report (the
    mutation-testing-elements schema that Stryker and others write)."""
    git = Git.here()
    base, head = git.commit(args.base), git.commit(args.head)
    try:
        report = json.loads(read_bytes(args.report))
        files = report["files"]
    except (ValueError, KeyError, TypeError) as error:
        raise CannotCheck(f"{args.report}: not a mutation-testing report: {error}") from error
    if not isinstance(files, dict) or not files:
        raise CannotCheck(f"{args.report}: the report covers no file")
    root = args.root.strip("/")
    accepted = set(args.accept)
    problems: list[str] = []
    seen = 0
    for name, data in sorted(files.items()):
        path = f"{root}/{name}" if root else name
        changed = _changed_lines(git, base, head, path)
        if not changed:
            continue
        seen += 1
        for mutant in data.get("mutants", []):
            line = mutant.get("location", {}).get("start", {}).get("line")
            if mutant.get("status") not in SURVIVORS or line not in changed:
                continue
            what = " ".join(str(mutant.get("replacement", "")).split())[:80]
            where = f"{path}:{line}"
            text = f"{where} {mutant['status']} {mutant.get('mutatorName', '')}: {what}"
            if where in accepted:
                print(f"accepted {text}")
            else:
                problems.append(text)
    if seen == 0:
        raise CannotCheck(f"no file of the report changed between {base[:8]} and {head[:8]}")
    return _report(problems, f"no unnamed survivor on the lines {base[:8]}..{head[:8]} changed")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="evidence-check")
    commands = parser.add_subparsers(dest="name", required=True)

    def listed(name: str, action, text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=text, description=text)
        command.set_defaults(action=action)
        command.add_argument("--records", type=Path, required=True, help="the link's $R")
        command.add_argument("--list", type=Path, required=True, help="the link's records.list")
        return command

    reds = listed("reds", _reds, "Check every record that the list names.")
    reds.add_argument("--prefix", default="", help="only the records whose names start with it")
    reds.add_argument("--head", required=True, help="notes name what changed since each red")
    files = listed("files", _files, "Print the records a built file copies, in order.")
    files.add_argument("--kind", choices=("reds", "suites"), required=True)
    files.add_argument("--prefix", default="")
    sample = listed("sample", _sample, "Print the reds that an audit reads again.")
    sample.add_argument("--prefix", required=True, help="one task's records, such as t2-")
    sample.add_argument("--head", required=True, help="the link's head")
    sample.add_argument(
        "--share", type=_share, default=SAMPLE_SHARE, help="the share of the reds, 0.2 or 1/3"
    )
    sample.add_argument("--floor", type=int, default=SAMPLE_FLOOR, help="at least this many")
    built = listed("built", _built, "Check the files for git against their records.")
    built.add_argument("--reds", type=Path, required=True)
    built.add_argument("--suites", type=Path, required=True)
    built.add_argument("--suites-pattern", required=True)
    built.add_argument("--excerpt", action="append", default=[], help="a record the wave excerpts")
    built.add_argument("--committed", help="a commit whose files may only get more lines")

    mutation = commands.add_parser(
        "mutation", help="Print the survivors a mutation report leaves on the changed lines."
    )
    mutation.set_defaults(action=_mutation_report)
    mutation.add_argument("--report", type=Path, required=True, help="the mutation-testing JSON")
    mutation.add_argument("--root", default="", help="the report's paths are relative to it")
    mutation.add_argument("--base", required=True, help="the task base")
    mutation.add_argument("--head", required=True, help="the task's commit")
    mutation.add_argument(
        "--accept", action="append", default=[], metavar="PATH:LINE", help="a named finding"
    )

    run = commands.add_parser("run", help="Check that a record can stand for a run now.")
    run.set_defaults(action=_run)
    run.add_argument("record", type=Path)
    run.add_argument("--commit", required=True)
    run.add_argument("--command", required=True)
    run.add_argument("--path", action="append", required=True, help="an input; ./ is all of it")
    run.add_argument("--env", type=Path, help="a fresh record of the environment command")
    run.add_argument("--same-day", action="store_true", help="the command reads the date")
    return parser


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    try:
        return args.action(args)
    except CannotCheck as error:
        print(f"NOT CHECKED: {error}")
        return NOT_CHECKED
