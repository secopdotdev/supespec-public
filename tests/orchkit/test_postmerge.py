import http.server
import importlib
import json
import os
import socket
import subprocess
import sys
import time
import threading
import types
from pathlib import Path

import pytest

from orchkit import cli, config, postmerge, statefile

PY = sys.executable
TOUCH = "import sys; open(sys.argv[1], 'a').write(sys.argv[2] + '\\n')"
EXISTS = "import os, sys; sys.exit(0 if os.path.exists(sys.argv[1]) else 1)"


class Clock:
    """A fake clock: sleep advances it, and an optional hook sees every sleep."""

    def __init__(self):
        self.t = 0.0
        self.sleeps = 0
        self.hook = None

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds
        self.sleeps += 1
        if self.hook:
            self.hook(self)


class Env:
    def __init__(self, tmp_path, clock):
        self.tmp = tmp_path
        self.clock = clock
        self.state = tmp_path / "state"
        self.state.mkdir()
        self.cfg = config.defaults()
        self.cfg["project"]["state_dir"] = str(self.state)
        self.file = self.state / "post-merge.json"

    def marker(self, name):
        return self.tmp / name

    def touch_step(self, name, marker, text=None):
        return {"name": name, "cmd": [PY, "-c", TOUCH, str(self.marker(marker)), text or name]}

    def lines(self, marker):
        path = self.marker(marker)
        return path.read_text().splitlines() if path.exists() else []

    def steps(self, *steps):
        self.cfg["post_merge"]["steps"] = list(steps)

    def ctx(self, budget_s=160):
        return {"cfg": self.cfg, "budget_s": budget_s, "repo_root": self.tmp, "state_dir": self.state}

    def run(self, capsys, *args, budget_s=160, apply=True):
        argv = list(args) if args else ["--branch", "feat"]
        if apply and "--apply" not in argv:
            argv.append("--apply")
        code = postmerge.main(argv, self.ctx(budget_s))
        cap = capsys.readouterr()
        return code, cap.out + cap.err

    def record(self, branch="feat"):
        return statefile.load(self.file)["branches"][branch]


@pytest.fixture
def env(tmp_path, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(postmerge, "clock", clock.now)
    monkeypatch.setattr(postmerge, "sleep", clock.sleep)
    return Env(tmp_path, clock)


@pytest.fixture
def server():
    """A loopback HTTP server whose status code the test can change."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(srv.status)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.status = 200
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    srv.url = f"http://127.0.0.1:{srv.server_address[1]}/health"
    yield srv
    srv.shutdown()
    srv.server_close()
    thread.join(5)


# --- step kinds -------------------------------------------------------------

def test_cmd_runs_its_argv_without_a_shell(env, capsys):
    literal = "a b; $(touch injected) `x`"
    env.steps({"name": "one", "cmd": [PY, "-c", TOUCH, str(env.marker("m")), literal]})
    code, out = env.run(capsys)
    assert code == 0
    assert env.lines("m") == [literal]
    assert not env.marker("injected").exists()
    assert out.splitlines()[0].startswith("ok one ")


def test_cmd_runs_in_the_repo_root_when_the_config_has_no_directory(env, capsys):
    env.steps({"name": "one", "cmd": [PY, "-c", "import os; open('cwd.txt', 'w').write(os.getcwd())"]})
    code, _ = env.run(capsys)
    assert code == 0
    assert (env.tmp / "cwd.txt").read_text() == str(env.tmp)


def test_a_failing_cmd_is_a_FAIL_line_and_exit_2(env, capsys):
    env.steps({"name": "bad", "cmd": [PY, "-c", "import sys; print('boom'); sys.exit(3)"]})
    code, out = env.run(capsys)
    assert code == 2
    assert "FAIL bad exit 3" in out
    assert "boom" in out


def test_a_missing_executable_is_a_FAIL_not_a_crash(env, capsys):
    env.steps({"name": "gone", "cmd": [str(env.tmp / "no-such-binary")]})
    code, out = env.run(capsys)
    assert code == 2
    assert "FAIL gone" in out


def test_wait_http_passes_on_200(env, server, capsys):
    env.steps({"name": "health", "wait_http": server.url, "timeout_s": 30})
    code, out = env.run(capsys)
    assert code == 0
    assert out.startswith("ok health ")
    assert env.clock.sleeps == 0


def test_wait_http_polls_every_2_s_until_it_is_2xx(env, server, capsys):
    server.status = 503

    def flip(clock):
        if clock.sleeps == 3:
            server.status = 200

    env.clock.hook = flip
    env.steps({"name": "health", "wait_http": server.url, "timeout_s": 80})
    code, out = env.run(capsys)
    assert code == 0
    assert env.clock.sleeps == 3
    assert env.clock.t == 6.0


def test_wait_http_fails_on_timeout(env, server, capsys):
    server.status = 503
    env.steps({"name": "health", "wait_http": server.url, "timeout_s": 10})
    code, out = env.run(capsys)
    assert code == 2
    assert "FAIL health timeout 10s" in out
    assert env.record()["status"] == "failed"


def test_wait_http_with_nothing_listening_fails_on_timeout(env, capsys):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env.steps({"name": "health", "wait_http": f"http://127.0.0.1:{port}/x", "timeout_s": 6})
    code, out = env.run(capsys)
    assert code == 2
    assert "FAIL health timeout 6s" in out


@pytest.mark.parametrize("host", [
    "127.0.0.1", "127.0.0.2", "127.255.255.254", "localhost", "LOCALHOST", "::1",
])
def test_loopback_hosts_are_accepted(host):
    assert postmerge.loopback_host(host)


@pytest.mark.parametrize("host", [
    "example.com", "127.0.0.1.example.com", "192.0.2.1", "0.0.0.0", "128.0.0.1", "::", "::2",
    "::ffff:127.0.0.1", "localhost.example.com", "evil-localhost", "", "126.255.255.255",
])
def test_other_hosts_are_refused(host):
    assert not postmerge.loopback_host(host)


@pytest.mark.parametrize("url", [
    "http://example.com/health",
    "http://127.0.0.1.example.com/health",
    "http://127.0.0.1@example.com/health",
    "http://192.0.2.1:8765/health",
    "ftp://127.0.0.1/health",
    "http:///health",
])
def test_a_non_loopback_url_exits_2_before_any_step_connection_or_lookup(env, capsys, monkeypatch, url):
    def no_lookup(*args, **kwargs):
        raise AssertionError("name lookup attempted")

    def no_connect(*args, **kwargs):
        raise AssertionError("connection attempted")

    monkeypatch.setattr(socket, "getaddrinfo", no_lookup)
    monkeypatch.setattr(socket, "create_connection", no_connect)
    env.steps(env.touch_step("first", "m"), {"name": "health", "wait_http": url, "timeout_s": 5})
    code, out = env.run(capsys)
    assert code == 2
    assert "health" in out
    assert env.lines("m") == []  # the refusal comes before any step runs
    assert not env.file.exists()


def test_wait_cmd_polls_until_exit_0(env, capsys):
    flag = env.marker("flag")

    def make(clock):
        if clock.sleeps == 2:
            flag.write_text("1")

    env.clock.hook = make
    env.steps({"name": "up", "wait_cmd": [PY, "-c", EXISTS, str(flag)], "timeout_s": 30})
    code, out = env.run(capsys)
    assert code == 0
    assert env.clock.sleeps == 2
    assert out.startswith("ok up ")


def test_wait_cmd_fails_on_timeout(env, capsys):
    env.steps({"name": "up", "wait_cmd": [PY, "-c", EXISTS, str(env.marker("never"))], "timeout_s": 7})
    code, out = env.run(capsys)
    assert code == 2
    assert "FAIL up timeout 7s" in out


def test_cmd_with_timeout_s_runs_once_and_does_not_retry(env, capsys):
    env.steps({"name": "restart", "cmd": [PY, "-c", TOUCH + "; sys.exit(1)", str(env.marker("n")), "x"],
               "timeout_s": 30})
    code, out = env.run(capsys)
    assert code == 2
    assert env.lines("n") == ["x"]
    assert env.clock.sleeps == 0
    assert "FAIL restart exit 1" in out


def test_wait_cmd_cannot_be_combined_with_cmd_or_be_empty(env, capsys):
    env.steps({"name": "x", "wait_cmd": [PY, "-c", "pass"], "cmd": [PY, "-c", "pass"]})
    assert env.run(capsys)[0] == 2
    env.steps({"name": "x", "wait_cmd": []})
    assert env.run(capsys)[0] == 2


def test_hooks_run_in_the_config_files_directory(env, capsys, monkeypatch):
    sub = env.tmp / "deep" / "conf"
    sub.mkdir(parents=True)
    toml = sub / "c.toml"
    argv = json.dumps([PY, "-c", "import os; open('cwd.txt', 'w').write(os.getcwd())"])
    toml.write_text(f'[project]\nstate_dir = "{env.state}"\n[post_merge]\nsteps = [{{ name = "a", cmd = {argv} }}]\n')
    code = cli.main(["--config", str(toml), "post-merge", "--branch", "feat", "--apply"])
    assert code == 0
    assert (sub / "cwd.txt").read_text() == str(sub)
    assert not (env.tmp / "cwd.txt").exists()


def test_a_cmd_that_reads_stdin_gets_end_of_input(env, capsys):
    env.steps({"name": "in", "cmd": [PY, "-c", "import sys; sys.exit(0 if sys.stdin.read() == '' else 1)"]})
    assert env.run(capsys)[0] == 0


# --- the budget bounds every child run ----------------------------------------

@pytest.fixture
def timeouts(monkeypatch):
    """Record the timeout each child run is given; nothing is really run."""
    seen = []

    def fake_run(argv, **kwargs):
        seen.append(kwargs["timeout"])
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(postmerge.subprocess, "run", fake_run)
    return seen


@pytest.fixture
def watched(monkeypatch):
    """Record how long each `cmd` run is watched; the command itself really runs."""
    seen, real = [], postmerge._wait

    def spy(job, proc, seconds):
        seen.append(round(seconds))
        return real(job, proc, seconds)

    monkeypatch.setattr(postmerge, "_wait", spy)
    return seen


def test_a_plain_cmd_is_watched_for_the_remaining_budget(env, capsys, watched):
    env.steps({"name": "a", "cmd": [PY, "-c", "pass"]})
    assert env.run(capsys, budget_s=50)[0] == 0
    assert watched == [50]


def test_cmd_timeout_s_bounds_the_watch_but_never_beyond_the_budget(env, capsys, watched):
    env.steps({"name": "a", "cmd": [PY, "-c", "pass"], "timeout_s": 10},
              {"name": "b", "cmd": [PY, "-c", "pass"], "timeout_s": 500})
    assert env.run(capsys, budget_s=50)[0] == 0
    assert watched == [10, 50]


def test_a_cmd_that_overruns_its_timeout_is_a_FAIL(env, capsys):
    env.steps({"name": "slow", "cmd": [PY, "-c", "import time; time.sleep(30)"], "timeout_s": 1})
    code, out = env.run(capsys)
    assert code == 2
    assert "FAIL slow timed out" in out


@pytest.mark.parametrize("extra", [{}, {"timeout_s": 500}])
def test_a_cmd_cut_off_by_the_budget_is_PENDING_not_FAIL(env, capsys, extra):
    env.steps({"name": "slow", "cmd": [PY, "-c", "import time; time.sleep(30)"], **extra})
    code, out = env.run(capsys, budget_s=1)
    assert code == 1
    assert "PENDING slow" in out and "FAIL" not in out
    assert env.record()["pending_step"] == "slow"


SLOW = ("import sys, time; open(sys.argv[1], 'a').write('start\\n'); time.sleep(float(sys.argv[2])); "
        "print('boom'); sys.exit(int(sys.argv[3]))")


@pytest.mark.parametrize("status, expected, line", [(0, 0, "ok slow"), (3, 2, "FAIL slow exit 3")])
def test_a_cmd_longer_than_the_budget_runs_on_and_resume_collects_its_result(env, capsys, status, expected, line):
    env.steps({"name": "slow", "cmd": [PY, "-c", SLOW, str(env.marker("starts")), "2", str(status)]})
    code, out = env.run(capsys, budget_s=1)
    assert code == 1 and "PENDING slow" in out, out
    code, out = env.run(capsys, "--branch", "feat", "--resume", budget_s=30)
    assert code == expected and line in out, out
    assert env.lines("starts") == ["start"]  # run once, never killed and started over
    if status:
        assert "boom" in out


def test_a_fresh_run_attaches_to_a_cmd_that_is_still_running(env, capsys):
    env.steps({"name": "slow", "cmd": [PY, "-c", SLOW, str(env.marker("starts")), "2", "0"]})
    assert env.run(capsys, budget_s=1)[0] == 1
    code, out = env.run(capsys, budget_s=30)
    assert code == 0 and env.lines("starts") == ["start"], out


def test_a_finished_cmd_nobody_collected_is_run_again_by_a_fresh_run(env, capsys):
    env.steps({"name": "slow", "cmd": [PY, "-c", SLOW, str(env.marker("starts")), "1.5", "0"]})
    assert env.run(capsys, budget_s=1)[0] == 1
    time.sleep(2.5)  # it ends while no post-merge is watching
    assert env.run(capsys, budget_s=30)[0] == 0
    assert env.lines("starts") == ["start", "start"]


HEARTBEAT = ("import os, sys, time\nopen(sys.argv[1], 'w').write(str(os.getpid()))\nwhile True:\n"
             "    print('waiting', flush=True)\n    time.sleep(0.2)\n")


def ended(pid):
    """Look a bounded number of times for the process to be gone (or a zombie)."""
    for _ in range(600):
        try:
            if Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                return True
        except OSError:
            return True
        time.sleep(0.02)
    return False


def test_a_cmd_past_its_own_timeout_s_is_stopped_with_nobody_watching(env, capsys):
    pid = env.marker("pid")
    env.steps({"name": "beat", "cmd": [PY, "-c", HEARTBEAT, str(pid)], "timeout_s": 2})
    try:
        code, out = env.run(capsys, budget_s=1)
        assert code == 1 and "PENDING beat" in out, out
        assert ended(int(pid.read_text()))  # no post-merge call is running now
        code, out = env.run(capsys, "--branch", "feat", "--resume")
        assert code == 2 and "FAIL beat timed out" in out, out
    finally:
        if pid.exists() and not ended(int(pid.read_text())):
            os.kill(int(pid.read_text()), 9)


def test_what_a_cmd_leaves_on_its_output_lives_on(env, capsys):
    pid, go, served = env.marker("pid"), env.marker("go"), env.marker("served")
    server = (f"import os, time\nopen({str(pid)!r}, 'w').write(str(os.getpid()))\n"
              f"for _ in range(3000):\n    if os.path.exists({str(go)!r}):\n        break\n    time.sleep(0.02)\n"
              f"print('first log line', flush=True)\nopen({str(served)!r}, 'w').close()\n")
    start = (f"import os, subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', sys.argv[1]])\n"
             f"while not os.path.exists({str(pid)!r}):\n    time.sleep(0.02)\n")
    env.steps({"name": "up", "cmd": [PY, "-c", start, server]})
    try:
        code, out = env.run(capsys, budget_s=30)
        assert code == 0 and "ok up" in out, out
        go.touch()  # it writes only now, long after the step has been reported
        assert ended(int(pid.read_text()))
        assert served.exists()
    finally:
        if pid.exists() and not ended(int(pid.read_text())):
            os.kill(int(pid.read_text()), 9)


def _repo_with_branch(path):
    def git(*args):
        subprocess.run(["git", "-C", str(path), "-c", "user.useConfigOnly=false", *args], check=True,
                       capture_output=True, env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                                                 "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "base")
    git("checkout", "-q", "-b", "feat")
    return git


@pytest.mark.parametrize("change", ["another merge", "another command"])
def test_an_older_run_still_going_is_neither_joined_nor_doubled(env, capsys, change):
    git = _repo_with_branch(env.tmp)
    starts, go = env.marker("starts"), env.marker("go")
    hold = ("import os, sys, time\nopen(sys.argv[1], 'a').write('start\\n')\n"
            "for _ in range(3000):\n    if os.path.exists(sys.argv[2]):\n        break\n    time.sleep(0.02)\n"
            "time.sleep(1)\n")  # still ending when the next run comes: that run waits for it
    step = {"name": "deploy", "cmd": [PY, "-c", hold, str(starts), str(go)]}
    env.steps(step)
    try:
        assert env.run(capsys, budget_s=1)[0] == 1
        if change == "another merge":
            git("commit", "-q", "--allow-empty", "-m", "more work")
        else:
            env.steps({**step, "cmd": [*step["cmd"], "v2"]})
        code, out = env.run(capsys, budget_s=1)
        assert code == 1 and "PENDING deploy (an earlier run of this step is still going" in out, out
        assert env.lines("starts") == ["start"]
    finally:
        go.touch()
    code, out = env.run(capsys, "--branch", "feat", "--resume", budget_s=30)
    assert code == 0, out
    assert env.lines("starts") == ["start", "start"]


def test_a_cmd_that_runs_on_is_stopped_only_when_it_makes_no_progress(env, capsys, monkeypatch):
    monkeypatch.setattr(postmerge, "STEP_STALL_S", 1)
    env.steps({"name": "hung", "cmd": [PY, "-c", "import time; time.sleep(30)"]})
    code, out = env.run(capsys, budget_s=30)
    assert code == 2 and "FAIL hung made no progress" in out, out


@pytest.mark.parametrize("flag", ["--key", "--plan"])
def test_an_empty_key_or_plan_is_a_usage_error(env, capsys, flag):
    env.steps({"name": "clean", "cleanup": True})
    code, out = env.run(capsys, "--branch", "feat", flag, "")
    assert code == 64 and "usage" in out


def test_a_plain_cmd_is_not_started_once_the_budget_is_gone(env, capsys, monkeypatch):
    flag = env.marker("flag")
    real = postmerge.Run._exec
    # The last attempt starts at a spent budget, so it gets 0.1 s of real time, which a loaded host needs to start
    # python. The fake clock holds this test's budget; test_each_wait_cmd_attempt_is_bounded_by_the_budget holds that.
    monkeypatch.setattr(postmerge.Run, "_exec", lambda self, argv, timeout: real(self, argv, 30))

    def make(clock):
        flag.write_text("1")

    env.clock.hook = make
    env.steps({"name": "up", "wait_cmd": [PY, "-c", EXISTS, str(flag)]}, env.touch_step("after", "log"))
    code, out = env.run(capsys, budget_s=2)  # the first wait uses the whole budget
    assert code == 1
    assert "PENDING after" in out
    assert env.lines("log") == []
    assert env.record()["pending_step"] == "after"


@pytest.mark.parametrize("budget, expected", [(5, 5), (100, postmerge.ATTEMPT_TIMEOUT_S)])
def test_each_wait_cmd_attempt_is_bounded_by_the_budget(env, capsys, timeouts, budget, expected):
    env.steps({"name": "up", "wait_cmd": ["x"], "timeout_s": 30})
    assert env.run(capsys, budget_s=budget)[0] == 0
    assert timeouts == [expected]


@pytest.mark.parametrize("budget, expected", [(5, 5), (100, postmerge.ATTEMPT_TIMEOUT_S)])
def test_each_idle_probe_is_bounded_by_the_budget(env, capsys, timeouts, budget, expected):
    env.steps({"name": "w", "cmd": [PY, "-c", "pass"], "when_idle": ["y"]})
    assert env.run(capsys, budget_s=budget)[0] == 0
    assert timeouts[0] == expected


def idle_step(env, idle_timeout_s=1800):
    return {
        "name": "worker",
        "cmd": [PY, "-c", TOUCH, str(env.marker("ran")), "worker"],
        "when_idle": [PY, "-c", EXISTS, str(env.marker("idle"))],
        "idle_timeout_s": idle_timeout_s,
    }


def test_when_idle_runs_cmd_only_after_the_idle_command_exits_0(env, capsys):
    seen = []

    def go_idle(clock):
        seen.append(env.marker("ran").exists())
        if clock.sleeps == 3:
            env.marker("idle").write_text("1")

    env.clock.hook = go_idle
    env.steps(idle_step(env))
    code, out = env.run(capsys)
    assert code == 0
    assert seen == [False, False, False]  # cmd had not run while the host was busy
    assert env.lines("ran") == ["worker"]
    assert out.startswith("ok worker ")


def test_when_idle_that_is_already_idle_runs_at_once(env, capsys):
    env.marker("idle").write_text("1")
    env.steps(idle_step(env))
    code, _ = env.run(capsys)
    assert code == 0
    assert env.clock.sleeps == 0
    assert env.lines("ran") == ["worker"]


def test_when_idle_gives_PENDING_when_the_budget_is_reached_first(env, capsys):
    env.steps(idle_step(env))
    code, out = env.run(capsys, budget_s=25)
    assert code == 1
    assert "PENDING worker (busy, resume later)" in out
    assert env.lines("ran") == []
    assert env.clock.t <= 25
    rec = env.record()
    assert rec["status"] == "pending"
    assert rec["pending_step"] == "worker"
    assert rec["steps"]["worker"] == "PENDING"


def test_when_idle_fails_after_idle_timeout_when_that_comes_first(env, capsys):
    env.steps(idle_step(env, idle_timeout_s=20))
    code, out = env.run(capsys, budget_s=160)
    assert code == 2
    assert "FAIL worker idle timeout 20s" in out
    assert env.lines("ran") == []


# --- run control ------------------------------------------------------------

def test_resume_continues_from_the_pending_step_and_skips_the_done_ones(env, capsys):
    env.steps(env.touch_step("first", "log"), idle_step(env), env.touch_step("last", "log"))
    code, out = env.run(capsys, budget_s=25)
    assert code == 1
    assert env.lines("log") == ["first"]
    assert env.record()["pending_step"] == "worker"
    env.marker("idle").write_text("1")
    code, out = env.run(capsys, "--branch", "feat", "--resume")
    assert code == 0
    assert env.lines("log") == ["first", "last"]  # "first" was not run again
    assert env.lines("ran") == ["worker"]
    assert "skip first" in out
    rec = env.record()
    assert rec["status"] == "ok" and rec["pending_step"] is None
    assert rec["steps"] == {"first": "ok", "worker": "ok", "last": "ok"}


def test_without_resume_every_step_runs_again(env, capsys):
    env.steps(env.touch_step("first", "log"))
    env.run(capsys)
    env.run(capsys)
    assert env.lines("log") == ["first", "first"]


def test_resume_reruns_a_failed_step(env, capsys):
    env.steps(env.touch_step("first", "log"), {"name": "gate", "cmd": [PY, "-c", EXISTS, str(env.marker("ok"))]},
              env.touch_step("last", "log"))
    code, _ = env.run(capsys)
    assert code == 2
    env.marker("ok").write_text("1")
    code, _ = env.run(capsys, "--branch", "feat", "--resume")
    assert code == 0
    assert env.lines("log") == ["first", "last"]


def test_the_first_FAIL_stops_the_run_with_exit_2(env, capsys):
    env.steps(
        env.touch_step("a", "log"),
        {"name": "b", "cmd": [PY, "-c", "import sys; sys.exit(1)"]},
        env.touch_step("c", "log"),
    )
    code, out = env.run(capsys)
    assert code == 2
    assert env.lines("log") == ["a"]
    assert [ln.split()[0] for ln in out.splitlines()] == ["ok", "FAIL"]
    rec = env.record()
    assert rec == {"status": "failed", "pending_step": "b", "steps": {"a": "ok", "b": "FAIL"}}


def test_dry_run_prints_the_steps_and_runs_nothing(env, server, capsys, monkeypatch):
    server.status = 503
    env.steps(
        env.touch_step("a", "log"),
        {"name": "health", "wait_http": server.url, "timeout_s": 5},
        idle_step(env),
        {"name": "cleanup", "cleanup": True},
    )
    monkeypatch.setitem(sys.modules, "orchkit.cleanup", None)
    code, out = env.run(capsys, "--branch", "feat", "--dry-run")
    assert code == 0
    for name in ("a", "health", "worker", "cleanup"):
        assert name in out
    assert env.lines("log") == [] and env.lines("ran") == []
    assert env.clock.sleeps == 0
    assert not env.file.exists()


def test_a_second_concurrent_run_prints_busy_and_exits_1(env, capsys):
    env.steps(env.touch_step("a", "log"))
    with statefile.locked(env.file, nonblocking=True):
        code, out = env.run(capsys)
    assert code == 1
    assert "busy" in out
    assert env.lines("log") == []
    code, _ = env.run(capsys)  # the lock was released
    assert code == 0


def test_a_branch_is_required(env, capsys):
    code, out = env.run(capsys, "--plan", "p")
    assert code == 64
    assert "--branch" in out


def test_an_unknown_argument_is_a_usage_error(env, capsys):
    code, out = env.run(capsys, "--branch", "feat", "--frobnicate")
    assert code == 64


def test_a_step_with_two_actions_is_refused_before_anything_runs(env, capsys, server):
    env.steps(env.touch_step("a", "log"), {"name": "x", "cmd": [PY, "-c", "pass"], "wait_http": server.url})
    code, out = env.run(capsys)
    assert code == 2
    assert env.lines("log") == []


def test_plan_and_key_fill_the_step_argv(env, capsys):
    env.steps({"name": "one", "cmd": [PY, "-c", TOUCH, str(env.marker("m")), "{plan}/{key}"]})
    code, _ = env.run(capsys, "--branch", "feat", "--plan", "p1", "--key", "k1")
    assert code == 0
    assert env.lines("m") == ["p1/k1"]


# --- the record --------------------------------------------------------------

def test_the_record_holds_status_pending_step_and_steps_per_branch(env, capsys):
    env.steps(env.touch_step("a", "log"), env.touch_step("b", "log"))
    code, _ = env.run(capsys)
    assert code == 0
    assert json.loads(env.file.read_text())["branches"]["feat"] == {
        "status": "ok", "pending_step": None, "steps": {"a": "ok", "b": "ok"},
    }


def test_the_record_keeps_cleanup_reports_and_other_branches(env, capsys):
    statefile.save(env.file, {
        "cleanup_reports": ["old-1", "old-2"],
        "branches": {"other": {"status": "pending", "pending_step": "x", "steps": {"x": "PENDING"}}},
    })
    env.steps(env.touch_step("a", "log"))
    code, _ = env.run(capsys)
    assert code == 0
    data = statefile.load(env.file)
    assert data["cleanup_reports"] == ["old-1", "old-2"]
    assert data["branches"]["other"]["status"] == "pending"
    assert data["branches"]["feat"]["status"] == "ok"


def test_a_corrupt_record_is_exit_2_and_runs_nothing(env, capsys):
    env.file.write_text("{not json")
    env.steps(env.touch_step("a", "log"))
    code, out = env.run(capsys)
    assert code == 2
    assert env.lines("log") == []


def test_the_run_is_reachable_through_the_command_line(env, capsys, monkeypatch):
    toml = env.tmp / "c.toml"
    argv = json.dumps([PY, "-c", TOUCH, str(env.marker("log")), "a"])  # a JSON string is a valid TOML string
    toml.write_text(
        f'[project]\nstate_dir = "{env.state}"\n'
        f'[post_merge]\nsteps = [{{ name = "a", cmd = {argv} }}]\n'
    )
    code = cli.main(["--config", str(toml), "post-merge", "--branch", "feat", "--apply"])
    assert code == 0
    assert env.lines("log") == ["a"]
    assert env.record()["status"] == "ok"


# --- cleanup step ------------------------------------------------------------

def stub_cleanup(monkeypatch, lines, code):
    calls = []
    mod = types.ModuleType("orchkit.cleanup")

    def plan_and_apply(cfg, branch, plan, key, apply, budget_s=None):
        calls.append({"branch": branch, "plan": plan, "key": key, "apply": apply, "cfg": cfg,
                      "budget_s": budget_s})
        return lines, code

    mod.plan_and_apply = plan_and_apply
    monkeypatch.setitem(sys.modules, "orchkit.cleanup", mod)
    return calls


def test_cleanup_without_the_module_prints_not_built_and_exits_2(env, capsys, monkeypatch):
    monkeypatch.setitem(sys.modules, "orchkit.cleanup", None)
    env.steps(env.touch_step("a", "log"), {"name": "cleanup", "cleanup": True})
    code, out = env.run(capsys)
    assert code == 2
    assert "cleanup not built" in out
    assert env.lines("log") == ["a"]
    rec = env.record()
    assert rec["status"] == "failed" and rec["steps"]["cleanup"] == "FAIL"


def test_cleanup_passes_branch_plan_key_and_no_apply_and_prints_the_lines(env, capsys, monkeypatch):
    calls = stub_cleanup(monkeypatch, ["KEEP /w/x: not merged", "REPORT would delete /w/y"], 0)
    env.steps({"name": "cleanup", "cleanup": True})
    code, out = env.run(capsys, "--branch", "feat", "--plan", "p1", "--key", "k1")
    assert code == 0
    assert len(calls) == 1
    call = calls[0]
    assert (call["branch"], call["plan"], call["key"], call["apply"]) == ("feat", "p1", "k1", None)
    assert "KEEP /w/x: not merged" in out and "REPORT would delete /w/y" in out
    assert env.record()["steps"] == {"cleanup": "ok"}


def test_cleanup_code_1_is_a_done_step_and_a_final_exit_1(env, capsys, monkeypatch):
    stub_cleanup(monkeypatch, ["KEEP /w/x: not merged"], 1)
    env.steps({"name": "cleanup", "cleanup": True}, env.touch_step("after", "log"))
    code, out = env.run(capsys)
    assert code == 1
    assert "KEEP /w/x: not merged" in out
    assert env.lines("log") == ["after"]  # the step counted as done, so the run went on
    rec = env.record()
    assert rec["status"] == "ok" and rec["steps"]["cleanup"] == "ok"


def test_cleanup_code_2_fails_the_run(env, capsys, monkeypatch):
    stub_cleanup(monkeypatch, ["BROKEN git failed"], 2)
    env.steps({"name": "cleanup", "cleanup": True}, env.touch_step("after", "log"))
    code, out = env.run(capsys)
    assert code == 2
    assert "BROKEN git failed" in out
    assert env.lines("log") == []
    assert env.record()["status"] == "failed"


def test_cleanup_that_raises_fails_the_run(env, capsys, monkeypatch):
    mod = types.ModuleType("orchkit.cleanup")

    def plan_and_apply(*args, **kwargs):
        raise RuntimeError("git exploded")

    mod.plan_and_apply = plan_and_apply
    monkeypatch.setitem(sys.modules, "orchkit.cleanup", mod)
    env.steps({"name": "cleanup", "cleanup": True})
    code, out = env.run(capsys)
    assert code == 2
    assert "git exploded" in out


def test_cleanup_false_is_an_ordinary_step(env, capsys, monkeypatch):
    monkeypatch.setitem(sys.modules, "orchkit.cleanup", None)
    env.steps({"name": "a", "cmd": [PY, "-c", TOUCH, str(env.marker("log")), "a"], "cleanup": False})
    code, _ = env.run(capsys)
    assert code == 0
    assert env.lines("log") == ["a"]


def test_cleanup_gets_the_budget_that_is_left(env, capsys, monkeypatch):
    calls = stub_cleanup(monkeypatch, [], 0)
    real_wait = postmerge._wait

    def slow_wait(job, proc, wait_s):
        env.clock.t += 40  # the first step uses 40 s of the 100
        return real_wait(job, proc, wait_s)

    monkeypatch.setattr(postmerge, "_wait", slow_wait)
    env.steps(env.touch_step("a", "log"), {"name": "cleanup", "cleanup": True})
    code, _ = env.run(capsys, budget_s=100)
    assert code == 0
    assert calls[0]["budget_s"] == pytest.approx(60)


def test_cleanup_with_no_budget_left_is_pending_and_never_called(env, capsys, monkeypatch):
    calls = stub_cleanup(monkeypatch, [], 0)
    real_wait = postmerge._wait

    def slow_wait(job, proc, wait_s):
        env.clock.t += 100
        return real_wait(job, proc, wait_s)

    monkeypatch.setattr(postmerge, "_wait", slow_wait)
    env.steps(env.touch_step("a", "log"), {"name": "cleanup", "cleanup": True})
    code, out = env.run(capsys, budget_s=100)
    assert calls == []
    assert code == 1 and "PENDING cleanup" in out, (code, out)
    assert env.record()["status"] == "pending"


def test_budget_s_bounds_a_slow_real_cleanup(env, capsys, monkeypatch):
    """No stub: the real cleanup runs against a git that burns 20 fake seconds a call."""
    # test_cli plants a stand-in `orchkit.cleanup` and leaves it on the package: load the real one
    monkeypatch.delitem(sys.modules, "orchkit.cleanup", raising=False)
    cleanup = importlib.import_module("orchkit.cleanup")
    assert cleanup.__file__ == str(Path(postmerge.__file__).with_name("cleanup.py"))

    monkeypatch.setattr(cleanup, "clock", env.clock.now)
    asked = []

    def slow_git(args, cwd, timeout, binary):
        asked.append((args[0], timeout))
        env.clock.t += 20
        if args[:2] == ["rev-parse", "--show-toplevel"]:
            return 0, str(env.tmp), ""
        return 0, "", ""

    monkeypatch.setattr(cleanup, "_run_git", slow_git)
    env.steps({"name": "cleanup", "cleanup": True})
    code, out = env.run(capsys, budget_s=30)
    assert code == 1, out
    assert "budget used up" in out, out
    assert len(asked) == 2 and all(t <= 30 for _, t in asked), asked
    assert env.clock.t == 40


def test_a_cleanup_that_runs_out_of_budget_midway_is_pending_and_resume_runs_it_again(env, capsys, monkeypatch):
    monkeypatch.delitem(sys.modules, "orchkit.cleanup", raising=False)
    cleanup = importlib.import_module("orchkit.cleanup")
    monkeypatch.setattr(cleanup, "clock", env.clock.now)
    asked = []

    def slow_git(args, cwd, timeout, binary):
        asked.append(args[0])
        env.clock.t += 20
        if args[:2] == ["rev-parse", "--show-toplevel"]:
            return 0, str(env.tmp), ""
        return 0, "", ""

    monkeypatch.setattr(cleanup, "_run_git", slow_git)
    env.steps({"name": "cleanup", "cleanup": True})
    code, out = env.run(capsys, budget_s=30)
    assert code == 1, out
    assert "budget used up" in out and "PENDING cleanup" in out, out
    rec = env.record()
    assert rec["status"] == "pending" and rec["pending_step"] == "cleanup", rec
    assert rec["steps"] == {"cleanup": "PENDING"}, rec
    first = len(asked)
    assert first == 2
    code, out = env.run(capsys, "--branch", "feat", "--resume", budget_s=30)
    assert "skip cleanup" not in out, out
    assert len(asked) == first + 2, "the resume asked git again"


def test_postmerge_without_apply_runs_no_step(env, capsys):
    env.steps(env.touch_step("one", "m1"), {"name": "gone", "cleanup": True})
    code, out = env.run(capsys, apply=False)
    assert code == 0, out
    assert env.lines("m1") == [] and not env.file.exists()
    assert "would run one" in out and "would run gone" in out and "--apply" in out


def test_postmerge_safety_apply_in_config_runs_steps(env, capsys):
    env.cfg["safety"]["apply"] = {"post_merge": True}
    env.steps(env.touch_step("one", "m1"))
    code, out = env.run(capsys, apply=False)
    assert code == 0, out
    assert env.lines("m1") == ["one"]


def test_hooks_of_a_supespec_config_run_in_the_project_root(env, capsys, tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    toml = root / ".supespec" / "orchkit.toml"
    toml.parent.mkdir()
    argv = json.dumps([PY, "-c", "import os; open('cwd.txt', 'w').write(os.getcwd())"])
    toml.write_text(f'[project]\nstate_dir = "{env.state}"\n[post_merge]\nsteps = [{{ name = "a", cmd = {argv} }}]\n')
    code = cli.main(["--config", str(toml), "post-merge", "--branch", "feat", "--apply"])
    assert code == 0
    assert (root.resolve() / "cwd.txt").read_text() == str(root.resolve())
    assert not (toml.parent / "cwd.txt").exists()


def test_only_a_run_that_reaches_the_end_says_it_is_complete(env, capsys):
    env.steps({"name": "one", "cmd": ["true"]}, {"name": "two", "cmd": ["false"]})
    code, out = env.run(capsys, "--branch", "feat", "--apply")
    assert code == 2 and "post-merge complete" not in out, out
    env.steps({"name": "one", "cmd": ["true"]})
    code, out = env.run(capsys, "--branch", "feat", "--apply")
    assert code == 0 and out.splitlines()[-1] == "post-merge complete: feat", out
