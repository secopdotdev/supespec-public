import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from orchkit import config, supervisor_status
from orchkit.checks import (
    blocked_shell, long_jobs, memory, merges, plugins, post_merge, procs, runaway, runs, sessions, stuck_waits,
    subagents, task_outputs,
)

NOW = 2_000_000
BTIME = 1_000_000
HOUR = 3600
TICKS = os.sysconf("SC_CLK_TCK")


def ticks_for_age(age_s):
    """Start ticks that make a process `age_s` seconds old at NOW."""
    return int((NOW - age_s - BTIME) * TICKS)


@pytest.fixture
def world(tmp_path, monkeypatch):
    proc = tmp_path / "proc"
    proc.mkdir()
    (proc / "stat").write_text(f"cpu 1\nbtime {BTIME}\n")
    monkeypatch.setenv("ORCHKIT_PROC_DIR", str(proc))
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
    repo = tmp_path / "repo"
    repo.mkdir()
    state = tmp_path / "state"
    state.mkdir()
    cfg = config.defaults()

    class World:
        pass

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    healthy = tmp_path / "meminfo-healthy"
    healthy.write_text("MemTotal: 33554432 kB\nMemAvailable: 25165824 kB\n")
    monkeypatch.setenv("ORCHKIT_MEMINFO", str(healthy))
    w = World()
    w.tmp, w.proc, w.repo, w.state, w.cfg = tmp_path, proc, repo, state, cfg
    w.meta = {}
    w.ctx = {"cfg": cfg, "repo_root": repo, "state_dir": state, "meta": w.meta,
             "remaining": lambda: 100.0,
             "claude_bin": str(tmp_path / "no-such-claude")}

    def add(pid, age_s, argv, ppid=1, rss_kb=None, environ=None, fds=()):
        d = proc / str(pid)
        d.mkdir(exist_ok=True)
        tail = " ".join([str(ppid)] + ["0"] * 17 + [str(ticks_for_age(age_s))] + ["0"] * 10)
        (d / "stat").write_text(f"{pid} ({os.path.basename(argv[0])}) S {tail}\n")
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
        (d / "environ").write_bytes(b"".join(f"{k}={v}".encode() + b"\0" for k, v in (environ or {}).items()))
        (d / "fd").mkdir(exist_ok=True)
        for i, target in enumerate(fds, start=3):
            if (d / "fd" / str(i)).is_symlink():
                os.unlink(d / "fd" / str(i))
            os.symlink(str(target), d / "fd" / str(i))
        if rss_kb is not None:
            (d / "status").write_text(f"Name:\tx\nVmRSS:\t{rss_kb} kB\n")

    w.add = add
    return w


# procs

def test_procs_lists_old_and_skips_young(world):
    world.add(10, 2 * HOUR, ["sleep", "999"])
    world.add(11, 60, ["sleep", "1"])
    assert list(procs.run(world.ctx)) == ["10"]


def test_procs_value_is_truncated_and_stable(world, monkeypatch):
    world.add(10, 2 * HOUR, ["bash", "-c", "x" * 400])
    first = procs.run(world.ctx)["10"]
    assert len(first) <= 160
    NOW2 = NOW + 600
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW2))
    second = procs.run(world.ctx)["10"]
    assert first == second and first.shown != second.shown


def test_procs_ignore_substring(world):
    world.add(10, 2 * HOUR, ["keepme", "--daemon"])
    world.add(11, 2 * HOUR, ["other"])
    world.cfg["sweep"]["ignore_procs"] = ["keepme"]
    assert list(procs.run(world.ctx)) == ["11"]


def test_procs_excludes_long_job_pids(world):
    world.add(10, 2 * HOUR, ["job"])
    world.add(11, 2 * HOUR, ["other"])
    logs = world.repo / "jobs"
    logs.mkdir()
    (logs / "a.pid").write_text("10\n")
    world.cfg["sweep"]["long_jobs"] = ["jobs/*.pid"]
    assert list(procs.run(world.ctx)) == ["11"]


def test_procs_other_uid_is_ignored(world, monkeypatch):
    world.add(10, 2 * HOUR, ["sleep", "9"])
    monkeypatch.setattr("orchkit.paths.uid", lambda: os.getuid() + 1)
    assert procs.run(world.ctx) == {}


def test_procs_ignore_never_hides_a_harness_shell(world):
    world.add(20, 3 * HOUR, ["claude"])
    world.add(10, 2 * HOUR, ["keepme", "--daemon"], environ={"CLAUDE_PID": "20"})
    world.cfg["sweep"]["ignore_procs"] = ["keepme"]
    assert "10" in procs.run(world.ctx)


def test_procs_ignore_hides_services_without_claude_pid(world):
    world.add(10, 2 * HOUR, ["python", "run.py", "--serve", "--port", "8765"])
    world.add(11, 2 * HOUR, ["systemd", "--user"])
    world.cfg["sweep"]["ignore_procs"] = ["--serve", "systemd --user"]
    assert procs.run(world.ctx) == {}


def test_procs_dead_claude_pid_keeps_ignore(world):
    world.add(10, 2 * HOUR, ["keepme", "--daemon"], environ={"CLAUDE_PID": "77"})
    world.cfg["sweep"]["ignore_procs"] = ["keepme"]
    assert procs.run(world.ctx) == {}


def test_procs_shown_text_names_owner_value_stable(world, monkeypatch):
    world.add(20, 3 * HOUR, ["claude"])
    world.add(10, 2 * HOUR, ["sleep", "9"], environ={"CLAUDE_PID": "20"})
    folder = world.tmp / "home" / ".claude" / "sessions"
    folder.mkdir(parents=True)
    (folder / "20.json").write_text(json.dumps(
        {"pid": 20, "sessionId": "s1", "name": "alpha", "cwd": str(world.tmp),
         "procStart": str(ticks_for_age(3 * HOUR))}))
    first = procs.run(world.ctx)["10"]
    assert "owner alpha" in first.shown and "alpha" not in first
    world.ctx.pop("cache", None)
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW + 600))
    second = procs.run(world.ctx)["10"]
    assert first == second and first.shown != second.shown


# task_outputs

def make_output(world, name, text, age_s, holder=True):
    d = world.tmp / "tasks"
    d.mkdir(exist_ok=True)
    f = d / name
    f.write_text(text)
    os.utime(f, (NOW - age_s, NOW - age_s))
    world.cfg["sweep"]["task_outputs"] = str(d / "*.output")
    if holder:
        world.add(900, 60, ["sleep", "9"], fds=[f])
    world.ctx.pop("cache", None)
    return f


def test_task_outputs_stale_without_exit_is_listed(world):
    f = make_output(world, "a.output", "working...\nstill going\n", 3 * HOUR)
    assert list(task_outputs.run(world.ctx)) == [str(f)]


@pytest.mark.parametrize("tail", ["Terminated\n", "exit code 0\n", "Interrupted\n"])
def test_task_outputs_finished_is_not_listed(world, tail):
    make_output(world, "a.output", "x" * 1000 + "\n" + tail, 3 * HOUR)
    assert task_outputs.run(world.ctx) == {}


def test_task_outputs_harness_exited_line_is_not_listed(world):
    make_output(world, "a.output", "work\nrc=1  [exited with code 0] \n", 3 * HOUR)
    assert task_outputs.run(world.ctx) == {}


def test_task_outputs_harness_exited_nonzero_line_is_not_listed(world):
    make_output(world, "a.output", "work\n[exited with code 143]\n", 3 * HOUR)
    assert task_outputs.run(world.ctx) == {}


def test_task_outputs_quiet_without_exit_line_is_listed(world):
    f = make_output(world, "a.output", "work\nrc=1  still waiting\n", 3 * HOUR)
    assert list(task_outputs.run(world.ctx)) == [str(f)]


def test_task_outputs_exit_line_before_the_tail_does_not_count(world):
    make_output(world, "a.output", "exit 0\n" + "y" * 400, 3 * HOUR)
    assert len(task_outputs.run(world.ctx)) == 1


def test_task_outputs_fresh_is_not_listed(world):
    make_output(world, "a.output", "working\n", 60)
    assert task_outputs.run(world.ctx) == {}


def test_task_outputs_ignores_a_star_files(world):
    f = make_output(world, "a1.output", "working\n", 3 * HOUR)
    make_output(world, "b1.output", "working\n", 3 * HOUR)
    world.cfg["sweep"]["task_outputs"] = str(f.parent / "b*.output")
    assert list(task_outputs.run(world.ctx)) == [str(f.parent / "b1.output")]


def test_task_outputs_trailing_marker_finishes(world):
    make_output(world, "a.output", "work\n[killed]\n\n", 3 * HOUR)
    assert task_outputs.run(world.ctx) == {}
    world.ctx.pop("cache", None)
    make_output(world, "a.output", "[exited with code 0]\nstill going\n", 3 * HOUR)
    assert len(task_outputs.run(world.ctx)) == 1
    make_output(world, "a.output", "[killed]\nstill going\n", 3 * HOUR)
    assert len(task_outputs.run(world.ctx)) == 1


def test_task_outputs_trailing_word_markers_only_on_the_last_line(world):
    make_output(world, "a.output", "work\nTerminated\n", 3 * HOUR)
    assert task_outputs.run(world.ctx) == {}
    make_output(world, "a.output", "Interrupted\nstill going\n", 3 * HOUR)
    assert len(task_outputs.run(world.ctx)) == 1


def test_task_outputs_needs_live_holder_or_session(world):
    f = make_output(world, "a.output", "working\n", 3 * HOUR, holder=False)
    assert task_outputs.run(world.ctx) == {}
    world.add(901, 60, ["sleep", "9"], fds=[f])
    world.ctx.pop("cache", None)
    got = task_outputs.run(world.ctx)
    assert list(got) == [str(f)] and "holder pid 901" in got[str(f)].shown
    os.unlink(world.proc / "901" / "fd" / "3")
    world.ctx.pop("cache", None)
    assert task_outputs.run(world.ctx) == {}
    world.add(902, 60, ["claude"], fds=[f.parent])
    folder = world.tmp / "home" / ".claude" / "sessions"
    folder.mkdir(parents=True)
    (folder / "902.json").write_text(json.dumps(
        {"pid": 902, "sessionId": "s9", "name": "beta", "procStart": str(ticks_for_age(60))}))
    world.ctx.pop("cache", None)
    assert list(task_outputs.run(world.ctx)) == [str(f)]


# a /proc entry that vanishes between its stat read and the later start-ticks read is skipped, never raised

def _vanish_start_ticks(monkeypatch, *pids):
    from orchkit import paths

    real = paths.start_ticks

    def flaky(pid):
        if pid in pids:
            raise FileNotFoundError(pid)
        return real(pid)

    monkeypatch.setattr(paths, "start_ticks", flaky)


# stuck_waits

def test_stuck_wait_that_vanishes_while_its_start_ticks_are_read_is_skipped(world, monkeypatch):
    world.add(20, 2 * HOUR, ["bash", "-c", "until pgrep x; do sleep 5; done"])
    world.add(25, 2 * HOUR, ["bash", "-c", "until pgrep y; do sleep 5; done"])
    _vanish_start_ticks(monkeypatch, 20)
    assert list(stuck_waits.run(world.ctx)) == ["25"]


def test_stuck_wait_is_listed(world):
    world.add(20, 2 * HOUR, ["bash", "-c", "until pgrep x; do sleep 5; done"])
    assert list(stuck_waits.run(world.ctx)) == ["20"]


def test_stuck_wait_with_timeout_is_not_listed(world):
    world.add(21, 2 * HOUR, ["bash", "-c", "timeout 60 bash -c 'until pgrep x; do sleep 5; done'"])
    assert stuck_waits.run(world.ctx) == {}


def test_stuck_wait_child_of_timeout_is_not_listed(world):
    world.add(30, 2 * HOUR, ["timeout", "3h", "bash", "-c", "until pgrep x; do sleep 5; done"])
    world.add(31, 2 * HOUR, ["bash", "-c", "until pgrep x; do sleep 5; done"], ppid=30)
    assert stuck_waits.run(world.ctx) == {}


def test_stuck_wait_young_is_not_listed(world):
    world.add(22, 60, ["bash", "-c", "until pgrep x; do sleep 5; done"])
    assert stuck_waits.run(world.ctx) == {}


def test_pgrep_f_matching_itself_is_listed(world):
    world.add(23, 2 * HOUR, ["bash", "-c", "pgrep -f 'bash -c pgrep'"])
    assert list(stuck_waits.run(world.ctx)) == ["23"]


def test_plain_old_shell_is_not_listed(world):
    world.add(24, 2 * HOUR, ["bash", "-c", "echo hi"])
    assert stuck_waits.run(world.ctx) == {}


def wait_on_output(world, tmp_name, text):
    f = world.tmp / "t" / "tasks" / tmp_name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text)
    return f, f"until grep -qE 'passed|failed|error' {f}; do sleep 5; done"


def test_wait_on_finished_producer_is_listed(world):
    f, loop = wait_on_output(world, "bq1.output", "work\n[exited with code 0]\n\n")
    world.add(40, 28 * HOUR, ["bash", "-c", loop])
    got = stuck_waits.run(world.ctx)
    assert list(got) == ["40"]
    assert "producer finished" in got["40"].shown
    assert got["40"].entity.cls == "F2"
    assert got["40"].entity.attribution.output == str(f)


def test_wait_on_running_producer_not_flagged_by_new_rule(world):
    _f, loop = wait_on_output(world, "bq1.output", "still running\n")
    world.add(41, 28 * HOUR, ["bash", "-c", "timeout 99h bash -c \"" + loop + "\""])
    assert stuck_waits.run(world.ctx) == {}
    world.add(42, 28 * HOUR, ["bash", "-c", loop])
    assert "producer finished" not in stuck_waits.run(world.ctx)["42"].shown


def test_timeout_exemption_expires(world):
    loop = "until pgrep x; do sleep 5; done"
    world.add(50, 2 * HOUR, ["timeout", "-k", "5", "10m", "bash", "-c", loop])
    world.add(51, 2 * HOUR, ["bash", "-c", loop], ppid=50)
    assert list(stuck_waits.run(world.ctx)) == ["51"]


def test_timeout_long_option_value_is_skipped(world):
    loop = "until pgrep x; do sleep 5; done"
    world.add(52, 2 * HOUR, ["timeout", "--kill-after", "5", "--signal", "TERM", "10m", "bash", "-c", loop])
    world.add(53, 2 * HOUR, ["bash", "-c", loop], ppid=52)
    assert list(stuck_waits.run(world.ctx)) == ["53"]
    world.add(54, 2 * HOUR, ["timeout", "--kill-after=5", "3h", "bash", "-c", loop])
    world.add(55, 2 * HOUR, ["bash", "-c", loop], ppid=54)
    assert "55" not in stuck_waits.run(world.ctx)


def test_entity_carries_pid_and_start_ticks(world):
    world.add(60, 2 * HOUR, ["bash", "-c", "until pgrep x; do sleep 5; done"])
    ent = stuck_waits.run(world.ctx)["60"].entity
    assert (ent.cls, ent.ident, ent.proc_start) == ("F2", 60, ticks_for_age(2 * HOUR))
    assert ent.age_s == 2 * HOUR and ent.command.startswith("bash -c until pgrep")


# blocked_shell
OUT = "/tmp/claude-1/proj/sess/tasks/b1.output"


@pytest.fixture
def shell(world, monkeypatch):
    """A harness shell (pid 100, 1h old) running one leaf; `_pause` calls are counted."""
    from procfs import FakeProc

    fp = FakeProc(world.proc, boot=BTIME, now=NOW)
    world.fp = fp
    world.pauses = []
    world.on_pause = lambda: None

    def pause(seconds):
        world.pauses.append(seconds)
        world.on_pause()

    monkeypatch.setattr(blocked_shell, "_pause", pause)

    def build(leaf_argv=("cat",), wchan="unix_stream_read_generic", stdin="socket:[7]", age_s=HOUR,
              pid=100):
        fp.add(pid, argv=("bash", "-c", "run it"), age_s=age_s, fds={1: OUT, 2: OUT})
        fp.add(pid + 1, ppid=pid, argv=leaf_argv, age_s=age_s, wchan=wchan, fds={0: stdin})

    world.build = build
    return world


def test_socket_stdin_leaf_flagged(shell):
    shell.build()
    got = blocked_shell.run(shell.ctx)
    assert list(got) == ["100"]
    ent = got["100"].entity
    assert (ent.cls, ent.ident, ent.proc_start) == ("F1", 100, shell.fp.start_ticks(100))
    assert "cat" in got["100"].shown


def test_pipe_leaf_flagged(shell):
    shell.build(wchan="anon_pipe_read", stdin="pipe:[9]")
    assert list(blocked_shell.run(shell.ctx)) == ["100"]


def test_dev_null_stdin_not_flagged(shell):
    shell.build(stdin="/dev/null")
    assert blocked_shell.run(shell.ctx) == {}


def test_busy_subtree_not_flagged(shell):
    shell.build()
    shell.fp.add(102, ppid=100, argv=("make",), age_s=HOUR, wchan="0", cpu_ticks=5)
    shell.on_pause = lambda: shell.fp.set_cpu(102, 50)
    assert blocked_shell.run(shell.ctx) == {}


def test_pipeline_consumer_with_live_producer_not_flagged(shell):
    shell.build(wchan="anon_pipe_read", stdin="pipe:[9]")
    shell.fp.add(102, ppid=100, argv=("sleep", "600"), age_s=HOUR, wchan="hrtimer_nanosleep",
                 fds={0: "/dev/null", 1: "pipe:[9]"})
    assert blocked_shell.run(shell.ctx) == {}


def test_timer_sleep_leaf_not_flagged(shell):
    shell.build(leaf_argv=("sleep", "600"), wchan="hrtimer_nanosleep", stdin="socket:[7]")
    assert blocked_shell.run(shell.ctx) == {}


def test_young_shell_not_flagged(shell):
    shell.build(age_s=5 * 60)
    assert blocked_shell.run(shell.ctx) == {}
    assert shell.pauses == []


def test_subtree_with_claude_skipped(shell):
    shell.build(leaf_argv=("claude", "-p"))
    assert blocked_shell.run(shell.ctx) == {}


def test_pid_reuse_changes_key(shell):
    from orchkit import ledger

    shell.build()
    first = blocked_shell.run(shell.ctx)["100"].entity
    shell.fp.add(100, argv=("bash", "-c", "run it"), age_s=HOUR + 600, fds={1: OUT, 2: OUT})
    second = blocked_shell.run(shell.ctx)["100"].entity
    assert first.proc_start != second.proc_start
    assert (ledger.entity_key(first.ident, first.proc_start, first.cls)
            != ledger.entity_key(second.ident, second.proc_start, second.cls))


def test_vanishing_pid_mid_sample_skipped(shell):
    import shutil

    shell.build()
    shell.on_pause = lambda: shutil.rmtree(shell.proc / "101")
    assert blocked_shell.run(shell.ctx) == {}


def test_blocked_shell_that_vanishes_while_its_start_ticks_are_read_is_skipped(shell, monkeypatch):
    shell.build()
    shell.build(pid=200)
    _vanish_start_ticks(monkeypatch, 100)
    assert list(blocked_shell.run(shell.ctx)) == ["200"]


def test_blocked_shell_skips_second_sample_when_budget_short(shell):
    shell.build()
    shell.ctx["remaining"] = lambda: 1.5
    assert blocked_shell.run(shell.ctx) == {"blocked_shell": "skipped: too little budget"}
    assert shell.pauses == []


def test_checks_never_pause_past_remaining(shell, monkeypatch):
    """Class guard: no builtin check may pause longer than the budget the sweep has left."""
    from orchkit import sweep

    shell.build()
    shell.ctx["remaining"] = lambda: 0.5
    pausing = [m for m in sweep.BUILTIN if hasattr(m, "_pause")]
    assert blocked_shell in pausing
    for mod in pausing:
        shell.pauses.clear()
        monkeypatch.setattr(mod, "_pause", lambda s: shell.pauses.append(s))
        mod.run(shell.ctx)
        assert all(p <= 0.5 for p in shell.pauses), (mod.NAME, shell.pauses)


def test_one_pause_per_sweep(shell):
    shell.build()
    shell.build(pid=200)
    shell.fp.add(300, argv=("bash",), age_s=HOUR, fds={1: "/tmp/claude-1/proj/sess/tasks/b2.output"})
    shell.fp.add(301, ppid=300, argv=("cat",), age_s=HOUR, wchan="pipe_read", fds={0: "socket:[8]"})
    assert sorted(blocked_shell.run(shell.ctx)) == ["100", "200", "300"]
    assert shell.pauses == [blocked_shell.SAMPLE_GAP_S]


@pytest.mark.parametrize("fds", [
    {1: "/tmp/x.log", 2: "/tmp/x.log"},
    {1: "/tmp/claude-1/proj/sess/tasks/notb.txt"},
    {1: "/tmp/claude-1/proj/sess/tasks/b1.out"},
    {1: "/tmp/claude-1/proj/sess/b1.output"},
    {1: "/tmp/claude-1/proj/sess/other/b1.output"},
    {3: "/tmp/claude-1/proj/sess/tasks/b1.output"},
])
def test_non_harness_shell_not_flagged(shell, fds):
    shell.build()
    for fd in (1, 2):
        os.unlink(shell.proc / "100" / "fd" / str(fd))
    shell.fp.add(100, argv=("bash", "-c", "run it"), age_s=HOUR, fds=fds)
    assert blocked_shell.run(shell.ctx) == {}


def test_fd2_only_output_flagged(shell):
    shell.build()
    os.unlink(shell.proc / "100" / "fd" / "1")
    shell.fp.add(100, argv=("bash", "-c", "run it"), age_s=HOUR, fds={1: "/tmp/x.log", 2: OUT})
    assert list(blocked_shell.run(shell.ctx)) == ["100"]


def test_fd1_only_output_flagged(shell):
    shell.build()
    os.unlink(shell.proc / "100" / "fd" / "2")
    shell.fp.add(100, argv=("bash", "-c", "run it"), age_s=HOUR, fds={1: OUT, 2: "/tmp/x.log"})
    assert list(blocked_shell.run(shell.ctx)) == ["100"]


@pytest.mark.parametrize("wchan", sorted(blocked_shell.BLOCKED_WCHAN))
def test_every_blocked_wchan_flags(shell, wchan):
    shell.build(wchan=wchan)
    assert list(blocked_shell.run(shell.ctx)) == ["100"]


def test_blocked_leaf_with_unreadable_stdin_not_flagged(shell):
    shell.build()
    os.unlink(shell.proc / "101" / "fd" / "0")
    assert blocked_shell.run(shell.ctx) == {}


def test_stime_change_counts_as_busy(shell):
    shell.build()

    def bump():
        p = shell.proc / "101" / "stat"
        t = p.read_text().rsplit(")", 1)
        rest = t[1].split()
        rest[15 - 3] = "40"
        p.write_text(t[0] + ") " + " ".join(rest) + "\n")

    shell.on_pause = bump
    assert blocked_shell.run(shell.ctx) == {}


# memory

def write_meminfo(world, monkeypatch, total_gb, avail_gb):
    f = world.tmp / "meminfo"
    f.write_text(f"MemTotal: {int(total_gb * 1048576)} kB\nMemAvailable: {int(avail_gb * 1048576)} kB\n")
    monkeypatch.setenv("ORCHKIT_MEMINFO", str(f))


def test_memory_is_bucketed_to_two_gb(world, monkeypatch):
    write_meminfo(world, monkeypatch, 64.3, 20.5)
    first = memory.run(world.ctx)
    write_meminfo(world, monkeypatch, 64.3, 20.9)
    assert memory.run(world.ctx) == first
    write_meminfo(world, monkeypatch, 64.3, 23.5)
    assert memory.run(world.ctx) != first


def test_memory_sums_claude_rss(world, monkeypatch):
    write_meminfo(world, monkeypatch, 64, 30)
    world.add(40, 100, ["claude", "-p"], rss_kb=2 * 1048576)
    world.add(41, 100, ["/usr/bin/claude"], rss_kb=3 * 1048576)
    world.add(42, 100, ["vim"], rss_kb=9 * 1048576)
    assert memory.run(world.ctx)["claude_rss"] == "4 GB"


def test_memory_capacity_cmd_first_line(world, monkeypatch):
    write_meminfo(world, monkeypatch, 64, 30)
    world.cfg["sweep"]["capacity_cmd"] = ["printf", "wait: busy\nsecond\n"]
    assert memory.run(world.ctx)["capacity"] == "wait: busy"


def test_memory_capacity_cmd_failure_raises(world, monkeypatch):
    write_meminfo(world, monkeypatch, 64, 30)
    world.cfg["sweep"]["capacity_cmd"] = ["false"]
    with pytest.raises(Exception):
        memory.run(world.ctx)


def test_memory_missing_meminfo_raises(world, monkeypatch):
    monkeypatch.setenv("ORCHKIT_MEMINFO", str(world.tmp / "nope"))
    with pytest.raises(Exception):
        memory.run(world.ctx)


# merges

def git(repo, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
        cwd=repo, check=True, capture_output=True,
    )


def git_out(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def gitrepo(world):
    r = world.repo
    git(r, "init", "-q", "-b", "main")
    (r / "a").write_text("1")
    git(r, "add", "a")
    git(r, "commit", "-q", "-m", "first")
    return r


def merge_branch(repo, name):
    git(repo, "checkout", "-q", "-b", name)
    (repo / name).write_text(name)
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", f"work {name}")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)


def test_merges_first_run_records_head_and_reports_nothing(world, gitrepo):
    assert merges.run(world.ctx) == {}
    assert world.meta["merges_seen"] == git_out(gitrepo, "rev-parse", "main")


def test_merges_reports_only_new_merge_commits(world, gitrepo):
    merges.run(world.ctx)
    merge_branch(gitrepo, "feat1")
    (gitrepo / "b").write_text("2")
    git(gitrepo, "add", "b")
    git(gitrepo, "commit", "-q", "-m", "plain commit")
    found = merges.run(world.ctx)
    assert len(found) == 1 and "merge feat1" in next(iter(found.values()))
    assert world.meta["merges_seen"] == git_out(gitrepo, "rev-parse", "main")
    assert merges.run(world.ctx) == {}


def test_merges_ignores_merges_that_are_not_first_parent(world, gitrepo):
    merges.run(world.ctx)
    git(gitrepo, "checkout", "-q", "-b", "side")
    (gitrepo / "s").write_text("s")
    git(gitrepo, "add", "s")
    git(gitrepo, "commit", "-q", "-m", "side work")
    git(gitrepo, "checkout", "-q", "-b", "inner", "main")
    (gitrepo / "i").write_text("i")
    git(gitrepo, "add", "i")
    git(gitrepo, "commit", "-q", "-m", "inner work")
    git(gitrepo, "checkout", "-q", "side")
    git(gitrepo, "merge", "-q", "--no-ff", "-m", "merge main into side", "main")
    git(gitrepo, "merge", "-q", "--no-ff", "-m", "merge inner into side", "inner")
    git(gitrepo, "checkout", "-q", "main")
    git(gitrepo, "merge", "-q", "--no-ff", "-m", "merge side", "side")
    found = merges.run(world.ctx)
    assert [v for v in found.values()] == ["merge side"]


def test_merges_stored_sha_unknown_to_repo_raises(world, gitrepo):
    world.meta["merges_seen"] = "0" * 40
    with pytest.raises(Exception):
        merges.run(world.ctx)


def test_merges_missing_branch_raises(world, gitrepo):
    world.cfg["project"]["integration_branch"] = "nope"
    with pytest.raises(Exception):
        merges.run(world.ctx)


# long_jobs

def test_long_jobs_alive_and_dead(world):
    jobs = world.repo / "jobs"
    jobs.mkdir()
    world.cfg["sweep"]["long_jobs"] = ["jobs/*.pid"]
    world.add(50, 800, ["worker"])
    live = jobs / "live.pid"
    live.write_text("50\n")
    os.utime(live, (NOW - 700, NOW - 700))
    dead = jobs / "dead.pid"
    dead.write_text("51\n")
    os.utime(dead, (NOW - 700, NOW - 700))
    found = long_jobs.run(world.ctx)
    assert found[str(live)].startswith("alive")
    assert found[str(dead)].startswith("dead")


def test_long_jobs_reused_pid_is_dead(world):
    jobs = world.repo / "jobs"
    jobs.mkdir()
    world.cfg["sweep"]["long_jobs"] = ["jobs/*.pid"]
    world.add(52, 10, ["stranger"])
    f = jobs / "r.pid"
    f.write_text("52\n")
    os.utime(f, (NOW - 1000, NOW - 1000))
    assert long_jobs.run(world.ctx)[str(f)].startswith("dead")


def test_long_jobs_log_growth_between_sweeps(world):
    jobs = world.repo / "jobs"
    jobs.mkdir()
    world.cfg["sweep"]["long_jobs"] = ["jobs/*.pid"]
    world.add(53, 800, ["worker"])
    f = jobs / "g.pid"
    f.write_text("53\n")
    os.utime(f, (NOW - 700, NOW - 700))
    log = jobs / "g.log"
    log.write_text("a")
    first = long_jobs.run(world.ctx)[str(f)]
    same = long_jobs.run(world.ctx)[str(f)]
    log.write_text("abcdef")
    grew = long_jobs.run(world.ctx)[str(f)]
    assert first != same or "idle" in same
    assert "growing" in grew and "growing" not in same


# runs

def write_runs(world, records):
    (world.state / "runs.json").write_text(json.dumps({"runs": records}))


def test_runs_missing_file_is_empty(world):
    assert runs.run(world.ctx) == {}


def test_runs_status_change_is_reported(world):
    ws = world.tmp / "ws"
    ws.mkdir()
    rec = {"name": "p", "n": 1, "workspace": str(ws), "status": "running"}
    write_runs(world, [rec])
    before = runs.run(world.ctx)
    write_runs(world, [dict(rec, status="done")])
    after = runs.run(world.ctx)
    assert before != after


def test_runs_report_first_line_and_questions(world):
    ws = world.tmp / "ws"
    ws.mkdir()
    rec = {"name": "p", "n": 1, "workspace": str(ws), "status": "running"}
    write_runs(world, [rec])
    base = runs.run(world.ctx)
    (ws / "orch-done.md").write_text("WAITING ON review\nbody\n")
    with_report = runs.run(world.ctx)
    assert with_report != base and any("WAITING ON review" in v for v in with_report.values())
    (ws / "orch-done.md").write_text("WAITING ON review\nother body\n")
    assert runs.run(world.ctx) == with_report
    (ws / "orch-done.md").write_text("MERGED abc\n")
    assert runs.run(world.ctx) != with_report
    q = ws / "QUESTIONS.md"
    q.write_text("why?")
    os.utime(q, (NOW, NOW))
    asked = runs.run(world.ctx)
    assert runs.run(world.ctx) == asked
    os.utime(q, (NOW + 5, NOW + 5))  # mtime only: same content, same size
    touched = runs.run(world.ctx)
    assert touched != asked
    q.write_text("why now?")  # size only: mtime restored
    os.utime(q, (NOW + 5, NOW + 5))
    resized = runs.run(world.ctx)
    assert resized != touched


RESULTS = Path(__file__).resolve().parent / "fixtures" / "results"


def dead_run(world, fixture, **over):
    ws = world.tmp / "ws"
    (ws / "runs").mkdir(parents=True, exist_ok=True)
    if fixture is not None:
        (ws / "runs" / "p-1.json").write_text((RESULTS / f"{fixture}.json").read_text())
    rec = {"name": "p", "n": 1, "workspace": str(ws), "status": "running", "pid": 999999,
           "start_ticks": 1, "started_at": NOW - 100, "attempts": 1}
    rec.update(over)
    write_runs(world, [rec])
    if fixture == "success":
        (ws / "orch-done.md").write_text("MERGED abc\n")
        os.utime(ws / "orch-done.md", (NOW, NOW))
        (ws / "validated.md").write_text("Command: make check\nOutput: ok\n")
        os.utime(ws / "validated.md", (NOW, NOW))
    return rec


@pytest.mark.parametrize("fixture, status", [
    ("success", "done"),
    ("usage_limit", "limited"),
    ("api_429", "limited"),
    ("error_max_turns", "stopped-budget"),
    ("refusal", "failed"),
    ("garbage", "crashed"),
    (None, "crashed"),
])
def test_runs_first_sweep_shows_the_real_status_of_a_dead_running_record(world, fixture, status):
    dead_run(world, fixture)
    assert runs.run(world.ctx)["p-1"] == status


def test_runs_reclassifying_never_writes_the_registry(world):
    dead_run(world, "usage_limit")
    path = world.state / "runs.json"
    before = (path.read_bytes(), os.stat(path).st_mtime_ns)
    assert runs.run(world.ctx)["p-1"] == "limited"
    assert (path.read_bytes(), os.stat(path).st_mtime_ns) == before
    assert list(world.state.iterdir()) == [path]


def test_runs_a_dead_status_is_stable_between_sweeps(world, monkeypatch):
    dead_run(world, "usage_limit")
    first = runs.run(world.ctx)
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW + 600))
    assert runs.run(world.ctx) == first


def test_runs_a_live_running_record_stays_running(world):
    world.add(77, 60, ["claude"])
    dead_run(world, "usage_limit", pid=77, start_ticks=ticks_for_age(60))
    assert runs.run(world.ctx)["p-1"] == "running"


def test_runs_a_reused_pid_reads_as_dead(world):
    world.add(77, 60, ["something-else"])
    dead_run(world, "usage_limit", pid=77, start_ticks=ticks_for_age(5000))
    assert runs.run(world.ctx)["p-1"] == "limited"


def test_runs_other_stored_statuses_are_reported_as_stored(world):
    dead_run(world, "usage_limit", status="blocked")
    assert runs.run(world.ctx)["p-1"] == "blocked"


def test_runs_a_record_that_cannot_be_classified_keeps_its_stored_status(world, monkeypatch):
    dead_run(world, "usage_limit")

    def boom(cfg, run):
        raise ValueError("odd record")

    monkeypatch.setattr(supervisor_status, "classify", boom)
    assert runs.run(world.ctx)["p-1"] == "running"


def test_runs_an_unreadable_result_file_reads_as_crashed(world):
    dead_run(world, "usage_limit")
    (world.tmp / "ws" / "runs" / "p-1.json").unlink()
    (world.tmp / "ws" / "runs" / "p-1.json").mkdir()
    assert runs.run(world.ctx)["p-1"] == "crashed"


def test_runs_a_fifo_result_file_does_not_hang_the_sweep(world):
    dead_run(world, None)
    os.mkfifo(world.tmp / "ws" / "runs" / "p-1.json")
    assert runs.run(world.ctx)["p-1"] == "crashed"


def test_runs_a_fifo_report_file_does_not_hang_the_sweep(world):
    ws = world.tmp / "ws"
    ws.mkdir()
    os.mkfifo(ws / "orch-done.md")
    write_runs(world, [{"name": "p", "n": 1, "workspace": str(ws), "status": "done"}])
    assert "p-1 report" not in runs.run(world.ctx)


def test_runs_does_not_classify_when_the_budget_is_spent(world):
    dead_run(world, "usage_limit")
    world.ctx["remaining"] = lambda: 0.0
    assert runs.run(world.ctx)["p-1"] == "running"


def test_runs_corrupt_file_raises(world):
    (world.state / "runs.json").write_text("{nope")
    with pytest.raises(Exception):
        runs.run(world.ctx)


# post_merge

def test_post_merge_missing_file_is_empty(world):
    assert post_merge.run(world.ctx) == {}


def test_post_merge_pending_and_failed_are_listed_ok_is_not(world):
    (world.state / "post-merge.json").write_text(json.dumps({"branches": {
        "feat-a": {"status": "pending", "pending_step": "worker", "steps": {"worker": "PENDING"}},
        "feat-b": {"status": "failed", "pending_step": None, "steps": {"server": "ok", "health": "FAIL"}},
        "feat-c": {"status": "ok", "pending_step": None, "steps": {"server": "ok"}},
    }}))
    found = post_merge.run(world.ctx)
    assert sorted(found) == ["feat-a", "feat-b"]
    assert found["feat-a"].shown == "post-merge feat-a PENDING worker"
    assert found["feat-b"].shown == "post-merge feat-b FAILED health"


# plugins

def test_plugin_lines_are_key_values(world):
    entry = {"name": "p", "cmd": ["printf", "a\t1\nb\t2\n\n"], "timeout_s": 5}
    assert plugins.run_entry(world.ctx, entry) == {"a": "1", "b": "2"}


def test_plugin_nonzero_exit_is_broken(world):
    with pytest.raises(Exception, match="exit 3"):
        plugins.run_entry(world.ctx, {"name": "p", "cmd": ["sh", "-c", "exit 3"], "timeout_s": 5})


def test_plugin_timeout_is_broken(world):
    with pytest.raises(Exception, match="timed out"):
        plugins.run_entry(world.ctx, {"name": "p", "cmd": ["sleep", "20"], "timeout_s": 1})


def test_plugin_timeout_is_capped_by_remaining_budget(world):
    world.ctx["remaining"] = lambda: 1.0
    with pytest.raises(Exception, match="timed out"):
        plugins.run_entry(world.ctx, {"name": "p", "cmd": ["sleep", "20"], "timeout_s": 600})


def test_plugin_missing_command_is_broken(world):
    with pytest.raises(Exception):
        plugins.run_entry(world.ctx, {"name": "p", "cmd": ["/nonexistent/x"], "timeout_s": 5})


# sessions, subagents, runaway
SID = "33333333-cccc-4ddd-8eee-000000000001"
MIN = 60


def _session(world, pid=500, *, status="busy", waiting_for=None, status_age=0, name="alpha", sid=SID, age_s=HOUR):
    world.add(pid, age_s, ["claude"])
    rec = {"pid": pid, "procStart": ticks_for_age(age_s), "sessionId": sid, "name": name,
           "cwd": str(world.tmp / "proj"), "kind": "interactive", "status": status,
           "statusUpdatedAt": int((NOW - status_age) * 1000)}
    if waiting_for:
        rec["waitingFor"] = waiting_for
    d = world.tmp / "home" / ".claude" / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{pid}.json").write_text(json.dumps(rec))
    return pid


def _transcript(world, age_s, sid=SID):
    f = world.tmp / "home" / ".claude" / "projects" / "-slug" / f"{sid}.jsonl"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("{}\n")
    os.utime(f, (NOW - age_s, NOW - age_s))


def _agent(world, agent_id, meta, age_s=0, sid=SID):
    d = world.tmp / "home" / ".claude" / "projects" / "-slug" / sid / "subagents"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"agent-{agent_id}.meta.json"
    f.write_text(meta if isinstance(meta, str) else json.dumps(meta))
    os.utime(f, (NOW - age_s, NOW - age_s))


def test_waiting_session_flagged_after_window(world):
    _session(world, 500, waiting_for="approval", status_age=20 * MIN)
    _session(world, 501, waiting_for="approval", status_age=5 * MIN, name="beta", sid=SID + "x")
    got = sessions.run(world.ctx)
    assert list(got) == ["500"] and "needs the operator" in got["500"] and "approval" in got["500"]
    assert got["500"].entity is None


def test_busy_session_with_ticking_child_not_stalled(world):
    _session(world, 500)
    _transcript(world, 60 * MIN)
    world.add(501, 10, ["make"], ppid=500)
    sessions.run(world.ctx)
    world.add(501, 10, ["make"], ppid=500)
    (world.proc / "501" / "stat").write_text(
        "501 (make) S 500 " + " ".join(["0"] * 10 + ["7"] + ["0"] * 7 + [str(ticks_for_age(10))] + ["0"] * 10) + "\n")
    assert sessions.run(world.ctx) == {}


def test_busy_quiet_session_flagged_on_second_sweep_only(world):
    _session(world, 500)
    _transcript(world, 60 * MIN)
    assert sessions.run(world.ctx) == {}
    got = sessions.run(world.ctx)
    assert list(got) == ["500"] and "stalled" in got["500"]


def test_busy_session_with_fresh_transcript_not_flagged(world):
    _session(world, 500)
    _transcript(world, 1 * MIN)
    sessions.run(world.ctx)
    assert sessions.run(world.ctx) == {}


def test_shell_status_alone_not_flagged(world):
    _session(world, 500, status="shell", status_age=3 * HOUR)
    _transcript(world, 3 * HOUR)
    sessions.run(world.ctx)
    assert sessions.run(world.ctx) == {}


def test_orphan_child_of_finished_parent_flagged(world):
    _session(world, 500)
    _agent(world, "p1", {"spawnDepth": 1, "finished": True}, age_s=HOUR)
    _agent(world, "c1", {"spawnDepth": 2, "parentAgentId": "p1"})
    got = subagents.run(world.ctx)
    assert list(got) == ["c1"]
    ent = got["c1"].entity
    assert (ent.cls, ent.ident) == ("F3", "c1") and ent.attribution.owner_pid == 500
    assert ent.age_s == HOUR


def test_depth1_child_of_live_session_not_flagged(world):
    _session(world, 500)
    _agent(world, "p1", {"spawnDepth": 0, "finished": True}, age_s=HOUR)
    _agent(world, "c1", {"spawnDepth": 1, "parentAgentId": "p1"})
    assert subagents.run(world.ctx) == {}


def test_child_of_unfinished_parent_not_flagged(world):
    _session(world, 500)
    _agent(world, "p1", {"spawnDepth": 1}, age_s=HOUR)
    _agent(world, "c1", {"spawnDepth": 2, "parentAgentId": "p1"})
    assert subagents.run(world.ctx) == {}


def test_finished_child_not_flagged(world):
    _session(world, 500)
    _agent(world, "p1", {"spawnDepth": 1, "finished": True}, age_s=HOUR)
    _agent(world, "c1", {"spawnDepth": 2, "parentAgentId": "p1", "finished": True})
    assert subagents.run(world.ctx) == {}


def test_recently_finished_parent_not_flagged(world):
    _session(world, 500)
    _agent(world, "p1", {"spawnDepth": 1, "finished": True}, age_s=60)
    _agent(world, "c2", {"spawnDepth": 2, "parentAgentId": "p1"})
    assert subagents.run(world.ctx) == {}


def test_malformed_meta_skipped(world):
    _session(world, 500)
    _agent(world, "p1", "{not json", age_s=HOUR)
    _agent(world, "c1", {"spawnDepth": 2, "parentAgentId": "p1"})
    _agent(world, "c2", "[]")
    _agent(world, "c3", {"spawnDepth": "two", "parentAgentId": "p1"})
    assert subagents.run(world.ctx) == {}


def test_runaway_flags_young_big_process(world):
    world.add(700, 30, ["python", "big.py"], rss_kb=13 * 1024 * 1024)
    world.add(701, 30, ["python", "small.py"], rss_kb=1024 * 1024)
    got = runaway.run(world.ctx)
    assert list(got) == ["700"]
    ent = got["700"].entity
    assert (ent.cls, ent.ident, ent.proc_start) == ("F8", 700, ticks_for_age(30))


def test_runaway_process_that_vanishes_while_its_start_ticks_are_read_is_skipped(world, monkeypatch):
    world.add(700, 30, ["python", "big.py"], rss_kb=13 * 1024 * 1024)
    world.add(701, 30, ["python", "big2.py"], rss_kb=13 * 1024 * 1024)
    _vanish_start_ticks(monkeypatch, 700)
    assert list(runaway.run(world.ctx)) == ["701"]


def test_runaway_ignore_not_applied_to_harness_child(world):
    world.cfg["sweep"]["ignore_procs"] = ["bigsvc"]
    big = 13 * 1024 * 1024
    world.add(600, 100, ["claude"])
    world.add(700, 30, ["bigsvc"], rss_kb=big)
    world.add(701, 30, ["bigsvc", "--child"], rss_kb=big, environ={"CLAUDE_PID": "600"})
    assert list(runaway.run(world.ctx)) == ["701"]


def _pressure_world(world, monkeypatch, avail_gb):
    mi = world.tmp / "meminfo"
    mi.write_text(f"MemTotal: 33554432 kB\nMemAvailable: {avail_gb * 1024 * 1024} kB\n")
    monkeypatch.setenv("ORCHKIT_MEMINFO", str(mi))
    _session(world, 500, name="alpha")
    world.add(800, 60, ["java"], ppid=1, rss_kb=3 * 1024 * 1024, environ={"CLAUDE_PID": "500"})
    world.add(801, 60, ["node"], rss_kb=2 * 1024 * 1024)
    world.add(802, 60, ["vim"], rss_kb=1 * 1024 * 1024)
    world.add(803, 60, ["tiny"], rss_kb=1024)


def test_pressure_line_lists_top_three_with_sessions(world, monkeypatch):
    _pressure_world(world, monkeypatch, avail_gb=1)
    got = runaway.run(world.ctx)
    assert list(got) == ["pressure"] and got["pressure"].entity is None
    text = str(got["pressure"])
    assert text.index("java") < text.index("node") < text.index("vim") and "tiny" not in text
    assert "(alpha)" in text and "no session" in text


def test_no_pressure_line_when_memory_is_fine(world, monkeypatch):
    _pressure_world(world, monkeypatch, avail_gb=16)
    assert runaway.run(world.ctx) == {}


def test_missing_psi_file_not_broken(world, monkeypatch):
    _pressure_world(world, monkeypatch, avail_gb=16)
    assert not (world.proc / "pressure").exists()
    assert runaway.run(world.ctx) == {}
    (world.proc / "pressure").mkdir()
    (world.proc / "pressure" / "memory").write_text("some avg10=35.00 avg60=1.00 avg300=0.00 total=1\n")
    assert list(runaway.run(world.ctx)) == ["pressure"]


def test_waiting_session_with_seconds_stamp(world):
    _session(world, 500, waiting_for="approval", status_age=20 * MIN)
    f = world.tmp / "home/.claude/sessions/500.json"
    rec = json.loads(f.read_text())
    rec["statusUpdatedAt"] = NOW - 20 * MIN
    f.write_text(json.dumps(rec))
    assert list(sessions.run(world.ctx)) == ["500"]


def test_psi_equal_to_threshold_flags(world):
    (world.proc / "pressure").mkdir()
    (world.proc / "pressure" / "memory").write_text("some avg10=20.00 avg60=1.00 avg300=0.00 total=1\n")
    world.add(800, 60, ["java"], rss_kb=1024 * 1024)
    assert list(runaway.run(world.ctx)) == ["pressure"]
