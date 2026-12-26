"""Supervisor: start interactive `claude --remote-control` runs, each in its own tmux window, and keep the run registry.

`launch` is the command (`orchkit super launch ...`). The rest is the shared core that the status,
resume and stop verbs build on:

  load_runs(cfg)                    every registry record
  update_run(cfg, name, **fields)   change the newest record of a name, under the registry lock
  build_argv(run, resume=False)     the `claude` argument list of a record
  start(run)                        start the record's session in tmux (called by the start gate); a foreman run only
                                    with the claim on its plans, else ClaimLost and the record says `held`; a
                                    continuation also only while eligible, else ClaimLost or NotYet

The registry is `<state_dir>/runs.json`, `{"runs": [record, ...]}`, saved atomically under the
`statefile` lock. A record holds the process (pid, start ticks, tmux pane), its machine-wide job name
(`jobs`: cost, progress and parking) and every flag a later resume must repeat.
`<workspace>/runs/<name>-<n>.cmd` holds the exact tmux command.
"""

import argparse
import contextlib
import hashlib
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

from orchkit import BROKEN, OK, REPORT, USAGE, jobs, paths, statefile

PERMISSION_MODES = ("auto", "dontAsk", "acceptEdits", "plan")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
CAPACITY_TIMEOUT_S = 30
SCOPE_PROGRAM = "systemd-run"
LOCK_WAIT_FRACTION = 0.5  # of the launch budget; update_run has no budget and waits UPDATE_LOCK_WAIT_S
LOCK_RETRY_S = 0.1
UPDATE_LOCK_WAIT_S = 10.0
# Lets another session's message (the supervision seat's nudge) reach this run.
INBOUND_SETTINGS = '{"crossSessionInbound":"accept"}'
TMUX_SESSION = "supespec"  # every run is a window of this session
TMUX_TIMEOUT_S = 15
RELEASE_WAIT_S = 10.0  # how long `launch --release` waits for a parked session to end
PASSED_ENV = ("ORCHKIT_CONFIG", "XDG_STATE_HOME")  # the run's hooks must find the same config and job records
# Removed from the session's environment: a tmux server started inside a Claude session hands these on, and an
# API key would bill per token and turn Remote Control off.
STRIPPED_ENV = (
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE", "CLAUDE_CODE_BRIDGE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_ENVIRONMENT_KIND", "CLAUDE_CODE_EXECPATH",
    "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_SESSION_ATTENDED",
    "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_SUBAGENT_MODEL", "CLAUDE_CODE_WORKER_EPOCH", "CLAUDE_EFFORT",
    "CLAUDE_PID",
)


class _Usage(Exception):
    pass


class ClaimLost(Exception):
    """No session is started for this run and its record says `held`: another live session holds one of its plans, or
    it is a continuation that may not go on."""


class NotYet(Exception):
    """A continuation that may be started later: a session is in its worktree. Nothing was started or changed."""


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _Usage(message)


def _parser() -> argparse.ArgumentParser:
    p = _Parser(prog="orchkit super launch", add_help=True)
    p.add_argument("--name", required=True)
    p.add_argument("--workspace", required=True)
    p.add_argument("--cwd", required=True)
    p.add_argument("--brief", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--effort", required=True)
    p.add_argument("--memory-gb", type=int)
    p.add_argument("--release", action="store_true", help="start a held or parked job again")
    return p


def clock() -> float:
    return time.monotonic()


def sleep(seconds: float) -> None:
    time.sleep(seconds)


class LockTimeout(statefile.Busy):
    """The registry lock stayed held by another process for the whole wait."""


@contextlib.contextmanager
def _registry_lock(path, wait_s: float):
    """Hold the registry lock, taking it without blocking and retrying for at most wait_s seconds."""
    until = clock() + wait_s
    with contextlib.ExitStack() as stack:
        while True:
            try:
                stack.enter_context(statefile.locked(path, nonblocking=True))
                break
            except statefile.Busy:
                if clock() >= until:
                    raise LockTimeout(f"{path}: still locked by another process after {wait_s:g}s") from None
                sleep(LOCK_RETRY_S)
        yield


def _registry(cfg) -> Path:
    return paths.state_dir(cfg) / "runs.json"


def _records(data: dict) -> list[dict]:
    runs = data.get("runs", [])
    if isinstance(runs, dict):
        runs = list(runs.values())
    if not isinstance(runs, list):
        raise statefile.StateCorrupt("runs.json: 'runs' is not a list")
    return [r for r in runs if isinstance(r, dict)]


def load_runs(cfg) -> list[dict]:
    """Every record in the registry (empty when there is none); a damaged file raises StateCorrupt."""
    return _records(statefile.load(_registry(cfg)))


def update_run(cfg, name: str, **fields) -> dict:
    """Set fields on the newest record of `name` while holding the registry lock; returns the record.

    The lock is retried for UPDATE_LOCK_WAIT_S, then LockTimeout is raised and nothing is written.
    """
    path = _registry(cfg)
    with _registry_lock(path, UPDATE_LOCK_WAIT_S):
        data = statefile.load(path)
        records = _records(data)
        mine = [r for r in records if r.get("name") == name]
        if not mine:
            raise KeyError(f"no run named {name!r}")
        target = max(mine, key=lambda r: r.get("n", 0))
        target.update(fields)
        data["runs"] = records
        statefile.save(path, data)
        return dict(target)


def build_argv(run: dict, resume: bool = False) -> list[str]:
    """The `claude` argument list for a record: a fresh session id, or `--resume` of the recorded one.

    The prompt follows `--`, so no optional or variadic flag can swallow it. No dollar or turn cap: both exist
    only for `-p`.
    """
    argv = [
        run["claude_bin"],
        "--resume" if resume else "--session-id",
        run["session_id"],
        "--remote-control", run["name"],
        "--name", run["name"],
        "--model", run["model"],
        "--effort", run["effort"],
        "--permission-mode", run["permission_mode"],
        "--settings", INBOUND_SETTINGS,
    ]
    if run.get("disallowed_tools"):
        argv += ["--disallowedTools", *run["disallowed_tools"]]
    if run.get("prompt"):
        argv += ["--", run["prompt"]]
    return argv


def _run_files(run: dict) -> Path:
    return Path(run["workspace"]) / "runs" / f"{run['name']}-{run['n']}"


def run_file(run: dict, suffix: str) -> Path:
    """`<workspace>/runs/<name>-<n><suffix>`; the suffix is appended, so a dot in the name is kept."""
    return Path(f"{_run_files(run)}{suffix}")


def _escaped(args: list[str]) -> list[str]:
    """tmux reads an argument that ends in `;` as a command separator: escape it."""
    return [a[:-1] + "\\;" if a.endswith(";") else a for a in args]


def _tmux(*args: str) -> subprocess.CompletedProcess:
    """Run tmux with each value as its own argument; no shell is involved."""
    tmux = shutil.which("tmux")
    if tmux is None:
        raise OSError("tmux not found on PATH")
    try:
        return subprocess.run([tmux, *_escaped(args)], stdin=subprocess.DEVNULL, capture_output=True, timeout=TMUX_TIMEOUT_S)
    except subprocess.SubprocessError as exc:
        raise OSError(f"tmux: {exc}") from exc


def tmux_dir(path: str) -> str:
    """The value for tmux `-c`: tmux expands formats in it, and silently uses $HOME when it is not a directory."""
    if not os.path.isdir(path):
        raise OSError(f"not a directory: {path}")
    return path.replace("#", "##")


def passed_env() -> dict[str, str]:
    return {key: os.environ[key] for key in PASSED_ENV if os.environ.get(key)}


def pane_args(options: list[str], argv: list[str]) -> list[str]:
    """The arguments `open_pane` gives tmux: `<options> -P -F ... -- env -u ... <argv>`."""
    env = [shutil.which("env") or "env"]
    for name in STRIPPED_ENV:
        env += ["-u", name]
    return [*options, "-P", "-F", "#{pane_pid} #{pane_id}", "--", *env, *argv]


def open_pane(options: list[str], argv: list[str]) -> tuple[int, int, str]:
    """Run `tmux <options> -- env -u ... <argv>`; returns (pid, start ticks, pane id). Raises OSError."""
    done = _tmux(*pane_args(options, argv))
    if done.returncode != 0:
        raise OSError(f"tmux {options[0]} failed: {done.stderr.decode(errors='replace').strip() or done.returncode}")
    try:
        pid_text, pane = done.stdout.decode().split()
        pid = int(pid_text)
    except ValueError:
        raise OSError(f"tmux {options[0]} did not report the pane: {done.stdout!r}") from None
    try:
        ticks = paths.start_ticks(pid)
    except (OSError, ValueError, IndexError):
        ticks = 0  # it ended at once: the next look finds it dead
    return pid, ticks, pane


def _claim(run: dict, pid: int, ticks: int) -> None:
    from orchkit import foreman_claims  # it imports this module
    lost = foreman_claims.take_for_start(run, pid, ticks)
    if lost:
        run.update(status="held", reason=foreman_claims.REASON)
        raise ClaimLost(f"{lost} {foreman_claims.REASON}")


def _eligible(run: dict) -> None:
    """Refuse a continuation that may not be started or resumed now: NotYet when it may later, else ClaimLost and the
    record says `held`."""
    from orchkit import foreman_eligible  # it imports this module
    verdict = foreman_eligible.check(run)
    if verdict is None:
        return
    kind, why = verdict
    if kind == foreman_eligible.WAIT:
        raise NotYet(why)
    run.update(status="held", reason=why)
    raise ClaimLost(why)


def start(run: dict) -> None:
    """Start the record's session in a new window of the tmux session `supespec` and set its process fields.

    The job is registered first, so the watcher hooks know the session. Inside `systemd-run --user --scope -p
    MemoryMax=<N>G` when systemd-run is on PATH, else a warning and no cap. `run["registry"]` is the project's
    `runs.json`. Every start and resume comes through here, so this is where a foreman run needs its claim, and a
    continuation its eligibility (`foreman_eligible.py`).
    """
    _eligible(run)
    argv = build_argv(run, resume=bool(run.get("resume")))
    scope = shutil.which(SCOPE_PROGRAM)
    if scope:
        argv = [scope, "--user", "--scope", "-p", f"MemoryMax={run['memory_gb']}G", "--", *argv]
    else:
        print(f"orchkit: warning: {SCOPE_PROGRAM} not found, starting without a memory cap", file=sys.stderr)
    exists = _tmux("has-session", "-t", f"={TMUX_SESSION}").returncode == 0
    options = ["new-window", "-d", "-t", f"={TMUX_SESSION}:"] if exists else ["new-session", "-d", "-s", TMUX_SESSION]
    options += ["-n", f"{run['name']}-{run['n']}", "-c", tmux_dir(run["cwd"])]
    env = run.get("env")  # what the launch saw, not what whoever drains the queue has
    for key, value in (passed_env() if env is None else env).items():
        options += ["-e", f"{key}={value}"]
    jobs.register(run["job"], run["session_id"], run["cwd"], run.get("workspace"))
    if not run.get("resume"):
        run["progress0"] = jobs.refresh(run["job"])["progress"]  # what this session has to improve on
    cmd_file = run_file(run, ".cmd")
    cmd_file.parent.mkdir(parents=True, exist_ok=True)
    cmd_file.write_text(shlex.join(["tmux", *_escaped(pane_args(options, argv))]) + "\n")
    _claim(run, os.getpid(), paths.start_ticks(os.getpid()))  # under this process until the session has its own
    pid, ticks, pane = open_pane(options, argv)
    started = paths.now()  # `ran_at`, unlike `started_at`, only ever says a process was there
    run.update(pid=pid, start_ticks=ticks, pane=pane, started_at=started, ran_at=started, status="running")
    try:
        _claim(run, pid, ticks)
    except BaseException:
        close_window(run)  # the session this call started, never an older one
        raise


def _kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        pass


def close_window(run: dict) -> None:
    """End a session's process group, only while it is still the recorded process leading its own group."""
    pid = run.get("pid")
    try:
        if paths.pid_alive(pid, run.get("start_ticks")) and os.getpgid(pid) == pid != os.getpgrp():
            os.killpg(pid, signal.SIGTERM)
    except (OSError, TypeError):
        pass


# --- the job record: progress and parking ------------------------------------------------------------------------

def job_name(registry, name: str) -> str:
    """Unique machine-wide: the run name and a digest of the project's registry path."""
    return f"{name}.{hashlib.sha256(str(registry).encode()).hexdigest()[:8]}"


def job_state(run: dict) -> dict | None:
    """The job record read again from the meter and the worktree; None when there is none to read."""
    job = run.get("job")
    try:
        if not job or not jobs.job_path(job).exists():
            return None
        return jobs.refresh(job)
    except (OSError, ValueError, KeyError, statefile.StateCorrupt):
        return None


def live_work(run: dict) -> bool | None:
    """Whether the run's job lists a subagent or a test run; None when it has a job whose record cannot be read, so
    its window is not to be closed."""
    state = job_state(run)
    if state is None:
        return None if run.get("job") else False
    return bool(state.get("agents") or state.get("testing"))


def parked(run: dict) -> bool:
    state = job_state(run)
    return bool(state and state.get("parked"))


def idle_runs(run: dict) -> int:
    """Sessions in a row with no commit and no closed item, counting this one as ended now.

    No job record to read counts as progress: a missing reading never holds a job.
    """
    state = job_state(run)
    if state is None or "progress0" not in run or state["progress"] > run["progress0"]:
        return 0
    return run.get("idle_runs", 0) + 1


def _capacity(cfg, timeout_s: float) -> tuple[int, str]:
    """(code, message): 0 go ahead, 1 the capacity command said wait, 2 it could not be read."""
    cmd = cfg["sweep"]["capacity_cmd"]
    if not cmd:
        return OK, ""
    try:
        proc = subprocess.run(
            list(cmd), capture_output=True, timeout=timeout_s, cwd=cfg.config_dir, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return BROKEN, f"capacity_cmd could not run: {exc}"
    lines = proc.stdout.decode(errors="replace").splitlines()
    first = lines[0].strip() if lines else ""
    if first.startswith("wait"):
        return REPORT, first
    if proc.returncode != 0:
        return BROKEN, f"capacity_cmd exit {proc.returncode}"
    return OK, ""


def _positive(value, label: str) -> None:
    if value is not None and value < 1:
        raise _Usage(f"{label} must be a positive whole number")


def new_record(cfg, *, name: str, n: int, job: str, cwd: Path, workspace: Path, brief: Path, model: str, effort: str,
               memory_gb: int | None = None, idle_runs: int = 0) -> dict:
    """A first session's registry record, under a new session id."""
    sup = cfg["supervisor"]
    return {
        "name": name,
        "n": n,
        "job": job,
        "session_id": str(uuid.uuid4()),
        "cwd": str(cwd),
        "workspace": str(workspace),
        "brief": str(brief),
        "prompt": f"Read the brief at {brief} and carry it out.",
        "model": model,
        "effort": effort,
        "claude_bin": shutil.which(sup["claude_bin"]),
        "permission_mode": sup["permission_mode"],
        "disallowed_tools": list(sup["disallowed_tools"]),
        "memory_gb": memory_gb or sup["memory_max_gb"],
        "env": passed_env(),
        "attempts": 1,
        "resumes_used": 0,
        "fresh_used": 0,
        "idle_runs": idle_runs,
        "started_at": paths.now(),
        "job_since": paths.now(),  # a resume keeps it: `validated.md` counts from here
    }


def main(argv: list[str], ctx: dict) -> int:
    """Entry for `super launch`; argv starts at the verb."""
    cfg = ctx["cfg"]
    started = clock()
    budget_s = float(ctx.get("budget_s") or 160)
    try:
        if not argv or argv[0] != "launch":
            raise _Usage("expected the verb launch")
        args = _parser().parse_args(argv[1:])
        if not NAME_RE.fullmatch(args.name):
            raise _Usage(f"--name must be letters, digits, dot, dash or underscore, got {args.name!r}")
        for flag, value in (("--model", args.model), ("--effort", args.effort)):
            if value.startswith("-") or not value:
                raise _Usage(f"{flag} needs a value that does not start with '-', got {value!r}")
        _positive(args.memory_gb, "--memory-gb")
        brief = Path(args.brief).resolve()
        workspace = Path(args.workspace).resolve()
        cwd = Path(args.cwd).resolve()
        if not brief.is_file():
            raise _Usage(f"--brief {args.brief} is not a file")
        if not cwd.is_dir():
            raise _Usage(f"--cwd {args.cwd} is not a directory")
    except _Usage as exc:
        print(f"orchkit: super launch: {exc}", file=sys.stderr)
        return USAGE
    except SystemExit as exc:  # --help
        return int(exc.code or 0)

    sup = cfg["supervisor"]
    if sup["permission_mode"] not in PERMISSION_MODES:
        print(
            f"orchkit: BROKEN supervisor.permission_mode {sup['permission_mode']!r}: "
            f"must be one of {', '.join(PERMISSION_MODES)}",
            file=sys.stderr,
        )
        return BROKEN
    if shutil.which(sup["claude_bin"]) is None:
        print(f"orchkit: BROKEN supervisor.claude_bin {sup['claude_bin']!r} not found", file=sys.stderr)
        return BROKEN

    left = budget_s - (clock() - started)
    code, message = _capacity(cfg, max(min(CAPACITY_TIMEOUT_S, left), 0.1))
    if code:
        print(f"orchkit: super launch refused: {message}", file=sys.stderr)
        return code

    from orchkit import gate
    path = _registry(cfg)
    try:
        lock_wait = max(started + budget_s * LOCK_WAIT_FRACTION - clock(), 0.0)
        with _registry_lock(path, lock_wait):
            data = statefile.load(path)
            records = _records(data)
            mine = [r for r in records if r.get("name") == args.name]
            for live in ("running", "stopping", "queued"):
                if any(r.get("status") == live for r in mine):
                    print(f"orchkit: super launch refused: {args.name} already has a {live} entry "
                          f"(run `orchkit super status`)", file=sys.stderr)
                    return REPORT
            last = max(mine, key=lambda r: r.get("n", 0), default={})
            job = job_name(path, args.name)
            stuck = "parked" if parked({"job": job}) else "held" if last.get("status") == "held" else None
            if stuck and not args.release:
                hint = jobs.question_hint(cwd)
                see = "see \"Waiting on you\" in progress.md" if hint == "in progress.md" else f"its question is {hint}"
                print(f"orchkit: super launch refused: {args.name} is {stuck} ({see}); pass --release to start it again",
                      file=sys.stderr)
                return REPORT
            from orchkit import supervisor_status
            # A record that ended (`incomplete`, `done`, `blocked`) may still have its process: never start beside it.
            alive = [r for r in mine if supervisor_status._alive(r) and not (stuck == "parked" and r is last)]
            if alive:
                print(f"orchkit: super launch refused: {args.name}'s process (pid {alive[0].get('pid')}) is still "
                      f"running; end it first", file=sys.stderr)
                return REPORT
            if args.release:
                from orchkit import foreman  # it imports this module
                if found := foreman.release_check(ctx, ctx["repo_root"], records, args.name):
                    refuse, why = found
                    print(f"orchkit: super launch {'refused' if refuse else 'warning'}: {why}", file=sys.stderr)
                    if refuse:
                        return REPORT
            if stuck == "parked":
                close_window(last)
                if not supervisor_status._wait_gone(last, RELEASE_WAIT_S):
                    print(f"orchkit: super launch refused: {args.name}'s parked session is still running (pid "
                          f"{last.get('pid')}); end it, then launch with --release", file=sys.stderr)
                    return REPORT
                jobs.unpark(job)
            run = new_record(cfg, name=args.name, n=last.get("n", 0) + 1, job=job, cwd=cwd, workspace=workspace,
                             brief=brief, model=args.model, effort=args.effort, memory_gb=args.memory_gb,
                             idle_runs=0 if args.release else last.get("idle_runs", 0))
            waiting = gate.admit(path, run)
            try:
                records.append(run)
                data["runs"] = records
                statefile.save(path, data)
            except BaseException:
                if not waiting:
                    _kill_group(run["pid"])
                raise
    except LockTimeout as exc:
        print(f"orchkit: BROKEN super launch: registry lock held, nothing started: {exc}", file=sys.stderr)
        return BROKEN
    except statefile.StateCorrupt as exc:
        print(f"orchkit: BROKEN runs registry: {exc}", file=sys.stderr)
        return BROKEN
    except OSError as exc:
        print(f"orchkit: BROKEN super launch: {exc}", file=sys.stderr)
        return BROKEN
    if run.get("status") == "held":
        print(f"orchkit: super launch refused: {run['name']} is held: {waiting}", file=sys.stderr)
        return REPORT
    if waiting:
        print(f"queued {run['name']}-{run['n']}: {waiting}{gate.queued_note(ctx['repo_root'])}")
    else:
        print(f"launched {run['name']}-{run['n']} pid {run['pid']} session {run['session_id']}")
    return OK
