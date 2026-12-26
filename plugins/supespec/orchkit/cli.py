"""Command line: global flags, the lazy subcommand table, dispatch."""

import contextlib
import importlib
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

from orchkit import BROKEN, OK, USAGE, config, paths

DEFAULT_BUDGET_S = 160
MAX_BUDGET_S = 170

# Each module exposes main(argv: list[str], ctx: dict) -> int; its return value is the exit code.
# For `super`, argv starts at the verb.
DISPATCH = {
    "sweep": "orchkit.sweep",
    "post-merge": "orchkit.postmerge",
    "cleanup": "orchkit.cleanup",
    "state": "orchkit.statemd",
    "classify": "orchkit.classify",
    "auditpkg": "orchkit.auditpkg",
    "measure": "orchkit.measure",
    "procs": "orchkit.keep",
    "agent": "orchkit.finished",
    "warn": "orchkit.warn",
    "finding": "orchkit.ledger",
    "slot": "orchkit.parallel",
    "merge-lock": "orchkit.parallel",
    "waves": "orchkit.parallel",
    "pins": "orchkit.parallel",
    "ledger": "orchkit.ledgerview",
    "progress": "orchkit.progress",
    "spend": "orchkit.spend",
    "wait": "orchkit.wait",
    "wait-pid": "orchkit.wait",
    "suite": "orchkit.suite",
    "super launch": "orchkit.supervisor",
    "super status": "orchkit.supervisor_status",
    "super resume": "orchkit.supervisor_status",
    "super stop": "orchkit.supervisor_status",
    "super watch": "orchkit.supervisor_watch",
    "super supervise": "orchkit.supervisor_watch",
    "super tick": "orchkit.supervisor_watch",
    "super pause-all": "orchkit.gate",
    "super resume-all": "orchkit.gate",
    "super timer": "orchkit.gate",
    "super admit": "orchkit.gate",
    "super ready": "orchkit.foreman_batch",
    "new": "orchkit.layout_new",
    "layout check": "orchkit.layout_check",
    "layout migrate": "orchkit.layout_migrate",
    "layout map": "orchkit.layout",
    "links table": "orchkit.doclinks",
    "links stamp": "orchkit.doclinks",
    "links check": "orchkit.doclinks",
}

COMMANDS = ["sweep", "post-merge", "cleanup", "super", "state", "classify", "auditpkg", "measure", "procs", "agent", "warn", "finding", "wait", "wait-pid", "slot", "merge-lock", "waves", "pins", "ledger", "progress", "spend", "suite", "new", "layout", "links"]
# Verbs that keep state under `state_dir`: only they create it. The rest (read-only checks, the hook
# readers, `agent finished`, `wait`) must work from a folder they cannot write to and leave nothing behind.
STATE_COMMANDS = {"sweep", "post-merge", "cleanup", "super", "slot", "merge-lock"}
# A verb whose entry point is not `main` (its module serves more than one verb).
ENTRY_POINTS = {"wait-pid": "main_pid"}
LAYOUT_VERBS = ["check", "migrate", "map"]
LINKS_VERBS = ["table", "stamp", "check"]
# These judge or write the tree the cwd is in, so that tree's own config file wins over the main checkout's.
TREE_COMMANDS = {"new", "layout"}
# These read the tree's own config themselves: a project file orchkit cannot load does not stop them.
CONFIG_OPTIONAL = {"layout migrate", "layout map", "links table", "links stamp", "links check"}
SUPER_VERBS = ["launch", "status", "resume", "stop", "watch", "supervise", "tick", "pause-all", "resume-all",
               "timer", "admit", "ready"]

HELP = """usage: orchkit [--budget-s SECONDS] [--config FILE] <command> [args]

commands:
  sweep       controller sweep: what needs attention now
  post-merge  steps to run after a merge
  cleanup     remove merged branches and worktrees
  super       launch, status, resume, stop, watch, supervise supervised runs; tick, pause-all, resume-all, timer, admit, ready
  state       plan state file: init, check, live
  classify    risk rubric and mechanical-edit classifier
  auditpkg    branch auditor packages
  measure     transcript token counts
  procs       keep list for the sweep's process check: keep, list, drop
  agent       finish check for an agent role: finished
  warn        record a relay sent or its ack, post one to a socket: sent, ack, post, list
  finding     check a finding id from an ORCHKIT message before acting: show, next
  slot        suite-run slot held by an owner token with a lease: acquire, renew, release, run
  merge-lock  serialise merges per project, same owner token and lease: acquire, renew, release [--force]
  waves       file-disjoint task waves from a plan's Files blocks
  pins        tests that mention a task's Modify stems but are not in its Pins or Files: pins PLAN [--root DIR]
  ledger      ledger views: routes, rereview, opus, summary, rulings, first-review, reviews; note appends a line (and a timeline row with --timeline)
  new         create a document in its standard place: new <type> <topic words...>
  layout      check files against the project standard, migrate them to it, or print its map: check, migrate, map
  links       links to project documents: table [FILE...], stamp FILE...|--all|--templates, check FILE...
  progress    the progress page: init, adopt, refresh, check, next, show, doing, claims, overlap, used, done, wait, add, fill, order, scope, land, overview, split, unnamed, sync
  spend       token totals per model from a transcript: spend FILE [--since ISO] [--json]
  suite       run a pytest command, re-run each failure alone and on the merge base: NEW, PRE-EXISTING or FLAKE; exit 1 only for NEW
  wait        block until a report validates: wait <report-path> [--timeout S]; exit 0 valid, 1 invalid, 124 timeout
  wait-pid    block until a process is gone: wait-pid PID [--timeout S]; exit 0 gone, 124 timeout (capped at --budget-s), 64 usage

global flags:
  --budget-s SECONDS   whole seconds, the longest a command may run (default 160, at most 170)
  --config FILE        configuration file (default: ORCHKIT_CONFIG, else .supespec/orchkit.toml in the project)

exit codes: 0 nothing to report, 1 something to report, 2 broken, 64 usage
"""


def _usage(msg: str) -> int:
    print(f"orchkit: {msg}", file=sys.stderr)
    return USAGE


def _extract_flag(argv: list[str], name: str):
    """Remove `name VALUE` or `name=VALUE` from argv. Returns (value or None, rest) or raises ValueError."""
    rest: list[str] = []
    value = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            rest.extend(argv[i:])
            break
        if a == name:
            if i + 1 >= len(argv):
                raise ValueError(f"{name} needs a value")
            value = argv[i + 1]
            i += 2
            continue
        if a.startswith(name + "="):
            value = a[len(name) + 1:]
            i += 1
            continue
        rest.append(a)
        i += 1
    return value, rest


def _broken(cmd: str, reason) -> int:
    print(f"orchkit: BROKEN {cmd}: {reason}", file=sys.stderr)
    return BROKEN


def _version() -> str:
    """The plugin's version, read at run time from its manifest (the package's parent holds .claude-plugin)."""
    manifest = Path(__file__).resolve().parent.parent / ".claude-plugin" / "plugin.json"
    return str(json.loads(manifest.read_text(encoding="utf-8"))["version"])


def _numbers(version) -> tuple[int, ...] | None:
    """`0.19.0` as (0, 19, 0); None for anything that is not dotted numbers."""
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+(\.[0-9]+)*", version):
        return None
    return tuple(int(part) for part in version.split("."))


def _installed() -> str | None:
    """The highest installed supespec version in Claude Code's plugin record; None when it cannot be told."""
    try:
        home = os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"
        record = json.loads((Path(home) / "plugins" / "installed_plugins.json").read_text(encoding="utf-8"))
        versions = [entry.get("version") for entry in record["plugins"]["supespec@supespec"]]
        return max((v for v in versions if _numbers(v)), key=_numbers, default=None)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        return None


def _notice() -> None:
    """One stderr line when this copy is older than the installed one (a session keeps the `bin/` on its PATH)."""
    installed = _installed()
    if installed is None:
        return
    try:
        running = _version()
    except (OSError, ValueError, KeyError, TypeError):
        return
    if (mine := _numbers(running)) and mine < _numbers(installed):
        line = (f"orchkit: this session runs {running}, {installed} is installed; "
                "run /reload-plugins or start a new session\n")
        with contextlib.suppress(OSError):  # a closed or full stderr must not end the command
            os.write(2, line.encode())


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    _notice()
    if argv == ["--version"]:
        try:
            print(f"orchkit {_version()}")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return _broken("--version", f"{type(exc).__name__}: {exc}")
        return OK
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP, end="")
        return OK if argv else USAGE
    try:
        budget_raw, argv = _extract_flag(argv, "--budget-s")
        config_path, argv = _extract_flag(argv, "--config")
    except ValueError as exc:
        return _usage(str(exc))
    budget_s = DEFAULT_BUDGET_S
    if budget_raw is not None:
        if not re.fullmatch(r"[0-9]+", budget_raw):
            return _usage(f"--budget-s must be a whole number of seconds, got {budget_raw!r}")
        budget_s = int(budget_raw)
        if not 0 < budget_s <= MAX_BUDGET_S:
            return _usage(f"--budget-s must be above 0 and at most {MAX_BUDGET_S}, got {budget_raw}")
    if not argv or argv[0] in ("-h", "--help"):
        print(HELP, end="")
        return OK if argv else USAGE
    cmd, rest = argv[0], argv[1:]
    if cmd not in COMMANDS:
        return _usage(f"unknown command {cmd!r}; try --help")
    if cmd == "super":
        if not rest or rest[0] not in SUPER_VERBS:
            return _usage(f"super needs one of: {', '.join(SUPER_VERBS)}")
        key = f"super {rest[0]}"
    elif cmd == "layout":
        if not rest or rest[0] not in LAYOUT_VERBS:
            return _usage(f"layout needs one of: {', '.join(LAYOUT_VERBS)}")
        key, rest = f"layout {rest[0]}", rest[1:]
    elif cmd == "links":
        if not rest or rest[0] not in LINKS_VERBS:
            return _usage(f"links needs one of: {', '.join(LINKS_VERBS)}")
        key, rest = f"links {rest[0]}", rest[1:]
    else:
        key = cmd
    try:
        if cmd in TREE_COMMANDS and config_path is None and not os.environ.get("ORCHKIT_CONFIG"):
            own = paths.worktree_root() / config.CONFIG_NAME
            config_path = str(own) if own.is_file() else None
        try:
            cfg = config.load(config_path)
        except config.ConfigError:
            if key not in CONFIG_OPTIONAL:
                raise
            cfg = None
        ctx = {
            "cfg": cfg,
            "budget_s": budget_s,
            "repo_root": paths.repo_root(),  # the project: the main checkout
            "worktree_root": paths.worktree_root(),  # the tree the cwd is in, for acts on its own files
            "state_dir": None if cfg is None else paths.state_dir(cfg) if cmd in STATE_COMMANDS else paths.state_path(cfg),
            "command": key if cmd == "links" else cmd,  # one `main` serves the three verbs
        }
    except (config.ConfigError, OSError, ValueError, RuntimeError) as exc:
        reason = exc if isinstance(exc, config.ConfigError) else f"{type(exc).__name__}: {exc}"
        return _broken("config", str(reason).replace("\n", " "))
    modname = DISPATCH[key]
    try:
        found = importlib.util.find_spec(modname)
    except (ImportError, ValueError) as exc:
        return _broken(key, exc)
    if found is None:
        print(f"orchkit: {key} not built", file=sys.stderr)
        return BROKEN
    try:
        module = importlib.import_module(modname)
        entry = getattr(module, ENTRY_POINTS.get(key, "main"))
    except Exception as exc:
        return _broken(key, f"{type(exc).__name__}: {exc}")
    try:
        return int(entry(rest, ctx))
    except Exception as exc:
        return _broken(key, f"{type(exc).__name__}: {exc}")
