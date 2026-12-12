#!/usr/bin/env python3
"""PostToolUse/Bash: a test run piped into a pager reports the pager's exit code.

`pytest ... | tail -5` exits 0 on a red suite. This has already been read as a
pass, so the reminder fires on the command that caused it, not in review.
`[warn_pipefail] runners` in the repo's harness.toml adds the repo's own runner commands.
Only a runner whose stdout reaches a pager in the same pipeline is warned: a runner that writes
to a file, followed by a pager over that file, keeps its own exit code.
"""

import json
import re
import shlex
import sys

import repo_config

RUNNERS = (
    "pytest",
    "vitest",
    "jest",
    "playwright",
    "npm run test",
    "npm test",
    "make test",
    "make ci",
    "go test",
    "cargo test",
    "mypy",
    "ruff",
)
PAGERS = re.compile(r"\|\s*(tail|head|less|more|grep|sed|awk|cut|sort|uniq|wc)\b")
PAGER_NAMES = frozenset(
    {"tail", "head", "less", "more", "grep", "sed", "awk", "cut", "sort", "uniq", "wc"}
)
SEPARATORS = frozenset({";", "&&", "||", "&"})
STDOUT_AWAY = frozenset({">", ">>", "&>", "&>>", ">&", ">|"})


def _runner_feeds_a_pager(command: str, runners: re.Pattern[str]) -> bool:
    try:
        pipelines = [stages for line in command.splitlines() for stages in _pipelines(line)]
    except ValueError:
        return True
    for stages in pipelines:
        for index, stage in enumerate(stages[:-1]):
            if _is_runner(stage, runners) and any(
                later and later[0] in PAGER_NAMES for later in stages[index + 1 :]
            ):
                return True
    return False


def _is_runner(stage: list[str], runners: re.Pattern[str]) -> bool:
    return (
        bool(stage)
        and stage[0] not in PAGER_NAMES
        and bool(runners.search(" ".join(stage)))
        and not _sends_stdout_away(stage)
    )


def _pipelines(line: str) -> list[list[list[str]]]:
    lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    pipelines: list[list[list[str]]] = [[[]]]
    for token in lexer:
        if token in SEPARATORS:
            pipelines.append([[]])
        elif token in {"|", "|&"}:
            pipelines[-1].append([])
        else:
            pipelines[-1][-1].append(token)
    return pipelines


def _sends_stdout_away(stage: list[str]) -> bool:
    return any(
        token in STDOUT_AWAY and (index == 0 or stage[index - 1] != "2")
        for index, token in enumerate(stage)
    )


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        sys.exit(0)

    command = payload.get("tool_input", {}).get("command", "")
    extra = repo_config.section(repo_config.load(payload.get("cwd")), "warn_pipefail")
    names = (*RUNNERS, *extra.get("runners", ()))
    runners = re.compile(r"(?<!\w)(" + "|".join(re.escape(name) for name in names) + r")(?!\w)")
    if not (runners.search(command) and PAGERS.search(command)):
        sys.exit(0)
    if not _runner_feeds_a_pager(command, runners):
        sys.exit(0)
    if "pipefail" in command or "PIPESTATUS" in command:
        sys.exit(0)

    json.dump(
        {
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "additionalContext": (
                    "The exit code just reported belongs to the last command in the pipe, not to "
                    "the test runner — a failing suite exits 0 through `| tail`. Do not call this "
                    "run green on that basis; re-run with `set -o pipefail;` prefixed, or read the "
                    "runner's own pass/fail summary line."
                ),
            }
        },
        sys.stdout,
    )


if __name__ == "__main__":
    main()
