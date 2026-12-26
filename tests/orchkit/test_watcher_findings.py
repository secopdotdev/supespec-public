"""The watcher review's findings (docs/research/to-100/reviews/2026-12-22-watcher-review.md), one test or more each."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from orchkit import gate, jobs, paths, statefile, supervisor
from test_watch_hooks import PLUGIN, bash, batch, git, repo, spend  # noqa: F401
from test_watcher_gate import env, hook as gate_hook, spend as gate_spend  # noqa: F401


def starts(env) -> list:
    return env.calls("new-session") + env.calls("new-window")


# --- F2: one bad record does not stop the queue -------------------------------------------------------------------

def test_a_corrupt_registry_at_the_queue_head_does_not_stop_the_queue(env, tmp_path, capsys):
    other = tmp_path / "otherproj" / "runs.json"
    other.parent.mkdir()
    other.write_text("{broken")
    entry = {"registry": str(other), "name": "z", "n": 1}
    statefile.save(gate.state_file(), {"queue": [entry]})
    env.launch("alpha")
    env.cli("tick")
    assert env.run("alpha")["status"] == "running"
    assert str(other) in capsys.readouterr().err
    assert statefile.load(gate.state_file())["queue"] == [entry], "it stays queued for after the repair"


def test_a_job_record_missing_a_key_marks_that_run_broken_and_the_next_starts(env):
    env.limits(max_sessions=1)
    for name in ("alpha", "beta", "gamma"):
        env.launch(name)
    jobs.job_path(env.run("beta")["job"]).write_text('{"job": "x"}')
    env.finish_report("alpha")
    env.cli("tick")
    assert env.run("beta")["status"] == "broken" and env.run("gamma")["status"] == "running"


def test_a_registry_that_cannot_be_locked_does_not_stop_the_queue(env, tmp_path, capsys):
    blocker = tmp_path / "gone"
    blocker.write_text("a file where the registry's folder should be")
    entry = {"registry": str(blocker / "runs.json"), "name": "z", "n": 1}
    statefile.save(gate.state_file(), {"queue": [entry]})
    env.launch("alpha")
    env.cli("tick")
    assert env.run("alpha")["status"] == "running"
    assert statefile.load(gate.state_file())["queue"] == [entry], "it stays queued"


# --- F3: a failed save never leaves two sessions of one job -------------------------------------------------------

@pytest.mark.parametrize("fail_at", [1, 2])
def test_a_save_failure_around_a_queued_start_leaves_at_most_one_session(env, monkeypatch, fail_at):
    env.cli("pause-all")
    env.launch("alpha")
    real, seen, pids = statefile.save, [], []
    real_start = supervisor.start

    def started(run):
        real_start(run)
        pids.append((run["pid"], run["start_ticks"]))

    def flaky(path, data):
        if str(path).endswith("runs.json"):
            seen.append(1)
            if len(seen) == fail_at:
                raise OSError(28, "No space left on device")
        return real(path, data)

    monkeypatch.setattr(supervisor, "start", started)
    monkeypatch.setattr(statefile, "save", flaky)
    env.cli("resume-all")
    env.cli("tick")
    for _ in range(500):  # at most about 5 s, counted, not timed
        alive = [p for p in pids if _running(*p)]
        if len(alive) <= 1:
            break
        supervisor.sleep(0.01)
    assert len(alive) <= 1
    assert env.run("alpha")["status"] == ("running" if fail_at == 1 else "broken")


def _running(pid: int, ticks: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except OSError:
        return False
    return state != "Z" and paths.pid_alive(pid, ticks)


# --- F4: running work is not killed with the report ---------------------------------------------------------------

@pytest.mark.parametrize("work", [{"agents": ["a1"]}, {"testing": True}])
def test_a_session_with_running_work_is_not_closed(env, work):
    env.launch("alpha")
    run = env.run("alpha")
    jobs.update(run["job"], lambda rec: rec.update(work))
    env.finish_report("alpha", age_s=400)
    env.cli("tick")
    assert env.run("alpha")["status"] == "running" and _running(run["pid"], run["start_ticks"])
    jobs.update(run["job"], lambda rec: rec.update(agents=[], testing=False))
    env.cli("tick")
    assert env.run("alpha")["status"] == "done"


# --- F5: any edit resets the failure count ------------------------------------------------------------------------

def _fail(repo, command, **fields):
    assert bash(repo, "PreToolUse", command, **fields) == {}
    bash(repo, "PostToolUseFailure", command, error="Exit code 1", is_interrupt=False, **fields)


def test_a_bash_edit_to_an_untracked_file_counts(repo):
    (repo / "new.py").write_text("v0")
    for i in range(3):
        _fail(repo, "python3 new.py")
        (repo / "new.py").write_text(f"v{i + 1}")
    assert bash(repo, "PreToolUse", "python3 new.py") == {}


def test_an_untracked_file_rewritten_unchanged_does_not_count(repo):
    (repo / "out.log").write_text("same output")
    for _ in range(3):
        _fail(repo, "make x")
        (repo / "out.log").write_text("same output")  # a command rewriting its own log, byte for byte
    assert bash(repo, "PreToolUse", "make x").get("permissionDecision") == "deny"


def test_a_command_that_writes_a_changing_file_is_still_refused(repo):
    for i in range(3):
        assert bash(repo, "PreToolUse", "make x") == {}
        (repo / "timings.log").write_text(f"run {i}")  # written by the command itself
        bash(repo, "PostToolUseFailure", "make x", error="Exit code 1", is_interrupt=False)
    assert bash(repo, "PreToolUse", "make x").get("permissionDecision") == "deny"


@pytest.mark.parametrize("command", ["cd {other} && make", "make -C {other}"])
def test_an_edit_in_a_directory_the_command_names_counts(repo, tmp_path, command):
    other = tmp_path / "wt2"
    other.mkdir()
    git(other, "init", "-q")
    (other / "a").write_text("0")
    git(other, "add", "a")
    git(other, "commit", "-q", "-m", "x")
    command = command.format(other=other)
    for i in range(3):
        _fail(repo, command)
        (other / "a").write_text(f"{i + 1}")
    assert bash(repo, "PreToolUse", command) == {}


def test_a_bash_call_that_reports_changed_files_clears_the_counts(repo):
    for _ in range(3):
        _fail(repo, "make x")
    bash(repo, "PostToolUse", "sed -i s/a/b/ /elsewhere/f", tool_response={"bashEditDiff": {"changedFiles": ["f"]}})
    assert bash(repo, "PreToolUse", "make x") == {}


# --- F6: no false no-progress -------------------------------------------------------------------------------------

def test_closed_items_count_after_the_page_was_trimmed(repo):
    (repo / "progress.md").write_text("- [x] a\n" * 40)
    spend(1)
    batch(repo)
    (repo / "progress.md").write_text("- [x] a\n" * 5)  # archived
    spend(10)
    batch(repo)
    for n in range(6, 12):
        (repo / "progress.md").write_text("- [x] a\n" * n)
        spend(10 + (n - 5) * 7)
        assert batch(repo) == "", f"closed item {n} not seen as progress"


def test_a_late_first_cost_reading_after_commits_gives_no_note(repo):
    for i in range(3):
        git(repo, "commit", "-q", "--allow-empty", "-m", str(i))
        bash(repo, "PostToolUse", "git commit -m x", tool_response={})
        assert batch(repo) == ""
    spend(60)
    assert batch(repo) == ""
    spend(75)
    assert "$15" in batch(repo)


# --- F7: the statusline shape gives a cost ------------------------------------------------------------------------

def test_a_statusline_shaped_meter_gives_both_the_cost_and_the_plan_hold(repo, monkeypatch):
    monkeypatch.setenv("ORCHKIT_NOW", "1900000000")
    meter = gate.meter_dir()
    meter.mkdir(parents=True)
    for cost in (39.0, 40.0):
        gate.drain()  # a look: the second reading's higher cost dates it
        (meter / "s1.json").write_text(json.dumps({
            "session_id": "s1", "cost": {"total_cost_usd": cost},
            "rate_limits": {"five_hour": {"used_percentage": 96, "resets_at": 1_900_000_100}}}))
    gate.drain()
    assert gate.view()["plan_hold_until"] == 1_900_000_100
    assert jobs.refresh("alpha")["cost_usd"] == 40.0


# --- F9 and F13: queued says who starts it; one timer per project -------------------------------------------------

def test_queuing_with_no_timer_says_nothing_starts_it_by_itself(env, capsys):
    env.cli("pause-all")
    env.launch("alpha")
    assert "no timer installed" in capsys.readouterr().out
    env.cli("timer")
    unit = next(line for line in capsys.readouterr().out.splitlines() if line.endswith(".timer"))
    path = paths.home() / ".config" / "systemd" / "user" / Path(unit).name
    path.parent.mkdir(parents=True)
    path.write_text("")
    env.launch("beta")
    assert "no timer installed" not in capsys.readouterr().out


def test_each_project_gets_its_own_unit_names(tmp_path):
    def names(project):
        return [line for line in gate.units(project).splitlines() if line.startswith("# ~")]

    a, b = names(tmp_path / "a"), names(tmp_path / "b")
    assert len(a) == 2 and not set(a) & set(b)


# --- the minors ---------------------------------------------------------------------------------------------------

def test_a_hash_in_the_cwd_is_not_a_tmux_format(env):
    env.launch("x")  # creates the fake session
    odd = env.tmp / "wt-#S"
    odd.mkdir()
    assert env.cli("launch", "--name", "odd", "--workspace", str(env.tmp / "ws-odd"), "--cwd", str(odd),
                   "--brief", str(env.brief), "--model", "sonnet", "--effort", "high") == 0
    call = starts(env)[-1]
    assert call[call.index("-c") + 1] == str(env.tmp / "wt-##S")


def test_a_queued_run_whose_cwd_is_gone_is_broken_not_started_elsewhere(env):
    env.cli("pause-all")
    env.launch("alpha")
    shutil.rmtree(env.worktree("alpha"))
    env.cli("resume-all")
    assert env.run("alpha")["status"] == "broken" and starts(env) == []


def test_release_refuses_while_the_old_session_is_still_running(env, monkeypatch):
    env.launch("alpha")
    run = env.run("alpha")
    for usd in (15, 30):
        gate_spend(run, usd)
        gate_hook("PostToolBatch", run)
    env.cli("tick")
    monkeypatch.setattr(supervisor, "RELEASE_WAIT_S", 0.0)
    with monkeypatch.context() as patch:
        patch.setattr(supervisor.os, "killpg", lambda *a: None)  # SIGTERM ignored
        assert env.launch("alpha", "--release") == 1
    assert env.run("alpha")["n"] == 1 and jobs.refresh(run["job"])["parked"]


def test_a_queued_run_keeps_the_config_it_was_launched_with(env, monkeypatch):
    env.cli("pause-all")
    monkeypatch.setenv("ORCHKIT_CONFIG", "/project-a/orchkit.toml")
    env.launch("alpha")
    monkeypatch.setenv("ORCHKIT_CONFIG", "/project-b/orchkit.toml")
    env.cli("resume-all")
    assert "ORCHKIT_CONFIG=/project-a/orchkit.toml" in starts(env)[-1]


def test_both_api_credentials_are_removed_from_the_session(env):
    env.launch("alpha")
    call = starts(env)[-1]
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        assert call[call.index(name) - 1] == "-u"


def test_the_hook_stays_silent_when_orchkit_cannot_be_imported(tmp_path):
    lone = tmp_path / "a" / "b" / "c" / "orchkit-watch.py"
    lone.parent.mkdir(parents=True)
    shutil.copy(PLUGIN / "orchkit" / "templates" / "hooks" / "orchkit-watch.py", lone)
    done = subprocess.run([sys.executable, "-I", str(lone)], input='{"session_id": "s1"}', capture_output=True,
                          text=True, timeout=60)
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")
