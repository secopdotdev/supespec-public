"""Branches whose post-merge steps are still pending or failed; the sweep prints them every run."""

from pathlib import Path

from orchkit import statefile
from orchkit.checks import Finding

NAME = "post_merge"
LABEL = "post-merge"
STANDING = True  # printed on every sweep until the record is ok


def _step(record: dict, wanted: str) -> str:
    step = record.get("pending_step")
    if step:
        return str(step)
    for name, state in (record.get("steps") or {}).items():
        if state == wanted:
            return str(name)
    return "?"


def run(ctx) -> dict:
    data = statefile.load(Path(ctx["state_dir"]) / "post-merge.json")
    found = {}
    for branch, record in sorted((data.get("branches") or {}).items()):
        status = record.get("status") if isinstance(record, dict) else None
        if status == "pending":
            word, step = "PENDING", _step(record, "PENDING")
        elif status == "failed":
            word, step = "FAILED", _step(record, "FAIL")
        else:
            continue
        found[branch] = Finding(f"{word} {step}", f"post-merge {branch} {word} {step}")
    return found
