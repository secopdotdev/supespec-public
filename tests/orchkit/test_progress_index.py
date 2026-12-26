import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from orchkit import progress_index as pi
from orchkit.progress_page import PageError

TEMPLATE = Path(__file__).resolve().parent / "fixtures" / "progress-legacy.md"  # the old layout

INDEX = """# Progress

**Goal:** done.

```
| ID | Plan | Needs | Touches | State | Tasks | Proof |
|---|---|---|---|---|---|---|
| R99 | [fenced](x.md) | - | - | open | | |
```

## Sequence to 100%

| ID | Plan | Needs | Touches | State | Tasks | Proof |
|---|---|---|---|---|---|---|
| R7 | [Restore \\| drill](docs/superpowers/plans/2026-12-20-restore.md) | - | systemd/, scripts/restore/ | open | 1 of 2 | |
|  R8a  |[Second](docs/superpowers/plans/b.md)|R7, R2|  | waiting you |  |   |
| S | [Small](docs/superpowers/plans/small-changes.md) | | - | dropped 2026-12-01 not wanted | 0 of 1 | |

## Next

| ID | Plan | Needs | Touches | State | Tasks | Proof |
|---|---|---|---|---|---|---|
| R9 | [elsewhere](y.md) | - | - | open | | |
"""

PLAN = """---
type: plan
date: 2026-12-20
item: R7
status: open
---
# Restore Implementation Plan

## Requirement

> "Restore works." (user, 2026-12-20)

## Tasks

| ID | Task | Done when | Needs | State | Proof |
|---|---|---|---|---|---|
| R7.1 | Timer | timer listed | - | done 2026-12-21 | 4a74d00; `a \\| b` |
| R7.2 | Drill | drill exits 0 | R7.1 | waiting R3 | |

## Global Constraints

```
### Task 2: fenced, not a heading
```

### Task 1: Timer

one

### Task 2: Drill

two

```
### Task 3: still inside task 2
## not a heading
```

#### Step

more

### Task 3: Third

three

### Task 4: Fourth

four

## Appendix
"""


def crlf(text):
    return text.replace("\n", "\r\n")


def line_of(text, start):
    return next(n for n, line in enumerate(text.split("\n"), 1) if line.startswith(start))


def test_headers_and_section():
    assert pi.INDEX_SECTION == "Sequence to 100%"
    assert pi.INDEX_HEADER == ("ID", "Plan", "Needs", "Touches", "State", "Tasks", "Proof")
    assert pi.TASK_HEADER == ("ID", "Task", "Done when", "Needs", "State", "Proof")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_read_index(newline):
    rows = pi.read_index(INDEX.replace("\n", newline))
    assert [r.id for r in rows] == ["R7", "R8a", "S"]
    first, second, third = rows
    assert first.title == "Restore | drill"
    assert first.path == "docs/superpowers/plans/2026-12-20-restore.md"
    assert (first.needs, first.touches) == ([], ["systemd/", "scripts/restore/"])
    assert (first.state, first.tasks, first.proof) == (pi.State("open"), "1 of 2", "")
    assert (second.needs, second.touches, second.state) == (["R7", "R2"], [], pi.State("waiting", "you"))
    assert (third.needs, third.touches) == ([], [])
    assert third.state == pi.State("dropped", "2026-12-01", "not wanted")
    assert first.line == line_of(INDEX, "| R7 ")


def test_read_plan():
    plan = pi.read_plan(crlf(PLAN))
    assert plan.meta == {"type": "plan", "date": "2026-12-20", "item": "R7", "status": "open"}
    assert plan.requirement == '> "Restore works." (user, 2026-12-20)'
    assert plan.text == crlf(PLAN)
    one, two = plan.tasks
    assert (one.id, one.title, one.done_when, one.needs) == ("R7.1", "Timer", "timer listed", [])
    assert (one.state, one.proof) == (pi.State("done", "2026-12-21"), "4a74d00; `a | b`")
    assert (two.needs, two.state, two.line) == (["R7.1"], pi.State("waiting", "R3"), line_of(PLAN, "| R7.2"))


def test_read_plan_without_front_matter_or_table():
    plan = pi.read_plan("# T\n\n---\nkey: value\n---\n")
    assert (plan.meta, plan.requirement, plan.tasks) == ({}, "", [])


def test_read_plan_refuses_another_tasks_table():
    with pytest.raises(PageError, match="line 3"):
        pi.read_plan("## Tasks\n\n| ID | What |\n|---|---|\n| R1.1 | x |\n")


@pytest.mark.parametrize("cell", ["open", "waiting you", "waiting R7", "waiting R7.2", "waiting S",
                                  "done 2026-12-21", "dropped 2026-12-21 the user said no"])
def test_state_round_trip(cell):
    assert pi.format_state(pi.parse_state(cell)) == cell


@pytest.mark.parametrize("cell", ["", "Open", "doing feat/x", "waiting", "waiting me", "done", "done 21-12-2026",
                                  "done 2026-13-01", "done 2026-12-21 extra", "dropped 2026-12-21"])
def test_bad_state(cell):
    with pytest.raises(PageError):
        pi.parse_state(cell)


def test_bad_state_names_its_line():
    text = INDEX.replace("waiting you", "blocked")
    with pytest.raises(PageError, match=f"line {line_of(INDEX, '|  R8a')}: .*blocked"):
        pi.read_index(text)
    with pytest.raises(PageError, match=f"line {line_of(PLAN, '| R7.2')}: "):
        pi.read_plan(PLAN.replace("waiting R3", "later"))


@pytest.mark.parametrize("old,new", [
    ("| R7 |", "| R7.1 |"),  # a task ID is misplaced here; an unknown form is skipped, tested below
    ("docs/superpowers/plans/b.md", "/etc/passwd"),
    ("docs/superpowers/plans/b.md", "docs/../../b.md"),
    ("docs/superpowers/plans/b.md", "C:\\b.md"),
    ("[Second](docs/superpowers/plans/b.md)", "Second"),
    ("| 1 of 2 | |", "| 1 of 2 | a | b |"),
])
def test_bad_index_row(old, new):
    assert old in INDEX
    with pytest.raises(PageError, match="line "):
        pi.read_index(INDEX.replace(old, new))


def test_bad_task_id():
    with pytest.raises(PageError, match="line "):
        pi.read_plan(PLAN.replace("| R7.2 |", "| R7 |"))


def test_layout():
    assert pi.layout(INDEX) == pi.layout(crlf(INDEX)) == "split"
    assert pi.layout(TEMPLATE.read_text(encoding="utf-8")) == "legacy"
    assert pi.layout("## Sequence to 100%\n\n| Item | Done when | Source | State |\n|---|---|---|---|\n") == "legacy"
    header = "| " + " | ".join(pi.INDEX_HEADER) + " |\n|---|---|---|---|---|---|---|\n"
    assert pi.layout(f"## Other\n\n{header}") == "legacy"
    assert pi.layout(f"## Sequence to 100%\n\n```\n{header}```\n") == "legacy"


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_set_cells_changes_only_the_named_cells(newline):
    text = INDEX.replace("\n", newline)
    line = pi.read_index(text)[1].line
    out = pi.set_cells(text, line, {"State": "done 2026-12-23", "Tasks": "2 of 2"})
    want = text.replace("| waiting you |  |   |", "| done 2026-12-23 | 2 of 2 |   |")
    assert out.encode() == want.encode() != text.encode()


def test_set_cells_escapes_and_collapses():
    text = crlf(PLAN)
    task = pi.read_plan(text).tasks[1]
    out = pi.set_cells(text, task.line, {"Proof": "abc1234; a | b\r\nsecond"})
    assert pi.read_plan(out).tasks[1].proof == "abc1234; a | b second"
    assert out == text.replace("| waiting R3 | |", "| waiting R3 | abc1234; a \\| b second |")
    assert pi.set_cells(out, task.line, {"Proof": ""}) == text


def test_set_cells_same_value_keeps_padding():
    line = pi.read_index(INDEX)[1].line
    assert pi.set_cells(INDEX, line, {"Needs": "R7, R2", "Tasks": ""}) == INDEX


def test_set_cells_refuses():
    line = pi.read_index(INDEX)[0].line
    with pytest.raises(PageError):
        pi.set_cells(INDEX, line, {"Nope": "x"})
    for bad in (1, line - 1, line - 2, line_of(INDEX, "| R99")):
        with pytest.raises(PageError):
            pi.set_cells(INDEX, bad, {"State": "open"})


CELLS = ["R10", "[New | one](docs/superpowers/plans/n.md)", "-", "-", "open", "0 of 1", ""]


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_append_row(newline):
    text = INDEX.replace("\n", newline)
    out = pi.append_row(text, pi.INDEX_HEADER, CELLS)
    new = "| R10 | [New \\| one](docs/superpowers/plans/n.md) | - | - | open | 0 of 1 | |" + newline
    anchor = f"| 0 of 1 | |{newline}"
    assert out == text.replace(anchor, anchor + new, 1)
    assert [r.id for r in pi.read_index(out)] == ["R7", "R8a", "S", "R10"]


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_append_row_at_end_of_file_without_newline(newline):
    text = newline.join(["## Tasks", "", "| " + " | ".join(pi.TASK_HEADER) + " |", "|---|---|---|---|---|---|"])
    out = pi.append_row(text, pi.TASK_HEADER, ["R1.1", "a", "b", "-", "open", ""])
    assert out == text + newline + "| R1.1 | a | b | - | open | |"


def test_append_row_refuses():
    with pytest.raises(PageError):
        pi.append_row("# none\n", pi.INDEX_HEADER, CELLS)
    with pytest.raises(PageError):
        pi.append_row(INDEX, pi.INDEX_HEADER, CELLS[:-1])


def test_task_section():
    section = pi.task_section(crlf(PLAN), 2)
    assert section.startswith("### Task 2: Drill\r\n")
    assert "still inside task 2" in section and section.endswith("more\r\n\r\n")
    assert "Task 3: Third" not in section
    assert pi.task_section(PLAN, 4) == "### Task 4: Fourth\n\nfour\n\n"
    with pytest.raises(PageError):
        pi.task_section(PLAN, 9)


@pytest.fixture
def zone(monkeypatch):
    def use(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()
    yield use
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("name, day", [("America/Chicago", "2026-12-23"), ("Pacific/Auckland", "2026-12-24")])
def test_today_is_the_local_date(monkeypatch, zone, name, day):
    zone(name)
    monkeypatch.setenv("ORCHKIT_NOW", str(datetime(2026, 12, 24, 3, tzinfo=timezone.utc).timestamp()))
    assert pi.today() == day


UNKNOWN = "| P1 | [Old](x.md) |  - |-|   whatever   |||"


def test_a_row_with_an_unknown_id_is_skipped_warned_once_and_kept(monkeypatch, capsys):
    monkeypatch.setattr(pi, "_warned", set(), raising=False)
    page = INDEX.replace("| R7 |", f"{UNKNOWN}\n| R7 |")
    line = line_of(page, "| P1 ")
    assert [r.id for r in pi.read_index(page)] == ["R7", "R8a", "S"]
    pi.read_index(page)
    out, err = capsys.readouterr()
    assert out == "" and err.count("'P1'") == 1 and f"line {line}: " in err
    assert pi.unknown_rows(page) == [(line, "P1")]
    for written in (pi.set_cells(page, pi.read_index(page)[0].line, {"State": "open"}),
                    pi.append_row(page, pi.INDEX_HEADER, ["R9", "[n](n.md)", "-", "-", "open", "", ""])):
        assert UNKNOWN in written.split("\n")


@pytest.mark.parametrize("row", ["| P1 | too | few |", "| R7.1 | [t](x.md) | - | - | open | | |"])
def test_other_index_errors_still_stop(row):
    with pytest.raises(PageError, match="line "):
        pi.read_index(INDEX.replace("| R7 |", f"{row}\n| R7 |"))
