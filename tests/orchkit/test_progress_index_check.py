"""`orchkit progress check` on a split page: one passing repo, then one mutation per rule."""
import json

import pytest

from orchkit import progress_index as pi, progress_overview
from test_progress_land import two  # noqa: F401  (`two` is a fixture)
from test_progress_read import LEGACY, PLANS, basic, git, make_repo, plan, run, write

R1 = f"{PLANS}/R1.md"
R2 = f"{PLANS}/R2.md"
DONE = "docs/progress-done.md"
OVERVIEW = "roadmap.md"
SETTINGS = ".claude/settings.json"
HANDOFF = "docs/handoffs/2026-12-20-x.md"
ROW1 = f"| R1 | [Plan R1]({R1}) | R0 | src/ | open | 1 of 2 | |"
ROW2 = f"| R2 | [Plan R2]({R2}) | R1 | src/ | open | 0 of 1 | |"
TASK1 = "| R1.1 | task1 | check1 | - | done 2026-12-01 | abc1234; ok |"
TASK2 = "| R1.2 | task2 | check2 | R1.1 | open | |"
DONE_PAGE = ("| ID | Plan | Date | Merge | Live check |\n|---|---|---|---|---|\n"
             "| R0 | [x](superpowers/plans/R0.md) | 2026-12-01 | abc1234 | ok |\n")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    for key, value in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                       ("GIT_COMMITTER_NAME", "T"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(key, value)  # the test VM has no git identity
    page = "\n".join(["# Progress", "", "## Sequence to 100%", "", "| ID | Plan | Needs | Touches | State | Tasks | Proof |",
                      "|---|---|---|---|---|---|---|", ROW1, ROW2, ""])
    one = plan("R1", ("-", "open"), ("R1.1", "open")).replace(
        "| R1.1 | task1 | check1 | - | open | |", TASK1)
    files = {"progress.md": page, R1: one, R2: plan("R2", ("-", "open")), DONE: DONE_PAGE,
             f"{PLANS}/R0.md": plan("R0", ("-", "dropped 2026-12-01 no"))}
    files[SETTINGS] = '{"permissions": {"deny": ["Read(./roadmap.md)"]}}\n'
    path = make_repo(tmp_path / "proj", files)
    cfg = {"progress": {"page": "progress.md", "done_page": DONE, "overview": OVERVIEW}}
    progress_overview.rebuild(path, cfg)
    git(path, "add", OVERVIEW)
    git(path, "commit", "-m", "overview")
    monkeypatch.chdir(path)
    return path


def edit(repo, rel, old, new):
    target = repo / rel
    text = target.read_text(encoding="utf-8")
    assert old in text
    target.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")


def rules(out):
    """The rules hit, without the page-is-behind warnings most mutations also cause."""
    return {line.split(":")[0] for line in out.splitlines() if line} - {"stale-counts", "stale-overview"}


def test_a_good_split_repo_passes(repo, capsys):
    code, out, err = run(capsys, "check")
    assert (code, out) == (0, ""), out + err


MUTATIONS = {
    "index-columns": ("progress.md", ROW2, ROW2 + " extra |"),
    "plan-columns": (R2, "| ID | Task | Done when |", "| ID | Job | Done when |"),
    "index-size": ("progress.md", "# Progress", "# Progress\n\n" + "x" * 16384),
    "plan-size": (R2, "steps of task 1", "x" * 40960),
    "task-in-index": ("progress.md", ROW2, ROW2 + "\n| R2.1 | t | c | - | open | | |"),
    "task-in-two-plans": (R1, TASK2, TASK2 + "\n| R2.1 | t | c | - | open | |"),
    "unique-ids": (R1, TASK2, TASK2 + "\n" + TASK2),
    "tick-without-proof": (R1, "| abc1234; ok |", "| |"),
    "closed-over-open": (f"{PLANS}/R0.md", "dropped 2026-12-01 no", "open"),
    "missing-plan": ("progress.md", f"({R2})", f"({PLANS}/gone.md)"),
    "bad-need": (R1, "| R1.1 | open |", "| R2.1 | open |"),
}


@pytest.mark.parametrize("rule", MUTATIONS)
def test_one_mutation_turns_only_its_rule_red(repo, capsys, rule):
    edit(repo, *MUTATIONS[rule])
    code, out, err = run(capsys, "check")
    assert code == 1 and rules(out) == {rule}, out + err
    assert "orchkit progress" in out


def test_too_many_tasks_is_plan_size(repo, capsys):
    (repo / R2).write_text(plan("R2", *[("-", "open")] * 16), encoding="utf-8")
    code, out, _ = run(capsys, "check")
    assert code == 1 and rules(out) == {"plan-size"} and "16 tasks" in out


def test_done_row_with_an_open_task_is_closed_over_open(repo, capsys):
    edit(repo, "progress.md", ROW2, ROW2.replace("open | 0 of 1 | |", "done 2026-12-01 | 0 of 1 | abc1234; ok |"))
    code, out, _ = run(capsys, "check")
    assert code == 1 and "closed-over-open" in rules(out)


def test_out_of_order_warns_unless_the_earlier_row_is_claimed(repo, capsys):
    edit(repo, "progress.md", ROW2, ROW2.replace("open | 0 of 1 | |", "done 2026-12-01 | 0 of 1 | abc1234; ok |"))
    edit(repo, R2, "| open | |", "| done 2026-12-01 | abc1234; ok |")
    code, out, err = run(capsys, "check")
    assert code == 0 and rules(out) == {"out-of-order"} and "R1" in out, out + err
    assert run(capsys, "doing", "R1")[0] == 0
    code, out, _ = run(capsys, "check")
    assert code == 0 and rules(out) == set()


def test_a_long_legacy_page_keeps_the_old_checks(tmp_path, monkeypatch, capsys):
    rows = "".join(f"| item {n} | check | open |\n" for n in range(300))
    text = LEGACY.read_text(encoding="utf-8").replace("|---|---|---|\n", "|---|---|---|\n" + rows, 1)
    basic(tmp_path, monkeypatch, [])
    (tmp_path / "proj" / "progress.md").write_text(text, encoding="utf-8")
    _code, out, _ = run(capsys, "check")
    assert not rules(out) & (set(MUTATIONS) | {"out-of-order"})


def test_refresh_before_the_first_commit_says_the_page_is_not_committed(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    path = make_repo(tmp_path / "proj", {"a.txt": "a\n"})
    monkeypatch.chdir(path)
    assert run(capsys, "init")[0] == 0
    code, out, _ = run(capsys, "refresh")
    assert code == 1 and "not committed" in out and "not split" not in out
    assert git(path, "rev-list", "--count", "HEAD") == "1"


def branch(repo):
    git(repo, "checkout", "-q", "-b", "work")


def save(repo, message="work"):
    git(repo, "add", "-u")
    git(repo, "commit", "-q", "-m", message)


def tick(repo, rel, ident):
    edit(repo, rel, f"| {ident} | task{ident[-1]} | check{ident[-1]} | {'R1.1' if ident == 'R1.2' else '-'} | open |",
         f"| {ident} | task{ident[-1]} | check{ident[-1]} | {'R1.1' if ident == 'R1.2' else '-'} | done 2026-12-02 |")
    edit(repo, rel, "done 2026-12-02 | |", "done 2026-12-02 | abc1234; ok |")


def branch_edits(out):
    return [line for line in out.splitlines() if line.startswith("branch-edit:")]


@pytest.mark.parametrize("committed", [False, True])
@pytest.mark.parametrize("rel", ["progress.md", DONE, OVERVIEW])
def test_a_branch_may_not_edit_a_shared_page(repo, capsys, rel, committed):
    branch(repo)
    write(repo, rel, (repo / rel).read_text(encoding="utf-8") + "\nmore\n")
    if committed:
        save(repo)
    code, out, err = run(capsys, "check")
    assert code == 1 and rel in branch_edits(out)[0], out + err
    assert "orchkit progress add|wait|land" in branch_edits(out)[0]


def test_an_edit_committed_then_undone_in_the_tree_still_fails(repo, capsys):
    branch(repo)
    before = (repo / "progress.md").read_text(encoding="utf-8")
    write(repo, "progress.md", before + "\nmore\n")
    save(repo)
    write(repo, "progress.md", before)
    code, out, _ = run(capsys, "check")
    assert code == 1 and branch_edits(out)


def test_a_branch_that_drops_the_split_layout_fails(repo, capsys):
    branch(repo)
    write(repo, "progress.md", LEGACY.read_text(encoding="utf-8"))
    code, out, _ = run(capsys, "check")
    assert code == 1 and branch_edits(out), out


def test_a_branch_ticks_its_own_plan(repo, capsys):
    branch(repo)
    tick(repo, R1, "R1.2")
    save(repo)
    code, out, err = run(capsys, "check")
    assert (code, out) == (0, ""), out + err


def test_the_claim_names_the_own_plan(repo, capsys):
    branch(repo)
    assert run(capsys, "doing", "R1")[0] == 0
    tick(repo, R2, "R2.1")
    code, out, _ = run(capsys, "check")
    assert code == 1 and R2 in branch_edits(out)[0] and "R2" in branch_edits(out)[0]


def test_two_plans_without_a_claim_or_state_fail(repo, capsys):
    branch(repo)
    tick(repo, R1, "R1.2")
    tick(repo, R2, "R2.1")
    code, out, _ = run(capsys, "check")
    assert code == 1 and len(branch_edits(out)) == 2


def test_state_md_names_the_own_plan(repo, capsys):
    branch(repo)
    write(repo, ".superpowers/sdd/r1/STATE.md", f"# STATE {R1}\nStatus: running\n")
    write(repo, ".git/info/exclude", ".superpowers/\n")
    tick(repo, R1, "R1.2")
    tick(repo, R2, "R2.1")
    code, out, _ = run(capsys, "check")
    assert code == 1 and len(branch_edits(out)) == 1 and R2 in branch_edits(out)[0]


def test_new_plan_files_and_prose_are_not_edits_of_another_plan(repo, capsys):
    branch(repo)
    tick(repo, R1, "R1.2")
    edit(repo, R2, "steps of task 1", "better steps")
    for ident in ("R3", "R4"):
        write(repo, f"{PLANS}/{ident}.md", plan(ident, ("-", "open")).replace(f"item: {ident}", "item: R1"))
    code, out, err = run(capsys, "check")
    assert code == 0 and not branch_edits(out), out + err


def test_the_small_changes_plan_is_never_a_branch_own_plan(repo, capsys):
    small = f"{PLANS}/small-changes.md"
    write(repo, small, plan("S", ("-", "open")).replace("item: S", "item: R1"))
    git(repo, "add", small)
    git(repo, "commit", "-q", "-m", "small")
    branch(repo)
    tick(repo, small, "S.1")
    code, out, _ = run(capsys, "check")
    assert code == 1 and small in branch_edits(out)[0]


def test_stale_counts_and_overview_warn_on_main_only(repo, capsys):
    tick(repo, R1, "R1.2")
    save(repo)
    code, out, _ = run(capsys, "check")
    assert code == 0 and "stale-counts: warning:" in out and "stale-overview: warning:" in out
    assert "orchkit progress overview" in out
    branch(repo)
    assert run(capsys, "check")[:2] == (0, "")


def test_overview_readable_without_the_deny(repo, capsys):
    write(repo, SETTINGS, "{}\n")
    code, out, _ = run(capsys, "check")
    assert code == 0 and rules(out) == {"overview-readable"}


def handoff(item, status="open"):
    return f"---\ntype: handoff\ndate: 2026-12-20\nitem: {item}\nstatus: {status}\n---\nbody\n"


@pytest.mark.parametrize("item,status,code", [
    ("R99", "open", 1), ("none", "open", 1), ("R99", "done", 0), ("R1", "open", 0), ("R1.2", "open", 0),
    ("R0", "open", 0), ("none (a question)", "open", 0)])
def test_an_open_handoff_names_a_known_item(repo, capsys, item, status, code):
    write(repo, HANDOFF, handoff(item, status))
    got, out, _ = run(capsys, "check")
    assert got == code and rules(out) == ({"header-lines"} if code else set()), out


def commit(repo, message, rel="src/code.py"):
    """A commit that changes `rel`; its short sha."""
    target = repo / rel
    write(repo, rel, (target.read_text(encoding="utf-8") if target.is_file() else "") + f"{message}\n")
    git(repo, "add", rel)
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")[:10]


def test_a_merged_task_still_open_is_warned_about_and_nothing_is_ticked(repo, capsys):
    sha = commit(repo, "R1.2: restore")
    before = (repo / R1).read_bytes()
    code, out, err = run(capsys, "check")
    assert code == 0 and rules(out) == {"merged-not-ticked"}, out + err
    assert "merged-not-ticked: warning:" in out
    assert f'orchkit progress done R1.2 --proof "{sha}; <check that passed>"' in out
    assert (repo / R1).read_bytes() == before and git(repo, "status", "--porcelain", "--", R1) == ""


def test_a_waiting_task_is_warned_about_on_a_branch_too(repo, capsys):
    edit(repo, R1, TASK2, TASK2.replace("open", "waiting you"))
    save(repo, "plans: R1.2 waits")
    commit(repo, "restore (R1.2)")
    branch(repo)
    code, out, err = run(capsys, "check")
    assert code == 0 and "merged-not-ticked" in rules(out), out + err


def waits(repo, state, line):
    """R1.2 in `state`, with `line` under its task heading (none when empty)."""
    edit(repo, R1, TASK2, TASK2.replace("open", state))
    if line:
        edit(repo, R1, "### Task 2: name2\n", f"### Task 2: name2\n{line}\n")


@pytest.mark.parametrize("line", [
    "", "Waiting on you: Q? Pick: p", "Waiting on you: Q? Pick: p Reason: password.",
    "Waiting on you: Q? Pick: p Reason: password. Tried:  ", "Waiting on you: Q? Pick: p Reason: other. Tried: x",
    "Waiting on you: Q? Pick: p Tried: x"])
def test_a_wait_without_a_reason_or_tried_text_is_listed(repo, capsys, line):
    waits(repo, "waiting you", line)
    code, out, err = run(capsys, "check")
    assert code == 0 and "wait-without-reason" in rules(out), out + err
    said = next(found for found in out.splitlines() if found.startswith("wait-without-reason: warning:"))
    assert R1 in said and "R1.2" in said and "orchkit progress wait R1.2" in said and "--reason" in said


@pytest.mark.parametrize("state,line", [
    ("waiting you", "Waiting on you: Q? Pick: p Reason: sign-in. Tried: the token file"),
    ("waiting R2", ""), ("open", "")])
def test_a_wait_with_its_reason_is_not_listed(repo, capsys, state, line):
    waits(repo, state, line)
    code, out, err = run(capsys, "check")
    assert code == 0 and "wait-without-reason" not in rules(out), out + err


def test_the_branch_that_carries_the_tick_is_clean(repo, capsys):
    sha = commit(repo, "R1.2: restore")
    branch(repo)
    assert run(capsys, "doing", "R1")[0] == 0
    edit(repo, R1, TASK2, TASK2.replace("open | |", f"done 2026-12-02 | {sha}; ok |"))
    save(repo, "progress: R1.2 done")
    code, out, err = run(capsys, "check")
    assert code == 0 and not rules(out) & {"merged-not-ticked", "tick-not-merged"}, out + err


def test_a_reverted_commit_does_not_count_and_a_reapplied_one_does(repo, capsys):
    commit(repo, "R1.2: restore")
    git(repo, "revert", "--no-edit", "HEAD")
    code, out, err = run(capsys, "check")
    assert code == 0 and "merged-not-ticked" not in rules(out), out + err
    git(repo, "revert", "--no-edit", "HEAD")
    assert "merged-not-ticked" in rules(run(capsys, "check")[1])


def test_reverting_a_merge_cancels_the_commits_it_brought_in(repo, capsys):
    branch(repo)
    commit(repo, "R1.2: restore")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "Merge work", "work")
    git(repo, "revert", "--no-edit", "-m", "1", "HEAD")
    code, out, err = run(capsys, "check")
    assert code == 0 and "merged-not-ticked" not in rules(out), out + err


@pytest.mark.parametrize("message,rel", [
    ("R1.20: other task", "src/code.py"), ("XR1.2: other", "src/code.py"), ("progress: reopened R1.2", "src/code.py"),
    ("R1.2: notes", "docs/handoffs/note.txt"), ("R1.2: plan", f"{PLANS}/notes.txt"),
    ("spec: design for R1.2", "docs/superpowers/specs/x.md"), ("R1.2: spec", "specs/012-x/spec.md"),
    ("R1.2: finished", DONE), ("R1.2: overview", OVERVIEW)])
def test_these_commits_do_not_count(repo, capsys, message, rel):
    commit(repo, message, rel)
    code, out, err = run(capsys, "check")
    assert "merged-not-ticked" not in rules(out), out + err


def test_a_merge_commit_that_names_the_task_counts(repo, capsys):
    branch(repo)
    commit(repo, "unnamed")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "Merge R1.2", "work")
    code, out, err = run(capsys, "check")
    assert code == 0 and rules(out) == {"merged-not-ticked"}, out + err


def test_an_unmerged_branch_commit_is_not_reported(repo, capsys):
    branch(repo)
    commit(repo, "R1.2: restore")
    code, out, err = run(capsys, "check")
    assert (code, out) == (0, ""), out + err


@pytest.mark.parametrize("named", [False, True])
def test_a_tick_whose_code_is_unmerged_warns_unless_a_merged_commit_names_it(repo, capsys, named):
    small = f"{PLANS}/small-changes.md"
    branch(repo)
    sha = commit(repo, "unmerged")
    git(repo, "checkout", "-q", "main")
    write(repo, small, plan("S", ("-", "open")).replace("item: S", "item: R1").replace(
        "| - | open | |", f"| - | done 2026-12-02 | {sha}; ok |"))
    edit(repo, "progress.md", ROW2, ROW2 + f"\n| S | [Small]({small}) | - | - | open | 1 of 1 | |")
    git(repo, "add", small, "progress.md")
    git(repo, "commit", "-q", "-m", "plans: small")
    if named:
        commit(repo, "S.1: squashed")
    code, out, err = run(capsys, "check")
    assert code == 0 and ("tick-not-merged: warning:" in out) == (not named), out + err
    assert named or "S.1" in out


def test_a_commit_without_the_claimed_id_warns(repo, capsys):
    commit(repo, "before the branch")
    branch(repo)
    assert run(capsys, "doing", "R1")[0] == 0
    commit(repo, "named (part of R1.2)")
    commit(repo, "R1 named by plan")
    commit(repo, "progress: recount")
    commit(repo, "handoff", "docs/handoffs/note.txt")
    code, out, err = run(capsys, "check")
    assert code == 0 and "commit-without-id" not in rules(out), out + err
    sha = commit(repo, "R2.1: another plan")
    code, out, err = run(capsys, "check")
    lines = [line for line in out.splitlines() if line.startswith("commit-without-id:")]
    assert code == 0 and len(lines) == 1 and sha in lines[0], out + err


def test_a_branch_without_a_claim_may_commit_without_an_id(repo, capsys):
    branch(repo)
    commit(repo, "no id")
    assert run(capsys, "check")[:2] == (0, "")


def test_a_plan_with_front_matter_has_all_four_lines(repo, capsys):
    write(repo, f"{PLANS}/old.md", "# an old plan, no front matter\n")
    assert run(capsys, "check")[0] == 0
    edit(repo, R2, "date: 2026-12-20\n", "")
    code, out, _ = run(capsys, "check")
    assert code == 1 and rules(out) == {"header-lines"} and R2 in out and "date" in out


def claimed_branch(repo, capsys):
    branch(repo)
    assert run(capsys, "doing", "R1")[0] == 0


def not_ticked(out):
    return [line for line in out.splitlines() if line.startswith("task-not-ticked:")]


def test_a_committed_task_left_open_on_its_branch_fails(repo, capsys):
    claimed_branch(repo, capsys)
    sha = commit(repo, "R1.2: restore")
    before = (repo / R1).read_bytes()
    code, out, err = run(capsys, "check")
    assert code == 1 and len(not_ticked(out)) == 1, out + err
    said = not_ticked(out)[0]
    assert R1 in said and sha in said and "warning" not in said
    assert f'orchkit progress done R1.2 --proof "{sha}; <check that passed>"' in said
    assert "orchkit progress wait R1.2" in said and "(part of R1.2)" in said
    assert (repo / R1).read_bytes() == before


@pytest.mark.parametrize("message,rel", [
    ("restore (part of R1.2)", "src/code.py"), ("R1.20: other", "src/code.py"), ("R2.1: not claimed", "src/code.py"),
    ("progress: R1.2 noted", "src/code.py"), ("R1.2: notes", "docs/handoffs/note.txt"),
    ("R1.2: plan", f"{PLANS}/notes.txt")])
def test_these_branch_commits_need_no_tick(repo, capsys, message, rel):
    claimed_branch(repo, capsys)
    commit(repo, message, rel)
    code, out, err = run(capsys, "check")
    assert code == 0 and not not_ticked(out), out + err


@pytest.mark.parametrize("state", ["done 2026-12-02 | abc1234; ok |", "waiting R2 | |"])
def test_a_ticked_or_waiting_task_is_no_problem(repo, capsys, state):
    claimed_branch(repo, capsys)
    commit(repo, "R1.2: restore")
    edit(repo, R1, TASK2, TASK2.replace("open | |", state))
    code, out, err = run(capsys, "check")
    assert code == 0 and not not_ticked(out), out + err


def test_a_reverted_branch_commit_needs_no_tick_and_a_reapplied_one_does(repo, capsys):
    claimed_branch(repo, capsys)
    commit(repo, "R1.2: restore")
    git(repo, "revert", "--no-edit", "HEAD")
    code, out, err = run(capsys, "check")
    assert code == 0 and not not_ticked(out), out + err
    git(repo, "revert", "--no-edit", "HEAD")
    assert not_ticked(run(capsys, "check")[1])


def test_a_commit_before_the_branch_or_without_a_claim_needs_no_tick(repo, capsys):
    branch(repo)
    commit(repo, "R1.2: no claim yet")
    assert not not_ticked(run(capsys, "check")[1])
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "work")
    git(repo, "checkout", "-q", "-b", "next")
    assert run(capsys, "doing", "R1")[0] == 0
    assert not not_ticked(run(capsys, "check")[1])


def test_a_small_task_counts_and_its_done_on_main_clears_it(repo, capsys):
    small = f"{PLANS}/small-changes.md"
    write(repo, small, plan("S", ("-", "open")).replace("item: S", "item: R1"))
    edit(repo, "progress.md", ROW2, ROW2 + f"\n| S | [Small]({small}) | - | - | open | 0 of 1 | |")
    git(repo, "add", small, "progress.md")
    git(repo, "commit", "-q", "-m", "plans: small")
    claimed_branch(repo, capsys)
    sha = commit(repo, "S.1: tiny fix")
    code, out, err = run(capsys, "check")
    assert code == 1 and len(not_ticked(out)) == 1 and "S.1" in not_ticked(out)[0], out + err
    code, out, err = run(capsys, "done", "S.1", "--proof", f"{sha}; ok")
    assert code == 0, out + err
    code, out, err = run(capsys, "check")
    assert code == 0 and not not_ticked(out), out + err


# ---------------------------------------------------------------- an index row whose ID is not a known form

UNKNOWN = "| P1 | [Old](notes/old.md) |  -  |-|   whatever   |||"


def with_unknown(repo, monkeypatch, above):
    monkeypatch.setattr(pi, "_warned", set(), raising=False)
    edit(repo, "progress.md", above, f"{UNKNOWN}\n{above}")
    git(repo, "commit", "-q", "-m", "row", "--", "progress.md")
    return (repo / "progress.md").read_text().split("\n").index(UNKNOWN) + 1


def test_check_reports_an_unknown_id_with_its_line(repo, monkeypatch, capsys):
    line = with_unknown(repo, monkeypatch, ROW2)
    code, out, err = run(capsys, "check")
    assert code != 0 and rules(out) == {"id"}, out + err
    assert f"progress.md: line {line}: not a plan ID: 'P1'" in out
    assert err.count("'P1'") == 1


def test_next_passes_an_unknown_row_and_keeps_json_clean(repo, monkeypatch, capsys):
    with_unknown(repo, monkeypatch, ROW1)
    code, out, err = run(capsys, "next", "--plan", "--json")
    assert code == 0, out + err
    got = json.loads(out)
    assert "P1" not in out and got
    assert err.count("'P1'") == 1


@pytest.mark.parametrize("args", [("show", "P1"), ("doing", "P1"), ("done", "P1.1", "--proof", "x"),
                                  ("scope", "P1"), ("order", "P1", "--before", "R2"),
                                  ("land", "P1", "--merge", "abc1234", "--proof", "ok")])
def test_a_verb_on_the_unknown_row_stops_and_says_which(repo, monkeypatch, capsys, args):
    with_unknown(repo, monkeypatch, ROW2)
    before = git(repo, "rev-parse", "main")
    code, out, err = run(capsys, *args)
    assert code != 0 and ("P1" in out + err or "one plan ID" in err), out + err  # `land` takes plan IDs only
    assert git(repo, "rev-parse", "main") == before and UNKNOWN in (repo / "progress.md").read_text()


def test_add_and_land_on_other_plans_keep_the_unknown_row(two, monkeypatch, capsys):
    with_unknown(two, monkeypatch, "| R2 |")
    code, out, err = run(capsys, "add", "--title", "Backups", "--requirement", "Back it up.", "--task", "a :: b")
    assert code == 0, out + err
    assert UNKNOWN in git(two, "show", "main:progress.md").split("\n")
    code, out, err = run(capsys, "land", "R1", "--merge", git(two, "rev-parse", "HEAD"), "--proof", "curl: 200",
                         "--done", f"R1.2={git(two, 'rev-parse', '--short=10', 'HEAD')}; t exit=0")
    assert code == 0, out + err
    lines = git(two, "show", "main:progress.md").split("\n")
    assert [line.split("|")[1].strip() for line in lines[lines.index("|---|---|---|---|---|---|---|") + 1:]
            if line] == ["P1", "R2", "R3"]
    assert UNKNOWN in lines


@pytest.mark.parametrize("first,second,said", [
    (("-", "dropped 2026-12-01 no"), ("R2.1", "open"), ["R2.2 can never start: it needs R2.1, which is dropped"]),
    (("R2.2", "open"), ("R2.1", "open"), ["R2.1 can never start: it needs R2.2, which waits on it in turn (a loop)",
                                          "R2.2 can never start: it needs R2.1, which waits on it in turn (a loop)"]),
    (("-", "done 2026-12-01"), ("-", "waiting R9"), ["R2.2 can never start: it needs R9, which no plan or task has"]),
])
def test_check_warns_of_a_task_that_can_never_start(repo, capsys, first, second, said):
    write(repo, R2, plan("R2", first, second).replace("done 2026-12-01 | |", "done 2026-12-01 | abc1234; ok |"))
    code, out, err = run(capsys, "check")
    assert [line.split(f"{R2}: ")[1].split(";")[0] for line in out.splitlines() + err.splitlines()
            if line.startswith("never-starts: warning:")] == said, out + err
    assert code == 0, out + err  # a warning, never a failure


def test_the_overview_lists_a_skipped_row_under_the_open_plans(repo, capsys):
    page = (repo / "progress.md").read_text().replace(f"{ROW1}\n{ROW2}", "| P1 | [p](x.md) | - | - | open | | |")
    write(repo, "progress.md", page)
    git(repo, "add", "progress.md")
    git(repo, "commit", "-q", "-m", "only P1")
    code, out, err = run(capsys, "overview")
    assert code == 0, out + err
    text = git(repo, "show", f"main:{OVERVIEW}")
    opened = text.split("## Stages")[1].split("## Newest landed")[0]
    assert "Row skipped, not a plan ID: P1 (line 7)" in opened and "None." not in opened
