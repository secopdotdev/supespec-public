"""`orchkit progress sync` and its merge check, on a real repository with a bare `origin` and two dirty worktrees."""
import os

import pytest

from orchkit import cli

from test_progress_read import PLANS, basic, git, plan, run

R1 = f"{PLANS}/R1.md"
R2 = f"{PLANS}/R2.md"
DONE = "docs/progress-done.md"
PAGE = "progress.md"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """Main folder on `main`, a bare `origin`, and build worktrees `plan/R1-x` and `plan/R2-y`."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    for key, value in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                       ("GIT_COMMITTER_NAME", "T"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "me")
    monkeypatch.delenv("CLAUDE_PID", raising=False)
    files = {R1: plan("R1", ("-", "open")), R2: plan("R2", ("-", "open")), "code.py": "x = 1\n", "other.py": "y = 1\n",
             DONE: "# Finished plans\n"}
    repo = basic(tmp_path, monkeypatch, [("R1", "-", "open"), ("R2", "-", "open")], files)
    commit(repo, PAGE, (repo / PAGE).read_text() + "\nStatus: First\n")
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(tmp_path / "origin.git"))
    git(repo, "remote", "add", "origin", str(tmp_path / "origin.git"))
    git(repo, "push", "-q", "-u", "origin", "main")
    for name, branch in (("one", "plan/R1-x"), ("two", "plan/R2-y")):
        git(repo, "worktree", "add", "-q", "-b", branch, str(tmp_path / name), "main")
    return tmp_path


def write(tree, rel, text):
    (tree / rel).parent.mkdir(parents=True, exist_ok=True)
    (tree / rel).write_text(text, encoding="utf-8", newline="\n")


def commit(tree, rel, text, message="edit"):
    write(tree, rel, text)
    git(tree, "add", "--", rel)
    git(tree, "commit", "-q", "-m", message, "--", rel)


def record(lab, rel, old, new):
    """A change of a page on the record that did not come from `add` or `land`."""
    repo = lab / "proj"
    commit(repo, rel, (repo / rel).read_text().replace(old, new))


def sync(capsys, *extra):
    """A publishing run unless `extra` names another mode."""
    return run(capsys, "sync", *(extra or ("--push",)))


def show(tree, ref, rel):
    return git(tree, "show", f"{ref}:{rel}")


def head(tree, ref="HEAD"):
    return git(tree, "rev-parse", ref).strip()


def merged(tree, other):
    """Whether `git merge` alone takes `other` without a conflict; the tree is left as it was."""
    before = head(tree)
    try:
        git(tree, "merge", "--no-edit", "-q", other)
    except Exception:
        git(tree, "merge", "--abort")
        return False
    git(tree, "reset", "-q", "--keep", before)
    return True


def test_two_dirty_worktrees_get_pages_only_and_keep_their_work(lab, capsys):
    one, two = lab / "one", lab / "two"
    write(one, "code.py", "x = 2\n")
    git(one, "add", "code.py")
    write(one, "other.py", "y = 2\n")  # staged and unstaged work
    write(two, PAGE, "my own words\n")  # an uncommitted shared page
    record(lab, PAGE, "First", "Second")
    record(lab, R2, "open", "done 2026-12-01")
    status = git(one, "status", "--porcelain")
    before = head(one)
    code, out, err = sync(capsys)
    assert code == 1, out + err  # something was left
    assert show(one, "HEAD", PAGE) == show(lab / "proj", "main", PAGE)
    assert git(one, "status", "--porcelain") == status
    assert (one / "code.py").read_text() == "x = 2\n" and (one / "other.py").read_text() == "y = 2\n"
    assert git(one, "diff", "--name-only", before, "HEAD").split() == [R2, PAGE]
    assert (two / PAGE).read_text() == "my own words\n"
    assert f"left with uncommitted changes: {PAGE}" in out
    assert show(two, "HEAD", R2) != show(lab / "proj", "main", R2)  # its own plan file is never touched
    assert show(lab / "origin.git", "main", PAGE) == show(lab / "proj", "main", PAGE)
    assert sync(capsys)[0] == 1 and head(one) == head(one, "plan/R1-x")


def test_synced_and_identical_copies_merge_clean(lab, capsys):
    repo, one = lab / "proj", lab / "one"
    record(lab, PAGE, "First", "Second")
    git(lab / "two", "checkout", "-q", "main", "--", PAGE)  # the same content, committed by hand
    git(lab / "two", "commit", "-q", "-m", "same")
    code, out, err = sync(capsys)
    assert code == 0, out + err
    assert merged(repo, "plan/R1-x") and merged(repo, "plan/R2-y") and merged(one, "main")


def test_a_stale_copy_conflicts_in_plain_git_and_not_through_sync_merge(lab, capsys, monkeypatch):
    repo, one = lab / "proj", lab / "one"
    record(lab, PAGE, "First", "Second")
    assert sync(capsys)[0] == 0
    record(lab, PAGE, "Second", "Third")  # the record moves on, no sync after it
    commit(one, "code.py", "x = 3\n", "work")
    assert not merged(repo, "plan/R1-x")  # the case that stays: a merge that is not `sync --merge`
    monkeypatch.chdir(repo)
    code, out, err = sync(capsys, "--merge", "plan/R1-x")
    assert code == 0, out + err
    assert "Third" in show(repo, "HEAD", PAGE) and show(repo, "HEAD", "code.py") == "x = 3"
    assert git(repo, "status", "--porcelain", "--untracked-files=no") == ""


def test_sync_merge_of_the_record_into_a_stale_branch(lab, capsys, monkeypatch):
    one = lab / "one"
    record(lab, PAGE, "First", "Second")
    assert sync(capsys)[0] == 0
    record(lab, PAGE, "Second", "Third")
    monkeypatch.chdir(one)
    code, out, err = sync(capsys, "--merge", "main")
    assert code == 0, out + err
    assert "Third" in show(one, "HEAD", PAGE)


def test_a_reverted_line_does_not_come_back(lab, capsys, monkeypatch):
    repo = lab / "proj"
    record(lab, PAGE, "First", "Second")
    assert sync(capsys)[0] == 0
    record(lab, PAGE, "Second", "First")  # git alone would take the branch's "Second"
    commit(lab / "one", "code.py", "x = 3\n", "work")
    monkeypatch.chdir(repo)
    assert sync(capsys, "--merge", "plan/R1-x")[0] == 0
    assert "First" in show(repo, "HEAD", PAGE) and "Second" not in show(repo, "HEAD", PAGE)


def test_a_worktree_mid_merge_is_left_alone(lab, capsys):
    repo, one = lab / "proj", lab / "one"
    commit(repo, "code.py", "x = 'main'\n")
    commit(one, "code.py", "x = 'one'\n")
    with pytest.raises(Exception):
        git(one, "merge", "-q", "main")
    record(lab, PAGE, "First", "Second")
    before, status = head(one), git(one, "status", "--porcelain")
    code, out, _ = sync(capsys)
    assert code == 1 and "merge or rebase is under way" in out
    assert head(one) == before and git(one, "status", "--porcelain") == status


ADD = ("add", "--title", "Backups", "--requirement", "Back it up.", "--task", "a :: b")


def test_add_without_push_syncs_the_trees_and_pushes_nothing(lab, capsys):
    repo, bare = lab / "proj", lab / "origin.git"
    was = head(bare, "main")
    record(lab, PAGE, "First", "Second")  # an earlier page commit nobody pushed
    code, out, err = run(capsys, *ADD)
    assert code == 0, out + err
    for tree in (lab / "one", lab / "two"):
        assert show(tree, "HEAD", PAGE) == show(repo, "main", PAGE), out + err
    assert head(bare, "main") == was and head(repo, "main") != was
    assert "origin/main: not pushed without --push" in out


def test_sync_without_push_pushes_nothing(lab, capsys):
    repo, bare = lab / "proj", lab / "origin.git"
    record(lab, PAGE, "First", "Second")
    was = head(bare, "main")
    code, out, err = run(capsys, "sync")
    assert code == 0 and "origin/main: not pushed without --push" in out, out + err
    assert head(bare, "main") == was
    assert sync(capsys, "--push")[0] == 0 and head(bare, "main") == head(repo, "main")


def test_sync_without_push_leaves_another_default_branch_alone(lab, capsys):
    repo, bare = lab / "proj", lab / "origin.git"
    git(repo, "push", "-q", "origin", "main:release")
    git(bare, "symbolic-ref", "HEAD", "refs/heads/release")
    record(lab, PAGE, "First", "Second")
    was = head(bare, "release")
    code, out, err = run(capsys, "sync")
    assert code == 0 and "1 page(s) not pushed without --push" in out, out + err
    assert head(bare, "release") == was


def test_add_with_push_syncs_and_publishes(lab, capsys):
    code, out, err = run(capsys, *ADD, "--push")
    assert code == 0, out + err
    repo = lab / "proj"
    for tree in (lab / "one", lab / "two"):
        assert show(tree, "HEAD", PAGE) == show(repo, "main", PAGE), out + err
    assert head(lab / "origin.git", "main") == head(repo, "main")


def test_a_refused_push_is_reported_and_the_change_stands(lab, capsys):
    hook = lab / "origin.git" / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho ruleset says no >&2\nexit 1\n")
    os.chmod(hook, 0o755)
    was = head(lab / "origin.git", "main")
    assert run(capsys, *ADD)[0] == 0
    code, out, err = sync(capsys)
    assert code == 1 and "push refused" in out and "ruleset says no" in out, out + err
    assert head(lab / "origin.git", "main") == was and head(lab / "proj", "main") != was


def test_unpublished_code_is_never_pushed(lab, capsys):
    was = head(lab / "origin.git", "main")
    commit(lab / "proj", "code.py", "x = 9\n")
    record(lab, PAGE, "First", "Second")
    code, out, _ = sync(capsys)
    assert code == 1 and "more than pages" in out
    assert head(lab / "origin.git", "main") == was


def test_another_default_branch_gets_one_commit_of_pages(lab, capsys):
    repo, bare = lab / "proj", lab / "origin.git"
    git(repo, "push", "-q", "origin", "main:release")
    git(bare, "symbolic-ref", "HEAD", "refs/heads/release")
    commit(repo, "code.py", "x = 9\n")
    record(lab, PAGE, "First", "Second")
    was = head(bare, "release")
    code, out, err = sync(capsys)
    assert code == 0, out + err
    assert head(bare, "release^") == was
    assert git(bare, "diff", "--name-only", "release^", "release").split() == [PAGE]
    assert show(bare, "release", "code.py") == "x = 1"


def test_the_merge_check(lab, capsys, monkeypatch):
    repo, one = lab / "proj", lab / "one"
    record(lab, PAGE, "First", "Second")
    assert sync(capsys)[0] == 0
    record(lab, PAGE, "Second", "Third")
    commit(one, R1, show(repo, "main", R1).replace("open", "done 2026-12-02"))
    code, out, err = sync(capsys, "--check", "plan/R1-x")
    assert code == 0, out + err  # its own plan file, and a sync copy that is stale
    commit(one, R2, show(repo, "main", R2).replace("open", "done 2026-12-02"))
    commit(one, PAGE, "rewritten here\n")
    code, out, _ = sync(capsys, "--check", "plan/R1-x")
    assert code == 1 and R2 in out and PAGE in out and R1 not in out
    before = head(repo)
    monkeypatch.chdir(repo)
    assert sync(capsys, "--merge", "plan/R1-x")[0] == 1
    assert head(repo) == before


def test_sync_commits_do_not_make_a_branch_look_unfinished(lab, capsys, monkeypatch):
    from orchkit import progress_sources, progress_sync

    repo = lab / "proj"
    record(lab, PAGE, "First", "Second")
    assert sync(capsys)[0] == 0
    assert head(lab / "one") != head(repo, "main")
    assert progress_sources.unmerged_branches(repo, "main") == []
    assert progress_sync.base_tip(repo, "plan/R1-x", "main") != head(lab / "one")
    commit(lab / "one", "code.py", "x = 3\n", "work")
    assert progress_sources.unmerged_branches(repo, "main") == ["plan/R1-x"]


def test_sync_merge_keeps_an_uncommitted_page(lab, capsys, monkeypatch):
    repo, one = lab / "proj", lab / "one"
    record(lab, PAGE, "First", "Second")
    assert sync(capsys)[0] == 0
    commit(one, "code.py", "x = 3\n", "work")
    record(lab, PAGE, "Second", "Third")
    write(repo, PAGE, "an edit not committed\n")
    before = head(repo)
    assert sync(capsys, "--merge", "plan/R1-x")[0] == 1
    assert head(repo) == before and (repo / PAGE).read_text() == "an edit not committed\n"
