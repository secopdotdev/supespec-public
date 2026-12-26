"""The keep list (`orchkit procs keep`): BROKEN when a line is invalid, since an invalid line is not honoured."""

from orchkit import keep
from orchkit.checks import processes

NAME = "keepfile"
LABEL = "keep"


def run(ctx) -> dict:
    _entries, problems = keep.load(ctx["cfg"], ctx["repo_root"], processes())
    if problems:
        raise RuntimeError(f"keep.txt has invalid lines, ignored: {'; '.join(problems)}")
    return {}
