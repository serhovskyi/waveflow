"""An evidence record as evidence-run writes it: whole runs, and nothing between them."""

import re
import shlex
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
MARK = "[evidence-run] "
AFTER = f"{MARK}after "
TREE = f"{MARK}tree "
PORCELAIN = f"{MARK}porcelain "
# Output without a final newline leaves the `ran` line at the end of its last line.
RAN = re.compile(r"^(?P<glued>.*?)\[evidence-run\] ran (?P<start>\S+) to (?P<end>\S+)$")
EXIT = re.compile(r"^EXIT=(\d+)$")
DROPPED = re.compile(
    r"^\[evidence-run\] dropped (\d+) of (\d+) output lines as runner noise; full output: "
)
FILTER_FAILED = f"{MARK}the filter failed; the output above is whole"
READERS = frozenset({"grep", "cat", "sed", "head", "tail"})


def plain(text: str) -> str:
    return ANSI_ESCAPE.sub("", text)


def is_cause_grep(argv: list[str], red: str) -> bool:
    *how, file = argv or [""]
    texts = how[2:]
    return (
        how[:2] == ["grep", "-anF"]
        and len(texts) >= 2
        and len(texts) % 2 == 0
        and all(flag == "-e" for flag in texts[::2])
        and Path(file).name in (red, f"{red}.raw.log")
    )


class CannotCheck(Exception):
    """The check could not run. It says nothing about the records."""


def decoded(command: str) -> list[str]:
    """The argv of a command line that the shell's `printf %q` wrote."""
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def read_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as error:
        raise CannotCheck(f"{path}: {error.strerror}") from error


@dataclass(frozen=True)
class Tree:
    """What a run's key lines say about the tree: its commit, its paths and its changes."""

    lines: tuple[str, ...]

    @property
    def head(self) -> str | None:
        return self._keys().get("HEAD")

    def _keys(self) -> dict[str, str]:
        if not self.lines[0].startswith(TREE):
            return {}
        parts = self.lines[0].removeprefix(TREE).split(" ")
        return dict(part.split("=", 1) for part in parts if "=" in part)

    def covers(self, path: str) -> bool:
        """Whether the porcelain lines would show a change under this path."""
        scopes = [key.removeprefix("HEAD:") for key in self._keys() if key != "HEAD"]
        return not scopes or any(contains(scope, path) for scope in scopes)

    def changed(self) -> list[str] | None:
        """The changed paths of the porcelain, or None when it could not be read."""
        lines = [line.removeprefix(PORCELAIN) for line in self.lines[1:]]
        if not lines or lines == ["unreadable"]:
            return None
        return [] if lines == ["clean"] else porcelain_paths(lines)


@dataclass
class Run:
    before: Tree
    command: str
    output: list[str] = field(default_factory=list)
    ran: tuple[str, str] = ("", "")
    after_lines: tuple[str, ...] = ()
    expect: str | None = None
    exit: int = -1

    @property
    def argv(self) -> list[str]:
        return decoded(self.command)

    @property
    def text(self) -> str:
        return " ".join(self.argv)

    @property
    def program(self) -> str:
        return Path(self.argv[0]).name if self.argv else ""

    @property
    def after(self) -> Tree | None:
        """The tree after the run, or None when the record does not show it."""
        if self.after_lines == (f"{AFTER}tree unchanged",):
            return self.before
        lines = tuple(MARK + line.removeprefix(AFTER) for line in self.after_lines)
        return Tree(lines) if lines and lines[0].startswith(TREE) and lines[1:] else None

    def changed(self) -> list[str] | None:
        return self.before.changed()

    def started(self) -> datetime | None:
        return _stamp(self.ran[0])

    def ended(self) -> datetime | None:
        return _stamp(self.ran[1])

    def frame(self) -> tuple:
        """Everything but the output, which the record may hold filtered."""
        return (self.before, self.command, self.ran, self.after_lines, self.expect, self.exit)


@dataclass
class Record:
    name: str
    runs: list[Run]
    strays: list[int]

    @classmethod
    def read(cls, path: Path, name: str | None = None) -> "Record":
        text = read_bytes(path).decode("utf-8", errors="surrogateescape")
        lines = text.split("\n")
        if lines[-1] == "":
            lines.pop()
        return cls(name or path.name, *cls._parsed(lines))

    @staticmethod
    def _parsed(lines: list[str]) -> tuple[list[Run], list[int]]:
        runs: list[Run] = []
        strays: list[int] = []
        at = 0
        while at < len(lines):
            parsed = _run_at(lines, at)
            if parsed is None:
                strays.append(at + 1)
                at += 1
            else:
                run, at = parsed
                runs.append(run)
        return runs, strays

    @property
    def last(self) -> Run:
        return self.runs[-1]

    def problems(self, raw_path: Path) -> list[str]:
        """What shows that the runner did not write this record as it stands."""
        found = [f"{self.name}: line {line} is outside any run" for line in self.strays[:1]]
        if not self.runs:
            return [*found, f"{self.name}: no run in it"]
        if not raw_path.is_file():
            return [*found, f"{self.name}: no raw log"]
        raw = Record.read(raw_path)
        if len(raw.runs) != len(self.runs):
            found.append(f"{self.name}: {len(self.runs)} runs, but its raw log has {len(raw.runs)}")
        for number, (run, full) in enumerate(zip(self.runs, raw.runs, strict=False), 1):
            if run.frame() != full.frame():
                found.append(f"{self.name}: run {number} differs from its raw log")
            elif not _is_written_from(run.output, full.output):
                found.append(f"{self.name}: the output of run {number} is not its raw log's")
        return found


def contains(scope: str, path: str) -> bool:
    scope, path = scope.strip("/"), path.strip("/")
    return scope in ("", ".") or path == scope or path.startswith(scope + "/")


def porcelain_paths(lines: list[str]) -> list[str]:
    """`XY path` lines as paths; a rename is both of its paths."""
    paths: list[str] = []
    for line in lines:
        paths += [path.strip('"') for path in line[3:].split(" -> ")]
    return sorted(paths)


def _run_at(lines: list[str], at: int) -> tuple[Run, int] | None:
    if not lines[at].startswith(TREE):
        return None
    header = [lines[at]]
    at += 1
    while at < len(lines) and lines[at].startswith(PORCELAIN):
        header.append(lines[at])
        at += 1
    if at >= len(lines):
        return None
    run = Run(Tree(tuple(header)), lines[at])
    for index in range(at + 1, len(lines)):
        ran = RAN.match(lines[index])
        end = _end(lines, index + 1) if ran else None
        if ran is None or end is None:
            run.output.append(lines[index])
            continue
        if ran["glued"]:
            run.output.append(ran["glued"])
        run.ran = (ran["start"], ran["end"])
        run.after_lines, run.expect, run.exit, next_at = end
        return run, next_at
    return None


def _end(lines: list[str], at: int) -> tuple[tuple[str, ...], str | None, int, int] | None:
    first = at
    while at < len(lines) and lines[at].startswith(AFTER):
        at += 1
    after, expect = tuple(lines[first:at]), None
    if at < len(lines) and lines[at].startswith("EXPECT="):
        expect = lines[at]
        at += 1
    exit_line = EXIT.match(lines[at]) if at < len(lines) else None
    return (after, expect, int(exit_line[1]), at + 1) if exit_line else None


def _stamp(text: str) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError:
        return None
    return stamp if stamp.tzinfo else None


def _is_written_from(output: list[str], raw: list[str]) -> bool:
    """Whether the runner wrote this output from that raw output: all of it, or, under its
    own note, exactly as many of its lines as the note leaves, in order."""
    if output and output[-1] == FILTER_FAILED:
        return output[:-1] == raw
    note = DROPPED.match(output[-1]) if output else None
    if note is None:
        return output == raw
    kept = output[:-1]
    dropped, total = map(int, note.groups())
    remaining = iter([plain(line) for line in raw])
    in_order = all(line in remaining for line in kept)
    return in_order and total == len(raw) and dropped == total - len(kept)
