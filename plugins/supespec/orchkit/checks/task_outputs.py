"""Background task output files that went quiet without a final exit, killed, Terminated or Interrupted line."""

import glob
import os
import re

from orchkit import census, paths
from orchkit.checks import Finding, fmt_age

NAME = "task_outputs"
LABEL = "output"
TAIL_BYTES = 300
FINISHED = re.compile(r"\b(exit(ed)?|terminated|interrupted)\b", re.IGNORECASE)
MARKER = re.compile(r"^\s*\[(killed|exited with code)")


def run(ctx) -> dict:
    sweep = ctx["cfg"]["sweep"]
    cutoff = paths.now() - sweep["stale_output_min"] * 60
    found = {}
    index = census.fd_index(ctx)
    live = {s.pid for s in census.sessions(ctx)}
    for name in sorted(glob.glob(sweep["task_outputs"])):
        try:
            mtime = os.stat(name).st_mtime
            if mtime >= cutoff:
                continue
            with open(name, "rb") as fh:
                fh.seek(0, os.SEEK_END)
                fh.seek(max(fh.tell() - TAIL_BYTES, 0))
                tail = fh.read().decode(errors="replace")
        except OSError:
            continue
        lines = [ln for ln in tail.splitlines() if ln.strip()]
        if lines and (FINISHED.search(lines[-1]) or MARKER.search(lines[-1])):
            continue
        holders = index.get(name, [])
        tasks_dir = os.path.dirname(name)
        dir_holders = index.get(tasks_dir, [])
        if not holders and not any(p in live for p in dir_holders):
            continue
        shown = f"quiet {fmt_age(paths.now() - mtime)}, no exit line"
        if holders:
            att = census.attribute(holders[0], ctx)
            shown += f", holder pid {holders[0]}, owner {att.session_name or 'unknown'}"
        found[name] = Finding("no exit line", shown)
    return found
