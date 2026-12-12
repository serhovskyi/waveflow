"""gate-rows over a wave document and its plans. "No rows" is an answer only for a task the
plan has, in a table the script could read; everything else is an error."""

import subprocess
import sys
from pathlib import Path

import pytest
from harness_support import HARNESS, SUBPROCESS_HANG_BUDGET_SECONDS

GATE_ROWS = HARNESS.parent / "skills" / "wave-prep" / "scripts" / "gate-rows"
HEADER = "| task | gate | form | proof | red text | how it stays silent |"
LINE = "|---|---|---|---|---|---|"
FIRST = "| l1/T1 | layers | pytest | red-before | `assert 1 \\| 2` | a moved file |"
SHARED = "| l1/T1, l2/T2 | wire | vitest | plant: waits | `expected 3` | a mock |"
SECOND = "| l2/T1 | roster | vitest | mutation | `missing key` | a path scope |"
PLAN = "# Plan\n\n### Task 1: one\n\ntext\n\n### Task 2: two\n\ntext\n"


class Wave:
    def __init__(self, tmp_path: Path) -> None:
        self._dir = tmp_path
        self._path = tmp_path / "WAVE.md"
        self.plans: list[str] = []
        for link in ("l1", "l2"):
            plan = tmp_path / f"{link}.md"
            plan.write_text(PLAN, encoding="utf-8")
            self.plans += ["--plan", f"{link}={plan}"]
        self.write(HEADER, LINE, FIRST, SHARED, SECOND)

    def plan(self, link: str, text: str) -> None:
        (self._dir / f"{link}.md").write_text(text, encoding="utf-8")

    def write(self, *rows: str, heading: str = "## Gates this wave moves") -> None:
        text = ["# Wave", "", "| task | other |", "|---|---|", "| x | y |", "", heading, ""]
        text += [*rows, "", "Rules for every link:", "", "## Do not", "", "| task | z |", ""]
        self._path.write_text("\n".join(text), encoding="utf-8")

    def rows(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(GATE_ROWS), str(self._path), *(args or self.plans)],
            capture_output=True,
            text=True,
            timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
            check=False,
        )


@pytest.fixture
def wave(tmp_path: Path) -> Wave:
    return Wave(tmp_path)


def _refused(result: subprocess.CompletedProcess[str], text: str) -> None:
    assert result.returncode == 2, result.stdout
    assert text in result.stderr
    assert result.stdout == ""


def test_a_task_gets_its_rows_word_for_word(wave):
    result = wave.rows(*wave.plans, "--task", "l1/T1")

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [HEADER, LINE, FIRST, SHARED]


def test_a_row_for_two_tasks_goes_to_both(wave):
    assert wave.rows(*wave.plans, "--task", "l2/T2").stdout.splitlines() == [HEADER, LINE, SHARED]


def test_a_link_gets_the_rows_of_all_its_tasks_once(wave):
    result = wave.rows(*wave.plans, "--link", "l2")

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [HEADER, LINE, SHARED, SECOND]


def test_a_link_that_no_plan_names_is_an_error(wave):
    _refused(wave.rows(*wave.plans, "--link", "l3"), "no --plan for link l3")
    _refused(wave.rows(*wave.plans, "--link", "l1", "--task", "l1/T1"), "not allowed")


@pytest.mark.parametrize("row", [FIRST[2:], SECOND[2:].rstrip(" |"), "l1/T1"])
def test_a_table_line_without_its_first_bar_is_an_error(wave, row):
    wave.write(HEADER, LINE, FIRST, row)

    _refused(wave.rows(), "a table line does not start with |")
    _refused(wave.rows(*wave.plans, "--task", "l1/T1"), "a table line does not start with |")


def test_a_task_of_the_plan_without_rows_says_so(wave):
    result = wave.rows(*wave.plans, "--task", "l1/T2")

    assert (result.returncode, result.stdout) == (0, "no gate rows\n")


def test_rows_of_two_tables_come_under_their_own_headers(wave):
    other = "| task | gate | proof | red text |"
    row = "| l1/T1 | lint | plant | `E1` |"
    wave.write(HEADER, LINE, FIRST, "", other, "|---|---|---|---|", row)

    lines = wave.rows(*wave.plans, "--task", "l1/T1").stdout.splitlines()

    assert lines == [HEADER, LINE, FIRST, "", other, "|---|---|---|---|", row]


def test_a_table_inside_a_code_block_is_not_a_table(wave):
    wave.write(HEADER, LINE, FIRST, "", "```", "| | x |", "```")

    assert wave.rows().returncode == 0


def test_a_check_counts_every_row(wave):
    result = wave.rows()

    assert (result.returncode, result.stdout) == (0, "OK: 3 rows\n")


def test_an_unknown_task_is_not_a_task_without_rows(wave):
    _refused(wave.rows(*wave.plans, "--task", "l1/T3"), "l1/T3 is not a task")
    _refused(wave.rows(*wave.plans, "--task", "l3/T1"), "no --plan for link l3")
    _refused(wave.rows(*wave.plans, "--task", "T1"), "T1")


@pytest.mark.parametrize(
    ("row", "text"),
    [
        ("|  | layers | pytest | `x` | y |", "the task cell is empty"),
        ("| T1 | layers | pytest | `x` | y |", "T1"),
        ("| l1/close | layers | pytest | `x` | y |", "l1/close"),
        ("| l1/T1, | layers | pytest | `x` | y |", "the task cell"),
        ("| l1/T9 | layers | pytest | `x` | y |", "l1/T9 is not a task"),
        ("| l3/T1 | layers | pytest | `x` | y |", "no --plan for link l3"),
    ],
    ids=["empty", "no-link", "close", "trailing-comma", "unknown-task", "unknown-link"],
)
def test_a_bad_row_stops_the_check_and_every_task(wave, row, text):
    wave.write(HEADER, LINE, FIRST, row)

    _refused(wave.rows(), text)
    _refused(wave.rows(*wave.plans, "--task", "l1/T1"), text)


def test_a_table_without_a_task_column_is_an_error(wave):
    wave.write("| gate | red text |", "|---|---|", "| layers | `x` |")

    _refused(wave.rows(), "has no task column")


@pytest.mark.parametrize(
    "rows",
    [(), (HEADER, LINE), (HEADER,), (HEADER, FIRST)],
    ids=["no-table", "no-rows", "header-only", "no-divider"],
)
def test_a_missing_or_empty_table_is_an_error(wave, rows):
    wave.write(*rows)

    _refused(wave.rows(), "gate-rows")


def test_a_missing_or_doubled_section_is_an_error(wave):
    wave.write(HEADER, LINE, FIRST, heading="## Gates")
    _refused(wave.rows(), "section")

    wave.write(HEADER, LINE, FIRST, "", "## Gates this wave moves", "", HEADER, LINE, FIRST)
    _refused(wave.rows(), "section")


def test_unreadable_input_is_an_error(wave, tmp_path):
    missing = str(tmp_path / "nowhere.md")
    empty = tmp_path / "empty.md"
    empty.write_text("no tasks here\n", encoding="utf-8")

    for args in (
        ("--plan", f"l1={missing}"),
        ("--plan", f"l1={empty}"),
        ("--plan", "l1"),
        ("--plan", ""),
    ):
        result = wave.rows(*args)
        assert (result.returncode, result.stdout) == (2, ""), args


def test_a_plan_without_a_wave_document_is_an_error(wave):
    result = subprocess.run(
        [sys.executable, str(GATE_ROWS), "nowhere.md", *wave.plans],
        capture_output=True,
        text=True,
        timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
        check=False,
    )

    assert (result.returncode, result.stdout) == (2, "")


@pytest.mark.parametrize(
    "proof",
    ["", "planted", "plant:", "plant:keyboard", "red before", "Plant: keyboard"],
)
def test_a_row_whose_proof_is_none_of_the_three_stops_the_check(wave, proof):
    row = f"| l2/T2 | roster | vitest | {proof} | `missing key` | a path scope |"
    wave.write(HEADER, LINE, FIRST, row)

    _refused(wave.rows(), "row 2: the proof")
    _refused(wave.rows(*wave.plans, "--task", "l1/T1"), "row 2: the proof")


def test_a_table_without_a_proof_column_is_an_error(wave):
    header = "| task | gate | form | red text | how it stays silent |"
    row = "| l1/T1 | layers | pytest | `assert 1` | a moved file |"
    wave.write(header, "|---|---|---|---|---|", row)

    _refused(wave.rows(), "no proof column")


def test_a_proof_cell_is_read_by_its_header_not_its_position(wave):
    header = "| task | proof | gate | red text |"
    wave.write(header, "|---|---|---|---|", "| l1/T1 | plant: navigation | layers | `a \\| b` |")

    result = wave.rows(*wave.plans, "--task", "l1/T1")

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-1] == "| l1/T1 | plant: navigation | layers | `a \\| b` |"


STALING_PLAN = (
    "# Plan\n\n### Task 1: one\n\n- Test: `api/tests/test_layers.py`\n\n"
    "### Task 2: two\n\n- Modify: `api/tests/test_layers.py:40-52`\n"
)


def _gate_on_layers(proof: str) -> str:
    return f"| l1/T1 | `tests/test_layers.py::test_one` (G1) | pytest | {proof} | `x` | y |"


def test_a_red_before_whose_gate_a_later_task_changes_is_an_error(wave):
    wave.plan("l1", STALING_PLAN)
    wave.write(HEADER, LINE, _gate_on_layers("red-before"), SECOND)

    _refused(wave.rows(), "row 1: l1/T2 changes tests/test_layers.py after l1/T1")


def test_a_plant_whose_gate_a_later_task_changes_is_planned_right(wave):
    wave.plan("l1", STALING_PLAN)
    wave.write(HEADER, LINE, _gate_on_layers("plant"), SECOND)

    assert wave.rows().stdout.strip() == "OK: 2 rows"


def test_a_red_before_whose_gate_only_its_own_task_changes_is_fine(wave):
    wave.plan("l1", STALING_PLAN.replace("api/tests/test_layers.py:40-52", "api/orders.py"))
    wave.write(HEADER, LINE, _gate_on_layers("red-before"), SECOND)

    assert wave.rows().stdout.strip() == "OK: 2 rows"


def test_a_task_still_gets_its_rows_from_a_table_with_a_stale_red(wave):
    wave.plan("l1", STALING_PLAN)
    wave.write(HEADER, LINE, _gate_on_layers("red-before"), SECOND)

    result = wave.rows(*wave.plans, "--task", "l1/T1")

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [HEADER, LINE, _gate_on_layers("red-before")]
