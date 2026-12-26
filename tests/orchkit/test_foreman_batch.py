"""Batch landing: `super ready`, and the one landing session the foreman starts for the ready plans (fake claude, tmux)."""
import os
import signal
import subprocess
from pathlib import Path

import pytest

from orchkit import cli, foreman_limit, paths, progress_claims, statefile, supervisor

from test_foreman_tick import env, gone, git, listing, opened, plan  # noqa: F401  (`env` is a fixture)

PLANS = "docs/superpowers/plans"
IDS = ("R1", "R2")


def batch(env, ids=IDS):
    proj = env.project("p", opened(*ids), touches={i: f"{i}/" for i in ids}, plans={i: plan(i, 1) for i in ids})
    listing(proj, land='"batch"', max_plans=3)
    return proj


def state(project) -> Path:
    return project / ".scratch" / "orchkit"


def newest(env, project, name) -> dict:
    return [r for r in env.runs(project) if r["name"] == name][-1]


def git_out(tree, *args) -> str:
    return subprocess.run(["git", "-C", str(tree), *args], capture_output=True, text=True, check=True,
                          stdin=subprocess.DEVNULL).stdout.strip()


def head(tree) -> str:
    return git_out(tree, "rev-parse", "HEAD")


def commit(tree, rel, text):
    (Path(tree) / rel).write_text(text, encoding="utf-8")
    git(tree, "add", rel)
    git(tree, "commit", "-q", "-m", f"change {rel}")


def build(env, project, ident) -> dict:
    """What the plan job does before `ready`: its task ticked and committed on its branch."""
    run = newest(env, project, f"p-{ident}")
    rel = f"{PLANS}/{ident}.md"
    commit(run["cwd"], rel, (Path(run["cwd"]) / rel).read_text().replace("| open | |", "| done 2026-12-01 | x |"))
    return run


def as_session(env, run, *args) -> int:
    """`orchkit <args>` as the session of `run`, from its worktree."""
    here = os.getcwd()
    env.monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", run["session_id"])
    os.chdir(run["cwd"])
    try:
        return cli.main(list(args))
    finally:
        os.chdir(here)
        env.monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")


def ready(env, project, ident, quiet=True) -> dict:
    run = build(env, project, ident)
    assert as_session(env, run, "super", "ready", ident, "--sha", head(run["cwd"])) == 0
    if quiet:  # the timer period after `ready` has passed
        path = state(project) / "ready" / f"{ident}.json"
        statefile.save(path, {**statefile.load(path), "ts": 1})
    return run


def two_built(env, capsys, ids=IDS):
    project = batch(env, ids)
    for _ in ids:
        env.tick(capsys)
    assert [r["plans"] for r in env.runs(project)] == [[i] for i in ids]
    return project


def landings(env, project) -> list:
    return [r for r in env.runs(project) if r.get("lands")]


def test_the_plan_job_of_a_batch_project_stops_at_ready(env, capsys):
    project = batch(env, ("R1",))
    env.tick(capsys)
    text = Path(env.runs(project)[0]["brief"]).read_text()
    assert "orchkit super ready <plan ID> --sha <tip>" in text and "Do not merge, deploy" in text
    assert "merge-lock" not in text and "<!--" not in text and "--status merged" not in text


def test_the_plan_job_of_another_project_still_lands(env, capsys):
    project = env.project("p", opened("R1"))
    env.tick(capsys)
    text = Path(env.runs(project)[0]["brief"]).read_text()
    assert "orchkit merge-lock acquire" in text and "super ready" not in text and "<!--" not in text


@pytest.mark.parametrize("wrong", ["no claim", "not the tip", "uncommitted", "untracked", "open task"])
def test_ready_is_refused(env, capsys, wrong):
    project = batch(env, ("R1",))
    env.tick(capsys)
    run = env.runs(project)[0] if wrong == "open task" else build(env, project, "R1")
    sha = head(run["cwd"])
    if wrong == "no claim":
        run = {**run, "session_id": "someone-else"}
    elif wrong == "not the tip":
        sha = git_out(run["cwd"], "rev-parse", "HEAD~1")
    elif wrong == "uncommitted":
        (Path(run["cwd"]) / PLANS / "R1.md").write_text("changed\n")
    elif wrong == "untracked":
        (Path(run["cwd"]) / "new_module.py").write_text("x = 1\n")
    capsys.readouterr()
    assert as_session(env, run, "super", "ready", "R1", "--sha", sha) == 1
    assert "super ready:" in capsys.readouterr().err
    assert not (state(project) / "ready" / "R1.json").exists()


def test_two_ready_plans_give_one_landing_session(env, capsys):
    project = two_built(env, capsys)
    one, two = ready(env, project, "R1"), ready(env, project, "R2")
    assert {i: c["session"] for i, c in env.claims(project).items()} == {"R1": one["session_id"], "R2": two["session_id"]}
    env.tick(capsys)
    [landing] = landings(env, project)
    assert (landing["name"], landing["lands"], landing["status"], landing["model"], landing["effort"]) == (
        "p-land", ["R1", "R2"], "running", "sonnet", "medium")
    brief = Path(landing["brief"]).read_text()
    assert head(one["cwd"]) in brief and head(two["cwd"]) in brief and "orchkit progress land" in brief
    assert {i: c["session"] for i, c in env.claims(project).items()} == dict.fromkeys(IDS, landing["session_id"])
    assert gone(one["pid"]) and gone(two["pid"])
    assert [newest(env, project, f"p-{i}")["status"] for i in IDS] == ["ready", "ready"]
    env.tick(capsys)
    assert len(env.runs(project)) == 3  # no second landing session, and no ready plan started again


def test_no_second_landing_session_while_one_runs(env, capsys):
    project = two_built(env, capsys, ("R1", "R2", "R3"))
    ready(env, project, "R1")
    env.tick(capsys)
    ready(env, project, "R3")
    env.tick(capsys)
    env.tick(capsys)
    assert [r["lands"] for r in landings(env, project)] == [["R1"]]


def test_a_branch_that_moved_after_ready_is_left_out(env, capsys):
    project = two_built(env, capsys)
    ready(env, project, "R1")
    two = ready(env, project, "R2")
    commit(two["cwd"], "more.txt", "after ready\n")
    code, out = env.tick(capsys)
    assert [r["lands"] for r in landings(env, project)] == [["R1"]]
    assert "moved after ready" in out
    assert paths.pid_alive(two["pid"], two["start_ticks"])  # still at work: its window stays
    assert env.claims(project)["R2"]["session"] == two["session_id"]


@pytest.mark.parametrize("busy", ["agents", "testing", "just ready"])
def test_a_window_with_live_work_is_not_closed(env, capsys, monkeypatch, busy):
    project = two_built(env, capsys, ("R1",))
    run = ready(env, project, "R1", quiet=busy != "just ready")
    if busy != "just ready":
        monkeypatch.setattr(supervisor, "job_state", lambda _run: {busy: 1})
    env.tick(capsys)
    assert landings(env, project) == []
    assert paths.pid_alive(run["pid"], run["start_ticks"])


def test_a_plan_another_session_claims_is_left_out(env, capsys):
    project = two_built(env, capsys)
    one = ready(env, project, "R1")
    ready(env, project, "R2")
    os.killpg(one["pid"], signal.SIGKILL)
    assert gone(one["pid"])
    other = subprocess.Popen([str(env.bin / "sleep"), "60"])  # not the tick's own process
    try:
        assert progress_claims.claim_for({"state_dir": state(project)}, project, "R1", other.pid,
                                         paths.start_ticks(other.pid), "someone-else")
        env.tick(capsys)
        assert [r["lands"] for r in landings(env, project)] == [["R2"]]
        assert env.claims(project)["R1"]["session"] == "someone-else"
    finally:
        other.kill()
        other.wait()


def test_a_ready_session_that_died_is_not_resumed(env, capsys):
    project = two_built(env, capsys, ("R1",))
    run = ready(env, project, "R1", quiet=False)
    os.killpg(run["pid"], signal.SIGKILL)
    assert gone(run["pid"])
    env.tick(capsys)
    env.tick(capsys)
    assert [(r["name"], r["status"]) for r in env.runs(project) if not r.get("lands")] == [("p-R1", "ready")]
    assert [r["lands"] for r in landings(env, project)] == [["R1"]]


def test_a_plan_marked_not_ready_is_started_again_with_the_reason(env, capsys):
    project = two_built(env, capsys)
    ready(env, project, "R1")
    ready(env, project, "R2")
    env.tick(capsys)
    [landing] = landings(env, project)
    assert as_session(env, landing, "super", "ready", "R1", "--failed", "test_x is red") == 0
    assert "R1" not in env.claims(project)
    code, out = env.tick(capsys)
    assert "test_x is red" in out
    again = newest(env, project, "p-R1")
    assert (again["n"], again["status"]) == (2, "running")
    assert "test_x is red" in (Path(again["workspace"]) / "not-ready.md").read_text()
    assert not (state(project) / "ready" / "R1.json").exists()
    assert env.claims(project)["R2"]["session"] == landing["session_id"]
    assert env.claims(project)["R1"]["session"] == again["session_id"]


def test_a_landing_that_closed_nothing_is_not_repeated(env, capsys):
    project = two_built(env, capsys)
    ready(env, project, "R1")
    ready(env, project, "R2")
    env.tick(capsys)
    [landing] = landings(env, project)
    os.killpg(landing["pid"], signal.SIGKILL)
    assert gone(landing["pid"])
    path = state(project) / "runs.json"
    data = statefile.load(path)
    data["runs"][-1]["status"] = "done"  # it reported and ended, both plans still ready
    statefile.save(path, data)
    code, out = env.tick(capsys)
    assert len(landings(env, project)) == 1 and "HELD p R1" in out


def test_landed_plans_lose_their_ready_records_and_runs(env, capsys):
    project = two_built(env, capsys)
    ready(env, project, "R1")
    ready(env, project, "R2")
    env.tick(capsys)
    (project / "progress.md").write_text((project / "progress.md").read_text().split("| R1 ")[0])
    (project / "docs" / "progress-done.md").write_text(
        "| ID | Plan | Date | State | Proof |\n|---|---|---|---|---|\n"
        + "".join(f"| {i} | x | 2026-12-23 | done | ok |\n" for i in IDS))
    git(project, "add", "progress.md", "docs/progress-done.md")
    git(project, "commit", "-q", "-m", "landed")
    git(project, "push", "-q", "origin", "HEAD:main")
    code, out = env.tick(capsys)
    assert "DONE p R1" in out and "DONE p R2" in out
    assert list((state(project) / "ready").glob("*.json")) == []
    assert [newest(env, project, f"p-{i}")["status"] for i in IDS] == ["done", "done"]


def test_a_landing_run_is_watched_for_the_usage_limit(env, capsys, monkeypatch):
    project = two_built(env, capsys, ("R1",))
    ready(env, project, "R1")
    env.tick(capsys)
    monkeypatch.setattr(foreman_limit, "limit_hit", lambda run: bool(run.get("lands")))
    path = state(project) / "runs.json"
    data = statefile.load(path)
    data["runs"][-1].update(status="limited", usage_limit=True)
    statefile.save(path, data)
    here = os.getcwd()
    os.chdir(project)
    try:
        assert [r["name"] for r in foreman_limit.limited(env.cfg(project))] == ["p-land"]
    finally:
        os.chdir(here)


def kill(run):
    os.killpg(run["pid"], signal.SIGKILL)
    assert gone(run["pid"])


def test_scratch_files_do_not_stop_ready(env, capsys):
    project = batch(env, ("R1",))
    env.tick(capsys)
    run = build(env, project, "R1")
    (Path(run["cwd"]) / ".scratch").mkdir()
    (Path(run["cwd"]) / ".scratch" / "note.txt").write_text("x\n")
    assert as_session(env, run, "super", "ready", "R1", "--sha", head(run["cwd"])) == 0


def test_a_parked_landing_that_is_alive_blocks_a_second_one(env, capsys):
    project = two_built(env, capsys)
    ready(env, project, "R1")
    env.tick(capsys)
    [one] = landings(env, project)
    path = state(project) / "runs.json"
    data = statefile.load(path)
    data["runs"][-1]["status"] = "parked"
    statefile.save(path, data)
    ready(env, project, "R2")
    code, out = env.tick(capsys)
    out += env.tick(capsys)[1]
    assert paths.pid_alive(one["pid"], one["start_ticks"])
    assert len(landings(env, project)) == 1
    assert out.count("HELD p R2 the landing session is parked") == 1


@pytest.mark.parametrize("status", [None, "done"])
def test_a_dirty_ready_plan_with_no_session_is_said_and_started_again(env, capsys, status):
    project = two_built(env, capsys, ("R1",))
    run = ready(env, project, "R1")
    (Path(run["cwd"]) / "progress.md").write_text("dirty\n")
    kill(run)
    if status:
        path = state(project) / "runs.json"
        data = statefile.load(path)
        data["runs"][-1]["status"] = status
        statefile.save(path, data)
    out = env.tick(capsys)[1] + env.tick(capsys)[1]
    again = newest(env, project, "p-R1")
    assert again["n"] == 2 and out.count("NOTREADY p R1") == 1
    assert "uncommitted" in (Path(again["workspace"]) / "not-ready.md").read_text()
    assert landings(env, project) == []


def test_a_ready_plan_whose_branch_moved_after_a_done_report_is_started_again(env, capsys):
    project = two_built(env, capsys, ("R1",))
    run = ready(env, project, "R1")
    commit(run["cwd"], "more.txt", "late\n")
    kill(run)
    path = state(project) / "runs.json"
    data = statefile.load(path)
    data["runs"][-1]["status"] = "done"
    statefile.save(path, data)
    env.tick(capsys)
    env.tick(capsys)
    assert newest(env, project, "p-R1")["n"] == 2
    assert landings(env, project) == []


def shared(env, capsys):
    """Two small plans of one area in one session, R1 ready and R2 half built."""
    project = env.project("p", opened("R1", "R2"), touches={"R1": "a/", "R2": "a/"},
                          plans={i: plan(i, 1) for i in ("R1", "R2")})
    listing(project, land='"batch"', max_plans=3)
    env.tick(capsys)
    [run] = env.runs(project)
    assert run["plans"] == ["R1", "R2"]
    commit(run["cwd"], "half-of-R2.txt", "half\n")
    build(env, project, "R1")
    assert as_session(env, run, "super", "ready", "R1", "--sha", head(run["cwd"])) == 0
    path = state(project) / "ready" / "R1.json"
    statefile.save(path, {**statefile.load(path), "ts": 1})
    return project, run


def test_a_shared_branch_waits_for_every_plan_while_its_session_lives(env, capsys):
    project, run = shared(env, capsys)
    out = env.tick(capsys)[1] + env.tick(capsys)[1]
    assert landings(env, project) == [] and paths.pid_alive(run["pid"], run["start_ticks"])
    assert out.count("NOTREADY p R1 waits for R2") == 1


def test_a_shared_branch_with_a_dead_session_is_finished_before_it_lands(env, capsys):
    project, run = shared(env, capsys)
    kill(run)
    env.tick(capsys)
    env.tick(capsys)
    assert landings(env, project) == []
    again = newest(env, project, "p-R1")
    assert (again["n"], again["plans"]) == (2, ["R1", "R2"])
    rel = f"{PLANS}/R2.md"
    commit(again["cwd"], rel, (Path(again["cwd"]) / rel).read_text().replace("| open | |", "| done 2026-12-01 | x |"))
    for ident in ("R1", "R2"):
        assert as_session(env, again, "super", "ready", ident, "--sha", head(again["cwd"])) == 0
        path = state(project) / "ready" / f"{ident}.json"
        statefile.save(path, {**statefile.load(path), "ts": 1})
    env.tick(capsys)
    assert [r["lands"] for r in landings(env, project)] == [["R1", "R2"]]


def test_an_unreadable_job_record_keeps_the_ready_window(env, capsys, monkeypatch):
    project = two_built(env, capsys, ("R1",))
    run = ready(env, project, "R1")
    monkeypatch.setattr(supervisor, "job_state", lambda _run: None)
    out = env.tick(capsys)[1] + env.tick(capsys)[1]
    assert paths.pid_alive(run["pid"], run["start_ticks"]) and landings(env, project) == []
    assert out.count("NOTREADY p R1 its job record cannot be read") == 1


@pytest.mark.parametrize("mode", ['"batch"', '"each"'])
def test_a_built_plan_goes_to_the_landing_session_and_never_to_a_build_job(env, capsys, mode):
    built = ("---\nitem: R1\n---\n# R1\n\n## Tasks\n\n| ID | Task | Check | State | Proof |\n|---|---|---|---|---|\n"
             "| R1.1 | t | true | land | |\n\n## Notes\n\n### Task 1\n")
    project = env.project("p", opened("R1"), plans={"R1": built})
    listing(project, land=mode, max_plans=3)
    commit(project, "progress.md", "# Progress\n\n## Sequence to 100%\n\n| ID | Plan | Needs | Touches | State | Done |\n"
                                   f"|---|---|---|---|---|---|\n| R1 | [R1]({PLANS}/R1.md) | - | a/ | land | 0 of 1 |\n")
    git(project, "push", "-q", "origin", "main")
    env.tick(capsys)
    env.tick(capsys)
    [run] = env.runs(project)
    assert (run["name"], run["lands"], run.get("plans")) == ("p-land", ["R1"], None)
    brief = Path(run["brief"]).read_text()
    assert f"- R1: no branch, already built; its `land` tasks are in {PLANS}/R1.md" in brief
    assert env.claims(project)["R1"]["session"] == run["session_id"]
