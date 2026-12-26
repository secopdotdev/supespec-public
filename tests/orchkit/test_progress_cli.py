"""`orchkit progress`: the page template, `init`, the opt-out file and the command registration."""
import re
import subprocess
from pathlib import Path

import pytest

from orchkit import cli, progress, progress_index, progress_page

TEMPLATE = Path(progress.__file__).resolve().parent / "templates" / "progress.md"
LEGACY = Path(__file__).parent / "fixtures" / "progress-legacy.md"  # the old layout's template
MARKER = re.compile(r"^\[//\]: # \(orchkit:(begin|end) (\S+)\)$")


def git(cwd, *args):
    cmd = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false", *args]
    done = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, f"git {args}: {done.stderr}"
    return done.stdout.strip()


def make_repo(path):
    path.mkdir()
    git(path, "init", "-b", "main")
    (path / "README.md").write_text("x\n")
    git(path, "add", "README.md")
    git(path, "commit", "-m", "first")
    return path


def test_init_writes_template_that_parses(tmp_path, monkeypatch, capsys):
    repo = make_repo(tmp_path / "proj")
    monkeypatch.chdir(repo)
    assert cli.main(["progress", "init"]) == 0
    text = (repo / "progress.md").read_text(encoding="utf-8")
    assert text == TEMPLATE.read_text(encoding="utf-8")
    assert progress_index.layout(text) == "split"
    assert progress_index.read_index(text) == []
    old = progress_page.parse(LEGACY.read_text(encoding="utf-8"))
    assert old.sections == ["Sequence to 100%", *progress_page.SECTIONS]
    assert set(old.zones) == set(progress_page.ZONES)


def test_init_never_overwrites(tmp_path, monkeypatch, capsys):
    repo = make_repo(tmp_path / "proj")
    monkeypatch.chdir(repo)
    assert cli.main(["progress", "init"]) == 0
    capsys.readouterr()
    page = repo / "progress.md"
    page.write_text(page.read_text(encoding="utf-8") + "\nhand note\n", encoding="utf-8")
    before = page.read_bytes()
    assert cli.main(["progress", "init"]) == 1
    assert "exists" in capsys.readouterr().out
    assert page.read_bytes() == before


def test_template_has_no_html():
    text = TEMPLATE.read_text(encoding="utf-8")
    assert not re.search(r"<[A-Za-z!]", text)


def test_template_has_no_agent_id_lines():
    assert "agent-" not in TEMPLATE.read_text(encoding="utf-8")


def test_template_markers_have_blank_lines():
    lines = LEGACY.read_text(encoding="utf-8").split("\n")
    seen = 0
    for i, line in enumerate(lines):
        if "orchkit:begin" in line or "orchkit:end" in line:
            seen += 1
            assert MARKER.match(line), line
            assert i == 0 or lines[i - 1].strip() == "", i
            assert i + 1 >= len(lines) or lines[i + 1].strip() == "", i
    assert seen == 2 * len(progress_page.ZONES)


def test_template_shape():
    text = LEGACY.read_text(encoding="utf-8")
    assert len(text.splitlines()) <= 120
    assert re.search(r"^\*\*Goal:\*\* ", text, re.M)
    plans = progress_page._section_text(text, "Plans")
    assert "Plan groups" in plans
    assert plans.index("Plan groups") > plans.index("orchkit:end plans")
    assert [m.group(2) for m in map(MARKER.match, text.split("\n")) if m and m.group(1) == "begin"] == list(progress_page.ZONES)


@pytest.mark.parametrize("verb", ["init", "adopt", "refresh", "check"])
def test_opted_out_project_skips_every_verb(verb, tmp_path, monkeypatch, capsys):
    repo = make_repo(tmp_path / "proj")
    monkeypatch.chdir(repo)
    (repo / ".supespec").mkdir()
    (repo / ".supespec" / "progress-declined").write_text("no\n")
    assert progress.OPTOUT == ".supespec/progress-declined"
    assert cli.main(["progress", verb]) == 0
    out = capsys.readouterr().out
    assert len(out.strip().splitlines()) == 1 and "opted out" in out
    assert not (repo / "progress.md").exists()


def test_cli_lists_progress(capsys):
    assert cli.main(["--help"]) == 0
    assert re.search(r"^  progress ", capsys.readouterr().out, re.M)
    assert "progress" in cli.COMMANDS
    assert cli.DISPATCH["progress"] == "orchkit.progress"
    assert "progress" not in cli.STATE_COMMANDS


def test_init_in_worktree_writes_that_tree_only(tmp_path, monkeypatch):
    main = make_repo(tmp_path / "proj")
    linked = tmp_path / "linked"
    git(main, "worktree", "add", "-b", "side", str(linked))
    monkeypatch.chdir(linked)
    assert cli.main(["progress", "init"]) == 0
    assert (linked / "progress.md").is_file()
    assert not (main / "progress.md").exists()
    assert git(main, "status", "--short") == ""


def test_tree_falls_back_to_repo_root(tmp_path):
    assert progress.tree({"worktree_root": tmp_path / "a", "repo_root": tmp_path / "b"}) == tmp_path / "a"
    assert progress.tree({"repo_root": tmp_path / "b"}) == tmp_path / "b"


def test_page_path_uses_the_configured_page(tmp_path):
    from orchkit import config
    cfg = config.defaults()
    assert progress.page_path({"cfg": cfg, "worktree_root": tmp_path}) == tmp_path / "progress.md"
    cfg["progress"]["page"] = "docs/status.md"
    assert progress.page_path({"cfg": cfg, "worktree_root": tmp_path}) == tmp_path / "docs" / "status.md"


def test_no_verb_or_unknown_verb_is_usage(tmp_path, monkeypatch, capsys):
    repo = make_repo(tmp_path / "proj")
    monkeypatch.chdir(repo)
    assert cli.main(["progress"]) == 64
    assert cli.main(["progress", "frobnicate"]) == 64
    assert cli.main(["progress", "init", "extra"]) == 64
