"""`orchkit progress split`: rows become states, proofs and plans. Invented rows; the date is passed in."""
import pytest

from orchkit import progress_index as pi, progress_write
from orchkit.progress_split_group import MARK, group
from orchkit.progress_split_read import Item, Packet

TODAY = "2030-05-05"


def item(ident, state="open", text="thing", check="", needs="-", heading="", line=None, cells=None):
    item.n += 1
    return Item(ident, text, check, needs, state, heading, line or item.n, cells or {})


item.n = 0


def one(row, **kw):
    result = group([row], [], {}, TODAY, **kw)
    return result, result.plans[0].tasks[0]


@pytest.mark.parametrize("cell, state", [
    ("done", f"done {TODAY}"),
    ("✅ done 2029-01-02", "done 2029-01-02"),
    ("**Done** (2029-01-03)", "done 2029-01-03"),
    ("dropped 2029-02-03", "dropped 2029-02-03 on the old page"),
    ("dropped", f"dropped {TODAY} on the old page"),
    ("blocked", "waiting you"),
    ("waiting", "waiting you"),
    ("user: U14", "waiting you"),
    *[(word, "open") for word in ("no", "open", "todo", "partly", "running")],
    ("unproven", "land"), ("merged", "land"), ("parked", "open"),
])
def test_each_state_word(cell, state):
    result, task = one(item("A-1", cell))
    assert pi.format_state(task.state) == state
    assert pi.parse_state(state, task.state.kind == "land") == task.state
    assert result.unmatched == []


@pytest.mark.parametrize("cell", ["someday", "", "done, by hand", "open: half"])
def test_a_state_outside_the_grammar_is_refused(cell):
    with pytest.raises(progress_write.Refused, match="line 7"):
        one(item("A-1", cell, check="run it", line=7))


def test_open_keeps_old_cell_in_the_notes_and_text_starts_with_old_id():
    result, task = one(item("A-1", "partly", text="Backups run", check="timer listed"))
    assert "- State on the old page: partly" in result.notes[task.id]
    assert task.title == "A-1 Backups run"
    assert task.done_when == "timer listed"
    assert task.proof == ""


@pytest.mark.parametrize("cell, check, proof", [
    ("done 2029-01-02", "`make test`", "`make test`"),
    ("done 2029-01-02 abc1234", "suite passes", "abc1234; suite passes"),
    ("done abc1234", "", "abc1234"),
    ("done", "", MARK),
])
def test_done_never_lacks_proof(cell, check, proof):
    _result, task = one(item("A-1", cell, check=check))
    assert task.state.kind == "done"
    assert task.proof == proof


def test_stem_of_34_gives_a_b_c_in_page_order():
    rows = [item(f"G7-{n}", heading="h") for n in range(1, 35)]
    plans = group(rows, [], {}, TODAY).plans
    assert [(p.id, len(p.tasks)) for p in plans] == [("R1a", 15), ("R1b", 15), ("R1c", 4)]
    assert plans[1].tasks[0].id == "R1b.1"
    assert plans[1].tasks[0].title.startswith("G7-16 ")


def test_big_rows_split_by_size():
    rows = [item(f"G7-{n}", text="x" * 19000) for n in range(1, 4)]
    assert [len(p.tasks) for p in group(rows, [], {}, TODAY).plans] == [1, 1, 1]


def test_beside_a_packet_the_other_rows_group_by_stem_then_heading_then_one():
    rows = [item("Z1"), item("P01"), item("G5-3", heading="x"), item("P02"), item("7", heading="Later"), item("8")]
    packets = [Packet("Pk", "Z1", "", 1, {})]
    assert [(p.name, len(p.tasks)) for p in group(rows, packets, {}, TODAY).plans] == [
        ("Pk", 1), ("P", 2), ("G5", 1), ("Later", 1), ("", 1)]


def test_cross_group_need_and_unknown_need():
    rows = [item("A-1"), item("A-2", needs="A-1, B-1"), item("B-1", needs="`A-2`, Z-9"), item("B-2", needs="—")]
    packets = [Packet("PA", "A-1, A-2", "", 1, {}), Packet("PB", "B-1, B-2", "", 2, {})]
    result = group(rows, packets, {}, TODAY)
    a, b = result.plans
    assert a.tasks[1].needs == ["R1.1", "R2.1"]
    assert b.tasks[0].needs == ["R1.2"]
    assert a.needs == b.needs == []  # an order of work is what each task waits for
    assert "Z-9" in b.tasks[0].title
    assert [old for old, _why in result.unmatched] == ["B-1"]
    assert result.ids["B-2"] == "R2.2"


def test_packets_count_each_item_once():
    rows = [item("A-1"), item("A-2"), item("A-3"), item("B-1")]
    packets = [Packet("P2", "A-3, A-1", "", 1, {"goal": "Second half"}), Packet("P1", "A-1, A-2, Q-1", "", 2, {})]
    result = group(rows, packets, {}, TODAY)
    assert [(p.name, [t.title.split()[0] for t in p.tasks]) for p in result.plans] == [
        ("P2", ["A-1", "A-3"]), ("P1", ["A-2"]), ("B", ["B-1"])]
    assert result.plans[0].title == "Second half"
    assert [old for old, _why in result.unmatched] == ["P1"]


def test_existing_item_pushes_new_ids():
    plans = {"docs/superpowers/plans/2029-01-01-old.md": "---\nitem: R10\n---\n# Old\n"}
    assert group([item("A-1")], [], plans, TODAY).plans[0].id == "R11"


def test_linked_plan_file_takes_the_table_and_keeps_its_id_and_tasks():
    path = "docs/superpowers/plans/2029-01-01-old.md"
    plans = {path: "---\nitem: R4\n---\n# Old\n\n### Task 1: a\n\n### Task 2: b\n"}
    rows = [item("A-1", cells={"source": f"[plan]({path}#x)"}), item("A-2")]
    plan = group(rows, [], plans, TODAY).plans[0]
    assert (plan.id, plan.path) == ("R4", path)
    assert [t.id for t in plan.tasks] == ["R4.3", "R4.4"]


def test_two_linked_files_link_neither():
    paths = ["docs/superpowers/plans/a.md", "docs/superpowers/plans/b.md"]
    plans = {p: "# x\n" for p in paths}
    rows = [item(f"A-{n}", cells={"source": f"`{p}`"}) for n, p in enumerate(paths, 1)]
    assert group(rows, [], plans, TODAY).plans[0].path is None


@pytest.mark.parametrize("cell, state", [
    ("✅ 9/9", f"done {TODAY}"),
    ("✅ `--check` rc=0", f"done {TODAY}"),
    ("**✅** 01-CHECK.md 2029-01-02", "done 2029-01-02"),
    ("🙋", "waiting you"),
])
def test_a_leading_mark_gives_the_state(cell, state):
    result, task = one(item("A-1", cell))
    assert pi.format_state(task.state) == state
    assert result.unmatched == []


def test_a_dropped_table_row_keeps_its_date_and_ruling():
    _result, task = one(item("old kettle", "dropped", cells={"date": "2029-02-03", "ruling": "not wanted"}))
    assert pi.format_state(task.state) == "dropped 2029-02-03 not wanted"


def test_a_linked_plan_with_a_lettered_task_heading():
    path = "docs/superpowers/plans/b.md"
    plans = {path: "# Old\n\n### Task 1: a\n\n### Task 2b: b\n\n### Task A: c\n"}
    plan = group([item("A-1", cells={"source": f"`{path}`"})], [], plans, TODAY).plans[0]
    assert [t.id for t in plan.tasks] == [f"{plan.id}.3"]


@pytest.mark.parametrize("cell, state, proof", [
    # a date inside a file path or a code span belongs to it
    ("done. See `docs/notes/2029-03-04-kettle.md:12`", None, "See `docs/notes/2029-03-04-kettle.md:12`"),
    ("done docs/2029-03-04/log.md", None, "docs/2029-03-04/log.md"),
    ("done: `docs/2029-03-04-a.md` and docs/2029-03-04-b.md on 2029-03-05", "2029-03-05",
     "`docs/2029-03-04-a.md` and docs/2029-03-04-b.md on 2029-03-05"),
    ("done: 2029-03-05", "2029-03-05", f"{MARK}; 2029-03-05"),
    ("done. Ran `make boil` (`dry`)", None, "Ran `make boil` (`dry`)"),
    ("**done 2029-03-07**: `ok`", "2029-03-07", "`ok`"),
    ("**Done** (2029-03-07): `ok`", "2029-03-07", "`ok`"),
    ("done: `a` 2029-03-01, `b` 2029-03-02", None, "`a` 2029-03-01, `b` 2029-03-02"),
])
def test_a_done_cell_is_carried_verbatim(cell, state, proof):
    _result, task = one(item("A-1", cell))
    assert pi.format_state(task.state) == f"done {state or TODAY}"
    assert task.proof == proof


@pytest.mark.parametrize("column, state, proof", [
    ("2029-04-01", "done 2029-04-01", MARK),
    ("-", f"done {TODAY}", MARK),
])
def test_a_date_column_of_a_done_row_is_carried(column, state, proof):
    _result, task = one(item("A-1", "done", cells={"date": column}))
    assert (pi.format_state(task.state), task.proof) == (state, proof)


def test_every_proof_column_is_carried():
    _result, task = one(item("A-1", "done", check="`make a`", cells={"check": "`make a`", "proof": "`log b`"}))
    assert task.proof == "`make a`; `log b`"
