"""`orchkit progress init --project`: the files a project needs for the split layout.

Adds only what is missing, prints one `created|kept|skipped` line per file, never overwrites a file and never commits.
CLAUDE.md and `.claude/settings.json` are the two files added to when they exist: what is in them stays.
"""
from __future__ import annotations

import json
from pathlib import Path

from orchkit import OK, REPORT, layout, progress_index, progress_sources, roots, statemd
from orchkit.config import LEGACY_CONFIG_NAME

_TABLE = layout.load()
INTENT = _TABLE.files["intent"]
HANDOFFS = f"{layout.place(_TABLE, 'handoff')}/.gitkeep"
CONFIG = _TABLE.files["config"]
DOCTRINE = _TABLE.files["instructions"]
SETTINGS = ".claude/settings.json"
DENY = f"Read(./{_TABLE.files['overview']})"
LINES = (f"Before building, take the first open plan in {_TABLE.files['progress']}, read only that plan file and the newest "
         f"open file in {layout.place(_TABLE, 'handoff')}/.",
         f"Write new requests into a plan and its {_TABLE.files['progress']} row first; never read {_TABLE.files['overview']}.")
WORKTREE_LINE = _TABLE.instructions["worktrees"]
# The rule and the line of the page the roadmap replaced: a project that has them gets the new ones instead.
OLD_DENY = "Read(./docs/overview.md)"
OLD_LINE = "Write new requests into a plan and its progress.md row first; never read docs/overview.md."


class _Skip(Exception):
    """A file left alone; the message says why."""


def _inside(root: Path, rel: str) -> Path:
    target = root / rel
    if not target.resolve().is_relative_to(root.resolve()):
        raise _Skip("it links outside the tree")
    return target


def _new(root: Path, rel: str, data: bytes) -> str:
    target = _inside(root, rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(target, "xb") as handle:  # exclusive: never overwrites
            handle.write(data)
    except FileExistsError:
        return "kept"
    return "created"


def _page(root: Path, rel: str) -> str:
    target = _inside(root, rel)
    if _new(root, rel, (roots.package_root() / "templates" / "progress.md").read_bytes()) == "created":
        return f"created {rel}"
    if progress_index.layout(target.read_bytes().decode("utf-8")) == "legacy":
        return f"kept {rel} (legacy; use split)"
    return f"kept {rel}"


def _intent_template() -> bytes:
    installed = Path.home() / ".claude" / "templates"
    for source in (installed / INTENT, installed / INTENT.lower()):
        if source.is_file():
            return source.read_bytes()
    return (roots.package_root() / "templates" / INTENT).read_bytes()


def _branch(root: Path) -> str | None:
    """The default branch: origin's HEAD, else a local `main` or `master`, else the branch checked out."""
    code, out = progress_sources._git(root, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD")
    if code == 0 and out.strip():
        return out.strip().removeprefix("origin/")
    for name in ("main", "master"):
        if progress_sources._git(root, "rev-parse", "--verify", "-q", f"refs/heads/{name}")[0] == 0:
            return name
    return progress_sources.current_branch(root)


def _config(root: Path, ctx) -> str:
    used = getattr(ctx["cfg"], "config_file", None)
    if used is not None and used.name == LEGACY_CONFIG_NAME:  # a new file would hide the one in use
        return f"kept {CONFIG} (settings are read from {used.name})"
    branch = _branch(root) or ctx["cfg"]["project"]["integration_branch"]
    return f"{_new(root, CONFIG, f'[project]{chr(10)}integration_branch = {json.dumps(branch)}{chr(10)}'.encode())} {CONFIG}"


def _doctrine(root: Path) -> str:
    target = _inside(root, DOCTRINE)
    old = target.read_bytes() if target.exists() else b""
    present = old.decode("utf-8").splitlines()
    missing = [line for line in LINES if line not in present]
    if not any(WORKTREE_LINE in line for line in present):  # also as a list item: said once
        missing.append(WORKTREE_LINE)
    if OLD_LINE in present:
        new = LINES[1].encode("utf-8") if LINES[1] in missing else None
        kept = []
        for line in old.splitlines(keepends=True):
            body = line.rstrip(b"\r\n")
            if body != OLD_LINE.encode("utf-8"):
                kept.append(line)
            elif new is not None:
                kept.append(new + line[len(body):])
                missing.remove(LINES[1])
                new = None
        old = b"".join(kept)
        statemd._replace_file(target, old)
        if not missing:
            return f"created {DOCTRINE}"
    if not missing:
        return f"kept {DOCTRINE}"
    eol = b"\r\n" if b"\r\n" in old else b"\n"
    gap = b"" if not old else (eol if old.endswith(b"\n") else eol * 2)
    with open(target, "ab") as handle:  # append: what is there stays
        handle.write(gap + b"".join(line.encode("utf-8") + eol for line in missing))
    return f"created {DOCTRINE}"


def _settings(root: Path, overview: str = "") -> str:
    target = _inside(root, SETTINGS)
    existed = target.exists()
    data = json.loads(target.read_bytes().decode("utf-8")) if existed else {}
    permissions = data.setdefault("permissions", {}) if isinstance(data, dict) else None
    deny = permissions.setdefault("deny", []) if isinstance(permissions, dict) else None
    if not isinstance(deny, list):
        raise _Skip("permissions.deny cannot be added to this JSON")
    stale = OLD_DENY in deny and overview != OLD_DENY[len("Read(./"):-1]  # a config may still name that page
    if DENY in deny and not stale:
        return f"kept {SETTINGS}"
    if stale:
        deny[:] = [rule for rule in deny if rule != OLD_DENY]
    if DENY not in deny:
        deny.append(DENY)
    body = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    if not existed:
        return f"{_new(root, SETTINGS, body)} {SETTINGS}"
    statemd._replace_file(target, body)
    return f"created {SETTINGS}"


def run(ctx, root: Path) -> int:
    page = ctx["cfg"]["progress"]["page"]
    steps = ((page, lambda: _page(root, page)),
             (INTENT, lambda: f"{_new(root, INTENT, _intent_template())} {INTENT}"),
             (HANDOFFS, lambda: f"{_new(root, HANDOFFS, b'')} {HANDOFFS}"),
             (CONFIG, lambda: _config(root, ctx)),
             (DOCTRINE, lambda: _doctrine(root)),
             (SETTINGS, lambda: _settings(root, ctx["cfg"]["progress"]["overview"])))
    code = OK
    for name, step in steps:
        try:
            print(step())
        except (_Skip, OSError, ValueError) as exc:  # ValueError: not UTF-8, not JSON
            print(f"skipped {name} ({exc})")
            code = REPORT
    return code
