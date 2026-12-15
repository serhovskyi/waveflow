"""A planted red in one fixed order, so that its records pass `evidence-check reds` as they stand:
keep the original, mutate, record the diff, rebuild, run the red, restore, compare, check clean.

Whatever happens to the red, the planted files are restored before the script ends."""

import argparse
import contextlib
import os
import re
import shlex
import shutil
import signal
import subprocess
from pathlib import Path, PurePosixPath

from evidence_check import Git
from evidence_expect import literal
from evidence_record import CannotCheck, Record, plain, porcelain_paths

PLANTED, NO_CLAIM, NOT_RUN = 0, 1, 2
BIN = Path(__file__).resolve().parent
NAME = re.compile(r"[\w][\w.-]*")
PARTS = ("diff", "red", "cause", "restored")
SHELLS = frozenset({"sh", "bash", "dash", "ash", "zsh", "busybox"})
SHELL_SCRIPT_FLAG = re.compile(r"-[A-Za-z]*c[A-Za-z]*")
PIPES = frozenset({"|", "|&"})
COMPARE = ("diff", "-ruN", "-x", "__pycache__")


class Stop(Exception):
    def __init__(self, verdict: int, reason: str) -> None:
        super().__init__(reason)
        self.verdict = verdict
        self.reason = reason


class Interrupted(Exception):
    pass


def _interrupted(signum: int, _frame) -> None:
    raise Interrupted(signal.Signals(signum).name)


class TreePlace:
    """The files in the work tree; each original is kept under the records, which git ignores."""

    def __init__(self, git: Git, orig: Path) -> None:
        self._git = git
        self._root = git.root
        self.orig = orig

    def check(self, path: str) -> None:
        if self._git.output("ls-files", "--error-unmatch", "--", path) is None:
            raise Stop(NOT_RUN, f"{path} is not a tracked file")

    def read(self, path: str) -> bytes:
        return (self._root / path).read_bytes()

    def keep(self, path: str) -> None:
        kept = self.orig / f"{path}.orig"
        kept.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self._root / path, kept)

    def write(self, path: str, data: bytes) -> None:
        (self._root / path).write_bytes(data)

    def restore(self, path: str) -> bool:
        shutil.copyfile(self.orig / f"{path}.orig", self._root / path)
        return self.read(path) == (self.orig / f"{path}.orig").read_bytes()

    def diff_runs(self, paths: list[str]) -> list[list[str]]:
        return [["git", "status", "--porcelain"], ["git", "diff", "--", *paths]]

    def diff_held(self, record: Record, paths: list[str]) -> bool:
        status = [run for run in record.runs if run.argv[:2] == ["git", "status"]]
        return bool(status) and porcelain_paths(status[-1].output) == sorted(paths)

    def restored_runs(self, paths: list[str]) -> list[list[str]]:
        relative = self.orig.relative_to(self._root)
        compares = [["cmp", f"{relative}/{path}.orig", path] for path in paths]
        return [*compares, ["git", "diff", "--exit-code", "--stat", "--", *paths]]

    def forget(self) -> None:
        shutil.rmtree(self.orig, ignore_errors=True)
        with contextlib.suppress(OSError):
            self.orig.parent.rmdir()


class CopyPlace:
    """The files of a planted copy, reached through a container's exec when there is one. The
    clean copy is the original: a restore copies from it."""

    def __init__(self, prefix: list[str], clean: str, planted: str, root: Path) -> None:
        self._prefix = prefix
        self._clean = clean
        self.planted = planted
        self._root = root

    def _run(self, *words: str, data: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
        try:
            return subprocess.run(
                [*self._prefix, *words],
                cwd=self._root,
                input=data,
                stdin=None if data is not None else subprocess.DEVNULL,
                capture_output=True,
                timeout=600,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise Stop(NOT_RUN, f"{words[0]} in the copy: {error}") from error

    def prepare(self) -> None:
        if self._run("test", "-d", self._clean).returncode != 0:
            raise Stop(NOT_RUN, f"the clean copy {self._clean} is not a directory")
        if self._run("test", "-e", self.planted).returncode != 0:
            made = self._run("cp", "-R", self._clean, self.planted)
            if made.returncode != 0:
                raise Stop(NOT_RUN, f"cp -R {self._clean} {self.planted} failed")
        if self._run(*COMPARE, self._clean, self.planted).returncode != 0:
            raise Stop(
                NOT_RUN,
                f"{self.planted} differs from {self._clean} before the plant; "
                "plant in a new copy of the clean one",
            )

    def check(self, path: str) -> None:
        if self._run("test", "-f", f"{self.planted}/{path}").returncode != 0:
            raise Stop(NOT_RUN, f"{path} is not a file in {self.planted}")

    def read(self, path: str) -> bytes:
        found = self._run("cat", f"{self.planted}/{path}")
        if found.returncode != 0:
            raise Stop(NOT_RUN, f"cannot read {path} in {self.planted}")
        return found.stdout

    def keep(self, path: str) -> None:
        pass

    def write(self, path: str, data: bytes) -> None:
        written = self._run("sh", "-c", 'cat > "$1"', "sh", f"{self.planted}/{path}", data=data)
        if written.returncode != 0:
            raise Stop(NOT_RUN, f"cannot write {path} in {self.planted}")

    def restore(self, path: str) -> bool:
        copied = self._run("cp", f"{self._clean}/{path}", f"{self.planted}/{path}")
        same = self._run("cmp", f"{self._clean}/{path}", f"{self.planted}/{path}")
        return copied.returncode == 0 and same.returncode == 0

    def diff_runs(self, _paths: list[str]) -> list[list[str]]:
        return [[*self._prefix, *COMPARE, self._clean, self.planted]]

    def diff_held(self, record: Record, _paths: list[str]) -> bool:
        return record.last.exit == 1

    def restored_runs(self, paths: list[str]) -> list[list[str]]:
        compares = [
            [*self._prefix, "cmp", f"{self._clean}/{path}", f"{self.planted}/{path}"]
            for path in paths
        ]
        return [*compares, *self.diff_runs(paths)]

    def forget(self) -> None:
        pass


class Plant:
    def __init__(self, args: argparse.Namespace) -> None:
        if not NAME.fullmatch(args.name):
            raise Stop(NOT_RUN, f"{args.name} is not a record name")
        self._args = args
        self._git = Git.here()
        self._root = self._git.root.resolve()
        self._name = args.name
        self._expect = args.expect
        self._red = args.red
        self._busy = shlex.split(args.busy) if args.busy else []
        self._rebuild = shlex.split(args.rebuild) if args.rebuild else []
        self._records = self._records_inside()
        self._commit = self._git.commit("HEAD")
        self.place = self._place()
        self._mutations: dict[str, bytes] = {}

    def _records_inside(self) -> Path:
        records = self._args.records.resolve()
        try:
            relative = records.relative_to(self._root)
        except ValueError:
            relative = None
        probe = f"{relative}/orig/{self._name}/x"
        if (
            relative is None
            or not records.is_dir()
            or self._git.output("check-ignore", "-q", probe) is None
        ):
            raise Stop(NOT_RUN, "--records must be an ignored directory inside the repo")
        return relative

    def check(self) -> None:
        if any((self._root / self._file(part)).exists() for part in PARTS):
            raise Stop(NOT_RUN, f"{self._name} already has records; a new plant needs a new name")
        for words, what in ((self._red, "the red"), (self._rebuild, "the rebuild")):
            if _piped(words):
                raise Stop(NOT_RUN, f"{what} runs through a pipe, which can hide its exit")
        if self._git.output("status", "--porcelain") != b"":
            raise Stop(NOT_RUN, "the tree is not clean")
        if isinstance(self.place, CopyPlace):
            self.place.prepare()
        self._mutations = self._mutated()

    def _place(self) -> TreePlace | CopyPlace:
        if self._args.mode == "tree":
            return TreePlace(self._git, self._root / self._records / "orig" / self._name)
        clean, planted = self._args.clean.rstrip("/"), self._args.planted.rstrip("/")
        if not clean.startswith("/") or not planted.startswith("/"):
            raise Stop(NOT_RUN, "--clean and --planted must be absolute directories")
        if clean == planted or planted.startswith(f"{clean}/"):
            raise Stop(NOT_RUN, "--planted must be a directory of its own, outside --clean")
        if not re.search(rf"(?<![\w./-]){re.escape(planted)}(?![\w.-])", " ".join(self._red)):
            raise Stop(NOT_RUN, f"the red command does not name the planted copy {planted}")
        return CopyPlace(shlex.split(self._args.exec or ""), clean, planted, self._root)

    def _mutated(self) -> dict[str, bytes]:
        changed: dict[str, bytes] = {}
        for path, old, new in self._args.replace:
            if not _inside(path):
                raise Stop(NOT_RUN, f"{path} is not a path inside the tree or the copy")
            if old == new:
                raise Stop(NOT_RUN, f"{path}: the replacement changes nothing")
            if path not in changed:
                self.place.check(path)
                changed[path] = self.place.read(path)
            count = changed[path].count(os.fsencode(old))
            if count != 1:
                raise Stop(NOT_RUN, f"{path}: the text to replace occurs {count} times, not once")
            changed[path] = changed[path].replace(os.fsencode(old), os.fsencode(new))
        return changed

    def _file(self, part: str) -> str:
        return f"{self._records}/{self._name}-{part}.txt"

    def _record(self, part: str, words: list[str], expect: str | None = None) -> int:
        env = {key: value for key, value in os.environ.items() if key != "EVIDENCE_EXPECT"}
        if expect is not None:
            env["EVIDENCE_EXPECT"] = expect
        return subprocess.run(
            ["bash", str(BIN / "evidence-run"), "--raw", self._file(part), *words],
            cwd=self._root,
            env=env,
            stdin=subprocess.DEVNULL,
            check=False,
        ).returncode

    def run(self) -> None:
        paths = list(self._mutations)
        if self._busy and self._record("diff", self._busy) != 0:
            raise Stop(NO_CLAIM, "the busy check stopped it, and nothing was planted")
        kept: list[str] = []
        try:
            for path in paths:
                self.place.keep(path)
                kept.append(path)
            for path, data in self._mutations.items():
                self.place.write(path, data)
            failure = self._planted(paths)
        finally:
            if unrestored := [path for path in kept if not self._restore(path)]:
                raise Stop(NOT_RUN, f"RESTORE FAILED: {', '.join(unrestored)}; originals kept")
        self._restored(paths)
        if failure:
            raise Stop(NO_CLAIM, failure)

    def _restore(self, path: str) -> bool:
        try:
            return self.place.restore(path)
        except (OSError, Stop):
            return False

    def _planted(self, paths: list[str]) -> str | None:
        for words in self.place.diff_runs(paths):
            self._record("diff", words)
        if not self.place.diff_held(Record.read(self._root / self._file("diff")), paths):
            return "the diff does not show the plant alone, so no red ran"
        if self._rebuild and self._record("red", self._rebuild) != 0:
            return "the rebuild failed, so no red ran"
        exit_code = self._record("red", self._red, expect=self._expect)
        red = Record.read(self._root / self._file("red")).last
        hit = f"EXPECT=hit {self._expect} :: "
        if exit_code == 0 or not (red.expect or "").startswith(hit):
            return f"it did not go red for its reason: EXIT={red.exit}, {red.expect}"
        line = (red.expect or "").removeprefix(hit)
        if not any(line in plain(shown) for shown in red.output):
            raw = f"{self._file('red')}.raw.log"
            if self._record("cause", ["grep", "-anF", "-e", line, raw]) != 0:
                return "its matched line is not in its raw log, so no cause record shows it"
        return None

    def _restored(self, paths: list[str]) -> None:
        runs = self.place.restored_runs(paths)
        if isinstance(self.place, TreePlace) and self._rebuild:
            runs.append(self._rebuild)
        failed = [shlex.join(words) for words in runs if self._record("restored", words) != 0]
        if failed:
            raise Stop(NOT_RUN, f"RESTORE FAILED: {'; '.join(failed)} did not exit 0")
        self.place.forget()

    def entry(self) -> str:
        kind = "plant" if self._args.mode == "tree" else "copy"
        return f"{kind} {self._name} {self._commit} {self._expect}"


def _inside(path: str) -> bool:
    pure = PurePosixPath(path)
    return pure.parts not in ((), (".",)) and not pure.is_absolute() and ".." not in pure.parts


def _piped(words: list[str]) -> bool:
    for at, word in enumerate(words):
        if Path(word).name not in SHELLS:
            continue
        flags = words[at + 1 :]
        for index, flag in enumerate(flags):
            if not flag.startswith("-"):
                break
            if SHELL_SCRIPT_FLAG.fullmatch(flag) and index + 1 < len(flags):
                tokens = _tokens(flags[index + 1])
                if tokens is None or PIPES & set(tokens) or _piped(tokens):
                    return True
                break
    return False


def _tokens(script: str) -> list[str] | None:
    lexer = shlex.shlex(script, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:
        return None


FIXED_HELP = "match --expect as written; the records and the list line name it escaped"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="evidence-plant",
        description="Plant a red, record it and restore it, in the order that reds checks.",
    )
    modes = parser.add_subparsers(dest="mode", required=True)

    def mode(name: str, text: str) -> argparse.ArgumentParser:
        command = modes.add_parser(name, help=text, description=text)
        command.add_argument("--records", type=Path, required=True, help="the link's $R")
        command.add_argument("--name", required=True, help="the red's name, such as t2-no-guard")
        command.add_argument("--expect", required=True, help="the gate row's red text")
        command.add_argument("--fixed", action="store_true", help=FIXED_HELP)
        command.add_argument(
            "--replace",
            nargs=3,
            action="append",
            required=True,
            metavar=("PATH", "OLD", "NEW"),
            help="replace OLD, which must occur once in PATH, with NEW; repeatable",
        )
        command.add_argument("--busy", help="the busy check, run first into <name>-diff.txt")
        command.add_argument("--rebuild", help="run after the plant, before the red")
        command.add_argument("red", nargs=argparse.REMAINDER, help="-- the red's command")
        return command

    row = modes.add_parser(
        "row",
        help="Print the permission row for a plant, from the commit it will be made in.",
        description="Print the permission row for a plant, from the commit it will be made in.",
    )
    row.add_argument("--at", required=True, help="the commit the copy will be made of")
    row.add_argument("--name", required=True, help="the red's name, such as t2-no-guard")
    row.add_argument("--expect", required=True, help="the gate row's red text")
    row.add_argument("--fixed", action="store_true", help=FIXED_HELP)
    row.add_argument(
        "--replace",
        nargs=3,
        action="append",
        required=True,
        metavar=("PATH", "OLD", "NEW"),
        help="the same --replace the plant will run; OLD must occur once in PATH at --at",
    )
    row.add_argument("red", nargs=argparse.REMAINDER, help="-- the red's command")

    mode("tree", "Plant in the work tree; the original is kept under $R/orig/<name>/.")
    copy = mode("copy", "Plant in a planted copy; the clean copy is the original.")
    copy.add_argument("--clean", required=True, help="the clean copy, an absolute directory")
    copy.add_argument("--planted", required=True, help="the planted copy, made from --clean")
    copy.add_argument("--exec", help="the container exec prefix, one that passes stdin")
    return parser


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    args.red = args.red[1:] if args.red[:1] == ["--"] else args.red
    if args.fixed:
        args.expect = literal(args.expect)
    if args.mode == "row":
        return _row(args)
    if not args.red:
        print("NOT RUN: no red command after --")
        return NOT_RUN
    for name in ("SIGTERM", "SIGHUP"):
        signal.signal(getattr(signal, name), _interrupted)
    plant: Plant | None = None
    try:
        plant = Plant(args)
        plant.check()
        plant.run()
    except Stop as stop:
        return _stopped(args, stop)
    except Interrupted as signal_name:
        return _stopped(args, Stop(NOT_RUN, f"stopped by {signal_name}, and restored"))
    except CannotCheck as error:
        return _stopped(args, Stop(NOT_RUN, str(error)))
    print(f"PLANTED: {args.name} went red for its reason, and is restored")
    print(f"records.list: {plant.entry()}")
    return PLANTED


def _row(args: argparse.Namespace) -> int:
    """The row a permission names a plant by: its file, line and texts are read from the commit
    the copy is made of, so they cannot drift from what the plant will change."""
    try:
        git = Git.here()
        commit = git.commit(args.at)
        changes = [_located(git, commit, path, old, new) for path, old, new in args.replace]
    except (Stop, CannotCheck) as error:
        print(f"NOT RUN: {args.name}: {getattr(error, 'reason', error)}")
        return NOT_RUN
    row = (
        f"plant {args.name} in a copy of {commit[:12]}: {'; '.join(changes)}; "
        f"expected red `{args.expect}`; restored after the red"
    )
    if args.red:
        row += f"; red command: {shlex.join(args.red)}"
    print(f"permission row: {row}")
    return PLANTED


def _located(git: Git, commit: str, path: str, old: str, new: str) -> str:
    if not _inside(path):
        raise Stop(NOT_RUN, f"{path} is not a path inside the tree")
    if old == new:
        raise Stop(NOT_RUN, f"{path}: the replacement changes nothing")
    data = git.output("show", f"{commit}:{path}")
    if data is None:
        raise Stop(NOT_RUN, f"{path} is not in {commit[:12]}")
    text = os.fsencode(old)
    count = data.count(text)
    if count != 1:
        raise Stop(NOT_RUN, f"{path}: the text to replace occurs {count} times at {commit[:12]}")
    line = data[: data.index(text)].count(b"\n") + 1
    return f"{path}:{line} `{old}` -> `{new}`"


def _stopped(args: argparse.Namespace, stop: Stop) -> int:
    print(f"{'NO CLAIM' if stop.verdict == NO_CLAIM else 'NOT RUN'}: {args.name}: {stop.reason}")
    if stop.verdict == NO_CLAIM:
        print(f"records.list: unclaimed {args.name} - {stop.reason}")
    return stop.verdict
