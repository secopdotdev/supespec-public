import json
import os
import subprocess
import sys
import threading

import pytest

from orchkit import config, statefile, sweep, warn  # warn at import: test_cli plants modules later

NOW = 2_000_000
BTIME = 1_000_000
TICKS = os.sysconf("SC_CLK_TCK")
HOUR = 3600
SUMMARY = "sweep: 0 changes, {n} checks unchanged, 0 broken, idle n/a"
BUILTIN = 20  # procs keepfile task_outputs stuck_waits blocked_shell sessions subagents runaway memory merges idle long_jobs runs post_merge dirty_worktrees disk_budget vendored trailers outside_root layout


def git(repo, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
        cwd=repo, check=True, capture_output=True,
    )


@pytest.fixture
def env(tmp_path, monkeypatch, toolkit_root):
    proc = tmp_path / "proc"
    proc.mkdir()
    (proc / "stat").write_text(f"cpu 1\nbtime {BTIME}\n")
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal: 67108864 kB\nMemAvailable: 33554432 kB\n")
    monkeypatch.setenv("ORCHKIT_PROC_DIR", str(proc))
    monkeypatch.setenv("ORCHKIT_MEMINFO", str(meminfo))
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # no real ~/.claude/sessions
    (tmp_path / "tmp").mkdir()
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tmp"))  # outside_root reads this, never the real /tmp
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "a").write_text("1")
    git(repo, "add", "a")
    git(repo, "commit", "-q", "-m", "first")
    state = tmp_path / "state"
    state.mkdir()
    cfg = config.defaults()
    cfg["sweep"]["idle"] = "none"
    cfg["supervisor"]["claude_bin"] = str(tmp_path / "no-such-claude")  # never the real `claude agents`
    cfg["sweep"]["task_outputs"] = str(tmp_path / "tasks" / "*.output")
    cfg["sweep"]["long_jobs"] = []
    cfg["project"]["state_dir"] = str(state)

    class Env:
        pass

    e = Env()
    e.tmp, e.proc, e.repo, e.state, e.cfg, e.toolkit = tmp_path, proc, repo, state, cfg, toolkit_root
    e.ctx = {"cfg": cfg, "budget_s": 120, "repo_root": repo, "state_dir": state}

    def add(pid, age_s, argv):
        d = proc / str(pid)
        d.mkdir(exist_ok=True)
        ticks = int((NOW - age_s - BTIME) * TICKS)
        tail = " ".join(["1"] + ["0"] * 17 + [str(ticks)] + ["0"] * 10)
        (d / "stat").write_text(f"{pid} ({argv[0]}) S {tail}\n")
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")

    def drop(pid):
        for f in (proc / str(pid)).iterdir():
            f.unlink()
        (proc / str(pid)).rmdir()

    e.add, e.drop = add, drop
    return e


def run(env, *flags, capsys):
    code = sweep.main(list(flags), env.ctx)
    return code, capsys.readouterr().out


def test_first_run_reports_everything_exit_1(env, capsys):
    env.add(10, 2 * HOUR, ["sleep", "999"])
    code, out = run(env, capsys=capsys)
    assert code == 1
    assert "+ proc 10 2h00m sleep 999" in out
    assert "+ memory mem_total" in out
    assert out.rstrip().splitlines()[-1].startswith("sweep: ")


def test_second_identical_run_is_one_line_exit_0(env, capsys):
    env.add(10, 2 * HOUR, ["sleep", "999"])
    run(env, capsys=capsys)
    code, out = run(env, capsys=capsys)
    assert code == 0
    lines = out.strip().splitlines()
    assert len(lines) == 1 and lines[0].startswith("sweep: 0 changes, ")
    assert lines[0].endswith(" 0 broken, idle n/a")
    assert "checks unchanged" in lines[0]


def test_unchanged_count_covers_every_check(env, capsys):
    run(env, capsys=capsys)
    _code, out = run(env, capsys=capsys)
    assert out.strip() == SUMMARY.format(n=BUILTIN)


def test_added_changed_removed_lines(env, capsys):
    env.add(10, 2 * HOUR, ["sleep", "999"])
    env.add(11, 2 * HOUR, ["old", "thing"])
    run(env, capsys=capsys)
    env.drop(11)
    env.add(12, 2 * HOUR, ["new", "thing"])
    env.add(10, 2 * HOUR, ["sleep", "1000"])
    code, out = run(env, capsys=capsys)
    assert code == 1
    lines = out.splitlines()
    assert any(line.startswith("+ proc 12 ") for line in lines)
    assert any(line.startswith("- proc 11") for line in lines)
    assert any(line.startswith("~ proc 10 ") and "sleep 1000" in line for line in lines)
    assert "sweep: 3 changes, " in out


def test_age_growth_alone_is_not_a_change(env, capsys, monkeypatch):
    env.add(10, 2 * HOUR, ["sleep", "999"])
    run(env, capsys=capsys)
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW + 900))
    code, out = run(env, capsys=capsys)
    assert code == 0, out


def test_broken_check_every_run_exit_2_and_others_still_run(env, capsys):
    (env.state / "runs.json").write_text("{nope")
    env.add(10, 2 * HOUR, ["sleep", "999"])
    code, out = run(env, capsys=capsys)
    assert code == 2
    assert "BROKEN runs: " in out and "+ proc 10" in out
    code2, out2 = run(env, capsys=capsys)
    assert code2 == 2
    assert "BROKEN runs: " in out2
    assert "+ " not in out2 and "- " not in out2
    assert "1 broken" in out2


def test_broken_check_keeps_its_old_findings(env, capsys):
    env.add(10, 2 * HOUR, ["sleep", "999"])
    run(env, capsys=capsys)
    (env.state / "runs.json").write_text("{nope")
    env.cfg["sweep"]["ignore_procs"] = []
    run(env, capsys=capsys)
    saved = statefile.load(env.state / "sweep.json")
    assert "10" in saved["checks"]["procs"]


def test_checks_that_ran_before_the_break_are_not_removed(env, capsys, monkeypatch):
    # a check that starts failing must not print "- ..." for everything it held
    (env.state / "runs.json").write_text(json.dumps({"runs": [{"name": "p", "n": 1, "status": "running"}]}))
    run(env, capsys=capsys)
    (env.state / "runs.json").write_text("{nope")
    _code, out = run(env, capsys=capsys)
    assert "- run" not in out


def test_full_prints_every_finding(env, capsys):
    env.add(10, 2 * HOUR, ["sleep", "999"])
    run(env, capsys=capsys)
    code, out = run(env, "--full", capsys=capsys)
    assert code == 0
    assert "proc 10 2h00m sleep 999" in out and "memory mem_total" in out


def test_json_is_one_object(env, capsys):
    env.add(10, 2 * HOUR, ["sleep", "999"])
    code, out = run(env, "--json", capsys=capsys)
    data = json.loads(out)
    assert code == 1 and data["exit"] == 1
    assert any(c["check"] == "procs" and c["op"] == "+" and c["key"] == "10" for c in data["changes"])
    assert data["broken"] == [] and data["idle"] == "n/a"


def test_unknown_flag_is_usage(env, capsys):
    assert sweep.main(["--nope"], env.ctx) == 64


def test_post_merge_pending_prints_every_sweep(env, capsys):
    (env.state / "post-merge.json").write_text(json.dumps({"branches": {
        "feat": {"status": "pending", "pending_step": "worker", "steps": {}}}}))
    for _ in range(2):
        code, out = run(env, capsys=capsys)
        assert code == 1
        assert "post-merge feat PENDING worker" in out


def test_merges_new_merge_is_reported_once(env, capsys):
    run(env, capsys=capsys)
    git(env.repo, "checkout", "-q", "-b", "f")
    (env.repo / "f").write_text("f")
    git(env.repo, "add", "f")
    git(env.repo, "commit", "-q", "-m", "work")
    git(env.repo, "checkout", "-q", "main")
    git(env.repo, "merge", "-q", "--no-ff", "-m", "merge f", "f")
    code, out = run(env, capsys=capsys)
    assert code == 1 and "+ merge " in out and "merge f" in out
    code2, _ = run(env, capsys=capsys)
    assert code2 == 0


def test_plugin_findings_are_diffed_and_failure_is_broken(env, capsys):
    env.cfg["sweep"]["checks"] = [
        {"name": "good", "cmd": ["printf", "k\tv\n"], "timeout_s": 5},
        {"name": "bad", "cmd": ["sh", "-c", "exit 4"], "timeout_s": 5},
    ]
    code, out = run(env, capsys=capsys)
    assert code == 2
    assert "+ good k v" in out
    assert "BROKEN bad: " in out and "exit 4" in out


def test_a_broken_check_does_not_advance_its_stored_state(env, capsys):
    env.state.joinpath("sweep.json").write_text(
        json.dumps({"checks": {}, "meta": {"merges_seen": "0" * 40}}))
    for _ in range(2):
        code, out = run(env, capsys=capsys)
        assert code == 2 and "BROKEN merges: " in out and "1 broken" in out


def test_never_signals(env, capsys, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("signal sent")

    monkeypatch.setattr(os, "kill", boom)
    monkeypatch.setattr(os, "killpg", boom)
    env.add(10, 2 * HOUR, ["bash", "-c", "until pgrep x; do sleep 5; done"])
    code, out = run(env, capsys=capsys)
    assert code == 1 and "+ stuck 10 " in out


def test_never_calls_pgrep(env, capsys, monkeypatch):
    bindir = env.tmp / "bin"
    bindir.mkdir()
    marker = env.tmp / "pgrep-called"
    stub = bindir / "pgrep"
    stub.write_text(f"#!/bin/sh\necho called > {marker}\nexit 1\n")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    run(env, capsys=capsys)
    assert not marker.exists()


def test_idle_command_with_non_utf8_output_is_broken_not_a_crash(env, capsys):
    env.cfg["sweep"]["idle"] = "command"
    env.cfg["sweep"]["idle_cmd"] = ["printf", "\\377\\n"]
    env.add(10, 2 * HOUR, ["sleep", "999"])
    code, out = run(env, capsys=capsys)
    assert code == 2
    assert "BROKEN idle: " in out and "+ proc 10" in out


def test_idle_bucket_in_summary_is_not_a_change(env, capsys):
    env.cfg["sweep"]["idle"] = "command"
    env.cfg["sweep"]["idle_cmd"] = ["printf", "42\\n"]
    run(env, capsys=capsys)
    code, out = run(env, capsys=capsys)
    assert code == 0 and out.strip().endswith("0 broken, idle >30")


def test_idle_is_skipped_when_it_cannot_finish_inside_the_budget(env, capsys):
    marker = env.tmp / "idle-ran"
    env.cfg["sweep"]["idle"] = "command"
    env.cfg["sweep"]["idle_cmd"] = ["sh", "-c", f"echo x > {marker}; echo 5"]
    env.ctx["budget_s"] = 10
    code, out = run(env, capsys=capsys)
    assert code == 2
    assert "BROKEN idle: " in out and "budget" in out
    assert not marker.exists()


def test_plugin_is_capped_by_the_budget(env, capsys):
    env.cfg["sweep"]["checks"] = [{"name": "slow", "cmd": ["sleep", "30"], "timeout_s": 600}]
    env.ctx["budget_s"] = 4
    code, out = run(env, capsys=capsys)  # returns promptly: the sleep is cut off at the budget
    assert code == 2 and "BROKEN slow: " in out and "timed out" in out


def test_checks_after_the_budget_is_gone_are_broken_not_run(env, capsys):
    env.cfg["sweep"]["checks"] = [{"name": "late", "cmd": ["true"], "timeout_s": 5}]
    env.ctx["budget_s"] = 1
    code, out = run(env, capsys=capsys)
    assert code == 2 and "BROKEN late: " in out and "budget" in out


# parallel sweeps

def write_config(env):
    path = env.tmp / "orchkit.toml"
    path.write_text(
        f'[project]\nstate_dir = "{env.state}"\n[supervisor]\nclaude_bin = "{env.tmp}/no-such-claude"\n'
        f'[sweep]\nidle = "none"\n'
        f'task_outputs = "{env.tmp}/tasks/*.output"\nlong_jobs = []\n'
    )
    return path


def spawn(env, cfgfile):
    e = dict(os.environ, PYTHONPATH=str(env.toolkit))
    return subprocess.Popen(
        [sys.executable, "-m", "orchkit", "--config", str(cfgfile), "sweep"],
        cwd=env.repo, env=e, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )


def test_a_sweep_waits_on_the_lock(env):
    cfgfile = write_config(env)
    with statefile.locked(env.state / "sweep.json"):
        child = spawn(env, cfgfile)
        with pytest.raises(subprocess.TimeoutExpired):
            child.communicate(timeout=1.5)
    out, err = child.communicate(timeout=60)
    assert child.returncode == 1, err
    assert out.strip().splitlines()[-1].startswith("sweep: ")


def test_parallel_sweeps_leave_valid_state(env):
    cfgfile = write_config(env)
    kids = [spawn(env, cfgfile) for _ in range(3)]
    results = [k.communicate(timeout=100) for k in kids]
    assert sorted(k.returncode for k in kids) == [0, 0, 1], results
    data = json.loads((env.state / "sweep.json").read_text())
    assert "checks" in data


def test_busy_lock_past_the_wait_is_broken(env, capsys, monkeypatch):
    monkeypatch.setattr(sweep, "LOCK_WAIT_FRACTION", 0.0)
    with statefile.locked(env.state / "sweep.json"):
        code = sweep.main([], env.ctx)
    assert code == 2
    assert "lock" in capsys.readouterr().err


# machine-wide ledger, tiers, standing line, first-sweep cap

LOOP = ["bash", "-c", "until pgrep x; do sleep 5; done"]


def ledger_lines(env):
    path = env.tmp / "ledger" / "findings.jsonl"
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def other_project(env, name):
    repo = env.tmp / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "a").write_text("1")
    git(repo, "add", "a")
    git(repo, "commit", "-q", "-m", "first")
    state = env.tmp / f"{name}-state"
    state.mkdir()
    cfg = copy_cfg(env.cfg)
    cfg["project"]["state_dir"] = str(state)
    return {"cfg": cfg, "budget_s": 120, "repo_root": repo, "state_dir": state}


def copy_cfg(cfg):
    return json.loads(json.dumps(cfg))


def test_tier_crossing_reprints_once_per_tier(env, capsys, monkeypatch):
    env.add(10, 31 * 60, LOOP)
    _code, out = run(env, capsys=capsys)
    assert "+ stuck 10 " in out and "^ " not in out
    seen_at = {}
    for age in (45, 59, 60, 61, 120, 239, 240, 241, 1000, 1440, 1441, 2000):
        monkeypatch.setenv("ORCHKIT_NOW", str(NOW + (age - 31) * 60))
        _code, out = run(env, capsys=capsys)
        seen_at[age] = [ln for ln in out.splitlines() if ln.startswith("^ ")]
    printed = [a for a, lines in seen_at.items() if lines]
    assert printed == [60, 240, 1440]
    assert all(len(lines) == 1 and lines[0].startswith("^ stuck 10 ") for lines in seen_at.values() if lines)
    assert statefile.load(env.state / "sweep.json")["meta"]["tiers"] == {"10:%d:F2" % tick_of(env, 10): 3}


def tick_of(env, pid):
    text = (env.proc / str(pid) / "stat").read_text()
    return int(text.rsplit(")", 1)[1].split()[19])


def test_entity_first_seen_already_in_a_higher_tier_does_not_reprint(env, capsys):
    env.add(10, 2 * HOUR, LOOP)
    _code, out = run(env, capsys=capsys)
    assert "+ stuck 10 " in out and "^ " not in out
    _code, out = run(env, capsys=capsys)
    assert "^ " not in out


def test_standing_line_while_unresolved(env, capsys):
    env.add(10, 90 * 60, LOOP)
    env.add(11, 40 * 60, LOOP)
    run(env, capsys=capsys)
    code, out = run(env, capsys=capsys)
    assert code == 1
    assert "STANDING stuck: 2 unresolved, oldest 1h30m" in out.splitlines()
    env.drop(10)
    env.drop(11)
    code, out = run(env, capsys=capsys)
    assert "STANDING" not in out
    code, out = run(env, capsys=capsys)
    assert code == 0


def test_seen_is_recorded_once_and_reused_pid_is_a_new_key(env, capsys):
    env.add(10, 40 * 60, LOOP)
    run(env, capsys=capsys)
    run(env, capsys=capsys)
    assert [r["kind"] for r in ledger_lines(env)] == ["seen"]
    first_key = ledger_lines(env)[0]["key"]
    env.drop(10)
    run(env, capsys=capsys)
    env.add(10, 36 * 60, LOOP)  # same pid, later start time
    run(env, capsys=capsys)
    keys = [r["key"] for r in ledger_lines(env) if r["kind"] == "seen"]
    assert len(keys) == 2 and keys[0] == first_key and keys[1] != first_key


def test_resolved_written_only_by_owning_project(env, capsys):
    env.add(10, 40 * 60, LOOP)
    run(env, capsys=capsys)
    other = other_project(env, "repo2")
    sweep.main([], other)
    capsys.readouterr()
    assert [r["kind"] for r in ledger_lines(env)] == ["seen"]  # one seen across two projects
    env.drop(10)
    sweep.main([], other)
    capsys.readouterr()
    assert [r["kind"] for r in ledger_lines(env)] == ["seen"]  # the non-owner never resolves
    run(env, capsys=capsys)
    kinds = [r["kind"] for r in ledger_lines(env)]
    assert kinds == ["seen", "resolved"]
    assert ledger_lines(env)[1]["project"] == str(env.repo)


def test_vanished_entity_of_a_broken_check_is_not_resolved(env, capsys, monkeypatch):
    env.add(10, 40 * 60, LOOP)
    run(env, capsys=capsys)
    monkeypatch.setattr(sweep.stuck_waits, "run", lambda ctx: (_ for _ in ()).throw(RuntimeError("boom")))
    code, out = run(env, capsys=capsys)
    assert code == 2 and "BROKEN stuck_waits: boom" in out
    assert [r["kind"] for r in ledger_lines(env)] == ["seen"]
    assert "STANDING stuck: 1 unresolved" in out


def test_first_sweep_capped_oldest_first_and_second_sweep_silent(env, capsys):
    for i in range(25):
        env.add(100 + i, 3 * HOUR + i * 60, ["sleep", str(i)])
    for i in range(5):
        env.add(200 + i, 40 * 60 + i, LOOP)
    code, out = run(env, capsys=capsys)
    lines = out.splitlines()
    adds = [ln for ln in lines if ln.startswith("+ proc ") or ln.startswith("+ stuck ")]
    assert code == 1 and len(adds) == 20
    pids = [int(ln.split()[2]) for ln in adds]
    assert pids == [124 - i for i in range(20)]  # oldest first
    assert "... 10 more (procs 5, stuck 5)" in lines
    code2, out2 = run(env, capsys=capsys)
    assert "+ proc" not in out2 and "+ stuck" not in out2 and "more (" not in out2
    assert len(ledger_lines(env)) == 5  # every stuck wait is recorded, shown or not


def test_cap_leaves_a_short_first_sweep_alone(env, capsys):
    for i in range(3):
        env.add(100 + i, 3 * HOUR, ["sleep", str(i)])
    _code, out = run(env, capsys=capsys)
    assert out.count("+ proc ") == 3 and "more (" not in out


def test_ledger_error_is_broken_and_other_checks_still_report(env, capsys, monkeypatch):
    blocker = env.tmp / "not-a-dir"
    blocker.write_text("x")
    monkeypatch.setenv("ORCHKIT_LEDGER_DIR", str(blocker / "sub"))
    env.add(10, 40 * 60, LOOP)
    env.add(11, 2 * HOUR, ["sleep", "999"])
    code, out = run(env, capsys=capsys)
    assert code == 2
    assert "BROKEN ledger: " in out and "+ proc 11 " in out and "+ stuck 10 " in out
    assert "1 broken" in out


def test_json_carries_standing_and_more(env, capsys):
    env.add(10, 40 * 60, LOOP)
    _code, out = run(env, "--json", capsys=capsys)
    data = json.loads(out)
    assert data["standing"] == ["STANDING stuck: 1 unresolved, oldest 40m"]
    assert data["more"] == "" and data["ladder"] == []


def test_ladder_lines_are_empty_without_entities(env):
    assert sweep._ladder_lines({}, {}, 0) == []


def agents_stub(env, records):
    out = env.tmp / "agents-out.json"
    out.write_text(json.dumps(records))
    stub = env.tmp / "claude-stub"
    stub.write_text(f"#!/bin/sh\ncat {out}\n")
    stub.chmod(0o755)
    env.cfg["supervisor"]["claude_bin"] = str(stub)


def owned_loop(env, name="alpha"):
    """A stuck loop 10 whose environ names live session 4101 (project env.repo)."""
    env.add(4101, 3 * HOUR, ["claude"])
    env.add(10, 40 * 60, LOOP)
    (env.proc / "10" / "environ").write_bytes(b"CLAUDE_PID=4101\0CLAUDE_CODE_SESSION_ID=sid-1\0")
    agents_stub(env, [{"pid": 4101, "cwd": str(env.repo), "kind": "interactive", "sessionId": "sid-1",
                       "name": name, "status": "busy"}])


def test_sweep_prints_the_relay_until_warn_sent_records_it(env, capsys):
    owned_loop(env)
    _code, out = run(env, capsys=capsys)
    relay = [x for x in out.splitlines() if x.startswith("RELAY 1 ")]
    assert len(relay) == 1 and " alpha: ORCHKIT: " in relay[0]
    key = relay[0].split()[2]
    _code, again = run(env, capsys=capsys)
    assert [x for x in again.splitlines() if x.startswith("RELAY 1 ")] == relay  # still pending
    assert warn.main(["sent", key, "--step", "1", "--to", "alpha"], env.ctx) == 0
    capsys.readouterr()
    _code, done = run(env, capsys=capsys)
    assert "RELAY" not in done
    data = json.loads(run(env, "--json", capsys=capsys)[1])
    assert data["ladder"] == []


def test_sweep_operator_line_goes_to_attention_once(env, capsys):
    owned_loop(env, name="alpha")
    _code, out = run(env, capsys=capsys)
    key = [x for x in out.splitlines() if x.startswith("RELAY 1 ")][0].split()[2]
    assert warn.main(["ack", key, "--outcome", "denied"], env.ctx) == 0
    capsys.readouterr()
    for _ in range(2):
        _code, out = run(env, capsys=capsys)
        op = [x for x in out.splitlines() if x.startswith("OPERATOR ")]
        assert len(op) == 1 and f"run kill -TERM 10 (orchkit never runs it)" in op[0]
        assert op[0].startswith(f"OPERATOR {key} repo/alpha pid 10 ")
        assert "RELAY" not in out
    text = (env.tmp / "ledger" / "attention.md").read_text()
    assert text.count(f"OPERATOR {key} ") == 1


def test_sweep_duplicate_session_name_is_an_operator_line_not_a_relay(env, capsys):
    owned_loop(env)
    env.add(4102, 3 * HOUR, ["claude"])
    agents_stub(env, [
        {"pid": 4101, "cwd": str(env.repo), "kind": "interactive", "sessionId": "sid-1", "name": "alpha"},
        {"pid": 4102, "cwd": str(env.repo), "kind": "interactive", "sessionId": "sid-2", "name": "alpha"}])
    _code, out = run(env, capsys=capsys)
    assert "RELAY" not in out
    assert any(x.startswith("OPERATOR ") and "] send by hand (" in x for x in out.splitlines())


def test_owner_is_the_attributed_project_not_the_first_sweeper(env, capsys):
    env.add(10, 40 * 60, LOOP)
    (env.proc / "10" / "cwd").symlink_to(env.repo)  # the process lives in env.repo
    other = other_project(env, "repo2")
    sweep.main([], other)  # another project sweeps first
    capsys.readouterr()
    assert ledger_lines(env)[0]["project"] == str(env.repo)
    env.drop(10)
    sweep.main([], other)
    capsys.readouterr()
    assert [r["kind"] for r in ledger_lines(env)] == ["seen"]
    run(env, capsys=capsys)
    assert [r["kind"] for r in ledger_lines(env)] == ["seen", "resolved"]


def test_standing_age_of_a_broken_check_uses_the_recorded_entity_age(env, capsys, monkeypatch):
    env.add(10, 5 * HOUR, LOOP)
    run(env, capsys=capsys)
    monkeypatch.setattr(sweep.stuck_waits, "run", lambda ctx: (_ for _ in ()).throw(RuntimeError("boom")))
    _code, out = run(env, capsys=capsys)
    assert "STANDING stuck: 1 unresolved, oldest 5h00m" in out


def test_busy_ledger_wait_is_capped_by_the_budget(env, capsys, monkeypatch):
    from orchkit import ledger
    monkeypatch.setattr(ledger, "BUSY_CAP_S", 30)
    env.add(10, 40 * 60, LOOP)
    env.ctx["budget_s"] = 4
    with statefile.locked(env.tmp / "ledger" / "findings.jsonl"):
        code, out = run(env, capsys=capsys)
    assert code == 2 and "+ stuck 10 " in out
    assert "BROKEN ledger: " in out and "lock held for 30.0s" not in out  # the wait followed the budget


def test_operator_line_labels_a_process_pid_and_a_subagent_agent_id():
    from orchkit import ladder
    from orchkit.checks import Entity

    act = ladder.Action("operator", 3, "k", "repo/alpha", None, "t", None)
    proc = sweep._operator_line(act, Entity("F2", 77, 1, 60, None, "sleep 9"))
    sub = sweep._operator_line(act, Entity("F3", "a1b2c3", 1, 60, None, "agent work"))
    assert proc.startswith("OPERATOR k repo/alpha pid 77 sleep 9 ")
    assert sub.startswith("OPERATOR k repo/alpha agent a1b2c3 agent work ")


def test_without_proc_open_outputs_and_subagents_are_skipped_not_resolved(env, capsys, monkeypatch):
    """Both checks read the session census and the fd index, which are empty without /proc: a prior finding stays."""
    out_dir = env.tmp / "tasks"
    out_dir.mkdir()
    stale = out_dir / "b1.output"
    stale.write_text("still going\n")
    os.utime(stale, (BTIME, BTIME))
    env.add(10, 2 * HOUR, ["tail", "-f", str(stale)])
    (env.proc / "10" / "fd").mkdir()
    (env.proc / "10" / "fd" / "3").symlink_to(stale)  # a process holds the quiet output open
    code, first = run(env, capsys=capsys)
    assert code == 1 and "+ output " in first, first
    monkeypatch.setenv("ORCHKIT_PROC_DIR", str(env.tmp / "no-proc"))
    _code, second = run(env, capsys=capsys)
    assert "- output" not in second and "- subagent" not in second, second
    assert "SKIP task_outputs no /proc" in second and "SKIP subagents no /proc" in second, second
    saved = json.loads((env.state / "sweep.json").read_text())
    assert saved["checks"]["task_outputs"], "the prior output finding must be kept"
