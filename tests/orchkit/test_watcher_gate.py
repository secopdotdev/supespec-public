"""The watcher: visible runs, the one start gate, the queue, the holds, parking and the timer."""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from orchkit import cli, config, gate, jobs, paths, supervisor, supervisor_status

FAKES = Path(__file__).resolve().parent / "fakes"
REAL_FREE_GB = gate.free_gb  # bound before conftest replaces it


class Env:
    def __init__(self, tmp_path, monkeypatch):
        self.tmp = tmp_path
        self.monkeypatch = monkeypatch
        self.root = tmp_path / "proj"
        self.root.mkdir()
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        for tool in ("cat", "sleep", "env", "git"):
            os.symlink(shutil.which(tool), self.bin / tool)
        os.symlink(FAKES / "claude", self.bin / "claude")
        os.symlink(FAKES / "tmux", self.bin / "tmux")
        monkeypatch.setenv("PATH", str(self.bin))
        monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "60")
        monkeypatch.setenv("FAKE_TMUX_LOG", str(tmp_path / "tmux-log"))
        monkeypatch.setenv("FAKE_TMUX_SESSIONS", str(tmp_path / "tmux-sessions"))
        self.cfg_file = self.root / ".orchkit.toml"
        self.cfg_file.write_text('[project]\nstate_dir = "state"\n')
        self.brief = tmp_path / "brief.md"
        self.brief.write_text("do the plan\n")

    def cli(self, *args) -> int:
        return cli.main(["--config", str(self.cfg_file), "super", *args])

    def worktree(self, name) -> Path:
        tree = self.tmp / f"wt-{name}"
        if not tree.exists():
            tree.mkdir()
            self.git(tree, "init", "-q")
            (tree / "progress.md").write_text("# log\n\n- [ ] one\n")
            self.commit(tree)
        return tree

    def git(self, tree, *args):
        subprocess.run(["git", "-C", str(tree), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                       check=True, capture_output=True)

    def commit(self, tree):
        self.git(tree, "add", "progress.md")
        self.git(tree, "commit", "-q", "--allow-empty", "-m", "x")

    def launch(self, name="alpha", *extra) -> int:
        return self.cli("launch", "--name", name, "--workspace", str(self.tmp / f"ws-{name}"),
                        "--cwd", str(self.worktree(name)), "--brief", str(self.brief),
                        "--model", "sonnet", "--effort", "high", *extra)

    def runs(self):
        return supervisor.load_runs(config.load(self.cfg_file))

    def run(self, name="alpha"):
        return max((r for r in self.runs() if r["name"] == name), key=lambda r: r["n"])

    def limits(self, **values):
        path = paths.home() / ".config" / "supespec" / "limits.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(f"{k} = {v}\n" for k, v in values.items()))

    def calls(self, verb) -> list[list[str]]:
        raw = (self.tmp / "tmux-log").read_bytes().decode()
        return [c.split("\0") for c in raw.split("\0\0") if c.startswith(verb + "\0")]

    def kill(self, name="alpha"):
        run = self.run(name)
        os.killpg(run["pid"], signal.SIGKILL)
        for _ in range(1000):  # at most about 10 s, counted, not timed
            if not paths.pid_alive(run["pid"], run["start_ticks"]):
                return
            try:
                if Path(f"/proc/{run['pid']}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                    return
            except OSError:
                return
            time.sleep(0.01)
        pytest.fail(f"pid {run['pid']} did not end")

    def waiting(self, name="alpha") -> str:
        return (self.worktree(name) / "progress.md").read_text()

    def finish_report(self, name="alpha", age_s=3600):
        report = self.tmp / f"ws-{name}" / "orch-done.md"
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text("MERGED abc1234\n")
        (report.parent / "validated.md").write_text("Command: make check\nOutput: ok\n")
        start = self.run(name)["started_at"]
        self.monkeypatch.setenv("ORCHKIT_NOW", str(max(paths.now(), start) + age_s))


@pytest.fixture
def env(tmp_path, monkeypatch):
    e = Env(tmp_path, monkeypatch)
    monkeypatch.setattr(supervisor_status, "RESUME_SETTLE_S", 0.0)
    yield e
    for run in e.runs():
        if run.get("pid"):
            try:
                os.killpg(run["pid"], signal.SIGKILL)
            except OSError:
                pass


# --- visible runs ------------------------------------------------------------------------------------------------

def test_a_run_is_an_interactive_remote_control_session_in_its_own_tmux_window(env):
    assert env.launch() == 0
    run = env.run()
    (call,) = env.calls("new-session")
    assert call[:6] == ["new-session", "-d", "-s", "supespec", "-n", "alpha-1"]
    claude = call[call.index(str(env.bin / "claude")):]
    assert claude == [
        str(env.bin / "claude"), "--session-id", run["session_id"], "--remote-control", "alpha", "--name", "alpha",
        "--model", "sonnet", "--effort", "high", "--permission-mode", "auto",
        "--settings", supervisor.INBOUND_SETTINGS, "--", f"Read the brief at {env.brief} and carry it out.",
    ]
    assert "-p" not in call[call.index("--"):] and run["status"] == "running" and run["pane"] == "%0"
    assert "ANTHROPIC_API_KEY" in call and jobs.find(run["session_id"]) == run["job"]
    assert env.launch("beta") == 0
    assert env.calls("new-window")[0][:6] == ["new-window", "-d", "-t", "=supespec:", "-n", "beta-1"]


def test_an_argument_ending_in_a_semicolon_is_escaped_for_tmux(env):
    supervisor._tmux("new-window", "--", "a;", "b;c")
    assert env.calls("new-window")[0] == ["new-window", "--", "a\\;", "b;c"]


# --- the gate ----------------------------------------------------------------------------------------------------

def test_over_the_session_limit_a_job_queues_and_starts_by_itself(env, capsys):
    env.limits(max_sessions=1)
    assert env.launch("alpha") == 0 and env.launch("beta") == 0
    assert env.run("beta")["status"] == "queued" and "queued beta-1: 1 of 1 sessions" in capsys.readouterr().out
    assert env.cli("tick") == 0
    assert env.run("beta")["status"] == "queued"
    env.finish_report("alpha")
    assert env.cli("tick") == 0
    assert env.run("alpha")["status"] == "done" and env.run("beta")["status"] == "running"
    assert "STARTED beta-1 from the queue" in capsys.readouterr().out


def test_low_free_memory_queues_and_an_unreadable_reading_does_not(env, monkeypatch):
    monkeypatch.setattr(gate, "free_gb", lambda: 7.9)
    env.launch("alpha")
    assert env.run("alpha")["status"] == "queued"
    monkeypatch.setattr(gate, "free_gb", lambda: None)
    assert env.cli("tick") == 0 and env.run("alpha")["status"] == "running"


def test_free_memory_is_read_from_meminfo(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHKIT_PROC_DIR", str(tmp_path))
    assert REAL_FREE_GB() is None
    (tmp_path / "meminfo").write_text("MemTotal: 9 kB\nMemAvailable:    8388608 kB\n")
    assert REAL_FREE_GB() == 8.0


def test_a_queued_job_can_be_stopped(env):
    env.limits(max_sessions=1)
    env.launch("alpha")
    env.launch("beta")
    assert env.launch("beta") == 1
    assert env.cli("stop", "beta", "--apply") == 0
    assert env.run("beta")["status"] == "stopped" and gate.view()["queued"] == 0


def test_pause_all_starts_nothing_until_resume_all(env, capsys):
    assert env.cli("pause-all") == 0
    env.launch("alpha")
    env.cli("tick")
    assert env.run()["status"] == "queued"
    capsys.readouterr()
    env.cli("status")
    assert "gate sessions=0/8 queued=1 paused=yes" in capsys.readouterr().out
    assert env.cli("resume-all") == 0
    assert env.run()["status"] == "running"


def stamp(path: Path) -> tuple:
    """Changes on any write: a save swaps a new file in (new inode), an in-place write moves the mtime."""
    st = path.stat()
    return st.st_ino, st.st_mtime_ns, path.read_bytes()


def test_a_tick_that_changes_nothing_does_not_write_the_gate_file(env):
    assert env.cli("tick") == 0 and not gate.state_file().exists()  # nothing to record: no file is created
    assert env.launch("alpha") == 0
    before = stamp(gate.state_file())
    assert env.cli("tick") == 0 and env.cli("tick") == 0
    assert stamp(gate.state_file()) == before


def test_a_tick_still_writes_the_gate_file_when_a_session_has_ended(env):
    gate.state_file().parent.mkdir(parents=True)
    dead = {"pid": 999_999_999, "ticks": 1, "name": "gone", "job": None}
    gate.state_file().write_text(json.dumps({"queue": [], "sessions": [dead]}))
    assert env.cli("tick") == 0
    assert json.loads(gate.state_file().read_text()) == {"queue": [], "sessions": []}


NOW = 1_900_000_000


def reading(name: str, cost: float, used: float, stamp: str = "a", resets: float = NOW + 100) -> Path:
    """One made-up meter file, as the status line writes it; `stamp` stands for a redraw."""
    gate.meter_dir().mkdir(parents=True, exist_ok=True)
    path = gate.meter_dir() / f"{name}.json"
    path.write_text(json.dumps({"session_id": name, "cost_usd": cost, "five_hour": None,
                                "seven_day": {"used_percentage": used, "resets_at": resets}, "updated_at": stamp}))
    return path


def look(env, after_s: float) -> None:
    """One tick, `after_s` into the test's clock: the gate records what the meter files say."""
    env.monkeypatch.setenv("ORCHKIT_NOW", str(NOW + after_s))
    assert env.cli("tick") == 0


def held() -> float | None:
    return gate.view()["plan_hold_until"]


def test_a_stale_reading_that_is_only_redrawn_never_holds(env, monkeypatch):
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
    old = reading("old", 5, 99)
    reading("new", 1, 9)
    look(env, 0)
    reading("old", 5, 99, stamp="b")
    os.utime(old, (NOW + 10, NOW + 10))
    reading("new", 2, 9)
    look(env, 10)
    assert held() is None
    env.launch("alpha")
    assert env.run()["status"] == "running"


def test_a_newer_lower_reading_releases_and_the_old_one_redrawn_does_not_hold_again(env, monkeypatch):
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
    reading("old", 5, 99)
    reading("new", 1, 9)
    look(env, 0)
    reading("old", 6, 99)
    look(env, 10)
    assert held() == NOW + 100
    reading("new", 2, 9)
    look(env, 20)
    assert held() is None
    reading("old", 6, 99, stamp="b")
    look(env, 30)
    assert held() is None


def test_two_readings_dated_by_the_same_look_take_the_lowest(env, monkeypatch):
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
    reading("old", 5, 99)
    reading("new", 1, 9)
    look(env, 0)
    reading("old", 6, 99)
    reading("new", 2, 9)
    look(env, 10)
    assert held() is None


def test_only_a_cost_rise_dates_a_reading(env, monkeypatch):
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
    reading("one", 5, 96)
    look(env, 0)
    reading("one", 5, 97)
    look(env, 10)
    assert held() is None
    reading("one", 6, 97)
    look(env, 20)
    assert held() == NOW + 100
    reading("two", 1, 9)
    look(env, 30)
    reading("two", 2, 9)
    look(env, 40)
    assert held() is None


def test_an_idle_redraw_of_an_old_percentage_neither_dates_nor_replaces_the_newer_one(env, monkeypatch):
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
    reading("s", 5, 99)
    look(env, 0)
    reading("s", 6, 99)
    look(env, 10)
    reading("s", 7, 9)  # the live terminal, after the reset
    look(env, 20)
    reading("s", 7, 99)  # a second terminal on the session draws its older figure: the cost stands still
    look(env, 30)
    assert held() is None
    env.launch("alpha")
    assert env.run()["status"] == "running"


@pytest.mark.parametrize("text", ["[" * 200_000, json.dumps({"cost_usd": 1, "seven_day": {
    "used_percentage": 99, "resets_at": 1e300}})], ids=["deep-nesting", "huge-reset"])
def test_a_hostile_meter_file_never_breaks_a_tick_or_holds(env, monkeypatch, text):
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
    gate.meter_dir().mkdir(parents=True)
    path = gate.meter_dir() / "s.json"
    path.write_text(text)
    look(env, 0)
    path.write_text(text.replace('"cost_usd": 1', '"cost_usd": 2'))
    look(env, 10)
    assert held() is None
    env.launch("alpha")
    assert env.run()["status"] == "running"


@pytest.mark.parametrize("meter", [
    ["x"], "x", {"s.json": 3}, {"s.json": {}}, {"s.json": {"cost": "a", "five_hour": None, "seven_day": None, "at": 1}},
    {"s.json": {"cost": 5, "five_hour": [1], "seven_day": None, "at": 1}},
    {"s.json": {"cost": 5, "five_hour": None, "seven_day": None, "at": "a"}}])
def test_a_malformed_meter_record_counts_as_no_record(env, monkeypatch, meter):
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
    reading("s", 5, 99)
    gate.state_file().parent.mkdir(parents=True)
    gate.state_file().write_text(json.dumps({"queue": [], "sessions": [], "meter": meter}))
    assert held() is None
    look(env, 0)
    reading("s", 6, 99)
    look(env, 10)
    assert held() == NOW + 100


def test_a_deleted_files_entry_is_dropped_and_an_unreadable_file_keeps_its_own(env, monkeypatch):
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
    path = reading("one", 5, 99)
    look(env, 0)
    reading("one", 6, 99)
    look(env, 10)
    path.write_text("{half")
    look(env, 20)
    assert held() == NOW + 100
    path.unlink()
    look(env, 30)
    assert held() is None and "meter" not in json.loads(gate.state_file().read_text())


def test_status_judges_the_meter_and_writes_nothing(env, monkeypatch, capsys):
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
    reading("one", 5, 99)
    look(env, 0)
    reading("one", 6, 99)
    before = stamp(gate.state_file())
    capsys.readouterr()
    assert env.cli("status") == 0
    assert "plan-hold-until" in capsys.readouterr().out
    assert stamp(gate.state_file()) == before


def test_the_plan_limit_holds_new_starts_until_the_reset(env, capsys, monkeypatch):
    meter = gate.meter_dir()
    meter.mkdir(parents=True)
    now = NOW
    monkeypatch.setenv("ORCHKIT_NOW", str(now))
    (meter / "bad.json").write_text("{not json")

    def write(cost):
        (meter / "s.json").write_text(json.dumps({"cost": {"total_cost_usd": cost}, "rate_limits": {
            "five_hour": {"used_percentage": 20, "resets_at": now + 50},
            "seven_day": {"used_percentage": 95, "resets_at": now + 100}}}))

    write(1)
    look(env, 0)
    write(2)
    env.launch("alpha")
    assert env.run()["status"] == "queued" and "plan limit reached" in capsys.readouterr().out
    env.cli("tick")
    assert env.run()["status"] == "queued"
    monkeypatch.setenv("ORCHKIT_NOW", str(now + 101))
    env.cli("tick")
    assert env.run()["status"] == "running"


def test_under_the_percent_or_with_no_reading_nothing_is_held(env, monkeypatch):
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
    assert held() is None
    reading("s", 1, 94.9)
    look(env, 0)
    reading("s", 2, 94.9)
    assert held() is None


def test_the_first_look_at_a_lone_full_reading_holds_nothing(env, monkeypatch):
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
    reading("s", 1, 99)
    env.launch("alpha")
    assert env.run()["status"] == "running"


def test_the_plan_limit_reads_the_meter_file_super_doctrine_writes(env, monkeypatch):
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
    gate.meter_dir().mkdir(parents=True)
    path = gate.meter_dir() / "00000000-0000-0000-0000-000000000000.json"

    def write(cost):
        path.write_text(json.dumps({
            "session_id": "00000000-0000-0000-0000-000000000000", "cost_usd": cost,
            "cost_by_day": {"2030-01-01": cost}, "five_hour": None,
            "seven_day": {"used_percentage": 96, "resets_at": NOW + 100}, "updated_at": "2030-01-01T00:00:00Z"}))

    (gate.meter_dir() / "list.json").write_text("[]")
    write(0.25)
    look(env, 0)
    write(0.50)
    assert held() == NOW + 100
    env.limits(plan_percent_stop=97)
    assert held() is None


# --- crashes and holds -------------------------------------------------------------------------------------------

def test_a_crash_is_resumed_once_then_started_fresh_once_then_held_with_one_question(env):
    env.limits(runs_without_progress=9)
    env.launch()
    first = env.run()
    env.kill()
    env.cli("tick")
    second = env.run()
    assert second["n"] == 2 and second["session_id"] == first["session_id"]
    assert "--resume" in env.calls("new-window")[-1]
    env.kill()
    env.cli("tick")
    third = env.run()
    assert third["n"] == 3 and third["session_id"] != first["session_id"]
    assert "--session-id" in env.calls("new-window")[-1]
    env.kill()
    env.cli("tick")
    env.cli("tick")
    assert env.run()["status"] == "held" and env.run()["n"] == 3
    assert env.waiting().count("Job alpha is held") == 1


# --- the reload is priced before a crashed session is resumed ----------------------------------------------------

def wake(env, output, code=0, sleep_s=0) -> None:
    """A stand-in for ~/.claude/tools/wake_price.py under the test HOME; it records its arguments."""
    script = paths.home() / ".claude" / "tools" / "wake_price.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    text = output if isinstance(output, str) else json.dumps(output)
    script.write_text(f"import sys, time\nopen({str(env.tmp / 'wake-args')!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
                      f"time.sleep({sleep_s})\nprint({text!r})\nsys.exit({code})\n")


def crashed(env, state="Next: run the tests\n") -> dict:
    """Launch, leave the handoff STATE.md in the workspace (None: no file), crash. Returns the first record."""
    env.limits(runs_without_progress=9)
    assert env.launch() == 0
    first = env.run()
    if state is not None:
        (env.tmp / "ws-alpha" / "STATE.md").write_text(f"# STATE plan\n{state}")
    env.kill()
    return first


COLD = {"state": "cold", "reload_usd": 1.20}


def test_a_cold_reload_at_the_threshold_or_over_starts_fresh_from_the_handoff(env, capsys):
    first = crashed(env)
    wake(env, {"state": "cold", "reload_usd": 0.50})
    env.cli("tick")
    run = env.run()
    assert run["session_id"] != first["session_id"] and "--session-id" in env.calls("new-window")[-1]
    assert (run["resumes_used"], run["fresh_used"]) == (0, 1)
    assert (env.tmp / "wake-args").read_text() == first["session_id"] + "\n"
    assert "reload $0.50" in capsys.readouterr().out


@pytest.mark.parametrize("output,code", [
    ({"state": "warm", "reload_usd": 9.0}, 0),
    ({"state": "cold", "reload_usd": 0.49}, 0),
    ({"state": "cold", "reload_usd": None}, 0),
    ({"error": "no transcript for this session"}, 1),
    (COLD, 1),
    ("not json", 0),
    ("[1]", 0),
], ids=["warm", "under", "null-price", "error", "exit-1", "junk", "not-an-object"])
def test_a_warm_cheap_or_unpriced_session_is_resumed(env, output, code):
    first = crashed(env)
    wake(env, output, code)
    env.cli("tick")
    run = env.run()
    assert run["n"] == 2 and run["session_id"] == first["session_id"]
    assert (run["resumes_used"], run["fresh_used"]) == (1, 0)


def test_a_price_script_that_hangs_is_given_up_on_and_the_session_resumed(env, monkeypatch):
    first = crashed(env)
    wake(env, COLD, sleep_s=60)
    monkeypatch.setattr(supervisor_status, "WAKE_TIMEOUT_S", 0.3)
    env.cli("tick")
    assert env.run()["n"] == 2 and env.run()["session_id"] == first["session_id"]


@pytest.mark.parametrize("state", [None, "Next: none\n", "Next:\n", "Status: building\n"],
                         ids=["no-file", "untouched", "empty-next", "no-next"])
def test_without_a_usable_handoff_the_session_is_resumed(env, state):
    first = crashed(env, state)
    wake(env, COLD)
    env.cli("tick")
    assert env.run()["session_id"] == first["session_id"]


def test_without_the_brief_the_session_is_resumed(env):
    first = crashed(env)
    env.brief.unlink()
    wake(env, COLD)
    env.cli("tick")
    assert env.run()["session_id"] == first["session_id"]


def test_the_reload_threshold_comes_from_the_limits_file(env):
    first = crashed(env)
    env.limits(runs_without_progress=9, resume_reload_usd=5)
    wake(env, COLD)
    env.cli("tick")
    assert env.run()["session_id"] == first["session_id"]


def test_a_priced_fresh_start_uses_the_one_fresh_start_then_the_resume_then_holds(env):
    first = crashed(env)
    wake(env, COLD)
    env.cli("tick")
    second = env.run()
    assert second["session_id"] != first["session_id"]
    env.kill()
    env.cli("tick")  # still cold and dear, but the fresh start is used: the resume that is left
    third = env.run()
    assert third["n"] == 3 and third["session_id"] == second["session_id"]
    assert (third["resumes_used"], third["fresh_used"]) == (1, 1) and "reload_usd" not in third
    env.kill()
    env.cli("tick")
    assert env.run()["status"] == "held" and env.run()["n"] == 3


def test_no_priced_fresh_start_past_the_no_progress_limit(env):
    first = crashed(env)
    env.limits(runs_without_progress=1)
    wake(env, COLD)
    env.cli("tick")
    assert env.run()["n"] == 2 and env.run()["session_id"] == first["session_id"]


def test_two_sessions_in_a_row_with_no_progress_hold_the_job_until_released(env):
    for n in (1, 2):
        assert env.launch() == 0
        env.finish_report()
        env.cli("tick")
        env.monkeypatch.delenv("ORCHKIT_NOW")
        assert env.run()["n"] == n
    assert env.run()["status"] == "held" and "2 runs in a row with no progress" in env.waiting()
    assert env.launch() == 1
    assert env.launch("alpha", "--release") == 0 and env.run()["status"] == "running"


@pytest.mark.parametrize("how", ["commit", "item"])
def test_a_commit_or_a_closed_item_is_progress(env, how):
    for _ in range(3):
        assert env.launch() == 0
        tree = env.worktree("alpha")
        if how == "commit":
            env.commit(tree)
        else:
            with open(tree / "progress.md", "a") as page:
                page.write("- [x] another\n")
        env.finish_report()
        env.cli("tick")
        env.monkeypatch.delenv("ORCHKIT_NOW")
        assert env.run()["status"] == "done"


# --- parking -----------------------------------------------------------------------------------------------------

def hook(event: str, run: dict) -> None:
    """The real watcher hook, fed one recorded-shape payload."""
    script = Path(jobs.__file__).parent / "templates" / "hooks" / "orchkit-watch.py"
    payload = {"hook_event_name": event, "session_id": run["session_id"], "cwd": run["cwd"], "tool_calls": []}
    subprocess.run([sys.executable, "-I", str(script)], input=json.dumps(payload), text=True, check=True,
                   capture_output=True)


def spend(run: dict, usd: float) -> None:
    meter = gate.meter_dir()
    meter.mkdir(parents=True, exist_ok=True)
    (meter / f"{run['session_id']}.json").write_text(json.dumps({"cost_usd": usd}))


def test_only_that_job_parks_and_the_next_starts(env, capsys):
    env.limits(max_sessions=2)
    env.launch("alpha")
    env.launch("beta")
    env.launch("gamma")
    alpha, beta = env.run("alpha"), env.run("beta")
    assert env.run("gamma")["status"] == "queued"
    for usd in (15, 30):
        spend(alpha, usd)
        hook("PostToolBatch", alpha)
    env.cli("tick")
    assert env.run("alpha")["status"] == "parked" and env.run("beta")["status"] == "running"
    assert env.run("gamma")["status"] == "running"
    assert paths.pid_alive(alpha["pid"], alpha["start_ticks"]), "a parked session finishes its own work"
    assert paths.pid_alive(beta["pid"], beta["start_ticks"])
    assert "BLOCKED alpha-1" in capsys.readouterr().out and "Job " + alpha["job"] + " is parked" in env.waiting()
    env.kill("alpha")
    env.cli("tick")
    assert env.run("alpha")["n"] == 1, "a parked job is never resumed"
    assert env.launch("alpha") == 1
    env.limits(max_sessions=3)
    assert env.launch("alpha", "--release") == 0
    assert env.run("alpha")["status"] == "running" and not jobs.refresh(alpha["job"])["parked"]


def test_a_run_that_died_parked_before_any_tick_is_not_resumed(env):
    env.launch()
    run = env.run()
    for usd in (15, 30):
        spend(run, usd)
        hook("PostToolBatch", run)
    env.kill()
    env.cli("tick")
    assert env.run()["status"] == "parked" and env.run()["n"] == 1
    assert env.cli("resume", "alpha") == 1


def test_a_new_session_id_after_clear_is_registered(env):
    env.launch()
    run = env.run()
    records = paths.home() / ".claude" / "sessions"
    records.mkdir(parents=True)
    (records / f"{run['pid']}.json").write_text(json.dumps(
        {"pid": run["pid"], "procStart": str(run["start_ticks"]), "sessionId": "after-clear"}))
    env.cli("tick")
    assert jobs.find("after-clear") == run["job"] and env.run()["session_id"] == "after-clear"


# --- the rest ----------------------------------------------------------------------------------------------------

def test_a_session_stuck_on_the_trust_dialog_is_reported(env, capsys, monkeypatch):
    env.launch()
    pane = env.tmp / "pane"
    pane.write_text(" Yes, I trust this folder\n")
    monkeypatch.setenv("FAKE_TMUX_PANE", str(pane))
    monkeypatch.setenv("ORCHKIT_NOW", str(paths.now() + 120))
    env.cli("tick")
    assert "waiting at the trust dialog" in capsys.readouterr().out


def test_a_reported_session_that_outlives_sigterm_is_signalled_again_pushed_and_never_doubled(env, capsys, monkeypatch):
    env.launch()
    env.finish_report()
    (env.tmp / "ws-alpha" / "validated.md").unlink()
    real, terms = os.killpg, []

    def killpg(pid, sig):
        if sig == signal.SIGTERM:
            terms.append(pid)  # the session ignores it
        else:
            real(pid, sig)

    monkeypatch.setattr(os, "killpg", killpg)
    capsys.readouterr()
    for _ in range(3):
        env.cli("tick")
    run = env.run()
    assert (run["n"], run["status"]) == (1, "incomplete") and terms.count(run["pid"]) >= 2
    pushed = [ln for ln in capsys.readouterr().out.splitlines() if "still alive" in ln]
    assert len(pushed) == 1 and pushed[0].startswith("BLOCKED alpha")
    assert env.launch() != 0 and "process" in capsys.readouterr().err
    assert [r["n"] for r in env.runs()] == [1]


def test_a_watched_run_is_told_that_an_irreversible_action_needs_a_yes():
    brief = (Path(jobs.__file__).parent / "templates" / "brief.md").read_text(encoding="utf-8")
    for text in (jobs.RULES, brief):
        assert "cannot be undone (a force-push, a migration)" in text and "operator's yes" in text


def test_the_timer_units_come_from_the_limits_file_and_nothing_is_installed(env, capsys):
    env.limits(timer_minutes=7)
    assert env.cli("timer") == 0
    out = capsys.readouterr().out
    assert "OnUnitActiveSec=7min" in out and "super tick" in out and "KillMode=process" in out and "@" not in out
    assert not (paths.home() / ".config" / "systemd").exists()
