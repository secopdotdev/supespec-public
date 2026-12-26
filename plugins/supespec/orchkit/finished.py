"""Finish check for an agent role: did the agent end its cycle with its work in place?

  orchkit agent finished <role> <path> [--since ISO] [--base REF]

Exit 0 finished, 1 not finished (the reason is printed), 64 usage. `--since` is a cycle start: a
file older than it is a leftover from an earlier cycle and does not count (an ISO time without a
zone is read as UTC). `--base` belongs to the implementer only; `--since` is for the file roles.

  implementer   <path> is the root of a git worktree (not a sub-directory, not a plain directory
                inside some repository); it holds at least one commit beyond `--base REF`, and
                `git status` shows nothing except `__pycache__` paths
  reviewer      <path> is a file with a line `Verdict: <something>` (case-insensitive; `Verdict -`,
                `Verdict =` and bold or underscored markdown are accepted)
  researcher    <path> is a non-empty file
  orchestrator  <path> is a directory whose orch-done.md (for one more release REPORT.md, when orch-done.md is absent; or the report file itself) passes supespec's
                `validate-report` (line 1 `Status: <code>`; the grammar refuses a `report*` basename,
                so the supervised report is not called REPORT.md), or, for one more release, starts with MERGE READY, MERGED,
                HANDOFF READY, BLOCKED or WAITING ON (deprecated)

A reviewer or researcher file whose first line is `Status:` is judged by `validate-report` too.
`Status: DONE_WITH_CONCERNS` with `State: handoff` is finished: relaunch a fresh session, no review.
"""

import argparse
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

from orchkit import OK, REPORT, USAGE, roots

ROLES = ("implementer", "reviewer", "researcher", "orchestrator")
VERDICT = re.compile(r"^\W*verdict[ \t*_]*[:=-]\s*\S", re.IGNORECASE)
STATUSES = ("MERGE READY", "MERGED", "HANDOFF READY", "BLOCKED", "WAITING ON")
STATUS = re.compile("(?:" + "|".join(STATUSES) + r")\b")
REPORT_NAME = "orch-done.md"
LEGACY_REPORT_NAME = "REPORT.md"  # read for one more release when orch-done.md is absent
STATUS_FIRST = re.compile(r"Status:")
HANDOFF_STATE = re.compile(r"^State:[ \t]*handoff[ \t]*$", re.MULTILINE)
VALIDATE_TIMEOUT_S = 60
HANDOFF_NOTE = "handoff, relaunch a fresh session, no review"
GIT_TIMEOUT_S = 30
READ_LIMIT = 4_000_000


class _Usage(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _Usage(message)


def _read(path: str) -> str | None:
    from orchkit.supervisor_status import read_regular  # a lazy import: that module imports this one
    return read_regular(path, READ_LIMIT)


def validate_report_path():
    return roots.package_root().parent / "scripts" / "validate-report"


def _validated(path: str) -> str | None:
    """None when supespec's validate-report accepts the file (exit 0), else the reason (exit 1 or 2)."""
    try:
        proc = subprocess.run([sys.executable, "-I", str(validate_report_path()), path], capture_output=True,
                              timeout=VALIDATE_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"validate-report could not run: {exc}"
    if proc.returncode == 0:
        return None
    detail = proc.stderr.decode(errors="replace").strip().split("\n", 1)[0]
    kind = "failed" if proc.returncode == 1 else f"broke (exit {proc.returncode})"
    return f"validate-report {kind} on {path}" + (f": {detail}" if detail else "")


def _status_report(text: str, path: str) -> tuple[str | None, str]:
    """(reason or None, note) for a file whose first line is `Status:`."""
    why = _validated(path)
    handoff = HANDOFF_STATE.search(text.split("\n## ", 1)[0])
    return why, (HANDOFF_NOTE if why is None and handoff else "")


def _stale(path: str, since: float | None) -> str | None:
    try:
        mtime = os.stat(path).st_mtime
    except OSError as exc:
        return f"{path} cannot be read: {exc}"
    if since is not None and mtime < since:
        return f"{path} is older than the cycle start"
    return None


def _git(tree: str, *args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")}
    return subprocess.run(["git", "--no-optional-locks", "-C", tree, *args], capture_output=True,
                          timeout=GIT_TIMEOUT_S, env=env)


def _only_pycache(status_z: bytes) -> bool:
    entries = [e.decode(errors="replace") for e in status_z.split(b"\0") if e]
    i = 0
    while i < len(entries):
        code, names = entries[i][:2], [entries[i][3:]]
        if "R" in code or "C" in code:  # a rename or copy lists its source as the next entry
            i += 1
            names.append(entries[i] if i < len(entries) else "")
        if not all("__pycache__" in name.split("/") for name in names):
            return False
        i += 1
    return True


def _implementer(path: str, base: str) -> str | None:
    if not os.path.isdir(path):
        return f"{path} is not a directory"
    try:
        top = _git(path, "rev-parse", "--show-toplevel")
        if top.returncode != 0 or os.path.realpath(top.stdout.decode().strip()) != os.path.realpath(path):
            return f"{path} is not the root of a git worktree"
        count = _git(path, "rev-list", "--count", "--end-of-options", f"{base}..HEAD")
        if count.returncode != 0:
            return f"cannot count commits beyond {base}: {count.stderr.decode(errors='replace').strip()}"
        if int(count.stdout.decode().strip() or 0) < 1:
            return f"no commit beyond {base}"
        status = _git(path, "status", "--porcelain", "-z", "--untracked-files=all")
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return f"git failed: {exc}"
    if status.returncode != 0:
        return "git status failed"
    if not _only_pycache(status.stdout):
        return "the worktree has uncommitted or untracked files"
    return None


def check(role: str, path: str, since: float | None = None, base: str | None = None) -> tuple[bool, str]:
    """(finished, reason): the reason says what is missing, or what was found."""
    if not isinstance(path, str) or not path.strip():
        return False, "no path given"
    note = ""
    if role == "implementer":
        why = _implementer(path, base or "")
    elif role == "orchestrator":
        report = path if os.path.isfile(path) else os.path.join(path, REPORT_NAME)
        old_name = os.path.join(path, LEGACY_REPORT_NAME)
        if report != path and not os.path.exists(report) and os.path.isfile(old_name):
            report = old_name  # a run started before the rename: its brief said REPORT.md
            note = f"deprecated report name {LEGACY_REPORT_NAME}: write {REPORT_NAME}; accepted for one more release"
        why = _stale(report, since)
        if why is None:
            text = _read(report) or ""
            head = text.split("\n", 1)[0].strip()
            if STATUS_FIRST.match(head):
                why, note = _status_report(text, report)
            elif STATUS.match(head):
                note = (note + "; " if note else "") + f"deprecated first line {head!r}: use `Status: <code>`; accepted for one more release"
            else:
                why = f"{REPORT_NAME} has no status line first"
    else:
        text = _read(path)
        if text is None:
            why = f"{path} is not a readable file"
        elif role == "researcher":
            why = None if text.strip() else f"{path} is empty"
        else:
            why = None if any(VERDICT.match(line) for line in text.splitlines()) else "no Verdict line"
        if text is not None and STATUS_FIRST.match(text.split("\n", 1)[0].strip()):
            why, note = _status_report(text, path)
        why = why or _stale(path, since)
    if why is not None:
        return False, why
    return True, f"{role} finished" + (f": {note}" if note else "")


def _since(value: str) -> float:
    try:
        when = datetime.fromisoformat(value)
    except ValueError:
        raise _Usage(f"--since must be an ISO time, got {value!r}") from None
    return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()


def main(argv: list[str], ctx: dict) -> int:
    try:
        if not argv or argv[0] != "finished":
            raise _Usage("expected: finished <role> <path> [--since ISO] [--base REF]")
        parser = _Parser(prog="orchkit agent finished")
        parser.add_argument("role", choices=ROLES)
        parser.add_argument("path")
        parser.add_argument("--since")
        parser.add_argument("--base")
        args = parser.parse_args(argv[1:])
        if not args.path.strip():
            raise _Usage("the path is empty")
        since = None if args.since is None else _since(args.since)
        if args.role == "implementer" and (not args.base or args.base.startswith("-")):
            raise _Usage("implementer needs --base REF, which must not start with '-'")
    except _Usage as exc:
        print(f"orchkit: agent: {exc}", file=sys.stderr)
        return USAGE
    except SystemExit as exc:  # --help
        return int(exc.code or 0)
    ok, why = check(args.role, args.path, since, args.base)
    print(why if ok else f"not finished: {why}")
    return OK if ok else REPORT
