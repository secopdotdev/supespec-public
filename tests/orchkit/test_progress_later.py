"""Core before Later: a task whose name ends `(Later)` does not start while its plan has an unfinished Core task."""
import subprocess
from pathlib import Path

import pytest

from orchkit import foreman, progress_add, progress_claims, progress_index as pi, progress_overview

from test_progress_read import PLANS, basic, git, plan, run, write

R7 = f"{PLANS}/R7.md"
S = f"{PLANS}/S.md"
WHY = ("--reason", "approval", "--tried", "asked the API")


def set_state(repo, ident, state):
    """Task `ident` of S in `state`, committed."""
    text = (repo / S).read_text()
    task = next(t for t in pi.read_plan(text).tasks if t.id == ident)
    write(repo, S, pi.set_cells(text, task.line, {"State": state}))
    if git(repo, "status", "--porcelain", "--", S):
        git(repo, "commit", "-qm", "state", "--", S)


def later(text, *numbers):
    """`text` with each Task n of the table marked Later."""
    for n in numbers:
        assert f"| task{n} |" in text
        text = text.replace(f"| task{n} |", f"| task{n} (Later) |")
    return text


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """R7: a Later task first, then two Core ones, the second needing the first. S: one Later, one Core."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    for key, value in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                       ("GIT_COMMITTER_NAME", "T"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "me")
    monkeypatch.delenv("CLAUDE_PID", raising=False)
    files = {R7: later(plan("R7", ("-", "open"), ("-", "open"), ("R7.2", "open")), 1),
             S: later(plan("S", ("-", "open"), ("-", "open")), 1)}
    return basic(tmp_path, monkeypatch, [("R7", "-", "open"), ("S", "-", "open")], files)


def done(repo, capsys, ident):
    proof = f"{git(repo, 'rev-parse', '--short=10', 'HEAD')}; t exit=0"
    code, out, err = run(capsys, "done", ident, "--proof", proof)
    assert code == 0, out + err


def rows(repo):
    return {r.id: r for r in pi.read_index(git(repo, "show", "main:progress.md"))}


def offered(capsys, plan_id="R7"):
    return run(capsys, "next", plan_id)[1].split()[0]


@pytest.mark.parametrize("title,marked", [("x (Later)", True), ("x (Later) ", True), ("x", False),
                                          ("x (Later) cleanup", False), ("Later: x", False), ("x (later)", True),
                                          ("x [Later]", False), ("x (Later).", False)])
def test_later_is_the_end_of_the_task_cell_and_all_else_is_core(title, marked):
    assert pi.later(pi.Task("R1.1", title, "d", [], pi.State("open"), "", 1)) is marked


def test_next_offers_every_core_task_before_a_later_one(repo, capsys):
    for ident in ("R7.2", "R7.3", "R7.1"):
        assert offered(capsys) == ident
        done(repo, capsys, ident)


def test_next_offers_no_later_task_while_a_core_task_waits_on_the_user(repo, capsys):
    assert run(capsys, "wait", "R7.2", "--question", "Q?", "--pick", "p", *WHY)[0] == 0
    code, out, _ = run(capsys, "next", "R7")
    assert code == 1 and "nothing open in R7" in out and "Core R7.2, R7.3" in out


def test_the_row_waits_when_only_later_tasks_could_move(repo, capsys):
    assert run(capsys, "wait", "R7.2", "--question", "Q?", "--pick", "p", *WHY)[0] == 0  # R7.3 needs it, R7.1 is Later
    assert rows(repo)["R7"].state.kind == "waiting"
    assert "R7" not in run(capsys, "next", "--plan")[1]
    done(repo, capsys, "R7.2")
    assert rows(repo)["R7"].state.kind == "open" and offered(capsys) == "R7.3"


@pytest.mark.parametrize("state", ["open", "waiting you", "waiting R7"])
def test_doing_refuses_a_later_task_and_names_the_open_core_tasks(repo, capsys, state):
    set_state(repo, "S.2", state)
    code, out, _ = run(capsys, "doing", "S.1")
    assert code == 1 and "S.1 is Later" in out and "Core tasks S.2" in out, out
    assert "S.1" not in run(capsys, "claims")[1]


@pytest.mark.parametrize("state", ["done 2026-12-02", "dropped 2026-12-02 no"])
def test_doing_allows_a_later_task_once_the_core_tasks_are_done_or_dropped(repo, capsys, state):
    set_state(repo, "S.2", state)
    code, out, err = run(capsys, "doing", "S.1")
    assert code == 0, out + err
    assert "S.1" in run(capsys, "claims")[1]


def test_doing_a_core_task_is_allowed_beside_an_open_later_one(repo, capsys):
    assert run(capsys, "doing", "S.2")[0] == 0


def test_doing_a_later_task_of_a_plan_names_the_open_core_tasks(repo, capsys):
    code, out, _ = run(capsys, "doing", "R7.1")
    assert code == 1 and "R7.1 is Later" in out and "R7.2, R7.3" in out, out
    assert "claim the whole plan (R7)" in run(capsys, "doing", "R7.2")[1]


def add(capsys, *names):
    args = [a for name in names for a in ("--task", f"{name} :: seen")]
    return run(capsys, "add", "--title", "Backups", "--requirement", "Back it up.", *args)


def test_add_refuses_a_new_plan_with_no_core_task(repo, capsys):
    head = git(repo, "rev-parse", "main")
    code, out, _ = add(capsys, "a (Later)", "b (Later)")
    assert code == 1 and "no Core task" in out, out
    assert git(repo, "rev-parse", "main") == head and git(repo, "status", "--porcelain", "--", PLANS) == ""
    code, out, err = add(capsys, "a", "b (Later)")
    assert code == 0, out + err


def test_add_refuses_a_writing_plans_file_with_no_core_task(repo, capsys):
    head = git(repo, "rev-parse", "main")
    write(repo, f"{PLANS}/raw.md", "# Restore Implementation Plan\n\n### Task 1: Timer (Later)\n\nsteps\n")
    code, out, _ = run(capsys, "add", "--plan", f"{PLANS}/raw.md", "--requirement", "Restore.")
    assert code == 1 and "no Core task" in out, out
    assert git(repo, "rev-parse", "main") == head


def test_add_refuses_a_plan_file_whose_table_has_no_core_task(repo, capsys):
    head = git(repo, "rev-parse", "main")
    text = later(plan("R9", ("-", "open")), 1).replace('"R9 works." (user', 'U1: "R9 works." (user')
    write(repo, f"{PLANS}/r9.md", text)
    code, out, _ = run(capsys, "add", "--plan", f"{PLANS}/r9.md")
    assert code == 1 and "no Core task" in out, out
    assert git(repo, "rev-parse", "main") == head


def test_add_refuses_to_move_only_later_tasks_into_a_new_plan(repo, capsys):
    head = git(repo, "rev-parse", "main")
    code, out, _ = run(capsys, "add", "--from", "R7", "--tasks", "1", "--title", "Extras")
    assert code == 1 and "no Core task" in out, out
    assert git(repo, "rev-parse", "main") == head


def test_add_small_refuses_a_later_task_as_the_first_of_a_new_standing_plan(repo, capsys):
    head = git(repo, "rev-parse", "main")
    write(repo, "progress.md", "\n".join(x for x in (repo / "progress.md").read_text().split("\n")
                                         if not x.startswith("| S |")))
    git(repo, "commit", "-qm", "no S", "--", "progress.md")
    head = git(repo, "rev-parse", "main")
    code, out, _ = run(capsys, "add", "--small", "shine it (Later) :: it shines")
    assert code == 1 and "no Core task" in out, out
    assert git(repo, "rev-parse", "main") == head


def test_a_later_small_task_leaves_a_waiting_standing_row_waiting(repo, capsys):
    small = f"{PLANS}/small-changes.md"
    write(repo, small, plan("S", ("-", "waiting you")))
    page = (repo / "progress.md").read_text()
    row = next(r for r in pi.read_index(page) if r.id == "S")
    page = pi.set_cells(page, row.line, {"State": "waiting you"}).replace(f"({S})", f"({small})")
    write(repo, "progress.md", page)
    git(repo, "add", small)
    git(repo, "commit", "-qm", "S waits", "--", "progress.md", small)
    assert run(capsys, "add", "--small", "shine it (Later) :: it shines")[0] == 0
    assert rows(repo)["S"].state.kind == "waiting"
    assert run(capsys, "add", "--small", "fix it :: it works")[0] == 0
    assert rows(repo)["S"].state.kind == "open"


def listed(capsys):
    return [line for line in run(capsys, "check")[1].splitlines() if line.startswith("no-core-task:")]


def test_check_lists_a_plan_with_no_core_task(repo, capsys):
    assert listed(capsys) == []  # one Core task each
    write(repo, R7, later((repo / R7).read_text(), 2, 3))
    found = listed(capsys)
    assert len(found) == 1 and found[0].startswith("no-core-task: warning:") and "R7" in found[0] and R7 in found[0]


def test_check_does_not_list_the_standing_plan(repo, capsys):
    write(repo, S, later((repo / S).read_text(), 2))
    assert listed(capsys) == []


# Every other way to start or close a task holds it back too.

def test_show_refuses_a_later_task_until_the_core_tasks_are_done(repo, capsys):
    code, out, _ = run(capsys, "show", "R7.1")
    assert code == 1 and "R7.1 is Later" in out and "R7.2, R7.3" in out and "steps of task 1" not in out, out
    assert run(capsys, "show", "R7.2")[0] == 0 and run(capsys, "show", "S.2")[0] == 0
    assert run(capsys, "show", "S.1")[0] == 1
    done(repo, capsys, "R7.2")
    done(repo, capsys, "R7.3")
    assert run(capsys, "show", "R7.1")[0] == 0


@pytest.mark.parametrize("ident,rel", [("R7.1", R7), ("S.1", S)])
def test_done_refuses_a_later_task_and_writes_nothing(repo, capsys, ident, rel):
    before, head = (repo / rel).read_text(), git(repo, "rev-parse", "main")
    proof = f"{git(repo, 'rev-parse', '--short=10', 'HEAD')}; t exit=0"
    code, out, _ = run(capsys, "done", ident, "--proof", proof)
    assert code == 1 and f"{ident} is Later" in out, out
    assert (repo / rel).read_text() == before and git(repo, "rev-parse", "main") == head


def test_doing_and_show_of_a_plan_name_its_held_tasks_and_next(repo, capsys):
    for verb in ("doing", "show"):
        code, out, _ = run(capsys, verb, "R7")
        assert code == 0 and "held until the Core tasks R7.2, R7.3" in out and "R7.1" in out.split("held until")[1], out
        assert "orchkit progress next R7" in out
    done(repo, capsys, "R7.2")
    done(repo, capsys, "R7.3")
    assert "held until" not in run(capsys, "show", "R7")[1]


@pytest.mark.parametrize("document", ["templates/plan-job.md", "../skills/flow/bridge.md"])
def test_the_build_texts_name_next(document):
    text = (Path(progress_add.__file__).parent / document).read_text()
    assert "orchkit progress next <plan ID>" in text


@pytest.mark.parametrize("left_by", ["this session", "a dead session"])
def test_a_claimed_later_task_stays_workable_when_a_core_task_is_added(repo, capsys, left_by):
    set_state(repo, "S.2", "done 2026-12-02")
    if left_by == "this session":
        assert run(capsys, "doing", "S.1")[0] == 0
    else:
        ended = subprocess.Popen(["true"])
        ended.wait()
        ctx = {"state_dir": repo / ".scratch" / "orchkit"}
        assert progress_claims.claim_for(ctx, repo, "S.1", ended.pid, 0, "gone")
    set_state(repo, "S.2", "open")
    assert run(capsys, "show", "S.1")[0] == 0
    code, out, err = run(capsys, "doing", "S.1")
    assert code == 0, out + err
    done(repo, capsys, "S.1")


def test_a_released_later_task_is_held_again(repo, capsys):
    set_state(repo, "S.2", "done 2026-12-02")
    assert run(capsys, "doing", "S.1")[0] == 0
    assert run(capsys, "doing", "--release", "S.1")[0] == 0
    set_state(repo, "S.2", "open")
    assert run(capsys, "doing", "S.1")[0] == 1


# A Later task that a Core task needs or waits on may start: else neither ever can.

def test_a_later_task_that_a_core_task_needs_is_offered(repo, capsys):
    write(repo, R7, later(plan("R7", ("-", "open"), ("R7.1", "open"), ("-", "open")), 1, 3))
    assert offered(capsys) == "R7.1"
    done(repo, capsys, "R7.1")
    assert offered(capsys) == "R7.2"


def test_only_what_the_core_tasks_need_is_let_through():
    tasks = pi.read_plan(later(plan("R7", ("-", "open"), ("R7.1", "open"), ("R7.2", "open"), ("-", "open")),
                               1, 2, 4)).tasks
    assert pi.held_back(tasks) == {"R7.4"}


def test_a_core_task_waiting_on_a_later_one_lets_it_start(repo, capsys):
    assert run(capsys, "wait", "R7.2", "--on", "R7.1")[0] == 0
    assert rows(repo)["R7"].state.kind == "open" and offered(capsys) == "R7.1"
    code, out, err = run(capsys, "show", "R7.1")
    assert code == 0, out + err


# Moving tasks out does not free the Later tasks left behind.

@pytest.mark.parametrize("states", [("open", "open", "open"), ("open", "done 2026-12-02", "open")])
def test_add_refuses_a_move_that_would_free_a_later_task(repo, capsys, states):
    text = later(plan("R7", *(("-", state) for state in states)), 1)
    write(repo, R7, text.replace("done 2026-12-02 | |", "done 2026-12-02 | abc1234; ran |"))
    git(repo, "commit", "-qm", "r7", "--", R7)
    head = git(repo, "rev-parse", "main")
    numbers = ",".join(str(n) for n, state in enumerate(states, 1) if n > 1 and state == "open")
    code, out, _ = run(capsys, "add", "--from", "R7", "--tasks", numbers, "--title", "Core elsewhere")
    assert code == 1 and "R7.1" in out and "Core" in out, out
    assert git(repo, "rev-parse", "main") == head


def test_add_moves_a_core_task_while_another_stays_with_the_later_one(repo, capsys):
    write(repo, R7, later(plan("R7", ("-", "open"), ("-", "open"), ("-", "open")), 1))
    git(repo, "commit", "-qm", "r7", "--", R7)
    code, out, err = run(capsys, "add", "--from", "R7", "--tasks", "3", "--title", "Core elsewhere")
    assert code == 0, out + err


# The same rule where a row's state is worked out, and where the foreman picks.

def _core_waits():
    """A Core task that waits on the user beside an open Later one."""
    return pi.read_plan(later(plan("R7", ("-", "waiting you"), ("-", "open")), 2))


def test_split_gives_a_plan_whose_core_waits_the_state_waiting():
    row = pi.Row("R7", "Seven", "r7.md", [], [], pi.State("open"), "", "", 1)  # split derives the State from the tasks
    assert progress_overview._derived(row, _core_waits(), set()) == pi.State("waiting", "you", new=True)


def test_add_gives_a_plan_whose_core_waits_the_state_waiting():
    assert progress_add._row_state(_core_waits().tasks, set()) == "waiting you"


def test_the_foreman_counts_a_plan_whose_core_waits_as_waiting():
    for resumed in (False, True):
        assert foreman._nothing_to_start(_core_waits(), set(), resumed)
    assert foreman._on_you(_core_waits(), set())


def test_check_warns_of_a_later_mark_that_does_not_count(repo, capsys):
    def near():
        return [line for line in run(capsys, "check")[1].splitlines() if line.startswith("later-mark:")]

    assert near() == []
    for mark in ("(Later).", "[Later]", "(later) "):
        write(repo, R7, plan("R7", ("-", "open"), ("-", "open")).replace("| task2 |", f"| task2 {mark}x |"))
        found = near()
        assert len(found) == 1 and found[0].startswith("later-mark: warning:") and "R7.2" in found[0], (mark, found)


def test_check_gives_no_core_warning_to_a_plan_with_no_task(repo, capsys):
    write(repo, R7, plan("R7"))
    assert listed(capsys) == []


def test_a_dropped_tasks_needs_free_no_later_task():
    text = later(plan("R7", ("-", "open"), ("R7.1", "dropped 2026-12-24 not needed"), ("R7.2", "open"), ("-", "open")), 1)
    assert pi.held_back(pi.read_plan(text).tasks) == {"R7.1"}


# `next --plan` offers a plan only when one of its tasks can start.

def offered_plans(capsys):
    return [line.split()[0] for line in run(capsys, "next", "--plan", "--limit", "0")[1].splitlines()
            if line.startswith(("R", "S"))]


@pytest.mark.parametrize("tasks,marked,listed_too", [
    ([("-", "done 2026-12-01"), ("-", "open")], (2,), False),  # only a Later task is left
    ([("-", "open"), ("-", "open")], (1, 2), False),  # nothing but Later tasks
    ([("-", "done 2026-12-01"), ("-", "open"), ("-", "open")], (3,), True),  # half done, a Core task open
    ([("R7.2", "open"), ("-", "open")], (2,), True),  # the Later task a Core task needs can start
    ([("-", "waiting you"), ("-", "open")], (2,), False),  # the Later task is held by a waiting Core task
])
def test_next_plan_offers_only_a_plan_with_a_task_to_start(repo, capsys, tasks, marked, listed_too):
    write(repo, R7, later(plan("R7", *tasks), *marked))
    assert ("R7" in offered_plans(capsys)) is listed_too
