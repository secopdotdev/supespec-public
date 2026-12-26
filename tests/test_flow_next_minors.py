"""Low-severity review findings in flow-next, kept fixed."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
FLOW_NEXT = REPO / "plugins/supespec/skills/flow/scripts/flow-next"

FRONT = "---\nstatus: active\nflow: Full\nisolation: worktree\nfeature_dir: specs/001-x/\nstarted: 2026-09-26\nupdated: 2026-09-26\n"
HEAD = "| Stage | Status | Note | Artifact |\n|-------|--------|------|----------|\n"


def env(tmp_path: Path, **extra: str) -> dict:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return {**os.environ, "HOME": str(home), "GIT_CEILING_DIRECTORIES": str(tmp_path), **extra}


def run(tmp_path: Path, *args: str, cwd: Path | None = None, **extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=cwd or tmp_path, env=env(tmp_path, **extra), capture_output=True, text=True, timeout=60)


def project(tmp_path: Path, rows: str, front_extra: str = "", body: str = "") -> Path:
    (tmp_path / "specs/001-x").mkdir(parents=True, exist_ok=True)
    (tmp_path / "rec.md").write_text(f"{FRONT}{front_extra}---\n\n{HEAD}{rows}\n{body}", encoding="utf-8")
    return tmp_path


def flow(tmp_path: Path, *args: str, **extra: str) -> subprocess.CompletedProcess:
    return run(tmp_path, str(FLOW_NEXT), "specs/001-x", "rec.md", *args, **extra)


def commit_spec(tmp_path: Path, *versions: str) -> str:
    """Commit each version of spec.md in turn; return the first version's blob."""
    run(tmp_path, "git", "init", "-q")
    first = ""
    for i, text in enumerate(versions):
        (tmp_path / "specs/001-x/spec.md").write_text(text, encoding="utf-8")
        run(tmp_path, "git", "add", "specs")
        done = run(tmp_path, "git", "commit", "-qm", f"c{i}", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                   GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
        assert done.returncode == 0, done.stderr
        first = first or run(tmp_path, "git", "rev-parse", "HEAD:specs/001-x/spec.md").stdout.strip()
    return first


def test_plan_check_reads_a_last_line_with_no_newline(tmp_path: Path):
    project(tmp_path, "| build | pending | | |")
    (tmp_path / "p.md").write_text("### Task 1: A\n\n- [ ] Write the failing test\n- [ ] Run it: `pytest t.py`\nExpected: FAIL", encoding="utf-8")
    assert "PLAN-CHECK-C1 Task 1 PASS" in flow(tmp_path, "--plan-check", "p.md").stdout


def test_measure_rerun_ignores_go_back_fields_in_the_record_body(tmp_path: Path):
    project(tmp_path, "| specify | done | | |", body="go_back_target: specify\n")
    out = flow(tmp_path, "--measure-rerun")
    assert out.returncode == 1 and "no open go-back cycle" in out.stderr, out.stdout + out.stderr


def test_missing_go_back_from_still_names_a_stage(tmp_path: Path):
    project(tmp_path, "| specify | done | | |")
    blob = commit_spec(tmp_path, "# Spec\n")
    project(tmp_path, "| specify | done | | |\n| plan | pending | | |",
            front_extra=f"go_back_target: specify\ngo_back_prior_blob: {blob}\n")
    assert flow(tmp_path, "--measure-rerun").stdout.startswith("NEXT continue to plan |")


def test_unknown_flag_is_a_usage_error(tmp_path: Path):
    project(tmp_path, "| plan | pending | | |")
    out = flow(tmp_path, "--measure-reruns")
    assert out.returncode == 2 and "--measure-reruns" in out.stderr, out.stdout + out.stderr


@pytest.mark.skipif(shutil.which("mawk") is None, reason="mawk is not on PATH")
def test_gate_reads_four_digit_task_ids_under_mawk(tmp_path: Path):
    shim = tmp_path / "shim"
    shim.mkdir()
    (shim / "awk").symlink_to(shutil.which("mawk"))
    project(tmp_path, "| tasks | done | | |\n| bridge | done | | |\n| build | pending | | |")
    (tmp_path / "specs/001-x/001-x-sdd-plan.md").write_text("# Plan\n\n### Task 1: a (T1000)\n", encoding="utf-8")
    (tmp_path / "specs/001-x/tasks.md").write_text("- [ ] T1000 a\n", encoding="utf-8")
    out = flow(tmp_path, PATH=f"{shim}:{os.environ['PATH']}").stdout
    assert "missing:" not in out and "extra:" not in out, out


def test_removed_lines_starting_with_dashes_count_as_changes(tmp_path: Path):
    project(tmp_path, "| specify | done | | |")
    flags = "".join(f"--flag{i} old\n" for i in range(4))
    boxes = "".join(f"- [ ] box {i}\n" for i in range(4))
    blob = commit_spec(tmp_path, f"# Spec\n{flags}", f"# Spec\n{boxes}")
    project(tmp_path, "| specify | done | | |\n| plan | done | | |\n| tasks | done | | |\n| analyze | done | | |",
            front_extra=f"go_back_target: specify\ngo_back_from: analyze\ngo_back_prior_blob: {blob}\n")
    out = flow(tmp_path, "--measure-rerun").stdout
    assert "size content" in out or "changed content" in out, out


def test_separator_row_and_later_table_are_not_stage_rows(tmp_path: Path):
    project(tmp_path, "| --- | --- | --- | --- |\n| plan | pending | | |",
            body="## Notes\n\n| Date | Event |\n| today | x |\n")
    out = flow(tmp_path).stdout
    assert out.startswith("NEXT plan ") and "malformed row" not in out, out


# ------------------------------------------ standard steps: the exemption is an allow-list (review 2026-12-22) --

TABLE = "## Pre-approvals\n\n| ID | Class | Action | Task | Cost | Note |\n|--|--|--|--|--|--|\n"


def approvals(tmp_path: Path, mode: str, rows: str | None, approvals_line: str, body: str, *extra: str):
    table = "" if rows is None else f"{TABLE}{rows}\n\n"
    ap = "" if rows is None else f"Approvals: {approvals_line}\n"
    (tmp_path / "p.md").write_text(f"# Plan\n\n{table}### Task 1: Item\n\n{ap}{body}\n\n", encoding="utf-8")
    return run(tmp_path, str(FLOW_NEXT), mode, "p.md", *extra, ORCHKIT_CONFIG="")


@pytest.mark.parametrize("cls,action,cost", [
    ("outward", "Merge and email the release notes to all customers", "wrong mail"),
    ("outward", "Announce the deploy on Twitter", "public"),
    ("outward", "Merge, then notify the client in Slack", "client sees it"),
    ("outward", "Merge and tag the release v1.2.3", "public tag"),
    ("outward", "gh pr create and message the reviewers on Slack", "people pinged"),
    ("outward", "Deploy a new RDS instance, billed monthly", "$400 a month"),
    ("outward", "deploy the site", "$96 a month"),
    ("irreversible", "Merge duplicate customer records in the production database", "records lost"),
    ("irreversible", "Deploy and overwrite the production database with the seed data", "data lost"),
    ("irreversible", "deploy the site", "broken site"),
    ("outward", "Deploy and add Bob as an admin", "access"),
    ("outward", "gh pr merge 5 --admin", "skips the gates"),
    ("outward", "gh pr merge 5 -d", "branch deleted"),
])
def test_a_row_that_does_more_than_a_standard_step_is_asked(tmp_path: Path, cls: str, action: str, cost: str):
    out = approvals(tmp_path, "--approval-round", f"| X1 | {cls} | {action} | 1 | {cost} | |", "X1", "Run the step.").stdout
    assert any(line.startswith("ASK approve") and "X1 (" in line for line in out.splitlines()), out


@pytest.mark.parametrize("line", [
    'git push origin "main"', "git push origin 'main'", 'git push origin "+feat/x"', 'git push origin ":feat/x"',
    'git push "-f" origin feat/x', 'git push "upstream" feat/x', 'git push origin "v1.2.3"', 'git push origin "+HEAD:main"',
    "git push origin heads/main", "git push origin production", "git push origin gh-pages", "git push origin 1.2.0",
    "git push origin supespec-0.17.1", "git push origin develop", "git push origin trunk", "git push origin release/2",
    "git push origin Main", "git push origin HEAD", "git push", "git switch main && git push",
    "git -c remote.origin.mirror=true push", "git -C ../other-repo push origin feat/x", "cd ../other && git push origin feat/x",
    "git push origin feat/x \\\n  --force", "gh pr merge 5 --admin", "gh pr merge 5 -d", "gh pr merge 5 -sd",
    "gh pr merge 5 -R other/repo", "gh pr create \\\n  --repo upstream/x --fill", "gh pr create -Rother/repo --fill",
    "GH_REPO=other/repo gh pr create --fill", "push the branch, the tag and the notes to PyPI",
    "push the branch\nto the upstream public mirror", "Push the branch to origin, main and all tags",
    "Push the branch to origin,\nmain and all tags",
    "Deploy the stack to AWS with a new RDS instance (about $400 a month)", "post-merge announcement to the customer list",
    "```\ncd ../other\ngit push origin feat/x\n```",
])
def test_a_line_that_does_more_than_a_standard_step_is_a_gap(tmp_path: Path, line: str):
    for rows in ("", None):
        out = approvals(tmp_path, "--approval-check", rows, "none", f"Run: {line}" if not line.startswith("```") else line)
        assert out.returncode == 1, f"rows={rows!r} {out.stdout}{out.stderr}"


@pytest.mark.parametrize("line", [
    "Run: git push origin feature/x", "Run: git push -u origin 001-parser", "- [ ] **Step 2:** `git push origin fix/1`",
    "Run: gh pr create --fill --draft", "Run: gh pr merge 5 --squash --auto", "Run: git push origin feat/x, then gh pr create",
    "Merge the PR and deploy to prod.", "Run: gh pr merge 5, then deploy to prod and run the post-merge steps.",
    "Merge the branch and deploy it after the gates pass.",
])
def test_a_line_of_only_standard_steps_is_not_a_gap(tmp_path: Path, line: str):
    for rows in ("", None):
        out = approvals(tmp_path, "--approval-check", rows, "none", line)
        assert out.returncode == 0, f"rows={rows!r} {out.stdout}{out.stderr}"


@pytest.mark.parametrize("action", ["deploy the site", "gh pr merge into main", "Merge and deploy", "push the branch to origin"])
def test_a_row_of_only_standard_steps_is_never_asked(tmp_path: Path, action: str):
    row = f"| X1 | outward | {action} | 1 | broken site | |"
    assert "ASK approve" not in approvals(tmp_path, "--approval-round", row, "X1", "Run the step.").stdout
    assert approvals(tmp_path, "--approval-check", row, "X1", "Run the step.").returncode == 0


def test_a_declined_blanket_still_parks_the_deploy_of_an_older_plan(tmp_path: Path):
    (tmp_path / "rec.md").write_text(f"{HEAD}| isolate | done | declined: all (p.md) | |\n", encoding="utf-8")
    out = approvals(tmp_path, "--approval-check", None, "", "Run: deploy to prod.", "--record", "rec.md")
    assert out.returncode == 1 and "(deploy)" in out.stdout, out.stdout + out.stderr


def test_a_later_answer_that_says_no_is_not_an_approval(tmp_path: Path):
    row = "| X1 | outward | send the mail | 1 | bad | approved: yes; approved: no wait |"
    assert approvals(tmp_path, "--approval-check", row, "X1", "Send the mail.").returncode == 1


@pytest.mark.parametrize("between", ["<!-- a comment -->", "a prose note", "  | indented | row | | |"])
def test_a_line_between_stage_rows_does_not_drop_the_rest(tmp_path: Path, between: str):
    project(tmp_path, f"| specify | done | | |\n{between}\n| plan | pending | | |")
    assert flow(tmp_path).stdout.startswith("NEXT plan ")


def test_a_later_table_after_only_a_blank_line_is_not_stage_rows(tmp_path: Path):
    project(tmp_path, "| plan | pending | | |", body="| Date | Event |\n|---|---|\n| today | x |\n")
    out = flow(tmp_path).stdout
    assert out.startswith("NEXT plan ") and "malformed row" not in out, out
