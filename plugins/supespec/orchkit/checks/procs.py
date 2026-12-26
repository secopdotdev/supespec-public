"""Processes of this user older than `max_age_s`, read from the proc tree."""

from orchkit import census, keep
from orchkit.checks import LINE_MAX, Finding, fmt_age, pid_of, pidfiles, processes

NAME = "procs"
LABEL = "proc"


def run(ctx) -> dict:
    sweep = ctx["cfg"]["sweep"]
    skip_pids = {pid_of(p) for p in pidfiles(ctx)}
    procs = processes()
    kept = [pattern for pattern, _reason in keep.load(ctx["cfg"], ctx["repo_root"], procs)[0]]
    sessions = {s.pid for s in census.sessions(ctx)}  # a live session is an entity the `sessions` check watches
    found = {}
    for proc in procs:
        if proc["age_s"] <= sweep["max_age_s"] or proc["pid"] in skip_pids or proc["pid"] in sessions:
            continue
        cmd = " ".join(proc["argv"])
        if any(sub in cmd for sub in kept):
            continue
        # A harness shell (live CLAUDE_PID in its environ) is never hidden by ignore_procs.
        if any(sub in cmd for sub in sweep["ignore_procs"]) and not census.origin_live(proc["pid"], ctx):
            continue
        att = census.attribute(proc["pid"], ctx)
        cmd = cmd[:LINE_MAX]
        owner = f" owner {att.session_name}" if att.owned() and att.session_name else ""
        found[str(proc["pid"])] = Finding(cmd, f"{fmt_age(proc['age_s'])} {cmd}{owner}")
    return found
