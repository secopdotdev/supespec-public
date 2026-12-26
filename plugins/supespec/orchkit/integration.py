"""Resolve the integration branch for a verb that reads it: the local branch, else `origin/<b>`.

`resolve(root, cfg, ctx)` returns a `Resolved`. A name with neither a local branch nor an
`origin/<b>` ref is a `ConfigError`, never a traceback, and that includes a shallow clone with no
origin ref. Cleanup does not use this fallback: it deletes things, so it asks for a local branch.
"""

import re
import subprocess
from dataclasses import dataclass

from orchkit.checks import run_cmd
from orchkit.config import ConfigError

GIT_TIMEOUT_S = 15
LIST_MAX = 10
_EXIT = re.compile(r"exit \d+$")


@dataclass(frozen=True)
class Resolved:
    branch: str  # the configured name
    ref: str  # `<b>` or `origin/<b>`
    note: str | None  # set only when the ref is the origin one


def _git(root, argv, ctx, label) -> str | None:
    """stdout of `git <argv>`, or None when git exits non-zero. A timeout or a missing git raises RuntimeError."""
    full = ["git", *argv]
    if ctx is not None:
        try:
            return run_cmd(full, ctx, label, cwd=root, limit=GIT_TIMEOUT_S)
        except RuntimeError as exc:
            if _EXIT.search(str(exc)):
                return None
            raise
    try:
        proc = subprocess.run(full, capture_output=True, timeout=GIT_TIMEOUT_S, cwd=root)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{label} timed out after {GIT_TIMEOUT_S}s") from None
    except OSError as exc:
        raise RuntimeError(f"{label} could not run: {exc}") from exc
    if proc.returncode != 0:
        return None
    return proc.stdout.decode(errors="replace")


def _has(root, ref, ctx) -> bool:
    return _git(root, ["rev-parse", "--verify", "-q", f"{ref}^{{commit}}"], ctx, f"git rev-parse {ref}") is not None


def resolve(root: str, cfg: dict, ctx: dict | None = None) -> Resolved:
    branch = cfg["project"]["integration_branch"]
    if _has(root, f"refs/heads/{branch}", ctx):
        return Resolved(branch, branch, None)
    if _has(root, f"refs/remotes/origin/{branch}", ctx):
        ref = f"origin/{branch}"
        return Resolved(branch, ref, f"NOTE integration_branch {branch} resolved to {ref}")
    out = _git(root, ["for-each-ref", "--format=%(refname:short)", "refs/heads"], ctx, "git for-each-ref") or ""
    names = sorted(n for n in out.splitlines() if n)[:LIST_MAX]
    raise ConfigError(
        f'integration_branch "{branch}": no local branch and no origin/{branch}; '
        f'local branches: {", ".join(names) if names else "(none)"}'
    )
