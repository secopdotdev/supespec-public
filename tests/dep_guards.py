"""What a bare machine can lack: the Superpowers plugin cache and the `specify` CLI.

A test skips for one of these only when the probe here finds it truly absent.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path


def cache_root() -> Path:
    return Path(os.environ.get("ADAPTER_PLUGIN_CACHE_ROOT") or Path.home() / ".claude" / "plugins" / "cache")


def has_superpowers(root: Path | None = None) -> bool:
    """Any Superpowers install under the cache, indexed or not: a broken index over an install is a failure, not this."""
    return any((root or cache_root()).glob("*/superpowers/*/skills/subagent-driven-development"))


def base_python_has_pytest() -> bool:
    """A venv built from, or a symlink to, this interpreter imports pytest only when the base interpreter has it: not
    when pytest lives in a venv of its own."""
    return subprocess.run([getattr(sys, "_base_executable", sys.executable), "-c", "import pytest"],
                          capture_output=True, timeout=60).returncode == 0


# The names a bash suite may print in `SKIP(absent: <name>)`.
PRESENT = {
    "specify": lambda: shutil.which("specify") is not None,
    "superpowers plugin": has_superpowers,
}
