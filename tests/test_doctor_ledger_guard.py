"""`doctor --measure --write-ledger` refuses the shipped ledger when the measured project has a CLAUDE.md."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_doctor_runtime import LEDGER, NAMES, make_plugin, make_stub_dir, out, run_doctor, stub_env  # noqa: E402

TOK = {"STUB_TOK_WITH": "1745", "STUB_TOK_WITHOUT": "1000"}


def measure(tmp_path, root, project, target, home=None):
    env = stub_env(tmp_path, NAMES, **TOK)
    return run_doctor(["listing", "--plugin-root", root, "--measure", "--project", project, "--write-ledger", target],
                      home or tmp_path, [make_stub_dir(tmp_path)], env, cwd=project)


def project_dir(tmp_path):
    p = tmp_path / "home" / "proj"
    p.mkdir(parents=True)
    return p


def test_write_ledger_to_shipped_path_refused_when_project_has_claude_md(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    proj = project_dir(tmp_path)
    (proj / "CLAUDE.md").write_text("rules\n")
    before = (root / LEDGER).read_bytes()
    r = measure(tmp_path, root, proj, root / LEDGER, home=tmp_path / "home")
    assert r.returncode == 64, out(r)
    assert str(proj / "CLAUDE.md") in r.stderr and "neutral repo" in r.stderr, out(r)
    assert (root / LEDGER).read_bytes() == before
    assert not (tmp_path / "stub.log").exists()  # refused before any claude run
    # an ancestor below HOME and the .claude/CLAUDE.md spelling count too
    (proj / "CLAUDE.md").unlink()
    sub = proj / "a" / "b"
    sub.mkdir(parents=True)
    (proj / ".claude").mkdir()
    (proj / ".claude" / "CLAUDE.md").write_text("rules\n")
    r = measure(tmp_path, root, sub, root / LEDGER, home=tmp_path / "home")
    assert r.returncode == 64 and str(proj / ".claude" / "CLAUDE.md") in r.stderr, out(r)
    assert (root / LEDGER).read_bytes() == before


def test_write_ledger_to_shipped_path_allowed_in_neutral_project(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    proj = project_dir(tmp_path)
    r = measure(tmp_path, root, proj, root / LEDGER, home=tmp_path / "home")
    assert r.returncode == 0, out(r)
    assert json.loads((root / LEDGER).read_text())["listing"]["tokens"] == 745


def test_write_ledger_to_another_path_is_never_refused(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    proj = project_dir(tmp_path)
    (proj / "CLAUDE.md").write_text("rules\n")
    target = tmp_path / "out" / "ledger.json"
    r = measure(tmp_path, root, proj, target, home=tmp_path / "home")
    assert r.returncode == 0, out(r)
    assert target.exists()


def test_home_claude_md_does_not_count(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    proj = project_dir(tmp_path)
    home = tmp_path / "home"
    (home / ".claude").mkdir()
    (home / ".claude" / "CLAUDE.md").write_text("global\n")
    (home / "CLAUDE.md").write_text("home level\n")
    r = measure(tmp_path, root, proj, root / LEDGER, home=home)
    assert r.returncode == 0, out(r)


def outside_project(tmp_path):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "CLAUDE.md").write_text("global\n")
    repo = tmp_path / "other" / "repo"
    repo.mkdir(parents=True)
    return home, repo


def test_project_outside_home_with_its_own_claude_md_is_refused(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    home, repo = outside_project(tmp_path)
    (repo / "CLAUDE.md").write_text("rules\n")
    before = (root / LEDGER).read_bytes()
    r = measure(tmp_path, root, repo, root / LEDGER, home=home)
    assert r.returncode == 64 and str(repo / "CLAUDE.md") in r.stderr, out(r)
    assert (root / LEDGER).read_bytes() == before


def test_worktree_of_a_repo_outside_home_is_refused(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    home, repo = outside_project(tmp_path)
    (repo / "CLAUDE.md").write_text("rules\n")
    wt = repo / ".claude" / "worktrees" / "w1"
    wt.mkdir(parents=True)
    before = (root / LEDGER).read_bytes()
    r = measure(tmp_path, root, wt, root / LEDGER, home=home)
    assert r.returncode == 64 and str(repo / "CLAUDE.md") in r.stderr, out(r)
    assert (root / LEDGER).read_bytes() == before


def test_symlinked_and_relative_shipped_paths_are_recognised(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    proj = project_dir(tmp_path)
    (proj / "CLAUDE.md").write_text("rules\n")
    link = tmp_path / "link.json"
    link.symlink_to(root / LEDGER)
    r = measure(tmp_path, root, proj, link, home=tmp_path / "home")
    assert r.returncode == 64, out(r)
    rel = Path(*([".."] * len(proj.parts))) / str(root / LEDGER).lstrip("/")
    r = measure(tmp_path, root, proj, rel, home=tmp_path / "home")
    assert r.returncode == 64, out(r)


def load_doctor():
    import importlib.machinery
    import importlib.util

    path = str(Path(__file__).resolve().parent.parent / "plugins" / "supespec" / "scripts" / "doctor")
    loader = importlib.machinery.SourceFileLoader("doctor_guard_probe", path)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("doctor_guard_probe", loader))
    loader.exec_module(module)
    return module


def test_doctors_own_shipped_ledger_is_refused_even_with_another_plugin_root(tmp_path):
    import argparse

    doctor = load_doctor()
    proj = project_dir(tmp_path)
    (proj / "CLAUDE.md").write_text("rules\n")
    other = tmp_path / "other-root"
    other.mkdir()
    own = (doctor.common.plugin_root() / doctor.LEDGER_FILE).resolve()
    args = argparse.Namespace(ledger_out=own, plugin_root=str(other), project_dir=proj.resolve())
    try:
        doctor.refuse_shipped_ledger_from_a_project(args)
    except SystemExit as exc:
        assert exc.code == 64
    else:
        raise AssertionError("not refused")
    args.ledger_out = (tmp_path / "elsewhere.json").resolve()
    doctor.refuse_shipped_ledger_from_a_project(args)  # a path that is neither shipped ledger stays allowed
