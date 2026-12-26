"""Shell waits that can never end: an until/while loop with no timeout, a pgrep -f that matches itself,
or a loop waiting on a task output whose producer already finished."""

import dataclasses
import os
import re

from orchkit import census, paths
from orchkit.checks import LINE_MAX, SHELLS, Entity, Finding, fmt_age, processes

NAME = "stuck_waits"
LABEL = "stuck"
TIERED = True
LOOP = re.compile(r"\b(until|while)\b")
WAIT_CMD = re.compile(r"\b(pgrep|sleep)\b")
TIMEOUT = re.compile(r"\btimeout\b")
PGREP_F = re.compile(r"""\bpgrep\s+(?:-\w*f\w*\s+)(?:-\S+\s+)*(?:'([^']*)'|"([^"]*)"|(\S+))""")
OUTPUT_PATH = re.compile(r"""[^\s'";|&()<>]+\.output(?![\w.])""")
DURATION = re.compile(r"(\d+(?:\.\d+)?)([smhd]?)$")
UNITS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
TIMEOUT_OPTS_WITH_VALUE = {"-k", "-s", "--kill-after", "--signal"}
TAIL_BYTES = 4096


def _self_matching(cmd: str) -> bool:
    for m in PGREP_F.finditer(cmd):
        pattern = next(g for g in m.groups() if g is not None)
        try:
            if re.search(pattern, cmd):
                return True
        except re.error:
            if pattern in cmd:
                return True
    return False


def _timeout_limit(argv: list[str]) -> float | None:
    """Seconds named by `timeout [opts] N[smhd] cmd...`, or None when argv does not parse."""
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        i += 2 if argv[i] in TIMEOUT_OPTS_WITH_VALUE else 1
    if i >= len(argv):
        return None
    m = DURATION.match(argv[i])
    return float(m.group(1)) * UNITS[m.group(2)] if m else None


def _producer_finished(path: str) -> bool:
    """True when the last non-empty line of the output is `[killed]` or `[exited with code ...`."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(fh.tell() - TAIL_BYTES, 0))
            tail = fh.read().decode(errors="replace")
    except OSError:
        return False
    lines = [ln.strip() for ln in tail.splitlines() if ln.strip()]
    return bool(lines) and (lines[-1] == "[killed]" or lines[-1].startswith("[exited with code"))


def run(ctx) -> dict:
    limit = ctx["cfg"]["sweep"]["stuck_wait_min"] * 60
    procs = {p["pid"]: p for p in processes()}
    found = {}
    for pid, proc in procs.items():
        if proc["age_s"] <= limit or os.path.basename(proc["argv"][0]).lstrip("-") not in SHELLS:
            continue
        parent = procs.get(proc["ppid"])
        if parent and os.path.basename(parent["argv"][0]) == "timeout":
            cap = _timeout_limit(parent["argv"])
            if cap is None or proc["age_s"] <= cap:
                continue  # the timeout is still counting, or its limit cannot be read
        cmd = " ".join(proc["argv"])
        wait = LOOP.search(cmd) and WAIT_CMD.search(cmd) and not TIMEOUT.search(cmd)
        target = OUTPUT_PATH.search(cmd) if wait else None
        finished = bool(target) and _producer_finished(target.group(0))
        if not (wait or _self_matching(cmd)):
            continue
        text = cmd[:LINE_MAX]
        shown = f"{fmt_age(proc['age_s'])} {'producer finished ' if finished else ''}{text}"
        att = census.attribute(pid, ctx)
        if target and att.output is None:
            att = dataclasses.replace(att, output=target.group(0))
        try:
            ticks = paths.start_ticks(pid)
        except (OSError, ValueError, IndexError):
            continue  # exited while being read
        found[str(pid)] = Finding(text, shown, Entity("F2", pid, ticks, proc["age_s"], att, text))
    return found
