"""cleanup and post-merge run from the project root (the main checkout), not from the worktree they were started in.

A worktree cannot remove itself, and a step command written relative to the project must find the project. The root
is the directory holding the config file, else the repository root the context names, else the process cwd.
"""
from pathlib import Path

from orchkit import cleanup, config, postmerge


def _cfg(config_dir):
    cfg = config.load()
    cfg["project"]["state_dir"] = ".scratch/orchkit"  # the in-repo default; a bare folder would get the XDG one
    cfg.config_dir = config_dir
    return cfg


def test_postmerge_runs_from_the_config_dir_not_the_process_cwd(tmp_path, monkeypatch):
    main, tree = tmp_path / "main", tmp_path / "main" / ".claude" / "worktrees" / "w"
    tree.mkdir(parents=True)
    monkeypatch.chdir(tree)
    args = {"plan": None, "key": None, "budget_s": 100}
    run = postmerge.Run({"cfg": _cfg(str(main)), "repo_root": str(main)}, args)
    assert run.cwd == str(main)
    fallback = postmerge.Run({"cfg": _cfg(None), "repo_root": str(main)}, args)
    assert fallback.cwd == str(main)
    assert postmerge.Run({"cfg": _cfg(None)}, args).cwd == str(Path.cwd())


def test_cleanup_runs_from_the_config_dir_not_the_process_cwd(tmp_path, monkeypatch):
    main, tree = tmp_path / "main", tmp_path / "main" / ".claude" / "worktrees" / "w"
    tree.mkdir(parents=True)
    monkeypatch.chdir(tree)
    run = cleanup._Job(_cfg(str(main)), "feature", False)
    assert run.cwd == main
    assert run.state_dir.is_relative_to(main)
