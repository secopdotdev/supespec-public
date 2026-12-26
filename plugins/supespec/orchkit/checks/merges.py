"""Merge commits that landed on the integration branch since the previous sweep."""

from orchkit.checks import run_cmd
from orchkit.integration import resolve

NAME = "merges"
LABEL = "merge"
EVENTS = True  # findings are one-off events, never "removed" on the next sweep


def run(ctx) -> dict:
    root = ctx["repo_root"]
    resolved = resolve(str(root), ctx["cfg"], ctx)
    ref = resolved.ref
    head = run_cmd(["git", "rev-parse", "--verify", "-q", f"{ref}^{{commit}}"], ctx,
                   f"git rev-parse {ref}", cwd=root).strip()
    seen = ctx["meta"].get("merges_seen")
    stored_ref = ctx["meta"].get("merges_ref")
    if stored_ref is not None and stored_ref != ref:
        seen = None  # the sha was taken on another ref (local vs origin); it says nothing about this one
    ctx["meta"]["merges_seen"] = head
    ctx["meta"]["merges_ref"] = ref
    found = {}
    if resolved.note:
        found[resolved.note] = ""  # printed as `merge: <note>` every sweep while the fallback is in use
    if not seen or seen == head:
        return found
    out = run_cmd(["git", "log", "--first-parent", "--merges", "--format=%h %s", f"{seen}..{ref}"],
                  ctx, "git log", cwd=root)
    for line in out.splitlines():
        sha, _, subject = line.partition(" ")
        found[sha] = subject
    return found
