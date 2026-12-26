"""`orchkit progress done` and `wait`: what they refuse, what they write, and on which branch."""
import subprocess
import sys

import pytest

from orchkit import progress_index as pi

from test_progress_read import PLANS, basic, git, plan, run

R7 = f"{PLANS}/R7.md"
S = f"{PLANS}/S.md"
WHY = ("--reason", "approval", "--tried", "asked the API")  # what a wait on the user must carry
SAID = "Reason: approval. Tried: asked the API"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    for key, value in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                       ("GIT_COMMITTER_NAME", "T"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "me")
    monkeypatch.delenv("CLAUDE_PID", raising=False)
    files = {R7: plan("R7", ("-", "open"), ("-", "open"), ("R7.2", "open")),
             S: plan("S", ("-", "open"), ("-", "open"))}
    return basic(tmp_path, monkeypatch, [("R7", "-", "open"), ("S", "-", "open")], files)


def sha(repo):
    return git(repo, "rev-parse", "--short=10", "HEAD")


def task(text, ident):
    return next(t for t in pi.read_plan(text).tasks if t.id == ident)


def row(text, ident):
    return next(r for r in pi.read_index(text) if r.id == ident)


@pytest.mark.parametrize("proof", [None, "", "tests passed", "SHA", "deadbeef00 tests passed"])
def test_done_refused_without_a_real_proof(repo, capsys, proof):
    args = [] if proof is None else ["--proof", sha(repo) if proof == "SHA" else proof]
    before = (repo / R7).read_bytes()
    code, _, _ = run(capsys, "done", "R7.2", *args)
    assert code != 0
    assert (repo / R7).read_bytes() == before


def test_done_refused_on_an_open_need_and_on_a_plan(repo, capsys):
    before = (repo / R7).read_bytes()
    code, out, _ = run(capsys, "done", "R7.3", "--proof", f"{sha(repo)}; t exit=0")
    assert code == 1 and "R7.2" in out
    code, out, _ = run(capsys, "done", "R7", "--proof", f"{sha(repo)}; t exit=0")
    assert code == 1 and "R7 is a plan" in out and "orchkit progress done <task ID>" in out
    assert (repo / R7).read_bytes() == before


def test_done_writes_date_and_proof_without_committing(repo, capsys):
    (repo / R7).write_bytes((repo / R7).read_bytes().replace(b"\n", b"\r\n"))
    before, head = (repo / R7).read_bytes(), sha(repo)
    proof = f"{head}; scripts/t x.py | tail: exit=0"
    code, _, _ = run(capsys, "done", "R7.2", "--proof", proof)
    assert code == 0
    after = (repo / R7).read_bytes()
    done = task(after.decode(), "R7.2")
    assert (done.state.kind, done.state.arg, done.proof) == ("done", pi.today(), proof)
    changed = [(a, b) for a, b in zip(before.split(b"\n"), after.split(b"\n")) if a != b]
    assert len(changed) == 1 and len(before.split(b"\n")) == len(after.split(b"\n"))
    assert sha(repo) == head


def test_done_s_task_commits_on_main_and_releases_the_claim(repo, capsys):
    git(repo, "switch", "-q", "-c", "feat")
    assert run(capsys, "doing", "S.1")[0] == 0
    code, _, err = run(capsys, "done", "S.1", "--proof", f"{sha(repo)}; t exit=0")
    assert code == 0, err
    assert task(git(repo, "show", f"main:{S}"), "S.1").state.kind == "done"
    assert "S.1" not in run(capsys, "claims")[1]


def test_done_refused_while_another_session_holds_the_plan(repo, monkeypatch, capsys):
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "them")
        monkeypatch.setenv("CLAUDE_PID", str(other.pid))
        assert run(capsys, "doing", "R7")[0] == 0
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "me")
        monkeypatch.delenv("CLAUDE_PID")
        code, out, _ = run(capsys, "done", "R7.1", "--proof", f"{sha(repo)}; t exit=0")
        assert code == 1 and "BUSY" in out
    finally:
        other.kill()
        other.wait()


def test_wait_with_another_runnable_task_leaves_the_index(repo, capsys):
    head, page = sha(repo), (repo / "progress.md").read_bytes()
    assert run(capsys, "wait", "R7.1", "--question", "Which port?", "--pick", "8080", *WHY)[0] == 0
    text = (repo / R7).read_text()
    assert f"### Task 1: name1\nWaiting on you: Which port? Pick: 8080 {SAID}\n" in text
    assert pi.format_state(task(text, "R7.1").state) == "waiting you"
    assert (repo / "progress.md").read_bytes() == page and sha(repo) == head


def test_wait_on_the_last_runnable_task_turns_the_row_on_main(repo, capsys):
    git(repo, "switch", "-q", "-c", "feat")
    assert run(capsys, "wait", "R7.1", "--question", "A?", "--pick", "a", *WHY)[0] == 0
    code, _, err = run(capsys, "wait", "R7.2", "--question", "B?\nmore", "--pick", "b", *WHY)
    assert code == 0, err
    assert pi.format_state(row(git(repo, "show", "main:progress.md"), "R7").state) == "waiting you"
    assert f"### Task 2: name2\nWaiting on you: B? more Pick: b {SAID}\n" in (repo / R7).read_text()
    assert "Waiting on you" not in git(repo, "show", f"main:{R7}")


def test_wait_replaces_the_earlier_line(repo, capsys):
    run(capsys, "wait", "R7.1", "--question", "Old?", "--pick", "o", *WHY)
    run(capsys, "wait", "R7.1", "--question", "New?", "--pick", "n", *WHY)
    text = (repo / R7).read_text()
    assert "Old?" not in text and text.count("Waiting on you:") == 1
    assert run(capsys, "wait", "R7.1", "--on", "R7.2")[0] == 0
    text = (repo / R7).read_text()
    assert "Waiting on you:" not in text and pi.format_state(task(text, "R7.1").state) == "waiting R7.2"


def test_wait_on_an_s_task_commits_question_and_row_together(repo, capsys):
    git(repo, "switch", "-q", "-c", "feat")
    run(capsys, "wait", "S.1", "--on", "R7")
    code, _, err = run(capsys, "wait", "S.2", "--question", "Q?", "--pick", "p", *WHY)
    assert code == 0, err
    assert f"Waiting on you: Q? Pick: p {SAID}" in git(repo, "show", f"main:{S}")
    assert pi.format_state(row(git(repo, "show", "main:progress.md"), "S").state) == "waiting you"
    assert git(repo, "status", "--porcelain", "--", PLANS) == ""


@pytest.mark.parametrize("args", [["R7.1"], ["R7.1", "--question", "Q"], ["R7.1", "--on", "nope"],
                                  ["R7.1", "--on", "R7", "--pick", "p"], ["R7", "--on", "S"]])
def test_wait_refuses_bad_arguments(repo, capsys, args):
    before = (repo / R7).read_bytes()
    assert run(capsys, "wait", *args)[0] != 0
    assert (repo / R7).read_bytes() == before


@pytest.mark.parametrize("why", [
    (), ("--reason", "password"), ("--tried", "the keychain"), ("--reason", "password", "--tried", " "),
    ("--reason", "other", "--tried", "the keychain"), ("--reason", "", "--tried", "the keychain"),
    ("--reason", "password", "--tried", "-"), ("--reason", "password", "--tried", ".")])
def test_wait_on_the_user_without_a_reason_that_holds_is_refused(repo, capsys, why):
    before, page, head = (repo / S).read_bytes(), (repo / "progress.md").read_bytes(), sha(repo)
    code, out, err = run(capsys, "wait", "S.1", "--question", "Q?", "--pick", "p", *why)
    assert code == 64, out + err
    assert "do the step yourself" in err and "a session that can" in err
    assert (repo / S).read_bytes() == before and (repo / "progress.md").read_bytes() == page and sha(repo) == head


@pytest.mark.parametrize("reason", ["sign-in", "password", "payment", "signature", "physical", "approval"])
def test_wait_writes_the_reason_and_what_was_tried(repo, capsys, reason):
    code, out, err = run(capsys, "wait", "R7.1", "--question", "Which key?", "--pick", "mine", "--reason", reason,
                         "--tried", "the keychain,\nthen the env")
    assert code == 0, out + err
    line = f"Waiting on you: Which key? Pick: mine Reason: {reason}. Tried: the keychain, then the env"
    assert f"### Task 1: name1\n{line}\n" in (repo / R7).read_text()


@pytest.mark.parametrize("extra", [("--reason", "approval"), ("--tried", "x")])
def test_wait_on_a_plan_takes_no_reason(repo, capsys, extra):
    before = (repo / R7).read_bytes()
    assert run(capsys, "wait", "R7.1", "--on", "S", *extra)[0] == 64
    assert (repo / R7).read_bytes() == before


@pytest.mark.parametrize("plan_id", ["R7", "S"])
def test_done_on_a_waiting_task_reopens_the_row(repo, capsys, plan_id):
    for n in (1, 2):
        assert run(capsys, "wait", f"{plan_id}.{n}", "--question", "Q?", "--pick", "p", *WHY)[0] == 0
    if plan_id == "R7":
        git(repo, "commit", "-qm", "waiting", "--", R7)
    assert row(git(repo, "show", "main:progress.md"), plan_id).state.kind == "waiting"
    code, out, err = run(capsys, "done", f"{plan_id}.2", "--proof", f"{sha(repo)}; t exit=0")
    assert code == 0, out + err
    after = "open" if plan_id == "R7" else "waiting"  # R7.3 became runnable; S has nothing left but S.1
    assert row(git(repo, "show", "main:progress.md"), plan_id).state.kind == after
    code, out, err = run(capsys, "done", f"{plan_id}.1", "--proof", f"{sha(repo)}; t exit=0")
    assert code == 0, out + err
    assert row(git(repo, "show", "main:progress.md"), plan_id).state.kind == "open"
    assert "Waiting on you" not in (repo / (R7 if plan_id == "R7" else S)).read_text()


def test_doing_reopens_a_waiting_plan_row(repo, capsys):
    git(repo, "switch", "-q", "-c", "feat")
    for n in (1, 2):
        assert run(capsys, "wait", f"R7.{n}", "--on", "S")[0] == 0
    assert "R7" not in run(capsys, "next", "--plan")[1]
    code, out, err = run(capsys, "doing", "R7")
    assert code == 0, out + err
    assert row(git(repo, "show", "main:progress.md"), "R7").state.kind == "open"
    assert "R7" in run(capsys, "next", "--plan")[1]


def test_doing_reopens_a_waiting_s_task(repo, capsys):
    for n in (1, 2):
        assert run(capsys, "wait", f"S.{n}", "--question", "Q?", "--pick", "p", *WHY)[0] == 0
    code, out, err = run(capsys, "doing", "S.1")
    assert code == 0, out + err
    text = git(repo, "show", f"main:{S}")
    assert task(text, "S.1").state.kind == "open" and text.count("Waiting on you:") == 1
    assert row(git(repo, "show", "main:progress.md"), "S").state.kind == "open"


UNKNOWN = "| P1 | [Old](notes/old.md) |  -  |-|   whatever   |||"


def test_done_on_another_plan_passes_an_unknown_index_row_and_keeps_it(repo, monkeypatch, capsys):
    monkeypatch.setattr(pi, "_warned", set(), raising=False)
    page = (repo / "progress.md").read_text().replace("| R7 |", f"{UNKNOWN}\n| R7 |")
    (repo / "progress.md").write_text(page, encoding="utf-8", newline="\n")
    git(repo, "commit", "-q", "-m", "row", "--", "progress.md")
    git(repo, "switch", "-q", "-c", "feat")
    code, _, err = run(capsys, "done", "S.1", "--proof", f"{sha(repo)}; t exit=0")
    assert code == 0, err
    assert err.count("'P1'") == 1
    assert task(git(repo, "show", f"main:{S}"), "S.1").state.kind == "done"
    assert UNKNOWN in git(repo, "show", "main:progress.md").split("\n")


# A task that waits on an ID counts once that ID is done.

def test_a_task_that_waited_on_a_task_of_its_plan_is_offered_when_it_is_done(repo, capsys):
    assert run(capsys, "wait", "R7.2", "--on", "R7.1")[0] == 0
    assert run(capsys, "done", "R7.1", "--proof", f"{sha(repo)}; t exit=0")[0] == 0
    assert "R7" in run(capsys, "next", "--plan")[1]
    code, out, _ = run(capsys, "next", "R7")
    assert code == 0 and out.startswith("R7.2")


def test_wait_on_a_done_task_leaves_the_row_open(repo, capsys):
    assert run(capsys, "done", "R7.1", "--proof", f"{sha(repo)}; t exit=0")[0] == 0
    assert run(capsys, "wait", "R7.2", "--on", "R7.1")[0] == 0
    assert run(capsys, "wait", "R7.3", "--on", "R7.1")[0] == 0  # R7.2 can still start
    assert row(git(repo, "show", "main:progress.md"), "R7").state.kind == "open"


PROOF_TAIL = "; t exit=0"
CLOSE_R7 = 'orchkit progress land R7 --merge <sha> --proof "<live check>"'


def proof(repo):
    return sha(repo) + PROOF_TAIL


def finished_repo(tmp_path, monkeypatch, repo, *states):
    """The `repo` fixture's environment, with R7's and S's tasks in the given states."""
    files = {R7: plan("R7", *(("-", s) for s in states)), S: plan("S", *(("-", s) for s in states))}
    return basic(tmp_path / "other", monkeypatch, [("R7", "-", "open"), ("S", "-", "open")], files)


@pytest.mark.parametrize("args, said", [
    (("done", "R7.1", "--proof", "nonsense"), "so no task can be ticked: mark it done by hand in progress.md"),
    (("done", "R7", "--proof", ""), "so no task can be ticked: mark it done by hand in progress.md"),
    (("done", "R99.9"), "so no task can be ticked: mark it done by hand in progress.md"),
    (("wait", "R7.1", "--on", "R8"), "so no wait can be recorded: record it by hand in progress.md"),
    (("wait", "R7", "--on", "R8"), "so no wait can be recorded: record it by hand in progress.md"),
])
def test_an_unsplit_page_is_refused_first_and_names_the_hand_edit(tmp_path, monkeypatch, repo, capsys, args, said):
    (tmp_path / "other").mkdir()
    basic(tmp_path / "other", monkeypatch, [], {"progress.md": "# Progress\n"})
    code, out, _ = run(capsys, *args)
    assert code == 1
    assert out.strip() == (f"progress: this page is not split yet, {said} "
                           "(`orchkit progress split` moves the page to the split layout, a separate job)")


TICK_EACH = 'tick each finished one with `orchkit progress done <task ID> --proof "<sha>; <check>"`'
MERGED = f"every task of R7 is finished: once this is merged, close it with `{CLOSE_R7}`"


@pytest.mark.parametrize("plan_id, left", [("R7", "R7.1, R7.2, R7.3"), ("S", "S.1, S.2")])
def test_done_on_a_plan_with_unfinished_tasks_names_them_and_done(repo, capsys, plan_id, left):
    code, out, _ = run(capsys, "done", plan_id, "--proof", proof(repo))
    assert code == 1
    assert out.strip() == f"progress: {plan_id} is a plan and {left} not done or dropped; {TICK_EACH}"


def test_done_on_a_finished_plan_names_the_land_command(tmp_path, monkeypatch, repo, capsys):
    (tmp_path / "other").mkdir()
    other = finished_repo(tmp_path, monkeypatch, repo, "done 2026-12-01", "dropped 2026-12-01 moot")
    code, out, _ = run(capsys, "done", "R7", "--proof", proof(other))
    assert code == 1
    assert out.strip() == f"progress: R7 is a plan; {MERGED}"


@pytest.mark.parametrize("finished, left, named", [(2, 0, False), (14, 1, False), (15, 0, True), (15, 1, True)])
def test_done_on_the_s_plan_names_land_s_only_from_a_full_batch(tmp_path, monkeypatch, repo, capsys, finished, left,
                                                                named):
    (tmp_path / "other").mkdir()
    files = {S: plan("S", *([("-", "done 2026-12-01")] * finished + [("-", "open")] * left))}
    other = basic(tmp_path / "other", monkeypatch, [("S", "-", "open")], files)
    code, out, _ = run(capsys, "done", "S", "--proof", proof(other))
    assert code == 1 and out.startswith("progress: S is a plan")
    assert ("`orchkit progress land S`" in out) is named
    assert ("land" in out) is named
    assert (TICK_EACH in out) is bool(left)


@pytest.mark.parametrize("ident, said", [("R7", "R7 is closed already; there is nothing to tick"),
                                         ("R99", "no plan R99 in the index")])
def test_done_on_a_plan_that_is_not_in_the_index(tmp_path, monkeypatch, repo, capsys, ident, said):
    done = "| ID | Plan | Date | Merge | Live check |\n|---|---|---|---|---|\n| R7 | [x](a.md) | 2026-12-01 | abc | ok |\n"
    (tmp_path / "other").mkdir()
    other = basic(tmp_path / "other", monkeypatch, [("S", "-", "open")], {"docs/progress-done.md": done})
    code, out, _ = run(capsys, "done", ident, "--proof", proof(other))
    assert code == 1
    assert out.strip() == f"progress: {said}"


# The 0.37.0 layout: its own page columns, task columns and words.

def new_plan(ident, *states, header=("status: open",)):
    rows = [f"| {ident}.{n} | Step {n} | it works | {state} | |" for n, state in enumerate(states, 1)]
    return "\n".join(["---", "type: plan", "date: 2026-12-01", f"item: {ident}", *header, "---", "## Requirement", "",
                      '> "do the thing" (chat, 2026-12-01)', "", "## Tasks", "", "| ID | Task | Check | State | Proof |",
                      "|---|---|---|---|---|", *rows, ""])


def new_repo(tmp_path, monkeypatch, rows, files):
    """A committed 0.37.0-layout page with one row per (plan ID, State cell), beside the given plan files."""
    (tmp_path / "new").mkdir()
    other = basic(tmp_path / "new", monkeypatch, [], files)
    lines = [f"| {i} | [Plan {i}]({PLANS}/{i}.md) | - | - | {state} | 0 of 1 |" for i, state in rows]
    page = "\n".join(["# Progress", "", "## Sequence to 100%", "", "| ID | Plan | Needs | Touches | State | Done |",
                      "|---|---|---|---|---|---|", *lines, ""])
    (other / "progress.md").write_text(page, encoding="utf-8", newline="\n")
    git(other, "commit", "-qm", "new layout", "--", "progress.md")
    return other


@pytest.mark.parametrize("cell, header, said", [
    ("superseded R9", ("status: superseded", "superseded_by: R9"), "superseded R9"),
    ("build", ("status: superseded", "superseded_by: R9"), "superseded R9"),  # the page is not rewritten yet
    ("build", ("status: superseded",), "superseded"),
    ("superseded R9", ("status: open",), "superseded R9"),
])
def test_done_on_a_superseded_plan_says_it_is_never_landed(tmp_path, monkeypatch, repo, capsys, cell, header, said):
    other = new_repo(tmp_path, monkeypatch, [("R7", cell)], {R7: new_plan("R7", "build", header=header)})
    code, out, _ = run(capsys, "done", "R7", "--proof", proof(other))
    assert code == 1
    assert out.strip() == f"progress: R7 is {said}: it is never landed"


def test_a_split_page_of_the_new_layout_ticks_and_a_plan_id_names_the_step(tmp_path, monkeypatch, repo, capsys):
    other = new_repo(tmp_path, monkeypatch, [("R7", "build")], {R7: new_plan("R7", "build", "build", "land")})
    code, out, err = run(capsys, "done", "R7.1", "--proof", proof(other))
    assert code == 0, out + err
    assert "land" not in out and task((other / R7).read_text(), "R7.1").state.kind == "done"
    code, out, _ = run(capsys, "done", "R7", "--proof", proof(other))
    assert code == 1
    assert out.strip() == f"progress: R7 is a plan and R7.2 not done or dropped; {TICK_EACH}"
    code, out, err = run(capsys, "done", "R7.2", "--proof", proof(other))
    assert code == 0, out + err
    assert MERGED in out  # R7.3 is in `land`, which `progress land` ticks itself
    code, out, _ = run(capsys, "done", "R7", "--proof", proof(other))
    assert out.strip() == f"progress: R7 is a plan; {MERGED}"


def test_a_task_in_land_is_unfinished_for_the_s_plan(tmp_path, monkeypatch, repo, capsys):
    other = new_repo(tmp_path, monkeypatch, [("S", "build")], {S: new_plan("S", "land")})
    code, out, _ = run(capsys, "done", "S", "--proof", proof(other))
    assert code == 1
    assert out.strip() == f"progress: S is a plan and S.1 not done or dropped; {TICK_EACH}"


@pytest.mark.parametrize("args, said", [
    (("done", "R7.1", "--proof", "x"), "mark the task done"), (("done", "R7", "--proof", "x"), "mark the task done"),
    (("wait", "R7.1", "--on", "R8"), "record the wait")])
def test_a_split_not_yet_on_the_integration_branch_says_so(repo, capsys, args, said):
    split = (repo / "progress.md").read_bytes()
    (repo / "progress.md").write_bytes(b"# Progress\n")
    git(repo, "commit", "-qm", "not split yet", "--", "progress.md")
    (repo / "progress.md").write_bytes(split)
    code, out, _ = run(capsys, *args)
    assert code == 1
    assert out.strip() == (f"progress: the split is not committed on main yet, so {said} by hand in its plan file, "
                           "or commit the split there first and run this again")


def test_wait_on_a_plan_id_says_to_wait_on_a_task(repo, capsys):
    code, out, _ = run(capsys, "wait", "R7", "--on", "R8")
    assert code == 1
    assert out.strip() == "progress: R7 is a plan; wait on one of its tasks"


@pytest.mark.parametrize("plan_id, hint", [("R7", True), ("S", False)])
def test_the_tick_that_finishes_a_plan_names_land(tmp_path, monkeypatch, repo, capsys, plan_id, hint):
    (tmp_path / "other").mkdir()
    other = finished_repo(tmp_path, monkeypatch, repo, "open", "dropped 2026-12-01 moot")
    code, out, err = run(capsys, "done", f"{plan_id}.1", "--proof", proof(other))
    assert code == 0, err
    assert (f"every task of {plan_id} is finished" in out) is hint
    assert (CLOSE_R7 in out) is hint
    assert (MERGED in out) is (hint and plan_id == "R7")


def test_a_tick_that_leaves_a_task_open_names_no_land(repo, capsys):
    code, out, _ = run(capsys, "done", "R7.1", "--proof", proof(repo))
    assert code == 0 and "land" not in out


@pytest.mark.parametrize("ident, states, hint", [
    ("R7.1", ("done 2026-12-01", "dropped 2026-12-01 moot"), True),
    ("R7.2", ("done 2026-12-01", "dropped 2026-12-01 moot"), True),
    ("R7.1", ("done 2026-12-01", "open"), False),
    ("S.1", ("done 2026-12-01", "dropped 2026-12-01 moot"), False),
])
def test_done_again_in_a_finished_plan_names_land(tmp_path, monkeypatch, repo, capsys, ident, states, hint):
    (tmp_path / "other").mkdir()
    other = finished_repo(tmp_path, monkeypatch, repo, *states)
    code, out, _ = run(capsys, "done", ident, "--proof", proof(other))
    assert code == 1 and f"{ident} is " in out
    assert (MERGED in out) is hint
    assert ("land" in out) is hint


def test_done_in_a_landed_plan_says_there_is_nothing_to_tick(tmp_path, monkeypatch, repo, capsys):
    done = "| ID | Plan | Date | Merge | Live check |\n|---|---|---|---|---|\n| R7 | [x](a.md) | 2026-12-01 | abc | ok |\n"
    (tmp_path / "other").mkdir()
    other = basic(tmp_path / "other", monkeypatch, [("S", "-", "open")], {"docs/progress-done.md": done})
    code, out, _ = run(capsys, "done", "R7.1", "--proof", proof(other))
    assert code == 1
    assert out.strip() == "progress: R7 is closed already; there is nothing to tick"
