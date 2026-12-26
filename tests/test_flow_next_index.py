"""R11.3: the flow opening names the next plan of a split progress page."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FLOW_NEXT = ROOT / "plugins/supespec/skills/flow/scripts/flow-next"
PLANS = "docs/superpowers/plans"
LEGACY = ROOT / "tests/orchkit/fixtures/progress-legacy.md"


def env(tmp_path: Path) -> dict:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    keep = {k: v for k, v in os.environ.items() if k not in ("ORCHKIT_CONFIG", "CLAUDE_CODE_SESSION_ID")}
    return {**keep, "HOME": str(home), "GIT_CEILING_DIRECTORIES": str(tmp_path)}


def git(tmp_path: Path, repo: Path, *args: str) -> None:
    cmd = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false", *args]
    subprocess.run(cmd, cwd=repo, env=env(tmp_path), check=True, capture_output=True, timeout=60)


def index(*rows) -> str:
    """rows: (id, title, state)"""
    lines = [f"| {i} | [{t}]({PLANS}/{i}.md) | - | src/ | {s} | | |" for i, t, s in rows]
    return "\n".join(["# Progress", "", "## Sequence to 100%", "", "| ID | Plan | Needs | Touches | State | Tasks | Proof |",
                      "|---|---|---|---|---|---|---|", *lines, ""])


def opening(tmp_path: Path, name: str, page: str | None) -> tuple[Path, str]:
    repo = tmp_path / name
    repo.mkdir()
    git(tmp_path, repo, "init", "-b", "main")
    if page is None:  # declined: the baseline asks no progress page question either
        (repo / ".supespec").mkdir()
        (repo / ".supespec/progress-declined").write_text("", encoding="utf-8")
    else:
        (repo / "progress.md").write_text(page, encoding="utf-8")
    git(tmp_path, repo, "add", ".")
    git(tmp_path, repo, "commit", "-m", "state")
    done = subprocess.run([str(FLOW_NEXT), "--opening"], cwd=repo, env=env(tmp_path), capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert done.stderr == ""
    return repo, done.stdout


def facts(out: str) -> list[str]:
    return [line for line in out.splitlines() if line.startswith("next plan")]


def test_split_page_names_the_first_open_plan_and_adds_nothing_else(tmp_path: Path):
    _, out = opening(tmp_path, "split", index(("R1", "Restore works", "open"), ("R2", "Second", "open")))
    _, plain = opening(tmp_path, "nopage", None)
    assert facts(out) == [f"next plan | R1 Restore works | {PLANS}/R1.md"]
    assert [line for line in out.splitlines() if not line.startswith("next plan")] == plain.splitlines()


def test_waiting_row_is_skipped(tmp_path: Path):
    _, out = opening(tmp_path, "split", index(("R1", "First", "waiting you"), ("R2", "Second", "open")))
    assert facts(out) == [f"next plan | R2 Second | {PLANS}/R2.md"]


def test_legacy_page_and_nothing_open_add_no_line(tmp_path: Path):
    _, plain = opening(tmp_path, "nopage", None)
    _, legacy = opening(tmp_path, "legacy", LEGACY.read_text(encoding="utf-8"))
    _, idle = opening(tmp_path, "idle", index(("R1", "First", "waiting you")))
    _, broken = opening(tmp_path, "broken", index(("R1", "First", "nonsense")))
    assert legacy == plain
    assert idle == plain
    assert facts(broken) == []


def test_title_is_data(tmp_path: Path):
    repo, out = opening(tmp_path, "split", index(("R1", "a $(touch x) `touch y` \x1b[31mred\x07", "open")))
    assert facts(out) == [f"next plan | R1 a $(touch x) `touch y` [31mred | {PLANS}/R1.md"]
    assert not (repo / "x").exists() and not (repo / "y").exists()


def test_skill_says_what_to_do_with_the_line():
    skill = " ".join((ROOT / "plugins/supespec/skills/flow/SKILL.md").read_text(encoding="utf-8").split())
    assert "`next plan | <ID> <title> | <path>`" in skill
    assert "take that plan unless the user named other work" in skill
