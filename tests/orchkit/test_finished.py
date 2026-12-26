import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from orchkit import finished

LAUNCHER = Path(__file__).resolve().parents[2] / "plugins" / "supespec" / "bin" / "orchkit"
OLD = 1_700_000_000
SINCE = OLD + 1000
NEW = OLD + 2000


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                   cwd=cwd, check=True, capture_output=True)


def run(*args, capsys=None):
    return finished.main(["finished", *map(str, args)], {})


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    main = tmp_path / "main"
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    (main / "a.txt").write_text("1")
    git(main, "add", "a.txt")
    git(main, "commit", "-q", "-m", "base")
    return main


@pytest.fixture
def tree(repo, tmp_path):
    """A linked worktree with one commit beyond main."""
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", str(wt), "-b", "work")
    (wt / "b.txt").write_text("2")
    git(wt, "add", "b.txt")
    git(wt, "commit", "-q", "-m", "work")
    return wt


# implementer

def test_an_implementer_with_a_commit_and_a_clean_tree_is_finished(tree, capsys):
    assert run("implementer", tree, "--base", "main") == 0
    assert "implementer finished" in capsys.readouterr().out


def test_an_implementer_with_no_commit_beyond_the_base_is_not_finished(repo, tmp_path):
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", str(wt), "-b", "work")
    assert run("implementer", wt, "--base", "main") == 1


def test_an_empty_dir_inside_a_repo_with_commits_is_not_finished(tree):
    empty = tree / "empty"
    empty.mkdir()
    assert run("implementer", empty, "--base", "main") == 1


def test_a_sub_directory_of_a_finished_worktree_is_not_finished(tree):
    (tree / "pkg").mkdir()
    (tree / "pkg" / "c.txt").write_text("3")
    git(tree, "add", "pkg")
    git(tree, "commit", "-q", "-m", "more")
    assert run("implementer", tree / "pkg", "--base", "main") == 1
    assert run("implementer", tree, "--base", "main") == 0


def test_a_plain_directory_that_is_no_repository_is_not_finished(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert run("implementer", plain, "--base", "main") == 1
    assert run("implementer", tmp_path / "missing", "--base", "main") == 1


@pytest.mark.parametrize("path", ["", "   "])
def test_an_empty_path_is_a_usage_error_for_every_role(path, tree):
    for role in finished.ROLES:
        assert run(role, path, "--base", "main") == 64


def test_the_cwd_repo_is_not_used_for_an_empty_path(tree, monkeypatch):
    monkeypatch.chdir(tree)
    assert run("implementer", "", "--base", "main") == 64


@pytest.mark.parametrize("change", ["modify", "untracked", "staged", "delete", "rename"])
def test_an_implementer_with_uncommitted_work_is_not_finished(tree, change):
    if change == "modify":
        (tree / "b.txt").write_text("changed")
    elif change == "untracked":
        (tree / "new.txt").write_text("x")
    elif change == "staged":
        (tree / "b.txt").write_text("changed")
        git(tree, "add", "b.txt")
    elif change == "delete":
        (tree / "b.txt").unlink()
    else:
        git(tree, "mv", "b.txt", "c.txt")
    assert run("implementer", tree, "--base", "main") == 1


def test_only_pycache_paths_are_ignored_in_the_status(tree):
    (tree / "pkg" / "__pycache__").mkdir(parents=True)
    (tree / "pkg" / "__pycache__" / "m.cpython-312.pyc").write_bytes(b"x")
    (tree / "__pycache__").mkdir()
    (tree / "__pycache__" / "n.pyc").write_bytes(b"x")
    assert run("implementer", tree, "--base", "main") == 0
    (tree / "pkg" / "real.py").write_text("x = 1\n")
    assert run("implementer", tree, "--base", "main") == 1


def test_a_path_that_only_contains_the_text_pycache_is_not_ignored(tree):
    (tree / "my__pycache__x.py").write_text("x")
    assert run("implementer", tree, "--base", "main") == 1


@pytest.mark.parametrize("args", [[], ["--base", ""], ["--base", "-x"], ["--base", "--all"]])
def test_an_implementer_needs_a_base_that_is_not_an_option(tree, args):
    assert run("implementer", tree, *args) == 64


def test_an_unknown_base_is_not_finished(tree):
    assert run("implementer", tree, "--base", "no-such-ref") == 1


def test_git_environment_variables_do_not_redirect_the_check(tree, repo, monkeypatch):
    monkeypatch.setenv("GIT_DIR", str(repo / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(repo))
    assert run("implementer", tree, "--base", "main") == 0


# reviewer

@pytest.mark.parametrize("line", [
    "Verdict: approve", "verdict: approve with comments", "VERDICT = block", "Verdict - ok",
    "**Verdict**: approve", "## Verdict: approve", "Verdict__: ship", "- verdict:   fine",
])
def test_a_reviewer_file_with_a_verdict_line_is_finished(tmp_path, line):
    f = tmp_path / "review.md"
    f.write_text(f"# Review\n\nbody text\n{line}\n")
    assert run("reviewer", f) == 0


@pytest.mark.parametrize("text", [
    "", "no decision here\n", "Verdict:\n", "Verdict:\n\nthe next paragraph\n", "the verdict: approve\n",
    "Verdicts: approve\n", "I will give a verdict later\n", "Verdict approve\n",
])
def test_a_reviewer_file_without_a_verdict_line_is_not_finished(tmp_path, text):
    f = tmp_path / "review.md"
    f.write_text(text)
    assert run("reviewer", f) == 1


def test_a_stale_reviewer_file_is_not_finished_with_since(tmp_path):
    f = tmp_path / "review.md"
    f.write_text("Verdict: approve\n")
    os.utime(f, (OLD, OLD))
    assert run("reviewer", f) == 0
    assert run("reviewer", f, "--since", iso(SINCE)) == 1
    os.utime(f, (NEW, NEW))
    assert run("reviewer", f, "--since", iso(SINCE)) == 0
    os.utime(f, (SINCE, SINCE))
    assert run("reviewer", f, "--since", iso(SINCE)) == 0


def test_a_reviewer_path_that_is_a_directory_or_missing_is_not_finished(tmp_path):
    assert run("reviewer", tmp_path) == 1
    assert run("reviewer", tmp_path / "missing.md") == 1


# researcher

def test_a_researcher_file_must_exist_be_non_empty_and_fresh(tmp_path):
    f = tmp_path / "research.md"
    assert run("researcher", f) == 1
    f.write_text("")
    assert run("researcher", f) == 1
    f.write_text(" \n\n")
    assert run("researcher", f) == 1
    f.write_text("findings\n")
    os.utime(f, (OLD, OLD))
    assert run("researcher", f) == 0
    assert run("researcher", f, "--since", iso(SINCE)) == 1
    os.utime(f, (NEW, NEW))
    assert run("researcher", f, "--since", iso(SINCE)) == 0
    assert run("researcher", tmp_path) == 1


# orchestrator

@pytest.mark.parametrize("line", [
    "MERGED abc1234", "MERGE READY", "HANDOFF READY", "BLOCKED", "BLOCKED: waiting for a key",
    "WAITING ON review", "MERGED\n", "  MERGED abc  ",
])
def test_an_orchestrator_report_with_a_status_line_first_is_finished(tmp_path, line):
    (tmp_path / "orch-done.md").write_text(f"{line}\ndetails\n")
    assert run("orchestrator", tmp_path) == 0


@pytest.mark.parametrize("text", [
    "", "\n", "details first\nMERGED abc\n", "merged abc\n", "MERGEDX abc\n", "WAITING review\n",
    "# MERGED abc\n", "DONE\n",
])
def test_an_orchestrator_report_without_a_status_line_first_is_not_finished(tmp_path, text):
    (tmp_path / "orch-done.md").write_text(text)
    assert run("orchestrator", tmp_path) == 1


def test_an_orchestrator_without_a_report_is_not_finished(tmp_path):
    assert run("orchestrator", tmp_path) == 1
    assert run("orchestrator", tmp_path / "missing") == 1


def test_a_stale_orchestrator_report_is_not_finished_with_since(tmp_path):
    report = tmp_path / "orch-done.md"
    report.write_text("MERGED abc\n")
    os.utime(report, (OLD, OLD))
    assert run("orchestrator", tmp_path) == 0
    assert run("orchestrator", tmp_path, "--since", iso(SINCE)) == 1
    os.utime(report, (NEW, NEW))
    assert run("orchestrator", tmp_path, "--since", iso(SINCE)) == 0


def test_a_report_that_is_a_fifo_does_not_hang_the_check(tmp_path):
    os.mkfifo(tmp_path / "orch-done.md")
    assert run("orchestrator", tmp_path) == 1


# usage and the command line

def test_a_since_without_a_zone_is_read_as_utc(tmp_path):
    f = tmp_path / "r.md"
    f.write_text("findings\n")
    os.utime(f, (NEW, NEW))
    naive = datetime.fromtimestamp(SINCE, timezone.utc).replace(tzinfo=None).isoformat()
    assert run("researcher", f, "--since", naive) == 0
    os.utime(f, (OLD, OLD))
    assert run("researcher", f, "--since", naive) == 1


@pytest.mark.parametrize("args", [
    [], ["frobnicate"], ["finished"], ["finished", "reviewer"], ["finished", "janitor", "x"],
    ["finished", "researcher", "x", "--since", "yesterday"], ["finished", "researcher", "x", "--since"],
    ["finished", "researcher", "a", "b"],
])
def test_a_wrong_role_or_bad_arguments_are_a_usage_error(args):
    assert finished.main(args, {}) == 64


@pytest.mark.launcher_python
def test_the_launcher_returns_the_exit_codes(tmp_path):
    f = tmp_path / "r.md"
    f.write_text("findings\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCHKIT_")}

    def code(*args):
        return subprocess.run([str(LAUNCHER), "agent", "finished", *args], capture_output=True, env=env,
                              cwd=tmp_path).returncode

    assert code("researcher", str(f)) == 0
    assert code("researcher", str(tmp_path / "missing")) == 1
    assert code("janitor", str(f)) == 64
    assert code("researcher", "") == 64


# status vocabulary: supespec's validate-report decides a `Status:` report

def _orchestrate_report(status="DONE", state=None):
    state_line = f"State: {state}\n" if state else ""
    return f"""Status: {status}
Kind: orchestrate
{state_line}Objective: build the plan

## Children
| Child | Route | Report | Exit |
|---|---|---|---|
| T1 executor | supespec:executor-sonnet model=sonnet effort=medium | `r/t1-done.md` | 0 |

## Rulings I made
None.

## Evidence
```
$ git status --short
(no output)
$ git log --oneline -3
abc1234 base
```
```
$ python3 -I plugins/supespec/scripts/doctor audit-dispatch t
ok
```
```
$ git status --short
(no output)
$ git log --oneline -3
abc1234 base
```

Report: r/orch-done.md
"""


def _write_report(tmp_path, text):
    (tmp_path / "r").mkdir()
    report = tmp_path / "r" / "orch-done.md"
    report.write_text(text)
    return report


def test_finished_uses_validate_report_exit_code(tmp_path, monkeypatch, capsys):
    stub = tmp_path / "stub"
    (tmp_path / "orch-done.md").write_text("Status: DONE\nanything\n")
    for code, expected in ((0, 0), (1, 1), (2, 1)):
        stub.write_text(f"import sys\nsys.exit({code})\n")
        monkeypatch.setattr(finished, "validate_report_path", lambda stub=stub: stub)
        assert run("orchestrator", tmp_path) == expected
    out = capsys.readouterr().out
    assert "not finished" in out


def test_the_validate_report_script_is_resolved_from_the_package_root():
    path = finished.validate_report_path()
    assert path == finished.roots.package_root().parent / "scripts" / "validate-report"
    assert path.is_file()


def test_a_report_that_fails_validate_report_is_not_finished(tmp_path, capsys):
    (tmp_path / "orch-done.md").write_text("Status: DONE\nnot a report\n")
    assert run("orchestrator", tmp_path) == 1
    assert "validate-report" in capsys.readouterr().out


def test_handoff_report_is_finished_without_review(tmp_path, capsys):
    report = _write_report(tmp_path, _orchestrate_report("DONE_WITH_CONCERNS", "handoff"))
    assert run("orchestrator", report) == 0
    out = capsys.readouterr().out
    assert "handoff" in out and "relaunch" in out and "no review" in out


def test_a_plain_done_report_is_finished_with_no_handoff_note(tmp_path, capsys):
    report = _write_report(tmp_path, _orchestrate_report("DONE"))
    assert run("orchestrator", report) == 0
    assert "relaunch" not in capsys.readouterr().out


def test_handoff_state_with_done_is_not_finished(tmp_path):
    report = _write_report(tmp_path, _orchestrate_report("DONE", "handoff"))
    assert run("orchestrator", report) == 1


def test_old_first_line_still_accepted_for_one_release(tmp_path, capsys):
    (tmp_path / "orch-done.md").write_text("HANDOFF READY\ndetails\n")
    assert run("orchestrator", tmp_path) == 0
    assert "deprecated" in capsys.readouterr().out


def test_a_run_whose_brief_said_report_md_still_finishes_for_one_release(tmp_path, capsys):
    (tmp_path / "REPORT.md").write_text("MERGE READY\ndetails\n")
    assert run("orchestrator", tmp_path) == 0
    out = capsys.readouterr().out
    assert "REPORT.md" in out and "deprecated" in out


def test_orch_done_md_wins_over_an_old_report_md(tmp_path, capsys):
    (tmp_path / "REPORT.md").write_text("MERGE READY\n")
    (tmp_path / "orch-done.md").write_text("garbage first line\n")
    assert run("orchestrator", tmp_path) == 1
    assert "orch-done.md" in capsys.readouterr().out


def test_a_stale_old_report_md_is_not_finished_with_since(tmp_path):
    report = tmp_path / "REPORT.md"
    report.write_text("MERGED abc\n")
    os.utime(report, (OLD, OLD))
    assert run("orchestrator", tmp_path, "--since", iso(SINCE)) == 1


def test_no_report_at_either_name_names_the_current_one(tmp_path, capsys):
    assert run("orchestrator", tmp_path) == 1
    assert "orch-done.md" in capsys.readouterr().out


def test_the_supervised_report_name_passes_validate_report_and_finishes_the_run(tmp_path, capsys):
    # A generated orchestrator report at the name the supervisor reads (<workspace>/<REPORT_NAME>),
    # ending `Report: <that name>` as the brief says. validate-report must accept it as is, and
    # the directory form of the finish check must find it.
    from orchkit import supervisor_status

    name = supervisor_status.REPORT_NAME
    assert name == finished.REPORT_NAME
    report = tmp_path / name
    report.write_text(_orchestrate_report("DONE").replace("Report: r/orch-done.md", f"Report: {name}"))
    done = subprocess.run(["python3", "-I", str(finished.validate_report_path()), str(report)],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
    assert run("orchestrator", tmp_path) == 0
    assert "orchestrator finished" in capsys.readouterr().out
    (tmp_path / supervisor_status.VALIDATED_NAME).write_text("Command: make check\nOutput: ok\n")
    assert supervisor_status._finished({"workspace": str(tmp_path), "started_at": 0}) [0] is True


def test_the_report_name_is_not_one_validate_report_refuses():
    assert not finished.re.match(r"^(report|summary|findings|analysis)", finished.REPORT_NAME, finished.re.IGNORECASE)
