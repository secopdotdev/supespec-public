"""Commits ahead of the integration branch that carry no `Task:` trailer.

Report-only: it runs `git log` and `git symbolic-ref`, nothing else. It lists each non-merge commit in
`<integration ref>..HEAD` without a `Task:` trailer, by short sha. It is silent when HEAD is the integration
branch itself. The ref comes from `integration.resolve`, so a missing branch is a config error (BROKEN), not
a finding.
"""

import re

from orchkit import integration
from orchkit.checks import run_cmd

NAME = "trailers"
LABEL = "task trailer"

VALUE = "commit has no Task: trailer"
_EXIT_1 = re.compile(r"exit 1$")


def _current_branch(root, ctx) -> str | None:
    try:
        return run_cmd(["git", "symbolic-ref", "-q", "--short", "HEAD"], ctx, "git symbolic-ref", cwd=root).strip()
    except RuntimeError as exc:
        if _EXIT_1.search(str(exc)):
            return None  # detached HEAD
        raise


def run(ctx) -> dict:
    root = str(ctx["repo_root"])
    resolved = integration.resolve(root, ctx["cfg"], ctx)
    if _current_branch(root, ctx) == resolved.branch:
        return {}
    out = run_cmd(["git", "log", "--no-merges", "--format=%h%x00%(trailers:key=Task,valueonly)", f"{resolved.ref}..HEAD"],
                  ctx, "git log", cwd=root)
    found: dict[str, str] = {}
    current = None
    for line in out.splitlines():
        if "\0" in line:  # a new commit: `<sha>\0<first trailer value, if any>`
            current, first = line.split("\0", 1)
            if current:
                found[current] = VALUE
            line = first
        if current and line.strip():
            found.pop(current, None)
    return found
