"""`orchkit new`: one file, in the table's place and under its name, never over anything."""

import datetime
import time
import os
import subprocess

import pytest
from orchkit import BROKEN, OK, REPORT, USAGE, layout, layout_new

NOON = datetime.datetime(2026, 12, 25, 18, 0, tzinfo=datetime.UTC).timestamp()
BLANK_ITEM = "item: none (<reason to fill in>)\n"


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setenv("ORCHKIT_NOW", str(NOON))
    for key in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(key, "T")
    for key in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(key, "t@example.com")


def git(root, *args):
    subprocess.run(["git", "-c", "commit.gpgsign=false", *args], cwd=root, check=True, capture_output=True)


def put(root, rel, text="x\n"):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def commit(root):
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "c")


@pytest.fixture
def repo(clean_env):
    git(clean_env, "init", "-q", "-b", "main")
    put(clean_env, "README.md")
    commit(clean_env)
    return clean_env


def run(root, *argv):
    cfg = {"project": {"integration_branch": "main"}, "progress": {"page": "progress.md"}}
    return layout_new.main(list(argv), {"cfg": cfg, "repo_root": root, "worktree_root": root})


def files(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if ".git" not in p.parts and not p.is_dir())


# --- what is made ----------------------------------------------------------

def test_handoff_is_created_from_its_template_and_its_path_printed(repo, capsys):
    assert run(repo, "handoff", "the", "Ledger:", "rollout") == OK
    out = capsys.readouterr()
    rel = "docs/handoffs/2026-12-25-the-ledger-rollout.md"
    assert out.out == rel + "\n"
    text = (repo / rel).read_text()
    assert "# The Ledger: rollout" in text
    assert "date: 2026-12-25\n" in text and BLANK_ITEM in text
    assert "{{" not in text


def test_item_is_filled_in_and_placeholders_in_the_topic_stay_as_typed(repo):
    assert run(repo, "rca", "a {{DATE}} bug", "--item", "R25.2") == OK
    text = (repo / "docs/rca/2026-12-25-a-date-bug.md").read_text()
    assert "item: R25.2\n" in text and "# A {{DATE}} bug" in text


@pytest.mark.parametrize("kind", ["plan", "design", "review", "research", "rca", "acceptance", "finding",
                                  "decision", "handoff", "ledger", "rulings", "contract"])
def test_every_creatable_type_lands_where_the_table_says(repo, capsys, kind):
    assert run(repo, kind, "some topic") == OK
    rel = capsys.readouterr().out.strip()
    table = layout.load()
    text = (repo / rel).read_text()
    assert layout.classify(table, rel, text) == kind
    assert layout.problems(table, rel, text) == []
    assert text.startswith("---\n") and f"type: {kind}\n" in text and "Some topic" in text
    assert "{{" not in text


def test_parent_folders_are_made_and_a_folder_outside_git_works(clean_env):
    assert run(clean_env, "finding", "slow tests") == OK
    assert files(clean_env) == ["docs/findings/slow-tests.md"]


def test_root_option(repo, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    assert run(repo, "finding", "x y", "--root", str(other)) == OK
    assert files(other) == ["docs/findings/x-y.md"] and files(repo) == ["README.md"]


def test_dry_run_prints_and_creates_nothing(repo, capsys):
    assert run(repo, "finding", "quiet", "--dry-run") == OK
    assert capsys.readouterr().out == "docs/findings/quiet.md\n"
    assert not (repo / "docs").exists()


@pytest.fixture
def zone(monkeypatch):
    def use(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()
    yield use
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("name, day", [("America/Chicago", "2026-12-25"), ("Pacific/Auckland", "2026-12-26")])
def test_the_date_is_the_local_date_near_midnight(repo, monkeypatch, zone, name, day):
    zone(name)
    when = datetime.datetime(2026, 12, 26, 5, 59, tzinfo=datetime.UTC).timestamp()
    monkeypatch.setenv("ORCHKIT_NOW", str(when))
    assert run(repo, "handoff", "night") == OK
    assert f"date: {day}\n" in (repo / f"docs/handoffs/{day}-night.md").read_text()


# --- research folders ------------------------------------------------------

def test_folder_puts_research_in_an_existing_topic_folder(repo):
    (repo / "docs/research/routing").mkdir(parents=True)
    assert run(repo, "research", "second look", "--folder", "routing") == OK
    assert (repo / "docs/research/routing/2026-12-25-second-look.md").is_file()


def test_folder_that_does_not_exist_or_type_without_folders(repo, capsys):
    assert run(repo, "research", "a", "--folder", "nowhere") == USAGE
    assert run(repo, "handoff", "a", "--folder", "x") == USAGE
    assert files(repo) == ["README.md"]


# --- wrong input -----------------------------------------------------------

@pytest.mark.parametrize("argv", [
    [], ["handoff"], ["nonsense", "a"], ["handoff", "!!!"], ["handoff", ""], ["handoff", "a", "--item"],
    ["handoff", "a", "--bogus"], ["handoff", "a", "--item", "R1\nstatus: done"], ["handoff", "a\nb"],
    ["handoff", "a", "--root", "no-such-folder"], ["handoff", "a", "--folder"],
])
def test_wrong_input_is_usage_and_creates_nothing(repo, capsys, argv):
    assert run(repo, *argv) == USAGE
    assert capsys.readouterr().out == ""
    assert files(repo) == ["README.md"]


def test_unknown_type_lists_the_valid_ones(repo, capsys):
    assert run(repo, "memo", "a") == USAGE
    err = capsys.readouterr().err
    assert "handoff" in err and "decision" in err and "constitution" not in err


@pytest.mark.parametrize("kind, command", [("spec", "/speckit-specify"), ("constitution", "/speckit-constitution")])
def test_spec_kit_types_are_refused_with_its_command(repo, capsys, kind, command):
    assert run(repo, kind, "a") == USAGE
    assert command in capsys.readouterr().err
    assert files(repo) == ["README.md"]


def test_a_broken_table_is_exit_2(repo, monkeypatch, tmp_path):
    monkeypatch.setattr(layout, "TABLE", tmp_path / "missing.toml")
    assert run(repo, "handoff", "a") == BROKEN
    assert files(repo) == ["README.md"]


# --- collisions and unsafe places ------------------------------------------

def test_an_existing_path_is_exit_1_and_unchanged(repo, capsys):
    path = put(repo, "docs/findings/a.md", "mine\n")
    assert run(repo, "finding", "a") == REPORT
    assert run(repo, "finding", "a", "--dry-run") == REPORT
    assert path.read_text() == "mine\n" and capsys.readouterr().out == ""


def test_a_dangling_link_at_the_target_is_not_written_through(repo, tmp_path):
    (repo / "docs/findings").mkdir(parents=True)
    (repo / "docs/findings/a.md").symlink_to(tmp_path / "victim")
    assert run(repo, "finding", "a") == REPORT
    assert not (tmp_path / "victim").exists()


@pytest.mark.parametrize("link", ["docs", "docs/findings"])
def test_a_parent_link_leaving_the_root_is_refused(repo, tmp_path, link):
    outside = tmp_path / "outside"
    outside.mkdir()
    (repo / link).parent.mkdir(parents=True, exist_ok=True)
    (repo / link).symlink_to(outside)
    assert run(repo, "finding", "a") == REPORT
    assert list(outside.iterdir()) == []


def test_a_parent_link_inside_the_root_is_allowed(repo):
    (repo / "real").mkdir()
    (repo / "docs").symlink_to(repo / "real")
    assert run(repo, "finding", "a") == OK
    assert (repo / "real/findings/a.md").is_file()


def test_a_file_where_a_folder_belongs_is_exit_2(repo):
    put(repo, "docs")
    assert run(repo, "finding", "a") == BROKEN


def test_a_failed_write_leaves_no_file(repo, monkeypatch):
    def full(*_args):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(os, "write", full)
    assert run(repo, "finding", "a") == BROKEN
    monkeypatch.undo()
    assert not (repo / "docs/findings/a.md").exists()


# --- decision numbers ------------------------------------------------------

def numbered(repo, capsys, *argv):
    assert run(repo, "decision", "next one", *argv) == OK
    return capsys.readouterr().out.strip().rsplit("/", 1)[1].split("-")[0]


def test_first_decision_is_0001(repo, capsys):
    assert numbered(repo, capsys) == "0001"
    assert "# 0001 Next one" in (repo / "docs/decisions/0001-next-one.md").read_text()


def test_one_above_the_folder_ignoring_dated_names(repo, capsys):
    put(repo, "docs/decisions/0004-a.md")
    put(repo, "docs/decisions/2026-12-01-notes.md")
    assert numbered(repo, capsys) == "0005"


def test_a_number_taken_only_on_the_integration_branch(repo, capsys):
    put(repo, "docs/decisions/0007-there.md")
    commit(repo)
    git(repo, "checkout", "-q", "-b", "work")
    git(repo, "rm", "-q", "docs/decisions/0007-there.md")
    git(repo, "commit", "-q", "-m", "gone")
    assert numbered(repo, capsys) == "0008"


@pytest.mark.parametrize("ref", ["refs/heads/main", "refs/remotes/origin/main"])
def test_a_number_only_on_one_integration_ref(repo, capsys, ref):
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "checkout", "-q", "-b", "work")
    git(repo, "checkout", "-q", "-b", "scratch")
    put(repo, "docs/decisions/0009-there.md")
    commit(repo)
    git(repo, "update-ref", ref, "HEAD")
    git(repo, "checkout", "-q", "work")
    assert not (repo / "docs/decisions/0009-there.md").exists()
    assert numbered(repo, capsys) == "0010"


def test_a_number_only_in_the_reserved_list_on_origin(repo, capsys):
    git(repo, "checkout", "-q", "-b", "scratch")
    put(repo, "docs/decisions/RESERVED.tsv", "0031\tsomeone\n")
    commit(repo)
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "checkout", "-q", "main")
    assert not (repo / "docs/decisions").exists()
    assert numbered(repo, capsys) == "0032"


def test_the_default_item_leaves_an_id_to_fill_in_the_plan_task_row(repo):
    assert run(repo, "plan", "a") == OK
    text = (repo / "docs/superpowers/plans/2026-12-25-a.md").read_text()
    assert "\n| <ID>.1 |" in text and BLANK_ITEM in text
    assert run(repo, "plan", "b", "--item", "R7") == OK
    assert "\n| R7.1 |" in (repo / "docs/superpowers/plans/2026-12-25-b.md").read_text()


def test_reserved_numbers_in_the_folder_and_on_the_branch(repo, capsys):
    put(repo, "docs/decisions/RESERVED.tsv", "number\twho\n0012\tbranch-a\n")
    commit(repo)
    put(repo, "docs/decisions/RESERVED.tsv", "# held\n0003\tx\n")
    assert numbered(repo, capsys) == "0013"
    put(repo, "docs/decisions/RESERVED.tsv", "20\ty\n")
    assert numbered(repo, capsys) == "0021"


@pytest.mark.parametrize("branch", [None, "trunk"])
def test_no_commits_or_no_such_branch_uses_the_folder_with_a_note(clean_env, capsys, branch):
    git(clean_env, "init", "-q", "-b", branch or "main")
    put(clean_env, "docs/decisions/0002-a.md")
    if branch:
        commit(clean_env)
    assert run(clean_env, "decision", "b") == OK
    out = capsys.readouterr()
    assert out.out == "docs/decisions/0003-b.md\n" and "main" in out.err


def test_git_failing_is_exit_2(clean_env, capsys):
    assert run(clean_env, "decision", "b") == BROKEN
    assert files(clean_env) == []


# --- the split page --------------------------------------------------------

def test_a_plan_on_a_split_page_prints_the_add_line(repo, capsys):
    from orchkit import progress_index
    head = progress_index.INDEX_HEADER
    row, rule = "| " + " | ".join(head) + " |", "|---" * len(head) + "|"
    put(repo, "progress.md", f"## {progress_index.INDEX_SECTION}\n{row}\n{rule}\n")
    assert run(repo, "plan", "new thing") == OK
    out = capsys.readouterr()
    rel = "docs/superpowers/plans/2026-12-25-new-thing.md"
    assert out.out == rel + "\n" and f"orchkit progress add --plan {rel}" in out.err


def test_no_add_line_without_a_split_page(repo, capsys):
    assert run(repo, "plan", "new thing") == OK
    assert "progress add" not in capsys.readouterr().err


@pytest.mark.parametrize("old", ["adr", "docs/adr", "docs/adrs", "decisions"])
def test_a_number_in_an_old_decision_place_is_taken(repo, capsys, old):
    put(repo, f"{old}/0007-x.md")
    (repo / "docs/decisions").mkdir(parents=True, exist_ok=True)
    assert numbered(repo, capsys, "--dry-run") == "0008"


def test_a_number_in_an_old_place_only_on_the_integration_branch_is_taken(repo, capsys):
    put(repo, "docs/adr/0007-x.md")
    put(repo, "adr/RESERVED.tsv", "0011\tbranch-a\n")
    commit(repo)
    git(repo, "checkout", "-q", "-b", "work")
    git(repo, "rm", "-q", "adr/RESERVED.tsv")
    git(repo, "commit", "-q", "-m", "gone")
    assert numbered(repo, capsys) == "0012"
