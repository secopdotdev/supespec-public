"""Processes holding more than `runaway_gb` of memory, and a pressure line naming the top owners.

A big process is flagged at any age. `ignore_procs` hides it unless its environ names a live
`CLAUDE_PID` (a harness child is never hidden). When `MemAvailable` is below `mem_floor_gb` or the
PSI `some avg10` is at or above `psi_avg10_max`, one extra line (no entity) lists the three largest
resident sizes with their session names.
"""

import os

from orchkit import census, paths
from orchkit.checks import LINE_MAX, Entity, Finding, fmt_age, processes

NAME = "runaway"
LABEL = "runaway"
TIERED = True
GB_KB = 1024 * 1024


def _mem_available_kb() -> int | None:
    try:
        with open(os.environ.get("ORCHKIT_MEMINFO") or "/proc/meminfo") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


def _psi_avg10() -> float | None:
    try:
        for line in (paths.proc_dir() / "pressure" / "memory").read_text().splitlines():
            parts = line.split()
            if parts and parts[0] == "some":
                for item in parts[1:]:
                    if item.startswith("avg10="):
                        return float(item[len("avg10="):])
    except (OSError, ValueError):
        pass
    return None


def _pressure(ctx, procs) -> Finding | None:
    sweep = ctx["cfg"]["sweep"]
    avail = _mem_available_kb()
    psi = _psi_avg10()
    low = avail is not None and avail < sweep["mem_floor_gb"] * GB_KB
    stalled = psi is not None and psi >= sweep["psi_avg10_max"]
    if not (low or stalled):
        return None
    top = sorted((p for p in procs if p["rss_kb"] > 0), key=lambda p: (-p["rss_kb"], p["pid"]))[:3]
    parts = []
    for p in top:
        att = census.attribute(p["pid"], ctx)
        who = att.session_name or (f"pid {att.owner_pid}" if att.owned() else "no session")
        parts.append(f"{os.path.basename(p['argv'][0])} pid {p['pid']} {p['rss_kb'] // GB_KB}GB ({who})")
    reason = "memory low" if low else "memory pressure"
    return Finding(f"{reason}: top {'; '.join(parts)}"[:LINE_MAX * 2])


def run(ctx) -> dict:
    sweep = ctx["cfg"]["sweep"]
    limit_kb = sweep["runaway_gb"] * GB_KB
    procs = processes()
    found = {}
    for p in procs:
        if p["rss_kb"] <= limit_kb:
            continue
        cmd = " ".join(p["argv"])
        if any(sub in cmd for sub in sweep["ignore_procs"]) and not census.origin_live(p["pid"], ctx):
            continue
        try:
            start = paths.start_ticks(p["pid"])
        except (OSError, ValueError, IndexError):
            continue  # exited while being read
        att = census.attribute(p["pid"], ctx)
        cmd = cmd[:LINE_MAX]
        owner = f" owner {att.session_name}" if att.owned() and att.session_name else ""
        shown = f"{fmt_age(p['age_s'])} {p['rss_kb'] // GB_KB}GB rss {cmd}{owner}"
        found[str(p["pid"])] = Finding(cmd, shown, Entity("F8", p["pid"], start, p["age_s"], att, cmd))
    line = _pressure(ctx, procs)
    if line is not None:
        found["pressure"] = line
    return found
