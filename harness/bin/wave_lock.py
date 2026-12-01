"""One advisory lock per repo, shared by its worktrees, for series that must not overlap.

The owner is a Claude Code session: its id, which a resumed session keeps, says whose the
lock is, and the process that took it says whether that session may have died.
"""

import argparse
import fcntl
import json
import os
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks"))
import repo_config

FREE_OR_MINE, REFUSED, CANNOT_TELL = 0, 1, 2
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")


class LockError(Exception):
    """The lock cannot be read or written, so nothing can be said about it."""


@dataclass(frozen=True)
class Process:
    pid: int | None
    started: str | None
    boot_id: str | None

    @classmethod
    def of_this_session(cls) -> "Process":
        text = os.environ.get("CLAUDE_PID", "")
        pid = int(text) if text.isdigit() else None
        return cls(pid, cls._started(pid), cls._boot())

    def state(self) -> str:
        boot = self._boot()
        if self.pid is None or self.started is None or self.boot_id is None or boot is None:
            return "unknown"
        if boot != self.boot_id:
            return "gone"
        started = self._started(self.pid)
        if started is None and Path(f"/proc/{self.pid}").exists():
            return "unknown"
        return "alive" if started == self.started else "gone"

    @staticmethod
    def _boot() -> str | None:
        try:
            return BOOT_ID.read_text(encoding="ascii").strip() or None
        except OSError:
            return None

    @staticmethod
    def _started(pid: int | None) -> str | None:
        if pid is None:
            return None
        try:
            after_name = Path(f"/proc/{pid}/stat").read_text(errors="replace").rpartition(")")[2]
        except OSError:
            return None
        values = after_name.split()
        return values[19] if len(values) > 19 and values[0] not in ("Z", "X") else None


@dataclass(frozen=True)
class Lock:
    id: str
    session: str
    reason: str
    scope: str
    until: str
    created: str
    pid: int | None
    pid_started: str | None
    boot_id: str | None

    @classmethod
    def parsed(cls, content: bytes) -> "Lock":
        data = json.loads(content.decode("utf-8"))
        if not isinstance(data, dict) or set(data) != {field.name for field in fields(cls)}:
            raise ValueError("its fields are not a lock's")
        for name in ("id", "session", "reason", "scope", "until", "created"):
            if not isinstance(data[name], str):
                raise ValueError(f"{name} is not text")
        if not data["id"] or not data["session"]:
            raise ValueError("it has no id or no session")
        return cls(**data)

    def process(self) -> Process:
        return Process(self.pid, self.pid_started, self.boot_id)

    def described(self) -> str:
        return "\n".join(
            (
                f"  id: {self.id}",
                f"  session: {self.session}",
                f"  process: {self.process().state()}",
                f"  reason: {self.reason}",
                f"  scope: {self.scope}",
                f"  taken: {self.created}, until: {self.until or 'not given'}",
            )
        )


class LockFile:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._mutex = path.with_name(path.name + ".mutex")

    @classmethod
    def of_this_repo(cls) -> "LockFile":
        cwd = os.getcwd()
        common = _git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if common is None:
            raise LockError("not inside a git repository")
        # Only the main tree's own file counts: a worktree's file or an override could name
        # another lock, which would look free.
        root = Path(common).parent
        config, problem = repo_config.read_checked(root / repo_config.CONFIG)
        if problem:
            raise LockError(f".claude/harness.toml is {problem}")
        relative = repo_config.section(config, "lock").get("path")
        if not isinstance(relative, str) or not relative:
            raise LockError("no [lock] path in .claude/harness.toml")
        lock_file = cls(root / relative)
        for path in lock_file.made_paths():
            if _git(str(root), "check-ignore", "-q", "--", str(path)) is None:
                raise LockError(
                    f"{path.name} is not ignored by git, so the lock would dirty every "
                    "evidence key; ignore its whole directory"
                )
        return lock_file

    def made_paths(self) -> list[Path]:
        """An example of every file that the lock's commands make."""
        hidden = self._path.with_name(f".{self._path.name}.x")
        return [self._path, self._mutex, hidden, self._kept("x")]

    def read(self) -> Lock | None:
        try:
            return Lock.parsed(self._path.read_bytes())
        except FileNotFoundError:
            if os.path.lexists(self._path):
                raise LockError(f"{self._path} exists but cannot be opened") from None
            return None
        except OSError as error:
            raise LockError(f"{self._path}: {error.strerror}") from error
        except ValueError as error:
            raise LockError(f"{self._path} is not a lock: {error}") from error

    @contextmanager
    def changes(self) -> Iterator[None]:
        """One change at a time: without this, a break could remove a lock taken after it
        read the old one. Readers need no mutex, because a lock appears and goes whole."""
        try:
            self._mutex.parent.mkdir(parents=True, exist_ok=True)
            with self._mutex.open("a") as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                yield
        except OSError as error:
            raise LockError(f"{self._path}: {error.strerror}") from error

    def create(self, lock: Lock) -> None:
        fd, temporary = tempfile.mkstemp(dir=self._path.parent, prefix=f".{self._path.name}.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(json.dumps(asdict(lock), ensure_ascii=False, indent=2) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.link(temporary, self._path)
        finally:
            os.unlink(temporary)

    def remove(self) -> None:
        self._path.unlink()

    def set_aside(self, lock: Lock) -> Path:
        kept = self._kept(lock.id)
        self._path.rename(kept)
        return kept

    def _kept(self, lock_id: str) -> Path:
        return self._path.with_name(f"{self._path.name}.broken-{lock_id}")


class Commands:
    def __init__(self, lock_file: LockFile, session: str) -> None:
        self._file = lock_file
        self._session = session

    def check(self) -> int:
        lock = self._file.read()
        if lock is None:
            print("FREE")
            return FREE_OR_MINE
        mine = self._is_mine(lock)
        print(f"{'MINE' if mine else 'HELD'}:\n{lock.described()}")
        return FREE_OR_MINE if mine else REFUSED

    def acquire(self, reason: str, scope: str, until: str) -> int:
        if not self._session:
            raise LockError("CLAUDE_CODE_SESSION_ID is not set, so the lock would have no owner")
        with self._file.changes():
            held = self._file.read()
            if held is not None:
                whose = "this session" if self._is_mine(held) else "another session"
                print(f"NOT TAKEN: already held by {whose}:\n{held.described()}")
                return REFUSED
            process = Process.of_this_session()
            lock = Lock(
                id=uuid.uuid4().hex[:12],
                session=self._session,
                reason=reason,
                scope=scope,
                until=until,
                created=datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
                pid=process.pid,
                pid_started=process.started,
                boot_id=process.boot_id,
            )
            self._file.create(lock)
        print(f"TAKEN:\n{lock.described()}")
        return FREE_OR_MINE

    def release(self) -> int:
        with self._file.changes():
            lock = self._file.read()
            if lock is None:
                print("NOT RELEASED: there is no lock. If this session took one, it was broken.")
                return REFUSED
            if not self._is_mine(lock):
                print(f"NOT RELEASED: another session holds it:\n{lock.described()}")
                return REFUSED
            self._file.remove()
        print(f"RELEASED: {lock.id}")
        return FREE_OR_MINE

    def break_lock(self, lock_id: str) -> int:
        with self._file.changes():
            lock = self._file.read()
            if lock is None:
                print("NOT BROKEN: there is no lock.")
                return REFUSED
            if lock.id != lock_id:
                print(f"NOT BROKEN: the lock has another id:\n{lock.described()}")
                return REFUSED
            if lock.process().state() == "alive":
                print(f"NOT BROKEN: the process that took it is alive:\n{lock.described()}")
                return REFUSED
            kept = self._file.set_aside(lock)
        print(f"BROKEN: {lock.id}, kept as {kept.name}")
        return FREE_OR_MINE

    def _is_mine(self, lock: Lock) -> bool:
        return bool(self._session) and lock.session == self._session


def _git(cwd: str, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", cwd, *args], capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="wave-lock")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    acquire = commands.add_parser("acquire")
    acquire.add_argument("--reason", required=True)
    acquire.add_argument("--scope", required=True)
    acquire.add_argument("--until", default="")
    commands.add_parser("release")
    commands.add_parser("break").add_argument("--id", required=True)
    return parser


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    try:
        commands = Commands(
            LockFile.of_this_repo(), os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip()
        )
        match args.command:
            case "check":
                return commands.check()
            case "acquire":
                return commands.acquire(args.reason, args.scope, args.until)
            case "release":
                return commands.release()
            case _:
                return commands.break_lock(args.id)
    except LockError as error:
        print(f"UNREADABLE: {error}")
        return CANNOT_TELL
