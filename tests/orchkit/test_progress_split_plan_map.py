"""`progress split --fix --plan-map`: every row goes to the plan the map names, with the map's state."""
import pytest

from orchkit import progress_index as pi
from test_progress_read import git, make_repo, run

PAGE = """# Progress

## Completion log

| Item | What must be true | Check that proves it | Depends on | State | Proof |
|---|---|---|---|---|---|
| **Built** | The sign-in works | one sign-in | Later one, a note nobody takes | open | merged #260 |
| **Open one** | Backups run | a restore | Built | open | - |
| **Folded** | The admin is right | sign in as admin | - | open | - |
| **After folded** | Admins see it | admin page | Folded | open | - |
| **Old work** | Old | old.sh | - | open | - |
| **Not wanted** | Nobody asked | none | - | open | - |
| **Later one** | Someday | later.sh | - | open | - |

## Deferred

| Date | Idea |
|---|---|
| 2029-01-02 | A second kettle |
"""
MAP = "\n".join("\t".join(row) for row in [
    ("kind", "old_id", "new_plan", "state", "reason"),
    ("task", "Built", "P01", "kept", "live check owed"),
    ("task", "Open one", "P02", "kept", "wanted"),
    ("task", "Folded", "P02", "merged", "Open one (deployed)"),
    ("task", "After folded", "P01", "kept", "wanted"),
    ("task", "Old work", "P01", "done", "PR #9"),
    ("task", "Not wanted", "-", "dropped", "never asked"),
    ("task", "Later one", "-", "later", "put off"),
    ("task", "New rule", "P02", "kept", "asked today"),
    ("plan-file", "docs/superpowers/plans/2029-01-01-headed.md", "P01", "superseded", "moved"),
    ("plan-file", "docs/superpowers/plans/2029-01-01-bare.md", "P01", "superseded", "moved"),
])
NAMES = ("P01\tSign-in works\tEvery app signs you in.\t-\tscripts/auth.py\n"
         "P02\tBackups restored\tA restore is proven.\tP01\t-\n")
HEADED = "---\ntype: plan\ndate: 2029-01-01\nitem: none (an old lane)\nstatus: open\n---\n# Old\n"
CFG = '[project]\nintegration_branch = "main"\n'


@pytest.fixture
def moved(tmp_path, monkeypatch, capsys):
    repo = make_repo(tmp_path / "repo", {"progress.md": PAGE, ".supespec/orchkit.toml": CFG,
                                         "docs/superpowers/plans/2029-01-01-headed.md": HEADED,
                                         "docs/superpowers/plans/2029-01-01-bare.md": "# Bare\n"})
    monkeypatch.chdir(repo)
    (tmp_path / "map.tsv").write_text(MAP)
    (tmp_path / "names.tsv").write_text(NAMES)
    code, out, err = run(capsys, "split", "--fix", "--plan-map", str(tmp_path / "map.tsv"), "--names",
                         str(tmp_path / "names.tsv"))
    assert code == 0, out + err
    rows = {r.id: r for r in pi.read_index((repo / "progress.md").read_text())}
    plans = {i: (repo / r.path).read_text() for i, r in rows.items()}
    return repo, out, rows, plans


def titles(plans, ident):
    return {t.title.split("**")[1] if "**" in t.title else t.title: t for t in pi.read_plan(plans[ident]).tasks}


def test_each_row_goes_to_the_plan_the_map_names(moved):
    _repo, out, rows, plans = moved
    assert (rows["R1"].title, rows["R2"].title) == ("Sign-in works", "Backups restored")
    assert rows["R2"].needs == ["R1"] and rows["R1"].needs == []
    assert set(titles(plans, "R1")) == {"Built", "After folded"}
    assert set(titles(plans, "R2")) == {"Open one", "New rule"}
    assert "Every app signs you in." in plans["R1"] and "scripts/auth.py" in (_repo / "progress.md").read_text()
    deferred = titles(plans, "R3")
    assert {"Later one", "A second kettle (Later)"} == set(deferred)
    assert all(t.state.kind == "later" for t in deferred.values())
    assert "plan map: 1 rows folded into another task" in out


def test_the_states_follow_the_map_and_a_merged_row_is_a_note(moved):
    repo, _out, _rows, plans = moved
    first, second = titles(plans, "R1"), titles(plans, "R2")
    assert first["Built"].state.kind == "land"
    assert "- Needs on the old page: Later one, a note nobody takes" in plans["R1"]
    assert not pi.waits(first["Built"].state) and "(needs:" not in plans["R1"]
    assert "Merged in: **Folded**" in plans["R2"] and "Still to check: sign in as admin" in plans["R2"]
    # the need on the folded row would hold a task of R1 on R2, which needs R1: left out
    assert not pi.waits(first["After folded"].state)
    assert pi.waits(second["Open one"].state) == [first["Built"].id]
    done = "".join(f.read_text() for f in (repo / "docs/superpowers/plans").glob("*done-before*.md"))
    assert "done " in done and "PR #9" in done and "dropped " in done and "never asked" in done


def test_a_cut_need_is_noted_under_its_task_not_in_the_users_words(tmp_path, monkeypatch, capsys):
    page = PAGE.replace("Later one, a note nobody takes", "After folded").replace("| Folded | open |", "| Built | open |")
    repo = make_repo(tmp_path / "repo", {"progress.md": page, ".supespec/orchkit.toml": CFG})
    monkeypatch.chdir(repo)
    (tmp_path / "map.tsv").write_text(MAP)
    code, out, err = run(capsys, "split", "--fix", "--plan-map", str(tmp_path / "map.tsv"))
    assert code == 0, out + err
    first = next(r for r in pi.read_index((repo / "progress.md").read_text()) if r.id == "R1")
    requirement, notes = (repo / first.path).read_text().split("## Notes")
    assert "made a cycle" not in requirement
    assert "made a cycle" in notes


def test_a_state_note_joins_the_notes_already_under_the_task(tmp_path, monkeypatch, capsys):
    repo = make_repo(tmp_path / "repo", {"progress.md": PAGE, ".supespec/orchkit.toml": CFG})
    monkeypatch.chdir(repo)
    (tmp_path / "map.tsv").write_text(MAP)
    (tmp_path / "states.tsv").write_text("Open one\tland\tbuilt in PR 12\n")
    code, out, err = run(capsys, "split", "--fix", "--plan-map", str(tmp_path / "map.tsv"), "--states",
                         str(tmp_path / "states.tsv"))
    assert code == 0, out + err
    text = "".join(f.read_text() for f in (repo / "docs/superpowers/plans").glob("*.md"))
    section = next(s for s in text.split("\n### ") if "built in PR 12" in s)
    lines = section.strip().splitlines()
    bullets = [i for i, line in enumerate(lines) if line.startswith("- ")]
    assert len(bullets) > 1 and all(lines[i - 1] for i in bullets[1:]), section


def test_the_index_lists_plans_in_build_order(tmp_path, monkeypatch, capsys):
    repo = make_repo(tmp_path / "repo", {"progress.md": PAGE, ".supespec/orchkit.toml": CFG})
    monkeypatch.chdir(repo)
    (tmp_path / "map.tsv").write_text(MAP)
    (tmp_path / "names.tsv").write_text("P01\tSign-in works\tx\tP02\t-\nP02\tBackups restored\ty\t-\t-\n")
    code, out, err = run(capsys, "split", "--fix", "--plan-map", str(tmp_path / "map.tsv"), "--names",
                         str(tmp_path / "names.tsv"))
    assert code == 0, out + err
    ids = [r.id for r in pi.read_index((repo / "progress.md").read_text())]
    assert ids[:2] == ["R2", "R1"], ids


def test_an_old_plan_file_is_superseded_only_where_the_check_allows(moved):
    repo, *_ = moved
    headed = (repo / "docs/superpowers/plans/2029-01-01-headed.md").read_text()
    assert "status: superseded\nsuperseded_by: R1\n" in headed and headed.endswith("# Old\n")
    assert (repo / "docs/superpowers/plans/2029-01-01-bare.md").read_text() == "# Bare\n"


def test_a_row_the_map_does_not_name_stops_the_move(tmp_path, monkeypatch, capsys):
    repo = make_repo(tmp_path / "repo", {"progress.md": PAGE})
    monkeypatch.chdir(repo)
    (tmp_path / "map.tsv").write_text(MAP.replace("task\tOpen one", "task\tAnother"))
    code, _out, err = run(capsys, "split", "--fix", "--plan-map", str(tmp_path / "map.tsv"))
    assert code == 1 and "no plan for" in err and "**Open one**" in err
    assert git(repo, "status", "--porcelain") == ""
