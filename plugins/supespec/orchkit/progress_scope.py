"""`orchkit progress scope`: is every task of a plan something the user asked for?

`scope <ID>` prints the prompt for one fresh reader: the user's typed words (U lines), Claude's proposals (P lines) and
the task titles, nothing else. `scope <ID> --record FILE` applies the reader's answer to the plan file in this worktree:
a task set aside is dropped with the reason, a folded one hands its check to the task it belongs to, and a list of the
core tasks is kept. `doing` and `next` ask `unchecked` before a build goes on.
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

from orchkit import OK, REPORT, USAGE, progress_index as pi, progress_read as pr, progress_write
from orchkit.progress_page import PageError

SECTION = "Scope check"
SMALL_ID = "S"  # one or two tasks the user asked for by name: never checked

_SAID = re.compile(r"^>? ?([UP]\d+):\s*(.*)$")  # further in, it is part of the line before: a user may type "P1:" too
_ANSWER = re.compile(r"^(?:[-*]\s+)?`?((?:R\d+[a-z]?)\.\d+)`?:?\s+(core|fold|later|drop)\b[\s:]*(.*)$", re.I)
_READ = re.compile(r"^Read \d{4}-\d{2}-\d{2} against the U lines: ")
_KEPT = re.compile(r"^- ((?:R\d+[a-z]?)\.\d+) core \((.*?)\): (.*)$")
_MARK = re.compile(r"(?:^\r?\n)?^\*\*Not built as a task:\*\* .*\r?\n(?:Approvals: none\r?\n)?", re.M)
_ASK = """\
You see only what a person typed and the task titles of a plan made from it. Read no file and run no command.

## What the person typed (U) and what Claude proposed (P)

{requirement}

## Tasks

{tasks}

For each task ask: without it, would what the U lines ask for not work, lose data or expose a secret? A P line counts
only as far as a U line accepts it. A plan may be all core: don't cut to look useful. Setup, docs, tests, review and
release belong to a task; as tasks of their own they are core when the work can't be delivered without them.

Answer with one line per task and nothing else, the reason in ten words at most:

<task ID> core U<n> <reason>
<task ID> fold <ID of the task it belongs in> <reason>
<task ID> later <reason>
<task ID> drop <reason>
"""


@dataclass
class Verdict:
    kind: str
    ref: str = ""  # core: a U line; fold: a task
    why: str = ""


def user_lines(requirement: str) -> dict[str, str]:
    """{"U1": the words}, a line that continues one included; empty for a plan written before U lines existed."""
    out, last = {}, None
    for line in requirement.splitlines():
        if hit := _SAID.match(line.rstrip()):
            last = hit[1] if hit[1][0] == "U" else None
            if last:
                out[last] = hit[2]
        elif not line.strip("> \t"):
            last = None
        elif last:
            out[last] += " " + line.strip().lstrip(">").strip()
    return out


def _live(plan: pi.Plan) -> list[pi.Task]:
    return [t for t in plan.tasks if t.state.kind in ("open", "waiting")]


def _recorded(text: str) -> dict[str, str]:
    """{task ID: title} of the core tasks the last answer left in the plan."""
    found = (_KEPT.match(line.rstrip("\r")) for line in pi._section_body(text, SECTION).splitlines())
    return {m[1]: m[3] for m in found if m}


def unchecked(plan: pi.Plan, plan_id: str) -> list[str]:
    """The live tasks no reader has called core under their present title. A plan without U lines is older than the
    check and is left alone."""
    if plan_id == SMALL_ID or not user_lines(plan.requirement):
        return []
    known = _recorded(plan.text)
    return [t.id for t in _live(plan) if known.get(t.id) != " ".join(t.title.split())]


def refusal(plan: pi.Plan, plan_id: str) -> str | None:
    """What stops a build of this plan, with the command that fixes it; None when nothing does."""
    if not (missing := unchecked(plan, plan_id)):
        return None
    what = f"{', '.join(missing)} came after the scope check" if _recorded(plan.text) else "no scope check yet"
    return f"progress: {plan_id}: {what}; run `orchkit progress scope {plan_id}`"


# ---------------------------------------------------------------- the answer

def _answers(reply: str, plan: pi.Plan) -> dict[str, Verdict]:
    """One verdict per live task; raises _Stop naming what is missing or not usable."""
    live, words = {t.id for t in _live(plan)}, user_lines(plan.requirement)
    out: dict[str, Verdict] = {}
    for line in reply.splitlines():
        hit = _ANSWER.match(line.strip())
        if not hit:
            continue
        ident, kind, rest = hit[1], hit[2].lower(), hit[3].strip()
        if ident not in live:
            raise pr._Stop(REPORT, f"progress: the answer names {ident}, which is not an open task")
        if ident in out:
            raise pr._Stop(REPORT, f"progress: the answer has two lines for {ident}")
        ref = ""
        if kind in ("core", "fold"):
            ref, _, rest = rest.partition(" ")
            ref = ref.strip("`:,;.()")
            if kind == "core" and ref not in words:
                raise pr._Stop(REPORT, f"progress: {ident} is core but names no U line of the plan")
            if kind == "fold" and (ref == ident or ref not in live):
                raise pr._Stop(REPORT, f"progress: {ident} folds into {ref or 'nothing'}, which is not another open task")
        out[ident] = Verdict(kind, ref, " ".join(rest.split()).lstrip("-: "))
    if missing := sorted(live - set(out), key=_number):
        raise pr._Stop(REPORT, f"progress: the answer has no line for {', '.join(missing)}")
    return out


def _number(ident: str) -> int:
    return int(ident.rpartition(".")[2])


def _plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def _keep(verdicts: dict[str, Verdict], keeps: list[str], plan: pi.Plan) -> None:
    """The author's own keeps: `<task> <U line> <words>`, the words being in that line."""
    words = user_lines(plan.requirement)
    for value in keeps:
        ident, line, said = (value.split(None, 2) + ["", "", ""])[:3]
        if ident not in verdicts or line not in words:
            raise pr._Stop(REPORT, f"progress: --keep needs an open task and a U line, not {value!r}")
        quote = _plain(said)
        if len(quote.split()) < 3 or f" {quote} " not in f" {_plain(words[line])} ":
            raise pr._Stop(REPORT, f"progress: --keep {ident}: quote at least 3 words that {line} holds")
        verdicts[ident] = Verdict("core", line, "kept by the author")


def _settle(verdicts: dict[str, Verdict], tasks: list[pi.Task]) -> list[str]:
    """Makes the answer fit the Needs, keeping a task whenever in doubt. Returns one line per task kept that way."""
    waits = {t.id: t.needs + pi.waits(t.state) for t in tasks}
    notes, needs = [], {ident: [n for n in wants if n in verdicts] for ident, wants in waits.items()}

    def stay(ident: str, why: str) -> None:
        verdicts[ident] = Verdict("core", "kept", why)
        notes.append(f"kept {ident}: {why}")

    def home(ident: str) -> str:
        """Where a fold ends: a fold into a folded task goes where that one goes."""
        for _ in verdicts:
            ident = verdicts[ident].ref if verdicts[ident].kind == "fold" else ident
        return ident

    waiting = {t.id for t in tasks if t.state.kind == "waiting"} | {ref for t in tasks for ref in pi.waits(t.state)}
    for task in tasks:  # the mark means built after the Core tasks, not unasked
        if verdicts[task.id].kind == "later" and pi.later(task):
            stay(task.id, "it is marked (Later), so it is built after the Core tasks")
    for ident in list(verdicts):
        if verdicts[ident].kind == "fold" and ident in waiting:
            stay(ident, "it waits, or a task waits for it")
        if verdicts[home(ident)].kind == "fold":
            stay(ident, "its fold comes back to itself")
    while pair := next(((i, home(n)) for i in needs for n in needs[i]
                        if verdicts[home(i)].kind == "core" != verdicts[home(n)].kind), None):
        stay(pair[1], f"{pair[0]} needs it")
    for ident, verdict in list(verdicts.items()):
        if verdict.kind == "fold":
            end = home(ident)
            verdicts[ident] = Verdict("fold", end, verdict.why) if verdicts[end].kind == "core" else \
                Verdict("later", "", f"part of {end}")
    folded = {i: v.ref for i, v in verdicts.items() if v.kind == "fold"}
    left: dict[str, set[str]] = {}
    for ident, wants in needs.items():
        into = folded.get(ident, ident)
        left.setdefault(into, set()).update({folded.get(n, n) for n in wants} - {into})
    while free := [i for i, wants in left.items() if not wants & set(left)]:
        for ident in free:
            del left[ident]
    if left:
        for ident in folded:
            stay(ident, "folding would make the needs go in a circle")
    return notes


def _applied(text: str, plan: pi.Plan, verdicts: dict[str, Verdict]) -> str:
    """The plan text with the answer in its table, its task sections and its list of core tasks."""
    today, tasks = pi.today(), {t.id: t for t in _live(plan)}
    folded = {i: v.ref for i, v in verdicts.items() if v.kind == "fold"}
    for ident, task in tasks.items():
        verdict = verdicts[ident]
        if verdict.kind == "core":
            guests = [tasks[i] for i, into in folded.items() if into == ident]
            wants = list(task.needs)
            for guest in guests:
                wants += guest.needs
            wants = [folded.get(n, n) for n in wants]
            wants = [n for n in dict.fromkeys(wants) if n != ident]
            cells = {"Needs": ", ".join(wants) or "-"}
            refs = pi.waits(task.state) if task.state.new else []
            if any(ref in folded for ref in refs):  # else it would wait for a dropped task for ever
                left = [r for r in dict.fromkeys(folded.get(ref, ref) for ref in refs) if r != ident]
                cells["State"] = f"blocked {', '.join(left)}" if left else "open"
            if guests:
                cells["Done when"] = "; ".join([task.done_when, *(f"and {g.title}: {g.done_when}" for g in guests)])
        else:
            why = {"fold": f"folded into {verdict.ref}", "later": "later: not asked for", "drop": "not needed"}[verdict.kind]
            cells = {"State": f"dropped {today} " + why + (f" ({verdict.why})" if verdict.why else "")}
        text = pi.set_cells(text, task.line, cells)
    for ident, verdict in verdicts.items():
        text = _marked(text, _number(ident), verdict)
    return _with_list(text, [(t, verdicts[i]) for i, t in tasks.items() if verdicts[i].kind == "core"], verdicts)


def _marked(text: str, n: int, verdict: Verdict) -> str:
    """A task that is not built says so under its heading too: a reader of the sections alone would build it."""
    try:
        section = pi.task_section(text, n)
    except PageError:
        return text  # a table row without a section has nothing to build from
    start = text.index(section)
    head, _newline, rest = section.partition("\n")
    rest = _MARK.sub("", rest, count=1)  # set aside once, opened again by hand
    if verdict.kind != "core":
        said = f"done as part of {verdict.ref}" if verdict.kind == "fold" else "set aside by the scope check"
        cr = "\r" if head.endswith("\r") else ""
        rest = f"{cr}\n**Not built as a task:** {said}.{cr}\nApprovals: none{cr}\n{rest}"
    return f"{text[:start]}{head}\n{rest}{text[start + len(section):]}"


def _with_list(text: str, core: list[tuple[pi.Task, Verdict]], verdicts: dict[str, Verdict]) -> str:
    """`## Scope check` directly under the task table, the last one replaced. A done task's line is not needed."""
    count = [f"{sum(v.kind == kind for v in verdicts.values())} {name}"
             for kind, name in (("core", "core"), ("fold", "folded"), ("later", "later"), ("drop", "not needed"))]
    block = ["", f"## {SECTION}", "", f"Read {pi.today()} against the U lines: {', '.join(count)}.", "",
             *(f"- {t.id} core ({v.ref}): {' '.join(t.title.split())}" for t, v in core)]
    lines = text.split("\n")
    cr = "\r" if "\r\n" in text else ""
    old = next((n for n, line, fenced in pi._lines(text) if not fenced and line.rstrip() == f"## {SECTION}"), None)
    if old is not None:
        end = next((n - 1 for n, line, fenced in pi._lines(text) if n > old and not fenced and line.startswith("#")),
                   len(lines))
        own = [line for line in lines[old:end] if not (_READ.match(line) or _KEPT.match(line.rstrip("\r")))]
        while own and not own[0].strip():
            del own[0]
        lines[old - 1:end] = own  # what the author wrote there stays, below the new list
    last = pi._find_table("\n".join(lines), pi.TASK_HEADER).rows[-1][0]
    lines[last:last] = [line + cr for line in block]
    return "\n".join(lines)


# ---------------------------------------------------------------- the command

def _prompt(plan: pi.Plan) -> str:
    tasks = "\n".join(f"- {t.id}: {t.title} (done when: {t.done_when}; needs: {', '.join(t.needs) or 'none'})"
                      for t in _live(plan))
    return _ASK.format(requirement=plan.requirement, tasks=tasks)


def _scope(ctx: dict, root: Path, plan_id: str, answer: str | None, keeps: list[str], anyway: bool) -> int:
    if not pi._PLAN_ID.fullmatch(plan_id):
        raise pr._Stop(REPORT, f"progress: no plan {plan_id!r}")
    row, plan = pr._plan_of(pr.Source(ctx, root), plan_id)
    if plan_id == SMALL_ID:
        print("progress: the small-changes plan needs no scope check")
        return OK
    if not user_lines(plan.requirement):
        raise pr._Stop(REPORT, f"progress: {row.path} has no U line; quote what the user typed under ## Requirement as "
                               '`> U1: "<their words>" (<where>, <date>)`, and Claude\'s own text as `> P1: ...`')
    if not _live(plan):
        print(f"progress: {plan_id} has no open task")
        return OK
    if pr._working(root, row.path) is None:
        raise pr._Stop(REPORT, f"progress: no plan file {row.path} in {root}; bring this branch up to date first")
    if answer is None:
        print(_prompt(plan), end="")
        print("\n---\nFor you, not the reader: first check that every request the user typed for this plan has a U line; the "
              "reader sets aside what it can't find there. Give the text above to one new `supespec:reviewer-sonnet` "
              f"(medium), save its answer to a file, then run `orchkit progress scope {plan_id} --record <file>`. Write "
              "task details after that.")
        return OK
    try:
        reply = Path(answer).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise pr._Stop(REPORT, f"progress: cannot read {answer}: {exc}") from exc
    target = root / row.path
    with progress_write.plan_lock(ctx, target):
        text = pr._working(root, row.path)
        plan = pi.read_plan(text)
        verdicts = _answers(reply, plan)
        _keep(verdicts, keeps, plan)
        notes = _settle(verdicts, _live(plan))
        aside = sum(v.kind in ("later", "drop") for v in verdicts.values())
        if 2 * aside > len(verdicts) and not anyway:
            raise pr._Stop(REPORT, f"progress: {plan_id}: the answer sets aside {aside} of {len(verdicts)} tasks; nothing is "
                                   "recorded. If a request the user typed has no U line, add it and ask a new reader; if "
                                   "none is missing, repeat with --anyway")
        progress_write.save(root, target, _applied(text, plan, verdicts))
    for ident, verdict in sorted(verdicts.items(), key=lambda item: _number(item[0])):
        if verdict.kind != "core":
            print(f"{ident} {verdict.kind}{' ' + verdict.ref if verdict.ref else ''}  {verdict.why}".rstrip())
    print("\n".join([*notes, f"progress: {plan_id}: {sum(v.kind == 'core' for v in verdicts.values())} of "
                             f"{len(verdicts)} tasks stay; {row.path} is not committed, commit it"]))
    return OK


def scope_cmd(argv: list[str], ctx: dict, root: Path) -> int:
    """`scope <plan ID> [--record FILE [--keep "<task> <U line> <words from it>"]... [--anyway]]`."""
    ids, answer, keeps, anyway, rest = [], None, [], False, list(argv)
    while rest:
        arg = rest.pop(0)
        if arg in ("--record", "--keep"):
            if not rest:
                return _usage(f"{arg} needs a value")
            value = rest.pop(0)
            if arg == "--record":
                answer = value
            else:
                keeps.append(value)
        elif arg == "--anyway":
            anyway = True
        elif arg.startswith("-"):
            return _usage(f"unknown argument {arg!r}")
        else:
            ids.append(arg)
    if len(ids) != 1 or (keeps or anyway) and answer is None:
        return _usage("needs one plan ID; --keep and --anyway go with --record")

    def guarded() -> int:
        try:
            return _scope(ctx, root, ids[0], answer, keeps, anyway)
        except progress_write.Refused as exc:
            raise pr._Stop(exc.code, f"progress: {exc.message}") from exc
        except PageError as exc:
            raise pr._Stop(REPORT, f"progress: {exc}") from exc

    return pr._run("scope", guarded)


def _usage(message: str) -> int:
    print(f"orchkit: progress: scope: {message}", file=sys.stderr)
    return USAGE
