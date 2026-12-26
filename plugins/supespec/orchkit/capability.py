"""Host capability checks. A check that needs one the host lacks prints `SKIP <check> <reason>`, never PASS.

`has_proc()` is True on Linux when the proc directory (`/proc`, or `ORCHKIT_PROC_DIR`) exists and holds
entries. `is_wsl()` is True when the WSL interop marker (`ORCHKIT_WSL_MARKER`, default
`/proc/sys/fs/binfmt_misc/WSLInterop`) exists. Neither raises.
"""

import os
import sys
from pathlib import Path

DEFAULT_WSL_MARKER = "/proc/sys/fs/binfmt_misc/WSLInterop"


def _proc_dir() -> Path:
    return Path(os.environ.get("ORCHKIT_PROC_DIR") or "/proc")


def has_proc() -> bool:
    if not sys.platform.startswith("linux"):
        return False
    try:
        root = _proc_dir()
        return root.is_dir() and next(iter(root.iterdir()), None) is not None
    except OSError:
        return False


def is_wsl() -> bool:
    if not sys.platform.startswith("linux"):
        return False
    try:
        return Path(os.environ.get("ORCHKIT_WSL_MARKER") or DEFAULT_WSL_MARKER).exists()
    except OSError:
        return False


def skip_line(check: str, reason: str) -> str:
    return f"SKIP {check} {reason}"
