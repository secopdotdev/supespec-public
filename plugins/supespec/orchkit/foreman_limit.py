"""The foreman at a usage limit: mark the limited runs, probe for the reset, then continue the same sessions.

A limited run is recorded `status = "limited"` with `usage_limit`, and a retry time far ahead, so no tick or
`super resume` starts it early. While one is limited the foreman starts and resumes nothing. After a reset a live
session gets one line typed into its empty prompt (a menu is closed with Escape, never confirmed; a prompt that holds
text gets nothing) and a dead one is resumed. Only runs the foreman started are touched. A probe answered on paid extra usage is not a reset.
"""
import contextlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime

from orchkit import foreman_claims, paths, statefile, supervisor, supervisor_status

PROBE_EVERY_S = 900
PROBE_TIMEOUT_S = 120
PROBE_MODEL = "sonnet"
# Statuses a run that hit the limit can be found in; `limited` is added for one already marked.
HIT = ("running", "crashed", "failed", "incomplete")
RESUME_LINE = ("The usage limit has reset. First check what your background work and any deploy did while you were "
               "stopped (their logs, STATE.md, git status). Then carry on from there; don't start over.")


def limit_hit(run: dict) -> bool | None:
    """Whether the session's last assistant entry is a usage-limit error newer than the last resume; None when no
    transcript shows one."""
    session = str(run.get("session_id"))
    if not supervisor.NAME_RE.fullmatch(session):
        return None
    for path in (paths.home() / ".claude" / "projects").glob(f"*/{session}.jsonl"):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            try:
                entry = json.loads(line)
                if entry.get("type") != "assistant" or entry.get("isSidechain"):
                    continue
                if entry.get("apiError") != "usage_limit_reached":
                    return False
                stamp = datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00")).timestamp()
            except (ValueError, AttributeError, KeyError, TypeError):
                continue
            return stamp > (run.get("limit_resumed") or 0)
    return None


def _mark(cfg, run: dict, **fields) -> None:
    supervisor.update_run(cfg, run["name"], **fields)
    run.update(fields)


def _held_back(cfg, run: dict) -> None:
    _mark(cfg, run, status="limited", usage_limit=True,
          next_attempt_at=paths.now() + supervisor_status.RESET_CAP_S)


def limited(cfg) -> list[dict]:
    """This project's foreman runs that are waiting at the limit, marked in its registry."""
    found = []
    for run in supervisor_status._newest_per_name(supervisor.load_runs(cfg)):
        marked = run.get("status") == "limited" and run.get("usage_limit")
        if not any(run.get(key) for key in ("plans", "lands", "triage", "filling")) or run.get("landed") or not (marked or run.get("status") in HIT):
            continue
        hit = limit_hit(run)
        if marked and hit is False:  # the user, or the session itself, went on
            _mark(cfg, run, status="running", usage_limit=False, next_attempt_at=None)
            continue
        if not marked:
            if not hit:
                continue
            _held_back(cfg, run)
        found.append(run)
    return found


def probe(claude_bin: str) -> bool:
    """One tiny call with no settings and no tools. Only a normal answer that used no paid extra usage counts."""
    env = {k: v for k, v in os.environ.items() if k not in supervisor.STRIPPED_ENV}
    argv = [claude_bin, "-p", "Reply with OK.", "--model", PROBE_MODEL, "--output-format", "stream-json", "--verbose",
            "--no-session-persistence", "--setting-sources", "", "--strict-mcp-config", "--tools", ""]
    try:
        reply = subprocess.run(argv, capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL,
                               timeout=PROBE_TIMEOUT_S, env=env, cwd=paths.home())
        events = [json.loads(line) for line in reply.stdout.splitlines() if line.startswith("{")]
        if reply.returncode != 0 or any((e.get("rate_limit_info") or {}).get("isUsingOverage") for e in events):
            return False
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return False
    return any(e.get("type") == "result" and e.get("is_error") is False for e in events)


def _holds_text(tail: list) -> bool | None:
    """Whether the last prompt shown holds any text, a suggestion included; None when no prompt is shown."""
    marks = [i for i, line in enumerate(tail) if line.startswith("\u276f")]
    if not marks:
        return None
    first, rest = tail[marks[-1]][1:], tail[marks[-1] + 1:]
    end = next((i for i, line in enumerate(rest) if line.startswith(("\u2500", "-"))), 0)  # the box's lower rule
    return any(line.strip() for line in (first, *rest[:end]))


def type_line(pane) -> bool | None:
    """Type the resume line into an idle, empty prompt only. A menu is closed, never confirmed. None when text is in
    the prompt: nothing is typed."""
    if not isinstance(pane, str) or not re.fullmatch(r"%\d+", pane):
        return False
    try:
        shown = supervisor._tmux("capture-pane", "-p", "-t", pane)
        tail = "\n".join(shown.stdout.decode(errors="replace").rstrip().splitlines()[-15:])
        if shown.returncode != 0 or "esc to interrupt" in tail:
            return False
        if re.search(r"❯\s*\d+\.|Esc to cancel", tail, re.I):
            supervisor._tmux("send-keys", "-t", pane, "Escape")
            return False
        held = _holds_text(tail.splitlines())
        if held is not False:
            return None if held else False
        if supervisor._tmux("send-keys", "-t", pane, "-l", RESUME_LINE).returncode != 0:
            return False
        return supervisor._tmux("send-keys", "-t", pane, "Enter").returncode == 0
    except OSError:
        return False


def _resume(cfg, run: dict) -> bool:
    """`super resume` of a dead session: the same session id, not counted as a crash."""
    before = run.get("limit_resumed")
    _mark(cfg, run, status="limited", usage_limit=False, next_attempt_at=0, limit_resumed=paths.now())
    try:
        with contextlib.redirect_stdout(sys.stderr):
            supervisor_status._resume([run["name"]], cfg, supervisor_status._Budget(160))
    except supervisor_status._Usage as exc:
        print(f"orchkit: foreman: {exc}", file=sys.stderr)
    after = supervisor_status._newest(supervisor.load_runs(cfg), run["name"])
    if after.get("n") != run.get("n"):
        return after.get("status") not in ("held", "queued")  # refused for good, or for now: nothing started
    if after.get("status") == "limited":  # refused: it goes on waiting
        run["limit_resumed"] = before
        _mark(cfg, run, limit_resumed=before)
        _held_back(cfg, run)
    return False


def go_on(cfg, run: dict) -> bool:
    """Continue one run after the reset, in the project's working folder. True when text in its prompt is in the way."""
    if supervisor_status._alive(run):
        sent = type_line(run.get("pane"))
        if sent:
            _mark(cfg, run, status="running", usage_limit=False, next_attempt_at=None, limit_resumed=paths.now())
    else:
        sent = _resume(cfg, run)
    if sent:
        print(f"foreman: resumed {run['name']} after the usage limit", file=sys.stderr)
    return sent is None


def reset(marker, claude_bin: str) -> bool:
    """Whether the limit has reset. At most one probe per PROBE_EVERY_S, noted in `marker` before it is made. `ok` there
    is when the last probe that found it reset began: a limit met before then is over."""
    data = foreman_claims.load_state(marker)
    asked = paths.now()
    if asked - data.get("probed", 0) < PROBE_EVERY_S:
        return False
    statefile.save(marker, {**data, "probed": asked})
    if probe(claude_bin):
        statefile.save(marker, {"probed": asked, "ok": asked})
        return True
    print("orchkit: foreman: usage limit: still waiting", file=sys.stderr)
    return False
