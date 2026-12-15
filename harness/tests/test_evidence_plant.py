"""evidence-plant in a scratch repo: its records must pass `evidence-check reds` unchanged, and
whatever happens to the red, the planted file ends as it began."""

import os
import shlex
import subprocess
from pathlib import Path

import pytest
from harness_support import BIN, SUBPROCESS_HANG_BUDGET_SECONDS
from test_evidence_check import COLOURED_LINE, HIDDEN_LINE, RED_TEXT, SOURCE, Link, _says

PLANTED = "total = 2\n"
CLEAN = "total = 1\n"
RED = f"grep -q 'total = 2' {SOURCE} && echo '{RED_TEXT}' && exit 1"


@pytest.fixture
def link(tmp_path) -> Link:
    return Link(tmp_path)


def plant(link: Link, *args: str, env: dict[str, str] | None = None):
    return subprocess.run(
        ["bash", str(BIN / "evidence-plant"), *args],
        cwd=link.root,
        env={**{k: v for k, v in os.environ.items() if k != "EVIDENCE_EXPECT"}, **(env or {})},
        capture_output=True,
        text=True,
        timeout=SUBPROCESS_HANG_BUDGET_SECONDS,
        check=False,
    )


def in_tree(link: Link, name: str = "t1-plant", *extra: str, red: str = RED):
    return plant(
        link,
        "tree",
        *("--records", str(link.records), "--name", name, "--expect", RED_TEXT),
        *("--replace", SOURCE, CLEAN, PLANTED),
        *extra,
        "--",
        *("sh", "-c", red),
    )


def listed(link: Link, result: subprocess.CompletedProcess[str]) -> None:
    lines = [line for line in result.stdout.splitlines() if line.startswith("records.list: ")]
    assert len(lines) == 1, result.stdout
    link.entries.append(lines[0].removeprefix("records.list: "))


def source_text(link: Link) -> str:
    return (link.root / SOURCE).read_text(encoding="utf-8")


def test_a_tree_plant_makes_records_that_hold(link):
    result = in_tree(link)

    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.startswith("PLANTED: t1-plant")
    listed(link, result)
    assert link.entries == [f"plant t1-plant {link.commit} {RED_TEXT}"]
    _says(link.reds(), 0, "OK", "1 plant")
    assert source_text(link) == CLEAN
    assert link.git("status", "--porcelain") == ""


def test_a_plant_runs_a_checked_program_as_its_red(link):
    link.write(
        ".claude/harness.toml",
        '[evidence]\nkey_paths = ["api", "./"]\nchecked_programs = ["grep"]\n',
    )
    link.commit = link.committed("grep is checked")

    result = in_tree(link)

    assert result.returncode == 0, result.stdout + result.stderr
    listed(link, result)
    _says(link.reds(), 0, "OK", "1 plant")


def test_the_records_name_only_repo_relative_paths(link):
    in_tree(link)

    for name in ("diff", "red", "restored"):
        text = (link.records / f"t1-plant-{name}.txt").read_text(encoding="utf-8")
        assert str(link.root) not in text


def test_the_orig_copy_is_kept_in_the_records_and_removed_after_a_clean_restore(link):
    result = in_tree(link)

    restored = (link.records / "t1-plant-restored.txt").read_text(encoding="utf-8")
    assert f"cmp .local/records/orig/t1-plant/{SOURCE}.orig {SOURCE}" in restored
    assert result.returncode == 0
    assert not (link.records / "orig").exists()


def test_the_steps_run_in_their_fixed_order(link):
    in_tree(link, "t1-plant", "--busy", "true", "--rebuild", "echo rebuilt")

    def commands(part: str) -> list[str]:
        lines = (link.records / f"t1-plant-{part}.txt").read_text(encoding="utf-8").splitlines()
        found = []
        for at, line in enumerate(lines):
            if line.startswith("[evidence-run] tree "):
                rest = lines[at + 1 :]
                found.append(next(x for x in rest if not x.startswith("[evidence-run] porcelain")))
        return found

    assert commands("diff") == ["true ", "git status --porcelain ", f"git diff -- {SOURCE} "]
    assert commands("red")[0] == "echo rebuilt "
    assert commands("red")[1].startswith("sh -c ")
    assert commands("restored") == [
        f"cmp .local/records/orig/t1-plant/{SOURCE}.orig {SOURCE} ",
        f"git diff --exit-code --stat -- {SOURCE} ",
        "echo rebuilt ",
    ]


def test_a_red_that_went_red_with_a_rebuild_holds(link):
    result = in_tree(link, "t1-plant", "--busy", "true", "--rebuild", "echo rebuilt")

    listed(link, result)
    _says(link.reds(), 0, "OK")


def test_a_red_whose_line_the_filter_hid_gets_its_cause_record(link):
    result = in_tree(link, red=f": pytest && echo '{HIDDEN_LINE}' && exit 1")

    assert result.returncode == 0, result.stdout
    cause = (link.records / "t1-plant-cause.txt").read_text(encoding="utf-8")
    assert "grep -anF -e" in cause
    assert ".local/records/t1-plant-red.txt.raw.log" in cause
    listed(link, result)
    _says(link.reds(), 0, "OK")


def test_a_red_whose_line_shows_gets_no_cause_record(link):
    result = in_tree(link)

    assert result.returncode == 0, result.stdout
    assert not (link.records / "t1-plant-cause.txt").exists()


def test_a_red_line_coloured_inside_gets_no_cause_record(link):
    coloured = f"grep -q 'total = 2' {SOURCE} && printf '{COLOURED_LINE}\\n' && exit 1"
    result = in_tree(link, red=coloured)

    assert result.returncode == 0, result.stdout
    assert not (link.records / "t1-plant-cause.txt").exists()
    listed(link, result)
    _says(link.reds(), 0, "OK")


def test_a_red_for_another_reason_is_restored_and_claims_nothing(link):
    result = in_tree(link, red="echo 'another failure' && exit 1")

    assert result.returncode == 1, result.stdout
    assert result.stdout.startswith("NO CLAIM: t1-plant")
    assert "unclaimed t1-plant - " in result.stdout
    assert source_text(link) == CLEAN
    assert "EXIT=1, EXPECT=miss" in result.stdout


def test_a_fixed_red_text_is_planted_as_written_and_listed_escaped(link):
    text = "assert [1] == [2]"
    result = plant(
        link,
        *("tree", "--records", str(link.records), "--name", "t1-plant", "--expect", text),
        "--fixed",
        *("--replace", SOURCE, CLEAN, PLANTED),
        *("--", "sh", "-c", f"grep -q 'total = 2' {SOURCE} && echo '{text}' && exit 1"),
    )

    assert result.returncode == 0, result.stdout + result.stderr
    listed(link, result)
    assert link.entries == [f"plant t1-plant {link.commit} assert \\[1\\] == \\[2\\]"]
    _says(link.reds(), 0, "OK", "1 plant")


def test_a_red_that_cannot_start_is_still_restored(link):
    result = plant(
        link,
        *("tree", "--records", str(link.records), "--name", "t1-plant", "--expect", RED_TEXT),
        *("--replace", SOURCE, CLEAN, PLANTED, "--", "no-such-program-here"),
    )

    assert result.returncode == 1, result.stdout
    assert source_text(link) == CLEAN
    assert link.git("status", "--porcelain") == ""


def test_a_busy_host_plants_nothing(link):
    result = in_tree(link, "t1-plant", "--busy", "false")

    assert result.returncode == 1, result.stdout
    assert "busy check" in result.stdout
    assert not (link.records / "t1-plant-red.txt").exists()
    assert source_text(link) == CLEAN


def test_a_failed_rebuild_runs_no_red(link):
    marker = link.scratch / "built-once"
    once = f"sh -c 'test -e {marker} || {{ touch {marker}; exit 1; }}'"

    result = in_tree(link, "t1-plant", "--rebuild", once)

    assert result.returncode == 1, result.stdout
    red = (link.records / "t1-plant-red.txt").read_text(encoding="utf-8")
    assert "grep -q" not in red
    assert source_text(link) == CLEAN


def test_a_rebuild_that_fails_after_the_restore_is_a_restore_failure(link):
    result = in_tree(link, "t1-plant", "--rebuild", "false")

    assert result.returncode == 2, result.stdout
    assert result.stdout.startswith("NOT RUN: t1-plant: RESTORE FAILED: false")
    assert source_text(link) == CLEAN


@pytest.mark.parametrize(
    ("replace", "message"),
    [
        ((SOURCE, "total = 9", "total = 2"), "not once"),
        ((SOURCE, CLEAN, CLEAN), "changes nothing"),
        (("api/missing.py", "a", "b"), "not a tracked file"),
        (("../outside.py", "a", "b"), "not a path inside"),
    ],
    ids=["absent", "same", "missing", "outside"],
)
def test_a_mutation_that_cannot_apply_writes_nothing(link, replace, message):
    result = plant(
        link,
        *("tree", "--records", str(link.records), "--name", "t1-plant", "--expect", RED_TEXT),
        *("--replace", *replace, "--", "sh", "-c", RED),
    )

    assert result.returncode == 2, result.stdout
    assert result.stdout.startswith("NOT RUN: ")
    assert message in result.stdout
    assert list(link.records.iterdir()) == []
    assert source_text(link) == CLEAN


def test_a_dirty_tree_is_not_planted(link):
    link.write("web/app.js", "let a = 3\n")

    result = in_tree(link)

    assert result.returncode == 2, result.stdout
    assert "not clean" in result.stdout
    assert list(link.records.iterdir()) == []


def test_a_name_that_already_has_records_is_not_planted_again(link):
    in_tree(link)

    result = in_tree(link)

    assert result.returncode == 2, result.stdout
    assert "already has records" in result.stdout


def test_records_outside_the_repo_or_not_ignored_are_refused(link, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    tracked = link.root / "kept"
    tracked.mkdir()

    for records in (outside, tracked):
        result = plant(
            link,
            *("tree", "--records", str(records), "--name", "t1-plant", "--expect", RED_TEXT),
            *("--replace", SOURCE, CLEAN, PLANTED, "--", "sh", "-c", RED),
        )
        assert result.returncode == 2, result.stdout
        assert "ignored directory inside the repo" in result.stdout
    assert source_text(link) == CLEAN


@pytest.mark.parametrize(
    "red",
    [
        f"pytest -q | tail -3; echo '{RED_TEXT}'",
        "make test 2>&1 |tee out.log",
    ],
    ids=["pipe", "tee"],
)
def test_a_piped_red_is_refused(link, red):
    result = in_tree(link, red=red)

    assert result.returncode == 2, result.stdout
    assert "pipe" in result.stdout
    assert list(link.records.iterdir()) == []


def test_or_in_a_red_is_not_a_pipe(link):
    result = in_tree(link, red=f"{RED} || exit 1")

    assert result.returncode == 0, result.stdout


# copy


def docker(link: Link) -> Path:
    stand_in = link.scratch / "docker"
    stand_in.write_text('#!/bin/sh\nshift\nexec "$@"\n', encoding="utf-8")
    stand_in.chmod(0o755)
    return stand_in


def in_copy(link: Link, name: str = "t1-copy", *extra: str, planted: Path | None = None):
    where = planted or link.copies / "planted"
    red = f"cd {where} && {RED}"
    return plant(
        link,
        "copy",
        *("--records", str(link.records), "--name", name, "--expect", RED_TEXT),
        *("--clean", str(link.clean), "--planted", str(where)),
        *("--replace", SOURCE, CLEAN, PLANTED),
        *extra,
        "--",
        *("sh", "-c", red),
    )


def test_a_copy_plant_makes_records_that_hold(link):
    link.source()

    first = in_copy(link)
    second = in_copy(link, "t1-copy-2")

    for result in (first, second):
        assert result.returncode == 0, result.stdout + result.stderr
        listed(link, result)
    link.clean_check()
    _says(link.reds(), 0, "OK", "2 copy")
    assert (link.copies / "planted" / SOURCE).read_text(encoding="utf-8") == CLEAN


def test_a_copy_plant_in_a_container_makes_records_that_hold(link):
    link.source()
    exec_prefix = f"{docker(link)} exec"

    result = in_copy(link, "t1-copy", "--exec", exec_prefix)

    assert result.returncode == 0, result.stdout + result.stderr
    diff = (link.records / "t1-copy-diff.txt").read_text(encoding="utf-8")
    assert f"{shlex.quote(str(docker(link)))} exec diff -ruN" in diff
    listed(link, result)
    link.clean_check()
    _says(link.reds(), 0, "OK")


def test_a_planted_copy_that_differs_from_the_clean_one_is_not_planted(link):
    link.source()
    planted = link.copies / "planted"
    subprocess.run(["cp", "-R", str(link.clean), str(planted)], check=True)
    (planted / "web/app.js").write_text("let a = 5\n", encoding="utf-8")

    result = in_copy(link)

    assert result.returncode == 2, result.stdout
    assert "differs from" in result.stdout
    assert not [path for path in link.records.iterdir() if path.name.startswith("t1-copy")]


def test_a_copy_plant_needs_a_clean_shared_tree(link):
    link.source()
    link.write("web/app.js", "let a = 3\n")

    result = in_copy(link)

    assert result.returncode == 2, result.stdout
    assert "not clean" in result.stdout


def test_a_copy_plant_needs_absolute_directories(link):
    link.source()

    result = plant(
        link,
        *("copy", "--records", str(link.records), "--name", "t1-copy", "--expect", RED_TEXT),
        *("--clean", "copies/clean", "--planted", "copies/planted"),
        *("--replace", SOURCE, CLEAN, PLANTED, "--", "sh", "-c", RED),
    )

    assert result.returncode == 2, result.stdout
    assert "absolute" in result.stdout


def test_a_copy_plant_that_did_not_go_red_restores_the_copy(link):
    link.source()
    planted = link.copies / "planted"

    result = plant(
        link,
        *("copy", "--records", str(link.records), "--name", "t1-copy", "--expect", RED_TEXT),
        *("--clean", str(link.clean), "--planted", str(planted)),
        *("--replace", SOURCE, CLEAN, PLANTED, "--", "sh", "-c", f"cd {planted} && true"),
    )

    assert result.returncode == 1, result.stdout
    assert (planted / SOURCE).read_text(encoding="utf-8") == CLEAN


def test_a_plant_in_a_copy_of_a_subtree_is_stale_when_its_file_changes(link):
    subtree = (f"git archive {link.commit} ", f"git archive {link.commit}:api ")
    link.source(change=subtree)
    planted = link.copies / "planted"
    red = f"cd {planted} && grep -q 'total = 2' orders.py && echo '{RED_TEXT}' && exit 1"

    result = plant(
        link,
        *("copy", "--records", str(link.records), "--name", "t1-copy", "--expect", RED_TEXT),
        *("--clean", str(link.clean), "--planted", str(planted)),
        *("--replace", "orders.py", CLEAN, PLANTED, "--", "sh", "-c", red),
    )

    assert result.returncode == 0, result.stdout
    listed(link, result)
    link.clean_check(change=subtree)
    _says(link.reds(), 0)
    link.write(SOURCE, "total = 1\nmore = 0\n")
    link.committed("a fix")
    _says(link.reds(), 1, f"t1-copy: {SOURCE}, which it planted, changed after {link.commit[:8]}")


# row: the permission row a plant is asked under


def row(link: Link, *replace: str, at: str = "HEAD"):
    return plant(
        link,
        "row",
        *("--at", at, "--name", "t1-plant", "--expect", RED_TEXT),
        *("--replace", *replace),
        "--",
        *("sh", "-c", RED),
    )


def test_a_row_names_the_line_the_plant_will_change_at_the_commit(link):
    (link.root / SOURCE).write_text(f"# header\n{CLEAN}", encoding="utf-8")
    commit = link.committed("a header above the line")
    (link.root / SOURCE).write_text(f"# header\n# moved\n{CLEAN}", encoding="utf-8")

    result = row(link, SOURCE, CLEAN.strip(), PLANTED.strip(), at=commit)

    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.startswith(f"permission row: plant t1-plant in a copy of {commit[:12]}: ")
    assert f"{SOURCE}:2 `total = 1` -> `total = 2`" in result.stdout
    assert f"expected red `{RED_TEXT}`" in result.stdout


@pytest.mark.parametrize(("lines", "count"), [("total = 0\n", 0), (f"{PLANTED}{PLANTED}", 2)])
def test_a_row_for_text_that_is_not_there_once_is_refused(link, lines, count):
    (link.root / SOURCE).write_text(lines, encoding="utf-8")
    commit = link.committed("the text to replace is not there once")

    result = row(link, SOURCE, PLANTED.strip(), "total = 3", at=commit)

    assert result.returncode == 2
    assert result.stdout.startswith("NOT RUN: t1-plant:")
    assert f"occurs {count} times at {commit[:12]}" in result.stdout


def test_a_row_for_a_file_the_commit_lacks_is_refused(link):
    result = row(link, "missing.py", "a", "b")

    assert result.returncode == 2
    assert "missing.py is not in" in result.stdout
