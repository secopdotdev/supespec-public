"""Supervisor runs: status changes, and each workspace's orch-done.md headline and QUESTIONS.md stamp."""

import os
from pathlib import Path

from orchkit import statefile, supervisor_status

NAME = "runs"
LABEL = "run"


def _records(data: dict) -> list[dict]:
    runs = data.get("runs", [])
    if isinstance(runs, dict):
        runs = list(runs.values())
    return [r for r in runs if isinstance(r, dict)]


def _first_line(path: Path) -> str | None:
    text = supervisor_status.read_regular(path, limit=65536)
    return None if text is None else text.split("\n", 1)[0].strip()


def _status(ctx, rec: dict) -> str:
    """The stored status, except that a `running` record whose process is gone shows what `super status` would save.

    Read-only: the registry is never written and nothing is signalled. Skipped once the sweep budget is spent.
    """
    stored = str(rec.get("status", "unknown"))
    if stored != "running" or ctx["remaining"]() <= 0:
        return stored
    try:
        if supervisor_status._alive(rec):
            return stored
        return supervisor_status.classify(ctx["cfg"], rec)[0]
    except Exception:
        return stored


def run(ctx) -> dict:
    data = statefile.load(Path(ctx["state_dir"]) / "runs.json")
    found = {}
    for rec in _records(data):
        label = f"{rec.get('name', '?')}-{rec.get('n', 0)}"
        found[label] = _status(ctx, rec)
        workspace = rec.get("workspace")
        if not workspace:
            continue
        head = _first_line(Path(workspace) / "orch-done.md")
        if head is not None:
            found[f"{label} report"] = head
        try:
            st = os.stat(Path(workspace) / "QUESTIONS.md")
            found[f"{label} questions"] = f"{st.st_size} bytes, mtime {int(st.st_mtime)}"
        except OSError:
            pass
    return found
