"""residue-sweep in a scratch repo: what a commit deleted is looked for at its head, outside the
paths harness.toml excludes, and a name that only moved is not residue."""

import os
import subprocess
from pathlib import Path

import pytest
from harness_support import BIN, GIT_ENV_OVERRIDES, SUBPROCESS_HANG_BUDGET_SECONDS, git_init

IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
CONFIG = """\
[residue]
exclude = ["docs/adr"]
python_roots = ["api"]
"""
SERVICE = """\
from fastapi import APIRouter

router = APIRouter()


class OrderLedger:
    def balance(self) -> int:
        return 0


def order_total() -> int:
    return 1


@router.get("/orders/{order_id}")
def read_order(order_id: int) -> int:
    return order_id


@router.put("/orders/{order_id}")
def write_order(order_id: int) -> int:
    return order_id
"""
REMAINING = """\
from fastapi import APIRouter

router = APIRouter()


def order_total() -> int:
    return 1


@router.put("/orders/{order_id}")
def write_order(order_id: int) -> int:
    return order_id
"""


class Repo:
    def __init__(self, tmp_path: Path, config: str = CONFIG) -> None:
        self.root = git_init(tmp_path / "repo")
        self.write(".claude/harness.toml", config)
        self.write("api/app/__init__.py", "")
        self.write("api/app/services/__init__.py", "")
        self.write("api/app/services/ledger.py", SERVICE)
        self.write("api/app/routes.py", "from app.services.ledger import router\n")
        self.base = self.committed()

    def write(self, path: str, text: str) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def delete(self, path: str) -> None:
        (self.root / path).unlink()

    def committed(self) -> str:
        for args in (("add", "-A"), ("commit", "-qm", "step")):
            subprocess.run(
                ["git", *IDENTITY, *args],
                cwd=self.root,
                env={**os.environ, **GIT_ENV_OVERRIDES},
                check=True,
                capture_output=True,
            )
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=self.root, capture_output=True, text=True, check=True
        ).stdout.strip()

    def committed_head(self) -> str:
        return subprocess.run(
            ["git", "rev-parse", "--short=8", "HEAD"],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def sweep(self, *extra: str, base: str | None = None):
        return subprocess.run(
            [
                "bash",
                str(BIN / "residue-sweep"),
                "--base",
                base or self.base,
                "--head",
                "HEAD",
                *extra,
            ],
            cwd=self.root,
            env={k: v for k, v in os.environ.items() if k != "WAVE_HARNESS_CONFIG"},
            capture_output=True,
            text=True,
            timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
            check=False,
        )


@pytest.fixture
def repo(tmp_path) -> Repo:
    return Repo(tmp_path)


def _residue(result: subprocess.CompletedProcess[str]) -> list[str]:
    return [line for line in result.stdout.splitlines() if line.startswith("RESIDUE: ")]


def test_a_deleted_module_is_found_by_its_path_and_its_name_outside_the_excluded_paths(repo):
    repo.delete("api/app/services/ledger.py")
    repo.write("api/app/routes.py", "router = None\n")
    repo.write(
        "docs/notes.md",
        "The ledger lived in services/ledger.py.\nSee app.services.ledger.\n",
    )
    repo.write("docs/adr/0001.md", "services/ledger.py and app.services.ledger, as decided.\n")
    repo.committed()

    result = repo.sweep()

    assert result.returncode == 1, result.stdout + result.stderr
    assert _residue(result)[:2] == [
        f"RESIDUE: services/ledger.py (deleted file), 1 at {repo.committed_head()}",
        f"RESIDUE: services.ledger (deleted module), 1 at {repo.committed_head()}",
    ]
    assert "  docs/notes.md:1:The ledger lived in services/ledger.py." in result.stdout
    assert "  docs/notes.md:2:See app.services.ledger." in result.stdout
    assert "docs/adr" not in result.stdout


def test_a_deleted_class_function_and_route_are_found_where_they_are_still_named(repo):
    repo.write("api/app/services/ledger.py", REMAINING)
    repo.write("docs/notes.md", "OrderLedger keeps the balance.\n")
    repo.write("web/client.js", "fetch(`/api/orders/${id}`)\n")
    repo.committed()

    result = repo.sweep()

    assert result.returncode == 1, result.stdout
    found = [line.split(" (")[0] for line in _residue(result)]
    assert "RESIDUE: OrderLedger" in found
    assert "RESIDUE: read_order" not in found
    assert "  docs/notes.md:1:OrderLedger keeps the balance." in result.stdout
    assert "web/client.js" not in result.stdout


def test_a_route_that_no_method_serves_any_more_is_found_with_any_parameter_spelling(repo):
    repo.write("api/app/services/ledger.py", REMAINING.split("@router.put")[0])
    repo.write("web/client.js", "fetch(`/api/orders/${id}`)\n")
    repo.write("docs/api.md", "GET /orders/{id} reads one order.\n")
    repo.committed()

    result = repo.sweep()

    assert result.returncode == 1, result.stdout
    assert any("(deleted route /orders/{})" in line for line in _residue(result))
    assert "  web/client.js:1:fetch(`/api/orders/${id}`)" in result.stdout
    assert "  docs/api.md:1:GET /orders/{id} reads one order." in result.stdout


def test_a_function_that_moved_to_another_file_is_not_residue(repo):
    repo.write("api/app/services/ledger.py", SERVICE.replace("def order_total", "def _gone"))
    repo.write("api/app/billing.py", "def order_total() -> int:\n    return 1\n")
    repo.committed()

    result = repo.sweep()

    assert "order_total" not in result.stdout
    assert result.returncode == 0, result.stdout


def test_a_deletion_that_left_nothing_behind_is_clean_and_says_what_it_looked_for(repo):
    repo.delete("api/app/services/ledger.py")
    repo.write("api/app/routes.py", "router = None\n")
    repo.committed()

    result = repo.sweep()

    assert result.returncode == 0, result.stdout
    assert result.stdout.startswith("CLEAN: none of ")
    assert "services/ledger.py" in result.stdout
    assert "OrderLedger" in result.stdout


def test_an_asked_term_is_looked_for_too(repo):
    repo.write("docs/notes.md", "the old ledger screen\n")
    repo.committed()

    result = repo.sweep("--term", "ledger screen")

    assert result.returncode == 1
    assert _residue(result) == [f"RESIDUE: ledger screen (asked for), 1 at {repo.committed_head()}"]


def test_a_revision_that_does_not_exist_is_not_run(repo):
    result = repo.sweep(base="no-such-rev")

    assert result.returncode == 2
    assert result.stdout.startswith("NOT RUN: ")
