"""Plugin checks: a command that prints `key<TAB>value` lines."""

from orchkit.checks import run_cmd

DEFAULT_TIMEOUT_S = 30


def run_entry(ctx, entry: dict) -> dict:
    name = entry["name"]
    out = run_cmd(list(entry.get("cmd", [])), ctx, f"plugin {name}",
                  limit=float(entry.get("timeout_s", DEFAULT_TIMEOUT_S)))
    found = {}
    for line in out.splitlines():
        if not line.strip():
            continue
        key, _, value = line.partition("\t")
        found[key] = value
    return found
