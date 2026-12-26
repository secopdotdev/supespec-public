"""The foreman's safety rules: what counts as landed, when a window may close, how often a plan is started again,
whose runs it touches, what it types, and who holds a plan (fake claude, tmux)."""
import os
from pathlib import Path

from test_foreman_end import edit, end, gone, land, registry, told, write_index
from test_foreman_limit import OK, limited  # noqa: F401  (a fixture)
from test_foreman_tick import env, git, opened, plan  # noqa: F401  (`env` is a fixture)

from orchkit import cli, foreman, foreman_claims, gate, jobs, paths, progress_claims, statefile, supervisor

WAITS = ("# R1\n\n## Requirement\n\nx\n\n## Tasks\n\n| ID | Task | Done when | Needs | State | Proof |\n"
         "|---|---|---|---|---|---|\n| R1.1 | a | b | - | done 2026-12-23 | x |\n| R1.2 | c | d | - | waiting you | |\n"
         "| R1.3 | e | f | R1.2 | open | |\n\n### Task 2: c\nWaiting on you: Which colour? Pick: blue\n")


def alive(run):
    return paths.pid_alive(run["pid"], run["start_ticks"])


def started(env, capsys, **kwargs):
    proj = env.project("p", opened("R1"), **kwargs)
    env.tick(capsys)
    [run] = env.runs(proj)
    return proj, run


def kill(run):
    os.killpg(run["pid"], 9)
    assert gone(run["pid"])


def user_claims(proj):
    ctx = {"state_dir": proj / ".scratch" / "orchkit"}
    return progress_claims.claim_for(ctx, proj, "R1", os.getppid(), paths.start_ticks(os.getppid()), "the-user")


def test_a_row_that_is_gone_with_no_done_record_lands_nothing(env, capsys):
    proj, run = started(env, capsys)
    write_index(proj)
    git(proj, "push", "-q", "origin", "HEAD:main")
    lines = [told(env.tick(capsys)[1]) for _ in range(2)]
    assert lines == [["HELD p R1 gone from the index with no done record: its run is left as it is"], []]
    record = env.runs(proj)[-1]
    assert alive(run) and record["status"] == "running" and "landed_at" not in record


def test_the_done_record_is_read_from_the_fetched_branch_not_local_main(env, capsys):
    proj, run = started(env, capsys)
    other = env.tmp / "other"
    git(env.tmp, "clone", "-q", str(env.tmp / "p.git"), str(other))
    (proj / "note.txt").write_text("x")  # an unpushed commit: local main has diverged
    git(proj, "add", "note.txt")
    git(proj, "commit", "-q", "-m", "local")
    land(other, "R1")
    assert told(env.tick(capsys)[1]) == ["DONE p R1"]
    assert env.runs(proj)[-1]["landed_at"]


def test_a_landed_run_with_live_subagents_or_tests_is_not_closed(env, capsys):
    proj, run = started(env, capsys)
    land(proj, "R1")
    env.tick(capsys)
    for busy in ({"agents": ["agent-1"]}, {"agents": [], "testing": True}):
        jobs.update(run["job"], lambda rec: rec.update(busy))
        edit(proj, landed_at=0)
        env.tick(capsys)
        assert alive(run) and not env.runs(proj)[-1].get("landed")
    jobs.update(run["job"], lambda rec: rec.update(agents=[], testing=False))
    env.tick(capsys)  # the period to finish its report starts when the work ends
    assert alive(run)
    edit(proj, landed_at=0)
    env.tick(capsys)
    assert gone(run["pid"]) and env.runs(proj)[-1]["landed"]


def handoff(run, n):
    cwd = Path(run["cwd"])
    (cwd / "handoff.md").write_text(f"{n}\n")
    git(cwd, "add", "handoff.md")
    git(cwd, "commit", "-q", "-m", f"handoff {n}")


def test_two_restarts_that_close_no_task_then_the_plan_is_held(env, capsys):
    proj = env.project("p", opened("R1"), plans={"R1": plan("R1", 2)})
    lines = []
    for n in range(6):
        lines += told(env.tick(capsys)[1])
        run = [r for r in env.runs(proj) if "plans" in r][-1]  # not its triage
        if run["status"] != "running":
            continue
        handoff(run, n)
        end(run)
    runs = [r for r in env.runs(proj) if "plans" in r]
    assert [r["n"] for r in runs] == [1, 2, 3]
    assert runs[-1]["status"] == "held"
    assert lines == ["HELD p R1 2 restarts closed no task"]


def test_a_run_that_closes_a_task_each_time_is_restarted_again(env, capsys):
    proj = env.project("p", opened("R1"), plans={"R1": plan("R1", 6)})
    for n in range(1, 6):
        env.tick(capsys)
        run = env.runs(proj)[-1]
        path = Path(run["cwd"]) / "docs" / "superpowers" / "plans" / "R1.md"
        path.write_text(path.read_text().replace(f"| R1.{n} | t | true | - | open |",
                                                 f"| R1.{n} | t | true | - | done 2026-12-23 |"))
        git(run["cwd"], "commit", "-q", "-am", f"task {n}")
        end(run)
    assert [r["n"] for r in env.runs(proj)] == [1, 2, 3, 4, 5]


def test_a_plan_whose_open_tasks_all_wait_on_the_user_is_not_started(env, capsys):
    proj = env.project("p", opened("R1"), plans={"R1": WAITS})
    lines = [told(env.tick(capsys)[1]) for _ in range(2)]
    assert env.runs(proj) == []
    assert lines == [["WAITING p R1 Which colour?"], []]


def test_a_limited_run_the_foreman_did_not_start_is_left_alone(limited):
    data = statefile.load(registry(limited.a))
    data["runs"][0].pop("plans")
    data["runs"][0]["name"] = "my-own-run"
    statefile.save(registry(limited.a), data)
    limited.answer(OK)
    limited.tick()
    assert limited.keys() == [] and limited.record()["status"] == "running"


def test_a_prompt_that_holds_text_gets_nothing_and_the_user_is_told_once(limited):
    for screen in ("done\n-----\n\u276f drop the table, but first\n-----\n",
                   "done\n-----\n\u276f \n  second line of a draft\n-----\n"):
        limited.pane.write_text(screen)
        limited.answer(OK)
        lines = told(limited.tick()[1])
        assert limited.keys() == [] and limited.record()["status"] == "limited"
        assert lines == ([] if "second line" in screen else
                         ["WAITING a R1 text is in its prompt: send or clear it, then it goes on"])


def test_a_crashed_run_is_not_resumed_beside_a_user_who_claimed_its_plan(env, capsys):
    proj, run = started(env, capsys)
    kill(run)
    assert user_claims(proj)
    lines = [told(env.tick(capsys)[1]) for _ in range(2)]
    assert lines == [["HELD p R1 claimed by another session"], []]
    assert [(r["n"], r["status"]) for r in env.runs(proj)] == [(1, "held")]
    assert env.claims(proj)["R1"]["session"] == "the-user"


def test_a_limited_dead_run_is_not_resumed_beside_a_user_who_claimed_its_plan(limited):
    limited.tick()
    kill(limited.run)
    assert user_claims(limited.a)
    limited.answer(OK)
    limited.tick()
    assert [(r["n"], r["status"]) for r in limited.env.runs(limited.a)] == [(1, "held")]


def test_a_resumed_session_holds_the_claim(env, capsys):
    proj, run = started(env, capsys)
    kill(run)
    env.tick(capsys)
    resumed = env.runs(proj)[-1]
    assert resumed["n"] == 2 and env.claims(proj)["R1"]["pid"] == resumed["pid"]
    assert not user_claims(proj)


def test_the_claim_is_taken_before_the_session_starts(env, capsys, monkeypatch):
    proj = env.project("p", opened("R1"))
    real, got = supervisor.start, []

    def start(run):
        got.append(user_claims(proj))
        real(run)

    monkeypatch.setattr(supervisor, "start", start)
    env.tick(capsys)
    [run] = env.runs(proj)
    assert got == [False] and env.claims(proj)["R1"]["pid"] == run["pid"]


def test_a_claim_held_before_the_start_starts_nothing(env, capsys, monkeypatch):
    proj = env.project("p", opened("R1"))
    real = foreman.foreman_job.prepare

    def prepare(*args):
        out = real(*args)
        monkeypatch.setattr(foreman, "_claimed", lambda ctx, root: lambda ident: False)
        assert user_claims(proj)
        return out

    monkeypatch.setattr(foreman.foreman_job, "prepare", prepare)
    env.tick(capsys)
    assert env.runs(proj) == [] and env.claims(proj)["R1"]["session"] == "the-user"


def test_a_claim_lost_during_the_start_stops_the_new_session(env, capsys, monkeypatch):
    proj = env.project("p", opened("R1"))
    real, opening, opened_panes = progress_claims.claim_for, supervisor.open_pane, []

    def open_pane(*args):
        opened_panes.append(args)
        return opening(*args)

    def claim_for(*args, **kwargs):
        return not opened_panes and real(*args, **kwargs)

    monkeypatch.setattr(supervisor, "open_pane", open_pane)
    monkeypatch.setattr(progress_claims, "claim_for", claim_for)
    env.tick(capsys)
    [run] = env.runs(proj)
    assert run["status"] == "held" and gone(run["pid"]) and env.claims(proj) == {}


def queued_resume(env, capsys):
    """A crashed foreman run whose resume waits in the queue, with nobody holding its plan."""
    proj, run = started(env, capsys)
    kill(run)
    os.chdir(proj)
    assert cli.main(["super", "pause-all"]) == 0
    assert cli.main(["super", "resume", run["name"]]) == 0
    assert env.runs(proj)[-1]["status"] == "queued"
    return proj, run


def not_started(env, proj, run):
    """The resume is held, no process was started for it, and the user still holds the plan."""
    record = env.runs(proj)[-1]
    assert (record["n"], record["status"], record["reason"]) == (2, "held", "claimed by another session")
    assert record["pid"] == run["pid"] and env.claims(proj)["R1"]["session"] == "the-user"


def test_resume_all_does_not_start_a_queued_run_beside_the_user(env, capsys):
    proj, run = queued_resume(env, capsys)
    assert user_claims(proj)
    assert cli.main(["super", "resume-all"]) == 0
    not_started(env, proj, run)


def test_a_drain_from_another_project_does_not_start_a_queued_run_beside_the_user(env, capsys):
    proj, run = queued_resume(env, capsys)
    other = env.project("q", opened("R2"))
    assert user_claims(proj)
    with gate._locked() as data:
        data["paused"] = False
    os.chdir(other)
    assert cli.main(["super", "tick"]) == 0
    not_started(env, proj, run)


def test_a_queued_run_that_is_started_holds_the_claim(env, capsys):
    proj, _run = queued_resume(env, capsys)
    assert cli.main(["super", "resume-all"]) == 0
    record = env.runs(proj)[-1]
    assert record["status"] == "running" and env.claims(proj)["R1"]["pid"] == record["pid"]
    assert not user_claims(proj)


def test_a_release_does_not_start_beside_the_user(env, capsys):
    proj, run = started(env, capsys)
    kill(run)
    assert user_claims(proj)
    env.tick(capsys)
    os.chdir(proj)
    args = [x for k in ("name", "workspace", "cwd", "brief", "model", "effort") for x in (f"--{k}", run[k])]
    assert cli.main(["super", "launch", *args, "--release"]) == 1
    record = env.runs(proj)[-1]
    assert (record["n"], record["status"]) == (2, "held") and "pid" not in record


def test_a_failed_claim_check_ends_no_older_session(env, capsys, monkeypatch):
    proj, run = started(env, capsys)
    (proj / ".scratch" / "orchkit" / "claims" / "R1.json").unlink()
    assert user_claims(proj)

    def busy(*args):
        raise OSError("lock busy")

    monkeypatch.setattr(foreman_claims, "guard", busy)
    env.tick(capsys)
    assert env.runs(proj)[-1]["status"] == "held" and not gone(run["pid"])


def test_while_paused_nothing_is_prepared_probed_or_typed(limited):
    os.chdir(limited.a)
    assert cli.main(["super", "pause-all"]) == 0
    fresh = limited.env.project("c", opened("R3"), priority=3)
    limited.answer(OK)
    limited.tick()
    assert limited.probed() == [] and limited.keys() == []
    assert not (fresh / ".claude" / "worktrees").exists()


def test_damaged_state_files_are_moved_aside(limited):
    for name in ("foreman-told.json", "foreman-limit.json"):
        foreman.lock_path().with_name(name).write_text("{")
    limited.answer(OK)
    limited.env.tick(limited.capsys)
    assert limited.record()["status"] == "running"
    assert foreman.lock_path().with_name("foreman-limit.json.damaged").read_text() == "{"
