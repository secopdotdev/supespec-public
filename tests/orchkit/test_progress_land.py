"""`orchkit progress land` and `overview`: the one commit that closes a plan, and the page for people."""
import pytest

from orchkit import progress_index as pi

from test_progress_read import PLANS, basic, git, plan, run
from test_progress_tick import WHY, repo, row, sha, task  # noqa: F401  (`repo` is a fixture)

R1 = f"{PLANS}/R1.md"
R2 = f"{PLANS}/R2.md"
S = f"{PLANS}/S.md"
DONE = "docs/progress-done.md"
OVERVIEW = "roadmap.md"
FIRST = "For people. Claude: don't read this, use `orchkit progress next`."
DAY = "done 2026-12-01"


@pytest.fixture
def two(tmp_path, monkeypatch):
    """R1 has one open task; R2 needs R1."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    for key, value in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                       ("GIT_COMMITTER_NAME", "T"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "me")
    monkeypatch.delenv("CLAUDE_PID", raising=False)
    files = {R1: plan("R1", ("-", DAY), ("-", "open")), R2: plan("R2", ("-", "open"))}
    repo = basic(tmp_path, monkeypatch, [("R1", "-", "open"), ("R2", "R1", "open")], files)
    proven = files[R1].replace(f"| {DAY} | |", f"| {DAY} | {sha(repo)}; t exit=0 |")  # a done task carries its proof
    (repo / R1).write_text(proven, encoding="utf-8", newline="\n")
    git(repo, "commit", "-q", "-m", "proof", "--", R1)
    return repo


def on_main(repo, rel):
    return git(repo, "show", f"main:{rel}")


def land(capsys, repo, *extra, merge=None):
    return run(capsys, "land", "R1", "--merge", merge or sha(repo), "--proof", "curl: 200", *extra)


def test_land_with_an_open_task_changes_nothing(two, capsys):
    head = sha(two)
    code, out, _ = land(capsys, two)
    assert code == 1 and "R1.2" in out
    assert sha(two) == head and git(two, "status", "--porcelain", "--untracked-files=no") == ""


def test_land_moves_the_row_and_adds_the_done_line_in_one_commit(two, capsys):
    head, merge = sha(two), sha(two)
    assert run(capsys, "doing", "R1")[0] == 0
    code, out, err = land(capsys, two, "--done", f"R1.2={merge}; t exit=0")
    assert code == 0, out + err
    assert git(two, "rev-list", "--count", f"{head}..main") == "1"
    assert set(git(two, "show", "--name-only", "--format=", "main").split()) == {R1, "progress.md", DONE, OVERVIEW}
    page = on_main(two, "progress.md")
    assert [r.id for r in pi.read_index(page)] == ["R2"]
    assert row(page, "R2").tasks == "0 of 1"
    closed = pi.read_plan(on_main(two, R1))
    assert closed.meta["status"] == "done" and task(closed.text, "R1.2").state.kind == "done"
    assert f"| R1 | [Plan R1](superpowers/plans/R1.md) | {pi.today()} | {merge} | curl: 200 |" in on_main(two, DONE)
    assert "R1" not in run(capsys, "claims")[1]
    assert run(capsys, "next", "--plan")[1].startswith("R2")


def test_a_second_land_is_refused(two, capsys):
    assert land(capsys, two, "--done", f"R1.2={sha(two)}; t exit=0")[0] == 0
    head = git(two, "rev-parse", "main")
    code, out, _ = land(capsys, two)
    assert code == 1 and "R1" in out
    assert git(two, "rev-parse", "main") == head


def test_a_sha_only_on_a_feature_branch_is_refused(two, capsys):
    head = git(two, "rev-parse", "main")
    git(two, "switch", "-q", "-c", "feat")
    git(two, "commit", "-q", "--allow-empty", "-m", "work")
    merge = sha(two)
    code, out, _ = land(capsys, two, "--done", f"R1.2={merge}; t exit=0", merge=merge)
    assert code == 1 and "main" in out
    assert git(two, "rev-parse", "main") == head


def test_a_bad_done_proof_refuses_the_whole_land(two, capsys):
    head = sha(two)
    code, _, _ = land(capsys, two, "--done", "R1.2=tests passed")
    assert code == 1 and sha(two) == head


def test_a_dropped_plan_needs_every_task_dropped(two, capsys):
    head = sha(two)
    code, out, _ = run(capsys, "land", "R2", "--dropped", "not wanted")
    assert code == 1 and "R2.1" in out and sha(two) == head
    text = (two / R2).read_text().replace("| - | open |", "| - | dropped 2026-12-02 not wanted |")
    (two / R2).write_text(text)
    git(two, "commit", "-q", "-m", "drop", "--", R2)
    code, out, err = run(capsys, "land", "R2", "--dropped", "not wanted")
    assert code == 0, out + err
    assert "| dropped | not wanted |" in on_main(two, DONE)
    assert [r.id for r in pi.read_index(on_main(two, "progress.md"))] == ["R1"]


def test_a_dropped_task_on_the_done_page_does_not_satisfy_a_need(tmp_path, monkeypatch, capsys):
    done = ("| ID | Plan | Date | Merge | Live check |\n|---|---|---|---|---|\n"
            "| S.1 | [a](x.md) | 2026-12-01 | dropped | no |\n| S.2 | [b](x.md) | 2026-12-01 | abc | ok |\n")
    basic(tmp_path, monkeypatch, [("S", "-", "open")],
          {DONE: done, S: plan("S", ("S.1", "open"), ("S.2", "open"))})
    code, out, _ = run(capsys, "next", "S")
    assert code == 0 and out.startswith("S.2")


def test_land_s_moves_finished_tasks_at_fifteen(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    for key, value in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                       ("GIT_COMMITTER_NAME", "T"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(key, value)
    few = plan("S", *[("-", DAY)] * 14, ("-", "open"))
    repo = basic(tmp_path, monkeypatch, [("S", "-", "open")], {S: few})
    head = sha(repo)
    code, out, _ = run(capsys, "land", "S")
    assert code == 1 and "14" in out and sha(repo) == head
    many = plan("S", *[("-", DAY)] * 14, ("-", "dropped 2026-12-02 no"), ("S.1", "open"))
    many = many.replace(f"| {DAY} | |", f"| {DAY} | {head}; t exit=0 |")  # a done task carries its proof
    (repo / S).write_text(many)
    git(repo, "commit", "-q", "-m", "more", "--", S)
    code, out, err = run(capsys, "land", "S")
    assert code == 0, out + err
    left = pi.read_plan(on_main(repo, S))
    assert [t.id for t in left.tasks] == ["S.16"]
    assert "### Task 16:" in left.text and "### Task 1:" not in left.text and "## Global Constraints" in left.text
    finished = on_main(repo, DONE)
    assert finished.count("| S.") == 15 and "| dropped | no |" in finished
    assert row(on_main(repo, "progress.md"), "S").tasks == "0 of 1"
    assert run(capsys, "next", "S")[1].startswith("S.16")


def test_overview_lists_the_waiting_question_first(repo, capsys):
    assert run(capsys, "wait", "S.1", "--question", "Which host?", "--pick", "the pi", *WHY)[0] == 0
    code, out, err = run(capsys, "overview")
    assert code == 0, out + err
    text = on_main(repo, OVERVIEW)
    assert text.splitlines()[0] == FIRST
    assert "Which host? Pick: the pi" in text.split("## Building now")[0]
    assert all(f"[{i}](" in text for i in ("R7", "S"))


def test_overview_is_refused_on_a_plan_branch(repo, capsys):
    git(repo, "switch", "-q", "-c", "feat")
    head = git(repo, "rev-parse", "main")
    code, out, _ = run(capsys, "overview")
    assert code == 1 and "main" in out
    assert git(repo, "rev-parse", "main") == head


def test_add_rebuilds_counts_and_overview_in_its_commit(two, capsys):
    head = sha(two)
    code, out, err = run(capsys, "add", "--title", "New", "--requirement", "it works", "--task", "a :: b")
    assert code == 0, out + err
    assert git(two, "rev-list", "--count", f"{head}..main") == "1"
    assert row(on_main(two, "progress.md"), "R1").tasks == "1 of 2"
    assert "it works" not in on_main(two, "progress.md") and "R3" in on_main(two, OVERVIEW)


def handoff(item, status="open", newline="\n"):
    head = ["---", "type: handoff", *([f"item: {item}"] if item else []), f"status: {status}", "branch: main", "---"]
    return newline.join([*head, "# Handoff", "", "status: open", ""])


@pytest.mark.parametrize("how", ["done", "dropped"])
def test_land_closes_the_handoffs_of_its_plan_in_the_same_commit(two, capsys, how):
    closing = {"a.md": handoff("R1"), "crlf.md": handoff("R1", newline="\r\n")}
    kept = {"ten.md": handoff("R10"), "suffix.md": handoff("R1a"), "other.md": handoff("R2"),
            "none.md": handoff(None), "closed.md": handoff("R1", "done"), "bare.md": "# Note\n\nstatus: open\n"}
    folder = two / "docs" / "handoffs"
    folder.mkdir(parents=True)
    for name, text in {**closing, **kept}.items():
        (folder / name).write_bytes(text.encode())
    (folder / "binary.md").write_bytes(b"\xff\xfe")
    git(two, "add", "docs/handoffs")
    git(two, "commit", "-q", "-m", "handoffs")
    head = sha(two)
    if how == "done":
        code, out, err = land(capsys, two, "--done", f"R1.2={head}; t exit=0")
    else:
        (two / R1).write_text(plan("R1", *[("-", "dropped 2026-12-02 no")] * 2))
        git(two, "commit", "-q", "-m", "drop", "--", R1)
        head = sha(two)
        code, out, err = run(capsys, "land", "R1", "--dropped", "no")
    assert code == 0, out + err
    assert git(two, "rev-list", "--count", f"{head}..main") == "1"
    changed = set(git(two, "show", "--name-only", "--format=", "main").split())
    assert {f for f in changed if "handoffs" in f} == {f"docs/handoffs/{name}" for name in closing}
    for name, text in closing.items():
        assert (folder / name).read_bytes() == text.replace("status: open", "status: done", 1).encode()
    for name, text in kept.items():
        assert (folder / name).read_bytes() == text.encode()
    assert git(two, "status", "--porcelain", "--untracked-files=no") == ""


def committed_handoffs(repo, files):
    folder = repo / "docs" / "handoffs"
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (folder / name).write_bytes(text.encode())
    git(repo, "add", "docs/handoffs")
    git(repo, "commit", "-q", "-m", "handoffs")
    return folder


def test_land_changes_only_open_handoffs_and_takes_a_quoted_item(two, capsys):
    kept = {"dropped.md": handoff("R1", "dropped"), "old.md": handoff("R1", "superseded"),
            "none.md": handoff("R1").replace("status: open\nbranch", "branch")}
    closing = {"double.md": handoff('"R1"'), "single.md": handoff("'R1'")}
    folder = committed_handoffs(two, {**kept, **closing})
    code, out, err = land(capsys, two, "--done", f"R1.2={sha(two)}; t exit=0")
    assert code == 0, out + err
    for name, text in kept.items():
        assert (folder / name).read_text() == text
    for name in closing:
        assert "status: done\nbranch" in (folder / name).read_text()
    assert "not closed" not in out


def test_land_names_the_open_handoffs_that_mention_the_plan_and_stay(two, capsys):
    left = {"list.md": handoff("[R1]"), "task.md": handoff("R1.2"), "bom.md": "\ufeff" + handoff("R1"),
            "body.md": handoff("R2") + "after R1.\n"}
    others = {"ten.md": handoff("R10"), "shut.md": handoff("R2", "done") + "after R1\n"}
    folder = committed_handoffs(two, {**left, **others})
    (folder / "new.md").write_text(handoff("R1"))  # untracked
    code, out, err = land(capsys, two, "--done", f"R1.2={sha(two)}; t exit=0")
    assert code == 0, out + err
    [line] = [line for line in out.splitlines() if "not closed" in line]
    assert [name for name in [*left, "new.md", *others] if f"docs/handoffs/{name}" in line] == [*left, "new.md"]
    assert (folder / "new.md").read_text() == handoff("R1")
