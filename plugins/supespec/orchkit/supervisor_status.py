"""Supervisor status, resume and stop: read a run's result from its files, start it again, end it.

  orchkit super status --all      the same for every listed project, then the last foreman lines
  orchkit super status [--json]   one line per run name: `<name> <status> <age> <next>`, and a `gate` line when
                                  something is queued, paused or held by the plan limit
  orchkit super resume <name>     start a dead, resumable run again: its session resumed first, then one fresh
                                  start, then `held`; the fresh start goes first when the session is cold and
                                  costly to reload (see `_dear_reload`)
  orchkit super stop <name>       end a run's process group, only when its identity still matches;
                                  refused while the orchestrator has not finished, unless --force --reason

A run is a record in the registry (see `supervisor`). `status` shows the newest record of each
name. A record whose process has exited but whose status is still `running` is classified from the
run's `.json` result and saved; no other status is ever rewritten by `status`.

Statuses: queued, held, parked, running, done, incomplete, limited, stopped-budget, failed, crashed, broken, blocked, stopping, stopped.
`stopping` is recorded by `super stop` before it signals anything, so no watcher or `super resume` can treat the
dying process as a crash; it is never resumable and becomes `stopped` when the stop finishes (or, if the stop
command was lost, the first time `status` or a watcher tick sees the process gone).
The usage-limit and 429 result shapes have not been observed on this machine: they are matched
from the config's `usage_limit_patterns` and the documented `api_error_status` field.

Every wait is bounded by the `--budget-s` budget: registry locks are taken without blocking and
retried until half of the remaining budget has passed.
"""

import argparse
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

from orchkit import BROKEN, OK, REPORT, USAGE, config, finished, gate, jobs, limits, paths, roots, statefile, supervisor

RESUMABLE = ("limited", "crashed", "failed", "incomplete")
STOP_GRACE_S = 10
STOP_POLL_S = 0.5
KILL_WAIT_S = 2.0
STOP_RESERVE_S = 3.0  # budget kept back for recording the result
RESUME_SETTLE_S = 2.0  # how long a resumed process is watched for an immediate exit
SETTLE_POLL_S = 0.1
WAKE_TIMEOUT_S = 10  # for the reload price; it is asked while the registry lock is held
RESET_CAP_S = 8 * 86400  # a reset time further away than this is ignored
BACKGROUND_MARK = "running in the background"
FOREMAN_LINES = 20  # what `status --all` shows of foreman.log
REPORT_NAME = "orch-done.md"
VALIDATED_NAME = "validated.md"  # the workspace file that shows a run validated its live result
VALIDATED_COMMAND = re.compile(r"^Command:[ \t]*\S", re.MULTILINE)
VALIDATED_OUTPUT = re.compile(r"^Output:\s*\S", re.MULTILINE)
BLOCKER_LINE = re.compile(r"(Status:[ \t]*(BLOCKED|NEEDS_CONTEXT)|BLOCKED|WAITING ON)\b")

RESET_TEXT = re.compile(
    r"reset[s]?\s*(?:at|on)?\s*:?\s*(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d))",
    re.IGNORECASE,
)


class _Usage(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _Usage(message)


class _Budget:
    """The command's time budget, read from the supervisor's clock so one fake clock moves everything."""

    def __init__(self, total_s: float):
        self.total = float(total_s)
        self.start = supervisor.clock()

    def left(self) -> float:
        return self.total - (supervisor.clock() - self.start)

    def lock_wait(self) -> float:
        return max(self.left() * supervisor.LOCK_WAIT_FRACTION, 0.0)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _int(value, default: int) -> int:
    return value if _is_int(value) else default


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _alive(run: dict) -> bool:
    """True when the recorded pid is a live process that started at the recorded tick."""
    pid, ticks = run.get("pid"), run.get("start_ticks")
    if not _is_int(pid) or not _is_int(ticks) or pid <= 0:
        return False
    return paths.pid_alive(pid, ticks)


def _newest(records: list[dict], name: str) -> dict | None:
    mine = [r for r in records if r.get("name") == name]
    return max(mine, key=lambda r: _int(r.get("n"), 0)) if mine else None


def _file(run: dict, suffix: str) -> Path | None:
    try:
        return supervisor.run_file(run, suffix)
    except (KeyError, TypeError):
        return None


def read_regular(path: Path, limit: int = 4_000_000) -> str | None:
    """The text of a regular file, or None when it is missing, unreadable or not a regular file.

    The open never blocks, so a FIFO or device left at the path cannot hang the caller.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "rb", closefd=False) as handle:
            return handle.read(limit).decode("utf-8", errors="replace")
    except OSError:
        return None
    finally:
        os.close(fd)


def _read(run: dict, suffix: str) -> str | None:
    path = _file(run, suffix)
    if path is None:
        return None
    return read_regular(path)


def _result(run: dict) -> dict | None:
    """The run's result object, or None when the file is missing, not JSON, or not a result."""
    text = _read(run, ".json")
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if isinstance(data, dict) and ("subtype" in data or "is_error" in data):
        return data
    return None


def _texts(result: dict) -> list[str]:
    out = []
    if isinstance(result.get("result"), str):
        out.append(result["result"])
    errors = result.get("errors")
    if isinstance(errors, list):
        out += [e if isinstance(e, str) else json.dumps(e) for e in errors]
    elif isinstance(errors, str):
        out.append(errors)
    return out


def _bounded(pattern: str) -> re.Pattern:
    """The pattern as a case-insensitive whole-word match, so `429` is not found inside `14290`.

    A pattern ending in a letter also matches with a plural or past-tense ending (`rate limits`, `rate limited`).
    """
    suffix = r"(?:e?d|s)?" if pattern[-1].isalpha() else ""
    return re.compile(r"(?<!\w)" + re.escape(pattern) + suffix + r"(?!\w)", re.IGNORECASE)


def _is_limit(cfg, result: dict) -> bool:
    if str(result.get("api_error_status")) == "429":
        return True
    patterns = [_bounded(p) for p in cfg["supervisor"]["usage_limit_patterns"] if p]
    return any(p.search(text) for text in _texts(result) for p in patterns)


def _reset_time(result: dict, now: float) -> float | None:
    """A reset time named by the result (epoch seconds), when it is not further away than RESET_CAP_S."""
    candidates = []
    for key in ("resets_at", "resetsAt"):
        if _number(result.get(key)):
            candidates.append(float(result[key]))
    for text in _texts(result):
        for match in RESET_TEXT.finditer(text):
            try:
                candidates.append(datetime.fromisoformat(match.group(1)).timestamp())
            except ValueError:
                continue
    for when in candidates:
        if when <= now + RESET_CAP_S:
            return when
    return None


def _next_attempt(cfg, run: dict, result: dict, now: float) -> float:
    reset = _reset_time(result, now)
    if reset is not None:
        return reset
    backoff = cfg["supervisor"]["backoff_s"]
    if not backoff:
        return now
    index = min(max(_int(run.get("attempts"), 1) - 1, 0), len(backoff) - 1)
    return now + backoff[index]


def classify(cfg, run: dict) -> tuple[str, dict]:
    """The new status and extra fields for a record whose process has exited."""
    if run.get("status") == "stopping":  # the operator's stop: never a crash, never resumable
        return "stopped", {"stopped_at": paths.now()}
    if supervisor.parked(run):  # never resumed: it waits for the operator's answer
        return "parked", {}
    result = _result(run)
    if result is None:
        # an interactive run leaves no result file: its report says it finished
        if _read(run, ".json") is None and _finished(run)[0]:
            return ended_done(run)
        if BACKGROUND_MARK in (_read(run, ".err") or ""):
            return "broken", {"reason": "the CLI refused to resume: the session runs in the background"}
        if _read(run, ".json") is None and _reported(run)[0]:
            return "incomplete", {}  # it ended its turn before the job was validated
        return "crashed", {}
    if result.get("subtype") == "success" and result.get("is_error") is False:
        if not _finished(run)[0]:
            return "incomplete", {}
        blocker = _blocker(run)
        return ("blocked", {"reason": f"report: {blocker}"}) if blocker else ("done", {})
    if result.get("subtype") in ("error_max_turns", "error_max_budget_usd"):
        return "stopped-budget", {}
    if _is_limit(cfg, result):
        return "limited", {"next_attempt_at": _next_attempt(cfg, run, result, paths.now())}
    return "failed", {}


def ended_done(run: dict) -> tuple[str, dict]:
    """A run that ended its job: `blocked` when its report names a blocker, else `done`, or `held` when this was one
    session too many with no commit and no closed item."""
    blocker = _blocker(run)
    if blocker:
        return "blocked", {"reason": f"report: {blocker}"}
    idle = supervisor.idle_runs(run)
    if idle >= limits.load()["runs_without_progress"]:
        return "held", {"idle_runs": idle, "reason": f"{idle} runs in a row with no progress"}
    return "done", {"idle_runs": idle}


def ask_hold(run: dict) -> None:
    """Put a held job's question on its worktree's progress page; a page that cannot be written changes nothing."""
    # only what the record counts: a run may be held with no resume at all
    tried = (f"the supervisor's record for this job: resumes {_int(run.get('resumes_used'), 0)}, fresh starts "
             f"{_int(run.get('fresh_used'), 0)}, runs in a row with no progress {_int(run.get('idle_runs'), 0)}")
    try:
        jobs.ask(run["cwd"], f"Job {run['name']} is held: {run.get('reason')}. Spend more of the plan's budget to "
                             "start it again?",
                 "read its STATE.md first, then `orchkit super launch` with `--release`", run["name"], "this job only",
                 workspace=run.get("workspace"), reason="approval", tried=tried)
    except (OSError, ValueError, KeyError):
        pass


def _reported(run: dict) -> tuple[bool, str]:
    """Whether the run's orchestrator wrote a status line to orch-done.md during this cycle."""
    started = run.get("started_at")
    return finished.check("orchestrator", run.get("workspace"), started if _number(started) else None)


def _blocker(run: dict) -> str | None:
    """The report's first line when it says the run stopped at a blocker, a yes or a denial; else None."""
    workspace = Path(str(run.get("workspace", "")))
    text = read_regular(workspace / REPORT_NAME)
    if text is None:
        text = read_regular(workspace / finished.LEGACY_REPORT_NAME) or ""
    head = text.split("\n", 1)[0].strip()
    return head if BLOCKER_LINE.match(head) else None


def _validated(run: dict) -> bool:
    """Whether `validated.md` holds the command run on the live result and its output, written for this job (a
    resume or a fresh start keeps the job's start, so an earlier session's check counts)."""
    path = Path(str(run.get("workspace", ""))) / VALIDATED_NAME
    since = run.get("job_since", run.get("started_at"))
    text = read_regular(path)
    if text is None or not VALIDATED_COMMAND.search(text) or not VALIDATED_OUTPUT.search(text):
        return False
    try:
        return not _number(since) or path.stat().st_mtime >= since
    except OSError:
        return False


def _finished(run: dict) -> tuple[bool, str]:
    """Whether the run has nothing to continue: it reported a blocker, or it reported and shows validated."""
    ok, why = _reported(run)
    if not ok or _blocker(run):
        return ok, why
    if finished.HANDOFF_NOTE in why:
        return False, "the report is a handoff: the job goes on"
    if not _validated(run):
        return False, f"no validated record: {VALIDATED_NAME} needs Command: and Output:"
    return True, why


def _stamp(epoch) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def _age_s(run: dict) -> int | None:
    started = run.get("started_at")
    if not _number(started):
        return None
    return max(int(paths.now() - started), 0)


def _age_text(seconds: int | None) -> str:
    if seconds is None:
        return "?"
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


def _next_text(run: dict) -> str:
    status = run.get("status")
    if status == "done":
        return str(Path(str(run.get("workspace", ""))) / REPORT_NAME)
    if status == "limited" and _number(run.get("next_attempt_at")):
        return f"retry-after={_stamp(run['next_attempt_at'])}"
    if status in ("crashed", "failed", "incomplete"):
        return "resume"
    if status == "held":
        return f"held: {run.get('reason')}"
    return "-"


def _save_edits(cfg, budget: _Budget, edits: dict, only_status: str | None = None) -> int:
    """Apply {(name, n): fields} under the registry lock; raises LockTimeout when it stays held.

    With `only_status`, a record is changed only while it still has that status. Returns how many records changed.
    """
    changed = 0
    path = supervisor._registry(cfg)
    with supervisor._registry_lock(path, budget.lock_wait()):
        data = statefile.load(path)
        records = supervisor._records(data)
        for (name, n), fields in edits.items():
            for record in records:
                if record.get("name") == name and record.get("n") == n:
                    if only_status is None or record.get("status") == only_status:
                        record.update(fields)
                        changed += 1
                        if fields.get("status") == "held":
                            ask_hold(record)
        data["runs"] = records
        statefile.save(path, data)
    return changed


def _newest_per_name(records: list[dict]) -> list[dict]:
    names = sorted({r.get("name") for r in records if isinstance(r.get("name"), str)})
    return [_newest(records, name) for name in names]


def _parser(prog: str) -> argparse.ArgumentParser:
    return _Parser(prog=f"orchkit super {prog}", add_help=True)


def _notable(view: dict) -> bool:
    return bool(view["queued"] or view["paused"] or view["plan_hold_until"])


# --- status ------------------------------------------------------------------------------------------------

def _opened() -> list[dict]:
    """The sessions the gate counts from their records, for `super status`."""
    try:
        held = statefile.load(gate.state_file()).get("sessions", [])
    except statefile.StateCorrupt:
        held = []
    return gate.opened([s for s in held if paths.pid_alive(s["pid"], s["ticks"])])


def _print_opened() -> None:
    from orchkit import supervisor_watch  # it imports this module

    for record in _opened():
        kind = "phone" if record["phone"] else "terminal"
        print(supervisor_watch._plain(f"session {record['id'][:8]} {kind} {record['cwd']}"))


def _status_all(budget: _Budget) -> int:
    from orchkit import foreman, foreman_projects  # foreman imports this module
    try:
        projects = foreman_projects.load()
    except foreman_projects.ProjectsError as exc:
        print(f"orchkit: BROKEN super status: {exc}", file=sys.stderr)
        return BROKEN
    code, back = OK, os.getcwd()
    for project in projects:
        try:
            os.chdir(project.path)
            code = max(code, _status([], config.load(start=project.path), budget, f"{project.path.name} "))
        except (OSError, config.ConfigError) as exc:
            print(f"orchkit: BROKEN super status {project.path}: {exc}", file=sys.stderr)
            code = BROKEN
        finally:
            os.chdir(back)
    _print_opened()
    for line in (read_regular(foreman.log_path()) or "").splitlines()[-FOREMAN_LINES:]:
        print(line)
    return code


def _status(argv: list[str], cfg, budget: _Budget, label: str = "") -> int:
    parser = _parser("status")
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--json", action="store_true")
    which.add_argument("--all", action="store_true", help="every listed project and the last foreman lines")
    args = parser.parse_args(argv)
    if args.all:
        return _status_all(budget)
    try:
        newest = _newest_per_name(supervisor.load_runs(cfg))
    except statefile.StateCorrupt as exc:
        print(f"orchkit: BROKEN runs registry: {exc}", file=sys.stderr)
        return BROKEN
    edits = {"running": {}, "stopping": {}}  # by the status the record had when read
    for run in newest:
        was = run.get("status")
        if was in edits and not _alive(run):
            status, fields = classify(cfg, run)
            edits[was][(run["name"], run.get("n"))] = {"status": status, **fields}
            run.update(status=status, **fields)
    if edits["running"] or edits["stopping"]:
        try:
            for was, group in edits.items():
                if group:
                    _save_edits(cfg, budget, group, only_status=was)
        except supervisor.LockTimeout as exc:
            print(f"orchkit: warning: registry lock held, new statuses not saved: {exc}", file=sys.stderr)
        except (statefile.StateCorrupt, OSError) as exc:
            print(f"orchkit: BROKEN runs registry: {exc}", file=sys.stderr)
            return BROKEN
    view = gate.view()
    if args.json:
        out = {"runs": [{**run, "age_s": _age_s(run), "next": _next_text(run)} for run in newest]}
        if _notable(view):
            out["gate"] = view
        if not label and (records := _opened()):
            out["opened"] = records
        print(json.dumps(out, indent=1, sort_keys=True))
    else:
        for run in newest:
            print(f"{label}{run['name']} {run.get('status')} {_age_text(_age_s(run))} {_next_text(run)}")
        if not label:
            _print_opened()
        until = view["plan_hold_until"]
        if _notable(view):
            print(f"gate sessions={view['sessions']}/{view['max_sessions']} queued={view['queued']} "
                  f"paused={'yes' if view['paused'] else 'no'}" + (f" plan-hold-until={_stamp(until)}" if until else ""))
    return OK


# --- resume -------------------------------------------------------------------------------------------------

def _usable_handoff(run: dict) -> bool:
    """True when a fresh session can go on from files: the brief, and a STATE.md in the workspace that names a
    next step (the fresh start's prompt reads both). The `Next: none` that `state init` writes does not count."""
    brief, workspace = run.get("brief"), run.get("workspace")
    if not brief or not workspace or not (read_regular(Path(brief)) or "").strip():
        return False
    following = re.search(r"^Next:[ \t]*(\S.*?)[ \t]*$", read_regular(Path(workspace) / "STATE.md") or "", re.MULTILINE)
    return bool(following) and following.group(1) != "none"


def _reload_price(run: dict, timeout_s: float) -> float | None:
    """USD to reload the run's cold session, asked of `~/.claude/tools/wake_price.py`, which holds the one price
    table. None when it is warm, or there is no answer: no script, an error, a timeout or no price."""
    script = paths.home() / ".claude" / "tools" / "wake_price.py"
    if timeout_s <= 0 or not script.is_file():
        return None
    try:
        done = subprocess.run([sys.executable, str(script), str(run.get("session_id"))], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=timeout_s)
        answer = json.loads(done.stdout) if done.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if not isinstance(answer, dict) or "error" in answer or answer.get("state") != "cold":
        return None
    usd = answer.get("reload_usd")
    return usd if _number(usd) else None


def _dear_reload(run: dict, limit: dict, budget: _Budget) -> float | None:
    """The reload price when a crashed run should start fresh instead of resuming its session, else None.

    Only while a fresh start is left and the no-progress limit allows one, and only with a usable handoff, so
    that no work is lost.
    """
    if _int(run.get("fresh_used"), 0) >= limit["fresh_starts"]:
        return None
    if supervisor.idle_runs(run) >= limit["runs_without_progress"] or not _usable_handoff(run):
        return None
    usd = _reload_price(run, min(WAKE_TIMEOUT_S, budget.left() - STOP_RESERVE_S))
    return usd if usd is not None and usd >= limit["resume_reload_usd"] else None


def _reap(pid: int) -> None:
    try:
        os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        pass


def _settle(run: dict, budget: _Budget) -> bool:
    """Watch a fresh process for an immediate exit; True when it ended inside the window."""
    window = min(RESUME_SETTLE_S, max(budget.left() - STOP_RESERVE_S, 0.0))
    until = supervisor.clock() + window
    while True:
        _reap(run["pid"])
        if not _alive(run):
            return True
        if supervisor.clock() >= until:
            return False
        supervisor.sleep(SETTLE_POLL_S)


def _refuse(message: str, code: int = REPORT) -> int:
    print(f"orchkit: super resume refused: {message}", file=sys.stderr)
    return code


def _resume_prompt(cfg) -> tuple[Path | None, str]:
    value = cfg["supervisor"]["resume_prompt"]
    path = Path(value) if value else roots.package_root() / "templates" / "resume-prompt.md"
    try:
        with open(path, "rb") as handle:
            handle.read(1)
    except OSError as exc:
        return None, f"supervisor.resume_prompt {value!r} cannot be read: {exc}"
    return path, ""


def _resume(argv: list[str], cfg, budget: _Budget) -> int:
    parser = _parser("resume")
    parser.add_argument("name")
    args = parser.parse_args(argv)
    if not supervisor.NAME_RE.fullmatch(args.name):
        raise _Usage(f"name must be letters, digits, dot, dash or underscore, got {args.name!r}")

    code, message = supervisor._capacity(cfg, max(min(supervisor.CAPACITY_TIMEOUT_S, budget.left()), 0.1))
    if code:
        return _refuse(message, code)

    path = supervisor._registry(cfg)
    limit = limits.load()
    try:
        with supervisor._registry_lock(path, budget.lock_wait()):
            data = statefile.load(path)
            records = supervisor._records(data)
            run = _newest(records, args.name)
            if run is None:
                raise _Usage(f"no run named {args.name!r}")
            label = f"{run['name']}-{run.get('n')}"
            if _alive(run):
                state = "still running" if run.get("status") == "running" else f"process {run.get('pid')} still alive"
                return _refuse(f"{label} is {state}")
            if run.get("status") == "running":
                status, fields = classify(cfg, run)
                run.update(status=status, **fields)
                data["runs"] = records
                statefile.save(path, data)
            status = run.get("status")
            if status not in RESUMABLE:
                return _refuse(f"{label} has status {status}, which is not resumable")
            when = run.get("next_attempt_at")
            if status == "limited" and _number(when) and paths.now() < when:
                return _refuse(f"{label} is limited until {_stamp(when)}")
            if supervisor.parked(run):
                run["status"] = "parked"
                data["runs"] = records
                statefile.save(path, data)
                return _refuse(f"{label} is parked: answer its question {jobs.question_hint(run.get('cwd', ''))}, then launch it with --release")
            # The crash ladder: resume the session, then one fresh start, then hold the job.
            fresh, counts, dear = False, {}, None
            if status != "limited":  # a usage-limit wait is not a crash
                used = _int(run.get("resumes_used"), 0)
                if used < limit["resumes"]:
                    dear = _dear_reload(run, limit, budget)
                    if dear is None:
                        counts = {"resumes_used": used + 1}
                    else:
                        fresh = True
                        counts = {"fresh_used": _int(run.get("fresh_used"), 0) + 1,
                                  "idle_runs": supervisor.idle_runs(run), "reload_usd": dear}
                else:
                    idle = supervisor.idle_runs(run)
                    held = None
                    if idle >= limit["runs_without_progress"]:
                        held = f"{idle} runs in a row with no progress"
                    elif _int(run.get("fresh_used"), 0) >= limit["fresh_starts"]:
                        held = "crashed again after its resume and its fresh start"
                    if held:
                        run.update(status="held", reason=held, idle_runs=idle)
                        data["runs"] = records
                        statefile.save(path, data)
                        ask_hold(run)
                        return _refuse(f"{label} is held: {held}")
                    fresh = True
                    counts = {"fresh_used": _int(run.get("fresh_used"), 0) + 1, "idle_runs": idle}
            prompt, why = _resume_prompt(cfg)
            if prompt is None:
                return _refuse(why, BROKEN)
            if run.get("permission_mode") not in supervisor.PERMISSION_MODES:
                return _refuse(f"{label} records permission_mode {run.get('permission_mode')!r}", BROKEN)
            if shutil.which(str(run.get("claude_bin"))) is None:
                return _refuse(f"claude_bin {run.get('claude_bin')!r} not found", BROKEN)
            new = {k: v for k, v in run.items() if k not in ("next_attempt_at", "reason", "stopped_at", "reload_usd")}
            new.update(
                counts,
                n=max(_int(r.get("n"), 0) for r in records if r.get("name") == args.name) + 1,
                job=run.get("job") or supervisor.job_name(path, args.name),
                attempts=_int(run.get("attempts"), 1) + 1,
                started_at=paths.now(),
                resumed_from=run.get("n"),
                resume=not fresh,
            )
            if fresh:
                new.update(session_id=str(uuid.uuid4()), prompt=f"Read the brief at {new['brief']} and carry it out. "
                           f"An earlier session of this job ended early: read STATE.md in {new['workspace']} first.")
            else:
                new["prompt"] = f"Read {prompt.resolve()} and follow it."
            waiting = gate.admit(path, new)
            try:
                records.append(new)
                data["runs"] = records
                statefile.save(path, data)
            except BaseException:
                if not waiting:
                    supervisor._kill_group(new["pid"])
                raise
    except supervisor.LockTimeout as exc:
        print(f"orchkit: BROKEN super resume: registry lock held, nothing started: {exc}", file=sys.stderr)
        return BROKEN
    except statefile.StateCorrupt as exc:
        print(f"orchkit: BROKEN runs registry: {exc}", file=sys.stderr)
        return BROKEN
    except OSError as exc:
        print(f"orchkit: BROKEN super resume: {exc}", file=sys.stderr)
        return BROKEN

    label = f"{new['name']}-{new['n']}"
    if new.get("status") == "held":
        return _refuse(f"{label} is held: {waiting}")
    if waiting:
        print(f"queued {label}: {waiting}")
        return OK
    why = "" if dear is None else f" (the old session is cold, reload ${dear:.2f})"
    print(f"{'started fresh' if fresh else 'resumed'} {label} pid {new['pid']} session {new['session_id']}{why}")
    if not _settle(new, budget):
        return OK
    status, fields = classify(cfg, new)
    try:
        _save_edits(cfg, budget, {(new["name"], new["n"]): {"status": status, **fields}}, only_status="running")
    except (supervisor.LockTimeout, statefile.StateCorrupt, OSError) as exc:
        print(f"orchkit: warning: {new['name']}-{new['n']} exited as {status}, not saved: {exc}", file=sys.stderr)
    print(f"{new['name']}-{new['n']} exited at once: {status}")
    return REPORT if status in ("crashed", "failed") else OK


# --- stop ---------------------------------------------------------------------------------------------------

def _wait_gone(run: dict, seconds: float) -> bool:
    """Poll until the recorded process is gone (or no longer the recorded one); False when the wait ran out."""
    until = supervisor.clock() + seconds
    while _alive(run):
        if supervisor.clock() >= until:
            return False
        supervisor.sleep(STOP_POLL_S)
    return True


def _log_forced_stop(cfg, run: dict, reason: str, unfinished: str) -> None:
    """Append the forced stop to `<state_dir>/forced-stops.jsonl` and sync it, before any signal is sent."""
    entry = {"at": paths.now(), "name": run.get("name"), "n": run.get("n"), "pid": run.get("pid"),
             "reason": reason, "unfinished": unfinished}
    with open(supervisor._registry(cfg).with_name("forced-stops.jsonl"), "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def _stop_dead(cfg, budget: _Budget, run: dict, label: str, why: str, apply: bool) -> int:
    """Stop of a run whose process is already gone: record `stopped`, or a watcher would resume it."""
    note = f"orchkit: {label} is not running ({why}); nothing signalled"
    prior = run.get("status")
    status = classify(cfg, run)[0] if prior in ("running", "stopping") else prior
    if status != "stopped" and status not in RESUMABLE:
        print(note, file=sys.stderr)
        return REPORT
    if not apply:
        print(f"{note}; a watcher may resume it: pass --apply (or set [safety.apply] super_stop) to record it "
              f"stopped", file=sys.stderr)
        return REPORT
    edits = {(run["name"], run.get("n")): {"status": "stopped", "stopped_at": paths.now()}}
    try:
        for _ in range(3):  # a tick or `super status` may save the crash between the read and this save
            marked = _save_edits(cfg, budget, edits, only_status=prior)
            newest = _newest(supervisor.load_runs(cfg), run["name"])
            prior = newest.get("status")
            if marked or newest.get("n") != run.get("n") or prior not in RESUMABLE:
                break
    except (supervisor.LockTimeout, statefile.StateCorrupt, OSError) as exc:
        print(f"orchkit: BROKEN super stop: cannot record the stop of {label}: {exc}", file=sys.stderr)
        return BROKEN
    if not marked or newest.get("n") != run.get("n"):
        print(f"{note}; it changed or was resumed meanwhile: run stop again", file=sys.stderr)
        return REPORT
    print(f"{note}; recorded stopped", file=sys.stderr)
    return REPORT


def _stop(argv: list[str], cfg, budget: _Budget) -> int:
    parser = _parser("stop")
    parser.add_argument("name")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--reason")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    if args.force != (args.reason is not None) or (args.force and not args.reason.strip()):
        raise _Usage("--force and --reason \"<text>\" go together, and the reason must not be blank")
    if not supervisor.NAME_RE.fullmatch(args.name):
        raise _Usage(f"name must be letters, digits, dot, dash or underscore, got {args.name!r}")

    try:
        with supervisor._registry_lock(supervisor._registry(cfg), budget.lock_wait()):
            run = _newest(supervisor.load_runs(cfg), args.name)
    except supervisor.LockTimeout as exc:
        print(f"orchkit: BROKEN super stop: registry lock held, nothing signalled: {exc}", file=sys.stderr)
        return BROKEN
    except statefile.StateCorrupt as exc:
        print(f"orchkit: BROKEN runs registry: {exc}", file=sys.stderr)
        return BROKEN
    if run is None:
        raise _Usage(f"no run named {args.name!r}")
    label = f"{run['name']}-{run.get('n')}"
    pid = run.get("pid")
    apply = args.apply or config.apply_enabled(cfg, "super_stop")
    if run.get("status") == "queued":  # nothing to signal: take it out of the queue
        if not apply:
            print(f"would take {label} out of the queue; report only, pass --apply (or set [safety.apply] super_stop)")
            return OK
        try:
            _save_edits(cfg, budget, {(run["name"], run.get("n")): {"status": "stopped", "stopped_at": paths.now()}},
                        only_status="queued")
            gate.drop(supervisor._registry(cfg), run["name"], run.get("n"))
        except (supervisor.LockTimeout, statefile.StateCorrupt, OSError) as exc:
            print(f"orchkit: BROKEN super stop: cannot record the stop of {label}: {exc}", file=sys.stderr)
            return BROKEN
        print(f"stopped {label} (was queued)")
        return OK
    if not _is_int(pid) or pid <= 1:
        if run.get("status") in RESUMABLE:  # dead already: record it, or a watcher would resume it
            return _stop_dead(cfg, budget, run, label, f"records pid {pid!r}", apply)
        print(f"orchkit: super stop refused: {label} records pid {pid!r}; nothing signalled", file=sys.stderr)
        return BROKEN
    if not _alive(run):
        return _stop_dead(cfg, budget, run, label, f"pid {pid} is gone or reused", apply)
    try:
        group = os.getpgid(pid)
    except OSError:
        return _stop_dead(cfg, budget, run, label, f"pid {pid} vanished", apply)
    if group <= 1 or group == os.getpgrp() or group != pid:
        why = "is the caller's own process group" if group == os.getpgrp() else "is not the run's own group"
        print(f"orchkit: super stop refused: process group {group} of {label} {why}; nothing signalled",
              file=sys.stderr)
        return BROKEN

    if not apply:
        # Report-only: every check above ran; nothing below signals a process or writes a file.
        done, why = _finished(run)
        note = "" if done else f" (not finished: {why}; would need --force --reason)"
        if not done and args.force:
            note = f" (forced; not finished: {why})"
        print(f"would stop {label}: SIGTERM to process group {group}, SIGKILL after {STOP_GRACE_S}s{note}; "
              f"report only, pass --apply (or set [safety.apply] super_stop) to signal it")
        return OK

    done, why = _finished(run)
    if not done:
        if not args.force:
            print(f"orchkit: super stop refused: {label} has not finished ({why}); nothing signalled; "
                  f"stop it with --force --reason \"<text>\"", file=sys.stderr)
            return REPORT
        try:
            _log_forced_stop(cfg, run, args.reason.strip(), why)
        except OSError as exc:
            print(f"orchkit: BROKEN super stop: cannot record the forced stop, nothing signalled: {exc}",
                  file=sys.stderr)
            return BROKEN

    # The intent is recorded before any signal: a watcher that sees the process die between the signal and the
    # final save must find `stopping`, not a `running` record with a dead pid, which it would resume.
    key = (run["name"], run.get("n"))
    prior = run.get("status")
    try:
        marked = _save_edits(cfg, budget, {key: {"status": "stopping"}}, only_status=prior)
    except (supervisor.LockTimeout, statefile.StateCorrupt, OSError) as exc:
        print(f"orchkit: BROKEN super stop: cannot record the stop, nothing signalled: {exc}", file=sys.stderr)
        return BROKEN
    if not marked:
        print(f"orchkit: super stop refused: {label} changed while it was being checked; nothing signalled",
              file=sys.stderr)
        return REPORT

    def put_back() -> None:
        """Undo `stopping` after a refusal that came before any signal."""
        try:
            _save_edits(cfg, budget, {key: {"status": prior}}, only_status="stopping")
        except (supervisor.LockTimeout, statefile.StateCorrupt, OSError) as exc:
            print(f"orchkit: warning: {label} is left as stopping, nothing was signalled: {exc}", file=sys.stderr)

    full = budget.left() - STOP_RESERVE_S >= STOP_GRACE_S
    grace = STOP_GRACE_S if full else max(budget.left() - STOP_RESERVE_S, 0.0)
    how = "SIGTERM"
    signalled = False
    try:
        os.killpg(group, signal.SIGTERM)
        signalled = True
        if not _wait_gone(run, grace):
            if not full:
                print(f"orchkit: {label} still running after SIGTERM and the budget is too short to wait "
                      f"{STOP_GRACE_S}s; left as stopping; run stop again", file=sys.stderr)
                return REPORT
            if _alive(run):  # identity checked again at the moment of the second signal
                os.killpg(group, signal.SIGKILL)
                how = f"SIGKILL after {STOP_GRACE_S}s"
                if not _wait_gone(run, KILL_WAIT_S):
                    print(f"orchkit: {label} is still alive after SIGKILL; left as stopping", file=sys.stderr)
                    return REPORT
    except ProcessLookupError:
        pass
    except PermissionError as exc:
        if not signalled:
            put_back()
        print(f"orchkit: BROKEN super stop: cannot signal {label}: {exc}", file=sys.stderr)
        return BROKEN
    except BaseException:
        if not signalled:
            put_back()
        raise
    try:
        _save_edits(cfg, budget, {key: {"status": "stopped", "stopped_at": paths.now()}})
    except (supervisor.LockTimeout, statefile.StateCorrupt, OSError) as exc:
        print(f"orchkit: BROKEN super stop: {label} signalled but status not recorded: {exc}", file=sys.stderr)
        return BROKEN
    print(f"stopped {label} ({how})")
    return OK


VERBS = {"status": _status, "resume": _resume, "stop": _stop}


def main(argv: list[str], ctx: dict) -> int:
    """Entry for `super status`, `super resume` and `super stop`; argv starts at the verb."""
    budget = _Budget(ctx.get("budget_s") or 160)
    try:
        if not argv or argv[0] not in VERBS:
            raise _Usage(f"expected one of: {', '.join(VERBS)}")
        return VERBS[argv[0]](argv[1:], ctx["cfg"], budget)
    except _Usage as exc:
        print(f"orchkit: super {argv[0] if argv else '?'}: {exc}", file=sys.stderr)
        return USAGE
    except SystemExit as exc:  # --help
        return int(exc.code or 0)
