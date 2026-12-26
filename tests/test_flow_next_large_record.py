"""flow-next must not die of SIGPIPE (exit 141) on a record larger than the pipe buffer.

It runs under `set -euo pipefail`. An awk that exits at the first match, fed by `printf | awk`, kills the writer: always
on a record over 64 KiB, and now and then on a small one on a loaded host (the flaky flow-next suite).
"""
import subprocess
from pathlib import Path

FLOW_NEXT = Path(__file__).resolve().parents[1] / "plugins" / "supespec" / "skills" / "flow" / "scripts" / "flow-next"
NOTE = "x" * 200_000


def test_a_large_record_still_prints_its_next_line(tmp_path):
    record = tmp_path / "record.md"
    record.write_text(
        "---\nfeature_dir: specs/001-x/\nrecipe: Full\nstatus: in-progress\ngo_back_target: plan\n---\n\n"
        "| Stage | Status | Note | Artifact |\n|-------|--------|------|----------|\n"
        f"| specify | done | {NOTE} | spec.md |\n| plan | pending | | |\n"
    )
    (tmp_path / "specs" / "001-x").mkdir(parents=True)
    result = subprocess.run(["bash", str(FLOW_NEXT), str(tmp_path / "specs" / "001-x"), str(record)], cwd=tmp_path,
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, (result.returncode, result.stderr[:500])
    assert result.stdout.startswith(("NEXT ", "ASK ")), result.stdout[:200]
