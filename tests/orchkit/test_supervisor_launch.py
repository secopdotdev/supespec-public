import json
import os
import shlex
import shutil
import signal
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest

from orchkit import cli, config, paths, statefile, supervisor

FAKES = Path(__file__).resolve().parent / "fakes"
INBOUND_SETTINGS = '{"crossSessionInbound":"accept"}'


class Env:
    """A project directory with a config, a workspace, a brief, and a PATH holding only the stubs."""

    def __init__(self, tmp_path, monkeypatch):
        self.root = tmp_path / "proj"
        self.root.mkdir()
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.workspace = tmp_path / "ws"
        self.cwd = tmp_path / "wt"
        self.cwd.mkdir()
        self.brief = tmp_path / "brief.md"
        self.brief.write_text("do the plan\nsecond line\n")
        self.cfg_file = self.root / ".orchkit.toml"
        self.argv_file = tmp_path / "claude-argv"
        self.stdin_file = tmp_path / "claude-stdin"
        self.sd_file = tmp_path / "sd-argv"
        for tool in ("cat", "sleep", "env"):
            os.symlink(shutil.which(tool), self.bin / tool)
        os.symlink(FAKES / "claude", self.bin / "claude")
        os.symlink(FAKES / "tmux", self.bin / "tmux")
        monkeypatch.setenv("PATH", str(self.bin))
        monkeypatch.setenv("FAKE_CLAUDE_ARGV", str(self.argv_file))
        monkeypatch.setenv("FAKE_CLAUDE_STDIN", str(self.stdin_file))
        monkeypatch.setenv("FAKE_SD_ARGV", str(self.sd_file))
        self.monkeypatch = monkeypatch
        self.pids: list[int] = []
        self.config()

    def with_systemd(self):
        os.symlink(FAKES / "systemd-run", self.bin / "systemd-run")

    def config(self, supervisor_body: str = "", sweep_body: str = ""):
        text = "[project]\nstate_dir = \"state\"\n"
        if supervisor_body:
            text += f"[supervisor]\n{supervisor_body}\n"
        if sweep_body:
            text += f"[sweep]\n{sweep_body}\n"
        self.cfg_file.write_text(text)

    def cfg(self):
        return config.load(self.cfg_file)

    def args(self, name="alpha", **over):
        values = {
            "--name": name, "--workspace": str(self.workspace), "--cwd": str(self.cwd),
            "--brief": str(self.brief), "--model": "sonnet", "--effort": "high",
        }
        values.update(over)
        out = []
        for k, v in values.items():
            if v is not None:
                out += [k, str(v)]
        return out

    def launch(self, name="alpha", **over) -> int:
        return cli.main(["--config", str(self.cfg_file), "super", "launch", *self.args(name, **over)])

    def runs(self):
        return supervisor.load_runs(self.cfg())

    def run(self, name="alpha"):
        return [r for r in self.runs() if r["name"] == name][-1]

    def finish(self, pid: int) -> None:
        """Wait for a quick stub run to end; its files are complete afterwards. It is not this process's child."""
        for _ in range(3000):  # at most about 30 s, counted, not timed
            try:
                if Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                    return
            except OSError:
                return
            time.sleep(0.01)
        pytest.fail(f"pid {pid} did not end")

    def claude_argv(self) -> list[str]:
        return self.argv_file.read_text().splitlines()


@pytest.fixture
def env(tmp_path, monkeypatch):
    e = Env(tmp_path, monkeypatch)
    yield e
    try:
        left = e.runs()
    except statefile.StateCorrupt:
        left = []
    for run in left:
        pid = run.get("pid")
        if pid:
            for kill in (os.killpg, os.kill):
                try:
                    kill(pid, signal.SIGKILL)
                except OSError:
                    pass
            e.finish(pid)


def _opt(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


# --- usage and config errors start nothing ---------------------------------------------------

@pytest.mark.parametrize("missing", ["--model", "--effort"])
def test_launch_without_model_or_effort_is_a_usage_error(env, capsys, missing):
    assert env.launch(**{missing: None}) == 64
    assert missing in capsys.readouterr().err
    assert env.runs() == []
    assert not env.argv_file.exists()


@pytest.mark.parametrize("missing", ["--name", "--workspace", "--cwd", "--brief"])
def test_launch_without_a_required_argument_is_a_usage_error(env, missing):
    assert env.launch(**{missing: None}) == 64
    assert env.runs() == []


@pytest.mark.parametrize("name", ["../evil", "a/b", ".hidden", "", "has space"])
def test_launch_refuses_a_name_that_is_not_a_plain_file_name(env, name):
    assert env.launch(name=name) == 64
    assert env.runs() == []
    assert not env.workspace.exists()


def test_launch_refuses_a_missing_brief_and_a_missing_cwd(env, tmp_path):
    assert env.launch(**{"--brief": tmp_path / "nope.md"}) == 64
    assert env.launch(**{"--cwd": tmp_path / "nowhere"}) == 64
    assert env.runs() == []


@pytest.mark.parametrize("flag", ["--memory-gb"])
@pytest.mark.parametrize("value", ["0", "-3", "x"])
def test_launch_refuses_a_bad_number(env, flag, value):
    assert env.launch(**{flag: value}) == 64
    assert env.runs() == []


@pytest.mark.parametrize("mode", ["bypassPermissions", "default", "", "AUTO"])
def test_a_permission_mode_outside_the_allowed_four_exits_2_and_starts_nothing(env, capsys, mode):
    env.config(f'permission_mode = "{mode}"')
    assert env.launch() == 2
    assert "permission_mode" in capsys.readouterr().err
    assert env.runs() == []
    assert not env.argv_file.exists()


@pytest.mark.parametrize("mode", ["auto", "dontAsk", "acceptEdits", "plan"])
def test_each_allowed_permission_mode_is_passed_through(env, mode):
    env.config(f'permission_mode = "{mode}"')
    assert env.launch() == 0
    env.finish(env.run()["pid"])
    assert _opt(env.claude_argv(), "--permission-mode") == mode


def test_a_claude_that_is_not_on_the_path_exits_2_and_starts_nothing(env, capsys):
    env.config('claude_bin = "no-such-claude"')
    assert env.launch() == 2
    assert "claude_bin" in capsys.readouterr().err
    assert env.runs() == []


# --- the argv ---------------------------------------------------------------------------------

def test_the_argv_is_exactly_the_documented_list(env):
    assert env.launch(name="alpha") == 0
    run = env.run()
    env.finish(run["pid"])
    sid = run["session_id"]
    assert str(uuid.UUID(sid)) == sid
    assert env.claude_argv() == [
        "--session-id", sid, "--remote-control", "alpha", "--name", "alpha", "--model", "sonnet", "--effort", "high",
        "--permission-mode", "auto", "--settings", INBOUND_SETTINGS,
        "--", f"Read the brief at {env.brief} and carry it out.",
    ]


def test_the_argv_adds_the_deny_list_before_the_prompt(env):
    env.config('disallowed_tools = ["Bash(rm:*)", "WebFetch"]')
    assert env.launch() == 0
    env.finish(env.run()["pid"])
    argv = env.claude_argv()
    assert argv[argv.index("--disallowedTools"):argv.index("--")] == ["--disallowedTools", "Bash(rm:*)", "WebFetch"]


def test_each_launch_gets_its_own_session_id(env):
    assert env.launch(name="a") == 0
    assert env.launch(name="b") == 0
    ids = {r["session_id"] for r in env.runs()}
    assert len(ids) == 2


def test_build_argv_carries_the_cross_session_inbound_setting_in_both_forms():
    run = {
        "claude_bin": "claude", "session_id": "S1", "name": "p", "model": "opus", "effort": "max",
        "permission_mode": "plan", "disallowed_tools": ["WebFetch"],
    }
    for argv in (supervisor.build_argv(run), supervisor.build_argv(run, resume=True)):
        assert argv.count("--settings") == 1
        assert _opt(argv, "--settings") == INBOUND_SETTINGS
        assert json.loads(_opt(argv, "--settings")) == {"crossSessionInbound": "accept"}
        # the variadic --disallowedTools must not swallow it
        assert argv.index("--settings") < argv.index("--disallowedTools")


def test_build_argv_resume_continues_the_recorded_session():
    run = {
        "claude_bin": "claude", "session_id": "S1", "name": "p", "model": "opus", "effort": "max",
        "permission_mode": "plan", "disallowed_tools": [],
    }
    fresh = supervisor.build_argv(run)
    again = supervisor.build_argv(run, resume=True)
    assert fresh[:4] == ["claude", "--session-id", "S1", "--remote-control"]
    assert again[:4] == ["claude", "--resume", "S1", "--remote-control"]
    assert "--session-id" not in again
    assert fresh[4:] == again[4:]


# --- stdin, stdout, stderr, the cmd file ------------------------------------------------------

def test_the_brief_is_pointed_at_and_never_copied_into_the_command(env):
    assert env.launch() == 0
    env.finish(env.run()["pid"])
    assert env.claude_argv()[-1] == f"Read the brief at {env.brief} and carry it out."
    assert "do the plan" not in (env.workspace / "runs" / "alpha-1.cmd").read_text()


def test_the_cmd_file_holds_the_exact_argv(env, tmp_path):
    log = tmp_path / "tmux-log"
    env.monkeypatch.setenv("FAKE_TMUX_LOG", str(log))
    assert env.launch() == 0
    run = env.run()
    env.finish(run["pid"])
    cmd = shlex.split((env.workspace / "runs" / "alpha-1.cmd").read_text())
    assert cmd[:2] == ["tmux", "new-session"]
    ran = [c.split("\0") for c in log.read_text().split("\0\0") if c.startswith("new-session\0")]
    assert cmd[1:] == ran[-1]  # the `env -u ...` wrapper included
    assert "ANTHROPIC_API_KEY" in cmd[cmd.index("--") + 1:]


def test_the_child_runs_in_the_cwd_argument(env):
    stub = env.bin / "pwdclaude"
    stub.write_text("#!/bin/sh\ncat > /dev/null\npwd > \"$FAKE_CLAUDE_ARGV\"\n")
    stub.chmod(0o755)
    env.config('claude_bin = "pwdclaude"')
    assert env.launch() == 0
    env.finish(env.run()["pid"])
    assert Path(env.argv_file.read_text().strip()).resolve() == env.cwd.resolve()


# --- the child's session and the registry -----------------------------------------------------

def test_the_child_is_a_session_leader(env):
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.launch() == 0
    pid = env.run()["pid"]
    assert os.getsid(pid) == pid
    assert os.getsid(pid) != os.getsid(0)


def test_the_registry_entry_holds_the_process_and_every_flag_a_resume_needs(env):
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    env.config('disallowed_tools = ["WebFetch"]\nmemory_max_gb = 5')
    env.monkeypatch.setenv("ORCHKIT_NOW", "1234.5")
    assert env.launch() == 0
    run = env.run()
    assert run["name"] == "alpha" and run["n"] == 1 and run["status"] == "running"
    assert run["attempts"] == 1 and run["started_at"] == 1234.5
    assert run["start_ticks"] == paths.start_ticks(run["pid"])
    assert paths.pid_alive(run["pid"], run["start_ticks"])
    assert run["cwd"] == str(env.cwd.resolve())
    assert run["workspace"] == str(env.workspace.resolve())
    assert (run["model"], run["effort"]) == ("sonnet", "high")
    assert (run["permission_mode"], run["disallowed_tools"]) == ("auto", ["WebFetch"])
    assert run["memory_gb"] == 5
    assert run["session_id"] in supervisor.build_argv(run)
    assert run["job"].startswith("alpha.") and run["pane"] == "%0"


def test_launch_prints_one_line_naming_the_run(env, capsys):
    assert env.launch() == 0
    run = env.run()
    assert capsys.readouterr().out == f"launched alpha-1 pid {run['pid']} session {run['session_id']}\n"


def test_two_concurrent_launches_keep_both_entries(env):
    names = [f"plan{i}" for i in range(6)]
    codes = {}

    def go(name):
        codes[name] = env.launch(name=name)

    threads = [threading.Thread(target=go, args=(n,)) for n in names]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes == {n: 0 for n in names}
    assert sorted(r["name"] for r in env.runs()) == sorted(names)
    assert len({r["pid"] for r in env.runs()}) == len(names)


def test_the_registry_is_saved_while_holding_its_lock(env, monkeypatch):
    held = []
    real_save = statefile.save

    def spy(path, data):
        if Path(path).name != "runs.json":  # the gate and the job record save under their own locks
            return real_save(path, data)
        try:
            with statefile.locked(path, nonblocking=True):
                held.append(False)
        except statefile.Busy:
            held.append(True)
        real_save(path, data)

    monkeypatch.setattr(statefile, "save", spy)
    assert env.launch() == 0
    assert held == [True]


def test_a_registry_save_failure_kills_the_child_it_just_started(env, monkeypatch, capsys):
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    started = []
    real_save = statefile.save

    def failing_save(path, data):
        if Path(path).name != "runs.json":
            return real_save(path, data)
        started.append(data["runs"][-1]["pid"])
        raise OSError("disk full")

    monkeypatch.setattr(statefile, "save", failing_save)
    try:
        assert env.launch() == 2
        assert "disk full" in capsys.readouterr().err
        assert len(started) == 1
        env.finish(started[0])
    finally:
        for pid in started:
            for kill in (os.killpg, os.kill):
                try:
                    kill(pid, signal.SIGKILL)
                except OSError:
                    pass
            env.finish(pid)


def test_relaunching_a_name_with_a_running_entry_is_refused(env, capsys):
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.launch() == 0
    first = env.run()
    capsys.readouterr()
    assert env.launch() == 1
    assert "already has a running entry" in capsys.readouterr().err
    assert env.runs() == [first]
    assert not (env.workspace / "runs" / "alpha-2.cmd").exists()


def test_relaunching_a_name_with_a_stopping_entry_is_refused(env, capsys):
    assert env.launch() == 0
    env.finish(env.run()["pid"])
    supervisor.update_run(env.cfg(), "alpha", status="stopping")
    before = env.runs()
    capsys.readouterr()
    assert env.launch() == 1
    assert "already has a stopping entry" in capsys.readouterr().err
    assert env.runs() == before
    assert not (env.workspace / "runs" / "alpha-2.cmd").exists()


def test_a_stopped_name_launches_again_as_the_next_run(env):
    assert env.launch() == 0
    env.finish(env.run()["pid"])
    supervisor.update_run(env.cfg(), "alpha", status="stopped")
    assert env.launch() == 0
    assert [(r["name"], r["n"]) for r in env.runs()] == [("alpha", 1), ("alpha", 2)]
    env.finish(env.run()["pid"])


def test_a_finished_name_launches_again_as_the_next_run(env):
    assert env.launch() == 0
    env.finish(env.run()["pid"])
    supervisor.update_run(env.cfg(), "alpha", status="done")
    assert env.launch() == 0
    assert [(r["name"], r["n"]) for r in env.runs()] == [("alpha", 1), ("alpha", 2)]
    env.finish(env.run()["pid"])
    assert (env.workspace / "runs" / "alpha-2.cmd").is_file()


def test_a_damaged_registry_exits_2_and_starts_nothing(env, capsys):
    state = env.root / "state"
    state.mkdir()
    (state / "runs.json").write_text("not json")
    assert env.launch() == 2
    assert "registry" in capsys.readouterr().err
    assert not env.argv_file.exists()


# --- the memory scope --------------------------------------------------------------------------

def test_with_systemd_run_the_command_runs_in_a_memory_scope(env):
    env.with_systemd()
    assert env.launch(**{"--memory-gb": 3}) == 0
    run = env.run()
    env.finish(run["pid"])
    scope = env.sd_file.read_text().splitlines()
    assert scope[:5] == ["--user", "--scope", "-p", "MemoryMax=3G", "--"]
    assert scope[5:] == [str(env.bin / "claude"), *env.claude_argv()]
    assert run["memory_gb"] == 3
    cmd = shlex.split((env.workspace / "runs" / "alpha-1.cmd").read_text())
    assert cmd[cmd.index(str(env.bin / "systemd-run")):] == [str(env.bin / "systemd-run"), *scope]


def test_the_scope_cap_defaults_to_the_configured_memory_max(env):
    env.with_systemd()
    env.config("memory_max_gb = 11")
    assert env.launch() == 0
    env.finish(env.run()["pid"])
    assert "MemoryMax=11G" in env.sd_file.read_text().splitlines()


def test_a_scoped_child_is_still_its_own_session(env):
    env.with_systemd()
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.launch() == 0
    pid = env.run()["pid"]
    assert os.getsid(pid) == pid


def test_without_systemd_run_it_warns_and_still_starts(env, capsys):
    assert env.launch() == 0
    captured = capsys.readouterr()
    assert "warning" in captured.err and "systemd-run" in captured.err
    run = env.run()
    env.finish(run["pid"])
    assert env.claude_argv()[0] == "--session-id"
    assert not env.sd_file.exists()


# --- capacity ------------------------------------------------------------------------------------

def test_a_capacity_command_that_says_wait_refuses_with_exit_1_and_starts_nothing(env, capsys):
    env.config("", f'capacity_cmd = [{json.dumps(sys.executable)}, "-c", "print(\'wait: x\')"]')
    assert env.launch() == 1
    assert "wait: x" in capsys.readouterr().err
    assert env.runs() == []
    assert not env.argv_file.exists()
    assert not env.workspace.exists()


def test_a_capacity_wait_with_a_failing_exit_code_still_refuses_with_exit_1(env):
    code = "import sys; print('wait: memory'); sys.exit(1)"
    env.config("", f"capacity_cmd = [{json.dumps(sys.executable)}, \"-c\", {json.dumps(code)}]")
    assert env.launch() == 1
    assert env.runs() == []


def test_a_capacity_command_that_says_ok_lets_the_launch_go_on(env):
    env.config("", f'capacity_cmd = [{json.dumps(sys.executable)}, "-c", "print(\'ok\')"]')
    assert env.launch() == 0
    env.finish(env.run()["pid"])


def test_a_capacity_command_that_fails_without_an_answer_exits_2_and_starts_nothing(env, capsys):
    code = "import sys; sys.exit(3)"
    env.config("", f"capacity_cmd = [{json.dumps(sys.executable)}, \"-c\", {json.dumps(code)}]")
    assert env.launch() == 2
    assert "capacity_cmd" in capsys.readouterr().err
    assert env.runs() == []
    assert not env.argv_file.exists()


def test_a_capacity_command_that_is_missing_exits_2_and_starts_nothing(env):
    env.config("", 'capacity_cmd = ["no-such-capacity-tool"]')
    assert env.launch() == 2
    assert env.runs() == []


def test_the_capacity_command_runs_in_the_config_directory(env):
    out = env.root / "capacity-cwd"
    code = f"import os; open({str(out)!r}, 'w').write(os.getcwd()); print('ok')"
    env.config("", f"capacity_cmd = [{json.dumps(sys.executable)}, \"-c\", {json.dumps(code)}]")
    assert env.launch() == 0
    env.finish(env.run()["pid"])
    assert Path(out.read_text()).resolve() == env.root.resolve()


# --- update_run and load_runs ---------------------------------------------------------------------

def test_update_run_changes_only_the_newest_record_of_that_name(env):
    assert env.launch(name="a") == 0
    assert env.launch(name="b") == 0
    for r in env.runs():
        env.finish(r["pid"])
    supervisor.update_run(env.cfg(), "a", status="done")
    assert env.launch(name="a") == 0
    env.finish(env.run("a")["pid"])
    got = supervisor.update_run(env.cfg(), "a", status="crashed", attempts=2)
    assert (got["n"], got["status"], got["attempts"]) == (2, "crashed", 2)
    by = {(r["name"], r["n"]): r["status"] for r in env.runs()}
    assert by == {("a", 1): "done", ("a", 2): "crashed", ("b", 1): "running"}


def test_update_run_for_an_unknown_name_raises_and_leaves_the_file_alone(env):
    assert env.launch() == 0
    env.finish(env.run()["pid"])
    before = (env.root / "state" / "runs.json").read_text()
    with pytest.raises(KeyError):
        supervisor.update_run(env.cfg(), "ghost", status="done")
    assert (env.root / "state" / "runs.json").read_text() == before


def test_update_run_saves_while_holding_the_lock(env, monkeypatch):
    assert env.launch() == 0
    env.finish(env.run()["pid"])
    held = []
    real_save = statefile.save

    def spy(path, data):
        try:
            with statefile.locked(path, nonblocking=True):
                held.append(False)
        except statefile.Busy:
            held.append(True)
        real_save(path, data)

    monkeypatch.setattr(statefile, "save", spy)
    supervisor.update_run(env.cfg(), "alpha", status="done")
    assert held == [True]


def test_load_runs_of_a_project_with_no_registry_is_empty(env):
    assert env.runs() == []


def test_load_runs_raises_on_a_damaged_registry(env):
    state = env.root / "state"
    state.mkdir()
    (state / "runs.json").write_text("[1]")
    with pytest.raises(statefile.StateCorrupt):
        env.runs()


# --- bounded waits ---------------------------------------------------------------------------------

class FakeClock:
    """A clock that only moves when the code under test sleeps."""

    def __init__(self):
        self.t = 0.0
        self.sleeps: list[float] = []

    def clock(self):
        return self.t

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.t += seconds


@pytest.fixture
def fake_clock(monkeypatch):
    fc = FakeClock()
    monkeypatch.setattr(supervisor, "clock", fc.clock)
    monkeypatch.setattr(supervisor, "sleep", fc.sleep)
    return fc


def _hold_registry(env):
    return statefile.locked(env.root / "state" / "runs.json")


def test_launch_with_the_registry_lock_held_gives_up_within_the_budget_and_starts_nothing(env, fake_clock, capsys):
    with _hold_registry(env):
        code = cli.main(["--budget-s", "4", "--config", str(env.cfg_file), "super", "launch", *env.args()])
    assert code == 2
    err = capsys.readouterr().err
    assert "registry lock" in err and "nothing started" in err
    assert 2.0 <= sum(fake_clock.sleeps) <= 4.0
    assert not env.argv_file.exists()
    assert not (env.workspace / "runs" / "alpha-1.cmd").exists()
    assert env.runs() == []


def test_launch_takes_the_lock_once_it_is_released_inside_the_wait(env, fake_clock):
    holder = _hold_registry(env)
    holder.__enter__()
    released = []

    def sleep_then_release(seconds):
        fake_clock.sleeps.append(seconds)
        fake_clock.t += seconds
        if len(fake_clock.sleeps) == 3 and not released:
            holder.__exit__(None, None, None)
            released.append(True)

    env.monkeypatch.setattr(supervisor, "sleep", sleep_then_release)
    assert cli.main(["--budget-s", "60", "--config", str(env.cfg_file), "super", "launch", *env.args()]) == 0
    assert released
    env.finish(env.run()["pid"])


def test_update_run_with_the_lock_held_raises_after_its_wait_and_writes_nothing(env, fake_clock):
    assert env.launch() == 0
    env.finish(env.run()["pid"])
    path = env.root / "state" / "runs.json"
    before = path.read_text()
    with _hold_registry(env):
        with pytest.raises(supervisor.LockTimeout):
            supervisor.update_run(env.cfg(), "alpha", status="done")
    assert sum(fake_clock.sleeps) >= supervisor.UPDATE_LOCK_WAIT_S
    assert path.read_text() == before


def test_the_wait_is_a_fraction_of_the_budget(env, fake_clock):
    with _hold_registry(env):
        cli.main(["--budget-s", "10", "--config", str(env.cfg_file), "super", "launch", *env.args()])
    assert 5.0 <= sum(fake_clock.sleeps) < 5.0 + supervisor.LOCK_RETRY_S + 1e-9


@pytest.mark.parametrize("budget, expected", [("5", 5.0), ("160", 30.0), ("170", 30.0)])
def test_the_capacity_command_timeout_is_capped_by_the_budget(env, fake_clock, monkeypatch, budget, expected):
    env.config("", f'capacity_cmd = [{json.dumps(sys.executable)}, "-c", "print(\'ok\')"]')
    seen = []
    real_run = supervisor.subprocess.run

    def spy(argv, **kwargs):
        if argv and argv[0] == sys.executable:
            seen.append(kwargs.get("timeout"))
        return real_run(argv, **kwargs)

    monkeypatch.setattr(supervisor.subprocess, "run", spy)
    assert cli.main(["--budget-s", budget, "--config", str(env.cfg_file), "super", "launch", *env.args()]) == 0
    env.finish(env.run()["pid"])
    assert seen == [expected]


def test_a_capacity_command_that_outlives_its_timeout_exits_2_and_starts_nothing(env, capsys, monkeypatch):
    env.config("", f'capacity_cmd = [{json.dumps(sys.executable)}, "-c", "import time; time.sleep(30)"]')
    monkeypatch.setattr(supervisor, "CAPACITY_TIMEOUT_S", 0.2)
    assert env.launch() == 2
    assert "capacity_cmd" in capsys.readouterr().err
    assert env.runs() == []
    assert not env.argv_file.exists()


# --- parallel updates ----------------------------------------------------------------------------

def test_parallel_update_run_calls_lose_no_field_and_leave_valid_json(env):
    assert env.launch() == 0
    env.finish(env.run()["pid"])
    cfg = env.cfg()
    errors = []

    def go(i):
        try:
            supervisor.update_run(cfg, "alpha", **{f"field{i}": i})
        except Exception as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [threading.Thread(target=go, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    run = env.run()
    assert {run[f"field{i}"] for i in range(8)} == set(range(8))
    json.loads((env.root / "state" / "runs.json").read_text())


def test_updates_and_launches_running_together_keep_every_record_and_field(env):
    assert env.launch(name="base") == 0
    env.finish(env.run("base")["pid"])
    cfg = env.cfg()
    errors = []

    def update(i):
        try:
            supervisor.update_run(cfg, "base", **{f"field{i}": i})
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    def launch(i):
        if env.launch(name=f"extra{i}") != 0:
            errors.append(f"launch {i}")

    threads = [threading.Thread(target=update, args=(i,)) for i in range(4)]
    threads += [threading.Thread(target=launch, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    names = sorted(r["name"] for r in env.runs())
    assert names == ["base"] + [f"extra{i}" for i in range(4)]
    assert {env.run("base")[f"field{i}"] for i in range(4)} == set(range(4))


# --- model and effort values -----------------------------------------------------------------------

@pytest.mark.parametrize("flag", ["--model", "--effort"])
@pytest.mark.parametrize("value", ["--foo", "-x", ""])
def test_a_model_or_effort_value_that_looks_like_a_flag_is_a_usage_error(env, flag, value):
    code = cli.main(["--config", str(env.cfg_file), "super", "launch", *env.args(), f"{flag}={value}"])
    assert code == 64
    assert env.runs() == []
    assert not env.argv_file.exists()


# --- dotted names ------------------------------------------------------------------------------------

def test_dotted_names_and_repeat_launches_write_distinct_files(env):
    for name in ("v1.2", "v1.3"):
        assert env.launch(name=name) == 0
        env.finish(env.run(name)["pid"])
    supervisor.update_run(env.cfg(), "v1.2", status="done")
    assert env.launch(name="v1.2") == 0
    env.finish(env.run("v1.2")["pid"])
    files = sorted(p.name for p in (env.workspace / "runs").iterdir() if p.suffix == ".cmd")
    assert files == ["v1.2-1.cmd", "v1.2-2.cmd", "v1.3-1.cmd"]
    assert not (env.workspace / "runs" / "v1.json").exists()


def test_the_shipped_resume_prompt_lists_unfinished_subagents_and_reads_the_answers_and_progress_files():
    text = (Path(supervisor.__file__).parent / "templates" / "resume-prompt.md").read_text()
    assert "STATE.md" in text and text.index("STATE.md") < text.index("ledger")
    assert text.index("ListAgents") < text.index("ANSWERS.md") < text.index("progress.md")
    for phrase in ("first", "unfinished subagent", "wait", "message", "relaunch", "if they exist"):
        assert phrase in text
