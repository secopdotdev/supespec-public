"""What a reader of the pages of a fresh `progress split --fix --plan-map` sees."""
import pytest

from orchkit import progress_index as pi
from test_progress_read import git, make_repo, run

OLD = "docs/superpowers/plans/2029-01-01-old-impl.md"
ROWS = [
    ("Sign in", "The sign-in works", 'user 2029-01-02 03:29Z: "Sign in once, not twice"', "open", "-"),
    ("Cutover", "DHCP moves", "-", "user-only", "-"),
    ("Rotate", "Old secrets rotated", "-", "user-only", "-"),
    ("Approve", "You approve the table", "-", "user-only", "-"),
    ("Built one", "Built", "-", "open", "-"),
    *((f"Old {n}", "Old", "-", "open", "-") for n in range(17)),
    *((f"Later {n}", "Someday", "-", "open", "-") for n in range(17)),
]
PAGE = "\n".join([
    "# Progress", "", "## Completion log", "",
    "| Item | What must be true | Source | State | Proof |", "|---|---|---|---|---|",
    *(f"| **{name}** | {what} | {source} | {state} | {proof} |" for name, what, source, state, proof in ROWS),
    "", "## User-only steps", "",
    "Each with a pick. Two more are yours but deferred by a pick: Cutover, and part of Rotate.", ""])
MAP = "\n".join("\t".join(row) for row in [
    ("kind", "old_id", "new_plan", "state", "reason"),
    ("task", "Sign in", "P01", "kept", "wanted"),
    ("task", "Cutover", "P01", "kept", "your step"),
    ("task", "Rotate", "P01", "kept", "your step"),
    ("task", "Approve", "P01", "kept", "your step"),
    ("task", "Built one", "P01", "kept", "wanted"),
    *(("task", f"Old {n}", "P01", "done", "PR #9") for n in range(17)),
    *(("task", f"Later {n}", "-", "later", 'you, 2029-01-03: "Later, please"') for n in range(17)),
])
NAMES = "P01\tSign-in works\tEvery app signs you in.\t-\t-\n"
STATES = ("# title\tstate\tevidence\nSign in\tland\tmerged in PR #3\nBuilt one\tlater\tasked to wait\n")
CFG = '[project]\nintegration_branch = "main"\n'
OLD_PLAN = "---\ntype: plan\nstatus: draft\n---\n# Old\n"


def project(tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "repo", {"progress.md": PAGE, ".supespec/orchkit.toml": CFG, OLD: OLD_PLAN})
    monkeypatch.chdir(repo)
    for name, text in (("map.tsv", MAP), ("names.tsv", NAMES), ("states.tsv", STATES)):
        (tmp_path / name).write_text(text)
    return repo


def split(capsys, tmp_path, *more):
    return run(capsys, "split", "--fix", "--plan-map", str(tmp_path / "map.tsv"), "--names",
               str(tmp_path / "names.tsv"), *more)


@pytest.fixture
def moved(tmp_path, monkeypatch, capsys):
    repo = project(tmp_path, monkeypatch)
    code, out, err = split(capsys, tmp_path, "--states", str(tmp_path / "states.tsv"))
    assert code == 0, out + err
    return repo


def plan_files(repo):
    return {f.name: f.read_text() for f in sorted((repo / "docs/superpowers/plans").glob("*.md"))}


def task(repo, title):
    for text in plan_files(repo).values():
        for t in pi.read_plan(text).tasks:
            if f"**{title}**" in t.title:
                return t, pi.task_section(text, int(t.id.partition(".")[2]))
    raise AssertionError(title)


def test_overview_runs_on_a_split_that_is_not_committed_yet(moved, capsys):
    code, out, err = run(capsys, "overview")
    assert code == 0, out + err
    assert "not committed" in out
    assert git(moved, "rev-list", "--count", "HEAD") == "1"


def test_done_and_deferred_are_one_plan_each_and_check_passes(moved, capsys):
    names = list(plan_files(moved))
    assert len([n for n in names if "done-before" in n]) == 1
    assert len([n for n in names if "deferred-until" in n]) == 1
    code, out, err = run(capsys, "check")
    assert code == 0, out + err


def test_the_done_bundle_is_a_move_not_a_landing(moved):
    roadmap, page = (moved / "roadmap.md").read_text(), (moved / "progress.md").read_text()
    assert "0 plans done" in roadmap and "Done before the move" not in roadmap
    assert "done 0" in page
    assert "| moved |" in (moved / "docs/progress-done.md").read_text()


def test_the_states_file_overrides_and_keeps_the_evidence(moved):
    first, notes = task(moved, "Sign in")
    assert first.state.kind == "land" and "merged in PR #3" in notes
    assert task(moved, "Built one")[0].state.kind == "later"


def test_a_states_title_that_names_no_task_is_an_error(tmp_path, monkeypatch, capsys):
    repo = project(tmp_path, monkeypatch)
    (tmp_path / "states.tsv").write_text("Nobody\tland\tx\n")
    code, _out, err = split(capsys, tmp_path, "--states", str(tmp_path / "states.tsv"))
    assert code == 1 and "'Nobody'" in err
    assert git(repo, "status", "--porcelain") == ""


def test_a_pick_stated_in_prose_defers_and_a_missing_pick_says_what_to_do(moved):
    for name in ("Cutover", "Rotate"):
        found, notes = task(moved, name)
        assert found.state.kind == "later" and "deferred by a pick" in notes and "Waiting on you" not in notes
    found, notes = task(moved, "Approve")
    assert found.state.kind == "waiting"
    assert "Pick: none recorded" in notes and "none on the old page" not in notes


def test_an_old_plan_file_gets_the_header_lines_it_lacks(moved):
    text = (moved / OLD).read_text()
    assert "date: 2029-01-01\n" in text and "item: none (historical plan)\n" in text and text.endswith("# Old\n")


def test_a_plan_file_reads_as_a_plan_with_the_users_words(moved):
    files = plan_files(moved)
    main = next(t for n, t in files.items() if "sign-in-works" in n)
    assert "# Sign-in works\n" in main and "Implementation Plan" not in main
    assert '> "Sign in once, not twice" (user, 2029-01-02)' in main and "The group" not in main
    deferred = next(t for n, t in files.items() if "deferred-until" in n)
    assert deferred.count('> "Later, please" (user, 2029-01-03)') == 1
