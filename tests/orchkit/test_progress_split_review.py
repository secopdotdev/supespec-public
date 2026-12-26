"""`orchkit progress split`: the findings of the review of 2026-12-24. Invented pages of the found shapes; no clock."""
import pytest

from orchkit import progress_index as pi
from orchkit.progress_split_group import group
from orchkit.progress_split_read import Item

from test_progress_read import commit, git, make_repo, run

PLANS = "docs/superpowers/plans"
TODAY = "2030-05-05"
HEAD = "| ID | What | Needs | State |\n|---|---|---|---|\n"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(pi, "today", lambda: TODAY)
    for key, value in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                       ("GIT_COMMITTER_NAME", "T"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(key, value)  # `land` commits on its own, and this HOME holds no identity


def repo_with(tmp_path, monkeypatch, page):
    repo = make_repo(tmp_path / "repo", {"progress.md": page})
    monkeypatch.chdir(repo)
    return repo


def whole(text, t):
    """The task's title as said in full: its cell, or the line under its heading when the cell cuts it."""
    try:
        return pi.full_title(pi.task_section(text, int(t.id.partition(".")[2]))) or t.title
    except pi.PageError:
        return t.title


def tasks(repo):
    """title -> the task, of every plan written."""
    return {whole(text, t): t for p in sorted((repo / PLANS).glob("*.md"))
            for text in [p.read_text(encoding="utf-8")] for t in pi.read_plan(text).tasks}


def rows(repo):
    """plan ID -> the index row."""
    return {r.id: r for r in pi.read_index((repo / "progress.md").read_text(encoding="utf-8"))}


def plan_of(task):
    return task.id.partition(".")[0]


def commit_split(repo):
    git(repo, "add", "--", "progress.md", "docs", ".claude", "roadmap.md")
    git(repo, "commit", "-q", "-m", "split")


def offered(capsys):
    """The title of the first task each offered plan gives."""
    code, out, err = run(capsys, "next", "--plan", "--limit", "0")
    assert code == 0, out + err
    found = []
    for ident in [line.split()[0] for line in out.splitlines() if line.strip()]:
        said = run(capsys, "next", ident)[1]
        found.append(said.split("  ")[1])
    return found


def line(out, start):
    return next(text for text in out.splitlines() if text.startswith(start))


def split_ok(capsys, *args):
    code, out, err = run(capsys, "split", *args)
    assert code == 0, out + err
    return out


def checked(repo, capsys):
    commit_split(repo)
    code, out, err = run(capsys, "check")
    assert code == 0, out + err


# ---------------------------------------------------------------- C1: a `Kind` column, and prose

def test_a_kind_column_marks_the_row_that_waits_on_the_user(tmp_path, monkeypatch, capsys):
    page = ("# Progress\n\n## Sequence to 100%\n\n| ID | What must be true | Check | Kind | State |\n"
            "|---|---|---|---|---|\n| A1 | sign in | c | user | open |\n| A2 | build it | c | agent | open |\n"
            "| A3 | the page shows kind: user rows | c | `User` | open |\n"
            "| A4 | the page shows kind: user rows too | c | - | open |\n")
    repo = repo_with(tmp_path, monkeypatch, page)
    out = split_ok(capsys, "--fix")
    assert "kind: user to waiting you 2" in out
    states = {title.split()[0]: t.state.kind for title, t in tasks(repo).items()}
    assert states == {"A1": "waiting", "A2": "open", "A3": "waiting", "A4": "open"}
    commit_split(repo)
    assert [t.split()[0] for t in offered(capsys)] == ["A2"]


# ---------------------------------------------------------------- C2: plans cut by what can start

CROSSED = (f"# P\n\n## Work\n\n### Alpha\n\n{HEAD}| A-1 | base | - | open |\n| A-2 | tiers on | B-1 | open |\n\n"
           f"### Beta\n\n{HEAD}| B-1 | platform deployed | A-1 | open |\n| B-2 | other | - | open |\n")


def test_without_a_packet_table_nothing_is_offered_before_its_need(tmp_path, monkeypatch, capsys):
    """Grouped by heading, Alpha needs Beta and Beta needs Alpha: the cut need let `tiers on` start at once."""
    repo = repo_with(tmp_path, monkeypatch, CROSSED)
    out = split_ok(capsys)
    assert "cycle" not in out, out
    assert [r.title for r in rows(repo).values()] == ["Alpha", "Beta"]
    checked(repo, capsys)
    assert offered(capsys) == ["A-1 base", "B-2 other"]


def item(line_, ident, state="open", needs="-", heading="h", **kw):
    return Item(ident, "thing", "", needs, state, heading, line_, {}, **kw)


def test_plans_follow_the_sections_then_the_done_rows(tmp_path):
    rows_ = [item(1, "D-1", "done"), item(2, "L-1", later=True), item(3, "U-1", "waiting"),
             item(4, "C-1", "merged", check_live=True), item(5, "W-2", needs="W-1", heading="y"),
             item(6, "W-1", needs="R-1", heading="x"), item(7, "R-1", heading="x"),
             item(8, "U-2", "waiting", needs="R-1"), item(9, "C-2", "merged", needs="R-1", check_live=True),
             item(10, "R-2", heading="y")]
    plans = group(rows_, [], {}, TODAY).plans
    assert [(p.name, [t.title.split(": ")[-1].split()[0] for t in p.tasks]) for p in plans] == [
        ("h", ["L-1", "U-1", "C-1", "U-2", "C-2"]), ("y", ["W-2", "R-2"]), ("x", ["W-1", "R-1"]),
        ("Done before the move", ["D-1"])]
    assert [p.done for p in plans] == [False] * 3 + [True]


def test_a_long_chain_of_needs_is_no_recursion():
    chain = [item(n, f"G-{n}", needs=f"G-{n - 1}" if n else "-") for n in range(1500)]
    assert len(group(chain, [], {}, TODAY).plans) == 100


@pytest.mark.parametrize("seal,needer", [
    ("| A-1 | parked: the seal | - | open |", "| A-2 | the pot | A-1 | open |"),
    ("| A-1 | parked: the seal | - | open |", "| A-2 | the pot | A-1 | blocked |"),  # it waits on the user
    ("| A-1 | the seal | - | parked |", "| A-2 | the pot | A-1 | open |"),
])
@pytest.mark.parametrize("packet", ["", "\n## Packets\n\n| Packet | Closes |\n|---|---|\n| P1 | A-1, A-2 |\n"])
def test_a_parked_row_that_work_needs_stays_parked(tmp_path, monkeypatch, capsys, seal, needer, packet):
    page = f"# P\n\n{HEAD}{seal}\n{needer}\n| A-3 | other | - | open |\n| A-4 | parked: the gilding | - | open |\n{packet}"
    repo = repo_with(tmp_path, monkeypatch, page)
    out = split_ok(capsys)
    assert "rows changed by rule: (Later) 2," in out, out
    assert "set aside but needed by other work, so still (Later): line 5 (needed by line 6)" in out, out
    found = {title.split()[0]: t for title, t in tasks(repo).items()}
    assert found["A-1"].title.endswith("(Later)") and plan_of(found["A-1"]) != plan_of(found["A-2"])
    assert plan_of(found["A-1"]) != plan_of(found["A-4"])
    assert found["A-2"].state.arg in ("you", found["A-1"].id)
    commit_split(repo)
    assert offered(capsys) == ["A-3 other"]
    code, out, err = run(capsys, "check")
    said = f"{plan_of(found['A-2'])} waits for {plan_of(found['A-1'])}, which is parked: unpark it or drop the need"
    assert code == 0 and (said in out + err) == (found["A-2"].state.arg != "you"), out + err


@pytest.mark.parametrize("cell,why", [("parked", "parked"), ("dropped", "dropped")])
def test_fix_refuses_a_need_on_a_parked_or_dropped_row(tmp_path, monkeypatch, capsys, cell, why):
    page = f"# P\n\n{HEAD}| A-1 | old way | - | {cell} |\n| A-2 | build on it | A-1 | open |\n"
    repo = repo_with(tmp_path, monkeypatch, page)
    code, out, err = run(capsys, "split", "--fix")
    assert code == 1 and "unresolved" in err and "nothing written" in err, out + err
    assert "unresolved needs: 1" in out and "need: line 6 (A-2): " in out, out
    assert f"'A-1', which is {why}" in out and git(repo, "status", "--porcelain") == "", out
    (repo / "progress.md").write_text(page.replace("| build on it | A-1 |", "| build on it | - |"), encoding="utf-8")
    assert "unresolved needs: 0" in split_ok(capsys, "--fix")


def test_without_fix_a_need_on_a_dropped_row_is_said(tmp_path, monkeypatch, capsys):
    repo_with(tmp_path, monkeypatch, f"# P\n\n{HEAD}| A-1 | old way | - | dropped |\n| A-2 | on it | A-1 | open |\n")
    assert "unmatched: A-2: need on a dropped row: A-1" in split_ok(capsys)


# (rows, the Closes cells, the row whose need is on a parked one); no two rows need each other, only their packets do
CROSSED_AT_PARKED = {
    "one-packet": ("| A-2 | the pot | A-1 | open |\n| A-1 | parked: the seal | A-3 | open |\n| A-3 | base | - | open |\n",
                   ["A-2, A-3, A-1"], "line 5 (A-2)"),
    "two-packets": ("| B-1 | b base | - | open |\n| A-1 | parked: one | - | open |\n| A-2 | parked: two | B-1 | open |\n"
                    "| A-3 | a top | A-1 | open |\n| B-2 | b top | A-2 | open |\n",
                    ["A-1, A-3", "B-1, B-2, A-2"], "line 9 (B-2)"),
}


@pytest.mark.parametrize("args", [(), ("--fix",)])
@pytest.mark.parametrize("name", CROSSED_AT_PARKED)
def test_packets_that_need_each_other_lose_no_need(tmp_path, monkeypatch, capsys, name, args):
    body, closes, at = CROSSED_AT_PARKED[name]
    packets = "".join(f"| P{n} | {cell} |\n" for n, cell in enumerate(closes, 1))
    repo = repo_with(tmp_path, monkeypatch, f"# P\n\n{HEAD}{body}\n## Packets\n\n| Packet | Closes |\n|---|---|\n{packets}")
    code, out, err = run(capsys, "split", *args)
    assert "made a cycle" not in out, out
    if args:  # `--fix` still refuses work that needs a parked row
        assert code == 1 and at in out and "which is parked" in out and git(repo, "status", "--porcelain") == "", out + err
    else:
        assert code == 0, out + err


def test_a_cycle_cut_with_no_parked_row_still_splits(tmp_path, monkeypatch, capsys):
    repo_with(tmp_path, monkeypatch, f"# P\n\n{HEAD}| A-1 | x | A-2 | open |\n| A-2 | y | A-1 | open |\n")
    out = split_ok(capsys)
    assert "made a cycle" in out and "unresolved" not in out, out


# ---------------------------------------------------------------- M2: text in a section left in the archive

PROSE = "The lid still has to be oiled.\n"


@pytest.mark.parametrize("body,note,title,listed", [
    (f"{PROSE}The rim is not built.\n", "text lines 9-10",
     "Compare the text of `Carry-over` in the archive with the plans",
     ["- line 9: The lid still has to be oiled.", "- line 10: The rim is not built."]),
    (f"{PROSE}\n- [ ] rim\n\n### Older\n\n- [ ] hinge\n", "2 items, lines 11, 15; text lines 9",
     "Compare the 2 items of `Carry-over` in the archive with the plans",
     ["- line 9: The lid still has to be oiled.", "- line 11: rim", "- line 15: hinge"]),
])
def test_an_archived_section_names_its_text_lines_and_has_a_task_for_them(tmp_path, monkeypatch, capsys, body, note,
                                                                         title, listed):
    repo = repo_with(tmp_path, monkeypatch, f"# P\n\n{HEAD}| A-1 | x | - | open |\n\n## Carry-over\n\n{body}")
    out = split_ok(capsys, "--fix", "--section", "Carry-over=archive")
    assert f"note: `Carry-over` is kept in the archive only: {note}\n" in out, out
    assert title in tasks(repo)
    text = "".join(p.read_text(encoding="utf-8") for p in (repo / PLANS).glob("*.md"))
    assert "\n".join(listed) in text, text
    checked(repo, capsys)


# ---------------------------------------------------------------- C3: a name with `and` in it

@pytest.mark.parametrize("cell", ["Music and plant apps", "music and plant apps", "`Music And Plant Apps`, A-9",
                                  "A-9; Music and plant apps."])
def test_a_need_whose_name_holds_and_is_found_in_any_letter_case(tmp_path, monkeypatch, capsys, cell):
    page = (f"# P\n\n{HEAD}| Music and plant apps | x | - | open |\n| A-9 | z | - | done |\n"
            f"| Tile | y | {cell} | open |\n")
    repo = repo_with(tmp_path, monkeypatch, page)
    out = split_ok(capsys)
    assert "unknown need" not in out, out
    found = tasks(repo)
    first, tile = found["Music and plant apps x"], found["Tile y"]
    assert first.id in pi.waits(tile.state)
    assert "needs:" not in tile.title
    checked(repo, capsys)
    assert offered(capsys) == ["Music and plant apps x"]


def test_two_names_that_differ_only_in_case_are_not_guessed():
    rows_ = [item(1, "pot"), item(2, "Pot"), item(3, "A-1", needs="POT")]
    assert any("POT" in why for _line, _ident, why in group(rows_, [], {}, TODAY).loose)


# ---------------------------------------------------------------- C4 and ruling 2: an unresolved need refuses

LOOSE = (f"# P\n\n{HEAD}| A-1 | sources rerun | - | 6 of 22 validated |\n| A-2 | board probed | A-1 | open |\n"
         "| A-3 | other | - | open |\n| A-4 | old | gone | done |\n")


def test_fix_lists_a_need_on_a_leftover_and_refuses_the_write(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, LOOSE)
    out = split_ok(capsys, "--fix", "--dry-run")
    assert "unresolved needs: 1" in out and "need: line 6 (A-2): " in out and "'A-1'" in out, out

    listing = tmp_path / "leftovers.txt"
    code, out, err = run(capsys, "split", "--fix", "--leftovers", str(listing))
    assert code == 1 and "correct" in err and "nothing written" in err, out + err
    assert git(repo, "status", "--porcelain") == "" and not listing.exists()

    (repo / "progress.md").write_text(LOOSE.replace("| board probed | A-1 |", "| board probed | - |"), encoding="utf-8")
    out = split_ok(capsys, "--fix", "--leftovers", str(listing))
    assert "unresolved needs: 0" in out


def test_fix_refuses_rows_that_need_each_other(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, f"# P\n\n{HEAD}| A-1 | x | A-2 | open |\n| A-2 | y | A-1 | open |\n"
                                            "| A-3 | z | A-3 | open |\n")
    code, out, err = run(capsys, "split", "--fix")
    assert code == 1 and "correct" in err, out + err
    assert "need: line 6" in out or "need: line 5" in out, out
    assert "needs itself" in out and git(repo, "status", "--porcelain") == ""


# ---------------------------------------------------------------- C5: a section left in the archive

REPEATS = (f"# P\n\n{HEAD}| A-1 | the pot | - | open |\n\n## Carry-over\n\n"
           "Each open row here is also covered above.\n\n| Open task | Why |\n|---|---|\n| the pot again | late |\n"
           "| the lid again | done last week, or not |\n\n- [ ] the rim again\n\n"
           "## Waiting on you\n\n- which paint, again?\n\n## Deferred\n\n- a second kettle\n")
ARCHIVED = ("--section", "Carry-over=archive", "--section", "waiting on you=archive")


def test_a_section_given_the_role_archive_makes_one_task_to_compare_it(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, REPEATS)
    out = split_ok(capsys, *ARCHIVED)
    assert line(out, "from other sections:") == "from other sections: open=3 waiting=0 done=0 dropped=0"
    assert "note: `Carry-over` is kept in the archive only: 3 items, lines 13-14, 16" in out, out
    assert "note: `Waiting on you` is kept in the archive only: 1 item, lines 20" in out, out
    found = tasks(repo)
    compare = found["Compare the 3 items of `Carry-over` in the archive with the plans"]
    assert compare.state.kind == "open"
    assert "Compare the 1 item of `Waiting on you` in the archive with the plans" in found
    assert not any(title.startswith(("the pot again", "which paint", "the rim again")) for title in found)
    text = "".join(p.read_text(encoding="utf-8") for p in (repo / PLANS).glob("*.md"))
    assert "- line 13: the pot again" in text and "- line 16: the rim again" in text
    checked(repo, capsys)


def test_the_role_archive_is_only_for_a_section_read_by_name(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, REPEATS + "\n## Notes\n\n- [ ] sweep\n")
    code, out, err = run(capsys, "split", *ARCHIVED, "--section", "Notes=archive")
    assert code == 1 and "archive" in err and "Notes" in err, out + err
    assert git(repo, "status", "--porcelain") == ""


# ---------------------------------------------------------------- C6: work left inside a ticked box

TICKED = (f"# P\n\n{HEAD}| A-1 | the pot | - | open |\n\n## Done\n\n- [x] lookups caught. Left: a real box\n"
          "- [x] filters. Left, each needs a plan first: phones ask the home's filter\n      before ours\n"
          "- [x] sign-in, not yet on phones\n- [x] pins are Still manual\n- [x] all of it, nothing left over\n")


def test_a_ticked_item_that_says_work_is_left_is_noted_with_its_text(tmp_path, monkeypatch, capsys):
    repo_with(tmp_path, monkeypatch, TICKED)
    out = split_ok(capsys, "--dry-run")
    noted = [text for text in out.splitlines() if "ticked, and says work is left" in text]
    assert [text.split(":")[1].strip() for text in noted] == ["line 9", "line 10", "line 12", "line 13"], out
    assert noted[1].endswith("Left, each needs a plan first: phones ask the home's filter before ours"), noted[1]


# ---------------------------------------------------------------- C7: held work is said

def test_next_plan_says_what_is_held_when_nothing_can_start(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, f"# P\n\n{HEAD}| A-1 | the pot | - | blocked |\n\n## Deferred\n\n- a kettle\n")
    split_ok(capsys)
    checked(repo, capsys)
    later = plan_of(tasks(repo)["a kettle (Later)"])
    code, out, _err = run(capsys, "next", "--plan")
    assert code == 1
    assert out == f"progress: nothing to start: 1 task waits on you, 1 plan held as Later ({later})\n"


# ---------------------------------------------------------------- ruling 3 and C10: done rows and ticked items

def proofs_repo(tmp_path, monkeypatch, more=""):
    repo = make_repo(tmp_path / "repo", {"README.md": "x\n"})
    sha = git(repo, "rev-parse", "--short=10", "HEAD").strip()
    page = ("# P\n\n## Work\n\n### Alpha\n\n| ID | What | Proof | State |\n|---|---|---|---|\n"
            f"| A-1 | old pot | `make a` | done 2029-01-02 |\n| A-2 | the lid | - | open |\n"
            f"| A-3 | the rim | `make c` at {sha} | done 2029-01-03 |\n{more}")
    commit(repo, {"progress.md": page})
    monkeypatch.chdir(repo)
    return repo, sha


def land_live_plan(repo, sha, capsys, title):
    task = tasks(repo)[title]
    for argv in (["done", task.id, "--proof", f"{sha}; looked"],
                 ["land", plan_of(task), "--merge", sha, "--proof", "seen live"]):
        code, out, err = run(capsys, *argv)
        assert code == 0, out + err
        if git(repo, "status", "--porcelain").strip():  # `done` leaves its change to commit, `land` commits its own
            git(repo, "add", "--", "progress.md", "docs")
            git(repo, "commit", "-q", "-m", argv[0])


def test_no_live_plan_holds_a_done_row_so_land_never_meets_one(tmp_path, monkeypatch, capsys):
    repo, sha = proofs_repo(tmp_path, monkeypatch, "\n## Carry-over\n\n- [x] oiled the hinge\n")
    split_ok(capsys)
    found = tasks(repo)
    done_page = (repo / "docs/progress-done.md").read_text(encoding="utf-8")
    for title in ("A-1 old pot", "A-3 the rim", "oiled the hinge"):
        assert found[title].state.kind == "done"
        assert plan_of(found[title]) not in rows(repo) and f"| {plan_of(found[title])} |" in done_page
    checked(repo, capsys)
    land_live_plan(repo, sha, capsys, "A-2 the lid")


def test_beside_a_packet_table_only_a_done_row_without_proof_leaves_its_packet(tmp_path, monkeypatch, capsys):
    repo, sha = proofs_repo(tmp_path, monkeypatch,
                            "\n## Packets\n\n| Packet | Closes |\n|---|---|\n| P1 | A-1, A-2, A-3 |\n")
    split_ok(capsys)
    found = tasks(repo)
    old, lid, rim = found["A-1 old pot"], found["A-2 the lid"], found["A-3 the rim"]
    assert plan_of(lid) == plan_of(rim) != plan_of(old) and plan_of(old) not in rows(repo)
    checked(repo, capsys)
    land_live_plan(repo, sha, capsys, "A-2 the lid")


def test_a_ticked_deferred_item_stays_in_the_archive(tmp_path, monkeypatch, capsys):
    page = f"# P\n\n{HEAD}| A-1 | the pot | - | open |\n\n## Deferred\n\n- [x] a first kettle\n- a second kettle\n"
    repo = repo_with(tmp_path, monkeypatch, page)
    out = split_ok(capsys)
    assert not any("first kettle" in title for title in tasks(repo))
    assert "kept in the archive only: line 9 (Deferred): a first kettle" in out, out
    assert "from other sections: open=1 waiting=0 done=0 dropped=0" in out
