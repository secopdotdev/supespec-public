"""How the foreman's runs end: landed, started again, held, or waiting on the user (fake claude, tmux)."""
import json
import os
import signal
from pathlib import Path

from test_foreman_tick import brief, env, git, index  # noqa: F401  (`env` is a fixture)

from orchkit import cli, foreman, gate, paths, statefile, supervisor


def registry(project) -> Path:
    return project / ".scratch" / "orchkit" / "runs.json"


def edit(project, **fields):
    data = statefile.load(registry(project))
    data["runs"][-1].update(fields)
    statefile.save(registry(project), data)


def gone(pid):
    for _ in range(100000):  # counted, not timed: it is not this process's child, so init reaps it
        try:
            if Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                return True
        except OSError:
            return True
        os.sched_yield()
    return False


def end(run, report="MERGED abc1234\n"):
    """The session reports, shows its live check and exits."""
    project = Path(run["cwd"]).parents[2]
    data = statefile.load(registry(project))  # a file written at once may carry a stamp just before the start
    for record in data["runs"]:
        if record["session_id"] == run["session_id"]:
            record.update(started_at=0, job_since=0)
    statefile.save(registry(project), data)
    workspace = Path(run["workspace"])
    (workspace / "validated.md").write_text("Command: true\nOutput: ok\n")
    (workspace / "orch-done.md").write_text(report)
    os.killpg(run["pid"], signal.SIGKILL)
    assert gone(run["pid"])


def write_index(project, *rows):
    (project / "progress.md").write_text(index(*rows))
    git(project, "add", "progress.md")
    git(project, "commit", "-q", "-m", "index")


def land(project, ident, *rows):
    """The finished plan leaves the index for the done page, as `progress land` does it, and is pushed."""
    (project / "progress.md").write_text(index(*rows))
    done = project / "docs" / "progress-done.md"
    done.write_text(f"| ID | Plan | Date | State | Proof |\n|---|---|---|---|---|\n| {ident} | x | 2026-12-23 | done | ok |\n")
    git(project, "add", "progress.md", "docs/progress-done.md")
    git(project, "commit", "-q", "-m", "land")
    git(project, "push", "-q", "origin", "HEAD:main")


def told(out):
    return [line for line in out.splitlines() if line.startswith(("DONE ", "HELD ", "WAITING "))]


def log():
    path = foreman.lock_path().with_name("foreman.log")
    return path.read_text().splitlines() if path.exists() else []


def test_a_landed_plan_is_closed_with_one_done_line(env, capsys):
    proj = env.project("p", [("R1", "open", "-")])
    env.tick(capsys)
    [run] = env.runs(proj)
    land(proj, "R1")
    lines = [told(env.tick(capsys)[1]) for _ in range(2)]
    assert lines == [["DONE p R1"], []]
    assert paths.pid_alive(run["pid"], run["start_ticks"])  # it gets one timer period to finish its report
    edit(proj, landed_at=0)
    assert told(env.tick(capsys)[1]) == []
    assert gone(run["pid"])
    [run] = env.runs(proj)
    assert (run["status"], run["landed"]) == ("done", True)
    assert log() == ["DONE p R1"]


def test_a_landed_plan_whose_session_died_is_not_resumed(env, capsys):
    proj = env.project("p", [("R1", "open", "-"), ("R2", "open", "-")])
    env.tick(capsys)
    [run] = env.runs(proj)
    land(proj, "R1", ("R2", "open", "-"))
    os.killpg(run["pid"], signal.SIGKILL)
    assert gone(run["pid"])
    assert told(env.tick(capsys)[1]) == ["DONE p R1"]
    assert [(r["plans"], r["status"]) for r in env.runs(proj)] == [(["R1"], "done"), (["R2"], "running")]


def test_two_runs_without_progress_hold_the_plan_and_the_next_starts(env, capsys):
    proj = env.project("p", [("R1", "open", "-"), ("R2", "open", "-")])
    env.tick(capsys)
    end(env.runs(proj)[-1])
    assert told(env.tick(capsys)[1]) == []  # ended with its plan open: started again
    first, second = env.runs(proj)
    assert (second["name"], second["n"], second["plans"], second["status"]) == ("p-R1", 2, ["R1"], "running")
    assert second["session_id"] != first["session_id"]
    end(second)
    assert told(env.tick(capsys)[1]) == ["HELD p R1 2 runs in a row with no progress"]
    assert [(r["plans"], r["status"]) for r in env.runs(proj) if "plans" in r][1:] == [(["R1"], "held"), (["R2"], "running")]
    assert told(env.tick(capsys)[1]) == []
    assert log() == ["HELD p R1 2 runs in a row with no progress"]


def test_a_released_plan_is_still_the_foremans(env, capsys):
    proj = env.project("p", [("R1", "open", "-"), ("R2", "open", "-")])
    env.tick(capsys)
    run = env.runs(proj)[-1]
    os.killpg(run["pid"], signal.SIGKILL)
    assert gone(run["pid"])
    edit(proj, status="held", reason="crashed again")
    env.tick(capsys)
    end([r for r in env.runs(proj) if "plans" in r][-1])  # R2 ends; it is started again, so R1's release is next
    [look] = [r for r in env.runs(proj) if r.get("triage")]
    end(look)  # it holds R1 while it looks
    os.chdir(proj)
    released = env.runs(proj)[0]
    assert cli.main(["super", "launch", "--name", "p-R1", "--release", "--brief", released["brief"], "--workspace",
                     released["workspace"], "--cwd", released["cwd"], "--model", "sonnet", "--effort", "medium"]) == 0
    before = len(env.runs(proj))
    env.tick(capsys)
    assert len(env.runs(proj)) == before  # the released run is going: nothing starts beside it


def test_a_report_that_names_a_blocker_holds_the_plan(env, capsys):
    proj = env.project("p", [("R1", "open", "-")])
    env.tick(capsys)
    end(env.runs(proj)[-1], "BLOCKED no key\n")
    lines = [told(env.tick(capsys)[1]) for _ in range(2)]
    assert lines == [["HELD p R1 report: BLOCKED no key; after you answer: super launch --release"], []]
    assert len(env.runs(proj)) == 1


def test_a_waiting_row_writes_one_line(env, capsys):
    proj = env.project("p", [("R1", "waiting you", "-")])
    (proj / "docs" / "superpowers" / "plans" / "R1.md").write_text(
        "# R1\n\n## Requirement\n\nx\n\n## Tasks\n\n| ID | Task | Done when | Needs | State | Proof |\n"
        "|---|---|---|---|---|---|\n| R1.1 | a | b | - | waiting you | |\n\n### Task 1: a\n"
        "Waiting on you: Which colour? Pick: blue\n")
    lines = [told(env.tick(capsys)[1]) for _ in range(2)]
    assert lines == [["WAITING p R1 Which colour?"], []]
    assert env.runs(proj) == [] and log() == ["WAITING p R1 Which colour?"]


def test_status_all_shows_every_project_and_the_foremans_lines(env, capsys):
    env.project("a", [("R1", "open", "-")], priority=1)
    env.project("b", [("R2", "waiting you", "-")], priority=2)
    env.tick(capsys)
    capsys.readouterr()
    assert cli.main(["super", "status", "--all"]) == 0
    out = capsys.readouterr().out
    assert out.index("a a-R1 running") < out.index("WAITING b R2")


def triages(env, proj):
    return [r for r in env.runs(proj) if r.get("triage")]


def hold_r1(env, capsys, rows=(("R1", "open", "-"), ("R2", "open", "-")), **kwargs):
    """Two runs of R1 end without progress; the tick after the second holds it."""
    proj = env.project("p", list(rows), **kwargs)
    env.tick(capsys)
    end(env.runs(proj)[-1])
    env.tick(capsys)
    end(env.runs(proj)[-1])
    env.tick(capsys)
    return proj


def test_a_held_plan_gets_one_triage_session_and_the_next_starts_in_the_same_tick(env, capsys):
    proj = hold_r1(env, capsys)
    held, look, after = env.runs(proj)[1:]
    assert (held["status"], after["plans"], after["status"]) == ("held", ["R2"], "running")
    assert (look["name"], look["triage"], look["model"], look["effort"], look["status"]) == (
        "p-R1-triage", ["R1"], "sonnet", "medium", "running")
    assert "plans" not in look and look["cwd"] == held["cwd"] and look["workspace"] != held["workspace"]
    assert paths.pid_alive(look["pid"], look["start_ticks"])
    assert env.claims(proj)["R1"]["session"] == look["session_id"]
    text = brief(look)
    for said in ("R1: docs/superpowers/plans/R1.md", "docs/handoffs/", "progress add --from", "progress order",
                 "progress wait", "Change no code"):
        assert said in text, said
    assert "{" not in text
    for _ in range(2):
        env.tick(capsys)
    assert [r["session_id"] for r in triages(env, proj)] == [look["session_id"]]


def test_a_plan_held_again_gets_no_second_triage(env, capsys):
    proj = hold_r1(env, capsys, touches={"R2": "b/"})  # apart, or R1 could not be released beside R2's session
    [look] = triages(env, proj)
    end(look)
    env.tick(capsys)
    os.chdir(proj)
    released = [r for r in env.runs(proj) if r["name"] == "p-R1"][-1]
    assert cli.main(["super", "launch", "--name", "p-R1", "--release", "--brief", released["brief"], "--workspace",
                     released["workspace"], "--cwd", released["cwd"], "--model", "sonnet", "--effort", "medium"]) == 0
    again = [r for r in env.runs(proj) if r["name"] == "p-R1"][-1]
    os.killpg(again["pid"], signal.SIGKILL)
    assert gone(again["pid"])
    data = statefile.load(registry(proj))
    for record in data["runs"]:
        if record["session_id"] == again["session_id"]:
            record.update(status="held", reason="2 runs in a row with no progress")
    statefile.save(registry(proj), data)
    for _ in range(2):
        env.tick(capsys)
    assert len(triages(env, proj)) == 1


def test_triage_counts_toward_the_gate(env, capsys):
    env.limits(max_sessions=1)
    proj = hold_r1(env, capsys)
    assert [r.get("plans") or r["triage"] for r in env.runs(proj)] == [["R1"], ["R1"], ["R1"]]
    [look] = triages(env, proj)
    assert [s["job"] for s in json.loads(gate.state_file().read_text())["sessions"]] == [look["job"]]


def test_a_plan_another_session_holds_gets_no_triage(env, capsys):
    proj = env.project("p", [("R1", "open", "-")])
    env.tick(capsys)
    run = env.runs(proj)[-1]
    os.killpg(run["pid"], signal.SIGKILL)
    assert gone(run["pid"])
    edit(proj, status="held", reason="claimed by another session")
    env.tick(capsys)
    assert triages(env, proj) == []


def test_a_triage_question_is_said_with_how_to_go_on(env, capsys):
    two = ("# R1\n\n## Tasks\n\n| ID | Task | Done when | Needs | State | Proof |\n|---|---|---|---|---|---|\n"
           "| R1.1 | a | b | - | open | |\n| R1.2 | a | b | - | open | |\n\n### Task 1: a\n\n### Task 2: b\n")
    proj = hold_r1(env, capsys, plans={"R1": two})
    [look] = triages(env, proj)
    plan_file = Path(look["cwd"]) / "docs" / "superpowers" / "plans" / "R1.md"
    plan_file.write_text(two.replace("| R1.1 | a | b | - | open |", "| R1.1 | a | b | - | waiting you |")
                         .replace("### Task 1: a\n", "### Task 1: a\nWaiting on you: Which colour? Pick: blue\n"))
    lines = [told(env.tick(capsys)[1]) for _ in range(2)]
    assert lines == [["WAITING p R1 Which colour?; after you answer: super launch --release"], []]


def test_a_triage_at_a_usage_limit_stops_every_start(env, capsys):
    proj = hold_r1(env, capsys, rows=(("R1", "open", "-"),))
    [look] = triages(env, proj)
    os.killpg(look["pid"], signal.SIGKILL)
    assert gone(look["pid"])
    data = statefile.load(registry(proj))
    data["runs"][-1].update(status="limited", usage_limit=True, next_attempt_at=paths.now() + 3600)
    statefile.save(registry(proj), data)
    write_index(proj, ("R1", "open", "-"), ("R2", "open", "-"))
    git(proj, "push", "-q", "origin", "HEAD:main")
    env.tick(capsys)
    assert len(env.runs(proj)) == 3


def test_a_release_is_refused_beside_a_running_plan_on_the_same_paths(env, capsys):
    proj = env.project("p", [("R1", "open", "-"), ("R2", "open", "-")], touches={"R1": "a/", "R2": "a/x.py"})
    env.tick(capsys)
    run = env.runs(proj)[-1]
    os.killpg(run["pid"], signal.SIGKILL)
    assert gone(run["pid"])
    edit(proj, status="blocked", reason="report: BLOCKED no key")
    env.tick(capsys)
    assert [r["plans"] for r in env.runs(proj)] == [["R1"], ["R2"]]
    os.chdir(proj)
    args = [x for k in ("name", "workspace", "cwd", "brief", "model", "effort") for x in (f"--{k}", run[k])]
    capsys.readouterr()
    assert cli.main(["super", "launch", *args, "--release"]) == 1
    assert "R2 has a session on the same paths as R1" in capsys.readouterr().err
    assert len(env.runs(proj)) == 2


def test_an_unreadable_job_record_keeps_a_landed_window(env, capsys, monkeypatch):
    proj = env.project("p", [("R1", "open", "-")])
    env.tick(capsys)
    [run] = env.runs(proj)
    monkeypatch.setattr(supervisor, "job_state", lambda _run: None)
    edit(proj, started_at=0)
    land(proj, "R1")
    env.limits(timer_minutes=1)
    path = registry(proj)
    data = statefile.load(path)
    data["runs"][-1]["landed_at"] = 1
    statefile.save(path, data)
    out = env.tick(capsys)[1] + env.tick(capsys)[1]
    assert paths.pid_alive(run["pid"], run["start_ticks"])
    assert out.count("HELD p R1 its job record cannot be read") == 1
