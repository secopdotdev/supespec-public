#!/usr/bin/env python3
"""orchkit SessionStart (resume|compact) hook: name the active STATE.md in one line.

Prints nothing when no workspace STATE.md has `Status: building`, or when the start brief is installed. Any error exits
0 silently.
"""
import glob
import os
import re
import sys
from pathlib import Path

PATTERNS = (".superpowers/sdd/*/STATE.md", ".claude/worktrees/*/.superpowers/sdd/*/STATE.md")
STATUS = re.compile(r"^Status:[ \t]*(\S+)[ \t]*$", re.M)


def split_page(tree):
    """True when the tree's progress page is the split layout; False when it is legacy or cannot be read."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
        from orchkit import config, progress_index

        page = Path(tree) / config.load(start=Path(tree))["progress"]["page"]
        return progress_index.layout(page.read_text(encoding="utf-8")) == "split"
    except Exception:
        return False


def main():
    # Super-doctrine's start brief, by this file name, already gives a new session its plan.
    if os.path.exists(os.path.expanduser("~/.claude/tools/start_brief.py")):
        return
    root = os.environ.get("CLAUDE_PROJECT_DIR")
    if not root:
        return
    best, best_mtime = None, None
    for pattern in PATTERNS:
        for path in glob.glob(os.path.join(glob.escape(root), pattern)):
            try:
                with open(path, encoding="utf-8") as handle:
                    text = handle.read(8192)
                match = STATUS.search(text)
                if not match or match.group(1) != "building":
                    continue
                mtime = os.path.getmtime(path)
            except (OSError, ValueError):
                continue
            if best_mtime is None or mtime > best_mtime:
                best, best_mtime = path, mtime
    if best is None:
        return
    rel = os.path.relpath(best, root)
    tree = best.rsplit(os.sep + ".superpowers" + os.sep, 1)[0]
    then = "run `orchkit progress next`" if split_page(tree) else "progress.md if present"
    line = f"orchkit: active STATE.md {rel}; read it first, then {then}."
    if "\n" in line:
        return
    sys.stdout.write(line + "\n")


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        pass
    sys.exit(0)
