import os
import site
import subprocess
import sys
from pathlib import Path

import pytest

from orchkit import roots

REPO = Path(__file__).resolve().parents[2]
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]


def git(cwd, *args):
    subprocess.run([*GIT, *args], cwd=cwd, check=True, capture_output=True, text=True)


def test_project_root_of_worktree_is_main_checkout(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    (main / "f").write_text("x")
    git(main, "add", "f")
    git(main, "commit", "-q", "-m", "init")
    wt = tmp_path / "wt"
    git(main, "worktree", "add", "-q", str(wt), "-b", "side")
    sub = main / "sub"
    sub.mkdir()
    assert roots.project_root(main) == main.resolve()
    assert roots.project_root(sub) == main.resolve()
    assert roots.project_root(wt) == main.resolve()


def test_project_root_outside_git_is_the_cwd(tmp_path):
    assert roots.project_root(tmp_path) == tmp_path.resolve()


def test_state_dir_honours_xdg_state_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    proj = tmp_path / "My Project"
    d = roots.state_dir(proj)
    assert d.parent == tmp_path / "xdg" / "orchkit"
    assert d.name.startswith("My-Project-")
    assert roots.state_dir(proj) == d
    assert roots.state_dir(tmp_path / "other") != d


def test_state_dir_defaults_under_home(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "h"))
    assert roots.state_dir(tmp_path / "p").parent == tmp_path / "h" / ".local" / "state" / "orchkit"


def test_package_token_resolves_inside_package():
    p = roots.resolve_package_path("@package/templates/resume-prompt.md")
    assert p == roots.package_root() / "templates" / "resume-prompt.md"
    assert p.is_file()
    assert roots.package_root() == REPO / "plugins" / "supespec" / "orchkit"


@pytest.mark.parametrize("bad", ["templates/x.md", "@package/../scripts/doctor", "@package/", "/@package/x"])
def test_package_token_rejects_what_is_not_inside_the_package(bad):
    with pytest.raises(ValueError):
        roots.resolve_package_path(bad)


def test_suite_runs_from_root():
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCHKIT_") and k != "PYTHONPATH"}
    # -I would also hide the user-site pytest that a plain python3 uses, and the conftest has
    # moved HOME, so name the startup user base explicitly. -P still keeps the cwd off sys.path.
    if site.ENABLE_USER_SITE and site.USER_BASE:
        env["PYTHONUSERBASE"] = site.USER_BASE
    out = subprocess.run(
        [sys.executable, "-P", "-m", "pytest", "-q", "-p", "no:cacheprovider",
         str(REPO / "tests" / "orchkit" / "test_roots.py"), "-k", "not suite_runs"],
        cwd="/", env=env, capture_output=True, text=True, timeout=300,
    )
    assert out.returncode == 0, out.stdout + out.stderr


def test_relative_state_dir_of_a_worktree_lands_in_the_main_checkout(tmp_path, monkeypatch):
    from orchkit import config, paths

    main = tmp_path / "main"
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    (main / "f").write_text("x")
    git(main, "add", "f")
    git(main, "commit", "-q", "-m", "init")
    wt = tmp_path / "wt"
    git(main, "worktree", "add", "-q", str(wt), "-b", "side")
    monkeypatch.chdir(wt)
    assert paths.state_dir(config.defaults()) == main.resolve() / ".scratch" / "orchkit"


def _worktree(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    (main / "f").write_text("x")
    git(main, "add", "f")
    git(main, "commit", "-q", "-m", "init")
    wt = tmp_path / "wt"
    git(main, "worktree", "add", "-q", str(wt), "-b", "side")
    return main.resolve(), wt.resolve()


def test_repo_root_and_census_project_of_a_worktree_are_the_main_checkout(tmp_path, monkeypatch):
    from orchkit import census, paths

    main, wt = _worktree(tmp_path)
    monkeypatch.chdir(wt)
    assert paths.repo_root() == main
    assert paths.worktree_root() == wt
    assert census._project(wt) == str(main)
    assert census._project(wt / "sub") == str(main)
    assert census._project(main) == str(main)


def test_cli_context_names_the_project_and_the_worktree_apart(tmp_path, monkeypatch):
    from orchkit import cli, keep

    main, wt = _worktree(tmp_path)
    seen = {}
    monkeypatch.setattr(keep, "main", lambda argv, ctx: seen.update(ctx) or 0)
    monkeypatch.chdir(wt)
    assert cli.main(["procs"]) == 0
    assert Path(seen["repo_root"]) == main
    assert Path(seen["worktree_root"]) == wt
    assert Path(seen["state_dir"]) == main / ".scratch" / "orchkit"


def test_census_project_resolves_a_relative_gitdir_against_the_worktree(tmp_path, monkeypatch):
    from orchkit import census

    main, wt = _worktree(tmp_path)
    admin = next((main / ".git" / "worktrees").iterdir())
    (wt / ".git").write_text(f"gitdir: {os.path.relpath(admin, wt)}\n")
    monkeypatch.chdir("/")
    assert census._project(wt) == str(main)


def test_in_project_is_true_only_inside_a_git_repository(tmp_path):
    import subprocess

    plain = tmp_path / "plain"
    plain.mkdir()
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    assert roots.in_project(repo / "sub") is True
    assert roots.in_project(plain) is False
    assert roots.project_root(plain) == plain.resolve()
