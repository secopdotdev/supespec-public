"""`progress split --fix` writes the current layout: names, picks, text once, header, built work, sections; and the
`blocked A, B` state it needs."""
import re

import pytest

from orchkit import progress_index as pi, progress_read as pr
from test_progress_read import make_repo, run

PAGE = """# Progress

**Completion: 3 of 9 items done** (open 6)
**Goal:** Everything works.

[//]: # (orchkit:begin header)

- Plans merged: 7/94
- Refreshed: 2026-12-23 (a109231)

[//]: # (orchkit:end header)

## Completion log

### 1. Production works and is current for absolutely everyone involved

| Item | What must be true | Check that proves it | Depends on | State | Proof |
|---|---|---|---|---|---|
| **Alpha** | Alpha serves the pages | alpha.sh exit 0 | - | open | - |
| **Beta** | Beta keeps the records | beta.sh exit 0 | - | open | - |
| **Merged one** | The sign-in works | one sign-in | - | open | merged #260, live check owed |
| **Queued one** | The lease holds | lease test | - | open | built, queued for merge: PR #286 |
| **Half one** | Both readers parse | tests pass | - | open | partly built, queued in PR #293 (two readers) |
| **Not one** | Files are split | tests pass | - | open | refactor/file-splits not built |
| **Red one** | The matrix is green | matrix run | - | open | wave 2 run (546 green, 129 red) on PR #284, unmerged |

### 2. Apps

| Item | What must be true | Check that proves it | Depends on | State | Proof |
|---|---|---|---|---|---|
| **Gamma** | Gamma joins both | gamma.sh | **Alpha**, **Beta**, Delta | open | - |
| **Delta** | Delta stands alone | delta.sh | - | open | - |
| **Signing key** | A signing key exists | port is active | - | user-only | approved |

## User-only steps

Each with a recommended pick.

1. **Backup stored.** Done 2026-12-22.
2. **Signing key.** Pick: make the new key after the upgrade.
"""


@pytest.fixture
def proj(tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "repo", {"progress.md": PAGE})
    monkeypatch.chdir(repo)
    return repo


@pytest.fixture
def mover(proj, capsys):
    def split(*extra):
        code, _out, err = run(capsys, "split", "--fix", *extra)
        assert code == 0, err
        index = (proj / "progress.md").read_text()
        plans = {r.title: (proj / r.path).read_text() for r in pi.read_index(index)}
        return index, plans, {t.title: t for text in plans.values() for t in pi.read_plan(text).tasks}
    return split


def one(tasks, word):
    return next(t for title, t in tasks.items() if word in title)


def test_new_layout_headers_objective_and_notes(mover):
    index, plans, _tasks = mover()
    assert pi._find_table(index, pi.INDEX_HEADER).header == pi.NEW_INDEX_HEADER
    for text in plans.values():
        assert pi._find_table(text, pi.TASK_HEADER).header == pi.NEW_TASK_HEADER
        assert pi.objective(text)
        assert re.search(r"\n## Notes\n\n### R\d+\.1\n", text)


def test_names_are_cut_at_a_word_and_can_be_named(mover):
    index, _plans, _tasks = mover()
    names = [r.title for r in pi.read_index(index)]
    assert names == ["Production works and is current for", "Apps"]
    assert all(len(n) <= pi.MAX_NAME for n in names)


def test_names_file_overrides_name_and_objective(mover, tmp_path):
    names = tmp_path / "names.tsv"
    names.write_text("1. Production works and is current for absolutely everyone involved\tProduction is current\t"
                     "Prod runs the latest code.\nR2\tApps work\n")
    index, plans, _tasks = mover("--names", str(names))
    assert [r.title for r in pi.read_index(index)] == ["Production is current", "Apps work"]
    assert pi.objective(plans["Production is current"]) == "Prod runs the latest code."


@pytest.mark.parametrize("line", ["Apps\t" + "x" * 41, "No such section\tName"])
def test_a_bad_names_file_is_refused(proj, capsys, tmp_path, line):
    names = tmp_path / "names.tsv"
    names.write_text(line + "\n")
    assert run(capsys, "split", "--fix", "--names", str(names))[0] == 1
    assert (proj / "progress.md").read_text() == PAGE


def test_a_pick_is_found_in_user_only_steps_by_the_bold_name(mover):
    _index, plans, tasks = mover()
    task = one(tasks, "Signing key")
    notes = pi.task_section(plans["Apps"], int(task.id.partition(".")[2]))
    assert "Pick: make the new key after the upgrade." in notes
    assert "none on the old page" not in notes


def test_task_text_stands_once_in_the_table(mover):
    _index, plans, tasks = mover()
    for text in plans.values():
        for t in pi.read_plan(text).tasks:
            words = t.title.partition("** ")[2]
            assert words and text.count(words) == 1, words
    assert one(tasks, "Alpha serves").done_when == "alpha.sh exit 0"


def test_stale_header_and_completion_lines_are_not_copied(mover):
    index, _plans, _tasks = mover()
    assert "**Goal:** Everything works." in index
    for stale in ("Completion:", "Plans merged", "Refreshed", "a109231"):
        assert stale not in index


@pytest.mark.parametrize("name,word", [("Merged one", "land"), ("Queued one", "land"), ("Half one", "build"),
                                       ("Not one", "build"), ("Red one", "build"), ("Alpha", "build")])
def test_built_work_is_land_and_unbuilt_is_not(mover, name, word):
    _index, _plans, tasks = mover()
    task = one(tasks, f"**{name}**")
    assert pi.format_state(task.state) == word
    assert task.done_when in ("alpha.sh exit 0", "one sign-in", "lease test", "tests pass", "matrix run")


def test_plans_are_sections_and_needs_are_every_blocking_task(mover):
    index, plans, tasks = mover()
    assert not [r for r in pi.read_index(index) if "wave" in r.title.lower() or "," in r.title]
    gamma, alpha, beta, delta = (one(tasks, f"**{n}**") for n in ("Gamma", "Alpha", "Beta", "Delta"))
    assert pi.format_state(gamma.state) == f"blocked {alpha.id}, {beta.id}, {delta.id}"
    assert "Gamma" not in plans["Production works and is current for"]


def test_an_existing_plan_file_that_takes_rows_gets_an_objective(tmp_path, monkeypatch, capsys):
    held = "# Old lane\n\nWhy it exists.\n\n## Scope\n\nAll of `docs/superpowers/plans/2029-01-01-lane.md`.\n"
    page = ("# P\n\n## Work\n\n| Item | What | State |\n|---|---|---|\n"
            "| **One** | see docs/superpowers/plans/2029-01-01-lane.md | open |\n")
    repo = make_repo(tmp_path / "repo", {"progress.md": page, "docs/superpowers/plans/2029-01-01-lane.md": held})
    monkeypatch.chdir(repo)
    code, out, err = run(capsys, "split")
    assert code == 0, out + err
    said = (repo / "docs/superpowers/plans/2029-01-01-lane.md").read_text()
    assert "## Objective\n\nFinish the open work of `Work` on the old page.\n\n## " in said, said


def test_a_section_headed_later_is_written_later(tmp_path, monkeypatch, capsys):
    repo = make_repo(tmp_path / "repo", {"progress.md": "# P\n\n## Later: remote tools\n\n- [ ] a relay\n"})
    monkeypatch.chdir(repo)
    code, out, err = run(capsys, "split", "--section", "Later: remote tools=open")
    assert code == 0, out + err
    said = "".join(f.read_text() for f in (repo / "docs/superpowers/plans").glob("*.md"))
    assert "| later |" in said, said
