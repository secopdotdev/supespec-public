"""`orchkit progress split`: the allowlist of State cells, done wording elsewhere, and the date rule. Invented text."""
import pytest

from orchkit import progress_index as pi, progress_split_write as writer
from orchkit.progress_split_state import read_state
from test_progress_read import make_repo, run

PLANS = "docs/superpowers/plans"
TODAY = "2030-05-05"
CHECK, HAND = "\u2705", "\U0001f64b"

ACCEPTED = [
    # cell, kind, date, evidence
    ("done", "done", "", ""),
    ("Done.", "done", "", ""),
    ("done 2029-03-01", "done", "2029-03-01", ""),
    ("**Done** (2029-03-01)", "done", "2029-03-01", ""),
    ("**done 2029-03-01**", "done", "2029-03-01", ""),
    (CHECK, "done", "", ""),
    ("**\u2713**", "done", "", ""),
    (f"{CHECK}\ufe0f done 2029-03-01", "done", "2029-03-01", ""),
    ("done abc1234", "done", "", "abc1234"),
    ("done: abc1234, d00df00d1; tests/test_boil.py", "done", "", "abc1234, d00df00d1; tests/test_boil.py"),
    ("done. Ran: 151, 64 and 107 passes, 0 fail", "done", "", "Ran: 151, 64 and 107 passes, 0 fail"),
    ("done. Ran: `tests/boil.sh` 40 passes, 0 fail", "done", "", "Ran: `tests/boil.sh` 40 passes, 0 fail"),
    ("done. See `docs/notes/2029-03-04-kettle.md:12`", "done", "", "See `docs/notes/2029-03-04-kettle.md:12`"),
    ("done 2029-03-01: `make boil`; passed in full gate run 20290301T001859Z-f034deb0", "done", "2029-03-01",
     "`make boil`; passed in full gate run 20290301T001859Z-f034deb0"),
    ("done 2029-03-01: `make boil` passed (93ae2ce)", "done", "2029-03-01", "`make boil` passed (93ae2ce)"),
    (f"{CHECK} done: tests/test_a.py::test_b, ::test_c; 154 pass 2029-03-01", "done", "",
     "tests/test_a.py::test_b, ::test_c; 154 pass 2029-03-01"),
    (f"{CHECK} done PR 20 cc8eba6", "done", "", "PR 20 cc8eba6"),
    (f"{CHECK} done suite at cc8eba6 (1178 passed, 6 skipped)", "done", "", "suite at cc8eba6 (1178 passed, 6 skipped)"),
    (f"{CHECK} `boil.sh` rc=0", "done", "", "`boil.sh` rc=0"),
    (f"{CHECK} rc=0 2029-03-01", "done", "", "rc=0 2029-03-01"),
    (f"{CHECK} 9/9", "done", "", "9/9"),
    (f"{CHECK} 03-UAT.md:26-30", "done", "", "03-UAT.md:26-30"),
    (f"{CHECK} done: a.md:11,38-47; same run; test_lid_fits", "done", "", "a.md:11,38-47; same run; test_lid_fits"),
    ("dropped", "dropped", "", ""),
    ("dropped 2029-03-01", "dropped", "2029-03-01", ""),
    ("waiting", "waiting", "", ""),
    ("waiting on user", "waiting", "", ""),
    ("waiting on user (deferred 2029-03-01)", "waiting", "", ""),
    ("blocked 2029-03-01", "waiting", "2029-03-01", ""),
    ("user: U14", "waiting", "", ""),
    (HAND, "waiting", "", ""),
    *[(word, "open", "", "") for word in ("no", "Open", "todo", "unproven", "partly", "parked", "running", "merged")],
]

REFUSED = [
    "", "-", "someday", "open -> done 2029-03-01", "blocked, now done 2029-03-01", "open: half", "open?",
    "done 2029-03-01, not verified", "done 2029-03-01 but failed again", "done 2029-03-01 - pending operator check",
    "done 2029-03-01 \u2014 pending operator check", f"{CHECK} 2029-03-01 reverted", "done but reopened", "done? no",
    "done: not verified", "done: reopened", "done: `boil` rc=1", "done: 0 passed", "done: 3 failed", "done: 4/9",
    "done, rerun", "done: `boil` failed", "done 2029-03-01 \u2013 2029-03-04 soak", "done :8080 answers",
    "done 2029-13-45", "done not/verified", "code done 2029-03-01", "not done", "undone", "~~done~~", "~~done~~ open",
    f"{CHECK} user confirmed", f"{CHECK} merged", f"{CHECK} not yet", f"{CHECK} open", f"{CHECK} dropped",
    "\u274c done", f"{HAND} done", "dropped, then reopened", "dropped 2029-03-01 no paint", "waiting on user: confirmed",
    "user confirmed", "blocked no longer", "done\nopen", "done (`boil`", "**done", "done**",
]


@pytest.mark.parametrize("cell, kind, date, evidence", ACCEPTED)
def test_a_cell_of_the_grammar_is_read(cell, kind, date, evidence):
    found = read_state(cell)
    assert found and (found.kind, found.date, found.evidence) == (kind, date, evidence)


@pytest.mark.parametrize("cell", REFUSED)
def test_any_other_cell_is_not_a_state(cell):
    assert read_state(cell) is None


def test_a_long_cell_is_read_quickly():
    for cell in ("done: " + "a/" * 200000, "done: " + "1, " * 100000, "done: " + "(" * 200000, "done" + " " * 200000 + "x"):
        read_state(cell)  # the suite's own time limit is the check: a quadratic match never ends


@pytest.fixture
def split(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(pi, "today", lambda: TODAY)

    def go(page):
        repo = make_repo(tmp_path / "repo", {"progress.md": page})
        monkeypatch.chdir(repo)
        code, out, err = run(capsys, "split")
        plans = "".join(p.read_text() for p in (repo / PLANS).glob("*.md")) if code == 0 else ""
        assert code == 0 or not (repo / "docs").exists()
        return code, out, err, plans

    return go


def table(header, *rows):
    lines = [header, ["---"] * len(header), *rows]
    return "".join("| " + " | ".join(r) + " |\n" for r in lines)


def page(header, *rows, more=""):
    return "# Progress\n\n**Goal:** x\n\n## Sequence to 100%\n\n" + table(header, *rows) + "\n" + more


PLAIN = page(["ID", "What", "State"], ["A-1", "t", "open"])


def test_every_refused_cell_is_named_with_its_line_at_once(split):
    code, _out, err, _plans = split(page(["ID", "What", "State"], ["A-1", "t", "open -> done 2029-03-01"],
                                         ["A-2", "t", "open"], ["A-3", "t", "done 2029-03-01, not verified"]))
    assert code == 1 and "nothing written" in err
    assert "line 9 (A-1)" in err and "'open -> done 2029-03-01'" in err
    assert "line 11 (A-3)" in err and "'done 2029-03-01, not verified'" in err
    assert "line 10" not in err


def test_a_row_with_a_cell_left_out_is_not_taken_as_open(split):
    code, _out, err, _plans = split(page(["ID", "What", "Needs", "State"], ["A-1", "t", "done: abc1234"]))
    assert code == 1 and "line 9 (A-1): the `state` cell is empty" in err


@pytest.mark.parametrize("section", ["Carry-over", "Deferred", "Waiting on you", "Steps only you can do"])
@pytest.mark.parametrize("body, line", [
    ("- fix kettle: done 2029-03-01\n", 13),
    ("- fix kettle (done)\n", 13),
    (f"- fix kettle {CHECK}\n", 13),
    ("- fix kettle, boiled 2029-03-01\n", 13),
    ("- fix kettle [dropped]\n", 13),
    ("- [x] fix kettle, not done\n", 13),
    ("- fix kettle\n  - [x] the lid\n", 14),
    ("- fix kettle\n  finished on Monday\n", 14),
    ("- ~~fix kettle~~\n", 13),
    ("- [-] fix kettle\n", 13),
    (table(["Task", "Result"], ["fix kettle", "done 2029-03-01"]), 15),
    (table(["Task", "Status"], ["fix kettle", "open -> done"]), 15),
    (table(["Task", "State"], ["fix kettle", "done 2029-03-01"]), 15),
    (table(["Task", "State"], ["fix kettle", "nearly"]), 15),
    (table(["Task", "Why"], ["fix kettle", f"lid {CHECK}"]), 15),
])
def test_done_or_date_wording_in_a_section_item_refuses(split, section, body, line):
    code, _out, err, _plans = split(PLAIN + f"## {section}\n\n{body}")
    assert code == 1 and f"line {line}" in err, err


@pytest.mark.parametrize("section", ["Carry-over", "Deferred", "Waiting on you", "Steps only you can do"])
@pytest.mark.parametrize("body, line", [
    ("### Done 2029-03-01\n\n- fix kettle\n", 13),
    ("**Done:**\n\n- fix kettle\n", 13),
    ("*last one finished on Monday*\n\n- fix kettle\n", 13),
    ("- fix kettle\nboth done 2029-03-01\n", 14),
    ("- fix kettle\n\n#### Dropped\n", 15),
    ("- none\n  done 2029-03-01\n", 14),
    (table(["Task", "State"], ["fix kettle", "open"]) + "\nall of these are done\n", 17),
])
def test_done_wording_in_a_heading_label_or_loose_line_of_a_section_refuses(split, section, body, line):
    code, _out, err, _plans = split(PLAIN + f"## {section}\n\n{body}")
    assert code == 1 and f"line {line} " in err, err


@pytest.mark.parametrize("heading", ["Carry-over (done)", "Deferred until 2029-03-01"])
def test_done_wording_in_the_section_heading_refuses(split, heading):
    code, _out, err, _plans = split(PLAIN + f"## {heading}\n\n- fix kettle\n")
    assert code == 1 and "line 11 " in err, err


def test_headings_labels_and_fences_without_done_wording_are_no_refusal(split):
    code, out, err, plans = split(PLAIN + "## Deferred\n\n### Kettles\n\n*Ideas for later:*\n\n```\ndone 2029-03-01\n```\n\n"
                                  "- a second kettle\n")
    assert code == 0, out + err
    assert "a second kettle" in plans


TEMPLATE_LINE = "*Open tasks left behind by merged plans. Remove a row only when it is done or you drop it.*"


@pytest.mark.parametrize("section", ["Carry-over", "Deferred", "Waiting on you", "Steps only you can do"])
def test_the_old_templates_own_line_is_no_refusal(split, section):
    code, out, err, plans = split(PLAIN + f"## {section}\n\n{TEMPLATE_LINE}\n\n- fix kettle\n")
    assert code == 0, out + err
    assert "fix kettle" in plans


@pytest.mark.parametrize("line", [
    TEMPLATE_LINE.strip("*"),
    TEMPLATE_LINE + " All done.",
    TEMPLATE_LINE + " ",
    " " + TEMPLATE_LINE,
    TEMPLATE_LINE.replace("done", "Done"),
])
def test_a_line_unlike_the_old_templates_own_refuses(split, line):
    code, _out, err, _plans = split(PLAIN + f"## Carry-over\n\n{line}\n\n- fix kettle\n")
    assert code == 1 and "line 13 " in err, err


def unstated(above):
    """A page whose one table has no State column; `above` starts on line 5."""
    return "# Progress\n\n**Goal:** x\n\n" + above + "\n\n" + table(["ID", "What", "Proof"], ["B-1", "u", "needs a run"])


@pytest.mark.parametrize("above, line", [
    ("## Not done yet", 5),
    ("## Not dropped, still open", 5),
    ("## Done 2029-03-01", 5),
    ("## Open items", 5),
    ("## Finished", 5),
    ("## Items\n\nDone but not verified:", 7),
    ("## Items\n\nWe dropped nothing.\n\nDone, with proof:", 7),
    ("## Done\n\nthe rest was reverted", 7),
    ("## Items\n\nnot verified:\n\nDone:", 7),
    ("## Dropped\n\nDone:", 7),
    ("## Not done\n\nDone, with proof:", 5),
])
def test_a_table_without_state_under_any_other_wording_refuses(split, above, line):
    code, _out, err, _plans = split(unstated(above))
    assert code == 1 and f"line {line} " in err, err


@pytest.mark.parametrize("above, state", [
    ("## Done", "done"),
    ("## **Done**", "done"),
    ("## Done\n\nDone, with proof:", "done"),
    ("## Items\n\nDone, with proof:", "done"),
    ("## Items\n\n**Done:**", "done"),
    ("## Dropped", "dropped"),
])
def test_a_whole_stated_heading_or_label_gives_the_state(split, above, state):
    code, out, err, plans = split(unstated(above))
    assert code == 0, out + err
    assert f"| {state} {TODAY}" in plans


@pytest.mark.parametrize("body", [
    "- fix kettle, see docs/2029-03-01-done.md and `done 2029-03-01`\n",
    "- read [the notes](docs/2029-03-01-kettle.md)\n",
    "- abandoned teapot\n  ```\n  echo done 2029-03-01\n  ```\n",
    table(["Date", "Idea", "Suggested for"], ["2029-03-01", "a second kettle", "later"]),
    table(["Task", "State"], ["fix kettle", "open"]),
])
def test_a_date_column_code_and_paths_are_no_done_wording(split, body):
    code, out, err, plans = split(PLAIN + f"## Deferred\n\n{body}")
    assert code == 0, out + err
    assert "| later |" in plans


@pytest.mark.parametrize("header, row, state, noted", [
    (["Proof", "State"], ["passed 2029-03-01", "done"], "done 2029-03-01", False),
    (["Proof", "State"], ["passed 2029-03-01", "done 2029-03-02"], "done 2029-03-02", False),
    (["Proof", "State"], ["from 2029-03-01 to 2029-03-02", "done"], f"done {TODAY}", True),
    (["Proof", "State"], ["passed", "done"], f"done {TODAY}", True),
    (["Proof", "State"], ["docs/2029-03-01-log.md", "done"], f"done {TODAY}", True),
    (["Proof", "State"], ["passed 2029-03-01", "done: `boil` 2029-03-02"], f"done {TODAY}", True),
    (["Date", "State"], ["2029-03-01", "done"], "done 2029-03-01", False),
    (["Reason", "State"], ["operator ruled 2029-03-01", "dropped"], "dropped 2029-03-01 operator ruled 2029-03-01", False),
    (["Reason", "State"], ["ruled 2029-03-01, again 2029-03-02", "dropped"],
     f"dropped {TODAY} ruled 2029-03-01, again 2029-03-02", True),
    (["Check", "State"], ["looked 2029-03-01", "dropped"], f"dropped {TODAY} on the old page", True),
])
def test_the_date_rule_and_its_note(split, header, row, state, noted):
    code, out, err, plans = split(page(["ID", "What", *header], ["A-1", "t", *row]))
    assert code == 0, out + err
    assert f"| {state} |" in plans
    assert (f"note: line 9 (A-1): no one date on the row; dated the day of the split, {TODAY}" in out) is noted, out


@pytest.mark.parametrize("header, row", [
    (["Date", "State"], ["1 April", "done"]),
    (["Date", "State"], ["2029-03-01", "done 2029-03-02"]),
])
def test_a_date_column_that_is_no_date_or_another_date_refuses(split, header, row):
    code, _out, err, _plans = split(page(["ID", "What", *header], ["A-1", "t", *row]))
    assert code == 1 and "line 9 (A-1)" in err and "`date`" in err


def test_a_ticked_item_is_dated_the_split_day_and_said_so(split):
    code, out, err, plans = split(PLAIN + "## Carry-over\n\n- [x] fix kettle\n")
    assert code == 0, out + err
    assert f"| done {TODAY} |" in plans
    assert f"note: line 13 (carry-over): no one date on the row; dated the day of the split, {TODAY}" in out


def test_a_fault_that_ticks_an_item_is_caught_from_the_source_line(split, monkeypatch):
    real = writer._entry_task

    def faulty(entry, today):
        entry.checked = True
        return real(entry, today)

    monkeypatch.setattr(writer, "_entry_task", faulty)
    code, _out, err, _plans = split(PLAIN + "## Deferred\n\n- fix kettle\n")
    assert code == 1 and "line 13" in err and "written as done" in err


def test_f10_a_need_on_itself_is_noted(split):
    code, out, err, _plans = split(page(["ID", "What", "Needs", "State"], ["A-1", "t", "A-1", "open"]))
    assert code == 0, out + err
    assert "unmatched: A-1: needs itself: left out" in out


@pytest.mark.parametrize("source", ["b rc=1", "12 passed", "ran it twice", f"{CHECK} seen"])
def test_f11_a_proof_in_the_source_column_refuses(split, source):
    code, _out, err, _plans = split(page(["ID", "What", "State", "Proof", "Source"], ["A-1", "t", "done", "ran a", source]))
    assert code == 1 and "line 9 (A-1)" in err and "`source`" in err


def test_f11_a_proof_column_of_a_table_that_is_not_moved_refuses(split):
    code, _out, err, _plans = split(PLAIN + "## Finished\n\n" + table(["Plan", "Proof"], ["kettle", "`boil`"]))
    assert code == 1 and "line 15" in err and "`proof`" in err


def test_a_reference_in_the_source_column_is_only_noted(split):
    code, out, err, _plans = split(page(["ID", "What", "State", "Source"],
                                        ["A-1", "t", "open", "review 2029-03-01, docs/ran/passed.md:3"]))
    assert code == 0, out + err
    assert "column `source` is kept only in the archive (1 rows)" in out
