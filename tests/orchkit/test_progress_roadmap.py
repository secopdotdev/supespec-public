"""`roadmap.md`: the one-screen page for the user, and the page it replaced."""
import json

import pytest

from orchkit import cli, progress_overview as po

from test_progress_land import plan
from test_progress_read import PLANS, basic, git, run
from test_progress_states import new_plan, pages  # noqa: F401  (a fixture)
from test_progress_tick import sha

ROADMAP, OLD, DONE = "roadmap.md", "docs/overview.md", "docs/progress-done.md"


def path(ident):
    return f"{PLANS}/{ident}.md"


def asks(ident, *states, question="Which host?", pick="the pi"):
    """A plan whose `yours` tasks carry the question and the pick."""
    text = new_plan(ident, *states)
    for n, state in enumerate(states, 1):
        if state == "yours":
            text = text.replace(f"### Task {n}\n", f"### Task {n}\nWaiting on you: {question} Pick: {pick} "
                                                    "Reason: sign-in. Tried: the token file\n")
    return text


def make(pages, plans):
    """plans: {ID: (needs, plan text)}"""
    return pages([(i, needs, "build") for i, (needs, _text) in plans.items()],
                 {path(i): text for i, (_needs, text) in plans.items()})


def written(repo, capsys):
    code, out, err = run(capsys, "overview")
    assert code == 0, out + err
    return git(repo, "show", f"main:{ROADMAP}") + "\n"


def section(text, title):
    return text.split(f"## {title}\n")[1].split("\n## ")[0].strip()


def finished_page(*rows):
    return "\n".join(["# Finished plans", "", "| ID | Plan | Date | Merge | Live check |", "|---|---|---|---|---|",
                      *(f"| {i} | [Name {i}](superpowers/plans/{i}.md) | {day} | abc | ok |" for i, day in rows), ""])


def test_thirty_plans_fit_one_screen(pages, capsys):
    plans = {}
    for n in range(1, 31):
        needs = f"R{n - 1}" if 1 < n <= 12 else "-"
        plans[f"R{n}"] = (needs, asks(f"R{n}", "yours", "build", question=f"Question of plan {n}, " + "long " * 30))
    repo = make(pages, plans)
    text = written(repo, capsys)
    assert len(text.splitlines()) <= 60, text
    assert text.splitlines()[0] == po.FIRST_LINE
    assert all(f"[R{n}](" in text for n in range(1, 31)), text
    assert "Pick: the pi" in text


def test_stages_decisions_later_and_superseded(pages, capsys):
    gone = new_plan("R6", "build").replace("status: open", "status: superseded\nsuperseded_by: R1")
    repo = make(pages, {
        "R1": ("-", asks("R1", "yours", "build")), "R2": ("-", new_plan("R2", "land")),
        "R3": ("R1, R2", asks("R3", "yours", question="Which paint?", pick="blue")),
        "R4": ("-", new_plan("R4", "later")), "R5": ("R4", new_plan("R5", "build")), "R6": ("-", gone),
        "R7": ("R6", new_plan("R7", "build"))})
    text = written(repo, capsys)
    assert section(text, "Yours now") == "- R1.1: Which host? Pick: the pi"
    assert "0 plans done, 2 to build or land, 1 yours, foreman not set up." in text
    stages = section(text, "Stages")
    first = stages.index("**Stage 1**, open now")
    second = stages.index("**Stage 2**:")
    later = stages.index("**Later**")
    assert first < second < later
    assert "R2](" in stages[first:second] and "(build;" in stages[first:second] and "(land;" in stages[first:second]
    assert "yours when it opens, R3.1: Which paint? Pick: blue" in stages[second:later]
    assert "R4](" in stages[later:] and "R5](" in stages[later:] and "R6](" not in text
    assert "R7](" in stages[second:later]  # its need was superseded by R1
    assert "waits for R1, R2" in stages[second:later] and "opens when R" not in stages
    assert "Which paint?" not in section(text, "Yours now")


def test_the_newest_five_landed_plans(pages, capsys):
    done = finished_page(("R11", "2026-12-01"), ("R12", "2026-12-09"), ("R13", "2026-12-03"), ("R14", "2026-12-04"),
                         ("R15", "2026-12-05"), ("R16", "2026-12-06"), ("R17", "2026-12-02"))
    repo = make(pages, {"R1": ("-", new_plan("R1", "build"))})
    (repo / "docs").mkdir(exist_ok=True)
    (repo / DONE).write_text(done, encoding="utf-8", newline="\n")
    git(repo, "add", DONE)
    git(repo, "commit", "-q", "-m", "done", "--", DONE)
    text = written(repo, capsys)
    assert [line.split()[1] for line in section(text, "Newest landed").splitlines()] == ["R12", "R16", "R15", "R14", "R13"]
    assert "[Name R12](docs/superpowers/plans/R12.md)" in text and "7 plans done" in text


def test_a_roadmap_someone_wrote_is_never_overwritten(pages, capsys):
    repo = make(pages, {"R1": ("-", new_plan("R1", "build"))})
    (repo / "roadmap.md").write_text("# Our roadmap\n", encoding="utf-8", newline="\n")
    git(repo, "add", "roadmap.md")
    git(repo, "commit", "-q", "-m", "their page", "--", "roadmap.md")
    code, out, err = run(capsys, "overview")
    assert code != 0 and "not made by this tool" in out + err, out + err
    assert (repo / "roadmap.md").read_text(encoding="utf-8") == "# Our roadmap\n"


@pytest.mark.parametrize("made", [True, False])
def test_the_old_overview_goes_only_when_this_tool_made_it(pages, capsys, made):
    repo = make(pages, {"R1": ("-", new_plan("R1", "build"))})
    (repo / "docs").mkdir(exist_ok=True)
    (repo / OLD).write_text((po.FIRST_LINE if made else "# Mine") + "\n\nbody\n", encoding="utf-8", newline="\n")
    git(repo, "add", OLD)
    git(repo, "commit", "-q", "-m", "old", "--", OLD)
    head = sha(repo)
    written(repo, capsys)
    assert git(repo, "rev-list", "--count", f"{head}..main") == "1"
    changed = git(repo, "show", "--name-status", "--format=", "main").splitlines()
    assert (f"D\t{OLD}" in changed) is made and (repo / OLD).exists() is not made
    assert git(repo, "status", "--porcelain", "--untracked-files=no") == ""


def test_foreman_state_and_building_come_from_where_the_foreman_reads(pages, tmp_path, capsys, monkeypatch):
    active = [False]
    monkeypatch.setattr(po, "timer_active", lambda: active[0])
    repo = make(pages, {"R1": ("-", new_plan("R1", "build"))})
    assert "foreman not set up." in written(repo, capsys)
    folder = tmp_path / "home" / ".config" / "supespec"
    folder.mkdir(parents=True)
    (folder / "projects.toml").write_text(f"[[project]]\npath = {json.dumps(str(repo))}\n")
    assert run(capsys, "doing", "R1")[0] == 0
    assert "foreman off." in written(repo, capsys)  # listed, and no timer runs it
    active[0] = True
    text = written(repo, capsys)
    assert "foreman on." in text and section(text, "Building now") == "- R1 Plan R1 (main)"
    assert cli.main(["super", "pause-all"]) == 0
    assert "foreman off." in written(repo, capsys)
    code, out, _ = run(capsys, "check")
    assert "stale-overview" not in out, out  # claims and the pause move by themselves


def test_an_earlier_layout_still_generates(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    for key, value in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                       ("GIT_COMMITTER_NAME", "T"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(key, value)
    repo = basic(tmp_path, monkeypatch, [("R1", "-", "open"), ("R2", "R1", "open"), ("R3", "-", "waiting you")],
                 {path("R1"): plan("R1", ("-", "open")), path("R2"): plan("R2", ("-", "open"))})
    text = written(repo, capsys)
    assert "**Stage 2**:" in text and "waits for R1" in text and "R3: " in section(text, "Yours now")
    assert "plan file missing" in text
