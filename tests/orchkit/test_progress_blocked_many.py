"""`blocked A, B`: all of them must be done."""
import pytest

from orchkit import progress_index as pi, progress_read as pr


def test_blocked_on_several_reads_and_writes():
    state = pi.parse_state("blocked R1.1, R2.3", new=True)
    assert pi.waits(state) == ["R1.1", "R2.3"] and pi.format_state(state) == "blocked R1.1, R2.3"
    with pytest.raises(pi.PageError):
        pi.parse_state("blocked R1.1, you", new=True)
    cells = pi.new_task_cells(["R1.3", "t", "c", "R1.1, R1.2", "open", ""])
    assert cells[3] == "blocked R1.1, R1.2"


def test_blocked_on_several_starts_only_when_all_are_done():
    task = pi.Task("R1.3", "t", "c", [], pi.parse_state("blocked R1.1, R1.2", new=True), "", 0)
    assert not pr.can_start(task, {"R1.2"})
    assert not pr.can_start(task, {"R1.1"})
    assert pr.can_start(task, {"R1.1", "R1.2"})


PLAN = """---
item: R1
---
## Tasks

| ID | Task | Check | State | Proof |
|---|---|---|---|---|
| R1.1 | a | c | {one} | |
| R1.2 | b | c | {two} | |
| R1.3 | c | c | blocked R1.1, R1.2 | |
"""


def test_never_starts_names_a_dropped_one_of_several():
    plan = pi.read_plan(PLAN.format(one="build", two="dropped 2026-12-25 no"))
    rows = [pi.Row("R1", "p", "p.md", [], [], pi.State("open", new=True), "", "", 1)]
    assert pr.never(rows, {"R1": plan}, set()) == {"R1.3": ("R1.2", "is dropped")}
