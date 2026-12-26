import subprocess

import pytest

from orchkit import config, integration
from orchkit.checks import merges


def git(repo, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
        cwd=repo, check=True, capture_output=True,
    )


def git_out(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def make_repo(path, branch="main"):
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", branch)
    (path / "a").write_text("1")
    git(path, "add", "a")
    git(path, "commit", "-q", "-m", "first")
    return path


def cfg_for(branch):
    cfg = config.defaults()
    cfg["project"]["integration_branch"] = branch
    return cfg


def make_ctx(root, cfg, meta=None):
    return {"cfg": cfg, "repo_root": root, "state_dir": root, "meta": {} if meta is None else meta,
            "remaining": lambda: 60.0}


def clone_only_origin(tmp_path, branch="trunk"):
    """A clone whose only branch is local `main`, with `origin/<branch>` present and no local <branch>."""
    src = make_repo(tmp_path / "src", branch)
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(src), str(clone)], check=True, capture_output=True)
    git(clone, "checkout", "-q", "-b", "other")
    git(clone, "branch", "-q", "-D", branch)
    return clone


def test_resolve_prefers_local(tmp_path):
    repo = make_repo(tmp_path / "r")
    got = integration.resolve(str(repo), cfg_for("main"))
    assert (got.branch, got.ref, got.note) == ("main", "main", None)


def test_resolve_falls_back_to_origin_with_note(tmp_path):
    clone = clone_only_origin(tmp_path)
    got = integration.resolve(str(clone), cfg_for("trunk"))
    assert got.branch == "trunk"
    assert got.ref == "origin/trunk"
    assert got.note == "NOTE integration_branch trunk resolved to origin/trunk"


def test_resolve_through_ctx_uses_run_cmd(tmp_path):
    clone = clone_only_origin(tmp_path)
    got = integration.resolve(str(clone), cfg_for("trunk"), make_ctx(clone, cfg_for("trunk")))
    assert got.ref == "origin/trunk"


def test_resolve_error_names_key_and_lists_local_branches(tmp_path):
    repo = make_repo(tmp_path / "r")
    for i in range(11):
        git(repo, "branch", f"b{i:02d}")
    with pytest.raises(config.ConfigError) as info:
        integration.resolve(str(repo), cfg_for("trunk"))
    text = str(info.value)
    assert text.startswith('integration_branch "trunk": no local branch and no origin/trunk; local branches: ')
    listed = text.split("local branches: ")[1].split(", ")
    assert len(listed) == 10


def test_resolve_shallow_clone_without_origin_is_config_error(tmp_path):
    src = make_repo(tmp_path / "src")
    (src / "b").write_text("2")
    git(src, "add", "b")
    git(src, "commit", "-q", "-m", "second")
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{src}", str(shallow)],
                   check=True, capture_output=True)
    assert (shallow / ".git" / "shallow").exists()
    with pytest.raises(config.ConfigError, match='integration_branch "trunk": no local branch and no origin/trunk'):
        integration.resolve(str(shallow), cfg_for("trunk"))
    git(shallow, "remote", "remove", "origin")
    with pytest.raises(config.ConfigError, match="local branches: main"):
        integration.resolve(str(shallow), cfg_for("trunk"))


def test_resolve_git_timeout_is_not_a_config_error(tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "r")

    def slow(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    monkeypatch.setattr(integration.subprocess, "run", slow)
    with pytest.raises(RuntimeError, match="timed out"):
        integration.resolve(str(repo), cfg_for("main"))


def test_merges_uses_the_origin_ref_and_prints_the_note(tmp_path):
    clone = clone_only_origin(tmp_path)
    ctx = make_ctx(clone, cfg_for("trunk"))
    first = merges.run(ctx)
    assert list(first) == ["NOTE integration_branch trunk resolved to origin/trunk"]
    assert ctx["meta"]["merges_ref"] == "origin/trunk"
    assert ctx["meta"]["merges_seen"] == git_out(clone, "rev-parse", "origin/trunk")


def test_merges_resets_seen_when_ref_flips(tmp_path):
    repo = make_repo(tmp_path / "r")
    first = git_out(repo, "rev-parse", "main")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f").write_text("f")
    git(repo, "add", "f")
    git(repo, "commit", "-q", "-m", "work")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
    # the previous sweep followed origin/main; now the local branch resolves
    meta = {"merges_seen": first, "merges_ref": "origin/main"}
    ctx = make_ctx(repo, cfg_for("main"), meta)
    assert merges.run(ctx) == {}  # reset, so the merge made while the ref was elsewhere is not reported
    assert meta["merges_ref"] == "main"
    assert meta["merges_seen"] == git_out(repo, "rev-parse", "main")
    # with no flip the same state reports the merge
    meta2 = {"merges_seen": first, "merges_ref": "main"}
    found = merges.run(make_ctx(repo, cfg_for("main"), meta2))
    assert list(found.values()) == ["merge feat"]


def test_resolve_ctx_budget_used_up_is_runtime_error_not_config_error(tmp_path):
    repo = make_repo(tmp_path / "r")
    ctx = make_ctx(repo, cfg_for("trunk"))
    ctx["remaining"] = lambda: 0
    with pytest.raises(RuntimeError, match="budget used up") as info:
        integration.resolve(str(repo), cfg_for("trunk"), ctx)
    assert not isinstance(info.value, config.ConfigError)


def test_resolve_ctx_git_timeout_is_runtime_error_not_config_error(tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "r")
    ctx = make_ctx(repo, cfg_for("trunk"))

    def slow(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    monkeypatch.setattr(subprocess, "run", slow)
    with pytest.raises(RuntimeError, match="timed out") as info:
        integration.resolve(str(repo), cfg_for("trunk"), ctx)
    assert not isinstance(info.value, config.ConfigError)


def test_merges_reports_a_new_merge_on_the_origin_ref_while_no_local_branch_exists(tmp_path):
    clone = clone_only_origin(tmp_path)
    src = tmp_path / "src"
    old = git_out(clone, "rev-parse", "origin/trunk")
    git(src, "checkout", "-q", "-b", "feat")
    (src / "f").write_text("f")
    git(src, "add", "f")
    git(src, "commit", "-q", "-m", "work")
    git(src, "checkout", "-q", "trunk")
    git(src, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
    git(clone, "fetch", "-q", "origin")
    assert subprocess.run(["git", "rev-parse", "--verify", "-q", "refs/heads/trunk"], cwd=clone,
                          capture_output=True).returncode != 0
    meta = {"merges_seen": old, "merges_ref": "origin/trunk"}
    found = merges.run(make_ctx(clone, cfg_for("trunk"), meta))
    assert list(found.values()) == ["", "merge feat"]
    assert "NOTE integration_branch trunk resolved to origin/trunk" in found
    assert meta["merges_seen"] == git_out(clone, "rev-parse", "origin/trunk")
