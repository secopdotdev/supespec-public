"""bin/supespec-tick, the bridge plan's task tick: POSIX tools only, so it runs without GNU sed."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "supespec"
TICK = PLUGIN / "bin" / "supespec-tick"
TASKS = ("# Tasks\n\n- [ ] T001 first\n- [ ] T002 second\n- [ ] T0010 look-alike\n- [x] T003 done earlier\n"
         "- [ ] T004 mentions T001\n")


@pytest.fixture(params=["awk", "mawk"])
def tools(tmp_path, request):
    """A PATH with no working sed, and with each awk this host has."""
    if not shutil.which(request.param):
        pytest.skip(f"no {request.param} on this host")
    folder = tmp_path / "tools"
    folder.mkdir()
    for name, real in (("bash", "bash"), ("cat", "cat"), ("mktemp", "mktemp"), ("rm", "rm"), ("awk", request.param)):
        (folder / name).symlink_to(shutil.which(real))
    (folder / "sed").write_text("#!/bin/sh\necho 'sed was called' >&2\nexit 1\n")
    (folder / "sed").chmod(0o755)
    return folder


def tick(tools, folder, *args):
    return subprocess.run([str(TICK), *args], cwd=folder, capture_output=True, text=True, timeout=30,
                          env={"PATH": str(tools), "TMPDIR": str(folder.parent)})


@pytest.fixture
def work(tmp_path):
    folder = tmp_path / "work"
    folder.mkdir()
    (folder / "tasks.md").write_text(TASKS)
    return folder


def test_the_named_tasks_are_ticked_and_nothing_else_changes(tools, work):
    mode = (work / "tasks.md").stat().st_mode
    done = tick(tools, work, "tasks.md", "T001", "T002", "T003")
    assert done.returncode == 0, done.stderr
    assert (work / "tasks.md").read_text() == TASKS.replace("[ ] T001 ", "[X] T001 ").replace("[ ] T002 ", "[X] T002 ")
    assert (work / "tasks.md").stat().st_mode == mode
    assert sorted(os.listdir(work)) == ["tasks.md"]


def test_a_file_name_that_looks_like_an_awk_assignment_is_still_a_file(tools, work):
    (work / "tasks.md").rename(work / "a=b.md")
    assert tick(tools, work, "a=b.md", "T001").returncode == 0
    assert "- [X] T001 first" in (work / "a=b.md").read_text()


@pytest.mark.parametrize("ids", [("T001", "T099"), ("T00",)])
def test_an_id_with_no_task_line_fails_and_leaves_the_file_alone(tools, work, ids):
    done = tick(tools, work, "tasks.md", *ids)
    assert done.returncode == 1 and ids[-1] in done.stderr, done.stderr
    assert (work / "tasks.md").read_text() == TASKS


def test_an_id_on_two_task_lines_fails_and_leaves_the_file_alone(tools, work):
    (work / "tasks.md").write_text(TASKS + "- [ ] T001 again\n")
    assert tick(tools, work, "tasks.md", "T001").returncode == 1
    assert (work / "tasks.md").read_text() == TASKS + "- [ ] T001 again\n"


@pytest.mark.parametrize("args", [("tasks.md",), (), ("tasks.md", "T001|T002"), ("tasks.md", ".*"), ("tasks.md", "T"),
                                  ("missing.md", "T001")])
def test_misuse_fails_and_leaves_the_file_alone(tools, work, args):
    assert tick(tools, work, *args).returncode == 2
    assert (work / "tasks.md").read_text() == TASKS
    assert sorted(os.listdir(work)) == ["tasks.md"]
