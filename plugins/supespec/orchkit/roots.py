"""The three roots, never mixed.

Package root: the orchkit package directory (templates, docs), from `__file__`. Under the plugin
it changes when the plugin updates, so nothing is ever written there.
Project root: the main checkout of the repository the cwd belongs to (the git common dir's
parent), so a worktree and its parent repo are one project.
State dir: persistent machine state, `$XDG_STATE_HOME/orchkit/<project-slug>`.
"""

import hashlib
import os
import re
import subprocess
from pathlib import Path

PACKAGE_TOKEN = "@package/"


def package_root() -> Path:
    return Path(__file__).resolve().parent


def _common_dir(cwd: Path) -> Path | None:
    """The repository's git common dir, or None when the cwd is not in a repository (or git cannot run)."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=cwd, capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    common = out.stdout.strip()
    if out.returncode != 0 or not common:
        return None
    return Path(common).resolve()


def project_root(cwd) -> Path:
    cwd = Path(cwd).resolve()
    common = _common_dir(cwd)
    return cwd if common is None else common.parent


def in_project(cwd) -> bool:
    """True when the cwd belongs to a git repository: only then is the cwd's project a place to keep state."""
    return _common_dir(Path(cwd).resolve()) is not None


def state_dir(project) -> Path:
    project = Path(project).resolve()
    base = os.environ.get("XDG_STATE_HOME") or str(Path(os.environ.get("HOME") or Path.home()) / ".local" / "state")
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", project.name).strip("-") or "project"
    digest = hashlib.sha256(str(project).encode()).hexdigest()[:8]
    return Path(base) / "orchkit" / f"{slug}-{digest}"


def resolve_package_path(s: str) -> Path:
    """Resolve `@package/<relative path>` to a path inside the package; anything else is an error."""
    if not s.startswith(PACKAGE_TOKEN) or s == PACKAGE_TOKEN:
        raise ValueError(f"not a {PACKAGE_TOKEN} path: {s!r}")
    root = package_root()
    path = (root / s[len(PACKAGE_TOKEN):]).resolve()
    if root not in path.parents:
        raise ValueError(f"{s!r} resolves outside the package")
    return path
