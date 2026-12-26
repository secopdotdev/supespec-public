"""Scratch and worktree paths that together or singly exceed a disk-size budget.

Report-only: it walks the `budget_paths` globs under the repo root and reads file sizes, nothing else; it never
deletes, moves or writes anything outside `ctx["meta"]["disk_budget"]`. Sizes are disk usage (`st_blocks * 512`),
each inode counted once; symlinks are not followed and a match whose real path leaves the repo is skipped. A match
nested inside another match is counted only under the outer one. Files and every directory (the budget path
included) are counted. The walk stays on the root's filesystem, skips and counts unreadable entries, and stops
after 30 s for the whole check, or sooner when the sweep's remaining budget (`ctx["remaining"]()`) would leave
less than the idle probe needs; the clock is also read inside large directories. Sizes so far are then lower
bounds ("at least"), a path already over budget is still reported, and a `/unmeasured` finding (and `/total`; a leading `/` cannot start a relative path key) names every
path not fully walked. The measurement runs at most once per `disk_check_min` minutes; between measurements
the previous findings are returned unchanged, unless one of the four config keys changed. A budget of 0
disables that limit.
"""

import glob
import os
import stat
import time

from orchkit import paths
from orchkit.checks import idle

NAME = "disk_budget"
LABEL = "disk budget"

GB = 1024 ** 3
TIME_CAP_S = 30
RESERVE_S = idle.TIMEOUT_S + 3  # idle needs TIMEOUT_S + 1 left (sweep.py); 2 s more for the step that ends the walk
ENTRIES_PER_CHECK = 1000  # read the clock this often inside one directory
CONFIG_KEYS = ("scratch_budget_gb", "repo_budget_gb", "budget_paths", "disk_check_min")


def clock() -> float:
    return time.monotonic()


def _matches(root: str, patterns: list[str]) -> list[str]:
    real_root = os.path.realpath(root)
    found = set()
    for pat in patterns:
        for hit in glob.glob(os.path.join(root, pat)):
            real = os.path.realpath(hit)
            if os.path.isdir(real) and real != real_root and real.startswith(real_root + os.sep):
                found.add(real)
    kept = [p for p in sorted(found) if not any(p.startswith(o + os.sep) for o in found if o != p)]
    return kept


def _measure(path: str, seen: set, start: float, cap: float = TIME_CAP_S) -> dict:
    """Size of one tree: {"bytes", "children": {name: bytes}, "unreadable", "capped"}.

    The walk stops (capped) once `clock() - start` passes `cap`, between directories and every
    ENTRIES_PER_CHECK entries inside one.
    """
    out = {"bytes": 0, "children": {}, "unreadable": 0, "capped": False}
    unreadable = []
    try:
        dev = os.lstat(path).st_dev
    except OSError:
        out["unreadable"] = 1
        return out
    entries = [0]

    def over() -> bool:
        return clock() - start > cap

    def tick() -> bool:
        """Called before each entry: True when the clock is over and this entry must be skipped."""
        n = entries[0]
        entries[0] += 1
        return n > 0 and n % ENTRIES_PER_CHECK == 0 and over()

    def add(full: str, top: str):
        try:
            st = os.lstat(full)
        except OSError:
            unreadable.append(full)
            return
        if st.st_nlink > 1 and not stat.S_ISDIR(st.st_mode):  # only a multiply linked file can be met twice
            key = (st.st_dev, st.st_ino)
            if key in seen:
                return
            seen.add(key)
        size = st.st_blocks * 512
        out["bytes"] += size
        if top:
            out["children"][top] = out["children"].get(top, 0) + size

    first = True
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False, onerror=lambda e: unreadable.append(e)):
        if not first and over():
            out["capped"] = True
            break
        first = False
        rel = os.path.relpath(dirpath, path)
        top = "" if rel == "." else rel.split(os.sep)[0]
        add(dirpath, top)
        for d in list(dirnames):
            full = os.path.join(dirpath, d)
            try:
                if os.lstat(full).st_dev != dev:
                    dirnames.remove(d)
                    continue
            except OSError:
                unreadable.append(full)
                dirnames.remove(d)
                continue
            if tick():
                out["capped"] = True
                break
            if os.path.islink(full):
                add(full, top or d)
        if out["capped"]:
            break
        for f in filenames:
            if tick():
                out["capped"] = True
                break
            add(os.path.join(dirpath, f), top or f)
        if out["capped"]:
            break
    out["unreadable"] = len(unreadable)
    return out


def _fmt(n: float) -> str:
    return f"{n / GB:.1f} GB"


def _config_of(sweep) -> dict:
    return {k: list(sweep[k]) if isinstance(sweep[k], (list, tuple)) else sweep[k] for k in CONFIG_KEYS}


def _previous(meta: dict, now: float):
    """The stored measurement when it is well formed and not from the future, else None."""
    prev = meta.get("disk_budget")
    if not isinstance(prev, dict):
        return None
    measured = prev.get("measured")
    if isinstance(measured, bool) or not isinstance(measured, (int, float)) or not measured == measured:
        return None
    if now < measured or not isinstance(prev.get("findings"), dict) or not isinstance(prev.get("config"), dict):
        return None
    return prev


def _unmeasured(names: list[str]) -> str:
    return f"disk budget not fully measured (time cap): {', '.join(names)} not measured"


def run(ctx) -> dict:
    sweep = ctx["cfg"]["sweep"]
    meta = ctx["meta"]
    now = paths.now()
    config = _config_of(sweep)
    prev = _previous(meta, now)
    same_config = prev is not None and prev["config"] == config
    if same_config and now - prev["measured"] < sweep["disk_check_min"] * 60:
        return dict(prev["findings"])
    root = ctx["repo_root"]
    matches = _matches(root, sweep["budget_paths"])
    names = [os.path.relpath(real, os.path.realpath(root)) for real in matches]
    cap = min(TIME_CAP_S, ctx["remaining"]() - RESERVE_S)
    if cap <= 0:  # no room to measure: keep what was known, say what was not measured, measure again next sweep
        old = {k: v for k, v in prev["findings"].items() if k != "/unmeasured"} if same_config else {}
        if names:
            old["/unmeasured"] = _unmeasured(names)
        return old
    start = clock()
    seen: set = set()
    per_path = {}
    unmeasured = []
    for real, rel in zip(matches, names):
        if unmeasured:
            unmeasured.append(rel)
            continue
        res = _measure(real, seen, start, cap)
        per_path[rel] = res
        if res["capped"]:
            unmeasured.append(rel)
    capped = bool(unmeasured)
    findings = {}
    scratch = sweep["scratch_budget_gb"]
    total_budget = sweep["repo_budget_gb"]
    for rel, res in per_path.items():
        if scratch > 0 and res["bytes"] > scratch * GB:
            kids = sorted(res["children"].items(), key=lambda kv: -kv[1])[:3]
            lead = "at least " if res["capped"] else ""
            text = f"{rel}: {lead}{_fmt(res['bytes'])}, over the {scratch} GB scratch budget"
            if kids:
                text += "; largest: " + ", ".join(f"{k} {_fmt(v)}" for k, v in kids)
            if res["unreadable"]:
                text += f" ({res['unreadable']} unreadable)"
            findings[rel] = text
    total = sum(r["bytes"] for r in per_path.values())
    if total_budget > 0 and total > total_budget * GB:
        lead = "at least " if capped else ""
        text = f"budget paths total {lead}{_fmt(total)}, over the {total_budget} GB repo budget"
        unread = sum(r["unreadable"] for r in per_path.values())
        if unread:
            text += f" ({unread} unreadable)"
        findings["/total"] = text
    if capped:
        findings["/unmeasured"] = _unmeasured(unmeasured)
    meta["disk_budget"] = {"measured": now, "config": config, "findings": findings}
    return dict(findings)
