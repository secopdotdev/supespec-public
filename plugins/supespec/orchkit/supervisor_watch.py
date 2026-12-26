"""Supervisor watch and supervise: resume a dead run with a script, and push only what needs a human.

  orchkit super watch <name> [--interval S] [--once]
      Every tick reads the runs registry and prints one line per new event, then flushes:
        DEAD <name>-<n> <status>; resumed as <name>-<n+1>   a dead resumable run was started again
        BLOCKED <name>-<n> <reason>                         a refusal, the attempt cap, or a status no resume fixes
        QUESTION <name> <first 120 characters>              the workspace STATE.md `Questions:` line is not `none`;
                                                            the text is the first line of the file it names
        DONE <name>                                         the run finished
        STALE <name>-<n>                                    a live run changed no file for watch.stale_minutes
      The resume is `super resume`'s own function, so the crash ladder, backoff and every refusal are its rules.
      A live run whose report is written and unchanged for one timer period has its window closed: `done` or
      `blocked`, or `incomplete` (continued) when the job does not show validated.
      A parked job is marked `parked`; it holds no gate slot. Each tick then starts queued jobs. An idle tick prints nothing and starts nothing; no model runs. `--once` runs one tick and exits 0.
  orchkit super tick
      One watch tick over every run of this project, then the queue: what the systemd timer runs. No model call.
      With `--all-projects`, the foreman (`foreman.py`): that tick for each listed project, then new open plans.
  orchkit super supervise <name>
      Start a detached tmux session `<name>-watch` running an interactive `claude --remote-control=<name>-watch`
      with the supervision prompt: it runs the watcher under Monitor and pushes each line to the operator's phone.

A `stopping` run (an operator `super stop` in progress) is never resumed and prints nothing; its process gone, the
tick records it `stopped`.

The emitted event keys are saved in `<state_dir>/watch-<name>.json` before the line is printed, so a repeated
tick or a restarted watcher is silent about an old event (at most once, never twice).
"""

import argparse
import contextlib
import hashlib
import io
import math
import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path

from orchkit import BROKEN, OK, REPORT, USAGE, census, gate, jobs, limits, paths, statefile, supervisor, supervisor_status

DEFAULT_INTERVAL_S = 60.0
QUESTION_CHARS = 120
LINE_MAX = 199  # a push line stays under 200 characters
STATE_LOCK_WAIT_S = 5.0
TMUX_TIMEOUT_S = 15
RUN_FILES = (".json", ".err", ".cmd")  # what a live run writes: result, stderr, argv
UNRESUMABLE = ("blocked", "broken", "held", "parked", "stopped-budget")
DIALOG_AFTER_S = 60  # a session this old still on the trust dialog is stuck
TRANSIENT = "registry lock held"  # a refusal that is only a busy registry: retried, never pushed
REFUSAL_PREFIX = "orchkit: super resume refused: "
PROMPT_TEMPLATE = Path(__file__).resolve().parent / "templates" / "supervision-prompt.md"


class _Usage(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _Usage(message)


def sleep(seconds: float) -> None:
    supervisor.sleep(seconds)


def _name(value: str) -> str:
    if not supervisor.NAME_RE.fullmatch(value):
        raise _Usage(f"name must be letters, digits, dot, dash or underscore, got {value!r}")
    return value


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# --- the dedupe store --------------------------------------------------------------------------------------

def _state_file(cfg, name: str) -> Path:
    return paths.state_dir(cfg) / f"watch-{name}.json"


def _emit(cfg, name: str, key: str, line: str) -> bool:
    """Print `line` once per `key`: the key is saved on disk first, then the line goes out and is flushed.

    A busy store skips the event for this tick (it is tried again on the next) instead of risking a repeat.
    """
    path = _state_file(cfg, name)
    try:
        with supervisor._registry_lock(path, STATE_LOCK_WAIT_S):
            data = statefile.load(path)
            seen = data.get("emitted")
            if not isinstance(seen, dict):
                seen = data["emitted"] = {}
            if key in seen:
                return False
            seen[key] = paths.now()
            statefile.save(path, data)
    except supervisor.LockTimeout:
        return False
    print(line[:LINE_MAX], flush=True)
    return True


# --- reading a run ----------------------------------------------------------------------------------------

def _questions_value(workspace: Path) -> str | None:
    """The workspace STATE.md `Questions:` value, whitespace folded; None when absent, empty or `none`."""
    text = supervisor_status.read_regular(workspace / "STATE.md")
    if text is None:
        return None
    for raw in text.splitlines():
        if raw.startswith("Questions:"):
            value = " ".join(raw[len("Questions:"):].split())
            return None if value == "" or value.lower() == "none" else value
    return None


def _plain(text: str) -> str:
    """The text with every C0 and C1 control character and DEL turned into a space, runs folded, ends trimmed."""
    return " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", text).split())


def _question_file(workspace: Path, value: str) -> tuple[str, str] | None:
    """(first non-empty line, content digest) of the file the value names inside the workspace, else None.

    The value is a path relative to the workspace; an absolute path counts only when it resolves inside the
    workspace, so a value (or a link) that points elsewhere is never opened. An unreadable or empty file is None.
    """
    try:
        root = workspace.resolve()
        target = (root / value).resolve()  # an absolute value replaces the root
        if not target.is_relative_to(root):
            return None
        content = supervisor_status.read_regular(target)
    except (OSError, ValueError):
        return None
    if content is None:
        return None
    first = next((t for t in map(_plain, content.split("\n")) if t), None)
    if first is None:
        return None
    return first, hashlib.sha256(content.encode("utf-8")).hexdigest()


def _question(run: dict) -> tuple[str, str] | None:
    """(push text, dedupe key) for the workspace STATE.md `Questions:` line; None when there is no question.

    The line holds a path to the questions file. The text is that file's first non-empty line and the key is the
    path plus a digest of the content, so a new round in the same file pushes again and an unchanged file never
    does. When the file cannot be used, the value itself is the text and its digest the key.
    """
    workspace = Path(str(run.get("workspace", "")))
    value = _questions_value(workspace)
    if value is None:
        return None
    found = _question_file(workspace, value)
    if found is not None:
        text, content = found
        key = hashlib.sha256(f"{value}\0{content}".encode("utf-8")).hexdigest()[:16]
        return text[:QUESTION_CHARS], key
    return _plain(value)[:QUESTION_CHARS], hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _latest_change(run: dict) -> float | None:
    """The newest modification time among STATE.md and the run's files, else the run's start."""
    stamps = []
    candidates = [Path(str(run.get("workspace", ""))) / "STATE.md"]
    for suffix in RUN_FILES:
        try:
            candidates.append(supervisor.run_file(run, suffix))
        except (KeyError, TypeError):
            continue
    for path in candidates:
        try:
            stamps.append(path.stat().st_mtime)
        except OSError:
            continue
    if _number(run.get("started_at")):
        stamps.append(float(run["started_at"]))
    return max(stamps) if stamps else None


def _label(run: dict) -> str:
    return f"{run['name']}-{run.get('n')}"


def _reap(records: list[dict]) -> None:
    """Collect any recorded process that is this watcher's own exited child: a zombie still looks alive."""
    for record in records:
        pid = record.get("pid")
        if supervisor_status._is_int(pid) and pid > 1:
            supervisor_status._reap(pid)


def _reason(text: str, label: str) -> str:
    lines = (ln.strip() for ln in text.splitlines())
    first = next((ln for ln in lines if ln and not ln.startswith("orchkit: warning:")), "refused")
    first = first.removeprefix(REFUSAL_PREFIX).removeprefix("orchkit: ")
    first = first.removeprefix(label).strip()
    return first.removeprefix("is ").strip() or "refused"


# --- one tick ---------------------------------------------------------------------------------------------

def _resume(cfg, name: str, run: dict, status: str, budget) -> int:
    """Call `super resume`'s function once for a dead resumable run; emit DEAD or BLOCKED."""
    out, err = io.StringIO(), io.StringIO()
    asked_at = paths.now()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            supervisor_status._resume([name], cfg, budget)
        except supervisor_status._Usage as exc:
            err.write(f"{exc}\n")
    after = supervisor_status._newest(supervisor.load_runs(cfg), name)
    label = _label(run)
    if after is not None and supervisor_status._int(after.get("n"), 0) > supervisor_status._int(run.get("n"), 0):
        how = "queued" if after.get("status") == "queued" else "resumed" if after.get("resume") else "started fresh"
        if _number(after.get("reload_usd")):
            how += f" (cold session, reload ${after['reload_usd']:.2f})"
        _emit(cfg, name, f"DEAD|{name}|{run.get('n')}", f"DEAD {label} {status}; {how} as {_label(after)}")
        return OK
    message = err.getvalue()
    if TRANSIENT in message:
        return OK
    key = f"BLOCKED|{name}|{run.get('n')}"
    latest = after or run
    when = latest.get("next_attempt_at")
    if latest.get("status") == "limited" and _number(when) and asked_at < when:
        key += "|limited"  # the routine wait has its own key, so a later real refusal is still pushed
    _emit(cfg, name, key, f"BLOCKED {label} {_reason(message, label)}")
    return OK


def _close_if_finished(cfg, budget, run: dict) -> dict | None:
    """A session that reported stays open: record it and close its window, which frees its gate slot. A finished
    run ends `done` or `blocked`; one that reported without showing validated ends `incomplete` and is continued.

    Only once the report has not changed for one timer period, so a session still writing is left alone, and only
    while its job lists no running subagent or test run. A parked job stays `parked`. Returns the new fields.
    """
    report = Path(str(run.get("workspace", ""))) / supervisor_status.REPORT_NAME
    try:
        quiet = paths.now() - report.stat().st_mtime
    except OSError:
        return None
    if quiet < limits.load()["timer_minutes"] * 60 or not supervisor_status._reported(run)[0]:
        return None
    done = supervisor_status._finished(run)[0]
    if not done and run.get("status") != "running":
        return None  # a parked session is never continued
    if supervisor.live_work(run) is not False:  # None: its job record cannot be read, so it may still have some
        return None
    fields = {}
    if run.get("status") == "running":
        status, fields = supervisor_status.ended_done(run) if done else ("incomplete", {})
        fields["status"] = status
        if not supervisor_status._save_edits(cfg, budget, {(run["name"], run.get("n")): fields}, only_status="running"):
            return None
    supervisor.close_window(run)
    return fields


def _follow_clear(cfg, budget, run: dict) -> None:
    """After `/clear` the process holds a new session id: register it, or the hooks ignore the rest of the run.

    Read from `~/.claude/sessions/<pid>.json`, so it is seen at the next tick, not at once.
    """
    rec = census._session_files().get(run.get("pid")) or {}
    new = rec.get("sessionId")
    if not run.get("job") or not new or new == run.get("session_id"):
        return
    if str(rec.get("procStart")) != str(run.get("start_ticks")):
        return
    jobs.register(run["job"], new, run["cwd"])
    supervisor_status._save_edits(cfg, budget, {(run["name"], run.get("n")): {"session_id": new}})
    run["session_id"] = new


def _at_trust_dialog(run: dict) -> bool:
    """Whether the run's pane still asks to trust its folder: nothing runs until someone answers."""
    pane, started = run.get("pane"), run.get("started_at")
    if not pane or not _number(started) or paths.now() - started < DIALOG_AFTER_S:
        return False
    try:
        shown = supervisor._tmux("capture-pane", "-p", "-t", pane)
    except OSError:
        return False
    return shown.returncode == 0 and b"Yes, I trust this folder" in shown.stdout


def tick(cfg, name: str, budget, stale_s: float) -> int:
    """One pass over the registry for `name`. Returns OK, or BROKEN when the registry cannot be used."""
    records = [r for r in supervisor.load_runs(cfg) if r.get("name") == name]
    if not records:
        raise _Usage(f"no run named {name!r}")
    _reap(records)
    run = supervisor_status._newest(records, name)
    label = _label(run)
    status = run.get("status")
    alive = supervisor_status._alive(run)
    if status in ("running", "stopping") and not alive:
        was = status
        status, fields = supervisor_status.classify(cfg, run)
        try:
            saved = supervisor_status._save_edits(cfg, budget, {(name, run.get("n")): {"status": status, **fields}},
                                                  only_status=was)
        except supervisor.LockTimeout:
            return OK  # classify and save again on the next tick
        if not saved:
            return OK  # the record changed since it was read (an operator stop, say); the next tick reads it afresh
        run.update(status=status, **fields)
    elif alive and status in ("running", "parked"):
        _follow_clear(cfg, budget, run)
        if status == "running" and supervisor.parked(run):
            if supervisor_status._save_edits(cfg, budget, {(name, run.get("n")): {"status": "parked"}},
                                             only_status="running"):
                status = run["status"] = "parked"
        closed = _close_if_finished(cfg, budget, run)
        if closed:
            run.update(closed)
            status, alive = run["status"], False
    elif alive and status == "incomplete":  # closed at an earlier tick and still there: nothing continues it yet
        supervisor.close_window(run)
        _emit(cfg, name, f"BLOCKED|{name}|{run.get('n')}|alive",
              f"BLOCKED {label} reported, but its process {run.get('pid')} is still alive after SIGTERM; "
              f"not continued until it ends")

    if status in supervisor_status.RESUMABLE:
        if not any(supervisor_status._alive(r) for r in records):
            _resume(cfg, name, run, status, budget)
    elif status == "done":
        _emit(cfg, name, f"DONE|{name}|{run.get('n')}", f"DONE {name}")
    elif status in UNRESUMABLE:
        why = f"status {status}, not resumable"
        if status in ("blocked", "broken", "held") and run.get("reason"):
            why += f" ({run['reason']})"
        _emit(cfg, name, f"BLOCKED|{name}|{run.get('n')}", f"BLOCKED {label} {why}")
    elif status == "running" and alive:
        if _at_trust_dialog(run):
            _emit(cfg, name, f"BLOCKED|{name}|{run.get('n')}|trust",
                  f"BLOCKED {label} waiting at the trust dialog: trust {run.get('cwd')} once in claude")
        latest = _latest_change(run)
        if latest is not None and paths.now() - latest >= stale_s:
            _emit(cfg, name, f"STALE|{name}|{run.get('n')}|{int(latest)}", f"STALE {label}")

    question = _question(run)
    if question is not None:
        text, digest = question
        _emit(cfg, name, f"QUESTION|{name}|{digest}", f"QUESTION {name} {text}")
    return OK


# --- watch ------------------------------------------------------------------------------------------------

def _interrupt(signum, frame):
    raise KeyboardInterrupt


def _stale_s(cfg) -> float | None:
    minutes = cfg["watch"]["stale_minutes"]
    if not supervisor_status._is_int(minutes) or minutes < 1:
        print(f"orchkit: BROKEN watch.stale_minutes {minutes!r}: must be a whole number of minutes, 1 or more",
              file=sys.stderr)
        return None
    return minutes * 60


def _pass(cfg, names: list[str], ctx: dict, stale_s: float, failed=None) -> int:
    """One tick of each named run, then the queue."""
    code = OK
    try:
        for name in names:
            budget = supervisor_status._Budget(ctx.get("budget_s") or 160)
            code = max(code, tick(cfg, name, budget, stale_s))
        for label in gate.drain():
            print(f"STARTED {label} from the queue", flush=True)
    except (statefile.StateCorrupt, statefile.Busy) as exc:
        print(f"orchkit: BROKEN super watch: {exc}", file=sys.stderr)
        if failed:
            failed(f"{type(exc).__name__}: {exc}")
        return BROKEN
    return code


def _tick(argv: list[str], ctx: dict) -> int:
    parser = _Parser(prog="orchkit super tick", add_help=True)
    parser.add_argument("--all-projects", action="store_true")
    if parser.parse_args(argv).all_projects:
        from orchkit import foreman  # it imports this module
        return foreman.run(ctx)
    cfg = ctx["cfg"]
    stale_s = _stale_s(cfg)
    if stale_s is None:
        return BROKEN
    try:
        names = sorted({r["name"] for r in supervisor.load_runs(cfg) if r.get("name")})
    except statefile.StateCorrupt as exc:
        print(f"orchkit: BROKEN super tick: {exc}", file=sys.stderr)
        return BROKEN
    return _pass(cfg, names, ctx, stale_s)


def _watch(argv: list[str], ctx: dict) -> int:
    parser = _Parser(prog="orchkit super watch", add_help=True)
    parser.add_argument("name", type=_name)
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_S)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    if not math.isfinite(args.interval) or args.interval <= 0:
        raise _Usage("--interval must be a positive number of seconds")
    cfg = ctx["cfg"]
    stale_s = _stale_s(cfg)
    if stale_s is None:
        return BROKEN

    pushed = set()

    def failed(note: str) -> None:
        """The supervision seat reads stdout only: push each distinct loop failure once."""
        if note not in pushed:
            pushed.add(note)
            print(_plain(f"BLOCKED {args.name} watcher error: {note}")[:LINE_MAX], flush=True)

    def one_tick() -> int:
        return _pass(cfg, [args.name], ctx, stale_s, None if args.once else failed)

    if args.once:
        return one_tick()

    one_tick()  # the first tick also rejects an unknown name before the loop starts
    previous = None
    try:
        previous = signal.signal(signal.SIGTERM, _interrupt)
    except ValueError:  # not the main thread
        pass
    try:
        while True:
            sleep(args.interval)
            try:
                one_tick()
            except _Usage:
                raise
            except Exception as exc:  # one bad tick must not end a watcher that has to outlive many
                note = f"{type(exc).__name__}: {exc}"
                if note not in pushed:
                    print(f"orchkit: super watch: tick failed, will retry: {note}", file=sys.stderr)
                failed(note)
    except KeyboardInterrupt:
        return OK
    finally:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)


# --- supervise --------------------------------------------------------------------------------------------

def _prompt(name: str) -> str:
    return PROMPT_TEMPLATE.read_text(encoding="utf-8").replace("{name}", name)


def _supervise(argv: list[str], ctx: dict) -> int:
    parser = _Parser(prog="orchkit super supervise", add_help=True)
    parser.add_argument("name", type=_name)
    args = parser.parse_args(argv)
    cfg = ctx["cfg"]
    if not any(r.get("name") == args.name for r in supervisor.load_runs(cfg)):
        raise _Usage(f"no run named {args.name!r}; list runs with: orchkit super status")
    session = f"{args.name}-watch"
    claude_bin = cfg["supervisor"]["claude_bin"]
    tmux = shutil.which("tmux")
    if tmux is None:
        print("orchkit: super supervise refused: tmux not found on PATH; install tmux first", file=sys.stderr)
        return BROKEN
    if shutil.which(claude_bin) is None:
        print(f"orchkit: super supervise refused: {claude_bin} not found on PATH", file=sys.stderr)
        return BROKEN
    try:
        found = subprocess.run([tmux, "has-session", "-t", f"={session}"], stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=TMUX_TIMEOUT_S)
        if found.returncode == 0:
            print(f"orchkit: super supervise refused: tmux session {session} already exists "
                  f"(attach with: tmux attach -t {session})", file=sys.stderr)
            return REPORT
        prompt = _prompt(args.name)
        home = getattr(cfg, "config_dir", None) or ctx["repo_root"]

        def open_seat() -> tuple[int, int]:
            return supervisor.open_pane(
                ["new-session", "-d", "-s", session, "-c", supervisor.tmux_dir(str(home))],
                [claude_bin, f"--remote-control={session}", "--model", "sonnet", "--effort", "low", "--", prompt],
            )[:2]

        waiting = gate.seat(session, open_seat)
    except (OSError, subprocess.SubprocessError, statefile.StateCorrupt, statefile.Busy) as exc:
        print(f"orchkit: BROKEN super supervise: {exc}", file=sys.stderr)
        return BROKEN
    if waiting:
        print(f"orchkit: super supervise refused: {waiting}", file=sys.stderr)
        return REPORT
    print(f"started tmux session {session} running claude --remote-control={session}; "
          f"attach with: tmux attach -t {session}")
    return OK


VERBS = {"watch": _watch, "supervise": _supervise, "tick": _tick}


def main(argv: list[str], ctx: dict) -> int:
    """Entry for `super watch`, `super supervise` and `super tick`; argv starts at the verb."""
    try:
        if not argv or argv[0] not in VERBS:
            raise _Usage(f"expected one of: {', '.join(VERBS)}")
        return VERBS[argv[0]](argv[1:], ctx)
    except _Usage as exc:
        print(f"orchkit: super {argv[0] if argv else '?'}: {exc}", file=sys.stderr)
        return USAGE
    except SystemExit as exc:  # --help
        return int(exc.code or 0)
