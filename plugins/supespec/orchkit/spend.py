"""`orchkit spend`: token totals per model from a transcript. Tokens only; no price table, so no dollar figure."""
import json
import sys

from orchkit import BROKEN, OK, USAGE
from orchkit.measure import _int, _parse_time

_USAGE = "usage: orchkit spend <transcript.jsonl> [--since ISO] [--json]"
_KEYS = (("in", "input_tokens"), ("cache_read", "cache_read_input_tokens"),
         ("cache_write", "cache_creation_input_tokens"), ("out", "output_tokens"))


def _parse(argv):
    path, since, as_json = None, None, False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--json":
            as_json = True
        elif a == "--since" or a.startswith("--since="):
            if a == "--since":
                i += 1
                if i >= len(argv):
                    raise ValueError("--since needs a value")
                text = argv[i]
            else:
                text = a[len("--since="):]
            since = _parse_time(text)
        elif a.startswith("-") or path is not None:
            raise ValueError(f"unexpected argument: {a}")
        else:
            path = a
        i += 1
    if path is None:
        raise ValueError("a transcript path is needed")
    return path, since, as_json


def _line(label, row):
    return f"spend: {label} " + " ".join(f"{k}={row[k]}" for k, _ in _KEYS)


def main(argv, ctx):
    try:
        path, since, as_json = _parse(list(argv))
    except ValueError as exc:
        print(f"orchkit: spend: {exc}\n{_USAGE}", file=sys.stderr)
        return USAGE
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError as exc:
        print(f"orchkit: BROKEN spend: {exc}", file=sys.stderr)
        return BROKEN
    models: dict = {}
    seen = set()
    for line in lines:
        try:
            rec = json.loads(line)
            msg = rec["message"]
            usage = msg["usage"]
            if not isinstance(usage, dict):
                continue
            if since is not None:
                stamp = rec.get("timestamp")
                if not isinstance(stamp, str) or _parse_time(stamp) < since:
                    continue
            mid = msg.get("id")
            if isinstance(mid, str):
                if mid in seen:
                    continue
                seen.add(mid)
            model = str(msg.get("model"))
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            continue
        row = models.setdefault(model, dict.fromkeys((k for k, _ in _KEYS), 0))
        for short, long in _KEYS:
            row[short] += _int(usage.get(long))
    total = dict.fromkeys((k for k, _ in _KEYS), 0)
    for row in models.values():
        for k in total:
            total[k] += row[k]
    budget = ((ctx.get("cfg") or {}).get("approvals") or {}).get("budget_usd")
    if as_json:
        out = {"models": models, "total": total}
        if budget is not None:
            out["budget_usd"] = budget
        print(json.dumps(out))
        return OK
    for model in sorted(models):
        print(_line(model, models[model]))
    print(_line("total", total))
    if budget is not None:
        print(f"spend: budget_usd={budget} is set; this report counts tokens, not dollars")
    return OK
