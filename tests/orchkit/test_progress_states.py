"""The new page layouts and states: `build`, `land`, `blocked`, `yours`, `later`, `done`."""
import pytest

from orchkit import progress_index as pi

from test_progress_read import PLANS, basic, git, run
from test_progress_tick import sha

R1, R2, R3 = (f"{PLANS}/R{n}.md" for n in (1, 2, 3))
INDEX = "| ID | Plan | Needs | Touches | State | Done |"
TASKS = "| ID | Task | Check | State | Proof |"
LONG = "A plan name that is far too long to be read"


def new_plan(ident, *states, notes=True):
    rows = [f"| {ident}.{n} | Step {n} of {ident} | it works | {state} | |" for n, state in enumerate(states, 1)]
    sections = [f"### Task {n}\n" for n in range(1, len(states) + 1)] if notes else []
    return "\n".join(["---", "type: plan", "date: 2026-12-01", f"item: {ident}", "status: open", "---",
                      "## Requirement", "", '> "do the thing" (chat, 2026-12-01)', "", "## Tasks", "", TASKS,
                      "|---|---|---|---|---|", *rows, "", "## Notes", "", *sections])


def new_page(*rows):
    lines = [f"| {i} | [Plan {i}]({PLANS}/{i}.md) | {needs} | - | {state} | 0 of 1 |" for i, needs, state in rows]
    return "\n".join(["# Progress", "", "## Sequence to 100%", "", INDEX, "|---|---|---|---|---|---|", *lines, ""])


@pytest.fixture
def pages(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    for key, value in (("GIT_AUTHOR_NAME", "T"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                       ("GIT_COMMITTER_NAME", "T"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "me")
    monkeypatch.delenv("CLAUDE_PID", raising=False)

    def make(rows, files):
        repo = basic(tmp_path, monkeypatch, [("R1", "-", "open")], files)
        (repo / "progress.md").write_text(new_page(*rows), encoding="utf-8", newline="\n")
        git(repo, "commit", "-q", "-m", "new layout", "--", "progress.md")
        return repo

    return make


@pytest.mark.parametrize("cell,kind,arg", [
    ("build", "open", ""), ("land", "land", ""), ("blocked R3", "waiting", "R3"), ("blocked R3.2", "waiting", "R3.2"),
    ("yours", "waiting", "you"), ("later", "later", ""), ("done 2026-12-01", "done", "2026-12-01")])
def test_a_new_task_cell_reads_and_writes_back(cell, kind, arg):
    state = pi.parse_state(cell, new=True)
    assert (state.kind, state.arg, pi.format_state(state)) == (kind, arg, cell)


@pytest.mark.parametrize("cell", ["build", "land", "yours", "later", "blocked R3"])
def test_the_earlier_layout_refuses_a_new_word(cell):
    with pytest.raises(pi.PageError):
        pi.parse_state(cell)


@pytest.mark.parametrize("cell", ["open", "waiting you", "blocked", "blocked you"])
def test_a_new_task_cell_refuses(cell):
    with pytest.raises(pi.PageError):
        pi.parse_state(cell, new=True)


def test_a_heading_with_no_title_is_a_task_section():
    assert pi.task_section(new_plan("R1", "build", "build"), 2).strip() == "### Task 2"


def test_a_write_to_a_new_table_uses_its_words():
    text = new_plan("R1", "build")
    line = pi.read_plan(text).tasks[0].line
    assert "| yours |" in pi.set_cells(text, line, {"State": "waiting you"})
    assert "| blocked R2 |" in pi.set_cells(text, line, {"State": "waiting R2"})
    assert "| must pass |" in pi.set_cells(text, line, {"Done when": "must pass"})


def test_overview_derives_each_row_state_and_writes_the_header_block(pages, capsys):
    names = [f"R{n}" for n in range(1, 8)]
    files = {f"{PLANS}/{i}.md": new_plan(i, *states) for i, states in zip(names, [
        ("done 2026-12-01", "build"), ("build",), ("land", "yours"), ("yours", "blocked R2"), ("later", "done 2026-12-01"),
        ("done 2026-12-01",), ("blocked R2.1",)])}
    repo = pages([(i, "R1" if i == "R2" else "-", "build") for i in names], files)
    code, out, err = run(capsys, "overview")
    assert code == 0, out + err
    page = git(repo, "show", "main:progress.md")
    assert {r.id: pi.format_state(r.state) for r in pi.read_index(page)} == {
        "R1": "build", "R2": "blocked", "R3": "land", "R4": "yours", "R5": "later", "R6": "done", "R7": "blocked"}
    assert "[//]: # (orchkit:begin header)\nBranch of record: `main`\n" \
           "Plans by state: build 1, land 1, blocked 2, yours 1, later 1, done 1\n[//]: # (orchkit:end header)" in page
    assert page.index("orchkit:end header") < page.index("## Sequence to 100%")
    assert run(capsys, "overview")[0] == 0
    assert git(repo, "show", "main:progress.md").count("orchkit:begin header") == 1


def test_next_offers_only_buildable_work(pages, capsys):
    files = {R1: new_plan("R1", "land"), R2: new_plan("R2", "later"), R3: new_plan("R3", "land", "build")}
    pages([("R1", "-", "land"), ("R2", "-", "later"), ("R3", "-", "build")], files)
    code, out, _ = run(capsys, "next", "--plan", "--limit", "0")
    assert code == 0 and out.startswith("R3  build") and "R1" not in out and "R2" not in out
    code, out, _ = run(capsys, "next", "R3")
    assert code == 0 and out.startswith("R3.2 ") and "check: it works" in out
    assert run(capsys, "next", "R1")[0] == 1


def test_land_closes_a_plan_of_land_tasks_and_ticks_them(pages, capsys):
    repo = pages([("R1", "-", "land")], {R1: new_plan("R1", "done 2026-12-01", "land")})
    text = (repo / R1).read_text().replace("| done 2026-12-01 | |", f"| done 2026-12-01 | {sha(repo)}; ok |")
    (repo / R1).write_text(text, encoding="utf-8", newline="\n")
    git(repo, "commit", "-q", "-m", "proof", "--", R1)
    merge = sha(repo)
    code, out, err = run(capsys, "land", "R1", "--merge", merge, "--proof", "curl: 200")
    assert code == 0, out + err
    closed = pi.read_plan(git(repo, "show", f"main:{R1}"))
    assert [t.state.kind for t in closed.tasks] == ["done", "done"]
    assert closed.tasks[1].proof == f"{merge[:10]}; curl: 200"
    assert pi.read_index(git(repo, "show", "main:progress.md")) == []


def test_land_still_refuses_a_task_left_to_build(pages, capsys):
    repo = pages([("R1", "-", "build")], {R1: new_plan("R1", "land", "build")})
    code, out, _ = run(capsys, "land", "R1", "--merge", sha(repo), "--proof", "curl: 200")
    assert code == 1 and "R1.2" in out and "R1.1" not in out


def test_check_accepts_the_new_states_and_reports_a_long_name(pages, capsys):
    repo = pages([("R1", "-", "land")], {R1: new_plan("R1", "land")})
    code, out, _ = run(capsys, "check")
    assert code == 0, out
    page = (repo / "progress.md").read_text().replace("[Plan R1]", f"[{LONG}]")
    (repo / "progress.md").write_text(page, encoding="utf-8", newline="\n")
    code, out, _ = run(capsys, "check")
    assert code == 1 and "plan-name" in out


def test_add_writes_the_new_layout(pages, capsys):
    repo = pages([("R1", "-", "build")], {R1: new_plan("R1", "build")})
    code, out, err = run(capsys, "add", "--title", "Sign-in page draws", "--requirement", "draw it",
                         "--task", "Draw the page :: the test passes")
    assert code == 0, out + err
    page = git(repo, "show", "main:progress.md")
    added = pi.read_index(page)[-1]
    assert (added.id, pi.format_state(added.state), added.tasks) == ("R2", "build", "0 of 1")
    text = git(repo, "show", f"main:{added.path}")
    assert f"{TASKS}\n|---|---|---|---|---|\n| R2.1 | Draw the page | the test passes | build | |\n" in text
    assert text.rstrip().endswith("## Notes\n\n### R2.1")
    assert text.count("Draw the page") == 1
    code, out, err = run(capsys, "add", "--small", "Fix a typo :: it reads right")
    assert code == 0, out + err
    small = git(repo, "show", f"main:{PLANS}/small-changes.md")
    assert TASKS in small and small.count("Fix a typo") == 1


def test_add_refuses_a_name_over_40_characters(pages, capsys):
    repo = pages([("R1", "-", "build")], {R1: new_plan("R1", "build")})
    head = sha(repo)
    code, out, _ = run(capsys, "add", "--title", LONG, "--requirement", "x", "--task", "t :: d")
    assert code == 1 and "40" in out and sha(repo) == head


def test_wait_writes_the_new_words_into_plan_and_row(pages, capsys):
    repo = pages([("R1", "-", "build")], {R1: new_plan("R1", "build", notes=False)})
    code, out, err = run(capsys, "wait", "R1.1", "--question", "Which?", "--pick", "the first", "--reason", "approval",
                         "--tried", "asked")
    assert code == 0, out + err
    text = (repo / R1).read_text()
    assert "| yours |" in text and "### R1.1\nWaiting on you: Which?" in text
    assert "| yours |" in git(repo, "show", "main:progress.md")


def with_objective(text, said):
    return text.replace("## Requirement", f"## Objective\n\n{said}\n\n## Requirement")


def superseded(ident, by, *states):
    said = "status: superseded" + (f"\nsuperseded_by: {by}" if by else "")
    return new_plan(ident, *states).replace("status: open", said)


def rows_of(repo):
    return {r.id: r for r in pi.read_index(git(repo, "show", "main:progress.md"))}


def test_overview_lists_the_objective_of_each_unfinished_plan_under_the_table(pages, capsys):
    files = {R1: with_objective(new_plan("R1", "build"), "Sign-in works.\nIt is fast."),
             R2: with_objective(new_plan("R2", "done 2026-12-01"), "Old.")}
    repo = pages([("R1", "-", "build"), ("R2", "-", "build")], files)
    assert run(capsys, "overview")[0] == 0
    assert run(capsys, "overview")[0] == 0
    page = git(repo, "show", "main:progress.md")
    assert page.count("## Objectives") == 1 and "- R1: Sign-in works. It is fast." in page and "- R2:" not in page
    assert page.index("| R2 |") < page.index("## Objectives")


def test_long_objectives_keep_the_page_under_its_limit(pages, capsys):
    names = [f"R{n}" for n in range(1, 31)]
    repo = pages([(i, "-", "build") for i in names],
                 {f"{PLANS}/{i}.md": with_objective(new_plan(i, "build"), "word " * 300 + "end.") for i in names})
    assert run(capsys, "overview")[0] == 0
    page = git(repo, "show", "main:progress.md")
    assert len(page.encode()) <= 16 * 1024 and "- R30: word" in page


@pytest.mark.parametrize("said,warned", [(None, True), ("One. Two. Three.", False), ("A. B. C. D.", True)])
def test_check_reports_a_missing_or_long_objective(pages, capsys, said, warned):
    text = new_plan("R1", "build")
    pages([("R1", "-", "build")], {R1: with_objective(text, said) if said else text})
    code, out, _ = run(capsys, "check")
    assert code == 0 and ("objective: warning" in out) is warned, out


def test_add_writes_the_objective_above_the_requirement(pages, capsys):
    repo = pages([("R1", "-", "build")], {R1: new_plan("R1", "build")})
    code, out, err = run(capsys, "add", "--title", "Sign-in page draws", "--objective", "A visitor can sign in.",
                         "--requirement", "draw it", "--task", "Draw the page :: the test passes")
    assert code == 0, out + err
    text = git(repo, "show", f"main:{rows_of(repo)['R2'].path}")
    assert "## Objective\n\nA visitor can sign in.\n\n## Requirement" in text
    assert "- R2: A visitor can sign in." in git(repo, "show", "main:progress.md")


def test_classify_takes_an_untitled_heading_title_from_the_table(tmp_path, capsys):
    path = tmp_path / "plan.md"
    path.write_text(new_plan("R1", "build"))
    from orchkit import cli
    cli.main(["classify", "--plan", str(path), "--task", "1"])
    got = capsys.readouterr()
    assert "class=" in got.out and "has no title" not in got.out + got.err


def test_a_superseded_plan_is_never_offered_and_only_its_replacement_meets_a_need(pages, capsys):
    files = {R1: superseded("R1", "R2", "land", "build"), R2: new_plan("R2", "build"),
             R3: new_plan("R3", "build")}
    repo = pages([("R1", "-", "build"), ("R2", "-", "build"), ("R3", "R1", "build")], files)
    assert run(capsys, "overview")[0] == 0
    rows = rows_of(repo)
    assert {i: pi.format_state(r.state) for i, r in rows.items()} == {
        "R1": "superseded R2", "R2": "build", "R3": "blocked"}
    assert rows["R1"].tasks == "-"
    page = git(repo, "show", "main:progress.md")
    assert "build 1, land 0, blocked 1, yours 0, later 0, done 0, superseded 1" in page and "- R1:" not in page
    code, out, _ = run(capsys, "next", "--plan", "--limit", "0")
    assert code == 0 and out.startswith("R2 ") and "R1" not in out and "R3" not in out
    assert run(capsys, "next", "R1")[0] == 1
    assert run(capsys, "doing", "R1")[0] == 1
    assert run(capsys, "land", "R1", "--merge", sha(repo), "--proof", "curl: 200")[0] == 1
    code, out, _ = run(capsys, "check")
    assert code == 0, out


def test_a_need_on_a_superseded_plan_is_met_when_the_replacement_is_done(pages, capsys):
    files = {R1: superseded("R1", "R2", "build"), R2: new_plan("R2", "done 2026-12-01"), R3: new_plan("R3", "build")}
    repo = pages([("R1", "-", "build"), ("R2", "-", "build"), ("R3", "R1", "build")], files)
    assert run(capsys, "overview")[0] == 0
    assert pi.format_state(rows_of(repo)["R3"].state) == "build"
    code, out, _ = run(capsys, "next", "--plan", "--limit", "0")
    assert code == 0 and out.startswith("R3 "), out


@pytest.mark.parametrize("by", ["", "R9"])
def test_check_fails_when_the_replacing_plan_is_absent(pages, capsys, by):
    pages([("R1", "-", "build")], {R1: superseded("R1", by, "build")})
    code, out, _ = run(capsys, "check")
    assert code == 1 and "superseded-by" in out, out
