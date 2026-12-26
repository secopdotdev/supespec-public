"""`orchkit progress overlap --json`: do these paths meet a plan another session holds? The contract is in the README.

A path is compared with the `Touches` entries of the index rows of claimed plans, never guessed. Each session is refused
once per other plan; `<state_dir>/overlap-told.json` remembers it, under the claims lock.
"""
from __future__ import annotations

import json
import os
import sys
from fnmatch import fnmatchcase
from pathlib import Path

from orchkit import OK, USAGE, parallel, progress_claims as pc, progress_index as pi, progress_read as pr, progress_write

USE = 'overlap needs --json and, on stdin, {"session": "<id>", "paths": [...], "commit": false}'


def _request(raw: str) -> tuple[str, list[str], bool] | None:
    try:
        data = json.loads(raw)
        session, paths, commit = data["session"], data["paths"], data.get("commit", False)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None
    if not (isinstance(session, str) and session and isinstance(paths, list) and isinstance(commit, bool)
            and all(isinstance(p, str) and p for p in paths)):
        return None
    return session, paths, commit


def _inside(root: Path, paths: list[str]) -> list[str]:
    """The paths relative to the tree, POSIX style; one outside it is dropped. A relative path starts at the cwd."""
    top = root.resolve()
    out = []
    for path in paths:
        full = Path(os.path.realpath(path))
        if full != top and full.is_relative_to(top):
            out.append(full.relative_to(top).as_posix())
    return out


def _changed(root: Path) -> list[str]:
    """What a commit of the tracked changes would hold, relative to the tree."""
    code, out = pr._git(root, "diff", "--name-only", "-z", "--no-renames", "HEAD")
    return [name for name in out.split("\0") if name] if code == 0 else []


def _meets(path: str, touches: list[str]) -> bool:
    """Whether a file of this tree is under a `Touches` entry; one that cannot be read covers every file."""
    for entry in map(parallel.norm_path, touches):
        if entry is None or path == entry or path.startswith(entry + "/") or fnmatchcase(path, entry):
            return True
    return False


def _claimants(ctx: dict, root: Path, rows: list[pi.Row], claims: dict[str, dict]) -> list[dict]:
    """Who holds which plan: the live claims, then the fetched branches of `origin` for open plans with none."""
    out = [{"plan": ident, "branch": c["branch"], "worktree": c["worktree"], "session": c["session"]}
           for ident, c in claims.items()]
    held = {ident.partition(".")[0] for ident in claims}
    heads = pc._fetched(root)  # no network: a hook calls this before every edit
    for row in rows:
        if row.id not in held and pr.unfinished(row.state):
            if name := pc._pushed(ctx, root, heads, row.id):
                out.append({"plan": row.id, "branch": f"origin/{name}", "worktree": "", "session": ""})
    return out


def _untold(ctx: dict, session: str, found: list[dict]) -> list[dict]:
    """The entries this session has not been refused for yet, now noted as told."""
    state = Path(ctx["state_dir"])
    progress_write.make_state(state)
    path = state / "overlap-told.json"
    with pc._guard(ctx):
        try:
            told = json.loads(path.read_text(encoding="utf-8"))
            seen = set(told.get(session, []))
        except (OSError, ValueError, AttributeError, TypeError):
            told, seen = {}, set()
        new = [entry for entry in found if entry["plan"] not in seen]
        if new:
            told[session] = sorted(seen | {entry["plan"] for entry in new})
            tmp = path.with_suffix(".tmp")  # one writer at a time: the guard is held
            tmp.write_text(json.dumps(told), encoding="utf-8")
            os.replace(tmp, path)
    return new


def _decide(ctx: dict, root: Path, session: str, paths: list[str]) -> dict:
    source = pr.Source(ctx, root)
    try:
        rows = source.index()
    except pr._Stop:  # no page, or a legacy one: nothing to compare
        return {"decision": "ok"}
    claims = pc.Claims(ctx).all()
    holders = _claimants(ctx, root, rows, claims)
    by_id = {row.id: row for row in rows}
    found = []
    for holder in holders:
        row = by_id.get(holder["plan"].partition(".")[0])
        if row is None or holder["session"] == session:
            continue
        if shared := [p for p in paths if _meets(p, row.touches)]:
            found.append({**holder, "paths": shared})
    new = _untold(ctx, session, found) if found else []
    if not new:
        return {"decision": "ok"}

    taken = {holder["plan"].partition(".")[0] for holder in holders} - {"S"}  # S is claimed task by task
    done = source.done_ids()
    later = pr.later_held(source, rows, done)
    free = [r for r in pr.eligible(rows, done, lambda ident: ident in taken) if r.id not in later]
    free = next((r for r in free if not any(_meets(p, r.touches) for p in paths)), None)
    who = "; ".join(f"{e['plan']} (branch {e['branch']}, session {e['session'] or 'unknown'}) on "
                    f"{', '.join(e['paths'])}" for e in new)
    after = f"Next free plan: {free.id} {free.title} ({free.path})." if free else "No other plan is free."
    return {"decision": "refuse",
            "reason": f"Another session holds these paths: {who}. {after} The same call again is allowed.",
            "with": new, "next": {"id": free.id, "title": free.title, "path": free.path} if free else None}


def overlap_cmd(argv: list[str], ctx: dict, root: Path) -> int:
    """`overlap --json`, the request on stdin."""
    request = _request(sys.stdin.read()) if argv == ["--json"] else None
    if request is None:
        print(f"orchkit: progress: {USE}", file=sys.stderr)
        return USAGE
    session, paths, commit = request

    def work() -> int:
        named = _inside(root, paths)
        if commit:
            named += _changed(root)
        print(json.dumps(_decide(ctx, root, session, list(dict.fromkeys(named)))))
        return OK

    return pr._run("overlap", work)
