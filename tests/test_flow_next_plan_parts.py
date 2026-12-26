"""A plan split into <name>.md and <name>-part<k>.md is one plan to the coverage gate and --reconcile-check."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

FLOW_NEXT = Path(__file__).resolve().parents[1] / "plugins/supespec/skills/flow/scripts/flow-next"
PLAN = "docs/superpowers/plans/2026-12-24-x.md"
PART2 = "docs/superpowers/plans/2026-12-24-x-part2.md"
RECORD = f"""---
status: active
flow: Full
isolation: worktree
feature_dir: specs/001-x/
started: 2026-12-23
updated: 2026-12-23
sdd_plan_path: {PLAN}
---

| Stage | Status | Note | Artifact |
|-------|--------|------|----------|
| tasks | done | | |
| bridge | done | | |
| build | pending | | |
"""
GIT_ID = {f"GIT_{who}_{key}": value for who in ("AUTHOR", "COMMITTER")
          for key, value in (("NAME", "t"), ("EMAIL", "t@example.invalid"))}


def run(root: Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, **GIT_ID, "HOME": str(root / "home"), "GIT_CEILING_DIRECTORIES": str(root.parent)}
    return subprocess.run(args, cwd=root, env=env, capture_output=True, text=True, timeout=60)


def flow(root: Path, *args: str) -> str:
    out = run(root, str(FLOW_NEXT), "specs/001-x", "rec.md", *args)
    return out.stdout + out.stderr


def project(root: Path, *plans: tuple[str, str], ticked: bool = False) -> Path:
    mark = "x" if ticked else " "
    for rel, text in [("rec.md", RECORD), ("specs/001-x/tasks.md", f"- [{mark}] T001 a\n- [{mark}] T002 b\n"), *plans]:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (root / "home").mkdir(exist_ok=True)
    for args in (("init", "-q"), ("add", "rec.md", "specs", "docs"), ("commit", "-qm", "bridge")):
        done = run(root, "git", *args)
        assert done.returncode == 0, done.stderr
    return root


# The fence left open at the end of the first file must not hide the second file's headings.
FIRST = (PLAN, "# Plan\n\n### Task 1: a (T001)\n\n```\n")
SECOND = (PART2, "# Plan, part 2\n\n### Task 1: b (T002)\n")


def test_ids_spread_over_two_parts_pass_the_coverage_gate(tmp_path: Path):
    out = flow(project(tmp_path, FIRST, SECOND))
    assert "Sliceability and Coverage Gate failed" not in out and "K=2" in out, out


def test_reconcile_check_reads_both_parts(tmp_path: Path):
    out = flow(project(tmp_path, FIRST, SECOND), "--reconcile-check")
    assert "T001,T002" in out, out


def test_ticked_tasks_in_both_parts_reconcile_clean(tmp_path: Path):
    out = flow(project(tmp_path, FIRST, SECOND, ticked=True), "--reconcile-check")
    assert out.startswith("NEXT finish |"), out


def test_removed_part_makes_the_gate_name_the_missing_id(tmp_path: Path):
    project(tmp_path, FIRST, SECOND)
    (tmp_path / PART2).unlink()
    out = flow(tmp_path)
    assert "missing: T002" in out, out


def test_removed_part_makes_reconcile_check_name_the_missing_id(tmp_path: Path):
    project(tmp_path, FIRST, SECOND, ticked=True)
    run(tmp_path, "git", "rm", "-q", PART2)
    run(tmp_path, "git", "commit", "-qm", "drop part 2")
    out = flow(tmp_path, "--reconcile-check")
    assert "T002" in out and "NEXT finish" not in out, out


def test_a_sibling_that_is_not_a_numbered_part_is_not_read(tmp_path: Path):
    other = (PLAN.replace(".md", "-partial.md"), SECOND[1])
    out = flow(project(tmp_path, FIRST, other))
    assert "missing: T002" in out, out


def test_single_file_plan_output_is_unchanged(tmp_path: Path):
    project(tmp_path, (PLAN, "### Task 1: a (T001)\n"))
    assert "gate failed with K=1, missing: T002, extra: none" in flow(tmp_path)
    assert flow(tmp_path, "--reconcile-check") == (
        "ASK tasks cited by the plan but still open: T001 — re-run the open tasks | leave open with reason | stop?\n")


TABLE = "## Pre-approvals\n\n| ID | Class | Action | Task | Cost | Note |\n|---|---|---|---|---|---|\n"
CLEAN = (PLAN, f"# Plan\n\n{TABLE}\n### Task 1: a (T001)\nApprovals: none\n")
CLEAN2 = (PART2, f"# Plan, part 2\n\n{TABLE}\n### Task 1: b (T002)\nApprovals: none\n")
PENDING2 = (PART2, f"# Plan, part 2\n\n{TABLE}| A1 | outward | send a report | 1 | noise |  |\n\n"
                   "### Task 1: b (T002)\nApprovals: A1\n")


def token(out: str) -> str:
    return out.split("then append plan-accepted:")[1].split()[0]


def accept(root: Path, sha: str) -> None:
    rec = root / "rec.md"
    rec.write_text(rec.read_text(encoding="utf-8").replace("| bridge | done | |", f"| bridge | done | plan-accepted:{sha} |"),
                   encoding="utf-8")


def test_the_build_gate_holds_on_an_unapproved_action_in_a_later_part(tmp_path: Path):
    out = flow(project(tmp_path, CLEAN, PENDING2))
    assert out.startswith("ASK approve the pending approvals") and "x-part2.md" in out, out


def test_a_changed_part_invalidates_acceptance(tmp_path: Path):
    project(tmp_path, CLEAN, CLEAN2)
    accept(tmp_path, token(flow(tmp_path)))
    assert "plan not yet accepted" not in flow(tmp_path) and "plan changed" not in flow(tmp_path)
    (tmp_path / PART2).write_text(CLEAN2[1] + "More text.\n", encoding="utf-8")
    out = flow(tmp_path)
    assert "plan changed after acceptance" in out, out


def test_a_missing_part_invalidates_acceptance(tmp_path: Path):
    project(tmp_path, CLEAN, CLEAN2, ticked=True)
    accept(tmp_path, token(flow(tmp_path)))
    (tmp_path / PART2).unlink()
    out = flow(tmp_path)
    assert "plan changed after acceptance" in out, out


def test_the_raw_hash_of_part_one_does_not_accept_a_split_plan(tmp_path: Path):
    project(tmp_path, CLEAN, CLEAN2)
    accept(tmp_path, run(tmp_path, "git", "hash-object", "--no-filters", PLAN).stdout.strip())
    assert "plan changed after acceptance" in flow(tmp_path)


def test_plan_check_reads_every_part(tmp_path: Path):
    out = flow(project(tmp_path, CLEAN, CLEAN2), "--plan-check")
    assert out.count("PLAN-CHECK-C1 SUMMARY") == 2 and f"PLAN-CHECK-PART {PART2}" in out, out
    assert "PLAN-CHECK-PART" not in flow(tmp_path, "--plan-check", PART2)


def test_the_opus_allowance_counts_across_parts(tmp_path: Path):
    opus = "## Pre-approvals\n\n| ID | Class | Action | Task | Cost | Note |\n|---|---|---|---|---|---|\n" \
           "| A1 | opus | dispatch Opus | 1 | money |  |\n\n### Task 1: a (T00%d)\nApprovals: A1\nOpus reviews it.\n"
    project(tmp_path, (PLAN, opus % 1), (PART2, opus % 2))
    rec = tmp_path / "rec.md"
    rec.write_text(rec.read_text(encoding="utf-8") + "| isolate | done | opus-allowance: 1 | |\n", encoding="utf-8")
    first = run(tmp_path, str(FLOW_NEXT), "--approval-check", PLAN, "--record", "rec.md")
    second = run(tmp_path, str(FLOW_NEXT), "--approval-check", PART2, "--record", "rec.md")
    assert first.returncode == 0, first.stdout
    assert second.returncode == 1 and "allowance is 1 (parked: T1)" in second.stdout, second.stdout


def test_the_opus_allowance_counts_across_parts_without_a_table(tmp_path: Path):
    opus = "### Task 1: a (T00%d)\nOpus reviews it.\n"
    project(tmp_path, (PLAN, opus % 1), (PART2, opus % 2))
    cfg = tmp_path / ".supespec/orchkit.toml"
    cfg.parent.mkdir()
    cfg.write_text("[approvals]\nopus_root_cause = 1\n", encoding="utf-8")
    first = run(tmp_path, str(FLOW_NEXT), "--approval-check", PLAN, "--record", "rec.md")
    second = run(tmp_path, str(FLOW_NEXT), "--approval-check", PART2, "--record", "rec.md")
    assert first.returncode == 0 and "COVERED-BY-ALLOWANCE T1" in first.stdout, first.stdout
    assert second.returncode == 1 and "COVERED-BY-ALLOWANCE" not in second.stdout, second.stdout
    out = flow(tmp_path)
    assert out.startswith("ASK approve the pending approvals") and "x-part2.md" in out, out


@pytest.mark.parametrize("name", ["-part02.md", "-part0.md"])
def test_a_part_number_with_a_leading_zero_is_refused(tmp_path: Path, name: str):
    odd = (PLAN.replace(".md", name), "# Plan, again\n\n### Task 1: c (T002)\n")
    project(tmp_path, CLEAN, CLEAN2, odd)
    for plan in (PLAN, PART2, odd[0]):
        done = run(tmp_path, str(FLOW_NEXT), "--approval-check", plan, "--record", "rec.md")
        assert done.returncode != 0 and "leading zero" in done.stdout, (plan, done.stdout)
    out = flow(tmp_path)
    assert out.startswith("ASK could not read the plan") and "leading zero" in out, out


@pytest.mark.parametrize("name", ["-part2a.md", "-part-2.md", "-Part2.md", "-part2.MD"])
def test_the_gate_line_names_a_skipped_part_sibling(tmp_path: Path, name: str):
    odd = PLAN.replace(".md", name)
    project(tmp_path, (PLAN, "### Task 1: a (T001)\n### Task 2: b (T002)\n"), (odd, "### Task 3: c\n"))
    out = flow(tmp_path)
    assert "Gate passed (K=2)" in out and f"skipped, not a numbered part: 2026-12-24-x{name}" in out, out


def test_a_failed_gate_line_names_a_skipped_part_sibling(tmp_path: Path):
    odd = PLAN.replace(".md", "-part2a.md")
    out = flow(project(tmp_path, FIRST, (odd, SECOND[1])))
    assert "missing: T002" in out and "skipped, not a numbered part: 2026-12-24-x-part2a.md" in out, out
