"""The files that say where `orchkit progress split` puts things: `--names` and `--plan-map`. Pure text in."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from orchkit import progress_index as pi, progress_write


@dataclass
class Named:
    name: str
    objective: str = ""
    needs: list[str] = field(default_factory=list)  # plan IDs
    touches: str = ""


def read_names(text: str) -> dict[str, Named]:
    """{old section or plan ID: what it is called}: tab-separated key, name, then optionally objective, needs
    (comma-separated plan IDs) and touches. `#` starts a comment line."""
    out: dict[str, Named] = {}
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        key, name, objective, needs, touches, *_more = [c.strip() for c in (line + "\t" * 4).split("\t")]
        if not key or not name or len(name) > pi.MAX_NAME or any(c in name for c in "[]|"):
            raise progress_write.Refused(f"--names: {line!r}: give an old section or plan ID, a tab, and a name of at "
                                         f"most {pi.MAX_NAME} characters; nothing written")
        out[key] = Named(name, objective, [n.strip() for n in needs.split(",") if n.strip() not in ("", "-")],
                         "" if touches == "-" else touches)
    return out


STATES = ("kept", "merged", "done", "dropped", "later")
_MARKS = " \t`*."


@dataclass
class Mapped:
    name: str  # the task's row name on the old page
    plan: str  # plan ID; "" for work no plan has
    state: str  # one of STATES
    reason: str


@dataclass
class PlanMap:
    tasks: dict[str, Mapped]  # by `key` of the row name
    files: list[tuple[str, str, str]]  # (old plan file, state, plan ID)
    names: dict[str, Named] = field(default_factory=dict)  # by plan ID

    def target(self, task: Mapped) -> str:
        """The key of the row a `merged` task folds into: the longest name its reason starts with."""
        said = task.reason.strip(_MARKS).casefold()
        found = [k for k, t in self.tasks.items() if t.state != "merged" and said.startswith(k)]
        if not found:
            raise progress_write.Refused(f"--plan-map: {task.name!r} is merged and {task.reason!r} names no row "
                                         "that stays; nothing written")
        return max(found, key=len)


def key(name: str) -> str:
    """A row name as two files may write it: without emphasis, code marks and letter case."""
    return " ".join(name.split()).strip(_MARKS).casefold()


def plan_id(said: str) -> str:
    """`P01` is written `R1`, the form the index takes; `R1` stays; `-` is no plan."""
    if said in ("", "-"):
        return ""
    if found := re.fullmatch(r"[PR](\d+)", said):
        return f"R{int(found[1])}"
    raise progress_write.Refused(f"--plan-map: {said!r} is no plan ID (`P01`, `R1` or `-`); nothing written")


def read_map(text: str, names: dict[str, Named]) -> PlanMap:
    """Tab-separated kind, old ID, plan ID, state, reason. The kinds `task` and `plan-file` are read, `page-plan` (the
    index of the old page, which is not moved) and the header line are not. `names` are the `--names` lines, by plan."""
    out = PlanMap({}, [], {plan_id(k): Named(v.name, v.objective, [plan_id(n) for n in v.needs], v.touches)
                           for k, v in names.items()})
    for line in text.splitlines():
        kind, old, plan, state, reason, *_more = [c.strip() for c in (line + "\t" * 4).split("\t")]
        if kind == "plan-file":
            out.files.append((old, state, plan_id(plan)))
        if kind != "task":
            continue
        if state not in STATES or not key(old) or key(old) in out.tasks:
            raise progress_write.Refused(f"--plan-map: {line!r}: give each task once, with a state of "
                                         f"{', '.join(STATES)}; nothing written")
        out.tasks[key(old)] = Mapped(old, plan_id(plan), state, reason)
    if not out.tasks:
        raise progress_write.Refused("--plan-map: no `task` line; nothing written")
    return out


TASK_STATES = ("build", "land", "later", "yours", "done")


def read_states(text: str) -> list[tuple[str, str, str]]:
    """(task title, state, evidence) of each `--states` line: tab-separated; `#` starts a comment line."""
    out: list[tuple[str, str, str]] = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        title, state, evidence, *_more = [c.strip() for c in (line + "\t" * 2).split("\t")]
        if not title or state not in TASK_STATES or not evidence:
            raise progress_write.Refused(f"--states: {line!r}: give a task title, a tab, one of "
                                         f"{', '.join(TASK_STATES)}, a tab and the evidence; nothing written")
        out.append((title, state, evidence))
    return out


def superseded(text: str, by: str) -> str:
    """A plan file with `status: superseded` and `superseded_by` in its header; unchanged when the header does not have
    the lines `progress check` asks of a header with a status (`type`, `date`, `item`)."""
    said = text.replace("\r\n", "\n")
    if not (found := re.match(r"---\n(.*?\n)---\n", said, re.S)):
        return text
    head = found[1].splitlines()
    if not {"type", "date", "item"} <= {line.split(":")[0].strip() for line in head}:
        return text
    head = [line for line in head if line.split(":")[0].strip() not in ("status", "superseded_by")]
    return "\n".join(["---", *head, "status: superseded", f"superseded_by: {by}", "---", ""]) + said[found.end():]
