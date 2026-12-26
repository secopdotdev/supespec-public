"""Super-doctrine's session records: one `~/.local/state/claude-sessions/<id>.json` per main Claude session.

`session_record_hook.py` writes {id, pid, cwd, entrypoint, phone, remote_control, started} and adds `limited` (epoch)
from the time a usage limit ends a turn until the next prompt; SessionEnd removes the file. A record is another tool's
data: the keys and types are checked, a file that is not one is ignored, and nothing in it is ever run or obeyed.
"""
from __future__ import annotations

import json
import os
import uuid

from orchkit import paths, statefile

TYPES = {"id": str, "pid": int, "cwd": str, "entrypoint": str, "phone": bool, "remote_control": bool, "started": int}
OPTIONAL = {"limited": int}


def folder():
    return paths.home() / ".local" / "state" / "claude-sessions"


def _record(path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not (isinstance(data, dict) and set(TYPES) <= set(data) <= set(TYPES) | set(OPTIONAL)):
            return None
        # `type`, not isinstance: true is an int there
        if any(type(data[key]) is not kind for key, kind in {**TYPES, **OPTIONAL}.items() if key in data):
            return None
        if data["pid"] <= 1 or str(uuid.UUID(data["id"])) != path.stem or data["id"] != path.stem:
            return None
        for key in ("cwd", "entrypoint"):
            data[key].encode("utf-8")  # a lone surrogate cannot be printed
        if "\0" in data["cwd"] or (data["cwd"] and not os.path.isabs(data["cwd"])):
            return None
    except (OSError, ValueError, RecursionError):
        return None
    return data


def read() -> dict[str, dict]:
    """{session id: record}, dead processes' included; nothing is written."""
    found = (_record(path) for path in sorted(folder().glob("*.json")))
    return {record["id"]: record for record in found if record}


def _claude(pid: int) -> bool:
    """Whether the process is a claude one, by the record hook's own test."""
    try:
        where = paths.proc_dir() / str(pid)
        comm = (where / "comm").read_bytes().strip()
        argv0 = (where / "cmdline").read_bytes().split(b"\0", 1)[0]
    except OSError:
        return False
    return comm == b"claude" or os.path.basename(argv0) == b"claude" or b"/claude/versions/" in argv0


def alive(record: dict) -> bool:
    """Whether the record's process still runs. A pid now held by a process that started after the record's last write
    was reused. A claude process is taken as it is: a clock that jumped must not end a live session, and a new claude
    drops the older record of its pid."""
    pid = record["pid"]
    if not paths.pid_alive(pid):
        return False
    if _claude(pid):
        return True
    try:
        written = (folder() / f"{record['id']}.json").stat().st_mtime
        started = paths.boot_time() + paths.start_ticks(pid) / paths.CLK_TCK
    except (OSError, ValueError, IndexError):
        return paths.pid_alive(pid)
    return started <= written + paths.PID_REUSE_SLACK_S


def by_phone(record: dict) -> bool:
    """A session you drive from the phone (`claude remote-control`, or remote control in a terminal), never a headless one."""
    return record["phone"] or (record["remote_control"] and not record["entrypoint"].startswith("sdk"))


def unmark(ident: str, limited: int) -> None:
    """Remove the `limited` mark of this time from the session's record; a newer mark, or no record, is left. The file
    keeps its time, which `alive` reads."""
    path = folder() / f"{ident}.json"
    record = _record(path)
    if record and record.get("limited") == limited:
        written = path.stat().st_mtime
        del record["limited"]
        statefile.save(path, record)
        os.utime(path, (written, written))
