"""Keep-list: patterns of long-lived processes that the sweep's `procs` check must not report.

  orchkit procs keep "<pattern>" --reason "<text>"   add a pattern
  orchkit procs list                                  show the patterns (exit 2 when a line is invalid)
  orchkit procs drop "<pattern>"                      remove a pattern

The list is `<state_dir>/keep.txt`: one pattern per line, a tab, then the reason. A relative
`state_dir` resolves against the main checkout (`git rev-parse --git-common-dir`), so a worktree
reads and writes the same file; an absolute one that lies inside a worktree is mapped to the same
place in the main checkout. A pattern hides every process whose command line contains it, so a line
is checked when it is added and again on every read: a pattern or reason under 8 characters, an empty
or padded or non-printable pattern, or a pattern that matches the sweep itself, the calling process
or one of its non-shell ancestors is invalid. An invalid line is never honoured; the sweep reports it.
A shell ancestor is tested by its argv[0] only, because its `-c` text is the caller's own command.
"""

import argparse
import contextlib
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from orchkit import BROKEN, OK, REPORT, USAGE, statefile
from orchkit.checks import SHELLS, processes
from orchkit.supervisor_status import read_regular

MIN_LEN = 8
FILE = "keep.txt"
LOCK_TRIES = 30
LOCK_RETRY_S = 0.1


def _git(start, *args) -> str | None:
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")}
    try:
        out = subprocess.run(["git", "-C", str(start), *args], capture_output=True, text=True,
                             timeout=10, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None if out.returncode == 0 else None


def state_dir(cfg, start) -> Path:
    """The configured state directory, moved from a worktree to the main checkout."""
    d = Path(cfg["project"]["state_dir"])
    top = _git(start, "rev-parse", "--show-toplevel")
    common = _git(start, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if top is None or common is None:
        return d if d.is_absolute() else Path(start) / d
    top, common = Path(top).resolve(), Path(common).resolve()
    main = common.parent if common.name == ".git" else top
    if not d.is_absolute():
        return main / d
    try:
        return main / d.resolve().relative_to(top)
    except ValueError:
        return d


def keep_path(cfg, start) -> Path:
    return state_dir(cfg, start) / FILE


def _me() -> int:
    return os.getpid()


def protected_texts(procs: list[dict], include_self: bool) -> list[str]:
    """Command-line texts a pattern must not match: the sweep, the caller and its non-shell ancestors."""
    launcher = Path(__file__).resolve().parents[1] / "bin" / "orchkit"
    texts = [f"python3 {launcher} sweep", f"{sys.executable} -m orchkit sweep"]
    by_pid = {p["pid"]: p for p in procs}
    cur = by_pid.get(_me())
    if cur and include_self:
        texts.append(" ".join(cur["argv"]))
    seen = {_me()}
    while cur and cur["ppid"] not in seen:
        seen.add(cur["ppid"])
        cur = by_pid.get(cur["ppid"])
        if cur:
            shell = os.path.basename(cur["argv"][0]).lstrip("-") in SHELLS
            texts.append(cur["argv"][0] if shell else " ".join(cur["argv"]))
    return texts


def problem(pattern: str, reason: str, texts: list[str]) -> str | None:
    """Why a (pattern, reason) pair is not acceptable, or None."""
    if not pattern.strip() or pattern != pattern.strip() or not pattern.isprintable():
        return "the pattern is empty, padded with whitespace or not printable"
    if len(pattern) < MIN_LEN:
        return f"the pattern is under {MIN_LEN} characters"
    if len(reason.strip()) < MIN_LEN or reason != reason.strip() or not reason.isprintable():
        return f"the reason is under {MIN_LEN} characters or not plain text"
    if any(pattern in t for t in texts):
        return "the pattern matches the sweep or a process that runs this command"
    return None


def load(cfg, start, procs=None) -> tuple[list[tuple[str, str]], list[str]]:
    """(valid (pattern, reason) pairs, problems) read from keep.txt; every line is validated again."""
    path = keep_path(cfg, start)
    text = read_regular(path)
    if text is None:
        return [], ([f"{path} is not a readable regular file"] if os.path.lexists(path) else [])
    texts = protected_texts(processes() if procs is None else procs, include_self=True)
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    entries, problems = [], []
    for number, line in enumerate(lines, 1):
        pattern, tab, reason = line.partition("\t")
        why = problem(pattern, reason, texts) if tab else "no tab-separated reason"
        if why:
            problems.append(f"line {number}: {why}")
        else:
            entries.append((pattern, reason))
    return entries, problems


def _rewrite(path: Path, edit) -> str | None:
    """Apply edit(lines) -> message-or-None under the file lock; save the lines when it changed them."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.ExitStack() as stack:
        for _ in range(LOCK_TRIES):
            try:
                stack.enter_context(statefile.locked(path, nonblocking=True))
                break
            except statefile.Busy:
                time.sleep(LOCK_RETRY_S)
        else:
            raise RuntimeError(f"{path} is locked by another process")
        lines = (read_regular(path) or "").split("\n")
        if lines[-1] == "":
            lines.pop()
        before = list(lines)
        message = edit(lines)
        if lines != before:
            fd, tmp = tempfile.mkstemp(prefix=".keep.", suffix=".tmp", dir=path.parent)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write("".join(f"{line}\n" for line in lines))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        return message


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def main(argv: list[str], ctx: dict) -> int:
    verbs = {"keep": "keep PATTERN --reason TEXT", "list": "list", "drop": "drop PATTERN"}
    try:
        if not argv or argv[0] not in verbs:
            raise ValueError("expected one of: " + "; ".join(verbs.values()))
        parser = _Parser(prog=f"orchkit procs {argv[0]}")
        if argv[0] != "list":
            parser.add_argument("pattern")
        if argv[0] == "keep":
            parser.add_argument("--reason", required=True)
        args = parser.parse_args(argv[1:])
    except ValueError as exc:
        print(f"orchkit: procs: {exc}", file=sys.stderr)
        return USAGE
    except SystemExit as exc:  # --help
        return int(exc.code or 0)
    path = keep_path(ctx["cfg"], ctx["repo_root"])
    if argv[0] == "list":
        entries, problems = load(ctx["cfg"], ctx["repo_root"])
        for pattern, reason in entries:
            print(f"{pattern}\t{reason}")
        for why in problems:
            print(f"orchkit: BROKEN keep list: {why}", file=sys.stderr)
        return BROKEN if problems else OK
    if argv[0] == "keep":
        why = problem(args.pattern, args.reason, protected_texts(processes(), include_self=False))
        if why:
            print(f"orchkit: procs keep refused: {why}", file=sys.stderr)
            return USAGE

        def add(lines):
            if any(entry.partition("\t")[0] == args.pattern for entry in lines):
                return "already kept"
            lines.append(f"{args.pattern}\t{args.reason}")
            return None

        message = _rewrite(path, add)
        print(message or f"kept {args.pattern}")
        return OK

    def drop(lines):
        left = [entry for entry in lines if entry.partition("\t")[0] != args.pattern]
        if len(left) == len(lines):
            return "not in the keep list"
        lines[:] = left
        return None

    message = _rewrite(path, drop)
    print(message or f"dropped {args.pattern}")
    return REPORT if message else OK
