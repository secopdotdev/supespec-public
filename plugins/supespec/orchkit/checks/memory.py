"""Memory in 2 GB steps, the summed Claude resident size, and the optional capacity command."""

import os
from pathlib import Path

from orchkit.checks import processes, run_cmd

NAME = "memory"
LABEL = "memory"
STEP_GB = 2
GB_KB = 1024 * 1024


def _bucket(kb: float) -> str:
    return f"{int(kb // GB_KB // STEP_GB * STEP_GB)} GB"


def _meminfo() -> dict:
    path = Path(os.environ.get("ORCHKIT_MEMINFO") or "/proc/meminfo")
    values = {}
    for line in path.read_text().splitlines():
        parts = line.replace(":", " ").split()
        if len(parts) >= 2 and parts[1].isdigit():
            values[parts[0]] = int(parts[1])
    for need in ("MemTotal", "MemAvailable"):
        if need not in values:
            raise ValueError(f"{need} missing from {path}")
    return values


def run(ctx) -> dict:
    info = _meminfo()
    claude_kb = sum(
        p["rss_kb"] for p in processes() if os.path.basename(p["argv"][0]).lstrip("-") == "claude"
    )
    found = {
        "mem_total": _bucket(info["MemTotal"]),
        "mem_available": _bucket(info["MemAvailable"]),
        "claude_rss": _bucket(claude_kb),
    }
    cmd = ctx["cfg"]["sweep"]["capacity_cmd"]
    if cmd:
        out = run_cmd(list(cmd), ctx, "capacity_cmd")
        lines = out.splitlines()
        found["capacity"] = lines[0].strip() if lines else ""
    return found
