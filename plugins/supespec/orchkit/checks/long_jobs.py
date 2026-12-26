"""Long-running background jobs named by pid files: alive or dead, and whether the log grows."""

from pathlib import Path

from orchkit import paths
from orchkit.checks import Finding, fmt_age, pidfiles

NAME = "long_jobs"
LABEL = "job"


def run(ctx) -> dict:
    sizes = ctx["meta"].setdefault("log_sizes", {})
    found = {}
    for name in pidfiles(ctx):
        pidfile = Path(name)
        alive = paths.pidfile_alive(pidfile)
        try:
            elapsed = fmt_age(paths.now() - pidfile.stat().st_mtime)
        except OSError:
            continue
        log = pidfile.with_suffix(".log")
        try:
            size = log.stat().st_size
        except OSError:
            size = 0
        grew = name in sizes and size > sizes[name]
        sizes[name] = size
        state = "alive" if alive else "dead"
        stable = f"{state} log growing" if grew else f"{state} log idle"
        found[name] = Finding(stable, f"{stable}, {elapsed}")
    return found
