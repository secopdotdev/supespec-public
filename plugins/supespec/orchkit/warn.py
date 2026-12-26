"""`orchkit warn`: record a relay the controller sent, record the owner's reply, post one, list the ledger.

The controller delivers each relay itself (SendMessage by session name) and then runs
`warn sent`; a sweep keeps printing a relay until that record exists. `warn post` is the one
direct delivery: it writes the relay into the owner's inbox socket (deliver_socket) when the
owner's mode is known to be safe, and records `sent --via socket` before it sends. A post refused
before the send records nothing, so the relay stays pending for the controller; a send that then
fails (timeout, full queue) keeps its record (at most one post per step) and the ladder waits its window. Nothing here signals a process.
"""

import json
import sys
import time

from orchkit import BROKEN, OK, REPORT, USAGE, census, config, deliver_socket, ledger, paths
from orchkit.ladder import ACK_OUTCOMES

USAGE_TEXT = (
    "usage: orchkit warn sent <key> --step N --to NAME [--via sendmessage|socket]\n"
    "       orchkit warn post <key> --step N\n"
    f"       orchkit warn ack <key> --outcome {'|'.join(ACK_OUTCOMES)}\n"
    "       orchkit warn list [--json]"
)
VIA = ("sendmessage", "socket")
STEPS = (1, 2)


def _usage(msg: str) -> int:
    print(f"orchkit: warn: {msg}\n{USAGE_TEXT}", file=sys.stderr)
    return USAGE


def _options(args, names):
    """({name: value}, error) for `--name VALUE` or `--name=VALUE` pairs; every name needs a value."""
    got = {}
    i = 0
    while i < len(args):
        a = args[i]
        name, eq, value = a.partition("=")
        if name not in names:
            return None, f"unknown argument {a!r}"
        if not eq:
            i += 1
            if i >= len(args):
                return None, f"{name} needs a value"
            value = args[i]
        if name in got:
            return None, f"{name} given twice"
        got[name] = value
        i += 1
    return got, None


def _known(key):
    return ledger.load().get(key)


def _sent(args) -> int:
    if not args or args[0].startswith("-"):
        return _usage("sent needs a key")
    key = args[0]
    opts, err = _options(args[1:], ("--step", "--to", "--via"))
    if err:
        return _usage(err)
    if "--step" not in opts or "--to" not in opts:
        return _usage("sent needs --step and --to")
    try:
        step = int(opts["--step"])
    except ValueError:
        return _usage(f"--step must be a whole number, got {opts['--step']!r}")
    if step not in STEPS:
        return _usage(f"--step must be one of {', '.join(map(str, STEPS))}")
    via = opts.get("--via", "sendmessage")
    if via not in VIA:
        return _usage(f"--via must be one of {', '.join(VIA)}")
    if not opts["--to"].strip():
        return _usage("--to needs a session name")
    if _known(key) is None:
        print(f"orchkit: warn: unknown key {key!r}", file=sys.stderr)
        return BROKEN
    wrote = ledger.append({"kind": "sent", "key": key, "step": step, "to": opts["--to"], "via": via,
                           "at": paths.now()}, once=True)
    print(f"{'recorded' if wrote else 'already recorded'}: step {step} {key} to {opts['--to']}")
    return OK


def _post(args, ctx) -> int:
    from orchkit import sweep

    if not args or args[0].startswith("-"):
        return _usage("post needs a key")
    key = args[0]
    opts, err = _options(args[1:], ("--step",))
    if err:
        return _usage(err)
    if "--step" not in opts:
        return _usage("post needs --step")
    try:
        step = int(opts["--step"])
    except ValueError:
        return _usage(f"--step must be a whole number, got {opts['--step']!r}")
    if step not in STEPS:
        return _usage(f"--step must be one of {', '.join(map(str, STEPS))}")
    if _known(key) is None:
        print(f"orchkit: warn: unknown key {key!r}", file=sys.stderr)
        return BROKEN
    cfg = ctx.get("cfg") or config.defaults()
    if cfg["watch"]["deliver"] != "socket":
        print('orchkit: warn post: socket delivery is off ([watch] deliver = "relay"); nothing posted, '
              "send the relay with SendMessage as the sweep prints it")
        return REPORT
    act = next((a for a in sweep.planned_actions(ctx) if a.key == key and a.step == step), None)
    if act is None or act.kind != "relay":
        print(f"orchkit: warn post: no relay is owed for step {step} of {key}; nothing posted")
        return REPORT
    deadline = time.monotonic() + ctx["budget_s"]
    run = {**ctx, "remaining": lambda: deadline - time.monotonic()}
    target = next((s for s in census.sessions(run)
                   if act.to_session_id is not None and s.session_id == act.to_session_id
                   and s.name == act.to_name), None)
    if target is None:
        print(f"orchkit: warn post: {act.to_name} is not live; nothing posted")
        return REPORT
    reason, _live = deliver_socket.refusal(target, act.text, run)
    gone = bool(reason) and reason.startswith(deliver_socket.OWNER_GONE)
    if reason and not gone:
        print(f"{reason}; nothing recorded, send the relay with SendMessage as the sweep prints it")
        return REPORT
    record = {"kind": "sent", "key": key, "step": step, "to": act.to_name, "via": "socket",
              "at": paths.now(), "result": "pending"}
    if not ledger.append(record, once=True):  # recorded before the send, so a step is posted at most once
        print(f"already recorded: step {step} {key} to {act.to_name}")
        return OK
    result = reason if gone else deliver_socket.post(target, act.text, run)
    final = {**record, "result": "delivered" if result == "sent" else result.removeprefix("refused: ")}
    if result.startswith(deliver_socket.OWNER_GONE):
        final["owner_gone"] = True  # no retry; the ladder goes straight to the next step
    ledger.append(final)
    print(f"{result}: step {step} {key} to {act.to_name}")
    return OK if result == "sent" else REPORT


def _ack(args) -> int:
    if not args or args[0].startswith("-"):
        return _usage("ack needs a key")
    key = args[0]
    opts, err = _options(args[1:], ("--outcome",))
    if err:
        return _usage(err)
    if "--outcome" not in opts:
        return _usage("ack needs --outcome")
    if opts["--outcome"] not in ACK_OUTCOMES:
        return _usage(f"--outcome must be one of {', '.join(ACK_OUTCOMES)}")
    if _known(key) is None:
        print(f"orchkit: warn: unknown key {key!r}", file=sys.stderr)
        return BROKEN
    wrote = ledger.append({"kind": "ack", "key": key, "outcome": opts["--outcome"], "at": paths.now()}, once=True)
    print(f"{'recorded' if wrote else 'already recorded'}: ack {opts['--outcome']} {key}")
    return OK


def _list(args) -> int:
    if any(a != "--json" for a in args):
        return _usage(f"unknown argument {next(a for a in args if a != '--json')!r}")
    rows = [{"key": st.key, "cls": st.cls, "project": st.project, "first_seen": st.first_seen,
             "sent": sorted(st.sent), "ack": st.ack, "resolved": st.resolved}
            for st in ledger.load().values()]
    if args:
        print(json.dumps(rows, sort_keys=True))
        return OK
    for r in rows:
        steps = ",".join(map(str, r["sent"])) or "-"
        state = "resolved" if r["resolved"] else "open"
        print(f"{r['key']} {state} sent {steps} ack {r['ack'] or '-'} {r['project']}")
    return OK


def main(argv, ctx) -> int:
    if not argv:
        return _usage("needs sent, ack or list")
    verb, rest = argv[0], argv[1:]
    handlers = {"sent": _sent, "ack": _ack, "list": _list, "post": lambda a: _post(a, ctx)}
    if verb not in handlers:
        return _usage(f"unknown verb {verb!r}")
    try:
        return handlers[verb](rest)
    except ledger.Busy as exc:
        print(f"orchkit: BROKEN warn: {exc}", file=sys.stderr)
        return BROKEN
