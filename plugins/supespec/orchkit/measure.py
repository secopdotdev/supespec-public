"""Transcript token measure: one streaming pass over a session transcript (JSONL)."""

import json
import re
import statistics
import sys
from datetime import datetime, timezone

from orchkit import BROKEN, OK, USAGE

DEFAULT_SWEEP_PREFIX = "Controller sweep"
DEFAULT_MESSAGE_PREFIX = "Another Claude session"

KINDS = ("sweep", "orchestrator", "other")
KIND_LABELS = {
    "sweep": "scheduled controller sweep",
    "orchestrator": "message from an orchestrator",
    "other": "operator and other prompts",
}

# Generic classes only; a project adds its own under [measure] bash_classes (name = regex).
BASH_CLASSES = {
    "worktree_remove": re.compile(r"worktree remove"),
    "curl": re.compile(r"curl"),
}

USAGE_TEXT = """usage: orchkit measure TRANSCRIPT [--since TIME] [--until TIME]
                      [--sweep-prefix TEXT] [--message-prefix TEXT] [--json]

TRANSCRIPT       session transcript, one JSON record per line
--since TIME     only records at or after TIME (ISO 8601; no zone means UTC)
--until TIME     only records before TIME
--sweep-prefix   a prompt starting with this text is a sweep turn (default "Controller sweep")
--message-prefix a prompt starting with this text is an orchestrator message turn (default "Another Claude session")
--json           print JSON instead of the table
"""


def _parse_time(text: str) -> datetime:
    value = text.strip()
    if value.endswith(("Z", "z")):
        value = value[:-1] + "+00:00"
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _parse_args(argv: list[str]) -> dict:
    opts = {"path": None, "since": None, "until": None, "json": False,
            "sweep_prefix": None, "message_prefix": None}
    valued = {"--since": "since", "--until": "until",
              "--sweep-prefix": "sweep_prefix", "--message-prefix": "message_prefix"}
    i = 0
    while i < len(argv):
        a = argv[i]
        name, eq, inline = a.partition("=")
        if a == "--json":
            opts["json"] = True
        elif name in valued:
            if eq:
                value = inline
            else:
                if i + 1 >= len(argv):
                    raise ValueError(f"{name} needs a value")
                i += 1
                value = argv[i]
            opts[valued[name]] = value
        elif a.startswith("-"):
            raise ValueError(f"unknown flag {a}")
        elif opts["path"] is None:
            opts["path"] = a
        else:
            raise ValueError(f"unexpected argument {a}")
        i += 1
    if opts["path"] is None:
        raise ValueError("a transcript path is needed")
    for key in ("since", "until"):
        if opts[key] is not None:
            try:
                opts[key] = _parse_time(opts[key])
            except ValueError:
                raise ValueError(f"--{key} is not an ISO 8601 time: {opts[key]!r}") from None
    return opts


def _text_of(content):
    """The prompt text of a user record, or None when it is not a text prompt."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_result":
                return None
            if block.get("type") == "text" and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return "\n".join(parts) if parts else None
    return None


def _result_len(content) -> int:
    if isinstance(content, str):
        return len(content.encode("utf-8"))
    if isinstance(content, list):
        return sum(_result_len(b.get("text", "")) if isinstance(b, dict) else 0 for b in content)
    return 0


def _int(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


class _Bucket:
    def __init__(self):
        self.turns = 0
        self.calls = 0
        self.input = 0
        self.cache = 0
        self.output = 0
        self.result_bytes = []
        self.tools = {}
        self.bash = {}


class _Turn:
    def __init__(self, kind: str):
        self.kind = kind
        self.message_ids = set()
        self.tool_ids = set()
        self.result_bytes = 0


def measure(lines, since=None, until=None,
            sweep_prefix=DEFAULT_SWEEP_PREFIX, message_prefix=DEFAULT_MESSAGE_PREFIX,
            bash_classes=None) -> dict:
    """Stream `lines` once; memory grows with the turn count, not the transcript size."""
    classes = BASH_CLASSES if bash_classes is None else bash_classes
    buckets = {k: _Bucket() for k in KINDS}
    skipped = 0
    turn = None
    first = last = None

    def close():
        if turn is not None:
            buckets[turn.kind].result_bytes.append(turn.result_bytes)

    for line in lines:
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
            if not isinstance(rec, dict):
                raise ValueError("not an object")
            stamp = rec.get("timestamp")
            when = _parse_time(stamp) if (since or until) and isinstance(stamp, str) else None
            if (since or until) and when is None:
                raise ValueError("no timestamp")
        except (ValueError, TypeError, RecursionError):
            skipped += 1
            continue
        if when is not None and ((since and when < since) or (until and when >= until)):
            continue
        if isinstance(rec.get("timestamp"), str):
            first = rec["timestamp"] if first is None else first
            last = rec["timestamp"]
        try:
            msg = rec.get("message")
            msg = msg if isinstance(msg, dict) else {}
            kind = rec.get("type")
            if kind == "user":
                text = _text_of(msg.get("content"))
                if text is not None:
                    new_kind = None
                    if text.startswith(sweep_prefix):
                        new_kind = "sweep"
                    elif text.startswith(message_prefix):
                        new_kind = "orchestrator"
                    elif not rec.get("isMeta"):
                        new_kind = "other"
                    if new_kind:
                        close()
                        turn = _Turn(new_kind)
                        buckets[new_kind].turns += 1
                elif isinstance(msg.get("content"), list):
                    if turn is None:
                        turn = _Turn("other")
                    for block in msg["content"]:
                        if isinstance(block, dict) and block.get("type") == "tool_result":
                            turn.result_bytes += _result_len(block.get("content"))
            elif kind == "assistant":
                if turn is None:
                    turn = _Turn("other")
                bucket = buckets[turn.kind]
                mid = msg.get("id")
                if mid is not None and not isinstance(mid, str):
                    raise ValueError("message id is not text")
                for block in msg.get("content") if isinstance(msg.get("content"), list) else []:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        if block.get("id") is not None and not isinstance(block["id"], str):
                            raise ValueError("tool_use id is not text")
                        if block.get("input") is not None and not isinstance(block["input"], dict):
                            raise ValueError("tool_use input is not an object")
                if mid is None or mid not in turn.message_ids:
                    if mid is not None:
                        turn.message_ids.add(mid)
                    usage = msg.get("usage")
                    usage = usage if isinstance(usage, dict) else {}
                    bucket.calls += 1
                    cached = _int(usage.get("cache_read_input_tokens")) + _int(usage.get("cache_creation_input_tokens"))
                    bucket.input += _int(usage.get("input_tokens")) + cached
                    bucket.cache += cached
                    bucket.output += _int(usage.get("output_tokens"))
                content = msg.get("content")
                for block in content if isinstance(content, list) else []:
                    if not (isinstance(block, dict) and block.get("type") == "tool_use"):
                        continue
                    tid = block.get("id")
                    if tid is not None:
                        if tid in turn.tool_ids:
                            continue
                        turn.tool_ids.add(tid)
                    name = str(block.get("name"))
                    bucket.tools[name] = bucket.tools.get(name, 0) + 1
                    cmd = (block.get("input") or {}).get("command") if name == "Bash" else None
                    if isinstance(cmd, str):
                        for label, rx in classes.items():
                            if rx.search(cmd):
                                bucket.bash[label] = bucket.bash.get(label, 0) + 1
        except (TypeError, AttributeError, ValueError, RecursionError):
            skipped += 1
    close()
    return _summary(buckets, skipped, first, last)


def _mean(num, den):
    return round(num / den, 1) if den else 0.0


def _summary(buckets, skipped, first, last) -> dict:
    rows = {}
    for kind in KINDS:
        b = buckets[kind]
        sizes = b.result_bytes
        rows[kind] = {
            "turns": b.turns,
            "calls": b.calls,
            "calls_per_turn": _mean(b.calls, b.turns),
            "input_tokens": b.input,
            "cache_tokens": b.cache,
            "context_per_call": _mean(b.input, b.calls),
            "output_tokens": b.output,
            "result_bytes_median": statistics.median(sizes) if sizes else 0,
            "result_bytes_mean": _mean(sum(sizes), len(sizes)),
            "tools": dict(sorted(b.tools.items())),
            "bash_classes": dict(sorted(b.bash.items())),
        }
    total = {"turns": 0, "calls": 0, "input_tokens": 0, "cache_tokens": 0, "output_tokens": 0, "tools": {}, "bash_classes": {}}
    for kind in KINDS:
        for key in ("turns", "calls", "input_tokens", "cache_tokens", "output_tokens"):
            total[key] += rows[kind][key]
        for key in ("tools", "bash_classes"):
            for name, n in rows[kind][key].items():
                total[key][name] = total[key].get(name, 0) + n
    total["tools"] = dict(sorted(total["tools"].items()))
    total["bash_classes"] = dict(sorted(total["bash_classes"].items()))
    return {"first": first, "last": last, "skipped": skipped, "kinds": rows, "total": total}


def render(result: dict) -> str:
    head = ["turn kind", "turns", "API calls", "calls per turn (mean)",
            "input tokens (incl. cache reads)", "context per call (mean)", "output tokens"]
    table = [head]
    for kind in KINDS:
        r = result["kinds"][kind]
        table.append([KIND_LABELS[kind], f"{r['turns']:,}", f"{r['calls']:,}", f"{r['calls_per_turn']:.1f}",
                      f"{r['input_tokens']:,}", f"{r['context_per_call']:,.0f}", f"{r['output_tokens']:,}"])
    t = result["total"]
    table.append(["total", f"{t['turns']:,}", f"{t['calls']:,}", "", f"{t['input_tokens']:,}", "",
                  f"{t['output_tokens']:,}"])
    out = ["| " + " | ".join(row) + " |" for row in table]
    out.insert(1, "|" + "---|" * len(head))
    out.append("")
    out.append(f"window: {result['first']} to {result['last']}")
    for kind in KINDS:
        r = result["kinds"][kind]
        out.append(f"tool result bytes per turn, {kind}: median {r['result_bytes_median']:,.0f}, "
                   f"mean {r['result_bytes_mean']:,.0f}")
    out.append("tool calls: " + (", ".join(f"{k} {v}" for k, v in t["tools"].items()) or "none"))
    out.append("bash classes: " + (", ".join(f"{k} {v}" for k, v in t["bash_classes"].items()) or "none"))
    out.append(f"skipped={result['skipped']}")
    return "\n".join(out)


DEFAULT_MIN_N = 5
EXIT_SMALL_SAMPLE = 3
COMPARE_USAGE = "usage: orchkit measure compare BEFORE.json AFTER.json [--min-n N]"


def _load_summary(path: str) -> dict:
    """A `measure --json` summary; raises ValueError when the shape is wrong."""
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    kinds = data.get("kinds") if isinstance(data, dict) else None
    if not isinstance(kinds, dict):
        raise ValueError("not a measure --json summary")
    for kind in KINDS:
        row = kinds.get(kind)
        if not isinstance(row, dict):
            raise ValueError(f"no {kind} row")
        for key in ("turns", "input_tokens", "output_tokens"):
            if not isinstance(row.get(key), int) or isinstance(row.get(key), bool):
                raise ValueError(f"{kind} {key} is not a whole number")
    return data


def _signed(n: int) -> str:
    return f"{n:+,}"


def _render_compare(before: dict, after: dict) -> str:
    head = ["turn kind", "input tokens before", "input tokens after", "input delta",
            "output tokens before", "output tokens after", "output delta"]
    table = [head]
    for kind in KINDS:
        b, a = before["kinds"][kind], after["kinds"][kind]
        table.append([KIND_LABELS[kind],
                      f"{b['input_tokens']:,}", f"{a['input_tokens']:,}", _signed(a["input_tokens"] - b["input_tokens"]),
                      f"{b['output_tokens']:,}", f"{a['output_tokens']:,}", _signed(a["output_tokens"] - b["output_tokens"])])
    out = ["| " + " | ".join(row) + " |" for row in table]
    out.insert(1, "|" + "---|" * len(head))
    out.append("")
    out.append("controller turns (sweep): before "
               f"{before['kinds']['sweep']['turns']}, after {after['kinds']['sweep']['turns']}")
    out.append("")
    if all(isinstance(s["kinds"][k].get("cache_tokens"), int) for s in (before, after) for k in KINDS):
        cache = [["turn kind", "cache tokens before", "cache tokens after", "cache delta"]]
        for kind in KINDS:
            b, a = before["kinds"][kind]["cache_tokens"], after["kinds"][kind]["cache_tokens"]
            cache.append([KIND_LABELS[kind], f"{b:,}", f"{a:,}", _signed(a - b)])
        out.extend("| " + " | ".join(row) + " |" for row in cache)
        out.insert(len(out) - len(KINDS), "|" + "---|" * 4)
    else:
        out.append("cache tokens: not compared, a summary has no cache_tokens field")
    out.append("input tokens include cache reads and cache creation (cache tokens: reads plus creation)")
    return "\n".join(out)


def _compare(argv: list[str]) -> int:
    paths = []
    min_n = DEFAULT_MIN_N
    i = 0
    while i < len(argv):
        a = argv[i]
        name, eq, inline = a.partition("=")
        if name == "--min-n":
            if eq:
                value = inline
            else:
                if i + 1 >= len(argv):
                    print("orchkit: measure: --min-n needs a value", file=sys.stderr)
                    return USAGE
                i += 1
                value = argv[i]
            try:
                min_n = int(value)
            except ValueError:
                print(f"orchkit: measure: --min-n is not a whole number: {value!r}", file=sys.stderr)
                return USAGE
            if min_n < 0:
                print("orchkit: measure: --min-n cannot be negative", file=sys.stderr)
                return USAGE
        elif a.startswith("-"):
            print(f"orchkit: measure: unknown flag {a}", file=sys.stderr)
            return USAGE
        else:
            paths.append(a)
        i += 1
    if len(paths) != 2:
        print(f"orchkit: measure: {COMPARE_USAGE}", file=sys.stderr)
        return USAGE
    summaries = []
    for path in paths:
        try:
            summaries.append(_load_summary(path))
        except (OSError, ValueError) as exc:
            print(f"orchkit: measure compare: cannot read {path}: {exc}", file=sys.stderr)
            return BROKEN
    before, after = summaries
    short = [(label, data["kinds"]["sweep"]["turns"])
             for label, data in (("before", before), ("after", after))
             if data["kinds"]["sweep"]["turns"] < min_n]
    if short:
        for label, n in short:
            print(f"{label}: insufficient sample (n={n}); need at least {min_n} controller turns")
        return EXIT_SMALL_SAMPLE
    print(_render_compare(before, after))
    return OK


def main(argv: list[str], ctx: dict) -> int:
    if argv and argv[0] in ("-h", "--help"):
        print(USAGE_TEXT, end="")
        return OK
    if argv and argv[0] == "compare":
        return _compare(argv[1:])
    try:
        opts = _parse_args(argv)
    except ValueError as exc:
        print(f"orchkit: measure: {exc}", file=sys.stderr)
        return USAGE
    conf = (ctx.get("cfg") or {}).get("measure") or {}
    prefixes = conf.get("turn_prefixes") or {}
    sweep_prefix = opts["sweep_prefix"] or prefixes.get("sweep") or DEFAULT_SWEEP_PREFIX
    message_prefix = opts["message_prefix"] or prefixes.get("message") or DEFAULT_MESSAGE_PREFIX
    classes = None
    if "bash_classes" in conf:
        try:
            classes = {name: re.compile(rx) for name, rx in conf["bash_classes"].items()}
        except re.error as exc:
            print(f"orchkit: measure: bad [measure] bash_classes regex: {exc}", file=sys.stderr)
            return USAGE
    try:
        with open(opts["path"], encoding="utf-8", errors="replace") as handle:
            result = measure(handle, opts["since"], opts["until"], sweep_prefix, message_prefix, classes)
    except OSError as exc:
        print(f"orchkit: measure: cannot read {opts['path']}: {exc}", file=sys.stderr)
        return BROKEN
    print(json.dumps(result, indent=2) if opts["json"] else render(result))
    return OK
