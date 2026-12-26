import subprocess
from pathlib import Path

import pytest

from orchkit import parallel


def plan(tmp_path, body):
    f = tmp_path / "plan.md"
    f.write_text(body)
    return str(f)


def task(n, *files, depends="none"):
    lines = [f"### Task {n}: t{n}", "", f"Depends: {depends}", "Pins: none", "", "**Files:**"]
    lines += [f"- Modify: `{f}`" for f in files]
    return "\n".join(lines) + "\n\n"


def run(argv, cfg=None):
    return parallel.main(["waves", *argv], {"cfg": cfg or {}})


@pytest.mark.parametrize("a,b,yes", [
    ("a/x.py", "a/x.py", True),
    ("src/pkg/", "src/pkg/x.py", True),
    ("src/pkg/x.py", "src/pkg/", True),
    ("src/*.py", "src/m.py", True),
    ("src/m.py", "src/*.py", True),
    ("src/pkg/", "src/pkgx.py", False),
    ("a.py", "b.py", False),
    ("src/pkg/", "src/*.py", True),
    ("src/*.py", "src/pkg/", True),
    ("src/pkg/", "*.py", True),
    ("src/*/", "src/pkg/x.py", True),
    ("src/a*", "src/*b", True),
    ("src/*/x.py", "src/a/*.py", True),
    ("app/[id]/page.tsx", "app/[id]/*.tsx", True),
    ("app/[id]/page.tsx", "app/[id]/layout.tsx", False),
    ("src/[ab]/", "src/a/x.py", True),
    ("src/*.py", "lib/x.py", False),
    ("src/pkg/", "lib/*.py", False),
    ("src", "src/a.py", True),
    ("./src/", "src/a.py", True),
    ("`src/`", "src/a.py", True),
    ("/src/", "src/a.py", True),
    ("src/pkg", "src/pkg/x.py", True),
    ("./a.py", "a.py", True),
    ("src/a", "src/ab", False),
    ("src/../lib/", "docs/a.md", True),  # not a plain path: counts as overlapping
    ("src and lib", "docs/a.md", True),
    ("/", "docs/a.md", True),
])
def test_paths_overlap(a, b, yes):
    assert parallel.paths_overlap(a, b) is yes


def test_post_takes_no_unreadable_path_as_cover_for_a_file(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key, value in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                       ("GIT_COMMITTER_NAME", "T"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(key, value)
    git = lambda *a: subprocess.run(["git", *a], check=True, capture_output=True, text=True).stdout.strip()
    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "base")
    base = git("rev-parse", "HEAD")
    (tmp_path / "my notes.md").write_text("x")
    git("add", "my notes.md")
    git("commit", "-q", "-m", "t")
    p = plan(tmp_path, task(1, "../elsewhere"))
    assert run([p, "--post", f"{base}..HEAD", "--map", f"T1={git('rev-parse', 'HEAD')}"]) == 1
    assert "touches my notes.md, outside its declared paths" in capsys.readouterr().out


def test_computed_waves_split_a_directory_and_a_file_inside_it(tmp_path, capsys):
    p = plan(tmp_path, task(4, "src/pkg/") + task(5, "src/pkg/x.py"))
    assert run([p]) == 0
    out = capsys.readouterr().out
    assert "wave 1: Task 4" in out and "wave 2: Task 5" in out


def test_declared_wave_reports_glob_overlap_exit_1(tmp_path, capsys):
    p = plan(tmp_path, "## Wave 1\n\n" + task("A", "src/*.py") + task("B", "src/m.py"))
    assert run([p]) == 1
    out = capsys.readouterr().out
    assert "OVERLAP wave 1: Task A and Task B both touch src/*.py and src/m.py" in out


def test_hot_file_task_runs_alone_in_computed_waves(tmp_path, capsys):
    p = plan(tmp_path, task(1, "a.py") + task(2, "package.json") + task(3, "b.py"))
    assert run([p], {"waves": {"hot": ["package.json"]}}) == 0
    out = capsys.readouterr().out
    assert out == "wave 1: Task 1, Task 3\nwave 2: Task 2\n"


def test_hot_file_in_a_shared_declared_wave_exits_1(tmp_path, capsys):
    p = plan(tmp_path, "## Wave 1\n\n" + task(1, "a.py") + task(2, "package.json"))
    assert run([p], {"waves": {"hot": ["package.json"]}}) == 1
    assert "HOT wave 1: Task 2 touches hot file package.json" in capsys.readouterr().out


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


def commit(repo, files):
    for f in files:
        (repo / f).parent.mkdir(parents=True, exist_ok=True)
        (repo / f).write_text(f + "\n")
    git(repo, "add", *files)
    git(repo, "commit", "-m", "c")
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    r = tmp_path / "repo"
    r.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    git(r, "init", "-q")
    base = commit(r, ["base.txt"])
    monkeypatch.chdir(r)
    return r, base


def post_plan(tmp_path):
    return plan(tmp_path, task(1, "src/a.py") + task(2, "lib/"))


def test_post_passes_when_each_commit_touches_only_its_task_files(tmp_path, repo, capsys):
    r, base = repo
    s1, s2 = commit(r, ["src/a.py"]), commit(r, ["lib/b.py"])
    assert run([post_plan(tmp_path), "--post", f"{base}..HEAD", "--map", f"T1={s1}", "--map", f"T2={s2}"]) == 0
    assert "POST OK" in capsys.readouterr().out


def test_post_reports_a_file_outside_the_declared_paths(tmp_path, repo, capsys):
    r, base = repo
    s1 = commit(r, ["src/a.py", "other.py"])
    assert run([post_plan(tmp_path), "--post", f"{base}..HEAD", "--map", f"T1={s1}"]) == 1
    assert f"POST Task 1: {s1[:7]} touches other.py, outside its declared paths" in capsys.readouterr().out


def test_post_reports_two_tasks_whose_diffs_overlap(tmp_path, repo, capsys):
    r, base = repo
    p = plan(tmp_path, task(1, "src/*.py") + task(2, "src/a.py"))
    s1 = commit(r, ["src/a.py"])
    (r / "src/a.py").write_text("changed\n")
    git(r, "commit", "-qam", "again")
    s2 = git(r, "rev-parse", "HEAD")
    assert run([p, "--post", f"{base}..HEAD", "--map", f"T1={s1}", "--map", f"T2={s2}"]) == 1
    assert "POST: Task 1 and Task 2 diffs overlap on src/a.py" in capsys.readouterr().out


def test_post_reports_a_commit_not_in_range(tmp_path, repo, capsys):
    r, base = repo
    commit(r, ["src/a.py"])
    assert run([post_plan(tmp_path), "--post", "HEAD..HEAD", "--map", f"T1={base}"]) == 1
    assert "not in range" in capsys.readouterr().out


def test_post_exempts_superpowers_and_scratch_paths(tmp_path, repo, capsys):
    r, base = repo
    s1 = commit(r, ["src/a.py", ".superpowers/sdd/x/report.md", ".scratch/t/n.txt"])
    assert run([post_plan(tmp_path), "--post", f"{base}..HEAD", "--map", f"T1={s1}"]) == 0


def test_post_bad_range_is_broken_2(tmp_path, repo, capsys):
    r, base = repo
    assert run([post_plan(tmp_path), "--post", "nope..HEAD", "--map", f"T1={base}"]) == 2
    assert "BROKEN" in capsys.readouterr().err


def test_post_map_without_post_is_usage_64(tmp_path):
    assert run([post_plan(tmp_path), "--map", "T1=abc"]) == 64


def test_a_later_non_hot_task_does_not_join_the_hot_tasks_wave(tmp_path, capsys):
    p = plan(tmp_path, task(1, "a.py") + task(2, "package.json") + task(3, "b.py", depends="1"))
    assert run([p], {"waves": {"hot": ["package.json"]}}) == 0
    assert "wave 2: Task 2\n" in capsys.readouterr().out


def test_post_without_map_is_usage_64(tmp_path, repo):
    assert run([post_plan(tmp_path), "--post", "HEAD..HEAD"]) == 64


def test_post_option_like_range_is_usage_64_and_writes_nothing(tmp_path, repo):
    assert run([post_plan(tmp_path), "--post=--output=inj.txt", "--map", "T1=abc"]) == 64
    assert not Path("inj.txt").exists()


def test_post_git_error_names_the_command(tmp_path, repo, capsys):
    r, base = repo
    assert run([post_plan(tmp_path), "--post", "nope..HEAD", "--map", f"T1={base}"]) == 2
    err = capsys.readouterr().err
    assert "git rev-list" in err and "nope" in err


def test_post_accepts_a_non_ascii_file_name(tmp_path, repo):
    r, base = repo
    p = plan(tmp_path, task(1, "src/caf\u00e9.py"))
    s1 = commit(r, ["src/caf\u00e9.py"])
    assert run([p, "--post", f"{base}..HEAD", "--map", f"T1={s1}"]) == 0


def test_post_refuses_a_mapped_merge_commit(tmp_path, repo, capsys):
    r, base = repo
    main = git(r, "rev-parse", "--abbrev-ref", "HEAD")
    git(r, "checkout", "-q", "-b", "side")
    commit(r, ["other.py"])
    git(r, "checkout", "-q", main)
    commit(r, ["src/a.py"])
    git(r, "merge", "--no-ff", "-q", "-m", "merge side", "side")
    merge = git(r, "rev-parse", "HEAD")
    assert run([post_plan(tmp_path), "--post", f"{base}..HEAD", "--map", f"T1={merge}"]) == 1
    assert f"POST Task 1: {merge[:7]} is a merge; map the task's own commits" in capsys.readouterr().out


def test_post_notes_commits_in_range_that_are_not_mapped(tmp_path, repo, capsys):
    r, base = repo
    s1 = commit(r, ["src/a.py"])
    commit(r, ["stray.py"])
    commit(r, ["stray2.py"])
    assert run([post_plan(tmp_path), "--post", f"{base}..HEAD", "--map", f"T1={s1}"]) == 0
    assert f"NOTE: 2 commit(s) in {base}..HEAD not in --map" in capsys.readouterr().out


def test_post_has_no_note_when_every_commit_is_mapped(tmp_path, repo, capsys):
    r, base = repo
    s1 = commit(r, ["src/a.py"])
    assert run([post_plan(tmp_path), "--post", f"{base}..HEAD", "--map", f"T1={s1}"]) == 0
    assert "NOTE:" not in capsys.readouterr().out


def test_post_without_a_range_is_usage(tmp_path, repo, capsys):
    r, base = repo
    s1 = commit(r, ["src/a.py"])
    assert run([post_plan(tmp_path), "--post", "HEAD", "--map", f"T1={s1}"]) == 64
