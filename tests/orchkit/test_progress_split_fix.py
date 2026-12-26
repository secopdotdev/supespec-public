"""`orchkit progress split --fix` and the box lists of a section role. Invented pages of the refused line shapes; no
clock."""
import pytest

from orchkit import progress_index as pi

from test_progress_read import git, make_repo, run

PLANS = "docs/superpowers/plans"
TODAY = "2030-05-05"
HEAD = "| Item | Must be true | Source | Check | After | State | Owner |\n|---|---|---|---|---|---|---|\n"


def row(name, state, source="memo 1", owner="-"):
    return f"| **{name}** | {name} holds | {source} | look | - | {state} | {owner} |\n"


KEPT = {
    "Fill merged": "blocked (fill fixes merged and replayed on one captured form)",
    "Pages clean": "running (2029-01-02: the button was pressed and dropped in silence)",
    "Titles fixed": "todo: scan of 70 files 2029-01-02",
    "Loosening": "parked: two rounds showed a gap, so it was removed",
    "Searched": "unproven (merged; live pass on the branch code)",
    "History cap": "merged except the history cap: it waits for your yes",
    "Phone sitting": "user-only",
    "Half done": "done except the restart",
    "Build wait": "waiting on the build",
}
UNCOVERED = {
    "Clear buttons": "Buttons shown in a sandbox (minor: none queued); a restart is owed",
    "Sources rerun": "6 of 22 sources validated",
}


def refused_shapes():
    rows = "".join(row(name, state) for name, state in {**KEPT, **UNCOVERED}.items())
    rows += row("Boot starts", "open", source="answer 2029-01-02 10:00Z (notes.md 2); failed since then",
                owner="build-b")
    return (f"# Progress\n\n**Goal:** x\n\n## Sequence to 100%\n\n### Part one\n\n{HEAD}{rows}\n"
            "### Done, with recorded proof\n\n"
            "Proof is a commit in this history, or a read on 2029-01-02.\n\n"
            "| Item | What is true | Source | Proof |\n|---|---|---|---|\n"
            "| **Kettle** | the kettle boils | memo 2 | `boil` rc=0 |\n\n"
            "### Dropped (not counted)\n\n| Item | What it was | Why |\n|---|---|---|\n"
            "| **Old lid** | a lid | not wanted |\n\n"
            "### Branches in flight\n\nRead 2029-01-02 (`git branch`).\n\n"
            "| Branch | Holds | Item |\n|---|---|---|\n| spare-branch | one commit | Fill merged |\n\n"
            "## Steps only you can do\n\n1. Settle the floor. Pick: keep, as you ruled on 2029-01-02.\n\n"
            "## Carry-over\n\nRows closed on 2029-01-02 by their commits are listed elsewhere.\n\n"
            "Rows that were done or dropped are in the previous page.\n\n"
            "- known issue (2029-01-02): a form is filled twice\n\n"
            "## Deferred\n\n- refusal text (2029-01-02, session 2)\n")


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(pi, "today", lambda: TODAY)


def repo_with(tmp_path, monkeypatch, page):
    repo = make_repo(tmp_path / "repo", {"progress.md": page})
    monkeypatch.chdir(repo)
    return repo


def plans(repo):
    return "".join(p.read_text(encoding="utf-8") for p in sorted((repo / PLANS).glob("*.md")))


def whole(text, t):
    """The task's title as said in full: its cell, or the line under its heading when the cell cuts it."""
    try:
        return pi.full_title(pi.task_section(text, int(t.id.partition(".")[2]))) or t.title
    except pi.PageError:
        return t.title


def tasks(repo):
    """title -> (state kind, done when, proof) of every task written."""
    out = {}
    for path in (repo / PLANS).glob("*.md"):
        text = path.read_text(encoding="utf-8")
        for task in pi.read_plan(text).tasks:
            out[whole(text, task)] = (task.state.kind, task.done_when, task.proof)
    return out


def commit_split(repo):
    git(repo, "add", "--", "progress.md", "docs", ".claude", "roadmap.md")
    git(repo, "commit", "-q", "-m", "split")


def line(out, start):
    return next(text for text in out.splitlines() if text.startswith(start))


def test_without_fix_the_refused_shapes_still_refuse(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, refused_shapes())
    code, out, err = run(capsys, "split", "--dry-run")
    assert code == 1 and "lines to edit first" in err, out + err
    assert git(repo, "status", "--porcelain") == ""


def test_fix_dry_run_counts_and_lists_leftovers_and_writes_nothing(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, refused_shapes())
    code, out, err = run(capsys, "split", "--fix", "--dry-run")
    assert code == 0, out + err
    # 5 kept open words and one `open` row; user-only, blocked and waiting wait; one done-table row
    assert line(out, "before:") == "before: open=7 waiting=3 done=1 dropped=0"
    assert line(out, "after:") == "after: open=7 waiting=3 done=1 dropped=0"
    listed = out[out.index("\nleftovers: "):]
    for name in UNCOVERED:
        assert name in listed, listed
    assert "spare-branch" in listed and "done or dropped are in the previous page" in listed
    assert "Old lid" not in listed and "Kettle" not in listed
    assert git(repo, "status", "--porcelain") == ""


def test_fix_needs_a_leftovers_file_then_splits_and_reruns_to_nothing(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, refused_shapes())
    code, out, err = run(capsys, "split", "--fix")
    assert code == 1 and "--leftovers" in err and "Sources rerun" in out + err, out + err
    assert git(repo, "status", "--porcelain") == ""

    listing = tmp_path / "leftovers.txt"
    code, out, err = run(capsys, "split", "--fix", "--leftovers", str(listing))
    assert code == 0, out + err
    written = tasks(repo)
    for name, cell in KEPT.items():
        live = "Check live: " if cell.startswith(("unproven", "merged")) else ""
        later = " (Later)" if cell.startswith("parked") else ""
        state, _check, proof = written[f"{live}**{name}** {name} holds{later}"]
        kinds = ("later",) if later else ("waiting",) if cell.startswith(("blocked", "user", "waiting")) else ("open", "land")
        assert state in kinds and proof == ""
        assert f"- State on the old page: {cell}\n" in plans(repo)
    assert "- source: answer 2029-01-02 10:00Z (notes.md 2); failed since then" in plans(repo)
    assert "owner: build-b" in plans(repo)
    assert written["**Kettle** the kettle boils"][0] == "done"
    for name in UNCOVERED:
        assert f"**{name}**" not in plans(repo) and name in listing.read_text(encoding="utf-8")
    assert (repo / "docs/progress-archive.md").read_text(encoding="utf-8") == refused_shapes()

    commit_split(repo)
    code, out, err = run(capsys, "check")
    assert code == 0, out + err
    code, out, err = run(capsys, "split", "--fix", "--leftovers", str(tmp_path / "again.txt"))
    assert code == 0 and "nothing to do" in out
    assert git(repo, "status", "--porcelain") == "" and not (tmp_path / "again.txt").exists()


@pytest.mark.parametrize("cell", ["closed 2029-01-02", "discard", "dropped? no", "not started", "openly disputed",
                                  "user-onlyx"])
def test_fix_never_guesses_a_state(tmp_path, monkeypatch, capsys, cell):
    page = f"# P\n\n## Work\n\n{HEAD}{row('One', cell)}{row('Two', 'open')}"
    repo_with(tmp_path, monkeypatch, page)
    code, out, err = run(capsys, "split", "--fix", "--dry-run")
    assert code == 0, out + err
    assert line(out, "after:") == "after: open=1 waiting=0 done=0 dropped=0"
    assert line(out, "leftovers:") == "leftovers: 1" and "**One**" in out


@pytest.mark.parametrize("cell", ["done except the restart", "done 2029-01-02 but reopened", "**done** but not yet"])
def test_fix_reads_done_with_more_words_as_open_never_done(tmp_path, monkeypatch, capsys, cell):
    repo = repo_with(tmp_path, monkeypatch, f"# P\n\n## Work\n\n{HEAD}{row('One', cell)}")
    code, out, err = run(capsys, "split", "--fix")
    assert code == 0, out + err
    state, done_when, proof = tasks(repo)["**One** One holds"]
    assert (state, proof) == ("open", "") and f"- State on the old page: {cell}" in plans(repo)


def test_fix_refuses_an_open_box_that_a_leftover_would_leave_in_the_archive(tmp_path, monkeypatch, capsys):
    page = f"# P\n\n## Work\n\n{HEAD}{row('One', 'open')}\n## Deferred\n\n- [ ] the pot, half done\n"
    repo = repo_with(tmp_path, monkeypatch, page)
    code, out, err = run(capsys, "split", "--fix", "--leftovers", str(tmp_path / "l.txt"))
    assert code == 1 and "`Deferred`: 1 open box line" in err and "only in the archive" in err, out + err
    assert git(repo, "status", "--porcelain") == "" and not (tmp_path / "l.txt").exists()


BOXES = """# Progress

The one list of what is left.

## Done

- [x] sign-in
- [x] filter, one for each home

## Being built

- [x] lookups caught. Left: a real box
- [ ] lookups while the server is away, when the device
      changes networks
      - [ ] and when both restart
- [ ] ready images
continued without an indent

```
- [ ] an example in a fence
```

## Needs the owner

1. [ ] decide on the button
"""
ROLES = ("--section", "Being built=open", "--section", "Needs the owner=waiting")


def test_box_lists_of_a_role_section_are_tasks(tmp_path, monkeypatch, capsys):
    repo = repo_with(tmp_path, monkeypatch, BOXES)
    code, out, err = run(capsys, "split", *ROLES, "--dry-run")
    assert code == 0, out + err
    assert line(out, "before:") == "before: open=3 waiting=1 done=0 dropped=0"
    assert line(out, "after:") == "after: open=3 waiting=1 done=0 dropped=0"
    assert git(repo, "status", "--porcelain") == ""

    code, out, err = run(capsys, "split", *ROLES)
    assert code == 0, out + err
    written = tasks(repo)
    assert written["lookups while the server is away, when the device changes networks"][0] == "open"
    assert written["and when both restart"][0] == "open"
    assert written["ready images continued without an indent"][0] == "open"
    assert written["decide on the button"][0] == "waiting"
    assert "sign-in" not in written and "lookups caught. Left: a real box" not in written
    assert "an example in a fence" not in plans(repo)
    assert "ready images" not in (repo / "progress.md").read_text(encoding="utf-8")
    commit_split(repo)
    code, out, err = run(capsys, "check")
    assert code == 0, out + err
    code, out, err = run(capsys, "split")
    assert code == 0 and git(repo, "status", "--porcelain") == ""


def test_more_boxes_than_one_plan_holds_are_split_over_plans(tmp_path, monkeypatch, capsys):
    page = "# P\n\n## Many\n\n" + "".join(f"- [ ] thing {n}\n" for n in range(40))
    repo = repo_with(tmp_path, monkeypatch, page)
    code, out, err = run(capsys, "split", "--section", "Many=open")
    assert code == 0, out + err
    assert line(out, "after:") == "after: open=40 waiting=0 done=0 dropped=0"
    assert len(tasks(repo)) == 40 and len(list((repo / PLANS).glob("*.md"))) == 3


def test_an_open_box_under_a_ticked_item_of_a_section_stays_open(tmp_path, monkeypatch, capsys):
    page = "# P\n\n## Carry-over\n\n- [x] fix kettle\n  - [ ] fit the lid\n"
    repo = repo_with(tmp_path, monkeypatch, page)
    code, out, err = run(capsys, "split")
    assert code == 0, out + err
    assert tasks(repo)["fit the lid"][0] == "open" and tasks(repo)["fix kettle"][0] == "done"
