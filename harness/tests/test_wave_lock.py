"""wave-lock in a scratch repo. A session is its CLAUDE_CODE_SESSION_ID, and its process is a
live child of the test, so "gone" means a process that has really exited."""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from harness_support import (
    BIN,
    GIT_ENV_OVERRIDES,
    HARNESS,
    SUBPROCESS_HANG_BUDGET_SECONDS,
    git_init,
)

WAVE_LOCK = BIN / "wave-lock"
LOCK = Path(".local") / "wave.lock"
CONFIG = '[lock]\npath = ".local/wave.lock"\n'
ACQUIRE = ("acquire", "--reason", "plants of task 2", "--scope", "api container")


class Session:
    def __init__(self, repo: Path, name: str) -> None:
        self._repo = repo
        self._name = name
        self.process = subprocess.Popen(["sleep", "600"])

    def run(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(WAVE_LOCK), *args],
            cwd=self._repo,
            env={
                **os.environ,
                "CLAUDE_CODE_SESSION_ID": self._name,
                "CLAUDE_PID": str(self.process.pid),
                **env,
            },
            capture_output=True,
            text=True,
            timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
            check=False,
        )

    def end(self) -> None:
        self.process.kill()
        self.process.wait()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = git_init(tmp_path / "repo")
    (root / ".gitignore").write_text(".local/\n", encoding="utf-8")
    (root / ".claude").mkdir(exist_ok=True)
    (root / ".claude" / "harness.toml").write_text(CONFIG, encoding="utf-8")
    return root


@pytest.fixture
def sessions(repo: Path):
    made = [Session(repo, "session-a"), Session(repo, "session-b")]
    yield made
    for session in made:
        session.end()


def _held(repo: Path) -> dict:
    return json.loads((repo / LOCK).read_text(encoding="utf-8"))


def test_no_lock_is_free(sessions):
    result = sessions[0].run("check")

    assert (result.returncode, result.stdout.strip()) == (0, "FREE")


def test_the_lock_names_its_owner_reason_scope_and_time(repo, sessions):
    first, _ = sessions

    result = first.run(*ACQUIRE, "--until", "about 20 minutes")

    assert result.returncode == 0, result.stderr
    lock = _held(repo)
    assert (lock["session"], lock["pid"]) == ("session-a", first.process.pid)
    assert (lock["reason"], lock["scope"], lock["until"]) == (
        "plants of task 2",
        "api container",
        "about 20 minutes",
    )
    assert lock["id"] in result.stdout
    assert lock["created"].endswith("Z")


def test_its_own_lock_does_not_make_a_session_busy(sessions):
    first, _ = sessions
    first.run(*ACQUIRE)

    result = first.run("check")

    assert result.returncode == 0
    assert "MINE" in result.stdout


def test_a_foreign_lock_is_busy_and_is_named(sessions):
    first, second = sessions
    first.run(*ACQUIRE)

    result = second.run("check")

    assert result.returncode == 1
    for text in ("session-a", "plants of task 2", "api container", "process: alive"):
        assert text in result.stdout


def test_a_caller_without_a_session_sees_every_lock_as_foreign(sessions):
    first, second = sessions
    first.run(*ACQUIRE)

    result = second.run("check", CLAUDE_CODE_SESSION_ID="")

    assert result.returncode == 1


def test_a_caller_without_a_session_cannot_take_the_lock(repo, sessions):
    result = sessions[0].run(*ACQUIRE, CLAUDE_CODE_SESSION_ID="")

    assert result.returncode == 2
    assert not (repo / LOCK).exists()


@pytest.mark.parametrize("holder", [0, 1], ids=["foreign", "own"])
def test_a_held_lock_is_not_taken_again(repo, sessions, holder):
    sessions[holder].run(*ACQUIRE)
    before = _held(repo)

    result = sessions[1].run("acquire", "--reason", "suites", "--scope", "host")

    assert result.returncode == 1
    assert before["id"] in result.stdout
    assert _held(repo) == before


def test_only_one_of_many_racing_sessions_takes_the_lock(repo):
    racers = [Session(repo, f"racer-{n}") for n in range(8)]
    try:
        with ThreadPoolExecutor(len(racers)) as pool:
            results = list(pool.map(lambda racer: racer.run(*ACQUIRE), racers))
    finally:
        for racer in racers:
            racer.end()

    assert sorted(result.returncode for result in results) == [0] + [1] * 7
    winner = next(n for n, result in enumerate(results) if result.returncode == 0)
    assert _held(repo)["session"] == f"racer-{winner}"


def test_only_the_owner_releases(repo, sessions):
    first, second = sessions
    first.run(*ACQUIRE)

    refused = second.run("release")
    assert refused.returncode == 1
    assert (repo / LOCK).exists()

    assert first.run("release").returncode == 0
    assert not (repo / LOCK).exists()
    assert second.run("check").returncode == 0


def test_a_release_that_finds_no_lock_says_so(sessions):
    result = sessions[0].run("release")

    assert result.returncode == 1
    assert "no lock" in result.stdout


def test_a_dead_owner_is_reported_and_the_lock_stays(repo, sessions):
    first, second = sessions
    first.run(*ACQUIRE)
    first.end()

    result = second.run("check")

    assert result.returncode == 1
    assert "process: gone" in result.stdout
    assert second.run(*ACQUIRE).returncode == 1
    assert second.run("release").returncode == 1
    assert (repo / LOCK).exists()


def test_a_reused_pid_is_not_the_owner(repo, sessions):
    first, second = sessions
    first.run(*ACQUIRE)
    lock = _held(repo)
    assert "process: alive" in second.run("check").stdout
    lock["pid_started"] = "1"
    (repo / LOCK).write_text(json.dumps(lock), encoding="utf-8")

    assert "process: gone" in second.run("check").stdout


def test_a_lock_from_an_earlier_boot_is_gone(repo, sessions):
    first, second = sessions
    first.run(*ACQUIRE)
    lock = _held(repo)
    lock["boot_id"] = "an-earlier-boot"
    (repo / LOCK).write_text(json.dumps(lock), encoding="utf-8")

    assert "process: gone" in second.run("check").stdout


def test_an_owner_whose_process_cannot_be_checked_is_unknown(sessions):
    first, second = sessions
    first.run(*ACQUIRE, CLAUDE_PID="")

    assert "process: unknown" in second.run("check").stdout


def test_break_needs_the_exact_id_and_keeps_the_old_lock(repo, sessions):
    first, second = sessions
    first.run(*ACQUIRE)
    first.end()
    lock = _held(repo)

    wrong = second.run("break", "--id", "another-id")
    assert wrong.returncode == 1
    assert _held(repo) == lock

    right = second.run("break", "--id", lock["id"])
    assert right.returncode == 0
    assert not (repo / LOCK).exists()
    kept = repo / f"{LOCK}.broken-{lock['id']}"
    assert json.loads(kept.read_text(encoding="utf-8")) == lock


def test_break_refuses_a_live_owner(repo, sessions):
    first, second = sessions
    first.run(*ACQUIRE)

    result = second.run("break", "--id", _held(repo)["id"])

    assert result.returncode == 1
    assert (repo / LOCK).exists()


@pytest.mark.parametrize(
    "content",
    [b"", b"not json", b"[]", b'{"session": "session-a"}', b"\xff\xfe"],
    ids=["empty", "not-json", "not-a-table", "missing-fields", "not-utf8"],
)
@pytest.mark.parametrize(
    "command", [("check",), ACQUIRE, ("release",), ("break", "--id", "x")], ids=lambda c: c[0]
)
def test_an_unreadable_lock_is_never_free(repo, sessions, content, command):
    (repo / LOCK).parent.mkdir(parents=True)
    (repo / LOCK).write_bytes(content)

    result = sessions[0].run(*command)

    assert result.returncode == 2
    assert "UNREADABLE" in result.stdout
    assert (repo / LOCK).read_bytes() == content


def test_a_lock_that_is_a_directory_or_a_dangling_link_is_unreadable(repo, sessions):
    (repo / LOCK).mkdir(parents=True)
    assert sessions[0].run("check").returncode == 2

    (repo / LOCK).rmdir()
    (repo / LOCK).symlink_to("nowhere")
    assert sessions[0].run("check").returncode == 2


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ("", "no [lock] path"),
        ("[lock]\npath = 3\n", "no [lock] path"),
        ("[lock\n", "invalid TOML"),
    ],
    ids=["unset", "wrong-type", "broken-config"],
)
def test_a_missing_or_broken_lock_setting_is_not_free(repo, sessions, config, message):
    (repo / ".claude" / "harness.toml").write_text(config, encoding="utf-8")

    result = sessions[0].run("check")

    assert result.returncode == 2
    assert message in result.stdout


def test_a_lock_path_that_git_does_not_ignore_is_refused(repo, sessions):
    (repo / ".gitignore").write_text("", encoding="utf-8")

    result = sessions[0].run(*ACQUIRE)

    assert result.returncode == 2
    assert "not ignored" in result.stdout
    assert not (repo / LOCK).exists()


def test_outside_a_repo_the_lock_cannot_be_read(tmp_path):
    result = subprocess.run(
        ["bash", str(WAVE_LOCK), "check"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
        check=False,
    )

    assert result.returncode == 2
    assert "not inside a git repository" in result.stdout


@pytest.mark.parametrize(
    "ignored",
    [
        ".local/wave.lock",
        ".local/wave.lock\n.local/wave.lock.mutex",
        ".local/wave.lock*",
    ],
    ids=["lock-only", "no-temporary-file", "no-hidden-file"],
)
def test_every_file_the_lock_makes_must_be_ignored(repo, sessions, ignored):
    (repo / ".gitignore").write_text(f"{ignored}\n", encoding="utf-8")
    first, _ = sessions

    result = first.run(*ACQUIRE)

    assert result.returncode == 2
    assert "not ignored" in result.stdout
    assert not (repo / ".local").exists()


def test_an_override_cannot_point_at_another_lock(repo, tmp_path, sessions):
    first, second = sessions
    first.run(*ACQUIRE)
    other = tmp_path / "other.toml"
    other.write_text('[lock]\npath = ".local/other.lock"\n', encoding="utf-8")

    result = second.run("check", WAVE_HARNESS_CONFIG=str(other))

    assert result.returncode == 1
    assert "session-a" in result.stdout


@pytest.mark.parametrize("config", [CONFIG, '[lock]\npath = ".local/other.lock"\n', None])
def test_a_linked_worktree_shares_the_lock_of_the_main_tree(repo, tmp_path, sessions, config):
    env = {**os.environ, **GIT_ENV_OVERRIDES}
    for args in (
        ("add", ".gitignore", ".claude/harness.toml"),
        ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "x"),
        ("worktree", "add", "-q", str(tmp_path / "linked")),
    ):
        subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)
    linked_config = tmp_path / "linked" / ".claude" / "harness.toml"
    if config is None:
        linked_config.unlink()
    else:
        linked_config.write_text(config, encoding="utf-8")
    first, _ = sessions
    first.run(*ACQUIRE)
    linked = Session(tmp_path / "linked", "session-c")

    try:
        result = linked.run("check")
    finally:
        linked.end()

    assert result.returncode == 1
    assert "session-a" in result.stdout


def _run_checked(tmp_path: Path, body: str, *args: str) -> int:
    (tmp_path / "a_tool.py").write_text(body, encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(HARNESS / "bin" / "run_checked.py"), "a_tool", *args],
        env={**os.environ, "PYTHONPATH": str(tmp_path)},
        capture_output=True,
        timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
        check=False,
    ).returncode


@pytest.mark.parametrize("verdict", [0, 1, 2])
def test_a_verdict_passes_through(tmp_path, verdict):
    assert _run_checked(tmp_path, f"def main(argv): return {verdict}") == 10 + verdict


@pytest.mark.parametrize(
    "body",
    [
        "raise RuntimeError('boom')",
        "import nothing_by_this_name",
        "(",
        "def main(argv): raise ValueError('boom')",
        "def main(argv): raise SystemExit(1)",
        "def main(argv): raise SystemExit(0)",
        "def main(argv): return None",
        "def main(argv): return True",
        "def main(argv): return 7",
    ],
)
def test_a_tool_that_gives_no_verdict_exits_2(tmp_path, body):
    assert _run_checked(tmp_path, body) == 12


ARGPARSE_TOOL = (
    "import argparse\n"
    "def main(argv):\n"
    "    parser = argparse.ArgumentParser()\n"
    "    parser.add_subparsers().add_parser('copy')\n"
    "    parser.parse_args(argv)\n"
    "    return 1\n"
)


@pytest.mark.parametrize("args", [("--help",), ("copy", "-h")])
def test_a_help_request_exits_10(tmp_path, args):
    assert _run_checked(tmp_path, ARGPARSE_TOOL, *args) == 10


@pytest.mark.parametrize(
    ("body", "args"),
    [
        ("def main(argv): raise SystemExit(2)", ("--help",)),
        ("def main(argv): raise SystemExit(0)", ("--name", "x")),
        (ARGPARSE_TOOL, ("--bogus",)),
    ],
)
def test_an_exit_that_is_not_a_help_answer_gives_no_verdict(tmp_path, body, args):
    assert _run_checked(tmp_path, body, *args) == 12


@pytest.mark.parametrize("tool", ["wave-lock", "evidence-check"])
@pytest.mark.parametrize("stand_in", ["exit 0", "exit 1", "kill -9 $$", None])
def test_a_python_that_does_not_run_the_tool_gives_no_verdict(tmp_path, tool, stand_in):
    env = {**os.environ, "PYTHONHOME": "/nonexistent"}
    if stand_in is not None:
        (tmp_path / "python3").write_text(f"#!/bin/sh\n{stand_in}\n", encoding="utf-8")
        (tmp_path / "python3").chmod(0o755)
        env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"}

    result = subprocess.run(
        ["bash", str(BIN / tool), "check"],
        env=env,
        capture_output=True,
        timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
        check=False,
    )

    assert result.returncode == 2
