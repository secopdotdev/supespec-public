"""`orchkit progress add`: plan files, IDs and rows, committed on the integration branch from any branch."""
import json
import os

import pytest

from orchkit import parallel, paths, progress_claims, progress_index as pi

from test_progress_read import PLANS, basic, git, plan, run, write

SMALL = f"{PLANS}/small-changes.md"
RAW = "\n".join([
    "# Restore Implementation Plan", "", "**Goal:** restores work.", "", "```", "### Task 9: fenced", "```", "",
    "### Task 1: Timer", "", "Depends: none", "Done when: timer listed", "",
    "### Task 2: Drill", "", "**Depends:** Task 1", "Proof: drill exits 0", "",
    "### Task 3: Docs", "", "steps", ""])


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    for key, value in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                       ("GIT_COMMITTER_NAME", "T"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(key, value)
    return basic(tmp_path, monkeypatch, [("R7", "-", "open")], {f"{PLANS}/R7.md": plan("R7", ("-", "open"))})


def on_main(repo, rel):
    return git(repo, "show", f"main:{rel}")


def rows(repo):
    return {r.id: r for r in pi.read_index(on_main(repo, "progress.md"))}


def new(capsys, title="Backups", *extra, tasks=3):
    args = [a for n in range(1, tasks + 1) for a in ("--task", f"step {n} :: check {n}")]
    return run(capsys, "add", "--title", title, "--requirement", "Back it up.", *args, *extra)


def test_add_from_a_feature_branch_lands_file_and_row_on_main(repo, capsys):
    git(repo, "switch", "-q", "-c", "feat")
    code, out, err = new(capsys, "Back | up", "--needs", "R7", "--touches", "a/, b.py")
    assert code == 0, out + err
    row = rows(repo)["R8"]
    assert (row.needs, row.touches, row.tasks, row.state.kind) == (["R7"], ["a/", "b.py"], "0 of 3", "open")
    text = on_main(repo, row.path)
    assert row.path.startswith(f"{PLANS}/") and row.path.endswith("-back-up.md")
    assert text.startswith("---\ntype: plan\n") and "item: R8\n" in text and '> U1: "Back it up." (user, ' in text
    read = pi.read_plan(text)
    assert [(t.id, t.title, t.done_when) for t in read.tasks][0] == ("R8.1", "step 1", "check 1")
    assert (repo / row.path).read_text() == text.rstrip("\n") + "\n"
    assert len(parallel.parse_plan((repo / row.path).read_text())) == 3


def test_ids_count_up_and_a_free_requirement_id_is_used(repo, capsys):
    assert new(capsys, "A")[0] == 0 and new(capsys, "B")[0] == 0
    assert new(capsys, "C", "--requirement-id", "R20a")[0] == 0
    code, out, _ = new(capsys, "D", "--requirement-id", "R7")
    assert code == 0 and "R7 is taken" in out
    assert list(rows(repo)) == ["R7", "R8", "R9", "R20a", "R21"]


def test_too_many_tasks_or_bytes_writes_nothing(repo, capsys):
    head = git(repo, "rev-parse", "main")
    code, out, _ = new(capsys, "Big", tasks=16)
    assert code == 1 and "split into R8a, R8b" in out
    code, out, _ = run(capsys, "add", "--title", "Fat", "--requirement", "x" * 41000, "--task", "a :: b")
    assert code == 1 and "split into" in out
    assert git(repo, "rev-parse", "main") == head and git(repo, "status", "--porcelain", "--", PLANS) == ""


@pytest.mark.parametrize("branch", ["main", "feat"])
def test_add_plan_keeps_the_body_bytes(repo, capsys, branch):
    if branch != "main":
        git(repo, "switch", "-q", "-c", branch)
    body = RAW.replace("\n", "\r\n").encode()
    (repo / PLANS / "raw.md").write_bytes(body)  # not committed, as writing-plans leaves it
    code, out, err = run(capsys, "add", "--plan", f"{PLANS}/raw.md", "--requirement", "Restore.")
    assert code == 0, out + err
    after = (repo / PLANS / "raw.md").read_bytes()
    assert after.endswith(body) and after != body
    row = rows(repo)["R8"]
    assert (row.title, row.tasks) == ("Restore", "0 of 3")
    tasks = pi.read_plan(after.decode()).tasks
    assert [(t.title, t.done_when, t.needs) for t in tasks] == [
        ("Timer", "timer listed", []), ("Drill", "drill exits 0", ["R8.1"]), ("Docs", "its tests pass", [])]
    assert "item: R8" in on_main(repo, row.path)


def test_add_plan_needs_tasks_numbered_from_one(repo, capsys):
    write(repo, f"{PLANS}/gap.md", "# Gap\n\n### Task 2: late\n")
    code, out, _ = run(capsys, "add", "--plan", f"{PLANS}/gap.md", "--requirement", "x")
    assert code == 1 and "1..n" in out


def test_add_plan_in_standard_form_adds_one_row_only(repo, capsys):
    git(repo, "switch", "-q", "-c", "feat")
    write(repo, f"{PLANS}/old.md", plan("R3", ("-", "done 2026-12-01"), ("-", "open")).replace('> "', '> U1: "'))
    before = (repo / PLANS / "old.md").read_bytes()
    code, out, err = run(capsys, "add", "--plan", f"{PLANS}/old.md")
    assert code == 0, out + err
    assert (repo / PLANS / "old.md").read_bytes() == before
    assert rows(repo)["R3"].tasks == "1 of 2" and list(rows(repo)) == ["R7", "R3"]
    write(repo, f"{PLANS}/dup.md", plan("R7", ("-", "open")).replace('> "', '> U1: "'))
    code, out, _ = run(capsys, "add", "--plan", f"{PLANS}/dup.md")
    assert code == 1 and "taken" in out
    write(repo, f"{PLANS}/odd.md", "# Odd\n\n## Tasks\n\n| A | B |\n|---|---|\n| 1 | 2 |\n")
    assert run(capsys, "add", "--plan", f"{PLANS}/odd.md", "--requirement", "x")[0] == 1


def test_a_failed_commit_leaves_the_uncommitted_plan_as_it_was(repo, capsys):
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    write(repo, f"{PLANS}/raw.md", RAW)
    assert run(capsys, "add", "--plan", f"{PLANS}/raw.md", "--requirement", "x")[0] != 0
    assert (repo / PLANS / "raw.md").read_text() == RAW


def test_small_twice_gives_s1_and_s2(repo, capsys):
    git(repo, "switch", "-q", "-c", "feat")
    for n, title in ((1, "fix typo"), (2, "bump pin")):
        code, out, err = run(capsys, "add", "--small", f"{title} :: seen")
        assert code == 0 and f"S.{n}" in out, out + err
    text = on_main(repo, SMALL)
    assert [t.id for t in pi.read_plan(text).tasks] == ["S.1", "S.2"]
    assert "### Task 2: bump pin" in text and rows(repo)["S"].tasks == "0 of 2"
    assert git(repo, "show", f"HEAD:{SMALL}") == text.strip()  # synced into this worktree too
    assert run(capsys, "doing", "S.2")[0] == 0


@pytest.mark.parametrize("args", [[], ["--title", "x"], ["--small", "no done when"], ["--plan"], ["--what"]])
def test_add_refuses_bad_arguments(repo, capsys, args):
    head = git(repo, "rev-parse", "main")
    assert run(capsys, "add", *args)[0] != 0
    assert git(repo, "rev-parse", "main") == head


def test_a_near_duplicate_title_is_refused_until_new(repo, capsys):
    assert new(capsys, "Restore drill for backups")[0] == 0
    head = git(repo, "rev-parse", "main")
    code, out, _ = new(capsys, "Backups restore plan")
    assert code == 1 and "similar: R8 Restore drill for backups (" in out and f"{PLANS}/" in out
    assert "add it there, or repeat with --new" in out
    assert git(repo, "rev-parse", "main") == head and git(repo, "status", "--porcelain") == ""
    write(repo, f"{PLANS}/raw.md", RAW.replace("# Restore", "# Backups restore"))
    code, out, _ = run(capsys, "add", "--plan", f"{PLANS}/raw.md", "--requirement", "x")
    assert code == 1 and "similar: R8 " in out and git(repo, "rev-parse", "main") == head
    code, out, err = new(capsys, "Backups restore plan", "--new")
    assert code == 0 and list(rows(repo)) == ["R7", "R8", "R9"], out + err


def test_a_finished_plan_is_shown_as_similar(repo, capsys):
    done = "docs/progress-done.md"
    write(repo, done, "# Finished plans\n\n| ID | Plan | Date | Merge | Live check |\n|---|---|---|---|---|\n"
                      "| R3 | [Offsite backup rotation](x.md) | 2026-01-01 | abc | ok |\n")
    git(repo, "add", done)
    git(repo, "commit", "-qm", "progress: done page")
    code, out, _ = new(capsys, "Backup rotation")
    assert code == 1 and "similar: R3 Offsite backup rotation (finished)" in out


def test_a_part_passes_and_an_unrelated_title_adds(repo, capsys):
    assert new(capsys, "Restore drill for backups", "--requirement-id", "R20a")[0] == 0
    code, out, err = new(capsys, "Restore drill for backups, second half", "--requirement-id", "R20b")
    assert code == 0, out + err
    code, out, err = new(capsys, "Restore the printer queue")  # one shared word only
    assert code == 0 and "similar" not in out, out + err


# ---------------------------------------------------------------- order and move

APPROVALS = ["## Pre-approvals", "", "| ID | Class | Action | Task | Cost | Note |", "|---|---|---|---|---|---|",
             "| A1 | outward | post it | 2 | low | |", "| A2 | spend | buy it | 3 | $5 | approved: yes |", ""]


def big(tasks):
    """tasks: (needs, state, depends)"""
    proof = {True: "abc1234; ran", False: ""}
    table = [f"| R7.{n} | task{n} | check{n} | {needs} | {state} | {proof[state.startswith('done')]} |"
             for n, (needs, state, _) in enumerate(tasks, 1)]
    sections = [line for n, (_, _, depends) in enumerate(tasks, 1)
                for line in (f"### Task {n}: name{n}", "", f"Depends: {depends}", "", f"steps of task {n}", "",
                             "```", f"### Task {n}: fenced", "```", "")]
    return "\n".join([
        "---", "type: plan", "date: 2026-12-20", "item: R7", "status: open", "---", "# Seven Implementation Plan", "",
        "## Requirement", "", '> "R7 works." (user, 2026-12-20)', "", "## Tasks", "",
        "| ID | Task | Done when | Needs | State | Proof |", "|---|---|---|---|---|---|", *table, "",
        "## Global Constraints", "", "only seven rules", "", *APPROVALS, *sections])


FOUR = [("-", "done 2026-12-01", "none"), ("-", "open", "none"),
        ("R7.1, R7.2", "open", "Task 1, Task 2 (the API)"), ("R7.3", "waiting you", "Task 3")]


def seven(repo, tasks, newline="\n"):
    index = on_main(repo, "progress.md").rstrip("\n")
    index += f"\n| R8 | [Eight]({PLANS}/R8.md) | R7 | b/ | open | | |\n"
    (repo / "progress.md").write_text(index, encoding="utf-8")
    write(repo, f"{PLANS}/R8.md", plan("R8", ("-", "open")))
    (repo / PLANS / "R7.md").write_bytes(big(tasks).replace("\n", newline).encode())
    git(repo, "add", "progress.md", PLANS)
    git(repo, "commit", "-qm", "seven")


def move(capsys, tasks, title="Later half"):
    return run(capsys, "add", "--from", "R7", "--tasks", tasks, "--title", title)


def text_of(repo, rel):
    return (repo / rel).read_bytes().decode()


def checked(capsys):
    code, out, err = run(capsys, "check")
    assert code == 0, out + err


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_move_takes_tasks_with_their_text_state_and_proof(repo, capsys, newline):
    seven(repo, FOUR, newline)
    before = big(FOUR)
    code, out, err = move(capsys, "3,4")
    assert code == 0, out + err
    now = rows(repo)
    new = now["R7b"]
    assert (new.needs, new.touches, new.tasks, new.state.kind, now["R7"].tasks) == (
        ["R7"], ["src/"], "0 of 2", "open", "1 of 2")
    assert now["R8"].needs == ["R7", "R7b"] and now["R7"].needs == []
    old, moved = text_of(repo, f"{PLANS}/R7.md"), text_of(repo, new.path)
    if newline == "\r\n":
        assert old.count("\n") == old.count("\r\n") and moved.count("\n") == moved.count("\r\n")
    old, moved = old.replace("\r\n", "\n"), moved.replace("\r\n", "\n")
    for n in (1, 2, 3, 4):
        assert (old + moved).count(f"steps of task {n}\n") == 1
    assert old.partition("### Task 1:")[2].rstrip() == before.partition("### Task 1:")[2].partition(
        "### Task 3: name3")[0].rstrip()
    assert [(t.id, t.title, t.done_when, t.needs, pi.format_state(t.state)) for t in pi.read_plan(moved).tasks] == [
        ("R7b.1", "task3", "check3", [], "open"), ("R7b.2", "task4", "check4", ["R7b.1"], "waiting you")]
    assert [t.id for t in pi.read_plan(old).tasks] == ["R7.1", "R7.2"]
    assert "| R7.1 | task1 | check1 | - | done 2026-12-01 | abc1234; ran |" in old
    assert "### Task 1: name3\n\nDepends: R7.1, R7.2 (the API)\n" in moved
    assert "### Task 2: name4\n\nDepends: Task 1\n" in moved and "### Task 3: fenced" in moved
    assert "only seven rules" in moved and "item: R7b\n" in moved and "# Later half Implementation Plan\n" in moved
    assert "| A2 | spend | buy it | 1 | $5 | approved: yes |" in moved and "| A2 |" not in old
    assert "| A1 | outward | post it | 2 | low | |" in old and "| A1 |" not in moved
    checked(capsys)


def test_move_keeps_the_marks_and_sends_each_core_line_with_its_task(repo, capsys):
    seven(repo, [("-", "open", "none")] * 3)
    said = '> U1: "R7 works." (user, 2026-12-20)\n> P1: "Also buy it." (Claude, 2026-12-20)'
    kept = "\n".join(["## Scope check", "", "Read 2026-12-20 against the U lines: 3 core.", "",
                      *(f"- R7.{n} core (U1): task{n}" for n in (1, 2, 3)), "", ""])
    path = repo / PLANS / "R7.md"
    path.write_text(path.read_text().replace('> "R7 works." (user, 2026-12-20)', said)
                    .replace("## Global Constraints", kept + "## Global Constraints"))
    git(repo, "commit", "-qam", "scoped")
    code, out, err = move(capsys, "2")
    assert code == 0, out + err
    old, moved = text_of(repo, f"{PLANS}/R7.md"), text_of(repo, rows(repo)["R7b"].path)
    assert said in old and said in moved
    assert "- R7b.1 core (U1): task2\n" in moved and "- R7." not in moved
    assert "- R7.1 core (U1): task1\n- R7.3 core (U1): task3\n" in old and "task2" not in old


def test_move_of_a_needed_task_holds_the_old_plan(repo, capsys):
    seven(repo, [("-", "open", "none"), ("-", "open", "none"), ("R7.2", "open", "Task 2")])
    code, out, err = move(capsys, "2")
    assert code == 0, out + err
    now = rows(repo)
    assert now["R7"].needs == ["R7b"] and now["R7b"].needs == []
    old = text_of(repo, f"{PLANS}/R7.md")
    assert [(t.id, t.needs) for t in pi.read_plan(old).tasks] == [("R7.1", []), ("R7.3", [])]
    assert "Depends: R7b.1\n" in old
    checked(capsys)


@pytest.mark.parametrize("tasks, said", [
    ("1", "R7.1 is done"), ("9", "no task R7.9"), ("x", "--tasks"), ("2,3,4", "leaves no task"),
    ("3", "need each other")])
def test_move_refuses_and_writes_nothing(repo, capsys, tasks, said):
    seven(repo, FOUR if tasks != "2,3,4" else [("-", "open", "none")] * 4)
    if tasks == "2,3,4":
        tasks = "1,2,3,4"
    head = git(repo, "rev-parse", "main")
    code, out, err = move(capsys, tasks)
    assert code != 0 and said in out + err, out + err
    assert git(repo, "rev-parse", "main") == head and git(repo, "status", "--porcelain") == ""


def tick(tree, number, message):
    path = tree / PLANS / "R7.md"
    before = path.read_text()
    after = before.replace(f"| R7.{number} | task{number} | check{number} | - | open |  |",
                           f"| R7.{number} | task{number} | check{number} | - | done 2026-12-02 | abc1234; ran |")
    assert after != before
    path.write_text(after)
    git(tree, "commit", "-qam", message)


@pytest.mark.parametrize("built, said", [(2, "R7.2 is done"), (1, "another version")])
@pytest.mark.parametrize("where", ["here", "another worktree", "a branch"])
def test_move_refuses_when_a_copy_of_the_plan_disagrees(repo, capsys, tmp_path, where, built, said):
    seven(repo, [("-", "open", "none")] * 3)
    tree = tmp_path / "run"
    if where == "here":
        tree = repo
        git(repo, "switch", "-q", "-c", "plan/R7-seven")
    else:
        git(repo, "worktree", "add", "-q", "-b", "plan/R7-seven", str(tree))
    tick(tree, built, "built")
    if where == "a branch":
        git(repo, "worktree", "remove", str(tree))
    head = git(repo, "rev-parse", "main")
    code, out, err = move(capsys, "2")
    assert code != 0 and said in out + err, out + err
    assert git(repo, "rev-parse", "main") == head


def test_move_takes_a_copy_that_is_only_behind(repo, capsys, tmp_path):
    seven(repo, [("-", "open", "none")] * 3)
    git(repo, "worktree", "add", "-q", "-b", "plan/R7-seven", str(tmp_path / "run"))
    tick(repo, 1, "landed task 1")
    code, out, err = move(capsys, "2")
    assert code == 0, out + err


def test_order_moves_one_row_and_nothing_else(repo, capsys):
    seven(repo, FOUR)
    assert new(capsys, "Backups")[0] == 0
    before = on_main(repo, "progress.md")
    code, out, err = run(capsys, "order", "R9", "--before", "R7")
    assert code == 0, out + err
    after = on_main(repo, "progress.md")
    assert list(rows(repo)) == ["R9", "R7", "R8"] and sorted(after.split("\n")) == sorted(before.split("\n"))
    checked(capsys)
    head = git(repo, "rev-parse", "main")
    assert run(capsys, "order", "R7", "--before", "R99")[0] == 1
    assert run(capsys, "order", "R7")[0] != 0 and git(repo, "rev-parse", "main") == head


# ---------------------------------------------------------------- fill: what a ready plan lacks

def sections(*titles, check="`true` exits 0"):
    return "\n".join(f"### Task {n}: {title}\n\nsteps\n\nCheck: {check}\n" for n, title in enumerate(titles, 1))


def fill(capsys, repo, text, *extra, ident="R7", touches="a/, use/chrome"):
    path = repo.parent / "sections.md"
    path.write_text(text, encoding="utf-8")
    return run(capsys, "fill", ident, "--touches", touches, "--sections", str(path), *extra)


def test_fill_commits_the_sections_and_touches_and_leaves_the_table(repo, capsys):
    git(repo, "switch", "-q", "-c", "feat")
    before = on_main(repo, f"{PLANS}/R7.md")
    code, out, err = fill(capsys, repo, sections("task1"))
    assert code == 0, out + err
    after = on_main(repo, f"{PLANS}/R7.md")
    assert "Check: `true` exits 0" in after and "steps of task 1" not in after and "only R7 rules" in after
    assert after.count("### Task 1") == 1
    assert [(t.id, t.title, t.done_when, t.needs, t.state) for t in pi.read_plan(after).tasks] == \
        [(t.id, t.title, t.done_when, t.needs, t.state) for t in pi.read_plan(before).tasks]
    assert rows(repo)["R7"].touches == ["a/", "use/chrome"]
    assert git(repo, "status", "--porcelain", "--", PLANS, "progress.md") == ""


def test_fill_replaces_each_section_where_it_stands(repo, capsys):
    text = (repo / f"{PLANS}/R7.md").read_text() + "\n## Phase two\n\nkept words\n\n### Task 9: stray\n"
    write(repo, f"{PLANS}/R7.md", text)
    git(repo, "commit", "-qam", "phases")
    assert fill(capsys, repo, sections("task1"))[0] == 0
    after = on_main(repo, f"{PLANS}/R7.md")
    assert after.index("Check: `true`") < after.index("## Phase two") < after.index("kept words")
    assert "### Task 9: stray" in after and "name1" not in after


def test_fill_pushes_when_asked(repo, capsys, tmp_path):
    git(tmp_path, "clone", "-q", "--bare", str(repo), str(tmp_path / "origin.git"))
    git(repo, "remote", "add", "origin", str(tmp_path / "origin.git"))
    git(repo, "fetch", "-q", "origin")
    code, out, err = fill(capsys, repo, sections("task1"), "--push")
    assert code == 0, out + err
    assert git(tmp_path / "origin.git", "rev-parse", "main") == git(repo, "rev-parse", "main")


@pytest.mark.parametrize("text, said", [
    (sections("name1"), "title"),
    (sections("task1", "task2"), "2 sections"),
    ("", "0 sections"),
    (sections("task1") + "\n## Notes\n\nlost words\n", "outside"),
])
def test_fill_refuses_sections_that_differ_from_the_table(repo, capsys, text, said):
    head = git(repo, "rev-parse", "main")
    code, out, err = fill(capsys, repo, text)
    assert code == 1 and said in out + err, out + err
    assert git(repo, "rev-parse", "main") == head


@pytest.mark.parametrize("held", ["R7", "R7.1"])
def test_fill_refuses_a_claimed_plan(repo, capsys, held):
    assert progress_claims.claim_for({"state_dir": repo / ".scratch" / "orchkit"}, repo, held, os.getpid(),
                                     paths.start_ticks(os.getpid()), "someone-else")
    head = git(repo, "rev-parse", "main")
    code, out, err = fill(capsys, repo, sections("task1"))
    assert code == 1 and "BUSY" in out + err, out + err
    assert git(repo, "rev-parse", "main") == head


@pytest.mark.parametrize("args", [["R7", "--touches", "a/"], ["R7", "--sections", "x"], ["--touches", "a/"],
                                  ["R7", "--touches", "-", "--sections", "x"]])
def test_fill_usage(repo, capsys, args):
    assert run(capsys, "fill", *args)[0] == 64


def test_next_plan_marks_a_plan_that_is_not_ready(repo, capsys):
    code, out, err = run(capsys, "next", "--plan")
    assert code == 0 and "not ready: Check line for R7.1" in out, out + err
    assert json.loads(run(capsys, "next", "--plan", "--json")[1])[0]["not_ready"] == "Check line for R7.1"
    assert fill(capsys, repo, sections("task1"))[0] == 0
    code, out, _ = run(capsys, "next", "--plan")
    assert code == 0 and "R7" in out and "not ready" not in out
    assert "not_ready" not in json.loads(run(capsys, "next", "--plan", "--json")[1])[0]


def test_next_plan_offers_nothing_from_a_parked_page(repo, capsys):
    page = (repo / "progress.md").read_text().replace("# Progress\n", "# Progress\n\n**Parked until January**\n")
    write(repo, "progress.md", page)
    git(repo, "commit", "-qam", "park")
    code, out, _ = run(capsys, "next", "--plan")
    assert code == 1 and out == "**Parked until January**\n"
    code, out, err = run(capsys, "next", "--plan", "--json")
    assert code == 1 and json.loads(out) == [] and "**Parked until January**" in err
    assert run(capsys, "next", "R7")[0] == 0  # a session opened by hand goes on


@pytest.mark.parametrize("extra", ["\n## Fix round\n\n### Task 1 follow-up: findings\n\nkeep these notes\n",
                                   "\n## Task 1 results\n\n### Task 1: task1\n\nkeep these notes\n"])
def test_fill_refuses_a_task_number_with_two_sections(repo, capsys, extra):
    write(repo, f"{PLANS}/R7.md", (repo / f"{PLANS}/R7.md").read_text() + extra)
    git(repo, "commit", "-qam", "notes")
    head = git(repo, "rev-parse", "main")
    code, out, err = fill(capsys, repo, sections("task1"))
    assert code == 1 and "two sections for task 1" in out + err, out + err
    assert git(repo, "rev-parse", "main") == head


@pytest.mark.parametrize("line", ["Depends: -", "Consumes: Task 4's page", "**Approvals:** none"])
def test_fill_refuses_to_drop_what_a_section_declares(repo, capsys, line):
    text = (repo / f"{PLANS}/R7.md").read_text().replace("steps of task 1", f"{line}\n\nsteps of task 1")
    write(repo, f"{PLANS}/R7.md", text)
    git(repo, "commit", "-qam", "declared")
    head = git(repo, "rev-parse", "main")
    code, out, err = fill(capsys, repo, sections("task1"))
    assert code == 1 and line in out + err, out + err
    assert git(repo, "rev-parse", "main") == head
    assert fill(capsys, repo, sections("task1") + f"\n{line}\n")[0] == 0


def test_fill_refuses_an_unclosed_fence(repo, capsys):
    head = git(repo, "rev-parse", "main")
    code, out, err = fill(capsys, repo, sections("task1") + "\n```\ncode\n")
    assert code == 1 and "fence" in out + err, out + err
    assert git(repo, "rev-parse", "main") == head
