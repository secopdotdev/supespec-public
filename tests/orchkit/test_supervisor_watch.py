"""`orchkit super watch` and `orchkit super supervise`: the zero-token death trigger and the push seat."""
import calendar
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from orchkit import cli, paths, statefile, supervisor, supervisor_status, supervisor_watch

FAKES = Path(__file__).resolve().parent / "fakes"
RESULTS = Path(__file__).resolve().parent / "fixtures" / "results"
TOOLKIT = Path(__file__).resolve().parents[2] / "plugins" / "supespec"
PROMPT_TEMPLATE = TOOLKIT / "orchkit" / "templates" / "supervision-prompt.md"
SLEEP = shutil.which("sleep")
TRUE = shutil.which("true")
NOW = calendar.timegm((2026, 12, 19, 12, 0, 0))
SID = "0b8f3e1a-5a7c-4c0e-9d52-2f6f1f3a9c11"
RESUME_TEXT = "Read STATE.md first, then continue.\n"
DEAD = object()


class Env:
    """A project with a config, a hand-written registry, a resume prompt and a PATH holding only stubs."""

    def __init__(self, tmp_path, monkeypatch):
        self.root = tmp_path / "proj"
        self.root.mkdir()
        self.tmp = tmp_path
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.workspace = tmp_path / "ws"
        self.workspace.mkdir()
        self.cwd = tmp_path / "wt"
        self.cwd.mkdir()
        self.brief = tmp_path / "brief.md"
        self.brief.write_text("the original brief\n")
        self.prompt = tmp_path / "resume-prompt.md"
        self.prompt.write_text(RESUME_TEXT)
        self.cfg_file = self.root / ".orchkit.toml"
        self.argv_file = tmp_path / "claude-argv"
        self.stdin_file = tmp_path / "claude-stdin"
        self.calls = tmp_path / "claude-calls"
        self.tmux_log = tmp_path / "tmux-log"
        self.tmux_sessions = tmp_path / "tmux-sessions"
        for tool in ("cat", "sleep", "env"):
            os.symlink(shutil.which(tool), self.bin / tool)
        wrapper = self.bin / "claude"
        wrapper.write_text(f'#!/bin/sh\necho x >> "$FAKE_CALLS"\nexec {FAKES / "claude"} "$@"\n')
        wrapper.chmod(0o755)
        monkeypatch.setenv("PATH", str(self.bin))
        monkeypatch.setenv("FAKE_CLAUDE_ARGV", str(self.argv_file))
        monkeypatch.setenv("FAKE_CLAUDE_STDIN", str(self.stdin_file))
        monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "30")
        monkeypatch.setenv("FAKE_CALLS", str(self.calls))
        monkeypatch.setenv("FAKE_TMUX_LOG", str(self.tmux_log))
        monkeypatch.setenv("FAKE_TMUX_SESSIONS", str(self.tmux_sessions))
        monkeypatch.setenv("ORCHKIT_NOW", str(NOW))
        os.symlink(FAKES / "tmux", self.bin / "tmux")
        self.monkeypatch = monkeypatch
        self.procs: list[subprocess.Popen] = []
        self.config()

    def config(self, supervisor_body: str = "", watch_body: str = ""):
        text = "[project]\nstate_dir = \"state\"\n[supervisor]\n"
        text += f"resume_prompt = {json.dumps(str(self.prompt))}\n{supervisor_body}\n"
        if watch_body:
            text += f"[watch]\n{watch_body}\n"
        self.cfg_file.write_text(text)

    def cfg(self):
        from orchkit import config
        return config.load(self.cfg_file)

    def with_tmux(self):
        assert (self.bin / "tmux").exists()  # every run needs it, so __init__ links it

    def live(self) -> tuple[int, int]:
        proc = subprocess.Popen([SLEEP, "30"], start_new_session=True)
        self.procs.append(proc)
        return proc.pid, paths.start_ticks(proc.pid)

    def dead_pid(self) -> int:
        proc = subprocess.Popen([TRUE])
        proc.wait()
        return proc.pid

    def add(self, name="alpha", n=1, status="running", pid=DEAD, ticks=1, attempts=1, **over) -> dict:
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

    def add_live(self, **over) -> dict:
        pid, ticks = self.live()
        return self.add(pid=pid, ticks=ticks, **over)

    def result(self, fixture: str, name="alpha", n=1) -> Path:
        out = self.workspace / "runs" / f"{name}-{n}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text((RESULTS / f"{fixture}.json").read_text())
        return out

    def report(self, text="MERGED abc1234", mtime=NOW, validated=True) -> Path:
        path = self.workspace / "orch-done.md"
        path.write_text(text + "\n")
        os.utime(path, (mtime, mtime))
        if validated:
            record = self.workspace / "validated.md"
            record.write_text("Command: make check\nOutput: ok\n")
            os.utime(record, (mtime, mtime))
        return path

    def state_md(self, questions="none", mtime=NOW - 60) -> Path:
        path = self.workspace / "STATE.md"
        path.write_text("# STATE alpha\nUpdated: 2026-12-19T11:00:00Z\nStatus: building\n"
                        f"Next: go on\nQuestions: {questions}\n")
        os.utime(path, (mtime, mtime))
        return path

    def tick(self, capsys, name="alpha", *extra) -> tuple[int, list[str]]:
        capsys.readouterr()
        code = cli.main(["--config", str(self.cfg_file), "super", "watch", name, "--once", *extra])
        return code, capsys.readouterr().out.splitlines()

    def runs(self):
        return supervisor.load_runs(self.cfg())

    def run(self, name="alpha", n=None):
        mine = [r for r in self.runs() if r["name"] == name and (n is None or r["n"] == n)]
        return max(mine, key=lambda r: r["n"])

    def call_count(self) -> int:
        return len(self.calls.read_text().splitlines()) if self.calls.exists() else 0

    def kill(self, run: dict) -> None:
        """Kill a run's process group; the zombie is left for the watcher to reap, as in production."""
        os.killpg(run["pid"], signal.SIGKILL)
        for _ in range(500):  # at most about 5 s, counted, not timed
            if not paths.pid_alive(run["pid"], run["start_ticks"]):
                break
            try:
                state = (Path("/proc") / str(run["pid"]) / "stat").read_text().rsplit(")", 1)[1].split()[0]
            except OSError:  # a tmux window is not this process's child: init may have reaped it already
                break
            if state == "Z":
                break
            time.sleep(0.01)

    def tmux_calls(self) -> list[list[str]]:
        if not self.tmux_log.exists():
            return []
        raw = self.tmux_log.read_bytes().decode()
        return [call.split("\0") for call in raw.split("\0\0") if call]


@pytest.fixture
def env(tmp_path, monkeypatch):
    e = Env(tmp_path, monkeypatch)
    yield e
    try:
        left = e.runs()
    except statefile.StateCorrupt:
        left = []
    for pid in [r.get("pid") for r in left if "resumed_from" in r] + [p.pid for p in e.procs]:
        if isinstance(pid, int) and pid > 1 and pid != os.getpgrp():
            for kill in (os.killpg, os.kill):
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
def fast_settle(monkeypatch):
    monkeypatch.setattr(supervisor_status, "RESUME_SETTLE_S", 0.4)


class FakeClock:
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


# --- idle and usage -------------------------------------------------------------------------------------------

def test_an_idle_tick_prints_nothing_and_starts_no_model(env, capsys, fake_clock):
    env.add_live()
    env.state_md()
    code, lines = env.tick(capsys)
    assert (code, lines) == (0, [])
    assert env.call_count() == 0
    assert len(env.runs()) == 1


def test_a_watch_of_an_unknown_name_is_a_usage_error(env, capsys, fake_clock):
    env.add_live()
    capsys.readouterr()
    code = cli.main(["--config", str(env.cfg_file), "super", "watch", "nosuch", "--once"])
    out = capsys.readouterr()
    assert code == 64 and out.out == ""
    assert "no run named" in out.err


@pytest.mark.parametrize("args", [[], ["alpha", "beta"], ["alpha", "--interval", "0"],
                                  ["alpha", "--interval", "soon"], ["bad name"]])
def test_watch_needs_one_plain_name_and_a_positive_interval(env, capsys, args):
    env.add_live()
    capsys.readouterr()
    assert cli.main(["--config", str(env.cfg_file), "super", "watch", *args, "--once"]) == 64
    assert capsys.readouterr().out == ""


# --- DEAD: one resume at zero model cost until it is needed ----------------------------------------------------

def test_killing_a_run_leads_to_exactly_one_resume_with_the_resume_prompt(env, capsys, fake_clock):
    run = env.add_live()
    env.state_md()
    assert env.tick(capsys) == (0, [])
    env.kill(run)
    code, lines = env.tick(capsys)
    assert code == 0
    assert lines == ["DEAD alpha-1 crashed; resumed as alpha-2"]
    assert env.call_count() == 1
    assert env.argv_file.read_text().splitlines()[-1] == f"Read {env.prompt} and follow it."
    assert "--resume" in env.argv_file.read_text().splitlines()
    newest = env.run()
    assert (newest["n"], newest["status"], newest["attempts"], newest["resumed_from"]) == (2, "running", 2, 1)
    # the resumed run is alive: further ticks start nothing and print nothing
    for _ in range(3):
        assert env.tick(capsys) == (0, [])
    assert env.call_count() == 1 and len(env.runs()) == 2


def test_a_dead_failed_run_reports_its_classified_status(env, capsys, fake_clock):
    env.add(status="running")
    env.result("refusal")
    code, lines = env.tick(capsys)
    assert lines == ["DEAD alpha-1 failed; resumed as alpha-2"]
    assert env.call_count() == 1


def test_a_dead_run_already_recorded_as_crashed_is_resumed_once(env, capsys, fake_clock):
    env.add(status="crashed")
    assert env.tick(capsys)[1] == ["DEAD alpha-1 crashed; resumed as alpha-2"]
    assert env.tick(capsys)[1] == []
    assert env.call_count() == 1


def test_a_resume_never_starts_while_a_run_of_that_name_is_alive(env, capsys, fake_clock):
    env.add(n=1, status="crashed")
    env.add_live(n=2, status="running", attempts=2)
    env.state_md()
    assert env.tick(capsys) == (0, [])
    assert env.call_count() == 0 and len(env.runs()) == 2


def test_a_zombie_child_of_the_watcher_counts_as_dead_and_is_reaped(env, capsys, fake_clock):
    env.add(status="crashed", attempts=1)
    env.tick(capsys)
    resumed = env.run()
    env.kill(resumed)  # the watcher's own child, now a zombie
    code, lines = env.tick(capsys)
    assert lines == ["DEAD alpha-2 crashed; started fresh as alpha-3"]
    assert env.call_count() == 2


# --- BLOCKED --------------------------------------------------------------------------------------------------

def test_past_the_crash_ladder_the_run_is_held_and_blocked_once(env, capsys, fake_clock):
    env.add(status="crashed", resumes_used=1)  # the one fresh start is left
    assert env.tick(capsys)[1] == ["DEAD alpha-1 crashed; started fresh as alpha-2"]
    env.kill(env.run())
    code, lines = env.tick(capsys)
    assert code == 0
    assert len(lines) == 1 and lines[0].startswith("BLOCKED alpha-2 ") and "held" in lines[0]
    assert env.call_count() == 1 and len(env.runs()) == 2
    assert env.run()["status"] == "held"
    for _ in range(2):
        assert env.tick(capsys) == (0, [])
    assert env.call_count() == 1


@pytest.mark.parametrize("fixture, status", [("error_max_turns", "stopped-budget")])
def test_a_dead_run_that_cannot_be_resumed_gives_blocked_once(env, capsys, fake_clock, fixture, status):
    env.add(status="running")
    env.result(fixture)
    code, lines = env.tick(capsys)
    assert lines == [f"BLOCKED alpha-1 status {status}, not resumable"]
    assert env.run()["status"] == status
    assert env.tick(capsys) == (0, [])
    assert env.call_count() == 0


def test_a_refused_resume_gives_blocked_with_the_reason_and_is_retried_silently(env, capsys, fake_clock):
    env.add(status="crashed", claude_bin="no-such-claude")
    code, lines = env.tick(capsys)
    assert len(lines) == 1 and lines[0].startswith("BLOCKED alpha-1 ") and "not found" in lines[0]
    assert env.tick(capsys) == (0, [])
    assert env.call_count() == 0 and len(env.runs()) == 1


def test_the_blocked_push_carries_the_refusal_not_a_warning_printed_before_it(env, capsys, fake_clock):
    env.add(status="crashed")
    env.monkeypatch.setenv("FAKE_TMUX_RC", "1")  # no systemd-run on this PATH, so a warning comes first
    lines = env.tick(capsys)[1]
    assert len(lines) == 1 and lines[0].startswith("BLOCKED alpha-1 ")
    assert "tmux" in lines[0] and "systemd-run" not in lines[0]


def test_a_busy_registry_is_retried_and_never_pushed(env, capsys, fake_clock):
    env.add(status="crashed")
    with supervisor._registry_lock(supervisor._registry(env.cfg()), 1):
        assert env.tick(capsys) == (0, [])
    assert env.tick(capsys)[1] == ["DEAD alpha-1 crashed; resumed as alpha-2"]


def test_a_limited_run_before_its_reset_gives_one_blocked_then_resumes_when_the_time_comes(env, capsys, fake_clock):
    env.add(status="limited", next_attempt_at=NOW + 600)
    code, lines = env.tick(capsys)
    assert len(lines) == 1 and lines[0].startswith("BLOCKED alpha-1 ") and "limited until" in lines[0]
    assert env.tick(capsys) == (0, [])
    env.monkeypatch.setenv("ORCHKIT_NOW", str(NOW + 601))
    assert env.tick(capsys)[1] == ["DEAD alpha-1 limited; resumed as alpha-2"]
    assert env.call_count() == 1


def test_the_limited_wait_does_not_use_up_the_push_for_a_later_real_refusal(env, capsys, fake_clock):
    env.add(status="limited", next_attempt_at=NOW + 600, claude_bin="no-such-claude")
    lines = env.tick(capsys)[1]
    assert len(lines) == 1 and "limited until" in lines[0]
    assert env.tick(capsys) == (0, [])
    env.monkeypatch.setenv("ORCHKIT_NOW", str(NOW + 601))
    lines = env.tick(capsys)[1]
    assert len(lines) == 1 and lines[0].startswith("BLOCKED alpha-1 ") and "not found" in lines[0]
    assert env.tick(capsys) == (0, [])
    assert env.call_count() == 0


def test_a_stopped_run_is_silent(env, capsys, fake_clock):
    env.add(status="stopped")
    assert env.tick(capsys) == (0, [])
    assert env.call_count() == 0


# --- an operator stop is never undone ---------------------------------------------------------------------------

def stop(env, *extra) -> int:
    return cli.main(["--config", str(env.cfg_file), "super", "stop", "alpha", "--apply", *extra])


@pytest.mark.parametrize("status", ["running", "crashed", "limited", "failed", "incomplete", "stopping"])
def test_stopping_a_dead_run_sticks_so_the_next_tick_restarts_nothing(env, capsys, fake_clock, status):
    env.add(status=status)
    assert cli.main(["--config", str(env.cfg_file), "super", "stop", "--apply", "alpha"]) == 1  # nothing signalled
    assert env.run()["status"] == "stopped"
    env.tick(capsys)
    assert [(r["n"], r["status"]) for r in env.runs()] == [(1, "stopped")]
    assert not env.calls.exists()


def test_a_stop_sticks_when_a_tick_saves_the_crash_between_its_read_and_its_save(env, monkeypatch):
    env.add(status="running")
    real = supervisor_status._save_edits

    def tick_first(cfg, budget, edits, only_status=None):
        monkeypatch.setattr(supervisor_status, "_save_edits", real)
        real(cfg, budget, {("alpha", 1): {"status": "crashed"}})
        return real(cfg, budget, edits, only_status)

    monkeypatch.setattr(supervisor_status, "_save_edits", tick_first)
    assert cli.main(["--config", str(env.cfg_file), "super", "stop", "--apply", "alpha"]) == 1
    assert env.run()["status"] == "stopped"


def test_a_report_only_stop_of_a_dead_run_records_nothing(env, capsys):
    env.add(status="crashed")
    capsys.readouterr()
    assert cli.main(["--config", str(env.cfg_file), "super", "stop", "alpha"]) == 1
    assert "--apply" in capsys.readouterr().err and env.run()["status"] == "crashed"


def test_stopping_a_dead_run_that_already_finished_leaves_it_done(env):
    env.add(status="running")
    env.result("success")
    env.report()
    assert cli.main(["--config", str(env.cfg_file), "super", "stop", "--apply", "alpha"]) == 1
    assert env.run()["status"] == "running"


def test_a_tick_between_the_kill_and_the_stopped_save_resumes_nothing(env, capsys, fake_clock, monkeypatch):
    env.add_live()
    env.report()
    env.state_md()
    proc = env.procs[-1]
    seen = []

    def gone(run, seconds):
        proc.wait()  # the process is dead and reaped; `stopped` is not saved yet
        seen.append((env.run()["status"], env.tick(capsys)))
        return True

    monkeypatch.setattr(supervisor_status, "_wait_gone", gone)
    assert stop(env) == 0
    assert seen == [("stopping", (0, []))]
    assert env.call_count() == 0 and len(env.runs()) == 1
    assert env.run()["status"] == "stopped"
    assert env.tick(capsys) == (0, [])
    assert env.call_count() == 0


def test_a_watcher_never_resumes_a_stopping_run_and_a_dead_one_becomes_stopped(env, capsys, fake_clock):
    env.add(status="stopping")
    assert env.tick(capsys) == (0, [])
    assert env.call_count() == 0 and len(env.runs()) == 1
    assert env.run()["status"] == "stopped" and env.run()["stopped_at"] == NOW
    assert env.tick(capsys) == (0, [])


def test_a_live_stopping_run_is_silent_and_never_stale(env, capsys, fake_clock):
    env.add_live(status="stopping", started_at=NOW - 3 * 3600)
    env.state_md(mtime=NOW - 3 * 3600)
    assert env.tick(capsys) == (0, [])
    assert env.run()["status"] == "stopping" and env.call_count() == 0


def test_a_tick_that_classified_a_running_record_before_the_stop_marked_it_resumes_nothing(
        env, capsys, fake_clock, monkeypatch):
    env.add(status="running")
    real = supervisor_status.classify

    def classify_then_stopping(cfg, run):
        out = real(cfg, run)
        supervisor.update_run(cfg, "alpha", status="stopping")  # `super stop` recorded its intent just now
        return out

    monkeypatch.setattr(supervisor_status, "classify", classify_then_stopping)
    assert env.tick(capsys) == (0, [])
    assert env.call_count() == 0 and len(env.runs()) == 1
    assert env.run()["status"] == "stopping"


# --- QUESTION -------------------------------------------------------------------------------------------------

def questions(env, text: str, name="QUESTIONS.md") -> Path:
    path = env.workspace / name
    path.write_text(text)
    return path


def test_a_questions_line_that_names_a_file_pushes_its_first_line_and_no_path(env, capsys, fake_clock):
    env.add_live()
    env.state_md("none")
    assert env.tick(capsys) == (0, [])
    questions(env, "\n  \n# Which   database?  \nsecond line\n")
    env.state_md("QUESTIONS.md")
    assert env.tick(capsys)[1] == ["QUESTION alpha # Which database?"]
    assert env.tick(capsys) == (0, [])


def test_a_new_round_in_the_same_file_pushes_again_and_an_unchanged_file_never_does(env, capsys, fake_clock):
    env.add_live()
    path = questions(env, "Which database?\n")
    env.state_md("QUESTIONS.md")
    assert env.tick(capsys)[1] == ["QUESTION alpha Which database?"]
    for _ in range(3):
        assert env.tick(capsys) == (0, [])
    env.state_md("QUESTIONS.md", mtime=NOW - 30)  # STATE.md rewritten, file unchanged
    assert env.tick(capsys) == (0, [])
    path.write_text("Which database?\nand which cache?\n")  # same first line, new content
    assert env.tick(capsys)[1] == ["QUESTION alpha Which database?"]
    assert env.tick(capsys) == (0, [])
    path.write_text("Which queue?\n")
    assert env.tick(capsys)[1] == ["QUESTION alpha Which queue?"]


def test_the_question_file_text_is_cut_at_120_characters(env, capsys, fake_clock):
    env.add_live()
    questions(env, "q" * 300 + "\n")
    env.state_md("QUESTIONS.md")
    line = env.tick(capsys)[1][0]
    assert line == "QUESTION alpha " + "q" * 120


def test_a_path_in_a_subfolder_and_an_absolute_path_inside_the_workspace_are_read(env, capsys, fake_clock):
    env.add_live()
    (env.workspace / "notes").mkdir()
    questions(env, "Relative question\n", "notes/Q.md")
    env.state_md("notes/Q.md")
    assert env.tick(capsys)[1] == ["QUESTION alpha Relative question"]
    inside = questions(env, "Absolute question\n", "A.md")
    env.state_md(str(inside))
    assert env.tick(capsys)[1] == ["QUESTION alpha Absolute question"]


def test_control_characters_in_the_question_never_reach_the_push_line(env, capsys, fake_clock):
    env.add_live()
    questions(env, "Which\x1b[31m db\x07?\x00\r\x85now\n")
    env.state_md("QUESTIONS.md")
    lines = env.tick(capsys)[1]
    assert lines == ["QUESTION alpha Which [31m db ? now"]
    assert not any(ord(c) < 32 or 0x7f <= ord(c) <= 0x9f for c in lines[0])


def test_a_missing_or_empty_question_file_falls_back_to_the_value_text(env, capsys, fake_clock):
    env.add_live()
    env.state_md("QUESTIONS.md")
    assert env.tick(capsys)[1] == ["QUESTION alpha QUESTIONS.md"]
    assert env.tick(capsys) == (0, [])
    questions(env, "\n  \n")
    assert env.tick(capsys) == (0, [])  # empty file: still the same value text, still once
    questions(env, "Now there is a question\n")
    assert env.tick(capsys)[1] == ["QUESTION alpha Now there is a question"]


def test_a_questions_line_that_is_plain_text_is_pushed_as_text(env, capsys, fake_clock):
    env.add_live()
    env.state_md("QUESTIONS.md: which database?")
    assert env.tick(capsys)[1] == ["QUESTION alpha QUESTIONS.md: which database?"]
    assert env.tick(capsys) == (0, [])
    env.state_md("QUESTIONS.md: which cache?")
    assert env.tick(capsys)[1] == ["QUESTION alpha QUESTIONS.md: which cache?"]
    env.state_md("none")
    assert env.tick(capsys) == (0, [])


def test_a_path_outside_the_workspace_is_not_read(env, capsys, fake_clock):
    env.add_live()
    outside = env.tmp / "outside.md"
    outside.write_text("SECRET outside text\n")
    env.state_md(str(outside))
    line = env.tick(capsys)[1][0]
    assert line == f"QUESTION alpha {outside}"[:199] and "SECRET" not in line
    env.state_md("../outside.md")
    line = env.tick(capsys)[1][0]
    assert line == "QUESTION alpha ../outside.md" and "SECRET" not in line


def test_a_symlink_that_leaves_the_workspace_is_not_read(env, capsys, fake_clock):
    env.add_live()
    outside = env.tmp / "outside.md"
    outside.write_text("SECRET outside text\n")
    os.symlink(outside, env.workspace / "link.md")
    env.state_md("link.md")
    assert env.tick(capsys)[1] == ["QUESTION alpha link.md"]


def test_a_question_value_that_cannot_be_a_path_is_pushed_as_text(env, capsys, fake_clock):
    env.add_live()
    env.state_md("q" * 300)
    assert env.tick(capsys)[1] == ["QUESTION alpha " + "q" * 120]


def test_a_question_on_a_finished_run_is_still_reported(env, capsys, fake_clock):
    env.add(status="done")
    env.state_md("QUESTIONS.md")
    lines = env.tick(capsys)[1]
    assert "QUESTION alpha QUESTIONS.md" in lines


# --- DONE -----------------------------------------------------------------------------------------------------

def test_a_finished_run_gives_done_once_and_is_not_resumed(env, capsys, fake_clock):
    env.add(status="running")
    env.result("success")
    env.report()
    code, lines = env.tick(capsys)
    assert lines == ["DONE alpha"]
    assert env.run()["status"] == "done"
    assert env.tick(capsys) == (0, [])
    assert env.call_count() == 0


def test_a_run_recorded_as_done_gives_done_once(env, capsys, fake_clock):
    env.add(status="done")
    assert env.tick(capsys)[1] == ["DONE alpha"]
    assert env.tick(capsys)[1] == []


def test_a_successful_result_with_no_report_is_incomplete_and_resumed(env, capsys, fake_clock):
    env.add(status="running")
    env.result("success")
    assert env.tick(capsys)[1] == ["DEAD alpha-1 incomplete; resumed as alpha-2"]


def test_a_live_session_that_reported_but_did_not_validate_is_closed_and_continued(env, capsys, fake_clock):
    env.add_live(started_at=NOW - 7200)
    env.report(mtime=NOW - 3600, validated=False)
    env.state_md()
    _, lines = env.tick(capsys)
    assert env.run(n=1)["status"] == "incomplete"
    env.procs[-1].wait(timeout=10)
    lines += env.tick(capsys)[1]
    assert "DEAD alpha-1 incomplete; resumed as alpha-2" in lines and "DONE alpha" not in lines


def test_an_unreadable_job_record_keeps_a_reported_window(env, capsys, fake_clock, monkeypatch):
    env.add_live(started_at=NOW - 7200, job="alpha.0")
    env.report(mtime=NOW - 3600)
    env.state_md()
    monkeypatch.setattr(supervisor, "job_state", lambda _run: None)
    env.tick(capsys)
    env.tick(capsys)
    assert env.run(n=1)["status"] == "running" and env.procs[-1].poll() is None


def test_a_blocked_report_is_pushed_and_not_continued(env, capsys, fake_clock):
    env.add(status="running")
    env.report("BLOCKED permission denied", validated=False)
    _, lines = env.tick(capsys)
    assert lines == ["BLOCKED alpha-1 status blocked, not resumable (report: BLOCKED permission denied)"]
    assert env.call_count() == 0


# --- STALE ----------------------------------------------------------------------------------------------------

def test_a_live_run_with_no_change_for_the_stale_window_gives_stale_once(env, capsys, fake_clock):
    run = env.add_live(started_at=NOW - 3 * 3600)
    env.state_md(mtime=NOW - 46 * 60)
    for suffix in (".json", ".err", ".cmd"):
        path = supervisor.run_file(run, suffix)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
        os.utime(path, (NOW - 50 * 60, NOW - 50 * 60))
    code, lines = env.tick(capsys)
    assert lines == ["STALE alpha-1"]
    assert env.tick(capsys) == (0, [])
    assert env.call_count() == 0


def test_the_stale_window_is_the_watch_setting(env, capsys, fake_clock):
    env.config(watch_body="stale_minutes = 10")
    env.add_live(started_at=NOW - 3 * 3600)
    env.state_md(mtime=NOW - 11 * 60)
    assert env.tick(capsys)[1] == ["STALE alpha-1"]


def test_a_live_run_inside_the_stale_window_is_silent(env, capsys, fake_clock):
    env.add_live(started_at=NOW - 3 * 3600)
    env.state_md(mtime=NOW - 44 * 60)
    assert env.tick(capsys) == (0, [])


def test_a_recently_changed_run_file_keeps_a_run_from_going_stale(env, capsys, fake_clock):
    run = env.add_live(started_at=NOW - 3 * 3600)
    env.state_md(mtime=NOW - 90 * 60)
    err = supervisor.run_file(run, ".err")
    err.parent.mkdir(parents=True, exist_ok=True)
    err.write_text("progress")
    os.utime(err, (NOW - 5 * 60, NOW - 5 * 60))
    assert env.tick(capsys) == (0, [])


def test_a_run_just_started_is_not_stale_even_without_files(env, capsys, fake_clock):
    env.add_live(started_at=NOW - 60)
    assert env.tick(capsys) == (0, [])


def test_a_second_stall_after_new_activity_gives_a_second_stale(env, capsys, fake_clock):
    env.add_live(started_at=NOW - 3 * 3600)
    env.state_md(mtime=NOW - 50 * 60)
    assert env.tick(capsys)[1] == ["STALE alpha-1"]
    env.state_md(mtime=NOW - 46 * 60)  # work happened, then stopped again
    assert env.tick(capsys)[1] == ["STALE alpha-1"]
    assert env.tick(capsys) == (0, [])


# --- persistence ----------------------------------------------------------------------------------------------

def test_a_restarted_watcher_is_silent_about_old_events(env, capsys, fake_clock):
    import importlib

    env.add(status="running")
    env.result("error_max_turns")  # dead, not resumable: BLOCKED
    env.state_md("QUESTIONS.md: which database?")
    first = env.tick(capsys)[1]
    assert sorted(line.split()[0] for line in first) == ["BLOCKED", "QUESTION"]
    importlib.reload(supervisor_watch)  # a new process starts with a fresh module and only the disk
    assert env.tick(capsys) == (0, [])
    env.add(n=2, status="done", attempts=2)
    assert env.tick(capsys)[1] == ["DONE alpha"]
    importlib.reload(supervisor_watch)
    assert env.tick(capsys) == (0, [])


def test_the_dedupe_lives_in_the_state_dir_and_clearing_it_repeats_the_event(env, capsys, fake_clock):
    env.add_live()
    env.state_md("QUESTIONS.md: which database?")
    assert env.tick(capsys)[1] == ["QUESTION alpha QUESTIONS.md: which database?"]
    assert env.tick(capsys)[1] == []
    files = sorted(p.name for p in (env.root / "state").glob("watch*"))
    assert files and any(name.endswith(".json") for name in files)
    for path in (env.root / "state").glob("watch*.json"):
        path.unlink()
    assert env.tick(capsys)[1] == ["QUESTION alpha QUESTIONS.md: which database?"]


def test_the_emitted_keys_are_saved_before_the_line_is_printed(env, capsys, fake_clock, monkeypatch):
    env.add_live()
    env.state_md("QUESTIONS.md: which database?")
    seen = {}
    real_print = print

    def spy(*args, **kwargs):
        seen["state"] = sorted((env.root / "state").glob("watch*.json"))
        real_print(*args, **kwargs)

    monkeypatch.setattr(supervisor_watch, "print", spy, raising=False)
    env.tick(capsys)
    assert seen["state"], "the key must be on disk when the line goes out"


def test_one_watcher_state_per_name(env, capsys, fake_clock):
    env.add_live(name="alpha")
    env.add_live(name="beta", workspace=str(env.tmp / "ws2"))
    (env.tmp / "ws2").mkdir()
    env.state_md("QUESTIONS.md: which database?")
    assert env.tick(capsys, "alpha")[1] == ["QUESTION alpha QUESTIONS.md: which database?"]
    assert env.tick(capsys, "beta") == (0, [])


# --- loop mode ------------------------------------------------------------------------------------------------

def test_the_loop_ticks_every_interval_and_leaves_on_an_interrupt(env, capsys, fake_clock, monkeypatch):
    env.add_live()
    env.state_md("QUESTIONS.md: which database?")
    waits = []

    def stop_after_three(seconds):
        waits.append(seconds)
        if len(waits) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(supervisor_watch, "sleep", stop_after_three)
    capsys.readouterr()
    code = cli.main(["--config", str(env.cfg_file), "super", "watch", "alpha", "--interval", "7"])
    assert code == 0
    assert waits == [7.0, 7.0, 7.0]
    assert capsys.readouterr().out.splitlines() == ["QUESTION alpha QUESTIONS.md: which database?"]


@pytest.mark.parametrize("error", [RuntimeError("boom"), statefile.StateCorrupt("boom")])
def test_a_tick_that_keeps_failing_in_the_loop_is_pushed_once(env, capsys, fake_clock, monkeypatch, error):
    env.add_live()
    real, ticks = supervisor_watch.tick, []

    def failing_after_the_first(*args):
        ticks.append(1)
        if len(ticks) > 1:
            raise error
        return real(*args)

    def stop_after_three(seconds):
        if len(ticks) == 4:
            raise KeyboardInterrupt

    monkeypatch.setattr(supervisor_watch, "tick", failing_after_the_first)
    monkeypatch.setattr(supervisor_watch, "sleep", stop_after_three)
    capsys.readouterr()
    assert cli.main(["--config", str(env.cfg_file), "super", "watch", "alpha", "--interval", "7"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1 and lines[0].startswith("BLOCKED alpha watcher error: ") and "boom" in lines[0], lines


def test_the_watcher_flushes_each_line_so_a_pipe_reader_sees_it_at_once(env):
    env.add_live()
    env.state_md("QUESTIONS.md: which database?")
    penv = dict(os.environ, PYTHONPATH=str(TOOLKIT), ORCHKIT_TEST_CLOCK="1", PYTHONUNBUFFERED="")
    penv.pop("PYTHONUNBUFFERED")
    proc = subprocess.Popen(
        [sys.executable, "-m", "orchkit", "--config", str(env.cfg_file), "super", "watch", "alpha",
         "--interval", "60"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=penv, cwd=env.root,
    )
    try:
        ready, _, _ = select.select([proc.stdout], [], [], 20)
        assert ready, "no line within 20s: the watcher did not flush"
        assert proc.stdout.readline().decode() == "QUESTION alpha QUESTIONS.md: which database?\n"
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        proc.stdout.close()
        proc.stderr.close()


# --- supervise ------------------------------------------------------------------------------------------------

def supervise(env, capsys, *args):
    capsys.readouterr()
    code = cli.main(["--config", str(env.cfg_file), "super", "supervise", *args])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_supervise_starts_one_detached_tmux_session_running_claude_with_the_prompt(env, capsys):
    env.add()
    env.with_tmux()
    code, out, err = supervise(env, capsys, "alpha")
    assert code == 0, err
    calls = env.tmux_calls()
    assert calls[0] == ["has-session", "-t", "=alpha-watch"]
    start = calls[1]
    assert start[:5] == ["new-session", "-d", "-s", "alpha-watch", "-c"]
    assert Path(start[5]).resolve() == env.root.resolve()
    claude = start[start.index("claude"):]
    assert claude[:7] == ["claude", "--remote-control=alpha-watch", "--model", "sonnet", "--effort", "low", "--"]
    prompt = claude[7]
    assert len(claude) == 8 and len(calls) == 2
    assert "orchkit super watch alpha" in prompt
    assert "Monitor" in prompt and "PushNotification" in prompt
    assert "200" in prompt and "{" not in prompt
    assert "alpha-watch" in out


def test_supervise_never_passes_the_remote_control_flag_with_a_space(env, capsys):
    env.add()
    env.with_tmux()
    supervise(env, capsys, "alpha")
    argv = env.tmux_calls()[1]
    assert "--remote-control" not in argv


def test_supervise_refuses_when_tmux_is_missing(env, capsys):
    env.add()
    (env.bin / "tmux").unlink()
    code, out, err = supervise(env, capsys, "alpha")
    assert code == 2 and out == ""
    assert "tmux" in err and "not found" in err
    assert env.tmux_calls() == []


def test_supervise_refuses_when_claude_is_missing(env, capsys):
    env.add()
    env.with_tmux()
    (env.bin / "claude").unlink()
    code, out, err = supervise(env, capsys, "alpha")
    assert code == 2 and out == ""
    assert "claude" in err and "not found" in err
    assert env.tmux_calls() == []


def test_supervise_refuses_when_the_session_exists(env, capsys):
    env.add()
    env.with_tmux()
    env.tmux_sessions.write_text("alpha-watch\n")
    code, out, err = supervise(env, capsys, "alpha")
    assert code == 1 and out == ""
    assert "alpha-watch" in err and "already" in err
    assert [c[0] for c in env.tmux_calls()] == ["has-session"]


def test_supervise_reports_a_tmux_failure(env, capsys, monkeypatch):
    env.add()
    env.with_tmux()
    monkeypatch.setenv("FAKE_TMUX_RC", "1")
    code, out, err = supervise(env, capsys, "alpha")
    assert code == 2 and "tmux" in err


@pytest.mark.parametrize("args", [[], ["alpha", "beta"], ["bad name"], ["-x"]])
def test_supervise_needs_exactly_one_plain_name(env, capsys, args):
    env.with_tmux()
    code, out, err = supervise(env, capsys, *args)
    assert code == 64
    assert env.tmux_calls() == []


def test_supervise_refuses_an_unknown_run_name_before_any_tmux_call(env, capsys):
    env.with_tmux()
    env.add(name="alpha")
    code, out, err = supervise(env, capsys, "alhpa")
    assert code == 64 and out == ""
    assert "alhpa" in err and "orchkit super status" in err
    assert "no run named" in err.strip().splitlines()[-1]
    assert env.tmux_calls() == []


def test_the_supervision_prompt_template_says_what_the_seat_may_do():
    text = PROMPT_TEMPLATE.read_text()
    assert "orchkit super watch {name}" in text
    for must in ("Monitor", "PushNotification", "200 characters", "never edit", "orchkit super resume",
                 "orchkit super stop", "only when the operator"):
        assert must.lower() in text.lower(), must
    assert len(text) < 1500
