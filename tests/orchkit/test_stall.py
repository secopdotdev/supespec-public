"""A run is stopped only for lack of progress (no new output and no CPU use), never for its total time."""
import os
import signal
import subprocess
import sys
import textwrap
import time

import pytest

from orchkit import stall

WINDOW = 2
# Every run meant to outlive the window takes more than twice WINDOW by construction (a sleep never returns early), and
# every run meant to be stopped would end by itself with 0, or never: no test here has to read a clock.
QUIET_WORK = "import time\nend = time.monotonic() + 5\nwhile time.monotonic() < end:\n    pass\n"


def _start(argv, group=True):
    return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            start_new_session=group)


def _follow(proc, window=WINDOW):
    got = {"out": b"", "err": b""}

    def sink(name, data):
        got[name] += data

    return stall.follow(proc, window, sink, grace_s=2), got


def _alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def _gone(pid):
    """A killed process takes a moment to end: look a bounded number of times."""
    for _ in range(200):
        if not _alive(pid):
            return True
        time.sleep(0.02)
    return False


def test_a_run_that_keeps_printing_outlives_the_window():
    proc = _start(["bash", "-c", "for i in $(seq 12); do echo line $i; sleep 0.4; done; echo late >&2"])
    stalled, got = _follow(proc)
    assert not stalled
    assert proc.returncode == 0
    assert got["out"].splitlines() == [f"line {n}".encode() for n in range(1, 13)] and got["err"] == b"late\n"


@pytest.mark.parametrize("group", [True, False])
def test_a_quiet_run_that_uses_the_cpu_outlives_the_window(group):
    proc = _start([sys.executable, "-c", QUIET_WORK], group)
    stalled, _ = _follow(proc)
    assert not stalled
    assert proc.returncode == 0


def test_work_done_in_a_grandchild_counts():
    proc = _start(["bash", "-c", f'"{sys.executable}" -c "$1"; echo done', "x", QUIET_WORK])
    stalled, got = _follow(proc)
    assert not stalled
    assert got["out"] == b"done\n"


def test_the_command_is_signalled_before_what_it_started(monkeypatch):
    sent = []
    monkeypatch.setattr(os, "killpg", lambda *args: None)
    monkeypatch.setattr(os, "kill", lambda pid, signum: sent.append(pid))
    stall._send(50, [51, 50, 52], signal.SIGTERM)
    assert sent == [50, 51, 52]


@pytest.mark.parametrize("group", [True, False])
def test_a_silent_idle_run_is_stopped_with_its_children(tmp_path, group):
    pidfile = tmp_path / "pid"
    proc = _start(["bash", "-c", f"echo started; sleep 60 & echo $! > '{pidfile}'; wait"], group)
    stalled, got = _follow(proc)
    assert stalled
    assert got["out"] == b"started\n"
    assert proc.returncode not in (None, 0)  # left to run, `wait` ends with 0
    assert not _alive(int(pidfile.read_text()))


def test_a_silent_polling_loop_is_not_progress():
    proc = _start(["bash", "-c", "while true; do sleep 0.5; done"])
    stalled, _ = _follow(proc)
    assert stalled
    assert proc.returncode not in (None, 0)


def test_a_child_that_ignores_term_is_killed():
    proc = _start(["bash", "-c", "trap '' TERM; sleep 60"])
    stalled, _ = _follow(proc, window=1)
    assert stalled
    assert proc.returncode == -9  # TERM was ignored, so only KILL ended it


@pytest.mark.parametrize("group", [True, False])
def test_a_grandchild_that_ignores_term_is_killed_after_its_parent_is_gone(tmp_path, group):
    pidfile = tmp_path / "pid"
    deaf = f"trap \"\" TERM; echo $$ > '{pidfile}'; exec sleep 60"
    proc = _start(["bash", "-c", 'bash -c "$1" & wait', "x", deaf], group)
    try:
        stalled, _ = _follow(proc, window=1)
        assert stalled
        assert _gone(int(pidfile.read_text()))
    finally:
        if pidfile.exists() and _alive(int(pidfile.read_text())):
            os.kill(int(pidfile.read_text()), 9)


def test_a_leftover_holding_the_pipe_keeps_the_commands_own_result(tmp_path):
    pidfile, ran_out = tmp_path / "pid", tmp_path / "ran-out"
    proc = _start(["bash", "-c", f"(sleep 60; touch '{ran_out}') & echo $! > '{pidfile}'; echo result; exit 3"])
    stalled, got = _follow(proc)
    assert not stalled
    assert proc.returncode == 3
    assert got["out"] == b"result\n"
    assert not ran_out.exists()  # the result came back while the leftover was still running
    assert not _alive(int(pidfile.read_text()))


def test_without_a_cpu_reading_only_output_counts(monkeypatch):
    monkeypatch.setattr(stall, "tree_cpu_s", lambda pid: None)
    proc = _start([sys.executable, "-c", QUIET_WORK])
    stalled, _ = _follow(proc)
    assert stalled
    assert proc.returncode not in (None, 0)


def test_command_line_passes_output_and_exit_code_through(tmp_path):
    script = tmp_path / "s.sh"
    script.write_text(textwrap.dedent("""\
        for i in $(seq 6); do echo tick $i; sleep 0.5; done
        echo oops >&2
        exit 5
        """))
    done = subprocess.run([sys.executable, stall.__file__, "--stall-s", "2", "--", "bash", str(script)],
                          capture_output=True, text=True, cwd=tmp_path, env=dict(os.environ))
    assert done.returncode == 5
    assert done.stdout.splitlines()[-1] == "tick 6"
    assert done.stderr == "oops\n"


def test_command_line_stops_a_stalled_command_with_124(tmp_path):
    done = subprocess.run([sys.executable, stall.__file__, "--stall-s", "1", "--", "sleep", "60"],
                          capture_output=True, text=True, cwd=tmp_path)
    assert done.returncode == 124
    assert "no progress for 1s" in done.stderr


def test_command_line_with_an_exit_file_writes_the_code_and_keeps_what_is_left_running(tmp_path):
    done, left = tmp_path / "exit", tmp_path / "left"
    child = ("import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)']); "
             "open(sys.argv[1], 'w').write(str(p.pid)); sys.exit(3)")
    run = subprocess.run([sys.executable, "-I", stall.__file__, "--stall-s", "2", "--exit-file", str(done), "--",
                          sys.executable, "-c", child, str(left)], capture_output=True, timeout=60)
    pid = int(left.read_text())
    try:
        assert run.returncode == 3 and done.read_text() == "3\n"
        os.kill(pid, 0)  # still there
    finally:
        os.kill(pid, 9)


def test_command_line_rejects_a_bad_call(tmp_path):
    for argv in ([], ["--stall-s", "0", "--", "true"], ["--stall-s", "1"], ["--stall-s", "x", "--", "true"]):
        done = subprocess.run([sys.executable, stall.__file__, *argv], capture_output=True, text=True, cwd=tmp_path)
        assert done.returncode == 64, argv
