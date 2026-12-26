"""`orchkit progress scope`: a plan is read against the user's own words before a build of it may start."""
import subprocess

import pytest

from orchkit import progress_index as pi, progress_scope as ps

from test_progress_add import new, on_main, repo, rows  # noqa: F401  (repo is a fixture)
from test_progress_read import PLANS, plan, run, write

ALL_CORE = "R8.1 core U1\nR8.2 core U1\nR8.3 core U1 needed\n"


@pytest.fixture
def made(repo, capsys, tmp_path):  # noqa: F811
    """R8 with three open tasks, and a function that records an answer."""
    assert new(capsys)[0] == 0
    path = repo / rows(repo)["R8"].path
    path.write_text(on_main(repo, rows(repo)["R8"].path) + "\n")

    def record(answer, *extra):
        file = tmp_path / "answer.txt"
        file.write_text(answer)
        return run(capsys, "scope", "R8", "--record", str(file), *extra)

    return path, record


def needs(path, *pairs):
    """Sets the Needs of tasks of the plan at `path`."""
    text = path.read_text()
    for ident, value in pairs:
        task = next(t for t in pi.read_plan(text).tasks if t.id == ident)
        text = pi.set_cells(text, task.line, {"Needs": value})
    path.write_text(text)


def tasks(path):
    return {t.id: t for t in pi.read_plan(path.read_text()).tasks}


def test_add_keeps_the_users_words_apart_from_claudes_and_names_the_next_step(repo, capsys):  # noqa: F811
    code, out, err = new(capsys, "Backups", "--requirement", "Every night.\nNo cloud.", "--proposal", "Use restic.")
    assert code == 0, out + err
    assert out.rstrip().endswith("next: `orchkit progress scope R8`, before any task gets details")
    read = pi.read_plan(on_main(repo, rows(repo)["R8"].path))
    assert ps.user_lines(read.requirement) == {
        "U1": f'"Back it up." (user, {pi.today()})', "U2": f'"Every night. No cloud." (user, {pi.today()})'}
    assert f'> P1: "Use restic." (Claude, {pi.today()})' in read.requirement


def test_a_plan_with_a_table_and_no_user_line_is_refused(repo, capsys):  # noqa: F811
    write(repo, f"{PLANS}/hand.md", plan("R9", ("-", "open")))
    code, out, _ = run(capsys, "add", "--plan", f"{PLANS}/hand.md")
    assert code == 1 and "> U1:" in out and "R9" not in rows(repo)


def test_the_prompt_holds_the_words_and_the_titles_only(made, capsys):
    path, _record = made
    path.write_text(path.read_text().replace("Done when: check 1", "Done when: check 1\n\nsecret design detail"))
    code, out, _ = run(capsys, "scope", "R8")
    assert code == 0 and '> U1: "Back it up."' in out and "- R8.2: step 2 (done when: check 2; needs: none)" in out
    assert "secret design detail" not in out and "--record" in out


def test_doing_and_next_are_refused_until_an_answer_is_recorded(made, capsys):
    path, record = made
    for args in (("doing", "R8"), ("next", "R8")):
        code, out, _ = run(capsys, *args)
        assert code == 1 and out == "progress: R8: no scope check yet; run `orchkit progress scope R8`\n"
    assert run(capsys, "claims")[1] == "progress: no claims\n"
    assert record(ALL_CORE)[0] == 0
    assert run(capsys, "next", "R8")[1].startswith("R8.1 ") and run(capsys, "doing", "R8")[0] == 0


def test_a_task_added_or_renamed_after_the_answer_is_refused_until_a_new_one(made, capsys):
    path, record = made
    record(ALL_CORE)
    path.write_text(pi.append_row(path.read_text(), pi.TASK_HEADER, ["R8.4", "more", "seen", "-", "open", ""]))
    code, out, _ = run(capsys, "doing", "R8")
    assert code == 1 and "R8.4 came after the scope check" in out
    assert record(ALL_CORE + "R8.4 core U1")[0] == 0 and run(capsys, "doing", "R8")[0] == 0
    assert path.read_text().count(f"## {ps.SECTION}") == 1
    path.write_text(path.read_text().replace("| R8.2 | step 2 |", "| R8.2 | step 2 and a dashboard |"))
    assert "R8.2 came after" in run(capsys, "doing", "R8")[1]


def test_tasks_set_aside_are_dropped_with_the_reason_and_said_under_their_heading(made, capsys):
    path, record = made
    code, out, _ = record("R8.1 core U1 it\n- `R8.2` later nobody asked\nR8.3: DROP twice\nthat is all\n", "--anyway")
    assert code == 0 and "R8.2 later  nobody asked" in out and "1 of 3 tasks stay" in out
    found = tasks(path)
    assert [found[f"R8.{n}"].state.kind for n in (1, 2, 3)] == ["open", "dropped", "dropped"]
    assert found["R8.2"].state.why == "later: not asked for (nobody asked)"
    assert "**Not built as a task:** set aside" in pi.task_section(path.read_text(), 2)
    assert "Done when: check 2" in pi.task_section(path.read_text(), 2)
    assert run(capsys, "doing", "R8")[0] == 0 and run(capsys, "check")[0] in (0, 1)


def test_a_task_marked_later_is_not_dropped_for_answering_later(made, capsys):
    path, record = made
    path.write_text(path.read_text().replace("| step 3 |", "| step 3 (Later) |"))
    code, out, err = record("R8.1 core U1\nR8.2 core U1\nR8.3 later not needed first\n")
    assert code == 0, out + err
    assert tasks(path)["R8.3"].state.kind == "open" and "kept R8.3: " in out
    assert run(capsys, "doing", "R8")[0] == 0


def test_a_fold_hands_over_its_check_and_its_needs(made, capsys):
    path, record = made
    needs(path, ("R8.3", "R8.1, R8.2"))
    assert record("R8.1 fold R8.2 same thing\nR8.2 core U1\nR8.3 core U1\n")[0] == 0
    found = tasks(path)
    assert found["R8.1"].state.why == "folded into R8.2 (same thing)"
    assert found["R8.2"].done_when == "check 2; and step 1: check 1" and found["R8.3"].needs == ["R8.2"]


@pytest.mark.parametrize("wants, answer, kept", [
    ([("R8.3", "R8.2")], "R8.1 core U1\nR8.2 later\nR8.3 core U1", "R8.2: R8.3 needs it"),
    ([("R8.3", "R8.2"), ("R8.2", "R8.1")], "R8.1 later\nR8.2 drop\nR8.3 core U1", "R8.1: R8.2 needs it"),
    ([("R8.2", "R8.1"), ("R8.3", "R8.2")], "R8.1 core U1\nR8.2 core U1\nR8.3 fold R8.1", "R8.3: folding"),
    ([], "R8.1 fold R8.2\nR8.2 fold R8.1\nR8.3 core U1", "R8.1: its fold comes back"),
])
def test_a_task_stays_when_setting_it_aside_would_break_the_plan(made, capsys, wants, answer, kept):
    path, record = made
    needs(path, *wants)
    code, out, _ = record(answer)
    assert code == 0 and f"kept {kept}" in out
    assert tasks(path)[kept[:4]].state.kind == "open" and run(capsys, "doing", "R8")[0] == 0


def test_a_fold_into_a_task_set_aside_goes_with_it(made):
    path, record = made
    assert record("R8.1 core U1\nR8.2 later\nR8.3 fold R8.2", "--anyway")[0] == 0
    assert tasks(path)["R8.3"].state.why == "later: not asked for (part of R8.2)"


@pytest.mark.parametrize("answer, said", [
    ("R8.1 core U1\nR8.2 core U1\n", "no line for R8.3"),
    ("", "no line for R8.1, R8.2, R8.3"),
    (ALL_CORE + "R8.1 later\n", "two lines for R8.1"),
    (ALL_CORE + "R8.9 later\n", "R8.9, which is not an open task"),
    (ALL_CORE.replace("R8.2 core U1", "R8.2 core U4"), "R8.2 is core but names no U line"),
    (ALL_CORE.replace("R8.2 core U1", "R8.2 core P1"), "R8.2 is core but names no U line"),
    (ALL_CORE.replace("R8.2 core U1", "R8.2 fold R8.2"), "R8.2 folds into R8.2"),
    (ALL_CORE.replace("R8.2 core U1", "R8.2 fold"), "R8.2 folds into nothing"),
])
def test_an_answer_that_cannot_be_used_changes_nothing(made, answer, said):
    path, record = made
    before = path.read_bytes()
    code, out, _ = record(answer)
    assert code == 1 and said in out and path.read_bytes() == before


def test_setting_aside_most_of_a_plan_asks_for_missing_user_words_first(made):
    path, record = made
    before = path.read_bytes()
    code, out, _ = record("R8.1 core U1\nR8.2 later\nR8.3 drop\n")
    assert code == 1 and "sets aside 2 of 3" in out and "--anyway" in out and path.read_bytes() == before


def test_the_author_keeps_a_task_only_with_the_users_words(made):
    path, record = made
    answer = "R8.1 core U1\nR8.2 later\nR8.3 core U1\n"
    for keep in ("R8.2 U1 store it twice", "R8.2 U1 it", "R8.2 U7 back it up", "R8.9 U1 back it up"):
        assert record(answer, "--keep", keep)[0] == 1
    assert record(answer, "--keep", "R8.2 U1 Back it up")[0] == 0
    assert tasks(path)["R8.2"].state.kind == "open"


def test_what_a_user_typed_stays_theirs_when_it_looks_like_a_mark(repo, capsys):  # noqa: F811
    assert new(capsys, "Backups", "--requirement", "Fix these:\nP1: login broken\nU2: export broken")[0] == 0
    read = pi.read_plan(on_main(repo, rows(repo)["R8"].path))
    assert list(ps.user_lines(read.requirement)) == ["U1", "U2"]
    assert "P1: login broken U2: export broken" in ps.user_lines(read.requirement)["U2"]


def test_a_fold_into_a_later_task_that_is_needed_after_all_is_kept_with_it(made):
    path, record = made
    needs(path, ("R8.1", "R8.2"))
    assert record("R8.1 core U1\nR8.2 later\nR8.3 fold R8.2")[0] == 0
    found = tasks(path)
    assert found["R8.2"].state.kind == "open" and found["R8.2"].done_when.endswith("and step 3: check 3")


def test_a_task_that_an_open_one_waits_for_is_kept(made, capsys):
    path, record = made
    assert run(capsys, "wait", "R8.1", "--on", "R8.2")[0] == 0
    assert "kept R8.2: R8.1 needs it" in record("R8.1 core U1\nR8.2 later\nR8.3 core U1")[1]


@pytest.mark.parametrize("wait", [("R8.2", "--on", "R8.3"), ("R8.2", "--question", "Which?", "--pick", "a", "--reason", "approval", "--tried", "x"),
                                  ("R8.1", "--on", "R8.2")])
def test_a_wait_is_not_folded_away(made, capsys, wait):
    path, record = made
    assert run(capsys, "wait", *wait)[0] == 0
    code, out, _ = record("R8.1 core U1\nR8.2 fold R8.1\nR8.3 core U1")
    assert code == 0 and "kept R8.2: it waits" in out and tasks(path)["R8.2"].state.kind != "dropped"


def test_a_note_between_the_list_lines_does_not_hide_a_new_answer(made, capsys):
    path, record = made
    record(ALL_CORE)
    path.write_text(path.read_text().replace("- R8.2 core", "a note of mine\n- R8.2 core")
                    .replace("| R8.2 | step 2 |", "| R8.2 | second step |"))
    assert run(capsys, "doing", "R8")[0] == 1
    assert record(ALL_CORE)[0] == 0 and run(capsys, "doing", "R8")[0] == 0
    assert "a note of mine" in path.read_text() and path.read_text().count("- R8.2 core") == 1


def test_the_authors_text_after_the_list_and_a_reopened_task(made):
    path, record = made
    record("R8.1 core U1\nR8.2 later\nR8.3 core U1")
    text = path.read_text().replace("### Task 1", "Read the restic docs first.\n\n### Task 1", 1)
    line = next(t.line for t in pi.read_plan(text).tasks if t.id == "R8.2")
    text = pi.set_cells(text, line, {"State": "open"}).replace("Approvals: none", "Approvals: A1")
    path.write_text(text.replace("### Task 2: step 2\n", "### Task 2: step 2\nWaiting on you: x\n"))
    assert record(ALL_CORE)[0] == 0
    assert "Read the restic docs first." in path.read_text() and "Not built" not in path.read_text()


def test_a_dead_sessions_branch_is_named_before_a_second_check(made, capsys, monkeypatch):
    path, record = made
    other = subprocess.Popen(["sleep", "60"])
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "a")
    monkeypatch.setenv("CLAUDE_PID", str(other.pid))
    before = path.read_text()
    assert record(ALL_CORE)[0] == 0 and run(capsys, "doing", "R8")[0] == 0
    other.kill()
    other.wait()
    path.write_text(before)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "b")
    code, out, _ = run(capsys, "doing", "R8")
    assert code == 1 and "no scope check yet" in out and "or go on from main at " in out


def test_line_endings_and_the_rest_of_the_file_are_kept(made, capsys):
    path, record = made
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n") + b"\r\n- a list of mine\r\n")
    record(ALL_CORE)
    once = path.read_bytes()
    record(ALL_CORE)
    assert path.read_bytes() == once and once.replace(b"\r\n", b"").count(b"\n") == 0
    assert once.endswith(b"\r\n- a list of mine\r\n") and run(capsys, "doing", "R8")[0] == 0


def test_small_changes_and_plans_from_before_the_check_are_left_alone(repo, capsys):  # noqa: F811
    write(repo, f"{PLANS}/R7.md", plan("R7", ("-", "open")))
    assert run(capsys, "doing", "R7")[0] == 0
    assert "has no U line" in run(capsys, "scope", "R7")[1]
    assert run(capsys, "add", "--small", "fix typo :: seen")[0] == 0
    assert run(capsys, "doing", "S.1")[0] == 0 and "needs no scope check" in run(capsys, "scope", "S")[1]


def test_usage(capsys, repo):  # noqa: F811
    for args in ((), ("R7", "R8"), ("R7", "--keep", "x"), ("R7", "--record"), ("R7", "--anyway"), ("R7", "--what")):
        assert run(capsys, "scope", *args)[0] == 64
