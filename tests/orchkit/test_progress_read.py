"""`orchkit progress next` and `show`: which row and task come next, where they are read from, and what is printed."""
import json
import os
import subprocess
from pathlib import Path

import pytest

from orchkit import cli, paths, progress_claims, progress_index, progress_read

PLANS = "docs/superpowers/plans"
LEGACY = Path(__file__).parent / "fixtures" / "progress-legacy.md"


def git(cwd, *args):
    cmd = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false", *args]
    done = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, f"git {args}: {done.stderr}"
    return done.stdout.strip()


def index(*rows):
    """rows: (id, needs, state)"""
    lines = [f"| {i} | [Plan {i}]({PLANS}/{i}.md) | {needs} | src/ | {state} | | |" for i, needs, state in rows]
    return "\n".join(["# Progress", "", "## Sequence to 100%", "", "| ID | Plan | Needs | Touches | State | Tasks | Proof |",
                      "|---|---|---|---|---|---|---|", *lines, ""])


def plan(ident, *tasks):
    """tasks: (needs, state); the writing-plans shape, where the tasks follow Global Constraints with no H2 between."""
    rows = [f"| {ident}.{n} | task{n} | check{n} | {needs} | {state} | |" for n, (needs, state) in enumerate(tasks, 1)]
    sections = [f"### Task {n}: name{n}\n\nsteps of task {n}\n" for n in range(1, len(tasks) + 1)]
    return "\n".join([
        "---", "type: plan", "date: 2026-12-20", f"item: {ident}", "status: open", "---", f"# Plan {ident}", "",
        "## Requirement", "", f'> "{ident} works." (user, 2026-12-20)', "", "## Tasks", "",
        "| ID | Task | Done when | Needs | State | Proof |", "|---|---|---|---|---|---|", *rows, "",
        "## Global Constraints", "", f"only {ident} rules", "", "---", "", *sections])


def write(repo, rel, text):
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")


def commit(repo, files):
    for rel, text in files.items():
        write(repo, rel, text)
        git(repo, "add", rel)
    git(repo, "commit", "-m", "state")


def make_repo(path, files):
    path.mkdir()
    git(path, "init", "-b", "main")
    commit(path, files)
    return path


def run(capsys, *args):
    capsys.readouterr()
    code = cli.main(["progress", *args])
    out, err = capsys.readouterr()
    return code, out, err


def basic(tmp_path, monkeypatch, rows, files=None):
    repo = make_repo(tmp_path / "proj", {"progress.md": index(*rows), **(files or {})})
    monkeypatch.chdir(repo)
    return repo


def test_next_plan_skips_waiting_and_unmet_needs(tmp_path, monkeypatch, capsys):
    basic(tmp_path, monkeypatch, [("R1", "-", "waiting you"), ("R2", "R1", "open"), ("R3", "-", "open")])
    code, out, _ = run(capsys, "next", "--plan")
    assert code == 0
    assert "R3" in out and "R1" not in out and "R2" not in out


def test_need_listed_only_in_done_page_counts(tmp_path, monkeypatch, capsys):
    done = "| ID | Plan | Date | Merge | Live check |\n|---|---|---|---|---|\n| R1 | [x](a.md) | 2026-12-01 | abc | ok |\n"
    basic(tmp_path, monkeypatch, [("R2", "R1", "open")], {"docs/progress-done.md": done})
    code, out, _ = run(capsys, "next", "--plan")
    assert code == 0 and "R2" in out


def test_need_done_in_the_index_counts(tmp_path, monkeypatch, capsys):
    basic(tmp_path, monkeypatch, [("R1", "-", "done 2026-12-01"), ("R2", "R1", "open")])
    code, out, _ = run(capsys, "next", "--plan")
    assert code == 0 and "R2" in out


def test_json_limit_and_counts(tmp_path, monkeypatch, capsys):
    rows = [(f"R{n}", "-", "open") for n in range(1, 6)]
    basic(tmp_path, monkeypatch, rows, {f"{PLANS}/R1.md": plan("R1", ("-", "done 2026-12-01"), ("-", "open"))})
    code, out, _ = run(capsys, "next", "--plan", "--json")
    assert code == 0
    got = json.loads(out)
    assert [r["id"] for r in got] == ["R1", "R2", "R3"]
    assert got[0] == {"id": "R1", "title": "Plan R1", "path": f"{PLANS}/R1.md", "needs": [], "touches": ["src/"],
                      "state": "open", "tasks_done": 1, "tasks_total": 2, "not_ready": "Check line for R1.2"}
    assert len(json.loads(run(capsys, "next", "--plan", "--limit", "0", "--json")[1])) == 5
    assert len(json.loads(run(capsys, "next", "--plan", "--limit", "1", "--json")[1])) == 1


def test_nothing_eligible_exits_1_with_one_line(tmp_path, monkeypatch, capsys):
    basic(tmp_path, monkeypatch, [("R1", "-", "waiting you")])
    code, out, _ = run(capsys, "next", "--plan")
    assert code == 1 and out == "progress: nothing open\n"
    code, out, _ = run(capsys, "next", "--plan", "--json")
    assert code == 1 and json.loads(out) == []


def test_claimed_rows_are_skipped(tmp_path):
    rows = progress_read.pi.read_index(index(("R1", "-", "open"), ("R2", "-", "open")))
    assert [r.id for r in progress_read.eligible(rows, set(), lambda ident: ident == "R1")] == ["R2"]


def test_next_task_needs_done(tmp_path, monkeypatch, capsys):
    tasks = plan("R7", ("-", "waiting you"), ("R7.1", "open"), ("-", "open"))
    basic(tmp_path, monkeypatch, [("R7", "-", "open")], {f"{PLANS}/R7.md": tasks})
    code, out, _ = run(capsys, "next", "R7")
    assert code == 0 and "R7.3" in out and "R7.2" not in out


def test_show_task_prints_only_its_own_part(tmp_path, monkeypatch, capsys):
    tasks = plan("R7", ("-", "open"), ("-", "open"), ("-", "open"))
    basic(tmp_path, monkeypatch, [("R7", "-", "open")], {f"{PLANS}/R7.md": tasks})
    code, out, _ = run(capsys, "show", "R7.2")
    assert code == 0
    for want in ("only R7 rules", "| R7.2 |", "### Task 2: name2", "steps of task 2"):
        assert want in out
    for other in ("R7.1", "R7.3", "Task 1", "Task 3", "task 1", "task 3", "R7 works"):
        assert other not in out


def test_show_plan(tmp_path, monkeypatch, capsys):
    tasks = plan("R7", ("-", "open"), ("-", "open"))
    basic(tmp_path, monkeypatch, [("R7", "-", "open")], {f"{PLANS}/R7.md": tasks})
    code, out, _ = run(capsys, "show", "R7")
    assert code == 0
    for want in ("item: R7", '"R7 works."', "| R7.1 |", "| R7.2 |"):
        assert want in out
    assert "steps of task" not in out and "only R7 rules" not in out


def test_unknown_id_exits_1(tmp_path, monkeypatch, capsys):
    basic(tmp_path, monkeypatch, [("R7", "-", "open")], {f"{PLANS}/R7.md": plan("R7", ("-", "open"))})
    for args in (("show", "R9"), ("show", "R7.9"), ("show", "nonsense"), ("next", "R9")):
        code, out, _ = run(capsys, *args)
        assert code == 1 and "no " in out


def test_local_behind_shows_origin_rows(tmp_path, monkeypatch, capsys):
    seed = make_repo(tmp_path / "seed", {"progress.md": index(("R1", "-", "open"))})
    git(tmp_path, "clone", "--bare", str(seed), "origin.git")
    git(tmp_path, "clone", str(tmp_path / "origin.git"), "local")
    git(tmp_path, "clone", str(tmp_path / "origin.git"), "other")
    commit(tmp_path / "other", {"progress.md": index(("R2", "-", "open"))})
    commit(tmp_path / "other", {"note.txt": "x\n"})
    git(tmp_path / "other", "push", "origin", "main")
    git(tmp_path / "local", "fetch", "origin")
    monkeypatch.chdir(tmp_path / "local")
    code, out, err = run(capsys, "next", "--plan")
    assert code == 0 and "R2" in out and "R1" not in out
    assert "local main is 2 behind" in err


def test_worktree_plan_wins_and_ref_is_the_fallback(tmp_path, monkeypatch, capsys):
    repo = basic(tmp_path, monkeypatch, [("R7", "-", "open")], {f"{PLANS}/R7.md": plan("R7", ("-", "open"))})
    git(repo, "checkout", "-b", "feat")
    write(repo, f"{PLANS}/R7.md", plan("R7", ("-", "done 2026-12-02"), ("-", "open")))
    assert "R7.2" in run(capsys, "next", "R7")[1]
    (repo / PLANS / "R7.md").unlink()
    assert "R7.1" in run(capsys, "next", "R7")[1]


def test_uncommitted_page_is_read_from_the_working_file(tmp_path, monkeypatch, capsys):
    repo = make_repo(tmp_path / "proj", {"README.md": "x\n"})
    write(repo, "progress.md", index(("R1", "-", "open")))
    monkeypatch.chdir(repo)
    assert "R1" in run(capsys, "next", "--plan")[1]


def test_legacy_page_is_refused(tmp_path, monkeypatch, capsys):
    repo = make_repo(tmp_path / "proj", {"progress.md": "# Progress\n\n| Item | Done when |\n|---|---|\n| a | b |\n"})
    monkeypatch.chdir(repo)
    for args in (("next", "--plan"), ("next", "R7"), ("show", "R7")):
        code, out, _ = run(capsys, *args)
        assert code == 1 and out == "progress: this page is not split yet (orchkit progress split)\n"


def test_usage(tmp_path, monkeypatch, capsys):
    basic(tmp_path, monkeypatch, [("R1", "-", "open")])
    for args in (("next",), ("next", "--plan", "--limit", "-1"), ("next", "--plan", "--limit"), ("show",),
                 ("next", "R1", "--json")):
        assert run(capsys, *args)[0] == 64


def test_no_config_file_and_defaults(tmp_path, monkeypatch, capsys):
    repo = basic(tmp_path, monkeypatch, [("R1", "-", "open")])
    assert not Path(repo, ".supespec").exists()
    assert run(capsys, "next", "--plan")[0] == 0
    from orchkit import config
    got = config.defaults()["progress"]
    assert (got["plan_dir"], got["done_page"], got["overview"]) == (PLANS, "docs/progress-done.md", "roadmap.md")


def test_init_writes_a_split_page_with_nothing_open(tmp_path, monkeypatch, capsys):
    repo = make_repo(tmp_path / "proj", {"README.md": "x\n"})
    monkeypatch.chdir(repo)
    assert run(capsys, "init")[0] == 0
    assert progress_index.layout((repo / "progress.md").read_text(encoding="utf-8")) == "split"
    code, out, _ = run(capsys, "next", "--plan")
    assert code == 1 and "nothing open" in out


def test_legacy_fixture_still_passes_refresh_and_check(tmp_path, monkeypatch, capsys):
    repo = make_repo(tmp_path / "proj", {"progress.md": LEGACY.read_text(encoding="utf-8")})
    monkeypatch.chdir(repo)
    assert run(capsys, "refresh")[0] == 0
    code, out, err = run(capsys, "check")
    assert code == 0, out + err


def test_finishing_and_adopt_on_a_split_page_write_nothing(tmp_path, monkeypatch, capsys):
    repo = basic(tmp_path, monkeypatch, [("R1", "-", "open")])
    before = (repo / "progress.md").read_bytes()
    code, out, _ = run(capsys, "refresh", "--finishing")
    assert code == 0 and "orchkit progress land" in out
    code, out, _ = run(capsys, "adopt")
    assert code == 1 and "split" in out
    assert (repo / "progress.md").read_bytes() == before and git(repo, "status", "--porcelain") == ""


def test_refresh_on_a_split_page_recounts_on_the_integration_branch_only(tmp_path, monkeypatch, capsys):
    for key, value in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                       ("GIT_COMMITTER_NAME", "T"), ("GIT_COMMITTER_EMAIL", "t@example.com"),
                       ("XDG_STATE_HOME", str(tmp_path / "xdg")), ("HOME", str(tmp_path / "home"))):
        monkeypatch.setenv(key, value)
    repo = basic(tmp_path, monkeypatch, [("R1", "-", "open")], {f"{PLANS}/R1.md": plan("R1", ("-", "open"))})
    git(repo, "checkout", "-q", "-b", "side")
    code, out, _ = run(capsys, "refresh")
    assert code == 0 and len(out.splitlines()) == 1 and not (repo / "roadmap.md").exists()
    git(repo, "checkout", "-q", "main")
    code, out, err = run(capsys, "refresh")
    assert code == 0, out + err
    assert "| 0 of 1 |" in git(repo, "show", "main:progress.md")
    assert git(repo, "show", "main:roadmap.md").startswith("For people.")


def test_finishing_on_a_split_page_writes_the_rulings_file_and_leaves_the_page(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    repo = basic(tmp_path, monkeypatch, [("R1", "-", "open")], {f"{PLANS}/R1.md": plan("R1", ("-", "open")), ".gitignore": ".superpowers/\n"})
    work = ".superpowers/sdd/R1"
    write(repo, f"{work}/progress.md", "Ruling: keep it — small — none\nT1: deferred naming: later\n")
    assert cli.main(["state", "init", work, "--plan", f"{PLANS}/R1.md", "--ledger", f"{work}/progress.md"]) == 0
    before = (repo / "progress.md").read_bytes()
    code, out, err = run(capsys, "refresh", "--finishing")
    rel = "docs/reviews/2026-12-20-R1-rulings.md"  # the table's rulings place; the date is the plan's header
    assert code == 0, out + err
    assert f"rulings: wrote {rel} (1 deferred)" in out and "orchkit progress land" in out
    body = (repo / rel).read_text(encoding="utf-8")
    assert "keep it" in body and "T1: deferred naming: later" in body
    assert (repo / "progress.md").read_bytes() == before


@pytest.mark.parametrize("tasks", [
    [("-", "done 2026-12-01")],  # nothing left
    [("-", "waiting R2"), ("R1.1", "open")],  # the open task needs one that waits
])
def test_next_plan_skips_a_plan_with_nothing_to_start_before_the_limit(tmp_path, monkeypatch, capsys, tasks):
    basic(tmp_path, monkeypatch, [("R1", "-", "open"), ("R2", "-", "open")], {f"{PLANS}/R1.md": plan("R1", *tasks)})
    code, out, _ = run(capsys, "next", "--plan", "--limit", "1", "--json")
    assert code == 0 and [r["id"] for r in json.loads(out)] == ["R2"]


@pytest.mark.parametrize("tasks,rows,why", [
    ({"R1": (("-", "dropped 2026-12-01 no"), ("R1.1", "open"))}, [("R1", "-", "open")],
     "1 task can never start (see check)"),
    ({"R1": (("-", "waiting R9"),)}, [("R1", "-", "open")], "1 task can never start (see check)"),
    ({"R1": (("-", "open"),), "R2": (("-", "open"),)}, [("R1", "-", "open"), ("R2", "R1", "open")],
     "1 plan held by another session, 1 task waits for other work"),
])
def test_next_plan_never_says_nothing_open_while_work_is_open(tmp_path, monkeypatch, capsys, tasks, rows, why):
    files = {f"{PLANS}/{ident}.md": plan(ident, *found) for ident, found in tasks.items()}
    repo = basic(tmp_path, monkeypatch, rows, files)
    if "R2" in tasks:
        state = {"state_dir": repo / ".scratch" / "orchkit"}
        assert progress_claims.claim_for(state, repo, "R1", os.getpid(), paths.start_ticks(os.getpid()), "other")
        monkeypatch.setattr(progress_claims, "_mine", lambda _claim: False)
    code, out, err = run(capsys, "next", "--plan")
    assert code == 1 and out == f"progress: nothing to start: {why}\n", out + err


def test_next_plan_counts_a_need_on_a_plan_done_in_the_index(tmp_path, monkeypatch, capsys):
    basic(tmp_path, monkeypatch, [("R1", "-", "done 2026-12-01"), ("R2", "-", "open")],
          {f"{PLANS}/R2.md": plan("R2", ("R1", "open"))})
    assert "R2" in run(capsys, "next", "--plan")[1]


@pytest.mark.parametrize("on,offered", [("R2.1", True), ("R3", True), ("R3.4", True), ("R2.2", False),
                                        ("R9", False), ("R2", False), ("you", False)])
@pytest.mark.parametrize("state", ["open", "waiting"])
def test_a_wait_on_an_id_counts_once_that_id_is_done(tmp_path, monkeypatch, capsys, on, offered, state):
    """R2.1 is done in its plan, R3 has landed; the row of R1 is open, or says the same wait as its only task."""
    done = "| ID | Plan | Date | Merge | Live check |\n|---|---|---|---|---|\n| R3 | [x](x.md) | 2026-12-01 | a | b |\n"
    repo = basic(tmp_path, monkeypatch,
                 [("R1", "-", f"waiting {on}" if state == "waiting" else "open"), ("R2", "-", "open")],
                 {f"{PLANS}/R1.md": plan("R1", ("-", f"waiting {on}")),
                  f"{PLANS}/R2.md": plan("R2", ("-", "done 2026-12-01"), ("-", "waiting you")),
                  "docs/progress-done.md": done})
    ids = [r["id"] for r in json.loads(run(capsys, "next", "--plan", "--json")[1])]
    assert ("R1" in ids) is offered, repo
    assert run(capsys, "next", "R1")[1].startswith("R1.1") is offered
