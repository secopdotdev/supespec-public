#!/usr/bin/env python3
"""orchkit watcher hook, one script for every event it is registered on. Records live in orchkit/jobs.py.

Acts only on a session id that a job lists; every other session gets no output. Any error exits 0 silently.
"""
import hashlib
import json
import sys
from pathlib import Path

SPAWNERS = ("Agent", "Task", "Workflow")
EDITORS = ("Edit", "Write", "NotebookEdit")
OVER = ("completed", "failed", "killed", "stopped")


def say(event, **fields):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, **fields}}))


def deny(reason):
    say("PreToolUse", permissionDecision="deny", permissionDecisionReason=reason)


def handle(rec, data):
    event, tool = data.get("hook_event_name"), data.get("tool_name")
    given = data.get("tool_input") or {}
    command = str(given.get("command", ""))
    agent = data.get("agent_id")
    where = data.get("cwd") or rec["dir"]

    def now():
        return jobs.fingerprint(where, *rec["heads"], *jobs.named_dirs(command, where))

    key = hashlib.sha256(f"{data['session_id']}\0{agent}\0{command}".encode()).hexdigest()

    if event == "SessionStart":
        if data.get("source") in ("startup", "resume"):
            rec.update(agents=[], testing=False)
        say(event, additionalContext=jobs.rules(rec["dir"]))
    elif event == "PreToolUse":
        if tool in SPAWNERS and rec["parked"]:
            deny("orchkit: this job is parked, so no new subagents. Let the running ones finish, commit, write the "
                 "handoff and stop.")
        elif tool == "AskUserQuestion":
            deny("orchkit: a question must not stop a watched run. " + jobs.rules(rec["dir"]))
        elif tool == "Bash":
            count, seen = rec["failures"].get(key, (0, ""))
            if count and seen != now():  # changed since the last failure, so the next one is the first
                del rec["failures"][key]
                count = 0
            if count >= limits.load()["same_failure_limit"] - 1:
                deny(f"orchkit: this command has failed {count} times with no edit in between. Change the code or "
                     "the command before running it again.")
            elif str(where) not in rec["heads"]:
                jobs._see_progress(rec, where)  # baseline before a commit made here
    elif event == "PostToolUseFailure":
        if tool == "Bash" and not data.get("is_interrupt"):
            # The state after the command ran, so what it wrote itself does not count as a change.
            rec["failures"][key] = [rec["failures"].get(key, (0, ""))[0] + 1, now()]
    elif event == "PostToolUse":
        if tool in EDITORS:
            rec["failures"] = {}
        elif tool == "Bash":
            rec["failures"].pop(key, None)
            response = data.get("tool_response")
            if isinstance(response, dict) and (response.get("bashEditDiff") or {}).get("changedFiles"):
                rec["failures"] = {}
            if given.get("run_in_background") and jobs.TEST_RE.search(command):
                rec["testing"] = True
            elif jobs.COMMIT_RE.search(command):
                jobs._see_cost(rec)
                jobs.progressed(rec)
    elif event == "SubagentStart":
        rec["agents"] = sorted({*rec["agents"], agent})
    elif event == "SubagentStop":
        rec["agents"] = [a for a in rec["agents"] if a != agent]
    elif event == "Stop" and isinstance(data.get("background_tasks"), list):
        running = [t for t in data["background_tasks"] if t.get("status") not in OVER]
        if not any("agent" in str(t.get("type")) for t in running):
            rec["agents"] = []
        rec["testing"] = any(jobs.TEST_RE.search(str(t.get("command", ""))) for t in running)
    elif event == "PostToolBatch" and not agent:
        message = jobs.checkpoint(rec, where)
        if message:
            say(event, additionalContext=message)


def main():
    global jobs, limits
    # Imported here, so a python too old for orchkit stays silent like every other error.
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from orchkit import jobs, limits
    data = json.load(sys.stdin)
    job = jobs.find(data["session_id"])
    if job is not None:
        jobs.update(job, lambda rec: handle(rec, data))


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        pass
    sys.exit(0)
