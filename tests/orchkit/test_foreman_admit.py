"""`orchkit super admit`: an outside starter's session is recorded at the start gate, or refused."""

import json
import os
import signal
import subprocess
from pathlib import Path

import pytest

from orchkit import cli, foreman, gate, paths, progress_claims, statefile, supervisor
from test_foreman_batch import listing
from test_foreman_tick import checked, configure, env, git, gone, plan  # noqa: F401  (`env` is a fixture)


@pytest.fixture
def procs(fake_proc, monkeypatch):
    monkeypatch.setenv("ORCHKIT_NOW", "1000000")
    for pid in (101, 102):
        fake_proc.add(pid, pid * 10)
    return fake_proc


def admit(name="alpha", pid=101) -> int:
    return cli.main(["super", "admit", "--name", name, "--pid", str(pid)])


def max_sessions(n: int) -> None:
    path = paths.home() / ".config" / "supespec" / "limits.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"max_sessions = {n}\n")


def test_an_admitted_process_is_recorded_and_counted(procs, capsys):
    assert admit() == 0
    assert json.loads(gate.state_file().read_text())["sessions"] == [
        {"pid": 101, "ticks": 1010, "name": "alpha", "job": None}]
    assert gate.view()["sessions"] == 1
    assert "admitted alpha" in capsys.readouterr().out


def test_refused_while_paused_and_nothing_is_queued(procs, capsys):
    assert cli.main(["super", "pause-all"]) == 0
    capsys.readouterr()
    assert admit() == 1
    assert "refused alpha: paused" in capsys.readouterr().out
    assert gate.view()["sessions"] == 0 and gate.view()["queued"] == 0


def test_refused_when_max_sessions_is_reached(procs, capsys):
    max_sessions(1)
    assert admit() == 0
    capsys.readouterr()
    assert admit("beta", 102) == 1
    assert "refused beta: 1 of 1 sessions running" in capsys.readouterr().out
    assert gate.view()["sessions"] == 1


def test_a_dead_recorded_pid_stops_counting(procs):
    max_sessions(1)
    assert admit() == 0
    procs.add(101, 9999)  # the pid now belongs to another process
    assert gate.view()["sessions"] == 0
    assert admit("beta", 102) == 0


@pytest.mark.parametrize("args", [
    ["--name", "alpha", "--pid", "555"],  # no such process
    ["--name", "alpha", "--pid", "0"],
    ["--name", "alpha", "--pid", "-1"],
    ["--name", "alpha", "--pid", "x"],
    ["--name", "a b", "--pid", "101"],
    ["--name=-alpha", "--pid", "101"],
    ["--name", "alpha"],
    ["--pid", "101"],
    ["--name", "alpha", "--pid", "101", "extra"],
])
def test_a_dead_pid_or_a_bad_name_is_usage_and_records_nothing(procs, args):
    assert cli.main(["super", "admit", *args]) == 64
    assert not gate.state_file().exists()


def test_an_unreadable_gate_file_is_broken(procs):
    gate.state_file().parent.mkdir(parents=True)
    gate.state_file().write_text("{")
    assert admit() == 2


SKIPPED = "SKIPPED p no landing steps in .supespec/orchkit.toml"


@pytest.mark.parametrize("config", [
    None,
    "[post_merge]\nsteps = []\n",
    '[post_merge]\nsteps = [{ name = "cleanup", cleanup = true }]\n',
])
def test_a_project_with_no_landing_steps_gets_no_new_session(env, capsys, config):
    proj = env.project("p", [("R1", "open", "-")], config=config)
    code, out = env.tick(capsys)
    assert code == 0 and out.splitlines() == [SKIPPED]
    assert env.runs(proj) == [] and env.claims(proj) == {}
    assert env.tick(capsys) == (0, "")  # said once


def test_a_step_beside_the_clean_up_is_a_landing_step(env, capsys):
    proj = env.project("p", [("R1", "open", "-")], config=(
        '[post_merge]\nsteps = [{ name = "test", cmd = ["true"] }, { name = "cleanup", cleanup = true }]\n'))
    _code, out = env.tick(capsys)
    assert "SKIPPED" not in out
    assert [r["plans"] for r in env.runs(proj)] == [["R1"]]


def test_runs_already_going_are_not_touched_when_the_steps_go(env, capsys):
    proj = env.project("p", [("R1", "open", "-"), ("R2", "open", "-")], touches={"R1": "a/", "R2": "b/"})
    env.tick(capsys)
    configure(proj, "[post_merge]\nsteps = []\n")
    _code, out = env.tick(capsys)
    assert out.splitlines() == [SKIPPED]
    assert [(r["plans"], r["status"]) for r in env.runs(proj)] == [(["R1"], "running")]


@pytest.mark.parametrize("path", ["_land", "_continue"])
def test_a_project_with_no_landing_steps_starts_nothing_that_would_land(env, capsys, monkeypatch, path):
    proj = env.project("p", [("R1", "open", "-")], config="[post_merge]\nsteps = []\n")
    listing(proj, land='"batch"')
    called = []
    monkeypatch.setattr(foreman, path, lambda *args: called.append(path) or (0, False, False))
    env.tick(capsys)
    assert called == []


# ---------------------------------------------------------------- only ready plans start

def rows(*ids):
    return [(i, "open", "-") for i in ids]


def unready(*ids):
    return {i: plan(i, 1) for i in ids}


def jobs(env, proj):
    return [(r["name"], r.get("plans"), r.get("filling")) for r in env.runs(proj)]


def end(proj, run):
    """The session finished and its process is gone."""
    os.killpg(run["pid"], signal.SIGKILL)
    gone(run["pid"])
    state = proj / ".scratch" / "orchkit" / "runs.json"
    data = statefile.load(state)
    for record in data["runs"]:
        if record["name"] == run["name"]:
            record["status"] = "done"
    statefile.save(state, data)


@pytest.mark.parametrize("lacks, missing", [("check", "Check line for R1.1"), ("touches", "Touches")])
def test_a_plan_that_is_not_ready_gets_one_ready_job_and_no_session(env, capsys, lacks, missing):
    proj = env.project("p", rows("R1"), plans=unready("R1"), ready=lacks != "check",
                       touches={"R1": "-"} if lacks == "touches" else None)
    code, out = env.tick(capsys)
    assert code == 0, out
    assert jobs(env, proj) == [("p-ready", None, ["R1"])]
    [run] = env.runs(proj)
    assert (run["model"], run["effort"], run["status"]) == ("sonnet", "medium", "running")
    brief = (Path(run["workspace"]) / "brief.md").read_text()
    assert f"- R1: docs/superpowers/plans/R1.md (missing: {missing})" in brief and "orchkit progress fill" in brief
    assert env.claims(proj)["R1"]["session"] == run["session_id"]
    assert env.tick(capsys) == (0, "") and len(env.runs(proj)) == 1
    end(proj, run)
    env.tick(capsys)
    env.tick(capsys)
    assert len(env.runs(proj)) == 1  # no second job for the same plans


def test_a_task_added_after_the_job_gets_a_job_of_its_own(env, capsys):
    proj = env.project("p", rows("R1"), plans=unready("R1"), ready=False)
    env.tick(capsys)
    end(proj, env.runs(proj)[0])
    (proj / "docs/superpowers/plans/R1.md").write_text(plan("R1", 2))
    git(proj, "commit", "-qam", "more")
    env.tick(capsys)
    assert [r["filling"] for r in env.runs(proj)] == [["R1"], ["R1"]]


@pytest.mark.parametrize("section", [
    "### Task 1: t\n\nDone when: it works\n",
    "### Task 1: t\n\n```\nCheck: `true`\n```\n",
    "### Task 1: t\n\nCheck: the page loads\n",
])
def test_done_when_a_fenced_line_and_bare_words_are_not_a_check(env, capsys, section):
    proj = env.project("p", rows("R1"), plans={"R1": plan("R1", 1) + "\n" + section}, ready=False)
    env.tick(capsys)
    assert jobs(env, proj) == [("p-ready", None, ["R1"])]


@pytest.mark.parametrize("line", ["Check: `true` exits 0", "**Check:** look: the header on /home", "- Check: look: page 2"])
def test_a_command_or_a_look_is_a_check(env, capsys, line):
    proj = env.project("p", rows("R1"), plans={"R1": plan("R1", 1) + f"\n### Task 1: t\n\n{line}\n"}, ready=False)
    env.tick(capsys)
    assert jobs(env, proj) == [("p-R1", ["R1"], None)]


def test_a_later_task_needs_no_check(env, capsys):
    later = plan("R1", 2).replace("| R1.2 | t |", "| R1.2 | t (Later) |") + "\n### Task 1: t\n\nCheck: `true`\n"
    proj = env.project("p", rows("R1"), plans={"R1": later}, ready=False)
    env.tick(capsys)
    assert jobs(env, proj) == [("p-R1", ["R1"], None)]


def test_the_job_prepares_up_to_three_and_takes_no_plan_slot(env, capsys):
    ids = ("R1", "R2", "R3", "R4", "R5")
    proj = env.project("p", rows(*ids), plans={**unready(*ids[1:]), "R1": plan("R1", 1) + "\n### Task 1: t\n\nCheck: `true`\n"},
                       ready=False)
    env.tick(capsys)
    assert jobs(env, proj) == [("p-R1", ["R1"], None), ("p-ready", None, ["R2", "R3", "R4"])]
    assert gate.view()["sessions"] == 2


def test_three_ready_plans_need_no_job(env, capsys):
    ids = ("R1", "R2", "R3", "R4", "R5")
    check = "\n### Task 1: t\n\nCheck: `true`\n"
    plans = {**{i: plan(i, 1) + check for i in ids[:4]}, "R5": plan("R5", 1)}
    proj = env.project("p", rows(*ids), plans=plans, ready=False, touches={i: f"{i}/" for i in ids})
    env.tick(capsys)
    assert jobs(env, proj) == [("p-R1", ["R1"], None)]


def test_the_claims_of_a_ready_job_do_not_hold_a_ready_plan_back(env, capsys):
    """R1 has no Touches, so a plan counted as worked on without them would stop every other start."""
    proj = env.project("p", rows("R1", "R2"), touches={"R1": "-"}, plans=unready("R1"))
    ctx = {"state_dir": proj / ".scratch" / "orchkit"}
    assert progress_claims.claim_for(ctx, proj, "R2", os.getpid(), paths.start_ticks(os.getpid()), "someone-else")
    env.tick(capsys)
    assert jobs(env, proj) == [("p-ready", None, ["R1"])]
    progress_claims.unclaim(ctx, "R2", os.getpid())
    env.tick(capsys)
    assert jobs(env, proj)[1:] == [("p-R2", ["R2"], None)]


@pytest.mark.parametrize("line", ["**Parked until January**", "> **Parked**: the user's call"])
def test_a_parked_page_offers_the_foreman_nothing(env, capsys, line):
    proj = env.project("p", rows("R1", "R2"), plans=unready("R2"), ready=False)
    page = proj / "progress.md"
    page.write_text(page.read_text().replace("# Progress\n", f"# Progress\n\n{line}\n"))
    git(proj, "commit", "-qam", "park")
    code, out = env.tick(capsys)
    assert code == 0 and out.splitlines() == [f"PARKED p {line}"]
    assert env.runs(proj) == [] and env.claims(proj) == {}
    assert env.tick(capsys) == (0, "")


def test_parked_further_down_the_page_parks_nothing(env, capsys):
    proj = env.project("p", rows("R1"))
    page = proj / "progress.md"
    page.write_text(page.read_text() + "\n## Notes\n\n**Parked** work\n")
    git(proj, "commit", "-qam", "note")
    env.tick(capsys)
    assert jobs(env, proj) == [("p-R1", ["R1"], None)]


def test_a_small_task_added_after_the_standing_run_ended_is_filled_before_it_starts(env, capsys):
    proj = env.project("p", rows("S"), plans={"S": plan("S", 1)})
    env.tick(capsys)
    path = proj / "docs/superpowers/plans/S.md"
    done = path.read_text().replace("| true | - | open | |", "| true | - | done 2026-12-25 | abc; true |")
    path.write_text(done)
    git(proj, "commit", "-qam", "S.1 done")
    end(proj, env.runs(proj)[0])
    env.tick(capsys)
    path.write_text(done.replace("| abc; true |\n", "| abc; true |\n| S.2 | new work | ok | - | open | |\n"))
    git(proj, "commit", "-qam", "add S.2")
    git(proj, "push", "-q", "origin", "main")
    env.tick(capsys)
    assert jobs(env, proj)[1:] == [("p-ready", None, ["S"])]


def test_an_unready_plan_whose_ready_job_filled_nothing_is_said_once(env, capsys):
    proj = env.project("p", rows("R1"), plans=unready("R1"), ready=False)
    env.tick(capsys)
    assert env.tick(capsys) == (0, "")  # the job is alive: nothing to say yet
    end(proj, env.runs(proj)[0])
    lines = [line for _ in range(3) for line in env.tick(capsys)[1].splitlines()]
    assert lines == ["NOTREADY p R1 Check line for R1.1"] and len(env.runs(proj)) == 1


def test_an_unready_plan_that_no_job_can_fill_is_said_once(env, capsys):
    """`fill` needs a task table."""
    proj = env.project("p", rows("R1"), touches={"R1": "-"}, ready=False)
    lines = [line for _ in range(3) for line in env.tick(capsys)[1].splitlines()]
    assert lines == ["NOTREADY p R1 Touches"] and env.runs(proj) == []


def test_a_held_ready_job_is_said(env, capsys):
    proj = env.project("p", rows("R1"), plans=unready("R1"), ready=False)
    env.tick(capsys)
    end(proj, env.runs(proj)[0])
    state = proj / ".scratch" / "orchkit" / "runs.json"
    data = statefile.load(state)
    data["runs"][0].update(status="held", reason="asks a question")
    statefile.save(state, data)
    assert "HELD p R1 asks a question" in env.tick(capsys)[1].splitlines()


def test_one_ready_job_runs_at_a_time(env, capsys):
    ids = ("R1", "R2", "R3", "R4", "R5")
    proj = env.project("p", rows(*ids), plans=unready(*ids), ready=False)
    env.tick(capsys)
    env.tick(capsys)
    assert jobs(env, proj) == [("p-ready", None, ["R1", "R2", "R3"])]
    branches = subprocess.run(["git", "branch", "--list", "ready/*"], cwd=proj, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, check=True).stdout.split()
    assert [b for b in branches if b.startswith("ready/")] == ["ready/1"]  # nothing was prepared for a second


def test_a_held_ready_job_does_not_hide_the_plan_sessions_own_held_line(env, capsys):
    proj = env.project("p", rows("R1"), plans=unready("R1"), ready=False)
    state = proj / ".scratch" / "orchkit" / "runs.json"

    def hold(name, reason):
        end(proj, next(r for r in env.runs(proj) if r["name"] == name))
        data = statefile.load(state)
        next(r for r in data["runs"] if r["name"] == name).update(status="held", reason=reason)
        statefile.save(state, data)
        return env.tick(capsys)[1].splitlines()

    env.tick(capsys)
    assert "HELD p R1 asks a question" in hold("p-ready", "asks a question")
    (proj / "docs" / "superpowers" / "plans" / "R1.md").write_text(checked(plan("R1", 1)))
    git(proj, "commit", "-qam", "filled")
    git(proj, "push", "-q", "origin", "main")
    env.tick(capsys)
    assert "HELD p R1 the session is stuck" in hold("p-R1", "the session is stuck")
