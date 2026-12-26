"""`orchkit progress init --project`: the project starter adds what is missing and overwrites nothing."""
import json
import subprocess
from pathlib import Path

import pytest

from orchkit import cli, progress, progress_index

TEMPLATES = Path(progress.__file__).resolve().parent / "templates"
LEGACY = Path(__file__).parent / "fixtures" / "progress-legacy.md"
LINES = ["Before building, take the first open plan in progress.md, read only that plan file and the newest open file in docs/handoffs/.",
         "Write new requests into a plan and its progress.md row first; never read roadmap.md.",
         "Worktrees go in `.claude/worktrees/<name>/`, never `.worktrees/`."]
FILES = ["progress.md", "INTENT.md", "docs/handoffs/.gitkeep", ".supespec/orchkit.toml", "CLAUDE.md", ".claude/settings.json"]
RULE = "Read(./roadmap.md)"


def git(cwd, *args):
    cmd = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false", *args]
    done = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, f"git {args}: {done.stderr}"
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    path = tmp_path / "proj"
    path.mkdir()
    git(path, "init", "-b", "trunk")
    (path / "README.md").write_text("x\n")
    git(path, "add", "README.md")
    git(path, "commit", "-m", "first")
    monkeypatch.chdir(path)
    return path


def start():
    return cli.main(["progress", "init", "--project"])


def snapshot(root):
    return {name: (root / name).read_bytes() for name in FILES}


def test_empty_repo_gets_all_of_them(repo, capsys):
    head = git(repo, "rev-parse", "HEAD")
    assert start() == 0
    assert capsys.readouterr().out.splitlines() == [f"created {name}" for name in FILES]
    assert progress_index.layout((repo / "progress.md").read_text(encoding="utf-8")) == "split"
    assert (repo / "INTENT.md").read_bytes() == (TEMPLATES / "INTENT.md").read_bytes()
    for heading in ("Goal", "Users", "Must have", "Must not", "Done means"):
        assert f"## {heading}\n" in (repo / "INTENT.md").read_text(encoding="utf-8")
    assert (repo / ".supespec" / "orchkit.toml").read_text(encoding="utf-8") == '[project]\nintegration_branch = "trunk"\n'
    assert (repo / "CLAUDE.md").read_text(encoding="utf-8").splitlines() == LINES
    assert json.loads((repo / ".claude" / "settings.json").read_text()) == {"permissions": {"deny": [RULE]}}
    assert git(repo, "rev-parse", "HEAD") == head


def test_second_run_changes_no_byte(repo, capsys):
    assert start() == 0
    before = snapshot(repo)
    capsys.readouterr()
    assert start() == 0
    assert capsys.readouterr().out.splitlines() == [f"kept {name}" for name in FILES]
    assert snapshot(repo) == before


def test_existing_content_is_kept(repo):
    (repo / "CLAUDE.md").write_bytes(b"# Rules\n\nno newline at end")
    (repo / "INTENT.md").write_text("mine\n")
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text(json.dumps({"model": "x", "permissions": {"allow": ["a"], "deny": ["b"]}}))
    assert start() == 0
    text = (repo / "CLAUDE.md").read_text(encoding="utf-8")
    assert text.startswith("# Rules\n\nno newline at end\n")
    assert [line for line in text.splitlines() if line in LINES] == LINES
    assert (repo / "INTENT.md").read_text() == "mine\n"
    assert json.loads((repo / ".claude" / "settings.json").read_text()) == {
        "model": "x", "permissions": {"allow": ["a"], "deny": ["b", RULE]}}


@pytest.mark.parametrize("body", ["{not json", "[]", '{"permissions": {"deny": "x"}}'])
def test_broken_settings_untouched(repo, capsys, body):
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text(body)
    assert start() == 1
    assert "skipped .claude/settings.json" in capsys.readouterr().out
    assert (repo / ".claude" / "settings.json").read_text() == body
    assert (repo / "CLAUDE.md").is_file()


def test_legacy_page_is_kept(repo, capsys):
    (repo / "progress.md").write_bytes(LEGACY.read_bytes())
    assert start() == 0
    assert "kept progress.md (legacy; use split)" in capsys.readouterr().out
    assert (repo / "progress.md").read_bytes() == LEGACY.read_bytes()


@pytest.mark.parametrize("name", ["INTENT.md", "intent.md"])
def test_installed_intent_template_wins(repo, tmp_path, name):
    installed = tmp_path / "home" / ".claude" / "templates"
    installed.mkdir(parents=True)
    (installed / name).write_text("installed\n")
    assert start() == 0
    assert (repo / "INTENT.md").read_text() == "installed\n"


def test_link_out_of_the_tree_is_not_written(repo, tmp_path, capsys):
    outside = tmp_path / "global.md"
    outside.write_text("global\n")
    (repo / "CLAUDE.md").symlink_to(outside)
    assert start() == 1
    assert "skipped CLAUDE.md" in capsys.readouterr().out
    assert outside.read_text() == "global\n"


def test_the_rule_and_line_of_the_old_page_are_replaced(repo):
    old_line = LINES[1].replace("roadmap.md", "docs/overview.md")
    (repo / "CLAUDE.md").write_bytes(f"# Rules\r\n{LINES[0]}\r\n{old_line}\r\nlast\r\n".encode())
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text(
        json.dumps({"permissions": {"deny": ["b", "Read(./docs/overview.md)"]}}))
    assert start() == 0
    assert (repo / "CLAUDE.md").read_bytes() == f"# Rules\r\n{LINES[0]}\r\n{LINES[1]}\r\nlast\r\n\r\n{LINES[2]}\r\n".encode()
    assert json.loads((repo / ".claude" / "settings.json").read_text()) == {"permissions": {"deny": ["b", RULE]}}
