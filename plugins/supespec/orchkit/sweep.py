"""Controller sweep: run every check, print only what changed since the previous sweep.

Exit 0 nothing to report, 1 changes or standing findings, 2 a check is broken (printed on
every run until it works), 64 usage. The state file is held under a lock for the whole
run; the lock is taken without blocking and retried, so a stuck holder cannot outlast
the budget. Nothing here sends a signal.
"""

import contextlib
import copy
import json
import re
import sys
import time

from orchkit import BROKEN, OK, REPORT, USAGE, capability, census, ladder, ledger, paths, statefile
from orchkit.checks import (
    blocked_shell, dirty_worktrees, disk_budget, fmt_age, idle, keepfile, layout, long_jobs, memory, merges, outside_root,
    plugins, post_merge, procs, runaway, runs, sessions, stuck_waits, subagents, task_outputs, trailers, vendored,
)

LOCK_WAIT_FRACTION = 0.5
LOCK_RETRY_S = 0.1
RESERVE_S = 1.0  # kept back for the state write and the printing
USAGE_TEXT = "usage: orchkit sweep [--full] [--json]"

BUILTIN = [procs, keepfile, task_outputs, stuck_waits, blocked_shell, sessions, subagents, runaway,
           memory, merges, long_jobs, runs, post_merge, dirty_worktrees, disk_budget, vendored, trailers, outside_root,
           layout]
# task_outputs and subagents read the session census and the fd index: without /proc both are empty and every finding would resolve.
NEEDS_PROC = {"procs", "keepfile", "task_outputs", "stuck_waits", "blocked_shell", "sessions", "subagents", "runaway",
              "memory", "long_jobs", "dirty_worktrees"}
AGED = {"procs"}  # untiered checks whose findings still start with an age, so the first-sweep cap can order them
GROUP_NAMES = {"proc": "procs"}
AGE_PREFIX = re.compile(r"^(?:(\d+)h(\d\d)m|(\d+)m|(\d+)s)(?=\s|$)")


def _reason(exc: Exception) -> str:
    text = str(exc) if isinstance(exc, RuntimeError) else f"{type(exc).__name__}: {exc}"
    return " ".join(text.split()) or type(exc).__name__


def _plain(found) -> dict:
    return {str(k): v for k, v in found.items()}


def _ident_label(ent) -> str:
    """`pid N` for a process; `agent ID` for an F3 subagent, whose ident is the agent id."""
    return f"agent {ent.ident}" if ent.cls == "F3" else f"pid {ent.ident}"


def _operator_line(act, ent) -> str:
    where = act.to_name
    head = f"OPERATOR {act.key} {where} {_ident_label(ent)} {_one_line(ent.command)} age {fmt_age(ent.age_s)}"
    if act.command:
        return f"{head}: run {act.command} (orchkit never runs it)"
    return f"{head}: {act.text}"


def _one_line(text, limit=ladder.COMMAND_MAX) -> str:
    return ladder._one_line(text, limit)


def _note_for_operator(line, key, wait_s, step) -> None:
    """Append the line to `attention.md` once per key; the ledger decides who is first."""
    if ledger.append({"kind": "sent", "key": key, "step": step, "to": "operator", "via": "attention",
                      "at": paths.now()}, once=True, wait_s=wait_s):
        path = ledger.ledger_path().parent / "attention.md"
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def _ladder_lines(run_ctx, entities, now) -> list[str]:
    """RELAY and OPERATOR lines for this project's entities; operator lines are noted in `attention.md`."""
    if not entities:
        return []
    state = ledger.load()
    actions = ladder.plan(entities, state, census.sessions(run_ctx), run_ctx["repo_root"], now, run_ctx["cfg"])
    lines = []
    for act in actions:
        ent = entities[act.key][3]
        if act.kind == "relay":
            lines.append(f"RELAY {act.step} {act.key} {act.to_name}: {act.text}")
            continue
        line = _operator_line(act, ent)
        lines.append(line)
        _note_for_operator(line, act.key, run_ctx["remaining"](), 3 if act.command else 3 + act.step)
    return lines


def planned_actions(ctx) -> list:
    """The ladder actions owed right now, from the tiered checks run read-only.

    Nothing is saved or recorded: the sweep state is read (its meta on a copy), no ledger line is written.
    """
    deadline = time.monotonic() + ctx["budget_s"]
    meta = copy.deepcopy(statefile.load(ctx["state_dir"] / "sweep.json").get("meta", {}))
    run_ctx = {"cfg": ctx["cfg"], "repo_root": ctx["repo_root"], "state_dir": ctx["state_dir"], "meta": meta,
               "remaining": lambda: deadline - RESERVE_S - time.monotonic()}
    found, broken = {}, {}
    tiered = {m.NAME for m in BUILTIN if getattr(m, "TIERED", False)}
    for m in BUILTIN:
        if m.NAME in tiered:
            try:
                found[m.NAME] = _plain(m.run(run_ctx))
            except Exception as exc:
                broken[m.NAME] = _reason(exc)
    entities = _entities(found, broken, tiered)
    if not entities:
        return []
    return ladder.plan(entities, ledger.load(), census.sessions(run_ctx), ctx["repo_root"], paths.now(), ctx["cfg"])


def _entities(found, broken, tiered) -> dict:
    """{ledger key: (check, finding key, finding, entity)} for every tiered finding that carries one."""
    out = {}
    for name in sorted(tiered):
        if name in broken:
            continue
        for key, value in found.get(name, {}).items():
            ent = getattr(value, "entity", None)
            if ent is not None:
                out[ledger.entity_key(ent.ident, ent.proc_start, ent.cls)] = (name, key, value, ent)
    return out


def _tier_crossings(meta, entities, rereport_min, keep_old) -> list:
    """Entities whose age crossed a re-report tier since they were last shown; updates meta["tiers"]."""
    old = meta.get("tiers") if isinstance(meta.get("tiers"), dict) else {}
    new = {k: v for k, v in old.items() if keep_old and k not in entities}
    crossed = []
    for key, (name, fkey, value, ent) in entities.items():
        now_tier = ledger.tier(ent.age_s, rereport_min)
        before = old.get(key)
        if before is None:
            new[key] = now_tier
            continue
        if now_tier > before:
            crossed.append((name, fkey, value))
        new[key] = max(before, now_tier)
    meta["tiers"] = new
    return crossed


def _record(project, entities, ran_ok, now, wait_s) -> list:
    """Write `seen` once per new key and `resolved` for this project's vanished ones.

    The owner is the entity's attributed project; the sweeping project only when it has none.
    Returns the ages of this project's unresolved ledger entities that are not in this sweep
    (their check did not run). Raises on a ledger error.
    """
    state = ledger.load()
    for key, (name, _fkey, _value, ent) in entities.items():
        if key not in state:
            owner = getattr(ent.attribution, "project", None) or project
            ledger.append({"kind": "seen", "key": key, "cls": ent.cls, "project": owner, "check": name,
                           "first_seen": now, "at": now, "age_s": ent.age_s, "command": ent.command},
                          once=True, wait_s=wait_s)
    unseen_ages = []
    for key, st in state.items():
        if st.resolved or st.project != project or key in entities:
            continue
        if st.check in ran_ok:
            ledger.append({"kind": "resolved", "key": key, "project": project, "at": now}, once=True,
                          wait_s=wait_s)
        else:
            unseen_ages.append(st.age_s + now - st.first_seen)
    return unseen_ages


def _standing_line(entities, unseen_ages) -> list[str]:
    ages = [ent.age_s for *_x, ent in entities.values()] + list(unseen_ages)
    if not ages:
        return []
    return [f"STANDING stuck: {len(ages)} unresolved, oldest {fmt_age(max(ages))}"]


def _age_of(change, found) -> float | None:
    value = found.get(change["check"], {}).get(change["key"])
    ent = getattr(value, "entity", None)
    if ent is not None:
        return ent.age_s
    m = AGE_PREFIX.match(str(change["value"]))
    if not m:
        return None
    if m.group(1):
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60
    return int(m.group(3)) * 60 if m.group(3) else int(m.group(4))


def _cap_first_sweep(changes, found, capped, limit):
    """Keep the `limit` oldest aged additions; return (changes, {group: omitted count})."""
    aged = [(i, _age_of(c, found)) for i, c in enumerate(changes) if c["op"] == "+" and c["check"] in capped]
    aged = [(i, a) for i, a in aged if a is not None]
    if len(aged) <= limit:
        return changes, {}
    aged.sort(key=lambda ia: -ia[1])
    keep = {i for i, _a in aged[:limit]}
    drop = {i for i, _a in aged[limit:]}
    omitted = {}
    for i in sorted(drop):
        label = GROUP_NAMES.get(changes[i]["label"], changes[i]["label"])
        omitted[label] = omitted.get(label, 0) + 1
    ordered = [changes[i] for i, _a in aged[:limit]]
    out, placed = [], False
    for i, c in enumerate(changes):
        if i in drop:
            continue
        if i in keep:
            if not placed:
                out.extend(ordered)
                placed = True
            continue
        out.append(c)
    return out, omitted


def main(argv, ctx) -> int:
    full = as_json = False
    for arg in argv:
        if arg == "--full":
            full = True
        elif arg == "--json":
            as_json = True
        else:
            print(f"orchkit: sweep: unknown argument {arg!r}\n{USAGE_TEXT}", file=sys.stderr)
            return USAGE
    start = time.monotonic()
    deadline = start + ctx["budget_s"]
    sweep_file = ctx["state_dir"] / "sweep.json"
    with contextlib.ExitStack() as stack:
        lock_until = start + ctx["budget_s"] * LOCK_WAIT_FRACTION
        while True:
            try:
                stack.enter_context(statefile.locked(sweep_file, nonblocking=True))
                break
            except statefile.Busy:
                if time.monotonic() >= lock_until:
                    print("orchkit: BROKEN sweep: state lock still held by another sweep", file=sys.stderr)
                    return BROKEN
                time.sleep(LOCK_RETRY_S)
        return _locked_sweep(ctx, sweep_file, deadline, full, as_json)


def _locked_sweep(ctx, sweep_file, deadline, full, as_json) -> int:
    try:
        state = statefile.load(sweep_file)
    except statefile.StateCorrupt as exc:
        print(f"orchkit: BROKEN sweep: {_reason(exc)}", file=sys.stderr)
        return BROKEN
    prev = state.get("checks", {})
    meta = state.get("meta", {})
    run_ctx = {
        "cfg": ctx["cfg"], "repo_root": ctx["repo_root"], "state_dir": ctx["state_dir"],
        "meta": meta, "remaining": lambda: deadline - RESERVE_S - time.monotonic(),
    }
    sweep_cfg = ctx["cfg"]["sweep"]

    jobs = [(m.NAME, m.LABEL, getattr(m, "EVENTS", False), getattr(m, "STANDING", False), m.run)
            for m in BUILTIN]
    jobs.append(("idle", "idle", False, False, None))
    for entry in sweep_cfg["checks"]:
        jobs.append((f"plugin:{entry['name']}", entry["name"], False, False,
                     lambda c, e=entry: plugins.run_entry(c, e)))

    found, broken, labels, skipped = {}, {}, {}, {}
    idle_text = "n/a"
    proc_ok = capability.has_proc()
    for name, label, _events, _standing, fn in jobs:
        labels[name] = label
        if name in NEEDS_PROC and not proc_ok:
            skipped[name] = "no /proc"
            found[name] = {}
            continue
        if run_ctx["remaining"]() <= 0:
            broken[name] = "skipped: budget used up"
            continue
        snapshot = copy.deepcopy(meta)
        try:
            if fn is None:
                if sweep_cfg["idle"] != "none" and run_ctx["remaining"]() < idle.TIMEOUT_S + 1:
                    raise RuntimeError("skipped: too little budget left for the idle probe")
                text, code = idle.check(ctx["cfg"])
                if code != OK:
                    raise RuntimeError(text)
                idle_text = text
                found[name] = {}
            else:
                found[name] = _plain(fn(run_ctx))
        except Exception as exc:  # a failing check is BROKEN, never a crash
            broken[name] = _reason(exc)
            meta.clear()
            meta.update(snapshot)
    events = {n for n, _l, ev, _s, _f in jobs if ev}
    standing = {n for n, _l, _e, st, _f in jobs if st}

    tiered = {m.NAME for m in BUILTIN if getattr(m, "TIERED", False)}
    unavailable = set(broken) | set(skipped)
    entities = _entities(found, unavailable, tiered)
    crossed = _tier_crossings(meta, entities, sweep_cfg["rereport_min"],
                              keep_old=any(n in unavailable for n in tiered))
    ledger_error, unseen_ages = None, []
    try:
        unseen_ages = _record(str(ctx["repo_root"]), entities, {n for n in tiered if n not in unavailable},
                              paths.now(), run_ctx["remaining"]())
    except Exception as exc:  # a ledger fault is BROKEN, the other checks still report
        ledger_error = _reason(exc)

    delta = statefile.diff(prev, found, broken=set(broken) | set(skipped))
    saved = {name: dict(prev.get(name, {})) if name in broken or name in skipped else
             ({} if name in events else {k: str(v) for k, v in vals.items()})
             for name, vals in {**{n: {} for n in broken}, **found}.items()}
    statefile.save(sweep_file, {"checks": saved, "meta": meta})
    if ledger_error is not None:
        broken["ledger"] = ledger_error

    changes, standing_lines = [], []
    unchanged = 0
    for name, label, *_ in jobs:
        if name in broken or name in skipped:
            continue
        cur = found[name]
        if name in standing:
            lines = [getattr(v, "shown", v) for v in cur.values()]
            standing_lines.extend(lines)
            if not lines:
                unchanged += 1
            continue
        d = delta[name]
        keys = [("+", k) for k in d["added"]] + [("-", k) for k in d["removed"]] + \
               [("~", k) for k in d["changed"]]
        if not keys:
            unchanged += 1
        for op, key in keys:
            value = cur.get(key, prev.get(name, {}).get(key, ""))
            shown = getattr(value, "shown", value)
            changes.append({"op": op, "check": name, "label": label, "key": key,
                            "value": shown if op != "-" else ""})
    omitted = {}
    if not prev:
        changes, omitted = _cap_first_sweep(
            changes, found, tiered | AGED, sweep_cfg["first_sweep_max"])
    for name, fkey, value in crossed:
        changes.append({"op": "^", "check": name, "label": labels[name], "key": fkey,
                        "value": getattr(value, "shown", value)})
    more = ""
    if omitted:
        more = f"... {sum(omitted.values())} more (" + ", ".join(f"{k} {n}" for k, n in omitted.items()) + ")"
    standing_lines.extend(_standing_line(entities, unseen_ages))
    ladder_lines = []
    if ledger_error is None:
        try:
            ladder_lines = _ladder_lines(run_ctx, entities, paths.now())
        except Exception as exc:  # a ladder fault is BROKEN, the other checks still report
            broken["ladder"] = _reason(exc)
    count = len(changes) + len(standing_lines) + len(ladder_lines)
    code = BROKEN if broken else (REPORT if count else OK)
    idle_shown = "broken" if "idle" in broken else idle_text
    summary = f"sweep: {count} changes, {unchanged} checks unchanged, {len(broken)} broken, idle {idle_shown}"

    if as_json:
        out = {
            "changes": [{"op": c["op"], "check": c["check"].removeprefix("plugin:"), "key": c["key"],
                         "value": c["value"]} for c in changes],
            "standing": standing_lines,
            "ladder": ladder_lines,
            "more": more,
            "broken": [{"check": n.removeprefix("plugin:"), "reason": r} for n, r in broken.items()],
            "skipped": [{"check": n, "reason": r} for n, r in skipped.items()],
            "unchanged": unchanged, "idle": idle_shown, "exit": code,
        }
        if full:
            out["findings"] = {n: {k: getattr(v, "shown", v) for k, v in vals.items()}
                               for n, vals in found.items()}
        print(json.dumps(out, sort_keys=True))
        return code
    if full:
        shown_keys = {(c["check"], c["key"]) for c in changes}
        for name, label, *_ in jobs:
            if name in broken or name in skipped or name in standing:
                continue
            for key, value in found[name].items():
                if (name, key) not in shown_keys:
                    print(f"= {label} {key} {getattr(value, 'shown', value)}".rstrip())
    for c in changes:
        print(f"{c['op']} {c['label']} {c['key']} {c['value']}".rstrip())
    if more:
        print(more)
    for line in ladder_lines:
        print(line)
    for line in standing_lines:
        print(line)
    for name, reason in skipped.items():
        print(capability.skip_line(name, reason))
    for name, reason in broken.items():
        bare = name.removeprefix("plugin:")
        print(f"BROKEN {bare}: {reason}")
    print(summary)
    return code
