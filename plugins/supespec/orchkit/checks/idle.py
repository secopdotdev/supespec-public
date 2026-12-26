"""Operator idle check: minutes since the last keyboard or mouse input, in three buckets.

`check(cfg)` returns `(text, code)`. `none`
gives `("n/a", OK)`; `auto` off WSL with no powershell gives `("SKIP idle not WSL", OK)`, never a pass. A host that should report but cannot (no output, bad exit, timeout,
no integer) is BROKEN with the reason, never a silent "n/a".
"""

import os
import shutil
import subprocess
from pathlib import Path

from orchkit import BROKEN, OK, capability

TIMEOUT_S = 15
DEFAULT_MARKER = "/proc/sys/fs/binfmt_misc/WSLInterop"
DEFAULT_WINDOWS_ROOT = "/mnt/c"
POWERSHELL_REL = "Windows/System32/WindowsPowerShell/v1.0/powershell.exe"

PS_SCRIPT = (
    'Add-Type -TypeDefinition \'using System; using System.Runtime.InteropServices; '
    'public static class Idle { '
    '[StructLayout(LayoutKind.Sequential)] struct LASTINPUTINFO { public uint cbSize; public uint dwTime; } '
    '[DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LASTINPUTINFO plii); '
    'public static long Minutes() { LASTINPUTINFO i = new LASTINPUTINFO(); '
    'i.cbSize = (uint)Marshal.SizeOf(i); GetLastInputInfo(ref i); '
    'return ((long)(uint)Environment.TickCount - (long)i.dwTime) / 60000; } }\'; '
    "[Idle]::Minutes()"
)


def _bucket(minutes: int) -> str:
    if minutes < 10:
        return "<10"
    if minutes <= 30:
        return "10-30"
    return ">30"


def _find_powershell() -> str | None:
    found = shutil.which("powershell.exe")
    if found:
        return found
    root = Path(os.environ.get("ORCHKIT_WINDOWS_ROOT") or DEFAULT_WINDOWS_ROOT)
    cand = root / POWERSHELL_REL
    if cand.is_file() and os.access(cand, os.X_OK):
        return str(cand)
    return None


def _run(argv: list[str], label: str) -> tuple[str | None, str | None]:
    """Run argv; return (stdout, None) or (None, reason)."""
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return None, f"{label} timed out after {TIMEOUT_S}s"
    except OSError as exc:
        return None, f"{label} could not run: {exc}"
    if proc.returncode != 0:
        return None, f"{label} exit {proc.returncode}"
    return proc.stdout.replace("\r", ""), None


def _first_integer(text: str) -> int | None:
    for line in text.split("\n"):
        line = line.strip()
        if line.isascii() and line.lstrip("-").isdigit():
            return int(line)
    return None


def _windows() -> tuple[str, int]:
    exe = _find_powershell()
    if exe is None:
        return "powershell.exe not found", BROKEN
    out, reason = _run([exe, "-NoProfile", "-NonInteractive", "-Command", PS_SCRIPT], "powershell.exe")
    if reason:
        return reason, BROKEN
    if not out.strip():
        return "powershell.exe gave no output", BROKEN
    value = _first_integer(out)
    if value is None:
        return f"powershell.exe gave no integer: {out.strip()[:80]}", BROKEN
    return _bucket(max(value, 0)), OK


def _command(cmd: list[str]) -> tuple[str, int]:
    if not cmd:
        return "idle = command needs idle_cmd", BROKEN
    out, reason = _run(list(cmd), "idle_cmd")
    if reason:
        return reason, BROKEN
    value = _first_integer(out)
    if value is None:
        return "idle_cmd printed no integer line", BROKEN
    return _bucket(max(value, 0)), OK


def check(cfg) -> tuple[str, int]:
    sweep = cfg["sweep"]
    mode = sweep["idle"]
    if mode == "none":
        return "n/a", OK
    if mode == "command":
        return _command(sweep["idle_cmd"])
    if mode == "windows":
        return _windows()
    marker = Path(os.environ.get("ORCHKIT_WSL_MARKER") or DEFAULT_MARKER)
    if marker.exists() or _find_powershell():
        return _windows()
    return capability.skip_line("idle", "not WSL"), OK
