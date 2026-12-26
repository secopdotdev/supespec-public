"""Files outside the project standard: the sweep's view of `orchkit layout check`.

A git or table failure raises, so the sweep reports the check as BROKEN; a root with no repository has nothing to
check. Every git call gets no more than the sweep's remaining time.
"""

from orchkit import layout_check

NAME = "layout"
LABEL = "layout"


def run(ctx) -> dict:
    with layout_check.within(ctx.get("remaining")):
        if not layout_check.has_repository(ctx["repo_root"]):
            return {}
        return {line: "" for line in layout_check.find(ctx["repo_root"], ctx["cfg"])}
