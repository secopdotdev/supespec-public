import calendar
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from launcher_python import BARE_PATH

from orchkit import cli, finished, paths, statefile, supervisor, supervisor_status

FAKES = Path(__file__).resolve().parent / "fakes"
RESULTS = Path(__file__).resolve().parent / "fixtures" / "results"
REAL_KILLPG = os.killpg
REAL_KILL = os.kill
TRUE = shutil.which("true")
SLEEP = shutil.which("sleep")
NOW = calendar.timegm((2026, 11, 14, 15, 0, 0))
SID = "0b8f3e1a-5a7c-4c0e-9d52-2f6f1f3a9c11"
DEAD = object()
BG_MESSAGE = "Error: this session is running in the background; attach to it instead"


class Env:
    """A project with a config, a registry written by hand, a resume prompt and a PATH holding only stubs."""

    def __init__(self, tmp_path, monkeypatch):
        self.root = tmp_path / "proj"
        self.root.mkdir()
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.workspace = tmp_path / "ws"
        self.cwd = tmp_path / "wt"
        self.cwd.mkdir()
        self.brief = tmp_path / "brief.md"
        self.brief.write_text("the original brief\n")
        self.prompt = tmp_path / "resume-prompt.md"
        self.prompt.write_text("Read STATE.md first, then continue.\n")
        self.cfg_file = self.root / ".orchkit.toml"
        self.argv_file = tmp_path / "claude-argv"
        self.stdin_file = tmp_path / "claude-stdin"
        self.calls = tmp_path / "claude-calls"
        for tool in ("cat", "sleep", "env"):
            os.symlink(shutil.which(tool), self.bin / tool)
        os.symlink(FAKES / "tmux", self.bin / "tmux")
        wrapper = self.bin / "claude"
        wrapper.write_text(f'#!/bin/sh\necho x >> "$FAKE_CALLS"\nexec {FAKES / "claude"} "$@"\n')
        wrapper.chmod(0o755)
        monkeypatch.setenv("PATH", str(self.bin))
        monkeypatch.setenv("FAKE_CLAUDE_ARGV", str(self.argv_file))
        monkeypatch.setenv("FAKE_CLAUDE_STDIN", str(self.stdin_file))
        monkeypatch.setenv("FAKE_CALLS", str(self.calls))
        monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
        self.monkeypatch = monkeypatch
        self.procs: list[subprocess.Popen] = []
        self.config()

    def config(self, supervisor_body: str = "", sweep_body: str = "", prompt=True):
        text = "[project]\nstate_dir = \"state\"\n[supervisor]\n"
        if prompt:
            text += f"resume_prompt = {json.dumps(str(self.prompt))}\n"
        text += supervisor_body + "\n"
        if sweep_body:
            text += f"[sweep]\n{sweep_body}\n"
        self.cfg_file.write_text(text)

    def cfg(self):
        from orchkit import config
        return config.load(self.cfg_file)

    def stub(self, body: str):
        stub = self.bin / "claude"
        stub.unlink()
        stub.write_text("#!/bin/sh\n" + body)
        stub.chmod(0o755)

    def dead_pid(self) -> int:
        proc = subprocess.Popen([TRUE])
        proc.wait()
        return proc.pid

    def live(self) -> tuple[int, int]:
        proc = subprocess.Popen([SLEEP, "30"], start_new_session=True)
        self.procs.append(proc)
        return proc.pid, paths.start_ticks(proc.pid)

    def add(self, name="alpha", n=1, status="crashed", pid=DEAD, ticks=1, attempts=1, **over) -> dict:
        run = {
            "name": name, "n": n, "session_id": SID, "cwd": str(self.cwd), "workspace": str(self.workspace),
            "brief": str(self.brief), "model": "opus", "effort": "max", "claude_bin": "claude",
            "permission_mode": "auto", "disallowed_tools": ["WebFetch"], "max_turns": 5, "memory_gb": 4,
            "attempts": attempts, "started_at": NOW - 125, "status": status,
            "pid": self.dead_pid() if pid is DEAD else pid, "start_ticks": ticks,
        }
        run.update(over)
        path = self.root / "state" / "runs.json"
        data = statefile.load(path)
        data.setdefault("runs", []).append(run)
        statefile.save(path, data)
        return run

    def result(self, fixture: str, name="alpha", n=1, text=None) -> Path:
        out = self.workspace / "runs" / f"{name}-{n}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text if text is not None else (RESULTS / f"{fixture}.json").read_text())
        return out

    def report(self, text="MERGED abc1234", mtime=NOW, validated=True) -> Path:
        """The orchestrator's orch-done.md, stamped inside the run's cycle (the registry's started_at is NOW - 125)."""
        self.workspace.mkdir(parents=True, exist_ok=True)
        path = self.workspace / "orch-done.md"
        path.write_text(text + "\n")
        os.utime(path, (mtime, mtime))
        if validated:
            self.validated(mtime=mtime)
        return path

    def validated(self, text="Command: curl -fsS http://x/health\nOutput:\nok\n", mtime=NOW) -> Path:
        path = self.workspace / "validated.md"
        path.write_text(text)
        os.utime(path, (mtime, mtime))
        return path

    def err(self, text: str, name="alpha", n=1) -> None:
        out = self.workspace / "runs" / f"{name}-{n}.err"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text)

    def run_cli(self, *args, budget=None) -> int:
        pre = ["--budget-s", str(budget)] if budget else []
        return cli.main([*pre, "--config", str(self.cfg_file), "super", *args])

    def runs(self):
        return supervisor.load_runs(self.cfg())

    def run(self, name="alpha", n=None):
        mine = [r for r in self.runs() if r["name"] == name and (n is None or r["n"] == n)]
        return max(mine, key=lambda r: r["n"])

    def claude_argv(self) -> list[str]:
        return self.argv_file.read_text().splitlines()

    def call_count(self) -> int:
        return len(self.calls.read_text().splitlines()) if self.calls.exists() else 0


@pytest.fixture
def env(tmp_path, monkeypatch):
    e = Env(tmp_path, monkeypatch)
    yield e
    try:
        left = e.runs()
    except statefile.StateCorrupt:
        left = []
    # Only processes this test started: a resumed record, or a stub sleeper. Hand-written records
    # may name any pid (even this test run's own group) and are never signalled.
    for pid in [r.get("pid") for r in left if "resumed_from" in r] + [p.pid for p in e.procs]:
        if isinstance(pid, int) and pid > 1 and pid != os.getpgrp():
            for kill in (REAL_KILLPG, REAL_KILL):
                try:
                    kill(pid, signal.SIGKILL)
                except OSError:
                    pass
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                pass
    for proc in e.procs:
        proc.wait()


@pytest.fixture(autouse=True)
def short_settle(monkeypatch):
    monkeypatch.setattr(supervisor_status, "RESUME_SETTLE_S", 0.4)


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


def hold_registry(env):
    return statefile.locked(env.root / "state" / "runs.json")


def status_json(env, capsys, *extra) -> dict:
    capsys.readouterr()
    assert env.run_cli("status", "--json", *extra) == 0
    return {r["name"]: r for r in json.loads(capsys.readouterr().out)["runs"]}


# --- fixtures ------------------------------------------------------------------------------------

@pytest.mark.parametrize("fixture, status", [
    ("success", "done"),
    ("error_max_turns", "stopped-budget"),
    ("error_max_budget", "stopped-budget"),
    ("api_429", "limited"),
    ("usage_limit", "limited"),
    ("refusal", "failed"),
    ("garbage", "crashed"),
])
def test_each_result_fixture_maps_to_its_status_for_a_dead_process(env, capsys, fixture, status):
    env.add(status="running")
    env.report()
    env.result(fixture)
    assert status_json(env, capsys)["alpha"]["status"] == status
    assert env.run()["status"] == status


@pytest.mark.parametrize("fixture", ["api_429", "usage_limit", "refusal", "error_max_budget"])
def test_the_fixtures_for_results_never_observed_say_so(fixture):
    assert json.loads((RESULTS / f"{fixture}.json").read_text())["_note"].startswith("synthetic")


@pytest.mark.parametrize("fixture", ["success", "error_max_turns"])
def test_the_observed_fixtures_are_not_marked_synthetic(fixture):
    assert "_note" not in json.loads((RESULTS / f"{fixture}.json").read_text())


def test_the_garbage_fixture_is_not_json():
    with pytest.raises(ValueError):
        json.loads((RESULTS / "garbage.json").read_text())


# --- classification details -------------------------------------------------------------------

def test_a_dead_process_with_no_result_file_is_crashed(env, capsys):
    env.add(status="running")
    assert status_json(env, capsys)["alpha"]["status"] == "crashed"


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"unrelated": 1}', "null", "7"])
def test_a_result_file_that_is_not_a_result_object_counts_as_no_result(env, capsys, text):
    env.add(status="running")
    env.result("success", text=text)
    assert status_json(env, capsys)["alpha"]["status"] == "crashed"


def test_a_live_process_with_matching_ticks_stays_running_even_when_a_result_exists(env, capsys):
    pid, ticks = env.live()
    env.add(status="running", pid=pid, ticks=ticks)
    env.result("success")
    assert status_json(env, capsys)["alpha"]["status"] == "running"
    assert env.run()["status"] == "running"


def test_a_live_pid_with_different_ticks_is_a_reused_pid_and_counts_as_dead(env, capsys):
    pid, ticks = env.live()
    env.add(status="running", pid=pid, ticks=ticks + 1)
    assert status_json(env, capsys)["alpha"]["status"] == "crashed"


@pytest.mark.parametrize("ticks", [None, "7", True])
def test_a_record_without_usable_start_ticks_counts_as_dead(env, capsys, ticks):
    pid, _ = env.live()
    env.add(status="running", pid=pid, ticks=ticks)
    assert status_json(env, capsys)["alpha"]["status"] == "crashed"


@pytest.mark.parametrize("pid", [None, 0, -4, "12", True])
def test_a_record_without_a_usable_pid_counts_as_dead(env, capsys, pid):
    env.add(status="running", pid=pid)
    assert status_json(env, capsys)["alpha"]["status"] == "crashed"


def test_a_result_that_says_success_but_is_an_error_is_not_done(env, capsys):
    env.add(status="running")
    env.result("success", text='{"subtype": "success", "is_error": true, "result": "x"}')
    assert status_json(env, capsys)["alpha"]["status"] == "failed"


def test_an_error_subtype_without_is_error_is_failed_not_running(env, capsys):
    env.add(status="running")
    env.result("success", text='{"subtype": "error_during_execution", "is_error": false}')
    assert status_json(env, capsys)["alpha"]["status"] == "failed"


def test_the_background_message_on_stderr_with_no_result_is_broken(env, capsys):
    env.add(status="running")
    env.err(BG_MESSAGE + "\n")
    assert status_json(env, capsys)["alpha"]["status"] == "broken"


def test_the_background_message_does_not_override_a_real_result(env, capsys):
    env.add(status="running")
    env.report()
    env.err(BG_MESSAGE + "\n")
    env.result("success")
    assert status_json(env, capsys)["alpha"]["status"] == "done"


def test_a_429_status_given_as_text_is_limited(env, capsys):
    env.add(status="running")
    env.result("success", text='{"subtype": "error_during_execution", "is_error": true, "api_error_status": "429"}')
    assert status_json(env, capsys)["alpha"]["status"] == "limited"


def test_a_success_result_whose_text_mentions_a_limit_is_still_done(env, capsys):
    env.add(status="running")
    env.report()
    env.result("success", text='{"subtype": "success", "is_error": false, "result": "handled the 429 and rate limit"}')
    assert status_json(env, capsys)["alpha"]["status"] == "done"


def test_the_usage_limit_patterns_come_from_the_config_and_match_case_insensitively(env, capsys):
    env.config('usage_limit_patterns = ["Weekly CAP"]')
    env.add(name="a", status="running")
    env.add(name="b", status="running")
    env.result("success", name="a", text='{"subtype": "error_during_execution", "is_error": true, "result": "the weekly cap is hit"}')
    env.result("success", name="b", text='{"subtype": "error_during_execution", "is_error": true, "result": "rate limit"}')
    got = status_json(env, capsys)
    assert (got["a"]["status"], got["b"]["status"]) == ("limited", "failed")


def test_a_pattern_found_in_the_errors_list_counts(env, capsys):
    env.add(status="running")
    env.result("success", text='{"subtype": "error_during_execution", "is_error": true, "result": null, "errors": ["usage limit reached"]}')
    assert status_json(env, capsys)["alpha"]["status"] == "limited"


@pytest.mark.parametrize("subtype", ["error_max_turns", "error_max_budget_usd"])
@pytest.mark.parametrize("text", ["HTTP 429 from the API", "usage limit reached", "rate limit hit"])
def test_a_budget_subtype_stays_stopped_budget_even_when_its_text_names_a_limit(env, capsys, subtype, text):
    env.add(status="running")
    env.result("success", text=json.dumps({"subtype": subtype, "is_error": True, "result": text}))
    assert status_json(env, capsys)["alpha"]["status"] == "stopped-budget"


@pytest.mark.parametrize("text", ["Task 14290 failed", "line 4290", "x429y", "error429", "4290"])
def test_a_number_that_only_contains_429_is_not_a_limit(env, capsys, text):
    env.add(status="running")
    env.result("success", text=json.dumps({"subtype": "error_during_execution", "is_error": True, "result": text}))
    assert status_json(env, capsys)["alpha"]["status"] == "failed"


@pytest.mark.parametrize("text", ["HTTP 429", "got 429.", "(429)", "429", "status=429 retry", "Usage limit reached"])
def test_a_bounded_429_or_usage_pattern_is_a_limit(env, capsys, text):
    env.add(status="running")
    env.result("success", text=json.dumps({"subtype": "error_during_execution", "is_error": True, "result": text}))
    assert status_json(env, capsys)["alpha"]["status"] == "limited"


@pytest.mark.parametrize("text", [
    "Claude usage limits reached", "You were rate limited", "Requests are rate limits exceeded",
    "the usage limited run", "Rate Limits apply",
])
def test_a_plural_or_ed_form_of_a_limit_phrase_is_still_a_limit(env, capsys, text):
    env.add(status="running")
    env.result("success", text=json.dumps({"subtype": "error_during_execution", "is_error": True, "result": text}))
    assert status_json(env, capsys)["alpha"]["status"] == "limited"


@pytest.mark.parametrize("text", ["rate limiting is off", "usage limitation", "the rate limiter", "429s", "429ed"])
def test_a_longer_word_that_starts_with_a_limit_phrase_is_not_a_limit(env, capsys, text):
    env.add(status="running")
    env.result("success", text=json.dumps({"subtype": "error_during_execution", "is_error": True, "result": text}))
    assert status_json(env, capsys)["alpha"]["status"] == "failed"


def test_a_result_file_that_is_a_fifo_reads_as_crashed_without_hanging(env, capsys):
    env.add(status="running")
    path = env.workspace / "runs" / "alpha-1.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    os.mkfifo(path)
    assert status_json(env, capsys)["alpha"]["status"] == "crashed"


def test_a_fifo_with_a_writer_is_not_read_as_a_result(env, capsys):
    env.add(status="running")
    path = env.workspace / "runs" / "alpha-1.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    os.mkfifo(path)
    writer = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    try:
        os.write(writer, (RESULTS / "success.json").read_bytes())
        assert status_json(env, capsys)["alpha"]["status"] == "crashed"
    finally:
        os.close(writer)


def test_an_err_file_that_is_a_fifo_does_not_hang_classify(env, capsys):
    env.add(status="running")
    path = env.workspace / "runs" / "alpha-1.err"
    path.parent.mkdir(parents=True, exist_ok=True)
    os.mkfifo(path)
    assert status_json(env, capsys)["alpha"]["status"] == "crashed"


def test_an_empty_pattern_matches_nothing(env, capsys):
    env.config('usage_limit_patterns = [""]')
    env.add(status="running")
    env.result("refusal")
    assert status_json(env, capsys)["alpha"]["status"] == "failed"


# --- next_attempt_at ---------------------------------------------------------------------------------

@pytest.mark.parametrize("attempts, wait", [(1, 300), (2, 1800), (3, 3600), (9, 3600)])
def test_a_limited_run_waits_the_backoff_for_its_attempt_count(env, capsys, attempts, wait):
    env.add(status="running", attempts=attempts)
    env.result("api_429")
    assert status_json(env, capsys)["alpha"]["next_attempt_at"] == NOW + wait


def test_an_empty_backoff_list_means_no_wait(env, capsys):
    env.config("backoff_s = []")
    env.add(status="running")
    env.result("api_429")
    assert status_json(env, capsys)["alpha"]["next_attempt_at"] == NOW


def test_a_reset_time_in_the_result_text_is_used_over_the_backoff(env, capsys):
    env.add(status="running")
    env.result("usage_limit")
    assert status_json(env, capsys)["alpha"]["next_attempt_at"] == calendar.timegm((2026, 11, 14, 20, 0, 0))


def test_a_numeric_reset_field_is_used_over_the_backoff(env, capsys):
    env.add(status="running")
    when = NOW + 7200
    env.result("api_429", text=json.dumps({"subtype": "x", "is_error": True, "api_error_status": 429, "resets_at": when}))
    assert status_json(env, capsys)["alpha"]["next_attempt_at"] == when


@pytest.mark.parametrize("text", [
    "limit resets at 2099-01-01T00:00:00Z",
    "limit resets at 2026-13-45T99:00:00Z",
    "limit resets at tomorrow",
])
def test_a_reset_time_far_away_or_unreadable_falls_back_to_the_backoff(env, capsys, text):
    env.add(status="running")
    env.result("api_429", text=json.dumps({"subtype": "x", "is_error": True, "api_error_status": 429, "result": text}))
    assert status_json(env, capsys)["alpha"]["next_attempt_at"] == NOW + 300


def test_a_non_limited_status_gets_no_next_attempt(env, capsys):
    env.add(status="running")
    env.result("success")
    assert "next_attempt_at" not in status_json(env, capsys)["alpha"]


# --- status persistence and output ------------------------------------------------------------------

def test_status_leaves_a_terminal_status_alone_even_when_the_files_disagree(env, capsys):
    env.add(status="done")
    env.result("refusal")
    assert status_json(env, capsys)["alpha"]["status"] == "done"
    assert env.run()["status"] == "done"


def test_status_does_not_rewrite_the_registry_when_nothing_changed(env, capsys):
    env.add(status="done")
    before = (env.root / "state" / "runs.json").read_text()
    status_json(env, capsys)
    assert (env.root / "state" / "runs.json").read_text() == before


def test_a_dead_pid_with_status_running_stays_running_in_the_file_until_status_runs(env):
    env.add(status="running")
    env.report()
    env.result("success")
    assert env.run()["status"] == "running"
    assert env.run_cli("status") == 0
    assert env.run()["status"] == "done"


def test_status_prints_one_line_per_name_with_the_newest_record(env, capsys):
    env.add(name="alpha", n=1, status="done")
    env.add(name="alpha", n=2, status="crashed")
    env.add(name="beta", n=1, status="stopped")
    capsys.readouterr()
    assert env.run_cli("status") == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[:2] for line in lines] == [["alpha", "crashed"], ["beta", "stopped"]]


def test_a_done_line_carries_the_report_path(env, capsys):
    env.add(status="running")
    env.report()
    env.result("success")
    capsys.readouterr()
    assert env.run_cli("status") == 0
    line = capsys.readouterr().out.splitlines()[0]
    assert line == f"alpha done 2m {env.workspace / 'orch-done.md'}"


def test_the_json_record_names_the_report_for_a_done_run(env, capsys):
    env.add(status="running")
    env.report()
    env.result("success")
    got = status_json(env, capsys)["alpha"]
    assert got["next"] == str(env.workspace / "orch-done.md") and got["age_s"] == 125


@pytest.mark.parametrize("status, expect", [
    ("running", "-"), ("crashed", "resume"), ("failed", "resume"), ("blocked", "-"), ("stopped", "-"),
    ("broken", "-"), ("stopped-budget", "-"), ("incomplete", "resume"), ("stopping", "-"),
])
def test_the_next_column_by_status(env, capsys, status, expect):
    pid, ticks = env.live()
    env.add(status=status, **({"pid": pid, "ticks": ticks} if status in ("running", "stopping") else {}))
    capsys.readouterr()
    env.run_cli("status")
    assert capsys.readouterr().out.split() == ["alpha", status, "2m", expect]


def test_a_limited_line_names_the_retry_time(env, capsys):
    env.add(status="limited", next_attempt_at=calendar.timegm((2026, 11, 14, 15, 5, 0)))
    capsys.readouterr()
    env.run_cli("status")
    assert capsys.readouterr().out.split() == ["alpha", "limited", "2m", "retry-after=2026-11-14T15:05:00Z"]


@pytest.mark.parametrize("seconds, text", [(5, "5s"), (125, "2m"), (7300, "2h"), (200000, "2d"), (-30, "0s")])
def test_age_formats(env, capsys, seconds, text):
    env.add(status="stopped", started_at=NOW - seconds)
    capsys.readouterr()
    env.run_cli("status")
    assert capsys.readouterr().out.split()[2] == text


def test_a_record_with_no_start_time_has_an_unknown_age(env, capsys):
    env.add(status="stopped", started_at=None)
    capsys.readouterr()
    env.run_cli("status")
    assert capsys.readouterr().out.split()[2] == "?"


def test_status_of_a_project_with_no_registry_prints_nothing(env, capsys):
    assert env.run_cli("status") == 0
    assert capsys.readouterr().out == ""


def test_status_json_of_no_registry_is_an_empty_list(env, capsys):
    assert env.run_cli("status", "--json") == 0
    assert json.loads(capsys.readouterr().out) == {"runs": []}


def test_status_on_a_damaged_registry_exits_2(env, capsys):
    (env.root / "state").mkdir()
    (env.root / "state" / "runs.json").write_text("not json")
    assert env.run_cli("status") == 2
    assert "registry" in capsys.readouterr().err


def test_status_refuses_extra_arguments(env):
    assert env.run_cli("status", "alpha") == 64
    assert env.run_cli("status", "--nope") == 64


def test_status_with_the_registry_lock_held_prints_what_it_found_and_gives_up_within_the_budget(env, fake_clock, capsys):
    env.add(status="running")
    env.report()
    env.result("success")
    before = (env.root / "state" / "runs.json").read_text()
    capsys.readouterr()
    with hold_registry(env):
        assert env.run_cli("status", budget=6) == 0
    captured = capsys.readouterr()
    assert captured.out.split()[:2] == ["alpha", "done"]
    assert "not saved" in captured.err
    assert 2.0 <= sum(fake_clock.sleeps) <= 6.0
    assert (env.root / "state" / "runs.json").read_text() == before


def test_two_status_calls_at_once_leave_one_consistent_record(env):
    env.add(status="running")
    env.result("api_429")
    codes = []
    threads = [threading.Thread(target=lambda: codes.append(env.run_cli("status"))) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes == [0, 0, 0, 0]
    assert len(env.runs()) == 1 and env.run()["status"] == "limited" and env.run()["next_attempt_at"] == NOW + 300


def test_status_does_not_overwrite_a_record_that_stopped_being_running_after_it_was_read(env, monkeypatch):
    env.add(status="running")
    env.result("success")
    real = supervisor_status.classify

    def classify_then_stop(cfg, run):
        out = real(cfg, run)
        supervisor.update_run(cfg, "alpha", status="stopped")  # another command got there first
        return out

    monkeypatch.setattr(supervisor_status, "classify", classify_then_stop)
    assert env.run_cli("status") == 0
    assert env.run()["status"] == "stopped"


# --- dotted run names --------------------------------------------------------------------------------------

def test_the_files_of_dotted_names_and_attempts_are_distinct(env):
    runs = env.workspace / "runs"
    got = {supervisor.run_file({"workspace": str(env.workspace), "name": name, "n": n}, ".json")
           for name, n in (("v1.2", 1), ("v1.2", 2), ("v1.3", 1), ("v1", 1))}
    assert got == {runs / "v1.2-1.json", runs / "v1.2-2.json", runs / "v1.3-1.json", runs / "v1-1.json"}


def test_status_reads_each_dotted_name_from_its_own_result_file(env, capsys):
    env.add(name="v1.2", status="running")
    env.report()
    env.add(name="v1.3", status="running")
    env.result("success", name="v1.2")
    env.result("refusal", name="v1.3")
    got = status_json(env, capsys)
    assert (got["v1.2"]["status"], got["v1.3"]["status"]) == ("done", "failed")


def test_resuming_a_dotted_name_keeps_the_earlier_attempt_whole(env):
    env.add(name="v1.2", status="failed")
    first = env.result("refusal", name="v1.2")
    before = first.read_text()
    env.err("first attempt error\n", name="v1.2")
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.run_cli("resume", "v1.2") == 0
    runs = env.workspace / "runs"
    assert first.read_text() == before and first == runs / "v1.2-1.json"
    assert (runs / "v1.2-1.err").read_text() == "first attempt error\n"
    assert (runs / "v1.2-2.cmd").is_file()
    assert not (runs / "v1.json").exists() and not (runs / "v1.cmd").exists()


# --- resume: refusals ------------------------------------------------------------------------------------

def test_resume_refuses_a_run_that_is_still_running(env, capsys):
    pid, ticks = env.live()
    env.add(status="running", pid=pid, ticks=ticks)
    assert env.run_cli("resume", "alpha") == 1
    assert "running" in capsys.readouterr().err
    assert env.call_count() == 0 and len(env.runs()) == 1


def test_resume_refuses_a_live_process_even_when_the_status_says_crashed(env, capsys):
    pid, ticks = env.live()
    env.add(status="crashed", pid=pid, ticks=ticks)
    assert env.run_cli("resume", "alpha") == 1
    assert "alive" in capsys.readouterr().err
    assert env.call_count() == 0


def test_resume_of_a_reused_pid_is_treated_as_dead(env):
    pid, ticks = env.live()
    env.add(status="crashed", pid=pid, ticks=ticks + 1)
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.run_cli("resume", "alpha") == 0
    assert env.call_count() == 1


@pytest.mark.parametrize("status", ["done", "stopped-budget", "stopped", "blocked", "broken", "stopping"])
def test_resume_refuses_a_status_that_is_not_resumable(env, capsys, status):
    env.add(status=status)
    assert env.run_cli("resume", "alpha") == 1
    assert status in capsys.readouterr().err
    assert env.call_count() == 0 and len(env.runs()) == 1


def test_resume_of_an_unknown_run_is_a_usage_error(env, capsys):
    assert env.run_cli("resume", "ghost") == 64
    assert "ghost" in capsys.readouterr().err


@pytest.mark.parametrize("args", [[], ["a", "b"], ["../x"], [".hidden"], ["--nope"]])
def test_resume_needs_exactly_one_plain_name(env, args):
    assert env.run_cli("resume", *args) == 64
    assert env.call_count() == 0


def test_resume_of_a_limited_run_before_its_time_is_refused(env, capsys):
    env.add(status="limited", next_attempt_at=NOW + 600)
    assert env.run_cli("resume", "alpha") == 1
    err = capsys.readouterr().err
    assert "limited" in err and "2026-11-14T15:10:00Z" in err
    assert env.call_count() == 0


def test_resume_of_a_limited_run_at_exactly_its_time_goes_ahead(env):
    env.add(status="limited", next_attempt_at=NOW)
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.run_cli("resume", "alpha") == 0


def test_resume_of_a_limited_run_after_its_time_goes_ahead_and_a_clock_one_second_earlier_does_not(env):
    env.add(status="limited", next_attempt_at=NOW + 1)
    assert env.run_cli("resume", "alpha") == 1
    env.monkeypatch.setenv("ORCHKIT_NOW", str(NOW + 1))
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.run_cli("resume", "alpha") == 0


def test_a_limited_run_without_a_recorded_time_is_resumable(env):
    env.add(status="limited")
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.run_cli("resume", "alpha") == 0


def test_resume_reclassifies_a_dead_running_record_first(env):
    env.add(status="running")
    env.result("api_429")
    assert env.run_cli("resume", "alpha") == 1  # limited for 300 s
    assert env.run(n=1)["status"] == "limited"
    assert env.call_count() == 0


def test_resume_of_a_dead_running_record_with_no_result_resumes_it_as_crashed(env):
    env.add(status="running")
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.run_cli("resume", "alpha") == 0
    assert env.run(n=1)["status"] == "crashed"
    assert env.run()["n"] == 2


# --- resume: relaunch ---------------------------------------------------------------------------------------

def test_resume_relaunches_the_recorded_session_with_the_same_flags_and_the_resume_prompt(env, capsys):
    env.add(status="crashed")
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    capsys.readouterr()
    assert env.run_cli("resume", "alpha") == 0
    new = env.run()
    assert capsys.readouterr().out == f"resumed alpha-2 pid {new['pid']} session {SID}\n"
    assert env.claude_argv() == [
        "--resume", SID, "--remote-control", "alpha", "--name", "alpha", "--model", "opus", "--effort", "max",
        "--permission-mode", "auto", "--settings", '{"crossSessionInbound":"accept"}', "--disallowedTools", "WebFetch",
        "--", f"Read {env.prompt} and follow it.",
    ]

def test_a_killed_run_resumed_with_super_resume_is_told_to_read_the_shipped_resume_prompt(env):
    shipped = Path(supervisor.__file__).parent / "templates" / "resume-prompt.md"
    env.config(prompt=False)
    pid, ticks = env.live()
    env.add(status="running", pid=pid, start_ticks=ticks)
    REAL_KILLPG(pid, signal.SIGKILL)
    env.procs[-1].wait()
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.run_cli("resume", "alpha") == 0
    assert env.run(n=1)["status"] == "crashed"
    new = env.run()
    assert new["n"] == 2 and new["resumed_from"] == 1
    assert env.claude_argv()[-1] == f"Read {shipped} and follow it."
    assert "--resume" in env.claude_argv()
    assert env.call_count() == 1

def test_resume_keeps_the_earlier_result_and_writes_new_files(env):
    env.add(status="failed")
    env.result("refusal")
    env.err("first attempt error\n")
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    before = (env.workspace / "runs" / "alpha-1.json").read_text()
    assert env.run_cli("resume", "alpha") == 0
    runs = env.workspace / "runs"
    assert (runs / "alpha-1.json").read_text() == before
    assert (runs / "alpha-1.err").read_text() == "first attempt error\n"
    assert (runs / "alpha-2.cmd").is_file()


def test_resume_adds_a_record_with_the_next_n_and_one_more_attempt(env):
    env.add(status="failed", attempts=1)
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.run_cli("resume", "alpha") == 0
    old, new = env.run(n=1), env.run(n=2)
    assert old["status"] == "failed" and old["attempts"] == 1
    assert (new["name"], new["n"], new["attempts"], new["status"]) == ("alpha", 2, 2, "running")
    assert new["session_id"] == SID and new["resumed_from"] == 1
    assert new["started_at"] == NOW
    assert new["start_ticks"] == paths.start_ticks(new["pid"]) and new["pid"] != old["pid"]
    for key in ("model", "effort", "cwd", "workspace", "permission_mode", "disallowed_tools", "memory_gb"):
        assert new[key] == old[key]


def test_a_resumed_record_does_not_inherit_the_old_next_attempt_or_reason(env):
    env.add(status="limited", next_attempt_at=NOW - 5, reason="old")
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.run_cli("resume", "alpha") == 0
    assert "next_attempt_at" not in env.run() and "reason" not in env.run()


def test_the_resumed_process_runs_in_the_recorded_cwd_and_its_own_session(env):
    stub = env.bin / "pwdclaude"
    stub.write_text("#!/bin/sh\ncat > /dev/null\npwd > \"$FAKE_CLAUDE_ARGV\"\nsleep 30\n")
    stub.chmod(0o755)
    env.add(status="crashed", claude_bin="pwdclaude")
    assert env.run_cli("resume", "alpha") == 0
    pid = env.run()["pid"]
    assert os.getsid(pid) == pid
    assert Path(env.argv_file.read_text().strip()).resolve() == env.cwd.resolve()


def test_a_resumed_run_that_finishes_inside_the_settle_window_is_classified_at_once(env, capsys):
    out = RESULTS / "success.json"
    env.monkeypatch.setenv("FAKE_CLAUDE_OUT", str(out))
    env.add(status="crashed")
    env.report()
    capsys.readouterr()
    assert env.run_cli("resume", "alpha") == 0
    assert env.run()["status"] == "done"
    assert "done" in capsys.readouterr().out


def test_a_resumed_run_that_crashes_at_once_is_recorded_and_reported(env, capsys):
    env.stub("cat > /dev/null\necho segfault >&2\nexit 139\n")
    env.add(status="crashed")
    capsys.readouterr()
    assert env.run_cli("resume", "alpha") == 1
    assert env.run()["status"] == "crashed" and env.run()["attempts"] == 2
    assert "crashed" in capsys.readouterr().out


def test_resume_after_the_resume_and_the_fresh_start_holds_the_run_and_starts_nothing(env, capsys):
    env.add(status="failed", resumes_used=1, fresh_used=1)
    assert env.run_cli("resume", "alpha") == 1
    assert "held" in capsys.readouterr().err
    assert env.run()["status"] == "held" and env.call_count() == 0 and len(env.runs()) == 1

def test_resume_after_the_one_resume_starts_fresh(env):
    env.add(status="failed", resumes_used=1)
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.run_cli("resume", "alpha") == 0
    new = env.run()
    assert new["session_id"] != SID and (new["resumes_used"], new["fresh_used"], new["resume"]) == (1, 1, False)

def test_the_crash_ladder_comes_from_the_limits_file(env):
    path = paths.home() / ".config" / "supespec" / "limits.toml"
    path.parent.mkdir(parents=True)
    path.write_text("resumes = 3\n")
    env.add(status="failed", resumes_used=2)
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.run_cli("resume", "alpha") == 0
    assert env.run()["session_id"] == SID and env.run()["resumes_used"] == 3

def test_a_usage_limit_wait_is_not_counted_as_a_crash(env):
    env.add(status="limited", resumes_used=1, fresh_used=1, next_attempt_at=NOW - 1)
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.run_cli("resume", "alpha") == 0
    assert env.run()["session_id"] == SID

# --- resume: the prompt, the config and the capacity command ------------------------------------------------

def test_a_missing_resume_prompt_file_is_broken_and_starts_nothing(env, capsys):
    env.prompt.unlink()
    env.add(status="crashed")
    assert env.run_cli("resume", "alpha") == 2
    assert "resume_prompt" in capsys.readouterr().err
    assert env.call_count() == 0 and len(env.runs()) == 1 and env.run()["status"] == "crashed"


def test_a_resume_prompt_that_is_a_directory_is_broken(env):
    env.add(status="crashed")
    env.prompt.unlink()
    env.prompt.mkdir()
    assert env.run_cli("resume", "alpha") == 2
    assert env.call_count() == 0


@pytest.mark.parametrize("mode", ["bypassPermissions", "default", "", None])
def test_a_recorded_permission_mode_outside_the_allowed_four_is_broken(env, mode):
    env.add(status="crashed", permission_mode=mode)
    assert env.run_cli("resume", "alpha") == 2
    assert env.call_count() == 0 and len(env.runs()) == 1


def test_a_recorded_claude_that_is_gone_is_broken(env, capsys):
    env.add(status="crashed", claude_bin="no-such-claude")
    assert env.run_cli("resume", "alpha") == 2
    assert "claude_bin" in capsys.readouterr().err
    assert len(env.runs()) == 1


def test_a_capacity_wait_refuses_with_exit_1_and_starts_nothing(env, capsys):
    env.config("", f'capacity_cmd = [{json.dumps(sys.executable)}, "-c", "print(\'wait: busy\')"]')
    env.add(status="crashed")
    assert env.run_cli("resume", "alpha") == 1
    assert "wait: busy" in capsys.readouterr().err
    assert env.call_count() == 0 and len(env.runs()) == 1 and env.run()["attempts"] == 1


def test_a_capacity_command_that_cannot_answer_is_broken(env):
    env.config("", f'capacity_cmd = [{json.dumps(sys.executable)}, "-c", "import sys; sys.exit(3)"]')
    env.add(status="crashed")
    assert env.run_cli("resume", "alpha") == 2
    assert env.call_count() == 0


def test_a_capacity_ok_lets_the_resume_through(env):
    env.config("", f'capacity_cmd = [{json.dumps(sys.executable)}, "-c", "print(\'ok\')"]')
    env.add(status="crashed")
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.run_cli("resume", "alpha") == 0


@pytest.mark.parametrize("budget, expected", [("5", 5.0), ("160", 30.0)])
def test_the_capacity_command_timeout_is_capped_by_the_budget(env, fake_clock, monkeypatch, budget, expected):
    env.config("", f'capacity_cmd = [{json.dumps(sys.executable)}, "-c", "print(\'wait: x\')"]')
    env.add(status="crashed")
    seen = []
    real_run = supervisor.subprocess.run

    def spy(argv, **kwargs):
        if argv and argv[0] == sys.executable:
            seen.append(kwargs.get("timeout"))
        return real_run(argv, **kwargs)

    monkeypatch.setattr(supervisor.subprocess, "run", spy)
    assert env.run_cli("resume", "alpha", budget=budget) == 1
    assert seen == [expected]


# --- resume: locking ---------------------------------------------------------------------------------------------

def test_two_resumes_of_one_run_relaunch_it_once(env):
    env.add(status="crashed")
    env.stub('echo x >> "$FAKE_CALLS"\ncat > /dev/null\nsleep 30\n')
    codes = []
    threads = [threading.Thread(target=lambda: codes.append(env.run_cli("resume", "alpha"))) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [0, 1]
    assert env.call_count() == 1
    assert [r["n"] for r in env.runs()] == [1, 2]


def test_resume_with_the_registry_lock_held_gives_up_within_the_budget_and_starts_nothing(env, fake_clock, capsys):
    env.add(status="crashed")
    with hold_registry(env):
        assert env.run_cli("resume", "alpha", budget=4) == 2
    err = capsys.readouterr().err
    assert "registry lock" in err and "nothing started" in err
    assert 1.0 <= sum(fake_clock.sleeps) <= 4.0
    assert env.call_count() == 0 and len(env.runs()) == 1


def test_the_registry_is_saved_while_resume_holds_its_lock(env, monkeypatch):
    env.add(status="crashed")
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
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
    assert env.run_cli("resume", "alpha") == 0
    assert held and all(held)


def test_a_failed_spawn_leaves_the_registry_as_it_was(env, monkeypatch, capsys):
    env.add(status="crashed")
    before = (env.root / "state" / "runs.json").read_text()

    def boom(*args, **kwargs):
        raise OSError("no fork")

    monkeypatch.setattr(supervisor, "start", boom)
    assert env.run_cli("resume", "alpha") == 2
    assert "no fork" in capsys.readouterr().err
    assert (env.root / "state" / "runs.json").read_text() == before


def test_the_settle_wait_is_bounded_by_the_budget(env, fake_clock, monkeypatch):
    monkeypatch.setattr(supervisor_status, "RESUME_SETTLE_S", 100.0)
    env.add(status="crashed")
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    real_sleep = fake_clock.sleep

    def slow(seconds):
        real_sleep(seconds)
        import time
        time.sleep(0.001)

    monkeypatch.setattr(supervisor, "sleep", slow)
    assert env.run_cli("resume", "alpha", budget=6) == 0
    assert sum(fake_clock.sleeps) <= 6.0


# --- stop -------------------------------------------------------------------------------------------------------------

PID = 424242
TICKS = 777


class Signals:
    """Replaces os.killpg and os.getpgid; on a signal it can make the fake process die or change."""

    def __init__(self, fake_proc, on=None):
        self.sent: list[tuple[int, int]] = []
        self.fake_proc = fake_proc
        self.on = on or {}

    def killpg(self, pgid, sig):
        self.sent.append((pgid, sig))
        action = self.on.get(sig)
        if action:
            action(self)

    def die(self):
        shutil.rmtree(self.fake_proc.path / str(PID))

    def reuse(self):
        self.fake_proc.add(PID, TICKS + 1)


@pytest.fixture
def stopping(env, fake_proc, fake_clock, monkeypatch):
    env.add(status="running", pid=PID, ticks=TICKS)
    env.report()
    fake_proc.add(PID, TICKS)
    sig = Signals(fake_proc)
    monkeypatch.setattr(os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(os, "killpg", sig.killpg)
    sig.env = env
    sig.clock = fake_clock
    return sig


def test_stop_sends_sigterm_and_records_stopped_when_the_group_dies(stopping, capsys):
    stopping.on[signal.SIGTERM] = Signals.die
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 0
    assert stopping.sent == [(PID, signal.SIGTERM)]
    run = stopping.env.run()
    assert run["status"] == "stopped" and run["stopped_at"] == NOW
    assert "stopped alpha-1" in capsys.readouterr().out


def test_super_stop_without_apply_sends_no_signal(stopping, capsys):
    before = stopping.env.run()
    assert stopping.env.run_cli("stop", "alpha") == 0
    assert stopping.sent == []
    assert stopping.env.run() == before and stopping.env.run()["status"] == "running"
    out = capsys.readouterr().out
    assert "would stop alpha-1" in out and "--apply" in out
    forced = stopping.env.run_cli("stop", "alpha", "--force", "--reason", "stuck in a loop")
    assert forced == 0 and stopping.sent == []
    assert not (stopping.env.root / "state" / "forced-stops.jsonl").exists()


def test_super_stop_safety_apply_in_config_stops(stopping):
    stopping.on[signal.SIGTERM] = Signals.die
    stopping.env.config(supervisor_body="[safety.apply]\nsuper_stop = true")
    assert stopping.env.run_cli("stop", "alpha") == 0
    assert stopping.sent == [(PID, signal.SIGTERM)]


def test_stop_escalates_to_sigkill_after_ten_seconds_of_fake_time(stopping):
    stopping.on[signal.SIGKILL] = Signals.die
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 0
    assert stopping.sent == [(PID, signal.SIGTERM), (PID, signal.SIGKILL)]
    waited = sum(stopping.clock.sleeps)
    assert supervisor_status.STOP_GRACE_S == 10
    assert 10 <= waited < 10 + 3 * supervisor.LOCK_RETRY_S + 2 * supervisor_status.STOP_POLL_S + supervisor_status.KILL_WAIT_S
    assert stopping.env.run()["status"] == "stopped"


def test_stop_does_not_sigkill_when_the_group_died_inside_the_ten_seconds(stopping):
    def die_late(sig):
        if sum(stopping.clock.sleeps) >= 4:
            sig.die()

    real_sleep = stopping.clock.sleep

    def sleep(seconds):
        real_sleep(seconds)
        die_late(stopping)

    stopping.env.monkeypatch.setattr(supervisor, "sleep", sleep)
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 0
    assert stopping.sent == [(PID, signal.SIGTERM)]


def test_stop_does_not_sigkill_a_pid_that_was_reused_after_the_sigterm(stopping, capsys):
    stopping.on[signal.SIGTERM] = Signals.reuse
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 0
    assert stopping.sent == [(PID, signal.SIGTERM)]
    assert stopping.env.run()["status"] == "stopped"


def test_stop_reports_a_process_that_survives_sigkill_and_does_not_record_stopped(stopping, capsys):
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 1
    assert stopping.sent == [(PID, signal.SIGTERM), (PID, signal.SIGKILL)]
    assert "still alive" in capsys.readouterr().err
    assert stopping.env.run()["status"] == "stopping"  # signalled: the watcher must not resume it


def test_stop_with_a_budget_too_short_for_the_grace_sends_sigterm_only(stopping, capsys):
    assert stopping.env.run_cli("stop", "--apply", "alpha", budget=5) == 1
    assert stopping.sent == [(PID, signal.SIGTERM)]
    assert "run stop again" in capsys.readouterr().err
    assert stopping.env.run()["status"] == "stopping"
    assert sum(stopping.clock.sleeps) <= 5.0


def test_stop_with_a_budget_that_fits_the_grace_still_escalates(stopping):
    stopping.on[signal.SIGKILL] = Signals.die
    assert stopping.env.run_cli("stop", "--apply", "alpha", budget=60) == 0
    assert [s for _, s in stopping.sent] == [signal.SIGTERM, signal.SIGKILL]


@pytest.mark.parametrize("bad_pid", [1, 0, -1, -4242, None, "424242", True])
def test_stop_signals_nothing_for_a_pid_of_1_or_below_or_not_a_number(env, fake_proc, monkeypatch, bad_pid, capsys):
    env.add(status="running", pid=bad_pid, ticks=TICKS)
    fake_proc.add(1, TICKS)

    def boom(*args):
        raise AssertionError("signal sent")

    monkeypatch.setattr(os, "killpg", boom)
    monkeypatch.setattr(os, "kill", boom)
    assert env.run_cli("stop", "--apply", "alpha") == 2
    assert env.run()["status"] == "running"
    assert "refus" in capsys.readouterr().err


@pytest.mark.parametrize("bad_pid", [0, None])
def test_stop_records_a_resumable_record_with_no_usable_pid_as_stopped(env, fake_proc, monkeypatch, bad_pid):
    env.add(status="crashed", pid=bad_pid, ticks=TICKS)

    def boom(*args):
        raise AssertionError("signal sent")

    monkeypatch.setattr(os, "killpg", boom)
    monkeypatch.setattr(os, "kill", boom)
    assert env.run_cli("stop", "--apply", "alpha") == 1
    assert env.run()["status"] == "stopped"


def test_stop_signals_nothing_for_the_callers_own_process_group(env, fake_proc, monkeypatch, capsys):
    mine = os.getpgrp()
    env.add(status="running", pid=mine, ticks=TICKS)
    fake_proc.add(mine, TICKS)
    monkeypatch.setattr(os, "getpgid", lambda pid: mine)  # the real call fails once the group's leader has exited

    def boom(*args):
        raise AssertionError("signal sent")

    monkeypatch.setattr(os, "killpg", boom)
    monkeypatch.setattr(os, "kill", boom)
    assert env.run_cli("stop", "--apply", "alpha") == 2
    assert "process group" in capsys.readouterr().err
    assert env.run()["status"] == "running"


def test_stop_signals_nothing_when_the_recorded_pid_leads_some_other_group(env, fake_proc, monkeypatch, capsys):
    env.add(status="running", pid=PID, ticks=TICKS)
    fake_proc.add(PID, TICKS)
    monkeypatch.setattr(os, "getpgid", lambda pid: PID + 5)

    def boom(*args):
        raise AssertionError("signal sent")

    monkeypatch.setattr(os, "killpg", boom)
    assert env.run_cli("stop", "--apply", "alpha") == 2
    assert "not the run's own group" in capsys.readouterr().err
    assert env.run()["status"] == "running"


def test_stop_signals_nothing_for_mismatched_ticks(env, fake_proc, monkeypatch, capsys):
    env.add(status="running", pid=PID, ticks=TICKS)
    fake_proc.add(PID, TICKS + 1)
    monkeypatch.setattr(os, "getpgid", lambda pid: pid)

    def boom(*args):
        raise AssertionError("signal sent")

    monkeypatch.setattr(os, "killpg", boom)
    assert env.run_cli("stop", "--apply", "alpha") == 1
    assert "not running" in capsys.readouterr().err
    assert env.run()["status"] == "stopped"  # recorded, so no watcher resumes it


def test_stop_signals_nothing_for_a_dead_pid(env, fake_proc, monkeypatch):
    env.add(status="running", pid=PID, ticks=TICKS)

    def boom(*args):
        raise AssertionError("signal sent")

    monkeypatch.setattr(os, "killpg", boom)
    assert env.run_cli("stop", "--apply", "alpha") == 1


def test_stop_treats_a_process_that_vanishes_before_the_group_lookup_as_not_running(env, fake_proc, monkeypatch):
    env.add(status="running", pid=PID, ticks=TICKS)
    fake_proc.add(PID, TICKS)

    def gone(pid):
        raise ProcessLookupError

    def boom(*args):
        raise AssertionError("signal sent")

    monkeypatch.setattr(os, "getpgid", gone)
    monkeypatch.setattr(os, "killpg", boom)
    assert env.run_cli("stop", "--apply", "alpha") == 1


def test_stop_treats_a_group_that_is_already_gone_at_sigterm_as_stopped(stopping):
    def gone(pgid, sig):
        stopping.sent.append((pgid, sig))
        raise ProcessLookupError

    stopping.env.monkeypatch.setattr(os, "killpg", gone)
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 0
    assert stopping.env.run()["status"] == "stopped"


def test_stop_reports_a_signal_it_is_not_allowed_to_send(stopping, capsys):
    def denied(pgid, sig):
        raise PermissionError("not yours")

    stopping.env.monkeypatch.setattr(os, "killpg", denied)
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 2
    assert "not yours" in capsys.readouterr().err
    assert stopping.env.run()["status"] == "running"


def test_stop_of_an_unknown_run_is_a_usage_error(env):
    assert env.run_cli("stop", "--apply", "ghost") == 64
    assert env.run_cli("stop") == 64
    assert env.run_cli("stop", "--apply", "a", "b") == 64


def test_stop_with_the_registry_lock_held_signals_nothing(stopping, capsys):
    with hold_registry(stopping.env):
        assert stopping.env.run_cli("stop", "--apply", "alpha", budget=4) == 2
    assert stopping.sent == []
    assert "registry lock" in capsys.readouterr().err
    assert 1.0 <= sum(stopping.clock.sleeps) <= 4.0


def test_stop_that_cannot_record_its_result_says_the_process_was_stopped(stopping, capsys):
    holder = hold_registry(stopping.env)

    def lock_after_signal(sig):
        holder.__enter__()
        stopping.die()

    stopping.on[signal.SIGTERM] = lock_after_signal
    try:
        assert stopping.env.run_cli("stop", "--apply", "alpha", budget=20) == 2
    finally:
        holder.__exit__(None, None, None)
    err = capsys.readouterr().err
    assert "signalled" in err and "status not recorded" in err
    assert stopping.env.run()["status"] == "stopping"


def test_stop_acts_on_the_newest_record_of_the_name(env, fake_proc, fake_clock, monkeypatch):
    env.add(status="failed", n=1)
    env.report()
    env.add(status="running", n=2, pid=PID, ticks=TICKS)
    fake_proc.add(PID, TICKS)
    sig = Signals(fake_proc, {signal.SIGTERM: Signals.die})
    monkeypatch.setattr(os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(os, "killpg", sig.killpg)
    assert env.run_cli("stop", "--apply", "alpha") == 0
    assert (env.run(n=1)["status"], env.run(n=2)["status"]) == ("failed", "stopped")


def test_a_stopped_record_is_not_reclassified_by_status(stopping, capsys):
    stopping.on[signal.SIGTERM] = Signals.die
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 0
    stopping.env.result("garbage")
    assert status_json(stopping.env, capsys)["alpha"]["status"] == "stopped"


# --- stopping: the operator's stop is recorded before any signal -----------------------------------------------------

def test_stop_records_stopping_before_it_signals_and_stopped_after(stopping):
    seen = []

    def term(sig):
        seen.append(stopping.env.run()["status"])
        sig.die()

    stopping.on[signal.SIGTERM] = term
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 0
    assert seen == ["stopping"]
    assert stopping.env.run()["status"] == "stopped"


def test_stop_puts_the_prior_status_back_when_the_signal_is_refused(stopping):
    seen = []

    def denied(pgid, sig):
        seen.append(stopping.env.run()["status"])
        raise PermissionError("not yours")

    stopping.env.monkeypatch.setattr(os, "killpg", denied)
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 2
    assert seen == ["stopping"]
    assert stopping.env.run()["status"] == "running"


def test_stop_signals_nothing_when_it_cannot_record_stopping(stopping, capsys):
    def busy(*args, **kwargs):
        raise supervisor.LockTimeout("held")

    stopping.env.monkeypatch.setattr(supervisor_status, "_save_edits", busy)
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 2
    assert stopping.sent == []
    assert "nothing signalled" in capsys.readouterr().err
    assert stopping.env.run()["status"] == "running"


def test_stop_signals_nothing_when_the_record_changed_before_stopping_was_recorded(stopping, capsys):
    real = supervisor_status._save_edits

    def other_command_first(cfg, budget, edits, only_status=None):
        supervisor.update_run(cfg, "alpha", status="done")
        return real(cfg, budget, edits, only_status=only_status)

    stopping.env.monkeypatch.setattr(supervisor_status, "_save_edits", other_command_first)
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 1
    assert stopping.sent == []
    assert "nothing signalled" in capsys.readouterr().err
    assert stopping.env.run()["status"] == "done"


def test_stop_can_be_run_again_on_a_run_left_stopping(stopping):
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 1  # survives SIGKILL: left stopping
    assert stopping.env.run()["status"] == "stopping"
    stopping.on[signal.SIGTERM] = Signals.die
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 0
    assert stopping.env.run()["status"] == "stopped"


def test_a_stopping_record_with_a_live_process_stays_stopping_in_status(env, capsys):
    pid, ticks = env.live()
    env.add(status="stopping", pid=pid, ticks=ticks)
    assert status_json(env, capsys)["alpha"]["status"] == "stopping"
    assert env.run()["status"] == "stopping"


def test_a_stopping_record_whose_process_is_gone_becomes_stopped_never_crashed(env, capsys):
    env.add(status="stopping")
    got = status_json(env, capsys)["alpha"]
    assert (got["status"], got["next"], got["stopped_at"]) == ("stopped", "-", NOW)
    assert env.run()["status"] == "stopped"


def test_classify_never_calls_a_stopping_record_crashed(env):
    status, fields = supervisor_status.classify(env.cfg(), env.add(status="stopping"))
    assert status == "stopped" and fields == {"stopped_at": NOW}


def test_resume_refuses_a_stopping_record_and_starts_nothing(env, capsys):
    pid, ticks = env.live()
    env.add(status="stopping", pid=pid, ticks=ticks)
    before = (env.root / "state" / "runs.json").read_text()
    assert env.run_cli("resume", "alpha") == 1
    assert "still alive" in capsys.readouterr().err
    assert env.call_count() == 0
    assert (env.root / "state" / "runs.json").read_text() == before


def test_status_does_not_overwrite_a_record_that_became_stopping_after_it_was_read(env, monkeypatch):
    env.add(status="running")
    real = supervisor_status.classify

    def classify_then_stopping(cfg, run):
        out = real(cfg, run)
        supervisor.update_run(cfg, "alpha", status="stopping")  # `super stop` got there first
        return out

    monkeypatch.setattr(supervisor_status, "classify", classify_then_stopping)
    assert env.run_cli("status") == 0
    assert env.run()["status"] == "stopping"


def test_stop_really_ends_a_real_process_group(env):
    pid, ticks = env.live()
    env.add(status="running", pid=pid, ticks=ticks)
    env.report()
    waiter = threading.Thread(target=env.procs[0].wait)
    waiter.start()
    assert env.run_cli("stop", "--apply", "alpha") == 0
    waiter.join()
    assert env.procs[0].returncode == -signal.SIGTERM
    assert env.run()["status"] == "stopped"


# --- the module and the command line -------------------------------------------------------------------------------

def test_an_unknown_verb_is_a_usage_error(env):
    assert supervisor_status.main(["frobnicate"], {"cfg": env.cfg(), "budget_s": 10}) == 64
    assert supervisor_status.main([], {"cfg": env.cfg(), "budget_s": 10}) == 64


def test_the_module_text_names_no_plan_or_task_ids():
    text = (Path(supervisor_status.__file__)).read_text()
    import re
    assert not re.search(r"\b(?:Task|task) ?\d+\b|\bR\d\.\d\b|\bplan Task\b", text)


@pytest.mark.launcher_python
def test_the_cli_runs_the_status_command_through_the_launcher(env):
    launcher = Path(supervisor_status.__file__).resolve().parents[1] / "bin" / "orchkit"
    env.add(status="stopped")
    proc = subprocess.run(
        ["/bin/bash", str(launcher), "--config", str(env.cfg_file), "super", "status"],
        capture_output=True, text=True, timeout=60, env={"PATH": BARE_PATH, "ORCHKIT_NOW": str(NOW), "ORCHKIT_TEST_CLOCK": "1"},
    )
    assert proc.returncode == 0 and proc.stdout.split()[:2] == ["alpha", "stopped"], proc.stderr


# --- the finish check: incomplete runs and the stop gate -------------------------------------------------------------

def test_a_success_result_with_no_report_is_incomplete_not_done(env, capsys):
    env.add(status="running")
    env.result("success")
    got = status_json(env, capsys)["alpha"]
    assert (got["status"], got["next"]) == ("incomplete", "resume")
    assert env.run()["status"] == "incomplete"


@pytest.mark.parametrize("text", ["", "details with no status line", "# MERGED abc", "DONE"])
def test_a_success_result_whose_report_has_no_status_line_is_incomplete(env, capsys, text):
    env.add(status="running")
    env.result("success")
    env.report(text)
    assert status_json(env, capsys)["alpha"]["status"] == "incomplete"


def test_a_report_left_over_from_an_earlier_cycle_does_not_make_a_success_done(env, capsys):
    env.add(status="running")
    env.result("success")
    env.report("MERGED abc1234", mtime=NOW - 125 - 1)
    assert status_json(env, capsys)["alpha"]["status"] == "incomplete"
    env.report("MERGED abc1234", mtime=NOW - 125)
    assert status_json(env, capsys)["alpha"]["status"] == "incomplete"  # saved: only a running record is reclassified
    env.add(name="beta", status="running", workspace=str(env.workspace))
    env.result("success", name="beta")
    assert status_json(env, capsys)["beta"]["status"] == "done"


@pytest.mark.parametrize("line", ["MERGED abc1234", "MERGE READY", "HANDOFF READY"])
def test_each_finishing_status_line_with_a_validated_record_makes_a_success_done(env, capsys, line):
    env.add(status="running")
    env.result("success")
    env.report(line)
    assert status_json(env, capsys)["alpha"]["status"] == "done"


# --- run to validated --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("result", [True, False])
def test_a_report_with_no_validated_record_is_not_done(env, capsys, result):
    env.add(status="running")
    if result:
        env.result("success")
    env.report(validated=False)
    assert status_json(env, capsys)["alpha"]["status"] == "incomplete"


@pytest.mark.parametrize("text", ["", "ok\n", "Command: make check\n", "Command: make check\nOutput:\n\n",
                                  "Command:\nOutput: ok\n", "Output: ok\n"])
def test_a_validated_record_needs_a_command_and_its_output(env, capsys, text):
    env.add(status="running")
    env.result("success")
    env.report(validated=False)
    env.validated(text)
    assert status_json(env, capsys)["alpha"]["status"] == "incomplete"


@pytest.mark.parametrize("mtime, status", [(NOW - 5000 - 1, "incomplete"), (NOW - 1000, "done")])
def test_a_validated_record_counts_from_the_start_of_the_job_not_of_the_session(env, capsys, mtime, status):
    env.add(status="running", job_since=NOW - 5000)  # a resumed session: started_at is NOW - 125
    env.result("success")
    env.report(validated=False)
    env.validated(mtime=mtime)
    assert status_json(env, capsys)["alpha"]["status"] == status


@pytest.mark.parametrize("line", ["BLOCKED no credential", "WAITING ON the yes for the deletion"])
@pytest.mark.parametrize("result", [True, False])
def test_a_run_stopped_by_a_real_blocker_is_blocked_and_never_resumed(env, capsys, line, result):
    env.add(status="running")
    if result:
        env.result("success")
    env.report(line, validated=False)
    assert status_json(env, capsys)["alpha"]["status"] == "blocked"
    assert env.run_cli("resume", "alpha") == 1
    assert env.call_count() == 0


@pytest.mark.parametrize("head", ["Status: BLOCKED", "Status: NEEDS_CONTEXT"])
def test_a_status_report_of_a_blocker_is_blocked(env, capsys, monkeypatch, head):
    monkeypatch.setattr(finished, "check", lambda *a, **k: (True, "orchestrator finished"))
    env.add(status="running")
    env.result("success")
    env.report(head, validated=False)
    assert status_json(env, capsys)["alpha"]["status"] == "blocked"


def test_a_handoff_report_is_not_done_even_when_validated(env, capsys, monkeypatch):
    monkeypatch.setattr(finished, "check",
                        lambda *a, **k: (True, f"orchestrator finished: {finished.HANDOFF_NOTE}"))
    env.add(status="running")
    env.result("success")
    env.report("Status: DONE_WITH_CONCERNS")
    assert status_json(env, capsys)["alpha"]["status"] == "incomplete"


def test_a_launch_records_when_the_job_began_and_a_resume_keeps_it(env):
    env.add(status="crashed", job_since=NOW - 5000)
    env.run_cli("resume", "alpha")
    assert env.run()["n"] == 2 and env.run()["job_since"] == NOW - 5000


def test_the_sweep_shows_an_unreported_success_as_incomplete(env):
    from orchkit.checks import runs
    env.add(status="running")
    env.result("success")
    ctx = {"cfg": env.cfg(), "state_dir": env.root / "state", "remaining": lambda: 100.0}
    assert runs.run(ctx)["alpha-1"] == "incomplete"
    env.report()
    assert runs.run(ctx)["alpha-1"] == "done"


def test_resume_accepts_an_incomplete_run_and_counts_the_attempt(env):
    env.add(status="incomplete", attempts=1)
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.run_cli("resume", "alpha") == 0
    old, new = env.run(n=1), env.run(n=2)
    assert old["status"] == "incomplete" and (new["status"], new["attempts"]) == ("running", 2)
    assert env.call_count() == 1


def test_resume_of_an_incomplete_run_past_the_ladder_is_held(env, capsys):
    env.add(status="incomplete", resumes_used=1, fresh_used=1)
    assert env.run_cli("resume", "alpha") == 1
    assert env.run()["status"] == "held" and env.call_count() == 0
    page = (Path(env.run()["cwd"]) / "progress.md").read_text()
    assert "Spend more of the plan's budget to start it again?" in page
    assert "resumes 1, fresh starts 1, runs in a row with no progress 0" in page
    assert "resume steps" not in page

def test_resume_reclassifies_a_dead_success_without_a_report_as_incomplete_and_resumes_it(env):
    env.add(status="running")
    env.result("success")
    env.monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
    assert env.run_cli("resume", "alpha") == 0
    assert (env.run(n=1)["status"], env.run(n=2)["attempts"]) == ("incomplete", 2)


def forced_log(env) -> list[dict]:
    path = env.root / "state" / "forced-stops.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_stop_refuses_an_unfinished_orchestrator_and_signals_nothing(stopping, capsys):
    (stopping.env.workspace / "orch-done.md").unlink()
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 1
    assert stopping.sent == []
    assert "not finished" in capsys.readouterr().err
    assert stopping.env.run()["status"] == "running" and forced_log(stopping.env) == []


def test_stop_refuses_when_the_report_has_no_status_line_or_is_stale(stopping):
    stopping.env.report("notes only")
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 1
    stopping.env.report("MERGED abc1234", mtime=NOW - 3600)
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 1
    assert stopping.sent == [] and stopping.env.run()["status"] == "running"


def test_stop_of_a_finished_orchestrator_needs_no_force_and_writes_no_log(stopping):
    stopping.on[signal.SIGTERM] = Signals.die
    assert stopping.env.run_cli("stop", "--apply", "alpha") == 0
    assert stopping.env.run()["status"] == "stopped" and forced_log(stopping.env) == []


def test_force_with_a_reason_stops_an_unfinished_run_and_logs_it_before_the_first_signal(stopping):
    (stopping.env.workspace / "orch-done.md").unlink()
    seen = []

    def die_after_noting_the_log(sig):
        seen.append(forced_log(stopping.env))
        Signals.die(sig)

    stopping.on[signal.SIGTERM] = die_after_noting_the_log
    assert stopping.env.run_cli("stop", "--apply", "alpha", "--force", "--reason", "stuck in a loop") == 0
    assert len(seen) == 1 and len(seen[0]) == 1  # the entry was already on disk when SIGTERM went out
    entry = seen[0][0]
    assert (entry["name"], entry["n"], entry["pid"], entry["reason"]) == ("alpha", 1, PID, "stuck in a loop")
    assert entry["at"] == NOW and "orch-done.md" in entry["unfinished"]
    assert stopping.env.run()["status"] == "stopped"


@pytest.mark.parametrize("args", [["--force"], ["--reason", "stuck in a loop"], ["--force", "--reason", "  "],
                                  ["--force", "--reason", ""]])
def test_force_and_reason_must_come_together_and_the_reason_not_be_blank(stopping, args):
    (stopping.env.workspace / "orch-done.md").unlink()
    assert stopping.env.run_cli("stop", "--apply", "alpha", *args) == 64
    assert stopping.sent == [] and forced_log(stopping.env) == []


def test_stop_signals_nothing_when_the_forced_stop_cannot_be_logged(stopping, capsys):
    (stopping.env.workspace / "orch-done.md").unlink()
    (stopping.env.root / "state" / "forced-stops.jsonl").mkdir()
    assert stopping.env.run_cli("stop", "--apply", "alpha", "--force", "--reason", "stuck in a loop") == 2
    assert stopping.sent == [] and stopping.env.run()["status"] == "running"
    assert "nothing signalled" in capsys.readouterr().err
