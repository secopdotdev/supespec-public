"""Lint for plugins/supespec/reference/supespec.env.example (safe to source)."""
import os
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
ENVF = Path(os.environ.get("ENV_EXAMPLE_PATH") or REPO / "plugins/supespec/reference/supespec.env.example")
ASSIGN = re.compile(r"^[A-Z][A-Z0-9_]*=$")
COMMENTED = re.compile(r"^# [A-Z][A-Z0-9_]*=<[^<>]*>")


def lint(text):
    lines = text.split("\n")
    bad = []
    for i, line in enumerate(lines, 1):
        if not line.strip():
            continue
        if line.startswith("#"):
            if COMMENTED.match(line) or re.match(r"^#\s*[A-Z][A-Z0-9_]*=", line):
                if not _commented_above(lines, i):
                    bad.append(f"line {i}: {line!r} has no comment line above")
            continue
        if not ASSIGN.match(line):
            bad.append(f"line {i}: not an empty NAME= assignment (or end-of-line comment): {line!r}")
            continue
        if not _commented_above(lines, i):
            bad.append(f"line {i}: {line!r} has no comment line above")
    return bad


def _commented_above(lines, i):
    if i < 2:
        return False
    above = lines[i - 2]
    return above.startswith("# ") and not above.startswith("# ====")


def test_lint_real_file():
    assert lint(ENVF.read_text()) == []


def test_lint_catches_end_of_line_comment():
    text = ENVF.read_text().replace("\nORCHKIT_CONFIG=", "\nORCHKIT_CONFIG= # x", 1)
    assert text != ENVF.read_text()
    assert lint(text)


def test_lint_catches_missing_comment_above(tmp_path):
    lines = ENVF.read_text().split("\n")
    idx = next(i for i, l in enumerate(lines) if ASSIGN.match(l))
    lines.insert(idx, "")
    assert lint("\n".join(lines))


def test_variable_count():
    text = ENVF.read_text().split("\n")
    names = [l for l in text if ASSIGN.match(l)]
    commented = [l for l in text if COMMENTED.match(l)]
    assert len(names) + len(commented) == 32


def test_bash_n_and_source(tmp_path):
    assert subprocess.run(["bash", "-n", str(ENVF)]).returncode == 0
    r = subprocess.run(
        ["env", "-i", f"HOME={tmp_path}", "PATH=/usr/bin:/bin",
         "bash", "-c", 'set -eu; set -a; . "$1"; set +a', "_", str(ENVF)],
        capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stderr


def test_no_stale_crash_wording():
    text = ENVF.read_text()
    assert "crashes" not in text
    assert "may abort" not in text and "and may abort" not in text
    assert "Leave it unset for normal use; empty or unset means no ceiling, as in git." in text
    assert "# the bash scripts skip the global agents lookup when it is unset." in text


ACTIVE_NAMES = {
    "ORCHKIT_CONFIG", "ORCHKIT_LEDGER_DIR", "ORCHKIT_ROLE", "ORCHKIT_PROC_DIR",
    "ORCHKIT_MEMINFO", "ORCHKIT_WSL_MARKER", "ORCHKIT_WINDOWS_ROOT", "ORCHKIT_NOW",
    "ORCHKIT_TEST_CLOCK", "ORCHKIT_DENY_NAMES",
}


def test_active_names_are_exactly_the_pinned_set():
    active = {l[:-1] for l in ENVF.read_text().split("\n") if ASSIGN.match(l)}
    assert active == ACTIVE_NAMES
