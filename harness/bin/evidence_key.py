#!/usr/bin/env python3
"""Usage: evidence_key.py <evidence-file>

The tree a run sees, as the header lines evidence-run writes before the command. Outside a
git work tree it prints nothing: there is no tree to key.
"""

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks"))
import repo_config

PREFIX = "[evidence-run] "


class Git:
    def __init__(self, root: Path) -> None:
        self._root = root

    def output(self, *args: str) -> str | None:
        try:
            result = subprocess.run(
                ["git", "-C", str(self._root), *args],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return result.stdout if result.returncode == 0 else None


class TreeKey:
    def __init__(self, root: Path, key_paths: list[str], evidence: Path) -> None:
        self._git = Git(root)
        self._root = root
        self._key_paths = key_paths
        self._evidence = evidence

    def lines(self) -> list[str]:
        return [self._tree_line(), *self._porcelain_lines()]

    def _tree_line(self) -> str:
        parts = [f"HEAD={self._object('HEAD')}"]
        parts += [f"HEAD:{path}={self._object(f'HEAD:{path}')}" for path in self._key_paths]
        return f"{PREFIX}tree " + " ".join(parts)

    def _object(self, rev: str) -> str:
        found = self._git.output("rev-parse", "--verify", "--quiet", rev)
        return found.strip() if found else "missing"

    def _porcelain_lines(self) -> list[str]:
        status = self._git.output("status", "--porcelain", "--", *self._pathspec())
        if status is None:
            return [f"{PREFIX}porcelain unreadable"]
        changed = [line for line in status.splitlines() if line]
        if not changed:
            return [f"{PREFIX}porcelain clean"]
        return [f"{PREFIX}porcelain {line}" for line in changed]

    def _pathspec(self) -> list[str]:
        return [*(self._key_paths or ["."]), *self._own_exclusions()]

    def _own_exclusions(self) -> list[str]:
        own = os.path.relpath(self._evidence.resolve(), self._root)
        if own == ".." or own.startswith(f"..{os.sep}"):
            return []
        return [f":(exclude){own}", f":(exclude){own}.raw.log"]


def key_paths(config: dict) -> list[str]:
    value = repo_config.section(config, "evidence").get("key_paths", [])
    if not isinstance(value, list):
        return []
    return [path for path in value if isinstance(path, str) and path]


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__.splitlines()[0], file=sys.stderr)
        return 2
    root = repo_config.repo_root(os.getcwd())
    if root is None:
        return 0
    key = TreeKey(root, key_paths(repo_config.load(os.getcwd())), Path(argv[0]))
    print("\n".join(key.lines()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
