"""The foreman at a usage limit: it stops, probes, and continues the same sessions (made-up transcripts, fake claude,
fake tmux)."""
import json
import os
import signal

import pytest
from test_foreman_end import edit, gone
from test_foreman_tick import FAKES, env  # noqa: F401  (`env` is a fixture)

from orchkit import foreman, foreman_limit, paths, statefile, supervisor_status

LIMIT = {"type": "assistant", "isSidechain": False, "timestamp": "2026-12-16T08:29:07.010Z",
         "apiError": "usage_limit_reached", "error": "rate_limit", "isApiErrorMessage": True}
NORMAL = {"type": "assistant", "isSidechain": False, "timestamp": "2026-12-16T09:00:00Z", "message": {}}
OK = '{"type":"rate_limit_event","rate_limit_info":{"isUsingOverage":false}}\n{"type":"result","is_error":false}\n'
IDLE = "done\n-----\n\u276f \n-----\n"
WORKING = "x\n\u276f \n  esc to interrupt\n"
MENU = " \u276f 1. Wait\n   2. Add funds\n Esc to cancel\n"


def transcript(run, *entries):
    path = paths.home() / ".claude" / "projects" / "p" / f"{run['session_id']}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(e) + "\n" for e in entries))


class Limited:
    """Project `a` has one running session that hit the limit; project `b` has a plan waiting to start."""

    def __init__(self, env, capsys, monkeypatch):
        self.env, self.capsys = env, capsys
        self.pane, self.answer_file, self.probes = env.tmp / "pane", env.tmp / "answer", env.tmp / "probes"
        claude = env.bin / "claude"
        claude.unlink()  # a probe (`-p`) is answered here; a session is the usual stub
        claude.write_text(f'#!/bin/sh\nif [ "$1" = "-p" ]; then\n  printf \'%s|\' "$@" >> {self.probes}\n'
                          f'  printf \'key=%s\\n\' "${{ANTHROPIC_API_KEY-unset}}" >> {self.probes}\n'
                          f'  exec cat {self.answer_file}\nfi\nexec {FAKES / "claude"} "$@"\n')
        claude.chmod(0o755)
        monkeypatch.setenv("FAKE_TMUX_PANE", str(self.pane))
        monkeypatch.setattr(supervisor_status, "RESUME_SETTLE_S", 0)
        self.pane.write_text(IDLE)
        self.answer("")
        self.a = env.project("a", [("R1", "open", "-")], priority=1)
        env.tick(capsys)
        [self.run] = env.runs(self.a)
        transcript(self.run, NORMAL, LIMIT)
        self.b = env.project("b", [("R2", "open", "-")], priority=2)

    def answer(self, text):
        self.answer_file.write_text(text)

    def tick(self, again=True):
        marker = foreman.lock_path().with_name("foreman-limit.json")
        if again and marker.exists():
            statefile.save(marker, {"probed": 0})  # as if 15 minutes passed
        return self.env.tick(self.capsys)

    def keys(self):
        log = (self.env.tmp / "tmux-log").read_text().split("\0\0")
        return [call.split("\0")[3:] for call in log if call.startswith("send-keys\0")]

    def probed(self):
        return self.probes.read_text().splitlines() if self.probes.exists() else []

    def record(self):
        return self.env.runs(self.a)[-1]


@pytest.fixture
def limited(env, capsys, monkeypatch):
    return Limited(env, capsys, monkeypatch)


def test_only_a_usage_limit_as_the_last_word_counts(env):
    run = {"session_id": "s1"}
    assert foreman_limit.limit_hit(run) is None  # no transcript: nothing known
    for entries, hit in (((NORMAL, LIMIT), True), ((LIMIT, NORMAL), False),
                         ((LIMIT, {**NORMAL, "isSidechain": True}), True),
                         (({**LIMIT, "apiError": None},), False)):  # a passing 429 is not the usage limit
        transcript(run, *entries)
        assert foreman_limit.limit_hit(run) is hit, entries
    transcript(run, LIMIT)
    assert foreman_limit.limit_hit({**run, "limit_resumed": 4_000_000_000}) is False  # older than the resume


def test_a_limited_run_blocks_a_start(limited):
    limited.tick()
    assert limited.env.runs(limited.b) == []
    assert limited.record()["status"] == "limited"
    assert limited.keys() == []


def test_a_probe_is_bare_and_made_at_most_every_900_seconds(limited, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-never")
    limited.tick()
    limited.tick(again=False)
    [probe] = limited.probed()
    assert probe.startswith("-p|Reply with OK.|--model|sonnet|")
    for part in ("|--setting-sources||", "|--tools||", "|--strict-mcp-config|", "|--no-session-persistence|"):
        assert part in probe, part
    assert probe.endswith("key=unset")


def test_a_reply_on_paid_extra_usage_is_not_a_reset(limited):
    limited.answer(OK.replace("false}}", "true}}"))
    limited.tick()
    assert len(limited.probed()) == 1
    assert limited.keys() == [] and limited.record()["status"] == "limited"
    assert limited.env.runs(limited.b) == []


def test_after_the_reset_the_same_session_gets_one_line_and_starting_goes_on(limited):
    limited.answer(OK)
    limited.tick()
    assert limited.keys() == [["-l", foreman_limit.RESUME_LINE], ["Enter"]]
    run = limited.record()
    assert (run["n"], run["status"], run["session_id"]) == (1, "running", limited.run["session_id"])
    limited.tick()
    assert len(limited.keys()) == 2
    assert [r["name"] for r in limited.env.runs(limited.b)] == ["b-R2"]


@pytest.mark.parametrize("screen,sent", [(MENU, [["Escape"]]), (WORKING, [])])
def test_a_menu_or_a_working_session_gets_no_text(limited, screen, sent):
    limited.pane.write_text(screen)
    limited.answer(OK)
    limited.tick()
    assert limited.keys() == sent
    assert limited.record()["status"] == "limited" and limited.env.runs(limited.b) == []


def test_a_dead_session_waits_for_the_reset_then_resumes(limited):
    os.killpg(limited.run["pid"], signal.SIGKILL)
    assert gone(limited.run["pid"])
    limited.tick()
    assert [r["n"] for r in limited.env.runs(limited.a)] == [1]  # the watch tick must not resume it early
    limited.answer(OK)
    limited.tick()
    run = limited.record()
    assert (run["n"], run["status"], run["resume"], run["session_id"], run["plans"]) == (
        2, "running", True, limited.run["session_id"], ["R1"])
    assert run["resumes_used"] == 0 and limited.keys() == []
    assert f"--resume {limited.run['session_id']}" in (limited.a / ".claude" / "worktrees" / "plan-R1" /
                                                       ".superpowers" / "sdd" / "R1" / "runs" / "a-R1-2.cmd").read_text()


def test_a_session_that_went_on_by_itself_is_no_longer_limited(limited):
    limited.tick()
    edit(limited.a, limit_resumed=0)
    transcript(limited.run, LIMIT, NORMAL)
    limited.tick()
    assert limited.record()["status"] == "running"
    assert [r["name"] for r in limited.env.runs(limited.b)] == ["b-R2"]
