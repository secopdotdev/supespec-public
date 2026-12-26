"""Post-merge step runner: runs the configured steps in order after a merge.

Step kinds, picked from the keys a step has:
  cleanup = true               hand the branch to the clean-up
  when_idle + cmd              poll the idle command; once it exits 0, run cmd
  wait_http (+ timeout_s)      poll a loopback URL every 2 s until it answers 2xx
  wait_cmd (+ timeout_s)       poll argv every 2 s until it exits 0
  cmd (+ timeout_s)            run argv once, no shell; it is never stopped for taking long, only after 15 min with
                               no new output and no CPU use; timeout_s is the project's own limit on that one run,
                               kept also while no post-merge is watching

Report-only by default: without `--apply` (or `[safety.apply] post_merge`) no step runs, no file is
written and each step prints `would run <name>`. `--dry-run` prints the older `dry-run` lines and also changes nothing.

One line per step, then `post-merge complete: <branch>` once all of them passed. The first FAIL stops the run (exit 2). A step that cannot finish before
the budget ends is PENDING (exit 1) and `--resume` continues from it: a `cmd` still running then keeps running, and
the next run watches the same process and reports its result. Progress is kept per
branch in `post-merge.json`; the file's other keys are never touched. A lock stops two runs
at once (the second prints `busy`, exit 1). Only loopback URLs are ever requested.
"""

import hashlib
import http.client
import importlib
import ipaddress
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from orchkit import BROKEN, OK, REPORT, USAGE, config, stall, statefile

POLL_S = 2.0
IDLE_POLL_S = 10.0
HTTP_TIMEOUT_S = 5.0
ATTEMPT_TIMEOUT_S = 30.0
STEP_STALL_S = 900  # a `cmd` step is stopped only after this long with no new output and no CPU use
DEFAULT_HTTP_WAIT_S = 80
DEFAULT_IDLE_WAIT_S = 1800
TAIL_LINES = 3
USAGE_TEXT = (
    "usage: orchkit post-merge --branch BRANCH [--plan PLAN] [--key KEY] [--apply] [--dry-run] [--resume] [--budget-s N]"
)


def clock() -> float:
    return time.monotonic()


def sleep(seconds: float) -> None:
    time.sleep(seconds)


def loopback_host(host: str) -> bool:
    """True for the name `localhost`, a literal 127.0.0.0/8 address or `::1`; nothing else.

    No name is ever resolved here, so a host that merely starts or ends like a loopback one is refused.
    """
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv4Address):
        return addr in ipaddress.ip_network("127.0.0.0/8")
    return addr == ipaddress.IPv6Address("::1")


def _split_url(url: str):
    """(host, port, path) of an http URL on a loopback host, or ValueError saying why not."""
    parts = urlsplit(url)
    if parts.scheme != "http":
        raise ValueError(f"only http URLs are allowed, got {url!r}")
    host = parts.hostname or ""
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError(f"bad port in {url!r}") from exc
    if not loopback_host(host):
        raise ValueError(f"host {host or '(none)'!r} is not loopback")
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return host, port or 80, path


def _kind(step: dict) -> str:
    """The step's kind, or ValueError for a step with no action or with more than one."""
    has_cmd = bool(step.get("cmd"))
    actions = [
        name for name, present in (
            ("cleanup", step.get("cleanup") is True),
            ("wait_http", "wait_http" in step),
            ("when_idle", "when_idle" in step),
            ("wait_cmd", "wait_cmd" in step),
        ) if present
    ]
    if has_cmd and not actions:
        return "cmd"
    if len(actions) != 1:
        raise ValueError("needs exactly one of cmd, wait_http, when_idle, wait_cmd or cleanup")
    if actions[0] == "when_idle" and not has_cmd:
        raise ValueError("when_idle needs a cmd to run")
    if actions[0] == "wait_cmd" and not step["wait_cmd"]:
        raise ValueError("wait_cmd is empty")
    if has_cmd and actions[0] != "when_idle":
        raise ValueError(f"cmd cannot be combined with {actions[0]}")
    return actions[0]


def _describe(step: dict, kind: str) -> str:
    if kind == "cleanup":
        return "cleanup"
    if kind == "wait_http":
        return f"wait_http {step['wait_http']} timeout {step.get('timeout_s', DEFAULT_HTTP_WAIT_S)}s"
    if kind == "wait_cmd":
        return f"wait_cmd {shlex.join(step['wait_cmd'])} timeout {step.get('timeout_s', DEFAULT_HTTP_WAIT_S)}s"
    if kind == "when_idle":
        wait = step.get("idle_timeout_s", DEFAULT_IDLE_WAIT_S)
        return f"when_idle {shlex.join(step['when_idle'])} then {shlex.join(step['cmd'])} idle timeout {wait}s"
    return f"cmd {shlex.join(step['cmd'])}"


def _validate(steps: list) -> list:
    """Every step's kind, checked before anything runs; ValueError names the step at fault."""
    kinds = []
    for i, step in enumerate(steps):
        name = step.get("name", f"#{i}")
        try:
            kind = _kind(step)
            if kind == "wait_http":
                _split_url(step["wait_http"])
        except ValueError as exc:
            raise ValueError(f"step {name}: {exc}") from exc
        kinds.append(kind)
    return kinds


def _tail(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.strip()][-TAIL_LINES:]


def _runnable(name: str, cwd: str) -> bool:
    if os.sep not in name:
        return shutil.which(name) is not None
    path = os.path.join(cwd, name)
    return os.path.isfile(path) and os.access(path, os.X_OK)


def _tip(cwd: str, branch: str):
    """The commit of the merged branch; None where it cannot be told (no repository, the branch already removed)."""
    try:
        done = subprocess.run(["git", "-C", cwd, "rev-parse", "--verify", "-q", f"refs/heads/{branch}"],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=ATTEMPT_TIMEOUT_S,
                              check=False)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() or None


def _stat(pid: int):
    """(state, start tick) from /proc, or None where it cannot be read."""
    try:
        fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()
        return fields[0], int(fields[19])
    except (OSError, IndexError, ValueError):
        return None


def _alive(job: dict) -> bool:
    try:
        os.kill(job["pid"], 0)
    except OSError:
        return False
    stat = _stat(job["pid"])  # a zombie has ended; another start tick is another process with a reused pid
    return stat is None or (stat[0] != b"Z" and job.get("born") in (None, stat[1]))


def _exit_code(job: dict):
    try:
        return int(Path(job["exit"]).read_text(encoding="ascii"))
    except (OSError, ValueError):
        return None


def _wait(job: dict, proc, seconds: float):
    """The command's exit code once it has one, or None after `seconds` of watching or when it is gone without one."""
    end = time.monotonic() + max(seconds, 0.1)
    while True:
        if proc is not None:
            proc.poll()  # reap our own child, so _alive sees that it has ended
        running = _alive(job)
        code = _exit_code(job)
        if code is not None or not running or time.monotonic() >= end:
            return code
        time.sleep(0.05)


def _end(job: dict, proc) -> None:
    """Stop a command that reached the project's own timeout_s; the wrapper stops what it started."""
    try:
        os.kill(job["pid"], signal.SIGTERM)
    except OSError:
        return
    end = time.monotonic() + stall.GRACE_S * 3
    while _alive(job) and time.monotonic() < end:
        if proc is not None:
            proc.poll()
        time.sleep(0.05)


class Run:
    """One post-merge run: its clock, its budget and the lines it printed."""

    def __init__(self, ctx, args):
        self.cfg = config.fill(ctx["cfg"], plan=args["plan"], key=args["key"])
        self.args = args
        # The project root (the main checkout), even from a worktree, so relative step commands find the project.
        self.cwd = str(getattr(self.cfg, "config_dir", None) or ctx.get("repo_root") or Path.cwd())
        self.state_dir = ctx.get("state_dir")  # only a `cmd` step writes there
        self.started = clock()
        self.deadline = self.started + args["budget_s"]
        self.extra: list[str] = []  # lines a step wants printed under its own line
        self.cleanup_code = OK

    def remaining(self) -> float:
        return self.deadline - clock()

    def _exec(self, argv: list[str], timeout: float):
        """(exit code, output) of one argv run; code None for one that could not run or timed out."""
        try:
            proc = subprocess.run(
                argv, cwd=self.cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                timeout=max(timeout, 0.1), check=False,
            )
        except subprocess.TimeoutExpired:
            return None, "timed out"
        except (OSError, ValueError) as exc:
            return None, f"could not run: {exc}"
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

    def _poll(self, attempt, limit_s: float, wait_s: float, label: str, busy: str):
        """Call attempt() until it returns True; (state, reason). FAIL at limit_s, PENDING at the budget."""
        begun = clock()
        while True:
            if attempt():
                return "ok", ""
            now = clock()
            left = begun + limit_s - now
            if left <= 0:
                return "FAIL", f"{label} {limit_s:g}s"
            wait = min(wait_s, left)
            if now + wait > self.deadline:
                return "PENDING", busy
            sleep(wait)

    def _job_stem(self, name: str) -> Path:
        key = f"{self.args['branch']}\0{name}".encode()
        return Path(self.state_dir) / "post-merge-jobs" / hashlib.sha1(key).hexdigest()[:16]

    def _left_running(self, step):
        """(record, None) to watch the command an earlier run of this step left going, or with --resume to report one that
        has since ended; (None, reason) when an older run of the step, with other code or another command, is still
        going after this run's budget was spent waiting for it; (None, None) when the command has to be started."""
        try:
            job = json.loads(self._job_stem(step["name"]).with_suffix(".json").read_text(encoding="utf-8"))
            alive = _alive(job)
            tip = _tip(self.cwd, self.args["branch"])
            same = job["argv"] == step["cmd"] and (tip is None or job.get("tip") in (None, tip))
            if same and (alive or (self.args["resume"] and _exit_code(job) is not None)):
                return job, None
            if alive:  # never two copies at once, and never an old result for new code: wait for it to end
                if _wait(job, None, self.remaining()) is None and _alive(job):
                    return None, f"an earlier run of this step is still going as process {job['pid']}, resume later"
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None, None

    def _start(self, name: str, argv: list[str], limit_s=None):
        """Start argv in its own session, under the no-progress stop and the step's own timeout_s, so that it outlives
        this run: (proc, record)."""
        stem = self._job_stem(name)
        stem.parent.mkdir(parents=True, exist_ok=True)
        tag = f"{stem.name}-{time.time_ns()}"
        log, done = stem.parent / f"{tag}.log", stem.parent / f"{tag}.exit"
        limit = [] if limit_s is None else ["--limit-s", str(max(0, int(limit_s)))]
        with open(log, "wb") as out:
            proc = subprocess.Popen(
                [sys.executable, "-I", stall.__file__, "--stall-s", str(STEP_STALL_S), *limit, "--exit-file", str(done),
                 "--", *argv],
                cwd=self.cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)
        stat = _stat(proc.pid)
        job = {"pid": proc.pid, "born": stat[1] if stat else None, "argv": argv, "started": time.time(),
               "tip": _tip(self.cwd, self.args["branch"]),
               "log": str(log), "exit": str(done)}
        stem.with_suffix(".json").write_text(json.dumps(job), encoding="utf-8")
        return proc, job

    def step_cmd(self, step):
        """Run the command to its end: the budget only ends this run's watching, never the command."""
        name, argv = step["name"], step["cmd"]
        proc = None
        job, busy = self._left_running(step)
        if busy:
            return "PENDING", busy
        if job is None:
            if self.remaining() <= 0:
                return "PENDING", "budget reached, resume later"
            if not _runnable(argv[0], self.cwd):
                return "FAIL", f"could not run: {argv[0]} is not an executable file"
            proc, job = self._start(name, argv, step.get("timeout_s"))
        own = step.get("timeout_s", float("inf")) - (time.time() - job["started"])  # the project's own limit
        left = self.remaining()
        code = _wait(job, proc, min(own, left))
        if code is None and _alive(job):
            if own > left:
                return "PENDING", "budget reached, still running, resume later"
            code = _wait(job, proc, stall.GRACE_S * 3)  # its wrapper is stopping it at the limit
            if code is None and _alive(job):
                _end(job, proc)
        self._job_stem(name).with_suffix(".json").unlink(missing_ok=True)
        Path(job["exit"]).unlink(missing_ok=True)
        if code == 0:  # a failed run keeps its log, and so does one whose leftover still writes there
            if not set(stall.tree(job["pid"])) - {job["pid"]}:
                Path(job["log"]).unlink(missing_ok=True)
            return "ok", ""
        try:
            out = Path(job["log"]).read_text(encoding="utf-8", errors="replace")
        except OSError:
            out = ""
        self.extra = _tail(out)
        if code is None:
            return "FAIL", "timed out" if own <= left else "ended with no exit status"
        if code == stall.STALL_EXIT and "stall: the command reached its limit" in out:
            return "FAIL", "timed out"
        if code == stall.STALL_EXIT and "stall: the command made no progress" in out:
            return "FAIL", f"made no progress for {STEP_STALL_S}s (no new output, no CPU use)"
        return "FAIL", f"exit {code}"

    def step_wait_cmd(self, step):
        def attempt():
            code, out = self._exec(step["wait_cmd"], min(ATTEMPT_TIMEOUT_S, max(self.remaining(), 0.1)))
            if code != 0:
                self.extra = _tail(out)
            return code == 0

        return self._poll(attempt, step.get("timeout_s", DEFAULT_HTTP_WAIT_S), POLL_S, "timeout",
                          "not ready, resume later")

    def step_wait_http(self, step):
        host, port, path = _split_url(step["wait_http"])

        def attempt():
            conn = http.client.HTTPConnection(host, port, timeout=HTTP_TIMEOUT_S)
            try:
                conn.request("GET", path)
                status = conn.getresponse().status
            except (OSError, http.client.HTTPException):
                return False
            finally:
                conn.close()
            return 200 <= status < 300

        return self._poll(attempt, step.get("timeout_s", DEFAULT_HTTP_WAIT_S), POLL_S, "timeout",
                          "not answering, resume later")

    def step_when_idle(self, step):
        if self._left_running(step) != (None, None):  # idle was already seen and a run of the command is going
            return self.step_cmd(step)

        def attempt():
            code, _ = self._exec(step["when_idle"], min(ATTEMPT_TIMEOUT_S, max(self.remaining(), 0.1)))
            return code == 0

        state, reason = self._poll(
            attempt, step.get("idle_timeout_s", DEFAULT_IDLE_WAIT_S), IDLE_POLL_S, "idle timeout",
            "busy, resume later",
        )
        if state != "ok":
            return state, reason
        return self.step_cmd(step)

    def step_cleanup(self, step):
        try:
            module = importlib.import_module("orchkit.cleanup")
        except ModuleNotFoundError as exc:
            if exc.name == "orchkit.cleanup":
                return "FAIL", "cleanup not built"
            return "FAIL", f"cleanup could not load: {exc}"
        except ImportError as exc:
            return "FAIL", f"cleanup could not load: {exc}"
        if self.remaining() <= 0:
            return "PENDING", "budget reached, resume later"
        try:
            lines, code = module.plan_and_apply(self.cfg, self.args["branch"], self.args["plan"], self.args["key"],
                                                None, budget_s=self.remaining())
        except Exception as exc:
            return "FAIL", f"cleanup {type(exc).__name__}: {' '.join(str(exc).split())}"
        self.extra = [str(ln) for ln in lines]
        if getattr(lines, "out_of_budget", False):
            return "PENDING", "budget used up before cleanup finished, resume later"
        if code in (OK, REPORT):
            self.cleanup_code = max(self.cleanup_code, code)
            return "ok", ""
        return "FAIL", f"cleanup exit {code}"

    def run_step(self, step, kind):
        return getattr(self, "step_" + kind)(step)


def _parse(argv: list[str], default_budget: int):
    args = {"branch": None, "plan": None, "key": None, "dry_run": False, "resume": False, "apply": False,
            "budget_s": default_budget}
    values = {"--branch": "branch", "--plan": "plan", "--key": "key", "--budget-s": "budget_s"}
    i = 0
    while i < len(argv):
        arg = argv[i]
        name, eq, inline = arg.partition("=")
        if arg == "--dry-run":
            args["dry_run"] = True
        elif arg == "--resume":
            args["resume"] = True
        elif arg == "--apply":
            args["apply"] = True
        elif name in values:
            if eq:
                value = inline
            elif i + 1 < len(argv):
                i += 1
                value = argv[i]
            else:
                raise ValueError(f"{name} needs a value")
            if name == "--budget-s":
                if not value.isdigit() or int(value) <= 0:
                    raise ValueError(f"--budget-s must be a whole number above 0, got {value!r}")
                value = int(value)
            elif not value and name in ("--plan", "--key"):
                raise ValueError(f"{name} needs a value")  # empty would widen the clean-up's scratch globs
            args[values[name]] = value
        else:
            raise ValueError(f"unknown argument {arg!r}")
        i += 1
    if not args["branch"]:
        raise ValueError("--branch is required")
    return args


def _save(path, branch: str, status: str, pending, steps: dict) -> None:
    """Write this branch's record, re-reading the file so that other writers' changes stay."""
    data = statefile.load(path)
    branches = data.setdefault("branches", {})
    if not isinstance(branches, dict):
        raise statefile.StateCorrupt(f"{path}: branches is not an object")
    branches[branch] = {"status": status, "pending_step": pending, "steps": dict(steps)}
    statefile.save(path, data)


def main(argv, ctx) -> int:
    try:
        args = _parse(list(argv), int(ctx.get("budget_s") or 160))
    except ValueError as exc:
        print(f"orchkit: post-merge: {exc}\n{USAGE_TEXT}", file=sys.stderr)
        return USAGE
    run = Run(ctx, args)
    steps = list(run.cfg["post_merge"]["steps"])
    try:
        kinds = _validate(steps)
    except ValueError as exc:
        print(f"orchkit: BROKEN post-merge: {exc}", file=sys.stderr)
        return BROKEN
    record_file = Path(ctx["state_dir"]) / "post-merge.json"
    report_only = not (args["apply"] or config.apply_enabled(run.cfg, "post_merge"))
    if args["dry_run"] or report_only:
        try:
            done = _done_steps(record_file, args["branch"]) if args["resume"] else set()
        except statefile.StateCorrupt as exc:
            print(f"orchkit: BROKEN post-merge: {exc}", file=sys.stderr)
            return BROKEN
        for step, kind in zip(steps, kinds):
            note = " (done, skipped on resume)" if step["name"] in done else ""
            word = "dry-run" if args["dry_run"] else "would run"
            print(f"{word} {step['name']}: {_describe(step, kind)}{note}")
        if report_only and not args["dry_run"]:
            print("report only: nothing was run; pass --apply (or set [safety.apply] post_merge) to run the steps")
        return OK
    try:
        with statefile.locked(record_file, nonblocking=True):
            return _locked_run(run, args, steps, kinds, record_file)
    except statefile.Busy:
        print("busy: another post-merge run holds the lock")
        return REPORT
    except statefile.StateCorrupt as exc:
        print(f"orchkit: BROKEN post-merge: {exc}", file=sys.stderr)
        return BROKEN


def _branch_record(record_file, branch) -> dict:
    branches = statefile.load(record_file).get("branches", {})
    if not isinstance(branches, dict):
        raise statefile.StateCorrupt(f"{record_file}: branches is not an object")
    record = branches.get(branch, {})
    return record if isinstance(record, dict) else {}


def _done_steps(record_file, branch) -> set:
    steps = _branch_record(record_file, branch).get("steps")
    if not isinstance(steps, dict):
        return set()
    return {name for name, state in steps.items() if state == "ok"}


def _locked_run(run, args, steps, kinds, record_file) -> int:
    branch = args["branch"]
    names = [s["name"] for s in steps]
    done = _done_steps(record_file, branch) if args["resume"] else set()
    done &= set(names)
    states = {n: "ok" for n in names if n in done}
    for index, (step, kind) in enumerate(zip(steps, kinds)):
        name = step["name"]
        if name in done:
            print(f"skip {name} (done)")
            continue
        _save(record_file, branch, "pending", name, states)
        began = clock()
        run.extra = []
        state, reason = run.run_step(step, kind)
        took = clock() - began
        states[name] = state
        if state == "ok":
            print(f"ok {name} {took:.1f}s")
        elif state == "PENDING":
            print(f"PENDING {name} ({reason})")
        else:
            print(f"FAIL {name} {reason}")
        for line in run.extra:
            print(f"  {line}")
        if state == "PENDING":
            _save(record_file, branch, "pending", name, states)
            return REPORT
        if state == "FAIL":
            _save(record_file, branch, "failed", name, states)
            return BROKEN
        later = next((n for n in names[index + 1:] if n not in done), None)
        _save(record_file, branch, "pending" if later else "ok", later, states)
    _save(record_file, branch, "ok", None, states)
    print(f"post-merge complete: {branch}")  # the only proof that the run was not stopped part way
    return run.cleanup_code
