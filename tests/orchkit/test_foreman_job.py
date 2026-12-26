"""The foreman's plan job: what one session is told, and the worktree it works in."""
import re
import subprocess
from pathlib import Path

import pytest

from orchkit import foreman_job, progress_index as pi, roots
from orchkit.foreman_projects import Project

PLAN = "docs/superpowers/plans/2026-12-20-alpha.md"
OTHER = "docs/superpowers/plans/2026-12-20-beta.md"
EVIL = 'a "quoted" \'title\' $(touch pwned) `id`\nsecond line; rm -rf x'


def git(cwd, *args):
    cmd = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false", *args]
    done = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, f"git {args}: {done.stderr}"
    return done.stdout.strip()


def commit(repo, rel, text):
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text(text, encoding="utf-8")
    git(repo, "add", rel)
    git(repo, "commit", "-m", rel)


@pytest.fixture
def repos(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("ORCHKIT_CONFIG", raising=False)
    seed, origin, work = tmp_path / "seed", tmp_path / "origin.git", tmp_path / "My Proj"
    seed.mkdir()
    git(seed, "init", "-b", "main")
    commit(seed, PLAN, "# alpha\n")
    git(tmp_path, "clone", "--bare", str(seed), str(origin))
    git(tmp_path, "clone", str(origin), str(work))
    git(seed, "remote", "add", "origin", str(origin))
    return seed, work


def row(ident="R1", path=PLAN, title="Alpha"):
    return pi.Row(ident, title, path, [], [], pi.State("open"), "", "", 1)


def test_prepare_makes_the_worktree_from_the_fetched_branch(repos):
    seed, work = repos
    commit(seed, "later.txt", "pushed after the clone\n")
    git(seed, "push", "origin", "main")
    name, cwd, workspace, brief = foreman_job.prepare(Project(work), [row()])
    assert name == "my-proj-R1"
    assert cwd == work / ".claude" / "worktrees" / "plan-R1"
    assert git(cwd, "branch", "--show-current") == "plan/R1-alpha"
    assert (cwd / "later.txt").is_file()
    assert workspace == cwd / ".superpowers" / "sdd" / "2026-12-20-alpha"
    assert brief == workspace / "brief.md"
    state = (workspace / "STATE.md").read_text()
    assert f"# STATE {PLAN}" in state and "Status: building" in state
    assert git(cwd, "status", "--porcelain") == ""


def test_brief_names_only_its_own_plan_files(repos):
    _seed, work = repos
    text = foreman_job.prepare(Project(work), [row()])[3].read_text()
    assert PLAN in text and "beta" not in text
    assert "{" not in text
    for said in ("orchkit progress doing R1", "resolve-route", "orchkit progress show", "orchkit merge-lock",
                 "orchkit progress land", "orchkit progress wait", "validated.md", "docs/handoffs/",
                 "paid extra usage", "Deleting data"):
        assert said in text, said


def test_the_brief_names_the_report_template_and_its_check(repos):
    """A `Status:` report counts as finished only when validate-report accepts it."""
    _seed, work = repos
    text = foreman_job.prepare(Project(work), [row()])[3].read_text()
    named = [Path(found) for found in re.findall(r"`(?:python3 -I )?(/[^` ]+)[ `]", text)]
    assert {"report-orchestrate.md", "validate-report"} <= {p.name for p in named if p.is_file()}


def test_shared_brief_lists_each_of_its_plans(repos):
    _seed, work = repos
    text = foreman_job.prepare(Project(work), [row(), row("R2", OTHER)])[3].read_text()
    assert PLAN in text and OTHER in text
    assert "orchkit progress doing R2" in text


def test_a_hostile_title_reaches_no_branch_command_or_brief(repos, monkeypatch):
    _seed, work = repos
    seen, real = [], subprocess.run

    def spy(args, *a, **kw):
        assert not kw.get("shell")
        seen.append([str(x) for x in args])
        return real(args, *a, **kw)

    monkeypatch.setattr(subprocess, "run", spy)
    _name, cwd, _ws, brief = foreman_job.prepare(Project(work), [row(title=EVIL)])
    assert git(cwd, "branch", "--show-current") == "plan/R1-alpha"
    assert not [a for cmd in seen for a in cmd if "pwned" in a or "quoted" in a]
    assert "pwned" not in brief.read_text()


def test_second_prepare_reuses_the_worktree(repos):
    _seed, work = repos
    first = foreman_job.prepare(Project(work), [row()])
    (first[2] / "STATE.md").write_text("kept\n")
    listed = git(work, "worktree", "list", "--porcelain")
    assert foreman_job.prepare(Project(work), [row(title="Retitled")]) == first
    assert git(work, "worktree", "list", "--porcelain") == listed
    assert (first[2] / "STATE.md").read_text() == "kept\n"


def test_a_removed_worktree_keeps_the_branch_and_its_commits(repos):
    _seed, work = repos
    cwd = foreman_job.prepare(Project(work), [row()])[1]
    commit(cwd, "done.txt", "work so far\n")
    git(work, "worktree", "remove", "--force", str(cwd))
    assert (foreman_job.prepare(Project(work), [row()])[1] / "done.txt").is_file()


@pytest.mark.parametrize("bad", [row("R1; id"), row(path="../out.md"), row(path="docs/a b\n.md"), row(path="-x.md")])
def test_a_bad_row_is_refused_before_any_worktree(repos, bad):
    _seed, work = repos
    with pytest.raises(foreman_job.JobError):
        foreman_job.prepare(Project(work), [bad])
    assert not (work / ".claude").exists()


def test_a_failed_fetch_makes_nothing(repos):
    _seed, work = repos
    git(work, "remote", "set-url", "origin", str(work / "gone"))
    with pytest.raises(foreman_job.JobError, match="fetch"):
        foreman_job.prepare(Project(work), [row()])
    assert not (work / ".claude").exists()


def test_the_brief_lands_with_the_projects_own_steps(repos):
    _seed, work = repos
    text = foreman_job.prepare(Project(work), [row()])[3].read_text()
    assert "orchkit post-merge --branch plan/R1-alpha --apply" in text and "--resume" in text
    assert "repository's own way, when it has one" not in text
    assert "`orchkit progress check` must exit 0." in text


def test_the_landing_batch_runs_the_same_steps_and_leaves_out_a_failed_check():
    text = (roots.package_root() / "templates" / "land-batch.md").read_text(encoding="utf-8")
    assert "orchkit post-merge --branch {BRANCH} --apply" in text and "--resume" in text
    assert "repository's own way, when it has one" not in text
    [line] = [ln for ln in text.splitlines() if "orchkit progress check" in ln]
    assert "super ready <plan ID> --failed" in line


def test_the_ready_brief_names_what_is_missing_and_the_one_verb_that_writes_it(repos):
    _seed, work = repos
    cwd, workspace, brief = foreman_job.prepare_ready(Project(work), "my-proj-ready", 2,
                                                      [(row(), "Touches"), (row("R2", OTHER), "Check line for R2.1")])
    assert cwd == work / ".claude" / "worktrees" / "ready-2" and brief == workspace / "brief.md"
    assert git(cwd, "branch", "--show-current") == "ready/2" and git(cwd, "status", "--porcelain") == ""
    text = brief.read_text()
    assert "{" not in text
    for said in (f"- R1: {PLAN} (missing: Touches)", f"- R2: {OTHER} (missing: Check line for R2.1)",
                 "orchkit progress fill <plan ID> --touches", "--sections", "--push", "`Check:`", "look:",
                 "orchkit progress wait", "Change no code", "git push origin HEAD:main", "validated.md",
                 "report-orchestrate.md", "validate-report", "paid extra usage"):
        assert said in text, said
