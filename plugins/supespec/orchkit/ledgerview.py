"""Ledger views: `orchkit ledger rereview LEDGER [--task T<n>]` exits 1 (one `FLAG T<n>: ...` line each) when a task
has a ledgered fix round and either no later re-review line or no risk label; see reference/review-protocol.md.
LEDGER is required (a missing one is exit 64; there is no default file); `--task` is `T<n>` or `T<n><letter>`, for example `T3` or `T8b` (else 64) and must have a
line in the ledger (else exit 2, never `ok`); a file with no task line at all (a plan file) is exit 2.
A task line starts `T<n>:` (also `**T<n>:**`, `- T<n>:`, `1. T<n>:`, `Task <n>:`, `Routing: Task <n>`; not a `### Task N:` plan heading).
It carries `risky=yes|no` and `load-bearing=yes` (what a pilot ledger wrote:`T3: risky=no complex=yes
load-bearing=yes review=run ...`), and a fix round, which is only the shape `T<n>: fix round <k>` (what `ledger note --event fix-round` writes); prose that mentions
one (`no fix round was needed`, `Fix: the parser`) is not one, and on a risky task it draws a stderr WARN.
A task id may carry a lowercase letter (`T8b`); ids normalise to `T<digits><letter>`, so `T03` is `T3`.
The re-review line is `T<n>: re-review: approve ...`; `re-review: approve with fixes`, `reject`, `pending` and a
mention inside another line clear nothing.
Class check (0.7.0): the re-review line may end `; class: same|similar|new`. A row with `class: same` or `similar` needs a line
`T<n>: root-cause: <text>` after it and before the task's next fix round, else it is flagged; so is a `class:` row with an
empty, unknown or hedged value or two `class:` values that disagree (counts as similar) and the consecutive `class: new` row past `[approvals] new_class_cap` (default 2, so the 3rd; an unreadable config is exit 2) on a task (a root-cause line also starts the
count again, and so does any class-bearing row that is not `new`). On a risky or load-bearing task a re-review row that is not an
`approve` and has no `class:` key counts as similar too (reason `unclassified`); an `approve` row's class is ignored (it needs none and
does not count toward the cap). A row starting `T<n>: re-review` not followed by `:` is flagged `unparsed re-review row` when the
task is risky or load-bearing or the row has a `class:`. One FLAG line
per task, whatever the reasons. Risky means `risky=yes` or `load-bearing=yes`; a fix round with neither that nor
`risky=no` is `unclassified` and flagged.

`orchkit ledger routes` writes the `agent-<id> <route line>` lines `doctor audit-dispatch --routes-file` reads.

Sources are read, never written: Markdown files (progress.md, reports) where a line holds `agent-<id>` followed by a
resolve-route line (`<agent> model=<m> effort=<e>`), and `.orchkit-events.jsonl` event lines carrying `agent_id`
and `route`. The last route for an id wins.

`orchkit ledger first-review <base>..<head>` prints the seat for a merge batch's first review (reference/review-protocol.md):
Opus, or the Sonnet reviewer when the range only changes documents or the Opus allowance is 0 (`[approvals]
opus_root_cause`, or `--allowance N`). `--risky` (the batch holds a plan with a risky task) keeps that allowance-0 Sonnet
review at high effort; a documents-only range stays medium.

`orchkit ledger reviews PATH... [--split YYYY-MM-DD]` counts the findings per first review from review report headers, so a
change to who reviews cannot lower quality unseen. Re-check reports (by file name) are counted apart; `--split` divides
the reports by the file's modification time (UTC).
"""

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from orchkit import BROKEN, OK, REPORT, USAGE, config, layout, roots

TEXT_ROUTE = re.compile(r"\b(agent-[A-Za-z0-9]+)\s+(\S+(?:\s+\S+)*?\s*\bmodel=\S+.*)")
ROUTE_OK = re.compile(r"\bmodel=\S+")
TASK_ID = r"T(\d+)([a-z]?)"  # a task id: T<digits> and an optional lowercase letter (T3, T8b); leading zeros fold (T03 is T3)
TASK_LINE = re.compile(r"(?i)^\s*(?:[-*+]\s+|\d+[.)]\s+)?(?:\**(?:T|Task\s+)(\d+)([a-z]?)\**:|Routing:\s*Task\s+(\d+)([a-z]?)\b)")
RISKY = re.compile(r"(?i)\b(?:risky|load-bearing)=yes\b")
LABELLED = re.compile(r"(?i)\brisky=(?:yes|no)\b")
# A fix round is the shape `T<id>: fix round <k>` (and the two shapes `note_line` writes: `T<id>: fix round` and `T<id>: fix round: <text>`),
# never prose that mentions one ("no fix round was needed", "Fix: the parser").
FIX_ROUND = re.compile(r"(?i)^\s*(?:[-*+]\s+)?\**T\d+[a-z]?\**:\s*fix round(?:\s+\d+\b|\s*:|\s*$)")
FIX_MENTION = re.compile(r"(?i)\bfix round\b")  # warning only: a line that names a fix round but is not shaped as one
FIX_LEGACY = re.compile(r"(?i)\bfix round\b|\bfix:|\bfixed\b[^.;]*\bround\b|\bfixed\s+[0-9a-f]{7,}|\bfixer\b")  # warning only (hand-written lines, lines with no task id)
RE_REVIEW = re.compile(r"(?i)^\s*\**\s*re-?review:")
PROSE_REST = re.compile(r"(?i)^\s*(?:\**note\**:|complete(?=\s*(?:[(;,.]|$)))")  # after the task id: a `note:` line or a `Task N: complete` line is prose, not a fix-round record, but only once the task has a shaped fix-round line earlier (see `prose_lines`)
RE_REVIEW_OK = re.compile(r"(?i)^\s*\**\s*re-?review:\s*approve\b(?![\s-]+with[\s-]+fixes)")
CLASS_KEY = re.compile(r"(?i)(?<![\w-])class:([^;]*)")
NEAR_MISS = re.compile(r"(?i)^\s*\**\s*re-?review\b(?!:)")
ROOT_CAUSE = re.compile(r"(?i)^\s*\**\s*root-?cause:\s*\S")
NEW_CAP = 2  # default `[approvals] new_class_cap`: after this many consecutive `class: new` rounds on one task the next counts as similar


CLASS_WHY = {
    "same": "re-review row with `class: same`",
    "similar": "re-review row with `class: similar`",
    "unknown": "re-review row with an unknown or empty class, a hedge, or two `class:` values that disagree (counts as similar)",
    "missing": "re-review row with no `class:` (unclassified; counts as similar)",
    "cap": "re-review row after {k} consecutive `class: new` rounds (round {k} counts as similar)",
}


FLAG_PHRASE = {  # the summary's flag reason in words (the keys are `check_ledger` internals)
    "missing": "no class",
    "cap": "new-class cap",
    "same": "class same, no root-cause",
    "similar": "class similar, no root-cause",
    "unknown": "class unknown, no root-cause",
}


class _Usage(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _Usage(message)


def collect(text: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("{"):
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            aid, route = ev.get("agent_id") if isinstance(ev, dict) else None, ev.get("route") if isinstance(ev, dict) else None
            if isinstance(aid, str) and isinstance(route, str) and ROUTE_OK.search(route):
                found[aid if aid.startswith("agent-") else f"agent-{aid}"] = " ".join(route.split())
            continue
        m = TEXT_ROUTE.search(line)
        if m:
            cells = (" ".join(c.split()) for c in m.group(2).replace("`", "").split("|"))  # a table row: the cell with the route
            route = next((c for c in cells if ROUTE_OK.search(c)), "")
            if route:
                found[m.group(1)] = route
    return found


def _routes(argv, ctx) -> int:
    p = _Parser(prog="orchkit ledger routes", add_help=False)
    p.add_argument("sources", nargs="*")
    p.add_argument("--out", default=None)
    a = p.parse_args(argv)
    sources = a.sources
    if not sources:
        top = Path(ctx.get("worktree_root") or ".")
        sources = [str(top / layout.load().files["progress"])]
    routes: dict[str, str] = {}
    for src in sources:
        try:
            routes.update(collect(Path(src).read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError) as exc:
            print(f"orchkit: BROKEN ledger routes: {exc}", file=sys.stderr)
            return BROKEN
    body = "".join(f"{aid} {route}\n" for aid, route in routes.items())
    if a.out:
        Path(a.out).write_text(body, encoding="utf-8")
    else:
        sys.stdout.write(body)
    return OK


def class_of(rest: str) -> str | None:
    """None: the row has no `class:` key. Else same|similar|new, or `unknown`. A value is the text after `class:` up to the next
    `;` or the end of the row, trimmed (and one trailing period dropped), case-folded; it must be exactly one of the three. Every
    `class:` in the row must say the same (the controller's own is the last `; class:` field), else the row is `unknown`."""
    values = [v.strip().rstrip(".").strip().lower() for v in CLASS_KEY.findall(rest)]
    if not values:
        return None
    return values[0] if len(set(values)) == 1 and values[0] in ("same", "similar", "new") else "unknown"


def class_flags(events: list[tuple[str, int, str | None]], cap: int = NEW_CAP) -> list[tuple[int, str]]:
    """[(ledger line of the offending re-review row, reason)] for one task's ordered ("rr"|"fix"|"rc", line, class) events."""
    flags = []
    streak = 0
    for i, (kind, n, cls) in enumerate(events):
        if kind == "rc":
            streak = 0
        if kind != "rr" or cls is None:
            continue
        reason = None
        if cls == "missing":
            streak = 0
            reason = "missing"
        elif cls == "new":
            streak += 1
            if streak > cap:
                reason = "cap"
        else:
            streak = 0
            reason = "unknown" if cls == "unknown" else cls
        if reason is None:
            continue
        for later, _, _ in events[i + 1:]:
            if later == "rc":
                break
            if later == "fix":
                flags.append((n, reason))
                break
        else:
            flags.append((n, reason))
    return flags


def task_id(m: re.Match) -> str:
    """The normalised id of a `TASK_LINE` match: `"T" + str(int(digits)) + letter`, so `T03` is `T3` and `Task 8B` is `T8b`."""
    digits, letter = (m.group(1), m.group(2)) if m.group(1) is not None else (m.group(3), m.group(4))
    return "T" + str(int(digits)) + letter.lower()


def _norm(task: str) -> str:
    """A `--task` value (already matched by `T\\d+[a-z]?`) as the id `check_ledger` keys on: `T03` is `T3`."""
    m = re.fullmatch(TASK_ID, task)
    return "T" + str(int(m.group(1))) + m.group(2)


def _order(task: str) -> tuple[int, str]:
    """Sort key for an id: by number, then letter (T2, T3, T3b, T10)."""
    m = re.fullmatch(TASK_ID, task)
    return int(m.group(1)), m.group(2)


def check_ledger(text: str, cap: int = NEW_CAP) -> tuple[set[str], list[tuple[str, int, str]]]:
    """(tasks with a ledger line, [(task, ledger line, reason)]), one entry per task. Reason: `unclassified` or `no re-review`
    (the line of its last fix round), or `same`, `similar`, `unknown`, `cap` (the line of the class row with no root cause)."""
    seen: set[str] = set()
    risky: set[str] = set()
    labelled: set[str] = set()
    fix: dict[str, int] = {}
    approved: dict[str, int] = {}
    events: dict[str, list[tuple[str, int, str | None]]] = {}
    unparsed: dict[str, tuple[int, bool]] = {}
    for n, line in enumerate(text.splitlines(), 1):
        m = TASK_LINE.match(line)
        if not m:
            continue
        task = task_id(m)
        seen.add(task)
        rest = line[m.end():]
        if RE_REVIEW.match(rest):
            if RE_REVIEW_OK.match(rest):
                approved[task] = n
            cls = None  # an approve row ends the round: its class, if any, is ignored
            if not RE_REVIEW_OK.match(rest):
                cls = class_of(rest) or "missing"  # no class on a row that is not an approve: uncertain, so similar (kept only on a risky task)
            events.setdefault(task, []).append(("rr", n, cls))
            continue
        if NEAR_MISS.match(rest):
            unparsed.setdefault(task, (n, CLASS_KEY.search(rest) is not None))
            continue
        if ROOT_CAUSE.match(rest):
            events.setdefault(task, []).append(("rc", n, None))
            continue
        if RISKY.search(line):
            risky.add(task)
        if LABELLED.search(line):
            labelled.add(task)
        if FIX_ROUND.search(line):
            fix[task] = n
            events.setdefault(task, []).append(("fix", n, None))
    found: dict[str, tuple[int, str]] = {}
    for task, evs in events.items():
        if task not in risky:
            evs = [(k, n, None if c == "missing" else c) for k, n, c in evs]
        flags = class_flags(evs, cap)
        if flags:
            found[task] = flags[0][0], flags[0][1]
    for task, (n, has_class) in unparsed.items():
        if task not in found and (task in risky or has_class):
            found[task] = n, "unparsed"
    for task, n in fix.items():
        if task in found:
            continue
        if task in risky:
            if approved.get(task, 0) < n:
                found[task] = n, "no re-review"
        elif task not in labelled:
            found[task] = n, "unclassified"
    return seen, [(task, n, why) for task, (n, why) in sorted(found.items(), key=lambda kv: _order(kv[0]))]


def _approvals(ctx) -> dict:
    """The `[approvals]` table: the loaded cfg when the CLI passed one, else config.load() (raises ConfigError on a bad file)."""
    cfg = ctx.get("cfg") if ctx else None
    return (cfg if cfg is not None else config.load())["approvals"]


OPUS_LINE = re.compile(r"(?i)^\s*(?:[-*]\s+)?opus:(.*)$")


def _opus(argv, ctx) -> int:
    p = _Parser(prog="orchkit ledger opus", add_help=False)
    p.add_argument("ledger")
    p.add_argument("--allowance", default=None)
    a = p.parse_args(argv)
    if a.allowance is not None and not re.fullmatch(r"\d+", a.allowance):
        raise _Usage(f"--allowance is a whole number, 0 or more, not {a.allowance!r}")
    try:
        allowance = _approvals(ctx)["opus_root_cause"]
    except (config.ConfigError, OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        print(f"orchkit: BROKEN ledger opus: config: {exc}", file=sys.stderr)
        return BROKEN
    if a.allowance is not None:
        allowance = int(a.allowance)
    try:
        text = Path(a.ledger).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"orchkit: BROKEN ledger opus: {exc}", file=sys.stderr)
        return BROKEN
    used = 0
    for n, line in enumerate(text.splitlines(), 1):
        m = OPUS_LINE.match(line)
        if m is None:
            continue
        if not m.group(1).strip():
            print(f"orchkit: BROKEN ledger opus: line {n} is `opus:` with no seat; the shape is `opus: <seat> <free text>`", file=sys.stderr)
            return BROKEN
        used += 1
    print(f"opus: used {used} of {allowance}")
    if not isinstance(allowance, int):
        print("orchkit: ledger opus: allowance not set; ask", file=sys.stderr)
        return REPORT
    return OK if used < allowance else REPORT


NOTE_FIX_ROUND = re.compile(r"T\d+[a-z]?: fix round(?:: .+)?")
NOTE_RE_REVIEW = re.compile(r"T\d+[a-z]?: re-review: .+")


def prose_lines(text: str) -> set[int]:
    """Ledger line numbers of `note:` and `complete` task lines that follow a shaped `T<id>: fix round` line of the same task; only those are prose.
    A hand-written fix round under `note:` with no shaped round before it stays visible."""
    seen: set[str] = set()
    out: set[int] = set()
    for n, line in enumerate(text.splitlines(), 1):
        m = TASK_LINE.match(line)
        if not m:
            continue
        if FIX_ROUND.search(line):
            seen.add(task_id(m))
        elif task_id(m) in seen and PROSE_REST.match(line[m.end():]):
            out.add(n)
    return out


def hand_written(text: str) -> list[tuple[str, int]]:
    """(task id, ledger line) for each task line that reads as a fix round or re-review but is not in the shape `note_line` writes."""
    out = []
    prose = prose_lines(text)
    for n, line in enumerate(text.splitlines(), 1):
        m = TASK_LINE.match(line)
        if not m:
            continue
        if n in prose:
            continue
        if not (FIX_LEGACY.search(line) or RE_REVIEW.match(line[m.end():])):
            continue
        if not (NOTE_FIX_ROUND.fullmatch(line) or NOTE_RE_REVIEW.fullmatch(line)):
            out.append((task_id(m), n))
    return out


def unshaped_fix_mentions(text: str) -> list[tuple[str, int]]:
    """(task id, ledger line) for each task line of a risky or load-bearing task that mentions a fix round but is not `T<id>: fix round <k>`."""
    lines = [(n, line, TASK_LINE.match(line)) for n, line in enumerate(text.splitlines(), 1)]
    risky = {task_id(m) for _, line, m in lines if m and RISKY.search(line)}
    prose = prose_lines(text)
    return [(task_id(m), n) for n, line, m in lines
            if m and task_id(m) in risky and FIX_MENTION.search(line) and not FIX_ROUND.search(line)
            and n not in prose
            and not RE_REVIEW.match(line[m.end():]) and not ROOT_CAUSE.match(line[m.end():])]


MANDATED = re.compile(r"(?i)^\s*(?:[-*+]\s+)?(?:Routing|Ruling|Gate|opus|Hand off|Controller):")  # shapes the bridge requires: never a fix-round event


def untagged_fix_lines(text: str) -> list[int]:
    """Ledger line numbers of non-blank, non-heading lines that read as a fix round or re-review but carry no task id (`TASK_LINE` does not match) and are not a bridge-mandated `Ruling:`/`Routing:`/`Gate:`/`opus:`/`Controller:`/`Hand off:` line."""
    return [n for n, line in enumerate(text.splitlines(), 1)
            if line.strip() and not line.lstrip().startswith("#") and not TASK_LINE.match(line)
            and not MANDATED.match(line)
            and (FIX_LEGACY.search(line) or RE_REVIEW.match(line))]


def _rereview(argv, ctx) -> int:
    p = _Parser(prog="orchkit ledger rereview", add_help=False)
    p.add_argument("ledger")
    p.add_argument("--task", default=None)
    a = p.parse_args(argv)
    if a.task is not None and not re.fullmatch(r"T\d+[a-z]?", a.task):
        raise _Usage(f"--task is T<n> or T<n><letter>, for example T3 or T8b, not {a.task!r}")
    try:
        text = Path(a.ledger).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"orchkit: BROKEN ledger rereview: {exc}", file=sys.stderr)
        return BROKEN
    try:
        cap = _approvals(ctx)["new_class_cap"]
    except (config.ConfigError, OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        print(f"orchkit: BROKEN ledger rereview: config: {exc}", file=sys.stderr)
        return BROKEN
    seen, flags = check_ledger(text, cap)
    if not seen:
        print(f"orchkit: BROKEN ledger rereview: no ledger-shaped task line (`T<n>: ...`) in {a.ledger}; is it the plan file?", file=sys.stderr)
        return BROKEN
    if a.task is not None:
        want = _norm(a.task)
        if want not in seen:
            print(f"orchkit: BROKEN ledger rereview: no ledger line for {a.task} in {a.ledger}", file=sys.stderr)
            return BROKEN
        flags = [f for f in flags if f[0] == want]
    # stderr, not stdout: stdout stays the FLAG and ok lines callers and tests read; a warning is telemetry beside them
    mentions = set(unshaped_fix_mentions(text))
    for task, n in unshaped_fix_mentions(text):
        if a.task is None or task == want:
            print(f'WARN {task}: line {n} mentions a fix round but is not "{task}: fix round <k>"', file=sys.stderr)
    for task, n in hand_written(text):
        if (task, n) in mentions:
            continue
        if a.task is None or task == want:
            print(f"WARN {task}: hand-written ledger line {n}; write it with orchkit ledger note {a.ledger} --task {task} --event fix-round|re-review ...", file=sys.stderr)
    if a.task is None:  # a line with no task id names no task, so a task filter hides it
        for n in untagged_fix_lines(text):
            print(f"WARN hand-written ledger line {n} (no task id); write it with orchkit ledger note {a.ledger} --task T<n> --event fix-round|re-review ...", file=sys.stderr)
    for task, n, why in flags:
        if why == "unparsed":
            print(f"FLAG {task}: unparsed re-review row at ledger line {n}: it starts `re-review` but not `re-review:`, so it is not read; "
                  f"ledger `{task}: re-review: <verdict>; class: same|similar|new`")
        elif why in CLASS_WHY:
            print(f"FLAG {task}: {CLASS_WHY[why].format(k=cap + 1)} at ledger line {n} has no root-cause line before the task's next fix round; "
                  f"ledger `{task}: root-cause: <what the root cause is>` once the root-cause dispatch has returned")
        elif why == "unclassified":
            print(f"FLAG {task}: unclassified: fix round at ledger line {n} but no `risky=yes|no` label on its task line; "
                  f"ledger `{task}: risky=yes|no ...`")
        else:
            print(f"FLAG {task}: fix round at ledger line {n} on a risky or load-bearing task has no re-review line after it; "
                  f"ledger `{task}: re-review: approve ...` once the re-review rule in reference/review-protocol.md is met")
    if not flags:
        print(f"ok {a.task}" if a.task else "ok")
    return REPORT if flags else OK


NOTE_EVENTS = ("fix-round", "re-review", "merged", "ready", "note")


def note_line(task: str, event: str, text: str | None, cls: str | None) -> str:
    """The ledger line `ledger note` writes: the shapes `check_ledger` reads (`T<n>: fix round`, `T<n>: re-review: <verdict>; class: <c>`)."""
    if event == "re-review":
        return f"{task}: re-review: {text}" + (f"; class: {cls}" if cls else "")
    if event == "note":
        return f"{task}: note: {text}"
    head = f"{task}: fix round" if event == "fix-round" else f"{task}: {event}"
    return f"{head}: {text}" if text else head


TIMELINE_HEADER = "iso_time\tevent\ttask\tseat\tagent_id"


def _append(path: str, data: bytes) -> tuple[int, bool]:
    """Append DATA to PATH, first a newline when the file does not end in one; returns (the size before, whether the file was new)."""
    new = not os.path.exists(path)
    with open(path, "a+b") as fh:
        size = fh.seek(0, 2)
        lead = b""
        if size:
            fh.seek(size - 1)
            lead = b"" if fh.read(1) == b"\n" else b"\n"
        fh.write(lead + data)
    return size, new


def _one_line(value: str) -> bool:
    return len(value.splitlines()) <= 1 and not any(c in value for c in "\n\r")


def _note(argv, ctx) -> int:
    p = _Parser(prog="orchkit ledger note", add_help=False)
    p.add_argument("ledger")
    p.add_argument("--task", default=None)
    p.add_argument("--event", default=None)
    p.add_argument("--text", default=None)
    p.add_argument("--class", dest="cls", default=None)
    p.add_argument("--timeline", default=None)
    p.add_argument("--seat", default=None)
    p.add_argument("--agent", default=None)
    a = p.parse_args(argv)
    if a.task is None or not re.fullmatch(r"T\d+[a-z]?", a.task):
        raise _Usage(f"--task is required and is T<n> or T<n><letter>, for example T3 or T8b, not {a.task!r}")
    if a.event not in NOTE_EVENTS:
        raise _Usage(f"--event is one of {', '.join(NOTE_EVENTS)}, not {a.event!r}")
    text = a.text
    if text is not None and not _one_line(text):
        raise _Usage("--text is one line")
    if a.event in ("re-review", "note") and not (text and text.strip()):
        raise _Usage(f"--event {a.event} needs --text" + (" (the verdict, for example approve)" if a.event == "re-review" else ""))
    if a.cls is not None and a.event != "re-review":
        raise _Usage("--class is only for --event re-review")
    if a.cls is not None and a.cls not in ("same", "similar", "new"):
        raise _Usage(f"--class is same, similar or new, not {a.cls!r}")
    if a.event != "fix-round" and text and FIX_LEGACY.search(text):
        raise _Usage("--text would read as a fix round; use --event fix-round")
    if a.timeline is None and (a.seat is not None or a.agent is not None):
        raise _Usage("--seat and --agent go with --timeline")
    for name, value in (("--seat", a.seat), ("--agent", a.agent)):
        if value is not None and (not _one_line(value) or "\t" in value):
            raise _Usage(f"{name} is one field: no tab or line break")
    line = note_line(a.task, a.event, text, a.cls)
    try:
        size, created = _append(a.ledger, line.encode("utf-8") + b"\n")
    except OSError as exc:
        print(f"orchkit: BROKEN ledger note: {exc}", file=sys.stderr)
        return BROKEN
    if a.timeline is not None:  # one row, the pilot's columns; a failed row takes the ledger line back, so neither or both land
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        row = "\t".join((now, a.event, a.task, a.seat or "", a.agent or "")) + "\n"
        try:
            head = not os.path.exists(a.timeline) or os.path.getsize(a.timeline) == 0
            _append(a.timeline, ((TIMELINE_HEADER + "\n") if head else "").encode("utf-8") + row.encode("utf-8"))
        except OSError as exc:
            try:
                if created:
                    os.unlink(a.ledger)
                else:
                    os.truncate(a.ledger, size)
            except OSError as undo:
                exc = f"{exc}; the ledger line could not be taken back: {undo}"
            print(f"orchkit: BROKEN ledger note: {exc}", file=sys.stderr)
            return BROKEN
    return OK


RULING = re.compile(r"(?i)^\s*(?:[-*+]\s+|\d+[.)]\s+)?(?:\**T\d+[a-z]?\**:\s*)?(Ruling(?:\s*\([^)\n]*\))?:.*)$")
TASK_START = re.compile(r"(?i)^\s*(?:[-*+]\s+|\d+[.)]\s+)?\**T\d+[a-z]?\b")
MERGED = re.compile(r"(?i)^\s*\**\s*(?:merged|complete)\b")


def _read_ledger(argv, ctx, view):
    """(text, None) for the ledger `--ledger PATH` names (default: progress.md at the worktree root, as `routes`), else (None, exit code)."""
    p = _Parser(prog=f"orchkit ledger {view}", add_help=False)
    p.add_argument("--ledger", default=None)
    a = p.parse_args(argv)
    path = a.ledger or str(Path(ctx.get("worktree_root") or ".") / layout.load().files["progress"])
    try:
        return Path(path).read_text(encoding="utf-8"), None
    except (OSError, UnicodeDecodeError) as exc:
        print(f"orchkit: BROKEN ledger {view}: {exc}", file=sys.stderr)
        return None, BROKEN


def _summary(argv, ctx) -> int:
    text, bad = _read_ledger(argv, ctx, "summary")
    if text is None:
        return bad
    try:
        cap = _approvals(ctx)["new_class_cap"]
    except (config.ConfigError, OSError, ValueError, RuntimeError, KeyError, TypeError):
        cap = NEW_CAP
    _, flags = check_ledger(text, cap)
    flagged = {t for t, _, _ in flags}
    flag_why: dict[str, str] = {}
    for t, _, why in flags:
        flag_why.setdefault(t, FLAG_PHRASE.get(why, why))
    rows: dict[str, dict] = {}
    for n, line in enumerate(text.splitlines(), 1):
        m = TASK_LINE.match(line)
        if not m:
            continue
        task = task_id(m)
        row = rows.setdefault(task, {"risky": "?", "rounds": 0, "fix": 0, "ok": 0, "done": False})
        rest = line[m.end():]
        if RE_REVIEW.match(rest):
            if RE_REVIEW_OK.match(rest):
                row["ok"] = n
            continue
        if MERGED.match(rest):
            row["done"] = True
        if RISKY.search(line):
            row["risky"] = "yes"
        elif LABELLED.search(line) and row["risky"] != "yes":
            row["risky"] = "no"
        if FIX_ROUND.search(line):
            row["rounds"] += 1
            row["fix"] = n
    unparsed = sum(1 for ln in text.splitlines() if TASK_START.match(ln) and not TASK_LINE.match(ln) and not TEXT_ROUTE.search(ln))
    if unparsed:
        print(f"unparsed: {unparsed} lines name a task id in no known shape", file=sys.stderr)
    for task, r in rows.items():
        rr = "n/a" if not (r["risky"] == "yes" and r["rounds"]) else ("ok" if r["ok"] > r["fix"] else "missing")
        print(f"{task} risky={r['risky']} rounds={r['rounds']} rereview={rr} state={'complete' if r['done'] else 'open'}"
              + (f" flag={flag_why[task]}" if task in flagged else ""))
    done = sum(1 for r in rows.values() if r["done"])
    print(f"summary: {len(rows)} tasks, {done} complete, {len(flagged)} flagged")
    return REPORT if flagged else OK


def _rulings(argv, ctx) -> int:
    text, bad = _read_ledger(argv, ctx, "rulings")
    if text is None:
        return bad
    count = 0
    for n, line in enumerate(text.splitlines(), 1):
        m = RULING.match(line)
        if m:
            count += 1
            print(f"L{n}: {m.group(1).rstrip()}")
    print(f"rulings: {count}")
    return OK


DOC_SUFFIXES = (".md", ".rst")
# A file under one of these, or under a dot folder, is read by an agent or a tool as instructions or settings.
NOT_DOCUMENT_DIRS = ("agents", "skills", "commands", "hooks", "templates", "reference", "prompts", "presets", "memory", "doctrine",
                     "output-styles", "rules", "tests", "fixtures")
NOT_DOCUMENT_NAMES = ("claude.md", "agents.md", "gemini.md", "skill.md", "constitution.md")
COUNTS = re.compile(r"(?m)^Counts: blocking=(\d+) minor=(\d+)")
RECHECK = re.compile(r"(?i)re-?review|re-?check")


def _is_document(path: str) -> bool:
    parts = path.lower().split("/")
    name = parts[-1]
    if not (name.endswith(DOC_SUFFIXES) or (name.endswith(".txt") and parts[0] == "docs")):
        return False
    # claude.local.md, agents.override.md and the like are prompt files too.
    if name in NOT_DOCUMENT_NAMES or name.startswith(("claude.", "agents.", ".")) or "prompt" in name:
        return False
    return not any(d.startswith(".") or d in NOT_DOCUMENT_DIRS for d in parts[:-1])


def only_documents(paths: list[str]) -> bool:
    """True when there is at least one changed path and every one is a document; skill, agent, hook, config and
    prompt files are not documents."""
    return bool(paths) and all(_is_document(p) for p in paths)


def _first_review(argv, ctx) -> int:
    p = _Parser(prog="orchkit ledger first-review", add_help=False)
    p.add_argument("range")
    p.add_argument("--allowance", default=None)
    p.add_argument("--risky", action="store_true")
    a = p.parse_args(argv)
    if ".." not in a.range:
        raise _Usage("ledger first-review needs one <base>..<head> range")
    if a.allowance is not None and not re.fullmatch(r"\d+", a.allowance):
        raise _Usage(f"--allowance is a whole number, 0 or more, not {a.allowance!r}")
    try:
        allowance = int(a.allowance) if a.allowance is not None else _approvals(ctx)["opus_root_cause"]
    except (config.ConfigError, OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        print(f"orchkit: BROKEN ledger first-review: config: {exc} (the Opus allowance is unknown; ask)", file=sys.stderr)
        return BROKEN
    no_opus = allowance == 0
    root = ctx.get("worktree_root") or ctx["repo_root"]
    try:  # --no-renames: a rename is listed as both its names, so a script renamed to .md still counts
        done = subprocess.run(["git", "-C", str(root), "diff", "--name-only", "--no-renames", "-z", a.range, "--"],
                              capture_output=True, timeout=60)
        if done.returncode != 0:
            raise OSError(done.stderr.decode(errors="replace").strip() or f"git exit {done.returncode}")
        route_map = json.loads((roots.package_root().parent / "routing" / "default-map.json").read_text(encoding="utf-8"))
        seats, risk_seat = route_map["agents"], route_map["tiers"]["T4"]["review_risk"]
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        use = "the review seat" if no_opus else "the Opus seat"
        if no_opus and a.risky:  # the review seat is medium: a risky batch names the high-effort route
            use = "resolve-route T4 review --boundary security"
        print(f"orchkit: BROKEN ledger first-review: {exc} (use {use})", file=sys.stderr)
        return BROKEN
    documents = only_documents([p for p in done.stdout.decode(errors="replace").split("\0") if p])
    agent = "supespec:reviewer-sonnet" if documents or no_opus else "supespec:auditor-opus"
    note = " (documents only)" if documents else " (opus-allowance 0: no Opus)" if no_opus else ""
    seat = risk_seat if a.risky and no_opus and not documents else seats[agent]
    print(f"{agent} model={seat['model']} effort={seat['effort']}{note}")
    return OK


def _reviews(argv, ctx) -> int:
    p = _Parser(prog="orchkit ledger reviews", add_help=False)
    p.add_argument("paths", nargs="+")
    p.add_argument("--split", metavar="YYYY-MM-DD")
    a = p.parse_args(argv)
    cut = None
    if a.split is not None:
        try:
            cut = datetime.strptime(a.split, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            raise _Usage(f"--split needs YYYY-MM-DD, got {a.split!r}") from None
    files = set()
    for given in map(Path, a.paths):
        files.update(given.rglob("*.md") if given.is_dir() else [given])
    groups = [f"before {a.split}", f"from {a.split}"] if cut is not None else ["all"]
    totals = {g: {"first": 0, "blocking": 0, "minor": 0, "rechecks": 0} for g in groups}
    found = 0
    for path in sorted(files):
        try:
            if not path.is_file():
                continue
            text, when = path.read_text(encoding="utf-8", errors="replace"), path.stat().st_mtime
        except OSError:
            continue
        counts = COUNTS.search(text)
        if counts is None or "Kind: review" not in text.splitlines()[:6]:
            continue
        found += 1
        t = totals[groups[0] if cut is None or when < cut else groups[1]]
        if RECHECK.search(path.stem):
            t["rechecks"] += 1
            continue
        t["first"] += 1
        t["blocking"] += int(counts.group(1))
        t["minor"] += int(counts.group(2))
    if not found:
        print(f"orchkit: BROKEN ledger reviews: no review report under {' '.join(a.paths)}", file=sys.stderr)
        return BROKEN
    for g in groups:
        t = totals[g]
        per = max(t["first"], 1)
        print(f"{g}: first reviews={t['first']} blocking={t['blocking']} ({t['blocking'] / per:.2f} per review) "
              f"minor={t['minor']} ({t['minor'] / per:.2f} per review); re-checks={t['rechecks']}")
    return OK


def main(argv, ctx) -> int:
    verbs = ("routes", "rereview", "opus", "note", "summary", "rulings", "first-review", "reviews")
    if not argv or argv[0] not in verbs:
        print("orchkit: ledger needs: " + " | ".join(verbs), file=sys.stderr)
        return USAGE
    try:
        return {"rereview": _rereview, "opus": _opus, "note": _note, "summary": _summary, "rulings": _rulings,
                "first-review": _first_review, "reviews": _reviews}.get(argv[0], _routes)(argv[1:], ctx)
    except (_Usage, SystemExit) as exc:
        print(f"orchkit: {exc}", file=sys.stderr)
        return USAGE
