"""The current layout's pages: task-ID headings, short Task cells, no move leftovers, roadmap rows, Built counts."""
import pytest

from orchkit import classify, progress_index as pi, progress_overview as po, progress_sources

from test_progress_read import PLANS, git, make_repo, run
from test_progress_states import new_plan, pages  # noqa: F401  (a fixture)

CFG = '[project]\nintegration_branch = "main"\n'
LONG = ("Every application on the server signs a user in with one click and keeps the session for a whole "
        "working day without asking again")
SHORT = "Every application on the server signs a user in with one"


def committed(repo, rel):
    return git(repo, "show", f"main:{rel}") + "\n"


def added(repo, ident):
    rows = {r.id: r for r in pi.read_index(committed(repo, "progress.md"))}
    return rows[ident], committed(repo, rows[ident].path)


def one_plan(pages, *states):
    return pages([("R1", "-", "build")], {f"{PLANS}/R1.md": new_plan("R1", *states)})


# ---------------------------------------------------------------- 1 and 2: headings and names

def test_short_names_are_cut_at_a_word_and_keep_their_marks():
    assert pi.short_name("Backups run") == "Backups run"
    cut = pi.short_name(LONG)
    assert len(cut) <= 60 and LONG.startswith(cut + " "), cut
    marked = pi.short_name(f"Check live: {LONG} (Later)")
    assert len(marked) <= 60 and marked.startswith("Check live: Every") and marked.endswith(" (Later)")
    assert pi.short_name(f"**One admin account everywhere** {LONG}") == "One admin account everywhere"


def test_add_heads_notes_by_task_id_and_cuts_the_name(pages, capsys):
    repo = one_plan(pages, "build")
    code, out, err = run(capsys, "add", "--title", "Sign-in works", "--requirement", "make it work", "--task",
                         f"{LONG} :: one click", "--task", "Short one :: it runs")
    assert code == 0, out + err
    _row, text = added(repo, "R2")
    first, second = pi.read_plan(text).tasks
    assert first.title == SHORT and second.title == "Short one"
    assert "### R2.1\n" in text and "### R2.2" in text and "### Task" not in text
    assert text.count(LONG) == 1 and LONG in pi.task_section(text, 1)
    assert text.count("Short one") == 1


def test_a_small_task_is_headed_by_its_id(pages, capsys):
    repo = one_plan(pages, "build")
    for title in (LONG, "Bump the pin"):
        code, out, err = run(capsys, "add", "--small", f"{title} :: done")
        assert code == 0, out + err
    _row, text = added(repo, "S")
    assert "### S.1\n" in text and "### S.2" in text and "### Task" not in text
    assert text.count(LONG) == 1 and "Bump the pin" in text


def test_a_question_goes_under_the_id_heading(pages, capsys):
    repo = pages([("R1", "-", "build")], {f"{PLANS}/R1.md": new_plan("R1", "build", notes=False)})
    code, out, err = run(capsys, "wait", "R1.1", "--question", "Which?", "--pick", "a", "--reason", "sign-in",
                         "--tried", "the file")
    assert code == 0, out + err
    assert "### R1.1\nWaiting on you: Which?" in (repo / f"{PLANS}/R1.md").read_text()


@pytest.mark.parametrize("heading", ["### Task 2", "### R1.2"])
def test_every_reader_counts_either_heading(tmp_path, heading):
    text = new_plan("R1", "build", "build", notes=False) + f"### R1.1\n\none\n\n{heading}\n\ntwo\n"
    assert pi.task_section(text, 2).strip() == f"{heading}\n\ntwo"
    assert [t["id"] for t in classify.split_tasks(text)] == ["1", "2"]
    (tmp_path / "p.md").write_text(text)
    assert progress_sources._plan_info(tmp_path, "p.md", []).heading_total == 2


def test_moving_tasks_renames_their_id_headings(pages, capsys):
    text = new_plan("R1", "build", "build", "build", notes=False)
    text += "".join(f"### R1.{n}\n\nnote {n}\n\n" for n in (1, 2, 3))
    repo = pages([("R1", "-", "build")], {f"{PLANS}/R1.md": text})
    code, out, err = run(capsys, "add", "--from", "R1", "--tasks", "2", "--title", "The second part")
    assert code == 0, out + err
    _row, new = added(repo, "R1b")
    assert "### R1b.1\n\nnote 2" in new and "### R1." not in new
    _row, old = added(repo, "R1")
    assert "note 2" not in old and "### R1.3\n\nnote 3" in old


# ---------------------------------------------------------------- 2 and 3: the mover

PAGE = f"""# Progress

## Completion log

| Item | What must be true | Check that proves it | Depends on | State | Proof | Owner |
|---|---|---|---|---|---|---|
| **Sign** | {LONG} | one sign-in | - | open | - | none |
| **Said** | Ask first. user 2029-01-02: "do the backups" | a restore | - | open | - | build |
| **Gone** | Nobody asked | none | - | open | - | - |
| **Some** | Someday | later.sh | - | open | - | - |
"""
MAP = "\n".join("\t".join(row) for row in [
    ("kind", "old_id", "new_plan", "state", "reason"),
    ("task", "Sign", "P01", "kept", "your words reopen it"),
    ("task", "Said", "P02", "kept", "wanted"),
    ("task", "Gone", "-", "dropped", "never asked"),
    ("task", "Some", "-", "later", "put off"),
])


@pytest.fixture
def moved(tmp_path, monkeypatch, capsys):
    repo = make_repo(tmp_path / "repo", {"progress.md": PAGE, ".supespec/orchkit.toml": CFG})
    monkeypatch.chdir(repo)
    (tmp_path / "map.tsv").write_text(MAP)
    code, out, err = run(capsys, "split", "--fix", "--plan-map", str(tmp_path / "map.tsv"))
    assert code == 0, out + err
    rows = pi.read_index((repo / "progress.md").read_text())
    return repo, {r.id: (repo / r.path).read_text() for r in rows}, {
        f.name: f.read_text() for f in (repo / PLANS).glob("*.md")}


def test_the_mover_heads_by_task_id_and_says_a_long_name_once(moved):
    _repo, plans, _files = moved
    text = plans["R1"]
    task = pi.read_plan(text).tasks[0]
    assert len(task.title) <= 60 and task.title == "**Sign** Every application on the server signs a user in"
    assert "### R1.1\n" in text and "### Task" not in text
    assert text.count("keeps the session for a whole working day") == 1
    assert "keeps the session" in pi.task_section(text, 1)


def test_the_mover_writes_no_leftovers_and_keeps_reasons(moved):
    _repo, _plans, files = moved
    every = "".join(files.values())
    for leftover in ("Plan map", "plan map", "owner: none", "Moved from the old progress page",
                     "your words reopen it"):
        assert leftover not in every, leftover
    assert "- owner: build" in every
    assert "never asked |" in every and "- Later: put off" in every


def test_a_moved_requirement_quotes_the_user_or_says_there_is_none(moved):
    _repo, plans, _files = moved
    assert pi.read_plan(plans["R1"]).requirement == "No user request is recorded."
    assert pi.read_plan(plans["R2"]).requirement == '> "do the backups" (user, 2029-01-02)'


# ---------------------------------------------------------------- 4 and 5: the roadmap and Built

def test_each_plan_has_its_own_row_with_its_own_waits(pages, capsys):
    plans = {"R1": ("-", new_plan("R1", "build")), "R2": ("-", new_plan("R2", "land", "done 2026-12-01")),
             "R3": ("R1", new_plan("R3", "build")), "R4": ("R2", new_plan("R4", "yours"))}
    repo = pages([(i, needs, "build") for i, (needs, _t) in plans.items()],
                 {f"{PLANS}/{i}.md": text for i, (_needs, text) in plans.items()})
    code, out, err = run(capsys, "overview")
    assert code == 0, out + err
    stages = committed(repo, "roadmap.md").split("## Stages\n")[1].split("\n## ")[0]
    rows = {line.split("](")[0].split("[")[1]: line for line in stages.splitlines() if "](" in line}
    assert set(rows) == {"R1", "R2", "R3", "R4"} and len([x for x in stages.splitlines() if "](" in x]) == 4
    assert rows["R3"].endswith("waits for R1") and rows["R4"].endswith("waits for R2")
    assert "waits" not in rows["R1"] and "opens when R" not in stages
    assert "(land; built 2 of 2, done 1 of 2)" in rows["R2"]
    assert stages.index("yours when it opens, R4.1") > stages.index("[R4]")


def test_built_stands_beside_done_in_the_index(pages, capsys):
    states = ("land", "done 2026-12-01", "build")
    repo = one_plan(pages, *states)
    code, out, err = run(capsys, "add", "--title", "Another plan", "--requirement", "please", "--task", "a :: b")
    assert code == 0, out + err
    assert po.built(pi.read_plan(new_plan("R1", *states)).tasks) == "2 of 3"


@pytest.mark.parametrize("header, counts", [
    ("| ID | Plan | Needs | Touches | State | Built | Done |", "0 of 3 | 0 of 3"),
    ("| ID | Plan | Needs | Touches | State | Done |", "0 of 3"),
])
def test_both_new_index_headers_are_read_and_recounted(pages, capsys, header, counts):
    repo = one_plan(pages, "land", "done 2026-12-01", "build")
    page = "\n".join(["# Progress", "", "## Sequence to 100%", "", header, "|---" * (header.count("|") - 1) + "|",
                      f"| R1 | [Plan R1]({PLANS}/R1.md) | - | - | build | {counts} |", ""])
    (repo / "progress.md").write_text(page, encoding="utf-8", newline="\n")
    git(repo, "add", "progress.md")
    git(repo, "commit", "-q", "-m", "page", "--", "progress.md")
    assert pi.read_index(page)[0].tasks == "0 of 3"
    code, out, err = run(capsys, "overview")
    assert code == 0, out + err
    text = committed(repo, "progress.md")
    row = pi.read_index(text)[0]
    assert row.tasks == "1 of 3" and row.built == ("2 of 3" if "Built" in header else "")
    assert header in text
    code, out, err = run(capsys, "check")
    assert "stale-counts" not in out + err, out + err


def test_landing_small_tasks_keeps_their_whole_titles(pages, capsys):
    small = f"{PLANS}/small-changes.md"
    repo = pages([("S", "-", "build")], {small: new_plan("S", "build")})
    text = new_plan("S", *["done 2026-12-01"] * 15, "build", notes=False)
    text = text.replace("| done 2026-12-01 | |", f"| done 2026-12-01 | {git(repo, 'rev-parse', 'main')}; ok |")
    text = text.replace("| Step 1 of S |", f"| {pi.short_name(LONG)} |") + f"### S.1\n\nFull task: {LONG}\n"
    (repo / small).write_text(text, encoding="utf-8", newline="\n")
    page = (repo / "progress.md").read_text().replace("docs/superpowers/plans/S.md", small)
    (repo / "progress.md").write_text(page, encoding="utf-8", newline="\n")
    git(repo, "add", "progress.md", small)
    git(repo, "commit", "-q", "-m", "small", "--", "progress.md", small)
    code, out, err = run(capsys, "land", "S")
    assert code == 0, out + err
    assert f"[{LONG}](" in committed(repo, "docs/progress-done.md")
