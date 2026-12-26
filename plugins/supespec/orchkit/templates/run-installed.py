#!/usr/bin/env python3
"""Run the installed supespec plugin's `bin/orchkit` with these arguments.

The foreman's timer runs this copy, so a plugin update is used from the next start. It reads the path Claude Code
recorded for the plugin and runs nothing outside the plugin cache.
"""
import json
import os
import sys
from pathlib import Path

PLUGIN = "supespec@supespec"


def stop(message):
    print(f"run-installed: {message}", file=sys.stderr)
    sys.exit(1)


def main():
    plugins = Path.home() / ".claude" / "plugins"
    record = plugins / "installed_plugins.json"
    try:
        entries = json.loads(record.read_text(encoding="utf-8"))["plugins"][PLUGIN]
        # the user's own install first: a project's install may be an older one
        entry = sorted(entries, key=lambda e: e.get("scope") != "user")[0]
        root = Path(entry["installPath"]).resolve()
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        stop(f"cannot read the path of {PLUGIN} from {record}: {type(exc).__name__}: {exc}")
    cache = (plugins / "cache").resolve()
    if cache not in root.parents:
        stop(f"refused: {root} is outside {cache}")
    tool = str(root / "bin" / "orchkit")
    try:
        os.execv(tool, [tool, *sys.argv[1:]])
    except OSError as exc:
        stop(f"cannot run {tool}: {exc}")


if __name__ == "__main__":
    main()
