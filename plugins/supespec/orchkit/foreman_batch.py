"""Ready records of a project that lands in batches: `<state_dir>/ready/<ID>.json`, one per plan waiting to land.

`orchkit super ready <ID> --sha <tip>` writes one, from the plan's worktree, by the session that holds the claim.
`orchkit super ready <ID> --failed "<why>"`, by the landing session that holds the claim, marks the plan not ready
and frees it. The foreman reads them (`foreman.py`), starts one landing session for them and removes those done with.

A record is data: a bad one is left out with a line.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from orchkit import OK, REPORT, USAGE, parallel, paths, progress_claims, progress_index as pi, progress_read as pr, statefile
from orchkit import progress_sync, progress_write
from orchkit.progress_page import PageError

SHA = re.compile(r"[0-9a-f]{40}")
BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")
TEXT = ("sha", "branch", "worktree", "session")


def _file(state_dir, ident: str) -> Path:
    return Path(state_dir) / "ready" / f"{ident}.json"


def read(state_dir) -> dict[str, dict]:
    """{plan ID: its record}; nothing is created to read."""
    found = {}
    for path in sorted((Path(state_dir) / "ready").glob("*.json")):
        try:
            data = statefile.load(path)
            if not (pi._PLAN_ID.fullmatch(path.stem) and all(isinstance(data.get(key), str) for key in TEXT)
                    and SHA.fullmatch(data["sha"]) and BRANCH.fullmatch(data["branch"])
                    and isinstance(data.get("ts"), (int, float))):
                raise ValueError("not a ready record")
        except (statefile.StateCorrupt, OSError, ValueError) as exc:
            print(f"orchkit: foreman: {path} left out: {exc}", file=sys.stderr)
            continue
        found[path.stem] = data
    return found


def drop(state_dir, ident: str) -> None:
    _file(state_dir, ident).unlink(missing_ok=True)


def _refuse(why: str) -> int:
    print(f"orchkit: super ready: {why}", file=sys.stderr)
    return REPORT


def _not_built(ctx: dict, tree: Path, ident: str, sha: str) -> str | None:
    """Why this worktree does not hold the finished plan at `sha`, or None."""
    code, head = pr._git(tree, "rev-parse", "HEAD")
    if code or pr._git(tree, "rev-parse", "--verify", "-q", f"{sha}^{{commit}}")[1].strip() != head.strip():
        return f"--sha {sha} is not the tip of this worktree"
    if progress_claims._branch(tree) in (ctx["cfg"]["project"]["integration_branch"], "detached"):
        return "run it from the plan's own branch"
    code, out = pr._git(tree, "status", "--porcelain", "-z", "--untracked-files=normal")
    if code or any(e and not (e.startswith("?? ") and e[3:].startswith(parallel.EXEMPT)) for e in out.split("\0")):
        return "commit every change first"  # an untracked file too: the suite ran with it and the sha lacks it
    try:  # the merge check: of the shared pages, a build branch changes only its own plan file
        if refused := progress_sync.check(ctx, tree, sha, [ident]):
            return "; ".join(refused)
    except progress_write.Refused as exc:
        return exc.message
    try:
        _row, plan = pr._plan_of(pr.Source(ctx, tree), ident)
    except (pr._Stop, PageError) as exc:
        return str(getattr(exc, "message", exc))
    if pi.replaced_by(plan.meta) is not None:
        return f"{ident} is superseded"
    if left := [t.id for t in plan.tasks if t.state.kind not in ("done", "dropped", "land")]:
        return f"{', '.join(left)} not done or dropped"
    return None


def main(argv: list[str], ctx: dict) -> int:
    """Entry for `super ready`; argv starts at the verb."""
    parser = argparse.ArgumentParser(prog="orchkit super ready")
    parser.add_argument("id")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--sha", help="the tip of the plan branch, built and checked")
    group.add_argument("--failed", help="why the landing left this plan out")
    try:
        args = parser.parse_args(argv[1:])
    except SystemExit as exc:
        return USAGE if exc.code else OK
    ident = args.id
    if ident == "S" or not pi._PLAN_ID.fullmatch(ident):
        return _refuse(f"{ident!r} is not a plan that lands in a batch")
    claim = progress_claims.Claims(ctx).all().get(ident)
    if claim is None or not progress_claims._mine(claim):
        return _refuse(f"this session does not hold the claim on {ident}")
    state, tree = Path(ctx["state_dir"]), Path(ctx["worktree_root"])

    if args.failed is not None:
        record = read(state).get(ident)
        why = " ".join(args.failed.split())
        if record is None or not why:
            return _refuse(f"no ready record of {ident}, or no reason")
        statefile.save(_file(state, ident), {**record, "failed": why})
        progress_claims._release(ctx, ident)
        print(f"not ready {ident}: {why}")
        return OK

    if why := _not_built(ctx, tree, ident, args.sha):
        return _refuse(why)
    _file(state, ident).parent.mkdir(parents=True, exist_ok=True)
    head = pr._git(tree, "rev-parse", "HEAD")[1].strip()
    statefile.save(_file(state, ident), {"plan": ident, "sha": head, "branch": progress_claims._branch(tree),
                                         "worktree": str(tree), "session": claim["session"], "ts": paths.now()})
    print(f"ready {ident} {head[:10]}")
    return OK
