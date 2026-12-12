"""Usage: residue-sweep --base <rev> --head <rev> [--term <text>]...

What a diff deleted, and where the tree at <head> still names it: a deleted file by its path and
module name, a class or function that is defined nowhere at <head>, a route that no decorator at
<head> serves. `[residue] exclude` in harness.toml lists the paths not searched, such as dated
records; `python_roots` the directories that module names start under.
Exit 0: nothing names them. 1: something does. 2: the sweep could not run.
"""

import argparse
import ast
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks"))
import repo_config
from evidence_check import Git
from evidence_record import CannotCheck

CLEAN, FOUND, NOT_RUN = 0, 1, 2
ROUTE_METHODS = frozenset(
    {"get", "post", "put", "patch", "delete", "head", "options", "route", "api_route", "websocket"}
)
ROUTE_PARAMETER = r"(\{[^}/]*\}|\$\{[^}/]*\}|:[A-Za-z_][A-Za-z0-9_]*)"
ROUTE_END = r"([^A-Za-z0-9_/{$]|$)"


@dataclass(frozen=True)
class Term:
    text: str
    what: str
    regex: bool = False


class Tree:
    """The tracked files of one commit, as git holds them."""

    def __init__(self, git: Git, commit: str) -> None:
        self.git = git
        self.commit = commit
        listed = git.output("ls-tree", "-r", "--name-only", "-z", commit)
        if listed is None:
            raise CannotCheck(f"cannot list the files of {commit[:8]}")
        self.paths = [path for path in listed.decode(errors="replace").split("\0") if path]

    def python(self, path: str) -> ast.Module | None:
        source = self.git.output("show", f"{self.commit}:{path}")
        if source is None:
            return None
        try:
            return ast.parse(source)
        except (SyntaxError, ValueError):
            return None

    def defines(self, name: str) -> bool:
        pattern = rf"^\s*(async\s+)?(def|class)\s+{re.escape(name)}\b"
        found = self.git.output("grep", "-q", "-E", "-e", pattern, self.commit, "--", "*.py")
        return found is not None


class DeletedNames:
    def __init__(self, base: Tree, head: Tree, roots: list[str]) -> None:
        self._base = base
        self._head = head
        self._roots = [root.strip("/") for root in roots]

    def terms(self) -> list[Term]:
        changed = self._base.git.changed_between(self._base.commit, self._head.commit)
        deleted = sorted(set(self._base.paths) - set(self._head.paths))
        python = [path for path in changed if path.endswith(".py")]
        return [
            *(term for path in deleted for term in self._file_terms(path)),
            *self._symbol_terms(python),
            *self._route_terms(python),
        ]

    def _file_terms(self, path: str) -> list[Term]:
        terms = [Term(self._shortest_tail(path.split("/"), self._head.paths, "/"), "deleted file")]
        module = self._module(path)
        if module:
            live = [name for name in map(self._module, self._head.paths) if name]
            terms.append(Term(self._shortest_tail(module.split("."), live, "."), "deleted module"))
        return terms

    @staticmethod
    def _shortest_tail(parts: list[str], live: list[str], joint: str) -> str:
        """The shortest ending of two parts or more that names no file still there."""
        for start in range(max(len(parts) - 2, 0), 0, -1):
            tail = joint.join(parts[start:])
            if not any(other == tail or other.endswith(joint + tail) for other in live):
                return tail
        return joint.join(parts)

    def _module(self, path: str) -> str | None:
        if not path.endswith(".py"):
            return None
        for root in self._roots:
            if root and not path.startswith(root + "/"):
                continue
            inner = PurePosixPath(path.removeprefix(root + "/") if root else path).with_suffix("")
            parts = inner.parts[:-1] if inner.name == "__init__" else inner.parts
            return ".".join(parts) if len(parts) > 1 else None
        return None

    def _symbol_terms(self, paths: list[str]) -> list[Term]:
        before = {name for path in paths for name in self._defined(self._base, path)}
        after = {name for path in paths for name in self._defined(self._head, path)}
        gone = sorted(name for name in before - after if not self._head.defines(name))
        return [Term(name, "deleted class or function") for name in gone]

    @staticmethod
    def _defined(tree: Tree, path: str) -> set[str]:
        module = tree.python(path) if path in tree.paths else None
        if module is None:
            return set()
        kinds = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        return {
            node.name
            for node in ast.walk(module)
            if isinstance(node, kinds) and not node.name.startswith("__")
        }

    def _route_terms(self, paths: list[str]) -> list[Term]:
        before = {route for path in paths for route in self._routes(self._base, path)}
        after = {route for path in paths for route in self._routes(self._head, path)}
        return [
            Term(self._route_pattern(route), f"deleted route {route}", regex=True)
            for route in sorted(before - after)
            if any(part and not part.startswith("{") for part in route.split("/"))
        ]

    @staticmethod
    def _routes(tree: Tree, path: str) -> set[str]:
        module = tree.python(path) if path in tree.paths else None
        if module is None:
            return set()
        routes: set[str] = set()
        for node in ast.walk(module):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ROUTE_METHODS
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
                and node.args[0].value.startswith("/")
            ):
                continue
            routes.add(re.sub(r"\{[^}]*\}", "{}", node.args[0].value.rstrip("/") or "/"))
        return routes

    @staticmethod
    def _route_pattern(route: str) -> str:
        parts = [ROUTE_PARAMETER if part == "{}" else re.escape(part) for part in route.split("/")]
        return "/".join(parts) + ROUTE_END


class Sweep:
    def __init__(self, git: Git, head: str, exclude: list[str]) -> None:
        self._git = git
        self._head = head
        self._exclude = [f":(exclude){path.strip('/')}" for path in exclude if path.strip("/")]

    def hits(self, term: Term) -> list[str]:
        mode = "-E" if term.regex else "-F"
        words = [] if term.regex else ["-w"]
        found = self._git.output(
            "grep", "-n", "-I", mode, *words, "-e", term.text, self._head, "--", ".",
            *self._exclude,
        )  # fmt: skip
        if found is None:
            return []
        prefix = f"{self._head}:"
        lines = found.decode(errors="replace").splitlines()
        return [line.removeprefix(prefix) for line in lines]


def _strings(config: dict, key: str) -> list[str]:
    value = repo_config.section(config, "residue").get(key, [])
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="residue-sweep",
        description="Name what a diff deleted, and where the tree at --head still names it.",
    )
    parser.add_argument("--base", required=True, help="the commit before the deletion")
    parser.add_argument("--head", required=True, help="the commit after it")
    parser.add_argument("--term", action="append", default=[], help="another text to look for")
    return parser


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    try:
        git = Git.here()
        base, head = Tree(git, git.commit(args.base)), Tree(git, git.commit(args.head))
        config = repo_config.load(os.getcwd())
        terms = DeletedNames(base, head, _strings(config, "python_roots") or [""]).terms()
        terms += [Term(text, "asked for") for text in args.term]
        sweep = Sweep(git, head.commit, _strings(config, "exclude"))
        found = [(term, hits) for term in terms if (hits := sweep.hits(term))]
    except CannotCheck as error:
        print(f"NOT RUN: {error}")
        return NOT_RUN
    for term, hits in found:
        print(f"RESIDUE: {term.text} ({term.what}), {len(hits)} at {head.commit[:8]}")
        print("\n".join(f"  {hit}" for hit in hits))
    looked = ", ".join(term.text for term in terms) or "nothing deleted"
    if found:
        print(f"{len(found)} of {len(terms)} names are still there; looked for: {looked}")
        return FOUND
    print(f"CLEAN: none of {len(terms)} names is still there; looked for: {looked}")
    return CLEAN
