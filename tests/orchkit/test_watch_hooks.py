"""The watcher hooks, run as the registered command from payloads Claude Code 2.1.357 sent.

fixtures/hook_payloads.json was recorded from one headless Haiku run, with ids and paths replaced; a test overrides
only what it needs. No AskUserQuestion call was recorded (`claude -p` has no such tool)."""
import json
import os
import subprocess
from pathlib import Path

import pytest

from orchkit import jobs

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "supespec"


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                   capture_output=True)


@pytest.fixture
def repo(clean_env):
    git(clean_env, "init", "-q")
    git(clean_env, "commit", "-q", "--allow-empty", "-m", "start")
    jobs.register("alpha", "s1", clean_env)
    return clean_env


def command_for(event):
    groups = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"][event]
    (hook,) = [h for g in groups for h in g["hooks"] if "orchkit-watch" in h["command"]]
    return hook["command"]


RECORDED = json.loads((Path(__file__).parent / "fixtures" / "hook_payloads.json").read_text())


def hook(cwd, event, session="s1", recorded=None, **fields):
    base = RECORDED[recorded] if recorded else RECORDED.get(f"{event}:{fields.get('tool_name')}", RECORDED.get(event))
    payload = {**base, "session_id": session, "cwd": str(cwd), **fields}
    done = subprocess.run(["sh", "-c", command_for(event)], input=json.dumps(payload), capture_output=True,
                          text=True, timeout=60, env={**os.environ, "CLAUDE_PLUGIN_ROOT": str(PLUGIN)})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)["hookSpecificOutput"] if done.stdout else {}


def spend(dollars, session="s1", field="cost_usd"):
    meter = Path(os.environ["HOME"]) / ".local" / "state" / "claude-meter"
    meter.mkdir(parents=True, exist_ok=True)
    (meter / f"{session}.json").write_text(json.dumps({field: dollars}))


def batch(repo, session="s1", **fields):
    recorded = "PostToolBatch:subagent" if "agent_id" in fields else None
    return hook(repo, "PostToolBatch", session, recorded, **fields).get("additionalContext", "")


def agent_call(repo, session="s1"):
    return hook(repo, "PreToolUse", session, tool_name="Agent", tool_input={"prompt": "x"})


def bash(repo, event, command, **fields):
    return hook(repo, event, tool_name="Bash", tool_input={"command": command}, **fields)


def test_steady_commits_past_150_dollars_give_no_note_and_no_park(repo):
    for step in range(1, 17):
        spend(step * 10)
        assert batch(repo) == ""
        git(repo, "commit", "-q", "--allow-empty", "-m", f"step {step}")
        bash(repo, "PostToolUse", "git commit -m step", tool_response={})
        assert batch(repo) == ""
    record = jobs.refresh("alpha")
    assert record["cost_usd"] == 160 and record["parked"] is None and record["progress"] >= 16
    assert agent_call(repo) == {}


def test_no_progress_notes_at_15_and_parks_that_job_at_30(repo):
    jobs.register("beta", "other", repo)
    spend(14)
    assert batch(repo) == ""
    spend(15)
    assert "$15" in batch(repo)
    spend(29)
    assert batch(repo) == ""
    assert agent_call(repo) == {}
    spend(30)
    assert "parked" in batch(repo)
    assert batch(repo) == ""  # said once
    assert agent_call(repo)["permissionDecision"] == "deny"
    assert agent_call(repo, "other") == {} and jobs.refresh("beta")["parked"] is None
    page = (repo / "progress.md").read_text()
    assert page.count("Job alpha is parked") == 1 and "Pick: " in page
    jobs.unpark("alpha")
    assert agent_call(repo) == {}


def test_note_waits_while_a_subagent_or_a_test_run_is_going(repo):
    spend(20)
    hook(repo, "PostToolUse", recorded="PostToolUse:background")  # `make test`
    assert batch(repo) == ""  # the test run alone
    hook(repo, "SubagentStart")
    hook(repo, "Stop", recorded="Stop:test-and-subagent")
    assert batch(repo) == ""
    hook(repo, "Stop", recorded="Stop:subagent")
    assert batch(repo) == ""  # the subagent alone
    assert batch(repo, agent_id=RECORDED["SubagentStart"]["agent_id"]) == ""
    hook(repo, "SubagentStop")
    hook(repo, "Stop")
    assert "$20" in batch(repo)


def test_a_closed_item_is_progress(repo):
    spend(14)
    batch(repo)
    (repo / "progress.md").write_text("| item | proof | done |\n")
    spend(16)
    assert batch(repo) == ""


def test_cost_adds_up_over_restarts_and_a_bad_reading_stops_nothing(repo):
    assert jobs.refresh("alpha")["cost_usd"] is None
    assert batch(repo) == ""
    spend(10)
    jobs.register("alpha", "s2", repo)
    spend(8, "s2", field="total_cost_usd")
    assert jobs.refresh("alpha")["cost_usd"] == 18
    spend(2, "s2")  # the reading started over under the same id
    assert jobs.refresh("alpha")["cost_usd"] == 20
    meter = Path(os.environ["HOME"]) / ".local" / "state" / "claude-meter"
    for broken in ("not json", "[1]", '{"cost_usd": "7"}', '{"cost_usd": -1}', '{"cost_usd": NaN}'):
        (meter / "s2.json").write_text(broken)
        assert jobs.refresh("alpha")["cost_usd"] == 20
    (meter / "s2.json").unlink()
    assert jobs.refresh("alpha")["cost_usd"] == 20


def test_fourth_identical_failure_is_refused_until_an_edit(repo):
    def fail(command="make x", **fields):
        assert bash(repo, "PreToolUse", command, **fields) == {}
        bash(repo, "PostToolUseFailure", command, error="Exit code 2", is_interrupt=False, **fields)

    def refused(command="make x", **fields):
        return bash(repo, "PreToolUse", command, **fields).get("permissionDecision") == "deny"

    for _ in range(3):
        fail()
    assert refused() and refused()
    assert not refused("make y") and not refused(agent_id="a1")
    hook(repo, "PostToolUse", tool_name="Edit", tool_input={"file_path": "f"}, tool_response={})
    assert not refused()
    for _ in range(3):
        fail()
    assert refused()
    (repo / "made-by-sed").write_text("x")  # an edit through Bash fires no Edit hook
    assert not refused()


def test_questions_do_not_stop_the_run_and_land_on_the_page(repo):
    out = hook(repo, "PreToolUse", tool_name="AskUserQuestion", tool_input={"questions": []})
    assert out["permissionDecision"] == "deny" and "progress.md" in out["permissionDecisionReason"]
    rules = hook(repo, "SessionStart", source="startup")["additionalContext"]
    assert "one item at a time" in rules
    # Operator ruling 2026-12-22: a merge or a deploy of gated work is done, not asked.
    assert "merge or a deploy of the work after its gates pass is never asked" in rules
    assert "A deletion, spending or an access change waits" in rules
    assert "plain git push of the work's branch and its pull request" in rules
    # Operator request 2026-12-22: no asking whether to go on; a run ends validated or at a real blocker.
    for said in ("Never stop to ask whether to go on", "validated.md", "Command:", "Output:",
                 "Status: NEEDS_CONTEXT or BLOCKED", "denied permission"):
        assert said in rules, said
    (repo / "progress.md").write_text("## Waiting on you\n\n| Question | Plan | Blocks |\n|---|---|---|\n\nafter\n")
    jobs.ask(repo, "Delete a|b?", "no", "p", "the delete", reason="approval", tried="a|b")
    assert "|---|---|---|\n| Delete a\\|b? Pick: no Reason: approval. Tried: a\\|b | p | the delete |\n\nafter" in (repo / "progress.md").read_text()


PAGE = """# Progress

## Sequence to 100%

| ID | Plan | Needs | Touches | State | Tasks | Proof |
|---|---|---|---|---|---|---|
| R1 | [Restore](plans/restore.md) | - | - | open | 0/2 | - |
"""
PLAN = """---
type: plan
date: 2026-12-20
item: R1
status: open
---
# Restore

## Tasks

| ID | Task | Done when | Needs | State | Proof |
|---|---|---|---|---|---|
| R1.1 | first | it passes | - | open | |
| R1.2 | second | it passes | - | open | |

### Task 1: first

Do it.

### Task 2: second

Do it too.
"""


@pytest.fixture
def split(clean_env):
    git(clean_env, "init", "-q", "-b", "main")
    (clean_env / "plans").mkdir()
    (clean_env / "progress.md").write_text(PAGE)
    (clean_env / "plans" / "restore.md").write_text(PLAN)
    git(clean_env, "add", "progress.md", "plans/restore.md")
    git(clean_env, "commit", "-q", "-m", "start")
    jobs.register("alpha", "s1", clean_env)
    return clean_env


def claim(repo, plan="R1"):
    done = subprocess.run([str(PLUGIN / "bin" / "orchkit"), "progress", "doing", plan], cwd=repo, capture_output=True,
                          text=True, timeout=60,
                          env={**os.environ, "CLAUDE_PID": str(os.getpid()), "CLAUDE_CODE_SESSION_ID": "s1"})
    assert done.returncode == 0, done.stderr


def test_split_page_a_ticked_task_resets_the_no_progress_count(split):
    spend(14)
    assert batch(split) == ""
    plan = split / "plans" / "restore.md"
    plan.write_text(plan.read_text().replace("| - | open | |", "| - | done 2026-12-23 | ok |", 1))
    spend(16)
    assert batch(split) == ""
    spend(30)
    assert batch(split) == ""  # counted from the tick at 16
    spend(31)
    assert "$15" in batch(split)


def test_split_page_a_question_with_a_claim_marks_the_task_waiting(split):
    claim(split)
    spend(15)
    batch(split)
    spend(30)
    assert "parked" in batch(split)
    plan = (split / "plans" / "restore.md").read_text()
    assert "| R1.1 | first | it passes | - | waiting you | |" in plan
    assert "Waiting on you: Job alpha is parked" in plan and "Pick: " in plan and " Reason: approval. Tried: " in plan
    assert (split / "progress.md").read_text() == PAGE and not (split / "QUESTIONS.md").exists()


def test_split_page_a_question_without_a_claim_goes_to_questions_md(split, tmp_path):
    jobs.ask(split, "Start it again?", "no", "alpha", "this job only", reason="approval", tried="a resume")
    workspace = tmp_path / "ws"
    workspace.mkdir()
    jobs.ask(split, "Twice?", "yes", "alpha", "this job only", workspace=workspace, reason="approval", tried="two")
    assert "Start it again? Pick: no Reason: approval. Tried: a resume (plan: alpha;" in (split / "QUESTIONS.md").read_text()
    assert "Twice? Pick: yes" in (workspace / "QUESTIONS.md").read_text()
    assert (split / "progress.md").read_text() == PAGE
    assert (split / "plans" / "restore.md").read_text() == PLAN


def test_split_page_messages_name_the_verbs_not_the_page(split):
    out = hook(split, "PreToolUse", tool_name="AskUserQuestion", tool_input={"questions": []})
    assert "orchkit progress wait" in out["permissionDecisionReason"]
    rules = hook(split, "SessionStart", source="startup")["additionalContext"]
    assert "progress.md" not in rules and "orchkit progress next" in rules
    spend(15)
    batch(split)
    spend(30)
    parked = batch(split)
    assert "progress.md" not in parked and "QUESTIONS.md" in parked


def test_a_session_with_no_job_is_left_alone_and_broken_state_fails_open(repo):
    spend(100, "loose")
    for event in ("PreToolUse", "PostToolBatch", "SessionStart"):
        assert hook(repo, event, "loose", tool_name="AskUserQuestion", tool_input={}) == {}
    jobs.job_path("alpha").write_text("{broken")
    assert agent_call(repo) == {}
    jobs.job_path("alpha").write_text('{"sessions": {"s1": {}}}')
    assert agent_call(repo) == {}
