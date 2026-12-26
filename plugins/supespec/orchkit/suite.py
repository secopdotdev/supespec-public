"""`orchkit suite [--base REF] [--flakes FILE] [--timeout S] [--solo-timeout S] -- CMD...`

Run a pytest command once, re-run each failed node alone, re-run the nodes that still fail on the
merge base in a temporary detached worktree, and print one line per node: FLAKE (passes alone),
PRE-EXISTING (also fails on the base) or NEW (fails alone and passes on the base). Exit 1 only
when a NEW exists; 2 when the run cannot be read (a first-run exit other than 0 or 1, no pytest summary,
a stopped-early run, a node never measured, or a run stopped for making no progress); 64 for usage. Any doubt
is NEW or BROKEN. No run has a total time limit: --timeout and --solo-timeout are how long a run may go with no
new output and no CPU use before it is stopped. With `[suite] remote_host` set, the first whole run is on that test VM.
"""

import importlib.util
import math
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from orchkit import BROKEN, OK, REPORT, USAGE, config, integration, stall
from orchkit.checks import disk_budget

KILL_AFTER_S = 60
GIT_TIMEOUT_S = 60
USAGE_TEXT = "usage: orchkit suite [--base REF] [--flakes FILE] [--timeout SECONDS] [--solo-timeout SECONDS] -- CMD..."
FAILED = re.compile(r"^(?:FAILED|ERROR) (.+?)(?: - .*)?\s*$", re.M)
SUMMARY_HEADER = re.compile(r"^=+ short test summary info =+$", re.M)
SUMMARY = re.compile(r"^(?:\d+ (?:passed|failed|error|skipped|warning|xfailed|xpassed|deselected)|no tests ran|=+ .*(?:passed|failed|error|no tests ran).* =+$)", re.M)
NOT_FOUND_EXITS = (4, 5)
KILLED_EXITS = (137, -9)  # SIGKILL: 128 + 9 through a shell, -9 straight from the kernel (an out-of-memory kill)
ERROR_BLOCK_LINES = 40
AWAIT_AGAIN = 75  # await.py: the run is still going, run the same command again
REMOTE_ERROR_EXITS = (69, 75)  # the remote script's own exit line: setup failed or signalled, or it could not start
PROFILES_PATH = Path(__file__).resolve().parent.parent / "scripts" / "runner_profiles.py"
_PROFILES = False  # False: not loaded yet; None: the file could not be loaded
TERM_GRACE_S = 5
SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
# pytest options that take a separate value, so the value is kept with the option when the solo command is built
VALUE_OPTS = {"-c", "-p", "-o", "-k", "-m", "-W", "--rootdir", "--confcutdir", "--ignore", "--ignore-glob", "--junitxml",
              "--basetemp", "--deselect", "--durations", "--maxfail", "--tb", "--import-mode", "--log-level", "--color",
              "--override-ini", "--ds"}
XDIST_VALUE_OPTS = {"-n", "--numprocesses", "--dist"}
FULL_SUMMARY = "-rfE"  # errors stay listed in the short summary, whatever `-r` the command or its addopts set
SOLO_TAIL = ["-q", "-p", "no:cacheprovider", FULL_SUMMARY]
# options that make pytest stop before the whole suite ran; the suite verb needs every failure
EARLY_STOP = {"-x", "--exitfirst", "--sw", "--stepwise", "--stepwise-skip", "--sw-skip", "--maxfail"}
SHORT_VALUE_OPTS = "kmpcoWnr"
CANARY_MODULE = "_orchkit_suite_canary"
# Loaded into every base run through PYTEST_PLUGINS. At session end it writes CLEAN, or LEAK and one line per
# place this very pytest process took code or config from a tree of the repository outside the base worktree.
# It runs on the project's interpreter, so it keeps to old syntax and the standard library.
CANARY_SOURCE = '''"""orchkit suite: records where this base run's code and config came from."""
import json
import os
import sys

_OUT = os.environ.pop("ORCHKIT_SUITE_CANARY_OUT", None)  # a child process of the run never overwrites it
_BASE = os.environ.get("ORCHKIT_SUITE_BASE", "")
_TREES = [t for t in os.environ.get("ORCHKIT_SUITE_TREES", "").split(os.pathsep) if t]


def _under(path, roots):
    return any(path == r or path.startswith(r.rstrip(os.sep) + os.sep) for r in roots)


def pytest_sessionfinish(session):
    if not _OUT:
        return
    trees = [os.path.realpath(t) for t in _TREES]
    skip = [os.path.realpath(_BASE)] + [os.path.join(t, ".scratch") for t in trees]
    prefixes = [os.path.realpath(p) for p in set([sys.prefix, sys.exec_prefix, sys.base_prefix, sys.base_exec_prefix])]
    found = []

    def check(what, path, prefix_ok=True):
        if not isinstance(path, str):
            return
        real = os.path.realpath(path or os.getcwd())
        if not _under(real, trees) or _under(real, skip) or (prefix_ok and _under(real, prefixes)):
            return
        found.append("%s %s" % (what, path))

    for entry in list(sys.path):
        check("sys.path", entry)
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if entry:
            check("PATH", entry)
    for name, mod in list(sys.modules.items()):
        check("module " + name, getattr(mod, "__file__", None))
        try:
            more = list(getattr(mod, "__path__", None) or [])
        except Exception:
            more = []
        for entry in more:
            check("module " + name, entry)
    if not hasattr(session.config, "inipath"):  # pytest before 6.1: the config file cannot be checked, so the run is not trusted
        found.append("config not checked")
    elif session.config.inipath is not None:
        check("config", str(session.config.inipath), prefix_ok=False)
    try:
        from importlib import metadata
        from urllib.parse import unquote, urlparse
        for dist in metadata.distributions():
            raw = dist.read_text("direct_url.json")
            url = json.loads(raw).get("url", "") if raw else ""
            if url.startswith("file:"):
                check("distribution " + str(dist.metadata["Name"]), unquote(urlparse(url).path), prefix_ok=False)
    except Exception as exc:
        found.append("distributions unreadable: %r" % (exc,))
    with open(_OUT, "w") as fh:
        fh.write("\\n".join(["LEAK"] + found) if found else "CLEAN")
'''


class _Usage(Exception):
    pass


class _Interrupted(BaseException):
    """A termination signal arrived; BaseException so no `except Exception` swallows it."""

    def __init__(self, signum):
        super().__init__(signum)
        self.signum = signum


class _Broken(RuntimeError):
    """A BROKEN reason that is printed as is."""


def _on_signal(signum, _frame):
    raise _Interrupted(signum)


def _kill_group(proc):
    """TERM the child's process group, KILL it after a short grace (and any survivors of the leader)."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        pass
    try:
        proc.wait(timeout=TERM_GRACE_S)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass
    try:
        proc.wait(timeout=TERM_GRACE_S)
    except subprocess.TimeoutExpired:
        pass
    if proc.stdout:
        proc.stdout.close()


def _failed_nodes(out):
    """Node ids from the first "short test summary info" header on: a captured `ERROR  logger:...` log record
    above it is not one. The first, because a full failure message in the summary (CI, -vv) may repeat the header
    and the earlier nodes must stay; an extra id costs at most a BROKEN or NEW. No header, no ids."""
    first = SUMMARY_HEADER.search(out)
    return FAILED.findall(out, first.end()) if first else []


def _run(argv, cwd, stall_s, env=None):
    """(returncode, output, stalled). The run's total time is no limit: it is stopped only when it made no progress
    (no new output and no CPU use) for stall_s seconds, with SIGTERM and then SIGKILL after KILL_AFTER_S."""
    try:
        proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, start_new_session=True, env=env)
    except OSError as exc:
        return 127, f"cannot start {argv[0]}: {exc}", False
    chunks = []
    try:
        stalled = stall.follow(proc, stall_s, lambda _name, data: chunks.append(data), grace_s=KILL_AFTER_S)
    except BaseException:  # a signal or an error: never leave the child running
        _kill_group(proc)
        raise
    proc.stdout.close()
    code = -9 if proc.returncode is None else proc.returncode
    return code, b"".join(chunks).decode(errors="replace"), stalled


def _git(argv, cwd):
    try:
        proc = subprocess.run(["git", *argv], cwd=cwd, capture_output=True, timeout=GIT_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, f"git {argv[0]}: {exc}"
    return proc.returncode, (proc.stdout + proc.stderr).decode(errors="replace").strip()


def _parse(argv, cfg):
    opts = {"base": None, "flakes": cfg["suite"]["flakes"], "timeout": cfg["suite"]["timeout_s"],
            "solo": cfg["suite"]["solo_timeout_s"]}
    names = {"--base": "base", "--flakes": "flakes", "--timeout": "timeout", "--solo-timeout": "solo"}
    i = 0
    while i < len(argv) and argv[i] != "--":
        flag = argv[i]
        if flag not in names or i + 1 >= len(argv):
            raise _Usage(f"bad or incomplete argument {flag!r}")
        value = argv[i + 1]
        if flag in ("--timeout", "--solo-timeout"):
            if not re.fullmatch(r"[0-9]+", value) or int(value) <= 0:
                raise _Usage(f"{flag} must be a whole number of seconds above 0, got {value!r}")
            value = int(value)
        opts[names[flag]] = value
        i += 2
    if i >= len(argv):
        raise _Usage("missing `--` before the command")
    cmd = argv[i + 1:]
    if not cmd:
        raise _Usage("missing command after `--`")
    return opts, cmd


def _pytest_index(cmd):
    for i, item in enumerate(cmd):
        if os.path.basename(item) in ("pytest", "py.test"):
            return i
    return None


def _with_full_summary(cmd, idx):
    """CMD with FULL_SUMMARY as its last option: before a `--` after the pytest invocation, else at the end."""
    end = cmd.index("--", idx + 1) if "--" in cmd[idx + 1:] else len(cmd)
    return [*cmd[:end], FULL_SUMMARY, *cmd[end:]]


def _solo_head(cmd, idx, cwd):
    """CMD up to the pytest invocation, then its options: not the positional targets (a `::` item or an
    existing path) and not the xdist options with their values."""
    head = list(cmd[: idx + 1])
    items = cmd[idx + 1:]
    i = 0
    while i < len(items):
        item = items[i]
        if item in XDIST_VALUE_OPTS:
            i += 2
            continue
        if item.startswith(("--numprocesses=", "--dist=")) or re.fullmatch(r"-n\w+", item):
            i += 1
            continue
        if item in VALUE_OPTS and i + 1 < len(items):
            head += items[i:i + 2]
            i += 2
            continue
        if not item.startswith("-") and ("::" in item or (cwd / item).exists()):
            i += 1
            continue
        head.append(item)
        i += 1
    return head


def _early_stop_flag(cmd, idx):
    """The first option after the pytest invocation that stops the run early, else None."""
    items = cmd[idx + 1:]
    i = 0
    while i < len(items):
        item = items[i]
        if item == "--":
            break
        name = item.split("=", 1)[0]
        if name in EARLY_STOP:
            return item
        if item in VALUE_OPTS or item in XDIST_VALUE_OPTS:
            i += 2
            continue
        if re.fullmatch(r"-[A-Za-z]+", item):  # a cluster such as -xq: read left to right, a value letter ends it
            for letter in item[1:]:
                if letter in SHORT_VALUE_OPTS:
                    break
                if letter == "x":
                    return item
        i += 1
    return None


def _xdist_active(solo_head, cwd):
    """Is xdist loaded in this pytest run? Ask the run's own command: `--help` lists `--numprocesses` only then,
    whatever its interpreter, and after its `-p no:xdist`, ini addopts and PYTEST_* variables. Then the solo
    command says `-n 0` (a project may carry `-n N` in addopts), else `-p no:xdist`."""
    code, out, stalled = _run([*solo_head, "-p", "no:cacheprovider", "--help"], cwd, 60)
    return code == 0 and not stalled and "--numprocesses" in out


def _under(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root + os.sep)


def _base_env(head_root, base_root):
    """The environment for the base run: each PYTHONPATH entry under the head's tree points at the base worktree."""
    env = dict(os.environ)
    entries = env.get("PYTHONPATH")
    if not entries:
        return env
    out = []
    for entry in entries.split(os.pathsep):
        if entry and os.path.isabs(entry) and _under(entry, head_root):
            rel = os.path.relpath(os.path.realpath(entry), os.path.realpath(head_root))
            entry = str(Path(base_root) / rel) if rel != "." else str(base_root)
        out.append(entry)
    env["PYTHONPATH"] = os.pathsep.join(out)
    return env


def _trees(cwd, head_root, root):
    """Every working tree of the repository: code under any of them, outside the base worktree, is not base code."""
    code, out = _git(["worktree", "list", "--porcelain"], cwd)
    found = {str(head_root), str(root)}
    if code == 0:
        found.update(ln[len("worktree "):] for ln in out.splitlines() if ln.startswith("worktree "))
    return sorted(found)


def _canary_env(env, canary, base_root, trees):
    env = dict(env)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(canary), env.get("PYTHONPATH")) if p)
    env["PYTEST_PLUGINS"] = ",".join(p for p in (CANARY_MODULE, env.get("PYTEST_PLUGINS")) if p)
    env["ORCHKIT_SUITE_BASE"] = str(base_root)
    env["ORCHKIT_SUITE_TREES"] = os.pathsep.join(trees)
    return env


def _canary_says(report):
    """None when the canary never wrote (the run was not observed), else the list of leaks (empty when clean)."""
    try:
        lines = Path(report).read_text(errors="replace").splitlines()
    except OSError:
        return None
    if lines == ["CLEAN"]:
        return []
    return lines[1:] or ["unreadable canary report"] if lines[:1] == ["LEAK"] else None


def _known(path):
    lines = []
    for raw in Path(path).read_text(errors="replace").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            lines.append(line)
    return lines


def _over_budget(ctx):
    sub = {"cfg": ctx["cfg"], "repo_root": ctx["repo_root"], "meta": {}, "remaining": lambda: 1e9}
    found = disk_budget.run(sub)
    return [text for key, text in found.items() if key != "/unmeasured"]


def _base_ref(opts, ctx, cwd):
    if opts["base"]:
        return opts["base"]
    try:
        resolved = integration.resolve(str(ctx["repo_root"]), ctx["cfg"])
    except (config.ConfigError, RuntimeError) as exc:
        raise RuntimeError(f"cannot find the integration branch: {exc}") from exc
    code, out = _git(["merge-base", "HEAD", resolved.ref], cwd)
    if code != 0:
        raise RuntimeError(f"git merge-base HEAD {resolved.ref} failed: {out}")
    return out.splitlines()[0]


def _refuse_dirty_head(base, cwd):
    """When the base is HEAD itself, a clean tree is a fair comparison; uncommitted changes are not."""
    code_b, sha_b = _git(["rev-parse", "--verify", "-q", f"{base}^{{commit}}"], cwd)
    code_h, sha_h = _git(["rev-parse", "HEAD"], cwd)
    if code_b != 0 or code_h != 0 or sha_b != sha_h:
        return
    code, status = _git(["status", "--porcelain"], cwd)
    dirty = [ln for ln in status.splitlines() if not ln[3:].startswith(".scratch/")] if code == 0 else []
    if dirty:
        raise _Broken("suite: base is HEAD and the tree has uncommitted changes; commit them or pass --base")


def _remove_worktree(root, path):
    _git(["worktree", "remove", "--force", str(path)], root)
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
    _git(["worktree", "prune"], root)
    try:
        path.parent.rmdir()
    except OSError:
        pass


def _not_remote(why):
    print(f"suite: not on the test VM, running here: {why}", file=sys.stderr)
    return None


def _remote_run(host, cmd, cwd):
    """The first whole run on the test VM through ~/.claude/tools/remote_suite.py and the await.py line it prints:
    (exit code, run log), or None, with the reason printed, when the run has to happen here. An exit line with the
    suite's own status is its result. No time limit: the remote tool ends a run that stops making progress."""
    script = Path.home() / ".claude" / "tools" / "remote_suite.py"
    if not script.is_file():
        return _not_remote(f"no {script.name} in ~/.claude/tools")
    code_h, sha = _git(["rev-parse", "HEAD"], cwd)
    code_p, prefix = _git(["rev-parse", "--show-prefix"], cwd)
    code_s, status = _git(["status", "--porcelain", "--untracked-files=normal", "--no-renames"], cwd)
    if code_h or code_p or code_s:
        return _not_remote("git cannot read the tree")
    if any(not ln[3:].startswith(".scratch/") for ln in status.splitlines()):
        return _not_remote("the tree has uncommitted changes")
    line = shlex.join(cmd)
    if prefix:
        line = f"cd {shlex.quote(prefix)} && {line}"
    code, out, _ = _run([sys.executable, str(script), "run", "--host", host, "--sha", sha, "--", "bash", "-c", line],
                        cwd, math.inf)
    try:
        wait = next(args for args in (shlex.split(ln) for ln in out.splitlines() if "--done-regex" in ln)
                    if "--file" in args)
        exit_file, log, done = (wait[wait.index(flag) + 1] for flag in ("--file", "--log", "--done-regex"))
        done = re.compile(done)
    except (StopIteration, ValueError, IndexError, re.error):
        tail = " | ".join(ln for ln in out.splitlines()[-3:] if ln.strip())
        return _not_remote(f"remote_suite.py exit {code} without an await command: {tail}")
    print(f"suite: first run on {host}, log {log}", file=sys.stderr, flush=True)
    while True:
        code, said, _ = _run(wait, cwd, math.inf)
        try:
            found = next(filter(done.search, Path(exit_file).read_text(errors="replace").splitlines()), None)
            if found:
                status_line = re.match(r"EXIT=([0-9]+)", found)
                text = Path(log).read_text(errors="replace")
                break
        except OSError as exc:
            if code != AWAIT_AGAIN:
                return _not_remote(f"cannot read the run's files: {exc}")
        if code != AWAIT_AGAIN:
            return _not_remote(f"no exit line, the wait ended with exit {code}: {said.strip()[-200:]}")
    if not status_line or int(status_line[1]) in REMOTE_ERROR_EXITS:
        return _not_remote(f"the run ended without a result: exit {status_line[1] if status_line else found}")
    return int(status_line[1]), text


def main(argv, ctx) -> int:
    old = {}
    for sig in SIGNALS:
        try:
            old[sig] = signal.signal(sig, _on_signal)
        except ValueError:  # not the main thread: the caller owns the signals
            break
    try:
        return _main(argv, ctx)
    except _Interrupted as exc:
        print(f"suite: interrupted by signal {exc.signum}", file=sys.stderr)
        return 128 + exc.signum
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)


def _main(argv, ctx) -> int:
    cfg = ctx["cfg"]
    try:
        opts, cmd = _parse(argv, cfg)
    except _Usage as exc:
        print(f"orchkit suite: {exc}\n{USAGE_TEXT}", file=sys.stderr)
        return USAGE
    idx = _pytest_index(cmd)
    if idx is None:
        print("orchkit suite: suite needs a pytest command", file=sys.stderr)
        return USAGE
    flag = _early_stop_flag(cmd, idx)
    if flag:
        print(f"suite: CMD stops early ({flag}); suite needs the whole run", file=sys.stderr)
        return USAGE
    flakes = []
    if opts["flakes"]:
        try:
            flakes = _known(opts["flakes"])
        except OSError as exc:
            print(f"orchkit suite: cannot read the flakes file: {exc}", file=sys.stderr)
            return BROKEN
    cwd = Path.cwd()
    first = _with_full_summary(cmd, idx)
    host = cfg["suite"]["remote_host"]
    remote = _remote_run(host, first, cwd) if host else None
    if remote is None:
        code, out, stalled = _run(first, cwd, opts["timeout"])
    else:
        (code, out), stalled = remote, False
    pattern = ((cfg.get("red_run") or {}).get("pattern")) or None
    if stalled:
        print(f"suite: BROKEN, the run made no progress for {opts['timeout']}s (no new output, no CPU use) "
              f"and was stopped", file=sys.stderr)
        _print_run(out, pattern)
        return BROKEN
    if code in KILLED_EXITS:
        print(f"suite: BROKEN, killed (memory cap?): exit {code}", file=sys.stderr)
        _print_run(out, pattern)
        return BROKEN
    nodes = list(dict.fromkeys(_failed_nodes(out)))
    if code not in (0, 1):
        why = ("no tests were collected: exit 5" if code == 5
               else f"interrupted, internal error or usage error: exit {code}")
        return _broken_first_run(why, out, pattern)
    if re.search(r"stopping after \d+ failures?", out):
        return _broken_first_run("the run stopped early (pytest `stopping after` line); suite needs the whole run", out, pattern)
    if code == 0 and nodes:
        return _broken_first_run("exit 0 but FAILED or ERROR lines in the output", out, pattern)
    if code != 0 and (not SUMMARY.search(out) or not nodes):
        why = "no pytest summary line" if not SUMMARY.search(out) else "no FAILED or ERROR node ids"
        return _broken_first_run(f"the command exited {code} with {why}", out, pattern)
    if not nodes:
        print("GREEN")
        print("suite: 0 failed first run, 0 flake, 0 pre-existing, 0 new")
        return OK
    solo_head = _solo_head(cmd, idx, cwd)
    solo_tail = [*SOLO_TAIL, "-n", "0"] if _xdist_active(solo_head, cwd) else [*SOLO_TAIL, "-p", "no:xdist"]
    klass = {}
    still = []
    for node in nodes:
        scode, _, solo_stalled = _run([*solo_head, node, *solo_tail], cwd, opts["solo"])
        if not solo_stalled and scode not in (0, 1):  # exit 2, 3, 4, 5, 127 or a signal: the node was never measured
            print(f"suite: BROKEN, the head solo run of {node} exited {scode} (interrupted, internal error or usage "
                  f"error: the node was never measured)", file=sys.stderr)
            return BROKEN
        if scode == 0:
            klass[node] = "FLAKE (known)" if any(node.startswith(k) for k in flakes) else "FLAKE"
        else:
            still.append(node)
    if still:
        try:
            _classify_on_base(still, klass, (cmd, idx, solo_head, solo_tail), opts, ctx, cwd)
        except RuntimeError as exc:
            print(str(exc) if isinstance(exc, _Broken) else f"suite: BROKEN, {exc}", file=sys.stderr)
            return BROKEN
    for node in nodes:
        word, _, reason = klass[node].partition(" ")
        print(f"{word} {node}" + (f" {reason}" if reason else ""))
    count = {w: sum(1 for v in klass.values() if v.split(" ")[0] == w) for w in ("FLAKE", "PRE-EXISTING", "NEW")}
    print(f"suite: {len(nodes)} failed first run, {count['FLAKE']} flake, {count['PRE-EXISTING']} pre-existing, {count['NEW']} new")
    return REPORT if count["NEW"] else OK


def _broken_first_run(why, out, pattern=None):
    print(f"suite: BROKEN, {why}", file=sys.stderr)
    _print_run(out, pattern)
    return BROKEN


def _profiles():
    """The shared runner reader (scripts/runner_profiles.py), loaded by path: `python3 -I` leaves the scripts
    directory off `sys.path`. None when it cannot be loaded, so a BROKEN run still prints its last lines."""
    global _PROFILES
    if _PROFILES is False:
        try:
            spec = importlib.util.spec_from_file_location("runner_profiles", PROFILES_PATH)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = mod
            spec.loader.exec_module(mod)
            _PROFILES = mod
        except (OSError, ImportError, AttributeError, SyntaxError):
            sys.modules.pop("runner_profiles", None)
            _PROFILES = None
    return _PROFILES


def _print_run(out, pattern=None):
    """On stderr, what a run that cannot be judged printed: its pass and fail counts and its first error block
    (at most ERROR_BLOCK_LINES lines), read by the runner profiles, else the project's `[red_run] pattern`,
    else a bounded tail. Solo and base re-runs stay pytest-only (their node ids are pytest's)."""
    profiles = _profiles()
    if profiles is None:
        print(f"NOTE: the runner reader {PROFILES_PATH.name} could not be loaded; printing the last lines of the run instead", file=sys.stderr)
        tail = " | ".join(ln for ln in out.splitlines()[-3:] if ln.strip())
        if tail:
            print(f"suite: last output: {tail}", file=sys.stderr)
        return
    read = profiles.read_run(out, pattern, ERROR_BLOCK_LINES)
    seen = [f"{n} {word}" for n, word in ((read.passed, "passed"), (read.failed, "failed")) if n is not None]
    if seen:
        print(f"suite: counts seen: {', '.join(seen)} ({read.runner})", file=sys.stderr)
    if read.error_block:
        print("suite: output (bounded):" if read.is_tail else "suite: first error block:", file=sys.stderr)
        for line in read.error_block:
            print(f"    {line}", file=sys.stderr)


def _classify_on_base(still, klass, solo, opts, ctx, cwd):
    _cmd, _idx, solo_head, solo_tail = solo
    over = _over_budget(ctx)
    if over:
        for node in still:
            klass[node] = "NEW (base not checked: disk budget)"
        return
    base = _base_ref(opts, ctx, cwd)
    _refuse_dirty_head(base, cwd)
    root = Path(ctx["repo_root"])
    path = root / ".scratch" / "orchkit-suite" / f"{os.getpid()}-{int(time.time())}"
    canary = path.parent / f"{path.name}-canary"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        code, msg = _git(["worktree", "add", "--detach", str(path), base], cwd)
        if code != 0:
            raise RuntimeError(f"git worktree add {base} failed: {msg}")
        _, prefix = _git(["rev-parse", "--show-prefix"], cwd)
        where = path / prefix if prefix else path
        code, top = _git(["rev-parse", "--show-toplevel"], cwd)
        head_root = top if code == 0 and top else root
        canary.mkdir()
        (canary / f"{CANARY_MODULE}.py").write_text(CANARY_SOURCE)
        env = _canary_env(_base_env(head_root, path), canary, path, _trees(cwd, head_root, root))
        for n, node in enumerate(still):
            report = canary / f"{n}.txt"
            env["ORCHKIT_SUITE_CANARY_OUT"] = str(report)
            scode, out, stalled = _run([*solo_head, node, *solo_tail], where, opts["solo"], env)
            seen = _canary_says(report)
            if stalled:
                klass[node] = "NEW (base run made no progress)"
            elif scode == 0:  # it passed on the base: a FAILED line in the output is then printed text
                klass[node] = "NEW"
            elif node in _failed_nodes(out) and seen is None:
                klass[node] = "NEW (base run not observed: the import check did not run)"
            elif node in _failed_nodes(out) and seen:
                klass[node] = f"NEW (base run imported head code: {seen[0]})"
            elif node in _failed_nodes(out):  # its own failure line, in a run the canary saw clean
                klass[node] = "PRE-EXISTING"
            elif scode in NOT_FOUND_EXITS:  # pytest exit 4 or 5: the node is not on the base, so head added it
                klass[node] = "NEW (not on base)"
            else:
                klass[node] = f"NEW (base run unreadable: exit {scode})"
    finally:
        shutil.rmtree(canary, ignore_errors=True)
        _remove_worktree(cwd, path)
