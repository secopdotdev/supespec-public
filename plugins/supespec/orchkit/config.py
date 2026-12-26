"""Project configuration: `.supespec/orchkit.toml` loader, defaults and validation.

The file is read from the project root (the git common dir's parent, see `roots.project_root`).
A legacy `.orchkit.toml` at the project root is read for one release, with a NOTE, and its
`cleanup.auto_apply` maps to `safety.apply.cleanup`. `ORCHKIT_CONFIG` or an explicit path
overrides the search, and no file at all means every default, with a NOTE. Unknown sections or
keys are an error, so a typo fails closed. Relative path values resolve against the config file's
directory (the project root for `.supespec/orchkit.toml`); `@package/<path>` resolves inside the orchkit package. `${UID}`, `${HOME}` and `${TMPDIR:-/tmp}` expand from the environment at load.
`{plan}` and `{key}` stay literal until `fill` is called.
"""

import copy
import math
import os
import posixpath
import re
import sys
import tomllib
from pathlib import Path

from orchkit import layout, paths, roots

CONFIG_NAME = ".supespec/orchkit.toml"
LEGACY_CONFIG_NAME = ".orchkit.toml"
NOTE_NO_CONFIG = "NOTE: no orchkit config; defaults in use"
NOTE_LEGACY = "NOTE: legacy .orchkit.toml read; move it to .supespec/orchkit.toml"

CHECK_KEYS = {"name": "str", "cmd": "list[str]", "timeout_s": "int"}
STEP_KEYS = {
    "name": "str",
    "cmd": "list[str]",
    "wait_http": "str",
    "timeout_s": "int",
    "when_idle": "list[str]",
    "wait_cmd": "list[str]",
    "idle_timeout_s": "int",
    "cleanup": "bool",
}

# A default that names a path is a function of the table (`layout.toml`), the only place a path is written.
def _place(type_):
    return lambda table: layout.place(table, type_)


def _file(key):
    return lambda table: table.files[key]


def _worktrees(table) -> str:
    return posixpath.dirname(table.folders["worktrees"])


def _workspaces(table) -> list:
    return [".superpowers/sdd/*", f"{_worktrees(table)}/*/.superpowers/sdd/*"]


# section -> key -> (type, default)
SCHEMA = {
    "project": {
        "toolkit": ("str", ""),
        "integration_branch": ("str", "main"),
        "state_dir": ("str", ".scratch/orchkit"),
        "workspaces": ("list[str]", _workspaces),
        "worktrees": ("str", _worktrees),
        "deny_names": ("list[str]", []),
    },
    "sweep": {
        "max_age_s": ("int", 3600),
        "ignore_procs": ("list[str]", []),
        "task_outputs": ("str", "${TMPDIR:-/tmp}/claude-${UID}/*/*/tasks/b*.output"),
        "stale_output_min": ("int", 30),
        "stuck_wait_min": ("int", 30),
        "blocked_min": ("int", 10),
        "waiting_min": ("int", 15),
        "stalled_min": ("int", 20),
        "runaway_gb": ("int", 12),
        "mem_floor_gb": ("int", 4),
        "psi_avg10_max": ("int", 20),
        "rereport_min": ("list[int]", [60, 240, 1440]),
        "first_sweep_max": ("int", 20),
        "ladder_window_min": ("int", 60),
        "idle": ("enum:auto,windows,none,command", "auto"),
        "idle_cmd": ("list[str]", []),
        "capacity_cmd": ("list[str]", []),
        "long_jobs": ("list[str]", lambda table: [f"{_worktrees(table)}/*/.superpowers/sdd/*/logs/*.pid"]),
        "scratch_budget_gb": ("int", 5),
        "repo_budget_gb": ("int", 15),
        "budget_paths": ("list[str]", lambda table: [".scratch", ".superpowers", _worktrees(table), "tmp", ".audit/scratch"]),
        "disk_check_min": ("int", 60),
        "checks": ("list[check]", []),
    },
    "post_merge": {
        "steps": ("list[step]", []),
    },
    "cleanup": {
        "auto_apply": ("bool", False),
        "dry_run_merges": ("int", 5),
        "remote": ("str", "origin"),
        "push_unbacked": ("bool", False),
        "archive_max_mb": ("int", 200),
        "scratch_globs": ("list[str]", []),
        "disposable": (
            "list[str]",
            ["**/__pycache__/**", "**/.pytest_cache/**", "**/node_modules/**", "**/mutants/**"],
        ),
    },
    "supervisor": {
        "claude_bin": ("str", "claude"),
        "permission_mode": ("str", "auto"),
        "disallowed_tools": ("list[str]", []),
        "memory_max_gb": ("int", 8),
        "max_attempts": ("int", 3),
        "backoff_s": ("list[int]", [300, 1800, 3600]),
        "usage_limit_patterns": ("list[str]", ["usage limit", "rate limit", "429"]),
        "resume_prompt": ("str", ""),
    },
    "classify": {
        "src_globs": ("list[str]", ["src/**"]),
        "risk_terms": (
            "list[str]",
            ["submit", "send", "invite", "dm", "oauth", "token", "secret", "password", "money",
             "paid", "payment", "lock", "atomic", "deny", "isolation", "irreversible", "delete"],
        ),
        "risk_paths": ("list[str]", []),
        "mechanical_paths": ("list[str]", ["docs/**", "*.md"]),
    },
    "measure": {
        "turn_prefixes": ("dict[str,str]", {"sweep": "Controller sweep", "message": "Another Claude session"}),
        "bash_classes": ("dict[str,str]", {"worktree_remove": "worktree remove", "curl": "curl"}),
    },
    "audit": {
        "areas": ("dict[str,list[str]]", {}),
        "attack_globs": ("list[str]", []),
        "minors_globs": ("list[str]", []),
    },
    "safety": {
        "apply": ("dict[str,bool]", {}),
    },
    "watch": {
        "deliver": ("enum:relay,socket", "relay"),  # `socket` is opt-in: `warn post` writes to an inbox socket
        "stale_minutes": ("int", 45),  # `super watch`: a live run with no file change this long gives one STALE line
    },
    "approvals": {
        # The one first review per merge and its re-check never count against this and never ask (user, 2026-12-22).
        # Root-cause runs keep the rule below; ask in the batch, never mid-build.
        "opus_root_cause": ("ask|int>=0", "ask"),  # "ask" asks once; an integer is the Opus dispatches (re-checks, root cause) pre-approved
        "auto_approve_listed": ("bool", False),  # reserved, unread: nothing reads it; a plan row is approved only by its `approved:` Note
        "budget_usd": ("number>0?", None),  # a note only: no dollar total stops a run or asks
        "new_class_cap": ("int>=0", 2),  # consecutive new-class review rounds before the next counts as similar
    },
    "slot": {
        "mem_headroom_gb": ("number>0", 6),  # GB of RAM `slot acquire --gb` and `slot run` leave out of the budget (budget = MemTotal - this)
        "mem_floor_gb": ("number>0", 4),  # a `--gb` claim is refused when MemAvailable after it would fall below this many GB
    },
    "checkpoint": {
        "min_saving_pct": ("number>0", 10),  # the handoff's `Checkpoint:` line sends a best-case saving under this percent to `Rulings needed:`; the builder never blocks on it
    },
    "waves": {
        "hot": ("list[str]", []),  # paths or globs a task may not share a wave with (computed waves run it alone; a shared declared wave exits 1)
    },
    "suite": {
        "timeout_s": ("int>0", 3600),  # seconds with no progress before the first run of `suite` is stopped (not a total limit)
        "solo_timeout_s": ("int>0", 900),  # the same for each solo or base re-run of a failed node
        "flakes": ("str", ""),  # known-flakes file (`#` comments; a node is known when it starts with a line); "" = none
        "remote_host": ("str", ""),  # test VM for the first whole run (a remote_suite.py host name); "" = run here
    },
    "layout": {
        "migrated": ("bool", False),  # `layout migrate --apply` sets it: `layout check` then judges every tracked file
        "keep": ("list[str]", []),  # files the migration left in place; an entry ending in "/" is a whole folder
    },
    "progress": {
        "plans": ("list[str]", lambda table: [f"{layout.place(table, 'plan')}/*.md", f"{layout.place(table, 'spec')}/*/*-sdd-plan.md"]),  # globs of plan files the page lists (the second is where the bridge saves its plan)
        "plans_exclude": ("list[str]", ["*review*"]),  # globs removed from `plans`
        "specs": ("list[str]", lambda table: [f"{layout.place(table, 'spec')}/*/"]),  # globs of spec folders
        "ignore_branches": ("list[str]", []),  # branch globs the page leaves out
        "page": ("str", _file("progress")),  # the page file, relative to the tree the command runs in
        "plan_dir": ("str", _place("plan")),  # where `progress add` puts plan files
        "done_page": ("str", _file("done")),  # one line per finished plan
        "overview": ("str", _file("overview")),  # the generated page for people
        "other_pages": ("list[str]", []),  # globs of tracked files with the page's name that are not a second log
    },
    "red_run": {
        "pattern": ("str", None),  # a regex the output of a runner no built-in profile reads must match; none = built-in profiles only
    },
    "paths": {
        "allow_outside": ("list[str]", []),  # globs of paths a handoff may name outside the repository root
    },
}

# Values that name a location: a relative one resolves against the config file's directory (the project root for `.supespec/orchkit.toml`).
PATH_KEYS = {
    ("project", "toolkit"),
    ("project", "state_dir"),
    ("project", "worktrees"),
    ("supervisor", "resume_prompt"),
    ("suite", "flakes"),
}


class ConfigError(Exception):
    pass


class Config(dict):
    """The loaded configuration: a nested dict plus where it was read from."""

    config_file: Path | None = None
    config_dir: Path | None = None
    legacy_apply: frozenset = frozenset()  # verbs whose `safety.apply` value came only from the legacy `auto_apply` map

    def fill(self, plan=None, key=None):
        return fill(self, plan=plan, key=key)


def defaults() -> dict:
    try:
        table = layout.load()
    except layout.LayoutError as exc:
        raise ConfigError(f"layout.toml: {exc}") from exc
    return {sec: {k: d(table) if callable(d) else copy.deepcopy(d) for k, (_t, d) in keys.items()}
            for sec, keys in SCHEMA.items()}


def _type_ok(value, spec: str) -> bool:
    if spec == "str":
        return isinstance(value, str)
    if spec == "bool":
        return isinstance(value, bool)
    if spec == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if spec == "int>=0":
        return _type_ok(value, "int") and value >= 0
    if spec == "int>0":
        return _type_ok(value, "int") and value > 0
    if spec == "ask|int>=0":
        return value == "ask" if isinstance(value, str) else _type_ok(value, "int>=0")
    if spec == "number>0":  # a positive finite int or float
        return _type_ok(value, "number>0?")
    if spec == "number>0?":  # a positive finite int or float; the default None means unset and is never read from a file
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0
    if spec.startswith("enum:"):
        return isinstance(value, str) and value in spec[5:].split(",")
    if spec.startswith("list["):
        inner = spec[5:-1]
        if not isinstance(value, list):
            return False
        if inner in ("check", "step"):
            return True
        return all(_type_ok(v, inner) for v in value)
    if spec == "dict[str,str]":
        return isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items())
    if spec == "dict[str,list[str]]":
        return isinstance(value, dict) and all(
            isinstance(k, str) and _type_ok(v, "list[str]") for k, v in value.items()
        )
    if spec == "dict[str,bool]":
        return isinstance(value, dict) and all(
            isinstance(k, str) and isinstance(v, bool) for k, v in value.items()
        )
    return False


def _check_entries(where: str, entries: list, allowed: dict) -> None:
    for i, entry in enumerate(entries):
        label = f"{where}[{i}]"
        if not isinstance(entry, dict):
            raise ConfigError(f"{label}: expected a table")
        for k, v in entry.items():
            if k not in allowed:
                raise ConfigError(f"unknown key {label}.{k}")
            if not _type_ok(v, allowed[k]):
                raise ConfigError(f"{label}.{k}: expected {allowed[k]}")
        if "name" not in entry:
            raise ConfigError(f"{label}: missing key name")


def validate(raw: dict) -> None:
    for sec, body in raw.items():
        if sec not in SCHEMA:
            raise ConfigError(f"unknown section {sec}")
        if not isinstance(body, dict):
            raise ConfigError(f"{sec}: expected a table")
        for k, v in body.items():
            if k not in SCHEMA[sec]:
                raise ConfigError(f"unknown key {sec}.{k}")
            spec = SCHEMA[sec][k][0]
            if not _type_ok(v, spec):
                raise ConfigError(f"{sec}.{k}: expected {spec}")
            if spec == "list[check]":
                _check_entries(f"{sec}.{k}", v, CHECK_KEYS)
            elif spec == "list[step]":
                _check_entries(f"{sec}.{k}", v, STEP_KEYS)


_VAR = re.compile(r"\$\{(UID|HOME|TMPDIR)(?::-([^}]*))?\}")


def _lookup(name: str):
    val = os.environ.get(name)
    if val:
        return val
    if name == "UID":
        return str(paths.uid())
    if name == "HOME":
        return str(paths.home())
    return None


def expand(text: str) -> str:
    def repl(m):
        val = _lookup(m.group(1))
        if val is not None:
            return val
        if m.group(2) is not None:
            return m.group(2)
        raise ConfigError(f"unset variable {m.group(1)} in {text!r}")

    return _VAR.sub(repl, text)


def _walk(value, fn):
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, list):
        return [_walk(v, fn) for v in value]
    if isinstance(value, dict):
        return {k: _walk(v, fn) for k, v in value.items()}
    return value


def config_base(file) -> Path:
    """The folder relative paths resolve against: the file's own, or the project root for `.supespec/orchkit.toml`."""
    file = Path(file)
    if file.name == Path(CONFIG_NAME).name and file.parent.name == Path(CONFIG_NAME).parent.name:
        return file.parent.parent
    return file.parent


def find_config(start=None) -> Path | None:
    env = os.environ.get("ORCHKIT_CONFIG")
    if env:
        return Path(env).resolve()
    root = roots.project_root(Path(start or Path.cwd()))
    for name in (CONFIG_NAME, LEGACY_CONFIG_NAME):
        cand = root / name
        if cand.is_file():
            return cand
    return None


def _map_legacy(raw: dict) -> dict:
    """The one-release legacy map: `cleanup.auto_apply` becomes `safety.apply.cleanup`.

    cleanup reads only `safety.apply.cleanup`; the legacy key stays valid so an old file still loads.
    """
    out = copy.deepcopy(raw)
    cleanup = out.get("cleanup")
    if isinstance(cleanup, dict) and "auto_apply" in cleanup:
        safety = out.setdefault("safety", {})
        if not isinstance(safety, dict):
            raise ConfigError("safety: expected a table")
        apply = safety.setdefault("apply", {})
        if not isinstance(apply, dict):
            raise ConfigError("safety.apply: expected a table")
        apply.setdefault("cleanup", cleanup["auto_apply"])  # an explicit safety.apply.cleanup wins
    return out


def _legacy_apply_verbs(raw: dict) -> frozenset:
    """The verbs whose apply switch `_map_legacy` takes from the legacy key (an explicit `safety.apply` value wins).

    Read from the file as written, before the map runs.
    """
    cleanup = raw.get("cleanup")
    if not isinstance(cleanup, dict) or "auto_apply" not in cleanup:
        return frozenset()
    safety = raw.get("safety")
    explicit = isinstance(safety, dict) and isinstance(safety.get("apply"), dict) and "cleanup" in safety["apply"]
    return frozenset() if explicit else frozenset({"cleanup"})


_MAP_KEYS = {"plan": ("plans", "*.md"), "spec": ("specs", "*/")}  # doc-map row type -> progress key, glob tail


def _doc_map_globs() -> dict[str, list[str]]:
    """Plan and spec folder globs from the installed doc map (tab-separated `type path name holds`).

    Only a relative path without `..` or a space counts, and a `<...>` segment matches any folder. A missing or
    unreadable file adds nothing.
    """
    out: dict[str, list[str]] = {"plans": [], "specs": []}
    try:
        text = (paths.home() / ".claude" / "doctrine" / "doc-map.tsv").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return out
    for line in text.splitlines():
        cells = line.split("\t")
        if len(cells) < 3 or cells[0] not in _MAP_KEYS:
            continue
        folder = Path(cells[1])
        if folder.is_absolute() or not folder.parts or ".." in folder.parts or any(c.isspace() for c in cells[1]):
            continue
        key, tail = _MAP_KEYS[cells[0]]
        parts = ["*" if "<" in part and ">" in part else part for part in folder.parts]
        if key == "specs" and "*" in parts:
            tail = ""  # the placeholder already stands for the spec folder itself
        out[key].append("/".join(parts) + "/" + tail)
    return out


def load(path=None, start=None) -> Config:
    file = Path(path).resolve() if path else find_config(start)
    raw: dict = {}
    legacy_apply = frozenset()
    if file is None:
        print(NOTE_NO_CONFIG, file=sys.stderr)
    else:
        try:
            with open(file, "rb") as fh:
                raw = tomllib.load(fh)
        except OSError as exc:
            raise ConfigError(f"cannot read {file}: {exc}") from exc
        except (tomllib.TOMLDecodeError, ValueError) as exc:
            # tomllib raises UnicodeDecodeError (a ValueError) for bytes that are not UTF-8.
            raise ConfigError(f"{file}: {type(exc).__name__}: {exc}") from exc
        if file.name == LEGACY_CONFIG_NAME:
            legacy_apply = _legacy_apply_verbs(raw)
            raw = _map_legacy(raw)
            print(NOTE_LEGACY, file=sys.stderr)
    validate(raw)
    cfg = Config(defaults())
    for sec, body in raw.items():
        cfg[sec].update(copy.deepcopy(body))
    for sec in cfg:
        cfg[sec] = _walk(cfg[sec], expand)
    for key, globs in _doc_map_globs().items():
        if key not in raw.get("progress", {}):  # the map only adds to a default; a configured list stands
            cfg["progress"][key] = list(dict.fromkeys(cfg["progress"][key] + globs))
    base = config_base(file) if file is not None else roots.project_root(Path.cwd())
    for sec, key in PATH_KEYS:
        val = cfg[sec][key]
        if val.startswith(roots.PACKAGE_TOKEN):
            try:
                cfg[sec][key] = str(roots.resolve_package_path(val))
            except ValueError as exc:
                raise ConfigError(f"{sec}.{key}: {exc}") from exc
        elif val and not Path(val).is_absolute():
            cfg[sec][key] = str(base / val)
    if file is None and not roots.in_project(Path.cwd()):
        # No config and no repository: state goes to the machine state dir, not into whatever folder this is.
        cfg["project"]["state_dir"] = str(roots.state_dir(base))
    cfg.config_file = file
    cfg.config_dir = base
    cfg.legacy_apply = legacy_apply
    return cfg


def fill(cfg: dict, plan=None, key=None) -> Config:
    """A copy of the config with `{plan}` and `{key}` replaced; a name left as None stays literal."""

    def sub(text: str) -> str:
        if plan is not None:
            text = text.replace("{plan}", str(plan))
        if key is not None:
            text = text.replace("{key}", str(key))
        return text

    out = Config({sec: _walk(body, sub) for sec, body in cfg.items()})
    out.config_file = getattr(cfg, "config_file", None)
    out.config_dir = getattr(cfg, "config_dir", None)
    out.legacy_apply = getattr(cfg, "legacy_apply", frozenset())
    return out


def apply_enabled(cfg, verb: str) -> bool:
    """True when `[safety.apply] <verb>` is set. Absent means report-only: the default for every mutating verb."""
    try:
        return cfg["safety"]["apply"].get(verb) is True
    except (KeyError, AttributeError, TypeError):
        return False


def apply_enabled_on_cli(cfg, verb: str) -> bool:
    """True when `[safety.apply] <verb>` was set on purpose, so a bare command-line run may act.

    The legacy `cleanup.auto_apply` maps to the same switch for the counted post-merge apply only: a bare
    `orchkit cleanup` stays report-only whatever that old key says.
    """
    return apply_enabled(cfg, verb) and verb not in getattr(cfg, "legacy_apply", frozenset())
