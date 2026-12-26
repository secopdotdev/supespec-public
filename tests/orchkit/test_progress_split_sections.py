"""`orchkit progress split`: no open box is lost, `--section` gives box lists a role, parked work is Later, a split
page is nothing to do, and refusals are grouped by reason. Invented pages; no clock."""
import pytest

from orchkit import progress_index as pi

from test_progress_read import git, make_repo, run

PLANS = "docs/superpowers/plans"
TODAY = "2030-05-05"
HEAD = "| ID | Done when | State |\n|---|---|---|\n"

# The shape of a page that keeps its open work as boxes under plain headings: no table, no waiting section.
BOXED = """# Progress

The one list of what is left.

## Done

- [x] sign-in

## Being built

- [x] the first case
- [ ] the two cases that still fail,
      when the device changes networks

## Alpha: next

- [ ] ready images
- [ ] Parked: the gateway speed
### Small things

- [ ] a smaller thing

## Needs real devices or the owner

- [ ] decide on the button
- [ ] a lawyer reads the terms
- [x] a key was bought
"""
ROLES = ["--section", "Being built=open", "--section", "alpha: next=open",
         "--section", "Needs real devices or the owner=waiting"]


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(pi, "today", lambda: TODAY)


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


def commit_split(repo):
    git(repo, "add", "--", "progress.md", "docs", ".claude", "roadmap.md")
    git(repo, "commit", "-q", "-m", "split")


def line(out, start):
    return next(text for text in out.splitlines() if text.startswith(start))


def untouched(repo):
    return git(repo, "status", "--porcelain") == ""


@pytest.mark.parametrize("extra", [[], ["--dry-run"], ["--fix"]])
def test_open_boxes_that_would_reach_only_the_archive_refuse_by_section(tmp_path, monkeypatch, capsys, extra):
    repo = repo_with(tmp_path, monkeypatch, BOXED)
    code, out, err = run(capsys, "split", *extra)
    assert code == 1 and "only in the archive" in err and "nothing written" in err, out + err
    assert "`Being built`: 1 open box line (line 12)" in err
    assert "`Alpha: next`: 2 open box lines (lines 17, 18)" in err
    assert "`Needs real devices or the owner`: 2 open box lines (lines 25, 26)" in err
    assert untouched(repo)


def test_a_section_left_without_a_role_still_refuses(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, BOXED)
    code, _out, err = run(capsys, "split", *ROLES[:4])
    assert code == 1 and "`Needs real devices or the owner`: 2 open box lines" in err, err
    assert "Being built" not in err and untouched(repo)


def test_roles_make_the_open_boxes_tasks_and_next_offers_no_waiting_one(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, BOXED)
    code, out, err = run(capsys, "split", *ROLES)
    assert code == 0, out + err
    assert line(out, "before:") == "before: open=4 waiting=2 done=0 dropped=0"
    assert line(out, "after:") == "after: open=4 waiting=2 done=0 dropped=0"
    found = tasks(repo)
    assert {title: t.state.kind for title, t in found.items()} == {
        "the two cases that still fail, when the device changes networks": "open", "ready images": "open",
        "a smaller thing": "open", "Parked: the gateway speed (Later)": "later", "decide on the button": "waiting",
        "a lawyer reads the terms": "waiting"}
    assert all(t.proof == "" for t in found.values())
    assert "a key was bought" in (repo / "docs/progress-archive.md").read_text(encoding="utf-8")
    commit_split(repo)
    code, out, err = run(capsys, "check")
    assert code == 0, out + err

    code, plans, err = run(capsys, "next", "--plan", "--limit", "0")
    assert code == 0, plans + err
    assert "Needs real devices" not in plans
    offered = ""
    for ident in {t.id.partition(".")[0] for t in found.values()}:
        offered += run(capsys, "next", ident)[1]
    assert "ready images" in offered
    for waiting in ("decide on the button", "a lawyer reads", "gateway speed"):
        assert waiting not in offered


@pytest.mark.parametrize("value, code, said", [
    ("No such heading=open", 1, "no heading 'No such heading'"),
    ("Carry-over=waiting", 1, "already"),
    ("Being built=done", 64, "open or waiting"),
    ("Being built", 64, "open or waiting"),
])
def test_a_role_that_cannot_be_given_writes_nothing(tmp_path, monkeypatch, capsys, value, code, said):
    repo = repo_with(tmp_path, monkeypatch, BOXED + "\n## Carry-over\n\n- sand the edge\n")
    got, out, err = run(capsys, "split", *ROLES, "--section", value)
    assert got == code and said in err, out + err
    assert untouched(repo)


def test_a_subsection_takes_its_own_role_over_the_one_above(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, "# P\n\n## Work\n\n- [ ] a\n\n### On a phone\n\n- [ ] b\n\n## Next\n\n- [ ] c\n")
    code, _out, err = run(capsys, "split", "--section", "Work=open", "--section", "On a phone=waiting")
    assert code == 1 and "`Next`: 1 open box line" in err and "Work" not in err, err
    code, out, err = run(capsys, "split", "--section", "Work=open", "--section", "On a phone=waiting",
                         "--section", "Next=open")
    assert code == 0, out + err
    assert {title: t.state.kind for title, t in tasks(repo).items()} == {"a": "open", "b": "waiting", "c": "open"}


@pytest.mark.parametrize("body", [
    "> - [ ] a quoted box\n", "- [~] a half box\n", "- [ ]\n", "```\nnever closed\n\n- [ ] a box after it\n",
])
def test_an_open_box_that_no_task_holds_refuses(tmp_path, monkeypatch, capsys, body):
    repo = repo_with(tmp_path, monkeypatch, f"# P\n\n## Work\n\n{body}")
    code, out, err = run(capsys, "split", "--section", "Work=open")
    assert code == 1 and "`Work`: 1 open box line" in err, out + err
    assert untouched(repo)


@pytest.mark.parametrize("section", ["Waiting on you", "Steps only you can do"])
@pytest.mark.parametrize("fix", [[], ["--fix"]])
def test_a_ticked_item_of_a_waiting_section_is_never_written_as_done(tmp_path, monkeypatch, capsys, section, fix):
    page = f"# P\n\n{HEAD}| A-1 | t | open |\n\n## {section}\n\n- [x] asked once\n- ask again\n  - [ ] and again\n"
    repo = repo_with(tmp_path, monkeypatch, page)
    code, out, err = run(capsys, "split", *fix)
    assert code == 0, out + err
    assert "asked once" not in "".join(tasks(repo)) and all(t.state.kind != "done" for t in tasks(repo).values())
    assert "kept in the archive only: line" in out and "asked once" in out


@pytest.mark.parametrize("fix", [[], ["--fix"]])
def test_parked_deferred_and_out_of_scope_rows_stay_open_and_are_later(tmp_path, monkeypatch, capsys, fix):
    page = (f"# P\n\n{HEAD}| A-1 | the pot | parked: no patched pot yet |\n| A-2 | the lid | deferred by the ruling |\n"
            "| A-3 | the rim | Out of scope |\n| A-4 | Parked: the spout | open |\n"
            "| A-5 | Deferred pot findings fixed | open |\n| A-6 | the base | waiting (deferred 2030-05-01) |\n"
            "\n## Deferred\n\n- a second kettle\n- [ ] a third kettle\n\n## Carry-over\n\n- parked, the old kettle\n")
    repo = repo_with(tmp_path, monkeypatch, page)
    code, out, err = run(capsys, "split", *fix)
    assert code == 0, out + err
    found = tasks(repo)
    assert {title: t.state.kind for title, t in found.items()} == {
        "A-1 the pot (Later)": "later", "A-2 the lid (Later)": "later", "A-3 the rim (Later)": "later",
        "A-4 Parked: the spout (Later)": "later", "A-5 Deferred pot findings fixed": "open",
        "A-6 the base (Later)": "waiting", "a second kettle (Later)": "later", "a third kettle (Later)": "later",
        "parked, the old kettle (Later)": "later"}
    said = "".join(f.read_text(encoding="utf-8") for f in (repo / PLANS).glob("*.md"))
    assert "- State on the old page: parked: no patched pot yet" in said
    assert "- State on the old page: Out of scope" in said
    assert line(out, "after:") == "after: open=5 waiting=1 done=0 dropped=0"
    assert "rows changed by rule: (Later) 8, kind: user to waiting you 0, Check live 0" in out
    commit_split(repo)
    code, out, err = run(capsys, "check")
    assert code == 0, out + err


@pytest.mark.parametrize("fix", [[], ["--fix"]])
def test_a_row_marked_kind_user_waits_on_the_user(tmp_path, monkeypatch, capsys, fix):
    page = ("# P\n\n## Work\n\n| ID | Done when | Source | State |\n|---|---|---|---|\n"
            "| A-1 | sign the app in | list it (kind: user) | open |\n| A-2 | build it | a note | open |\n"
            "| A-3 | read it back | seen (kind: user) | done 2030-05-01 |\n"
            "\n## Carry-over\n\n- press the button\n  (`kind: user`)\n"
            "\n## Boxes\n\n- [ ] try the phone\n      kind: user\n- [ ] sweep the yard\n")
    repo = repo_with(tmp_path, monkeypatch, page)
    code, out, err = run(capsys, "split", "--section", "Boxes=open", *fix)
    assert code == 0, out + err
    states = {title.split(" kind:")[0].split(" (")[0]: t.state.kind for title, t in tasks(repo).items()}
    assert states == {"A-1 sign the app in": "waiting", "A-2 build it": "open", "A-3 read it back": "done",
                      "press the button": "waiting", "try the phone": "waiting", "sweep the yard": "open"}
    assert "rows changed by rule: (Later) 0, kind: user to waiting you 3, Check live 0" in out


@pytest.mark.parametrize("fix", [[], ["--fix"]])
def test_unproven_and_merged_rows_stay_open_to_be_checked_live(tmp_path, monkeypatch, capsys, fix):
    page = (f"# P\n\n{HEAD}| A-1 | the pot | unproven |\n| A-2 | the lid | merged on PR #11 (built, unvalidated) |\n"
            "| A-3 | the rim | **merged** d763f6cdc; VM run, 5 red fixed |\n| A-4 | the base | open |\n")
    repo = repo_with(tmp_path, monkeypatch, page)
    code, out, err = run(capsys, "split", *fix)
    assert code == 0, out + err
    found = tasks(repo)
    assert {title: t.state.kind for title, t in found.items()} == {
        "Check live: A-1 the pot": "land", "Check live: A-2 the lid": "land", "Check live: A-3 the rim": "land",
        "A-4 the base": "open"}
    said = "".join(f.read_text(encoding="utf-8") for f in (repo / PLANS).glob("*.md"))
    assert "- State on the old page: merged on PR #11 (built, unvalidated)" in said
    assert line(out, "after:") == "after: open=4 waiting=0 done=0 dropped=0"
    assert "rows changed by rule: (Later) 0, kind: user to waiting you 0, Check live 3" in out


def test_a_plan_of_later_tasks_only_is_not_offered_even_when_core_work_needs_it(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, f"# P\n\n{HEAD}| A-1 | the pot | open |\n\n## Deferred\n\n- a second kettle\n")
    assert run(capsys, "split")[0] == 0
    found = tasks(repo)
    core, later = (found[t].id.partition(".")[0] for t in ("A-1 the pot", "a second kettle (Later)"))
    index = repo / "progress.md"
    rows = index.read_text(encoding="utf-8").split("\n")
    at = next(n for n, row in enumerate(rows) if row.startswith(f"| {core} |"))
    cells = rows[at].split("|")
    cells[3] = f" {later} "
    rows[at] = "|".join(cells)
    index.write_text("\n".join(rows), encoding="utf-8", newline="\n")
    commit_split(repo)
    code, out, err = run(capsys, "next", "--plan", "--limit", "0")
    said = f"progress: nothing to start: 1 plan held as Later ({later}), 1 task waits for other work\n"
    assert code == 1 and out == said, out + err
    code, out, err = run(capsys, "next", later)  # its task is `later`: not offered until the row is unparked
    assert code == 1 and "a second kettle" not in out, out + err


def test_a_plan_of_later_tasks_only_is_not_offered_while_another_plan_has_core_work(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch,
                     f"# P\n\n{HEAD}| A-1 | the pot | open |\n\n## Deferred\n\n- a second kettle\n- [x] a first kettle\n")
    assert run(capsys, "split")[0] == 0
    commit_split(repo)
    found = tasks(repo)
    core, later = found["A-1 the pot"].id, found["a second kettle (Later)"].id
    plan = later.partition(".")[0]
    code, out, err = run(capsys, "next", "--plan", "--limit", "0")
    offered = [row.split()[0] for row in out.splitlines() if row.strip()]
    assert code == 0 and core.partition(".")[0] in offered and plan not in offered, out + err
    code, out, err = run(capsys, "next", plan)
    assert code == 1 and "a second kettle" not in out, out + err
    code, out, err = run(capsys, "done", core, "--proof", f"{git(repo, 'rev-parse', 'HEAD').strip()}; the suite passed")
    assert code == 0, out + err
    git(repo, "add", "--", "docs", "progress.md")
    git(repo, "commit", "-q", "-m", "tick")
    code, out, err = run(capsys, "next", plan)
    assert code == 1 and "a second kettle" not in out, out + err
    code, out, err = run(capsys, "next", "--plan", "--limit", "0")  # no Core work left, and still not offered
    assert code == 1 and out == f"progress: nothing to start: 1 plan held as Later ({plan})\n", out + err


def test_a_need_names_a_row_whose_id_is_written_in_bold(tmp_path, monkeypatch, capsys):
    page = ("# P\n\n## Work\n\n| ID | What | Needs | State |\n|---|---|---|---|\n"
            "| **Take a restore point** | copy it | - | open |\n"
            "| **Upgrade the box** | upgrade it | Take a restore point | open |\n")
    repo = repo_with(tmp_path, monkeypatch, page)
    code, out, err = run(capsys, "split")
    assert code == 0 and "unknown need" not in out, out + err
    commit_split(repo)
    imported = tasks(repo)
    first = imported["**Take a restore point** copy it"]
    second = imported["**Upgrade the box** upgrade it"]
    assert pi.waits(second.state) == [first.id], second
    code, out, _err = run(capsys, "next", first.id.partition(".")[0])
    assert code == 0 and "copy it" in out and "upgrade it" not in out, out


def test_an_imported_item_with_no_check_is_offered_as_written_and_ticked_only_with_proof(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, "# P\n\n## Work\n\n- [ ] ready images\n")
    assert run(capsys, "split", "--section", "Work=open")[0] == 0
    commit_split(repo)
    task = tasks(repo)["ready images"]
    code, out, _err = run(capsys, "next", task.id.partition(".")[0])
    assert code == 0 and "(check: done as written)" in out, out
    code, out, err = run(capsys, "done", task.id, "--proof", "looks fine")
    assert code == 1 and "check that passed" in out + err, out + err


@pytest.mark.parametrize("argv", [[], ["--dry-run"], ["--fix", "--leftovers", "LIST", "--map", "MAP"],
                                  ["--section", "Work=open"]])
def test_a_split_page_is_nothing_to_do(tmp_path, monkeypatch, capsys, argv):
    repo = repo_with(tmp_path, monkeypatch, "# P\n\n## Work\n\n- [ ] ready images\n")
    assert run(capsys, "split", "--section", "Work=open")[0] == 0
    commit_split(repo)
    argv = [str(tmp_path / a) if a in ("LIST", "MAP") else a for a in argv]
    code, out, err = run(capsys, "split", *argv)
    assert code == 0 and "nothing to do" in out, out + err
    assert untouched(repo) and not (tmp_path / "LIST").exists() and not (tmp_path / "MAP").exists()


@pytest.mark.parametrize("fix", [[], ["--fix", "--dry-run"]])
def test_many_lines_refused_for_one_reason_give_the_reason_once(tmp_path, monkeypatch, capsys, fix):
    rows = "".join(f"| A-{n} | thing {n} | closed by hand {n} |\n" for n in range(40))
    repo_with(tmp_path, monkeypatch, f"# P\n\n{HEAD}{rows}")
    code, out, err = run(capsys, "split", *fix)
    said = out + err
    assert code == (0 if fix else 1), said
    assert said.count("is not a plain State cell") == 1 and "40 lines" in said
    assert all(f"line {5 + n} (A-{n}) " in said for n in range(40))
    assert len(said) < 2600, len(said)


def test_long_lists_of_a_report_are_grouped(tmp_path, monkeypatch, capsys):
    rows = "".join(f"| A-{n} | thing {n} | done |\n" for n in range(30))
    notes = "".join(f"- note number {n} that stays behind\n" for n in range(100))
    repo_with(tmp_path, monkeypatch, f"# P\n\n{HEAD}{rows}\n## History\n\n{notes}")
    code, out, err = run(capsys, "split", "--dry-run")
    assert code == 0, out + err
    assert "note: 30 rows have no one date" in out and "kept in the archive only: 100 lines" in out
    assert "History: lines " in out and len(out) < 2000, len(out)
