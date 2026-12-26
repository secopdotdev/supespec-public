"""The Python the orchkit launcher (plugins/supespec/bin/orchkit) runs on, as seen from this host.

The launcher tries python3.15, then python3.14, on PATH. A test that runs the launcher is marked
`launcher_python`; conftest.py skips it, with a reason, when neither is on PATH (a host matter,
not a defect). CI installs 3.14 beside its default 3.12 (.github/workflows/ci.yml), so CI runs them.
"""
import os
import shutil

LAUNCHER_PYTHON = shutil.which("python3.15") or shutil.which("python3.14")

SKIP_REASON = (
    "orchkit launcher needs python3.14 or python3.15 on PATH (plugins/supespec/bin/orchkit); "
    "none found on this host. Install Python 3.14+ to run this test."
)

# A bare launcher PATH: /usr/bin:/bin, plus the launcher Python's own directory when it lives
# elsewhere (setup-python's toolcache in CI, a uv or pyenv install), so a bare-env test still
# reaches the interpreter the launcher needs.
_extra = os.path.dirname(LAUNCHER_PYTHON) if LAUNCHER_PYTHON else ""
BARE_PATH = "/usr/bin:/bin" + (f":{_extra}" if _extra and _extra not in ("/usr/bin", "/bin") else "")
