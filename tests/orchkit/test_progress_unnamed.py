"""`orchkit progress unnamed`: open PRs, unmerged branches, open handoffs and tasks a merged commit names that are
still open. Read only; a source that cannot be read is exit 2, never clean. Invented repo; a stub gh."""
import json
import os

import pytest

from orchkit import progress_index as pi, progress_sources

from test_progress_read import PLANS, git, index, make_repo, plan, run, write

R1 = f"{PLANS}/R1.md"


def stub_gh(tmp_path, monkeypatch, opened=(), code=0):
    """A `gh` on PATH that answers `pr list` from a file."""
    folder = tmp_path / "bin"
    folder.mkdir(exist_ok=True)
    (folder / "open.json").write_text(json.dumps(list(opened)))
    script = folder / "gh"
    script.write_text(f"#!/bin/sh\n[ {code} = 0 ] || {{ echo no-auth >&2; exit {code}; }}\ncat \"{folder}/open.json\"\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    for key, value in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                       ("GIT_COMMITTER_NAME", "T"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(key, value)
    stub_gh(tmp_path, monkeypatch)


def everything(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(root).parts}


def code(repo, message):
    """A commit that changes code, returned as its short sha."""
    write(repo, f"src/{len(list(repo.glob('src/*')))}.py", "x = 1\n")
    git(repo, "add", "src")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "--short=10", "HEAD")


def branch(repo, name):
    git(repo, "checkout", "-q", "-b", name)
    code(repo, f"work of {name}")
    git(repo, "checkout", "-q", "main")


def project(tmp_path, monkeypatch, files=None):
    rows = plan("R1", ("-", "open"), ("-", "open")).replace("| task1 |", "| Ship `named-branch`, PR #12, named.md |")
    repo = make_repo(tmp_path / "proj", {"progress.md": index(("R1", "-", "open")), R1: rows, **(files or {})})
    monkeypatch.chdir(repo)
    return repo


def handoffs(repo):
    for name, status in (("lost", "open"), ("named", "open"), ("closed", "done"), ("unmarked", None)):
        front = f"---\nstatus: {status}\n---\n" if status else ""
        write(repo, f"docs/handoffs/{name}.md", f"{front}# {name}\n\n## Next\n\n- [ ] sand the edge\n")


def test_lists_only_what_no_row_names_and_writes_nothing(tmp_path, monkeypatch, capsys):
    repo = project(tmp_path, monkeypatch)
    handoffs(repo)
    write(repo, "docs/questions-lost.md", "q\n")
    for name in ("named-branch", "lost-branch"):
        branch(repo, name)
    for name in ("there-only", "named-branch", "merged-there"):
        git(repo, "update-ref", f"refs/remotes/origin/{name}",
            "main" if name == "merged-there" else "refs/heads/lost-branch")
    git(repo, "update-ref", "refs/remotes/other/elsewhere", "refs/heads/lost-branch")
    stub_gh(tmp_path, monkeypatch, opened=[{"number": 12, "title": "named", "headRefName": "x"},
                                           {"number": 13, "title": "lost work", "headRefName": "y"}])
    before = everything(repo)
    rc, out, err = run(capsys, "unnamed")
    assert rc == 1, out + err
    assert "#13 lost work" in out and "#12" not in out
    assert "branch: lost-branch" in out and "branch: there-only" in out
    for absent in ("named-branch", "merged-there", "elsewhere", "sand the edge", "questions-lost", "closed.md",
                   "unmarked.md", "named.md"):
        assert absent not in out
    assert "handoff: docs/handoffs/lost.md" in out
    assert "not checked" not in out and "unnamed: 4" in out
    assert everything(repo) == before
    state = tmp_path / "xdg"
    assert not state.exists() or not list(state.rglob("*.jsonl"))


def test_a_task_a_merged_commit_names_is_reported_and_never_ticked(tmp_path, monkeypatch, capsys):
    repo = project(tmp_path, monkeypatch)
    sha = code(repo, "R1.1: build it")
    head = git(repo, "rev-parse", "HEAD")
    before = everything(repo)
    rc, out, err = run(capsys, "unnamed")
    assert rc == 1, out + err
    assert "named by a merged commit, still open" in out and f"R1.1 (open; {sha} R1.1: build it)" in out
    assert "R1.2" not in out and "unnamed: 1" in out
    assert everything(repo) == before and git(repo, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("how", ["not merged", "other id", "progress commit", "reverted", "older than the row"])
def test_what_does_not_name_an_open_task(tmp_path, monkeypatch, capsys, how):
    if how == "older than the row":
        repo = make_repo(tmp_path / "proj", {"a.txt": "a\n"})
        monkeypatch.chdir(repo)
        code(repo, "R1.1: from an older numbering")
        for rel, text in {"progress.md": index(("R1", "-", "open")), R1: plan("R1", ("-", "open"))}.items():
            write(repo, rel, text)
            git(repo, "add", rel)
        git(repo, "commit", "-q", "-m", "docs: split the ledger")
    else:
        repo = project(tmp_path, monkeypatch)
    if how == "not merged":
        git(repo, "checkout", "-q", "-b", "side")
        code(repo, "R1.1: build it")
        git(repo, "checkout", "-q", "main")
    elif how == "other id":
        code(repo, "R1.10 and XR1.1: something else")
    elif how == "progress commit":
        code(repo, "progress: R1.1 open")
    elif how == "reverted":
        code(repo, "R1.1: build it")
        git(repo, "revert", "--no-edit", "HEAD")
    rc, out, err = run(capsys, "unnamed")
    assert "R1.1 (" not in out, out + err
    assert rc == (1 if how == "not merged" else 0), out + err


def test_a_long_source_prints_20_lines_unless_all_are_asked_for(tmp_path, monkeypatch, capsys):
    repo = project(tmp_path, monkeypatch)
    for n in range(25):
        write(repo, f"docs/handoffs/lost-{n:02}.md", "---\nstatus: open\n---\n# x\n")
    rc, out, err = run(capsys, "unnamed")
    assert rc == 1, out + err
    assert out.count("  handoff: ") == 20 and "open handoffs: 25 read, 25 no row names" in out
    assert "  and 5 more (`orchkit progress unnamed --all` lists every one)" in out and "unnamed: 25" in out
    rc, out, err = run(capsys, "unnamed", "--all")
    assert rc == 1 and out.count("  handoff: ") == 25 and " more (" not in out, out + err


def test_nothing_unnamed_is_clean(tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch)
    rc, out, err = run(capsys, "unnamed")
    assert rc == 0 and "unnamed: 0" in out, out + err


@pytest.mark.parametrize("how", ["failing gh", "no gh", "bad handoff"])
def test_a_source_that_cannot_be_read_is_broken_never_clean(tmp_path, monkeypatch, capsys, how):
    repo = project(tmp_path, monkeypatch)
    if how == "failing gh":
        stub_gh(tmp_path, monkeypatch, code=4)
    elif how == "no gh":
        (tmp_path / "only-git").mkdir()
        os.symlink(__import__("shutil").which("git"), tmp_path / "only-git" / "git")
        monkeypatch.setenv("PATH", str(tmp_path / "only-git"))
    else:
        write(repo, "docs/handoffs/bad.md", "x\n")
        (repo / "docs/handoffs/bad.md").write_bytes(b"\xff\xfe\x00")
    rc, out, err = run(capsys, "unnamed")
    assert rc == 2, out + err
    assert "not checked: " in out and "open PRs: 0 read" not in (out if "gh" in how else "")


def test_a_page_that_is_not_split_has_no_task_ids_to_check(tmp_path, monkeypatch, capsys):
    repo = make_repo(tmp_path / "proj", {"progress.md": "# P\n\n- ship `named-branch`\n"})
    monkeypatch.chdir(repo)
    branch(repo, "named-branch")
    rc, out, err = run(capsys, "unnamed")
    assert rc == 0 and "not split" in out, out + err


def test_the_removed_verbs_and_bad_arguments_are_usage(tmp_path, monkeypatch, capsys):
    project(tmp_path, monkeypatch)
    for argv in (["unnamed", "--coordination", "x"], ["tick"], ["unlisted"]):
        assert run(capsys, *argv)[0] == 64


def test_unmerged_branches_with_a_remote_says_each_name_once_and_none_when_git_cannot(tmp_path, monkeypatch):
    repo = project(tmp_path, monkeypatch)
    branch(repo, "side")
    git(repo, "update-ref", "refs/remotes/origin/side", "refs/heads/side")
    assert progress_sources.unmerged_branches(repo, "main") == ["side"]
    assert progress_sources.unmerged_branches(repo, "main", "origin") == ["side"]
    assert progress_sources.unmerged_branches(repo, "no-such-ref", "origin") is None
    assert progress_sources.unmerged_branches(repo, "no-such-ref") == []
    assert pi.layout((repo / "progress.md").read_text()) == "split"
