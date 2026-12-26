"""orchkit layout check: which files are outside the project standard. Real temporary git repos."""

import subprocess

import pytest

from orchkit import BROKEN, OK, REPORT, USAGE, layout, layout_check
from orchkit.checks import layout as sweep_check

GOOD = "docs/handoffs/2026-12-25-next-steps.md"
BAD = "handoffs/2026-12-25-next-steps.md"


@pytest.fixture(autouse=True)
def identity(monkeypatch):
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "t")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "t@example.invalid")


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout


def write(root, rel, text="x\n", mode=None):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mode:
        path.chmod(mode)
    return path


def commit(root, message="c"):
    git(root, "add", "--all", "--", ".")
    git(root, "commit", "-q", "--allow-empty", "-m", message)


def config(migrated=None, branch="main"):
    cfg = {"project": {"integration_branch": branch}}
    if migrated is not None:
        cfg["layout"] = {"migrated": migrated}
    return cfg


@pytest.fixture
def repo(clean_env):
    """A repo on a feature branch, one commit on main."""
    root = clean_env
    git(root, "init", "-q", "-b", "main")
    write(root, "seed.txt")
    commit(root, "seed")
    git(root, "switch", "-q", "-c", "feat/x")
    return root


def find(root, everything=False, **kwargs):
    return layout_check.find(root, config(**kwargs), everything)


def paths_of(lines):
    return sorted({line.split(": ", 1)[0] for line in lines})


def old_on_main(repo, *rels):
    git(repo, "switch", "-q", "main")
    for rel in rels:
        write(repo, rel, f"# {rel}\n")
    commit(repo, "old")
    git(repo, "switch", "-q", "feat/x")
    git(repo, "merge", "-q", "main")


# --- the judged range -----------------------------------------------------

def test_a_committed_bad_file_is_reported_and_the_right_one_is_not(repo):
    write(repo, GOOD)
    write(repo, BAD)
    commit(repo)
    assert find(repo) == [f"{BAD}: belongs in docs/handoffs/; should be {GOOD}"]


def test_staged_and_untracked_files_are_judged(repo):
    write(repo, "handoffs/2026-12-25-staged.md")
    git(repo, "add", "handoffs/2026-12-25-staged.md")
    write(repo, "handoffs/2026-12-25-untracked.md")
    assert paths_of(find(repo)) == ["handoffs/2026-12-25-staged.md", "handoffs/2026-12-25-untracked.md"]


def test_an_intent_to_add_file_and_a_staged_file_gone_from_disk_are_judged(repo):
    write(repo, "handoffs/2026-12-25-ita.md")
    git(repo, "add", "-N", "handoffs/2026-12-25-ita.md")
    gone = write(repo, "handoffs/2026-12-25-gone.md")
    git(repo, "add", "handoffs/2026-12-25-gone.md")
    gone.unlink()
    assert paths_of(find(repo)) == ["handoffs/2026-12-25-gone.md", "handoffs/2026-12-25-ita.md"]


def test_an_edit_of_an_old_file_is_not_judged(repo):
    old_on_main(repo, BAD)
    write(repo, BAD, "changed\n")
    assert find(repo) == []
    commit(repo)
    assert find(repo) == []
    assert paths_of(find(repo, everything=True)) == [BAD]  # control
    assert paths_of(find(repo, migrated=True)) == [BAD]


def test_a_rename_is_judged_under_its_new_name(repo):
    old_on_main(repo, GOOD)
    (repo / "handoffs").mkdir()
    git(repo, "mv", GOOD, BAD)
    assert paths_of(find(repo)) == [BAD]
    commit(repo)
    assert paths_of(find(repo)) == [BAD]


def test_a_rename_into_place_is_fine(repo):
    old_on_main(repo, BAD)
    (repo / "docs" / "handoffs").mkdir(parents=True)
    git(repo, "mv", BAD, GOOD)
    assert find(repo) == []


def test_on_the_integration_branch_only_uncommitted_files_count(repo):
    git(repo, "switch", "-q", "main")
    write(repo, BAD)
    commit(repo)
    assert find(repo) == []
    write(repo, "handoffs/2026-12-25-new.md")
    assert paths_of(find(repo)) == ["handoffs/2026-12-25-new.md"]
    assert paths_of(find(repo, everything=True)) == ["handoffs/2026-12-25-new.md", BAD]
    assert paths_of(find(repo, migrated=True)) == ["handoffs/2026-12-25-new.md", BAD]


def test_the_base_is_origin_when_it_exists(repo):
    write(repo, BAD)
    commit(repo)
    git(repo, "branch", "-f", "main", "HEAD")  # local main already holds it, origin does not
    assert find(repo) == []  # control: without origin the local branch is the base
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")
    assert paths_of(find(repo)) == [BAD]


def test_no_integration_branch_is_an_error_unless_every_file_is_judged(repo, capsys):
    write(repo, BAD)
    commit(repo)
    write(repo, "handoffs/2026-12-25-new.md")
    with pytest.raises(layout_check.CheckError, match="trunk"):
        find(repo, branch="trunk")
    assert paths_of(find(repo, True, branch="trunk")) == ["handoffs/2026-12-25-new.md", BAD]
    assert "trunk" in capsys.readouterr().err


def test_an_empty_repo(clean_env):
    git(clean_env, "init", "-q", "-b", "main")
    assert find(clean_env) == []
    write(clean_env, GOOD)
    write(clean_env, BAD)
    assert paths_of(find(clean_env)) == [BAD]
    git(clean_env, "add", "--", BAD)
    assert paths_of(find(clean_env)) == [BAD]


def test_ignored_files_are_never_judged(repo):
    write(repo, ".gitignore", "handoffs/\n")
    write(repo, BAD)
    assert find(repo) == []
    assert find(repo, everything=True) == []


def test_awkward_names_stay_on_one_line(repo):
    write(repo, 'handoffs/2026-12-25 a "b"\nc.md')
    commit(repo)
    lines = find(repo)
    assert lines and all("\n" not in line for line in lines)
    assert lines[0].startswith('handoffs/2026-12-25 a "b"\\nc.md: ')


def test_root_may_be_a_folder_inside_the_repo(repo):
    write(repo, BAD)
    assert paths_of(find(repo / "handoffs")) == [BAD]


def test_no_right_path_says_what_is_missing(repo):
    write(repo, "handoffs/notes.md")
    lines = find(repo)
    assert lines == [
        "handoffs/notes.md: belongs in docs/handoffs/; no full path: the date is missing from the name",
        "handoffs/notes.md: the date is missing from the name",
    ]


def test_frontmatter_marks_a_loose_file(repo):
    write(repo, "docs/2026-12-25-thing.md", "---\ntype: handoff\n---\n")
    write(repo, "docs/2026-12-25-other.md", "# nothing says what it is\n")
    assert paths_of(find(repo)) == ["docs/2026-12-25-thing.md"]


# --- contracts ------------------------------------------------------------

def test_a_root_contracts_folder_of_markdown_is_judged(repo):
    write(repo, "contracts/api.md")
    commit(repo)
    assert find(repo) == ["contracts/api.md: belongs in docs/contracts/; should be docs/contracts/api.md"]


def test_a_root_contracts_folder_with_code_is_not_judged(repo):
    write(repo, "contracts/api.md")
    write(repo, "contracts/Token.sol")
    commit(repo)
    assert find(repo) == []
    assert find(repo, everything=True) == []


# --- unit folders ---------------------------------------------------------

def test_a_misplaced_topic_folder_is_one_line(repo):
    for rel in ("notes.md", "data.csv", "sources/page.html"):
        write(repo, f"research/deep/{rel}")
    commit(repo)
    line = "research/deep/: belongs in docs/research/<topic>/ (3 files); should be docs/research/deep/"
    assert find(repo) == [line]
    assert find(repo, everything=True) == [line]


def test_each_topic_folder_gets_its_own_line(repo):
    for rel in ("a/x.md", "a/y.md", "b/x.md", "b/y.md"):
        write(repo, f"research/{rel}")
    assert paths_of(find(repo)) == ["research/a/", "research/b/"]


def test_one_new_file_in_an_old_topic_folder_is_named(repo):
    old_on_main(repo, "research/deep/old.md", "research/deep/older.md")
    write(repo, "research/deep/new.md")
    assert find(repo) == [
        "research/deep/new.md: belongs in docs/research/<topic>/; should be docs/research/deep/new.md"]


def test_a_misnamed_topic_folder_is_one_line(repo):
    write(repo, "docs/research/My_Topic/a.md")
    write(repo, "docs/research/My_Topic/b.md")
    assert find(repo) == ["docs/research/My_Topic/: wrong name (2 files); should be docs/research/my-topic/"]


def test_a_misnamed_file_in_a_misplaced_folder_keeps_its_line(repo):
    write(repo, "research/deep/raw.md", "---\ntype: research\n---\n")
    write(repo, "research/deep/2026-12-25-deep.md")
    assert find(repo) == [
        "research/deep/: belongs in docs/research/<topic>/ (2 files); should be docs/research/deep/",
        "research/deep/raw.md: the date is missing from the name",
    ]


def test_a_wrong_name_is_said_once(repo):
    write(repo, "docs/handoffs/2026-12-25_Next.md")
    assert find(repo) == [
        "docs/handoffs/2026-12-25_Next.md: wrong name; should be docs/handoffs/2026-12-25-next.md"]


# --- commands -------------------------------------------------------------

@pytest.mark.parametrize("name", ["setup", "test.sh", "check-links.py", "verify-release-notes"])
def test_a_well_named_command_is_fine(repo, name):
    write(repo, f"scripts/{name}", "#!/bin/sh\n", 0o755)
    commit(repo)
    assert find(repo) == []


@pytest.mark.parametrize("name", ["doit", "check", "Check-links", "check_links.sh", "links-check", "check--links"])
def test_a_badly_named_command_is_reported(repo, name):
    write(repo, f"scripts/{name}", "#!/bin/sh\n", 0o755)
    commit(repo)
    assert paths_of(find(repo)) == [f"scripts/{name}"]


def test_an_underscored_command_gets_its_hyphenated_name(repo):
    write(repo, "scripts/check_links.sh", "#!/bin/sh\n")
    assert find(repo)[0].endswith("; should be scripts/check-links.sh")


def test_the_executable_bit_or_a_shebang_makes_a_command(repo):
    write(repo, "scripts/bitonly", "echo\n", 0o755)
    write(repo, "scripts/shebang", "#!/bin/sh\n")
    write(repo, "scripts/data.json", "{}\n")
    write(repo, "scripts/sub/deeper", "#!/bin/sh\n", 0o755)
    write(repo, "tools/elsewhere", "#!/bin/sh\n", 0o755)
    assert paths_of(find(repo)) == ["scripts/bitonly", "scripts/shebang"]  # untracked
    commit(repo)
    assert paths_of(find(repo)) == ["scripts/bitonly", "scripts/shebang"]  # tracked


def test_an_imported_module_is_not_a_command(repo):
    write(repo, "scripts/shared_util.py", "#!/usr/bin/env python3\n", 0o755)
    write(repo, "scripts/other_util.py", "#!/usr/bin/env python3\n", 0o755)
    write(repo, "scripts/run-it.py", "from shared_util import (\n    a,\n)\n# import other_util\n")
    write(repo, "broken.py", "def (:\n")
    commit(repo)
    assert paths_of(find(repo)) == ["scripts/other_util.py"]


def test_an_old_script_is_not_reported_even_with_all(repo):
    old_on_main(repo, "scripts/legacy")
    git(repo, "switch", "-q", "main")
    (repo / "scripts/legacy").chmod(0o755)
    commit(repo)
    git(repo, "switch", "-q", "feat/x")
    git(repo, "merge", "-q", "main")
    write(repo, "scripts/newone", "#!/bin/sh\n")
    commit(repo)
    assert paths_of(find(repo, everything=True)) == ["scripts/newone"]
    assert paths_of(find(repo, migrated=True)) == ["scripts/newone"]
    git(repo, "mv", "scripts/legacy", "scripts/renamed")
    (repo / "scripts/renamed").write_text("#!/bin/sh\n# legacy\n", encoding="utf-8")
    git(repo, "add", "scripts/renamed")
    assert "scripts/renamed" in paths_of(find(repo))


# --- .worktrees -----------------------------------------------------------

def test_a_root_worktrees_folder_is_reported_once(repo):
    line = layout.load().instructions["worktrees"]
    write(repo, ".worktrees/a/handoffs/x.md")
    write(repo, ".worktrees/b/y.md")
    write(repo, "sub/.worktrees/z.txt")
    assert find(repo) == [f".worktrees/: {line}"]
    commit(repo)
    git(repo, "branch", "-f", "main", "HEAD")
    assert find(repo) == [f".worktrees/: {line}"]  # tracked and old: still reported


def test_a_real_worktree_under_dot_worktrees_is_reported(repo):
    git(repo, "worktree", "add", "-q", ".worktrees/w", "-b", "w")
    assert paths_of(find(repo)) == [".worktrees/"]


def test_an_ignored_worktrees_folder_is_not_reported(repo):
    write(repo, ".gitignore", ".worktrees/\n")
    write(repo, ".worktrees/a/x.txt")
    assert find(repo) == []


# --- main -----------------------------------------------------------------

def run_main(repo, *argv, **kwargs):
    return layout_check.main(list(argv), {"cfg": config(**kwargs), "repo_root": repo, "worktree_root": repo})


def test_exit_codes(repo, capsys):
    assert run_main(repo) == OK
    assert capsys.readouterr().out == ""
    write(repo, BAD)
    assert run_main(repo) == REPORT
    assert capsys.readouterr().out == f"{BAD}: belongs in docs/handoffs/; should be {GOOD}\n"


def test_all_and_root_flags(repo, tmp_path):
    old_on_main(repo, BAD)
    assert run_main(repo) == OK
    assert run_main(repo, "--all") == REPORT
    assert run_main(repo, "check", "--all") == REPORT
    elsewhere = {"cfg": config(), "repo_root": tmp_path, "worktree_root": tmp_path}
    assert layout_check.main(["--all", "--root", str(repo)], elsewhere) == REPORT


@pytest.mark.parametrize("argv", [["--bogus"], ["--root"], ["extra"]])
def test_usage(repo, argv):
    assert run_main(repo, *argv) == USAGE


@pytest.mark.parametrize("data", ["[types", ""])
def test_a_broken_table_is_broken(repo, tmp_path, monkeypatch, capsys, data):
    path = tmp_path / "layout.toml"
    path.write_text(data, encoding="utf-8")
    monkeypatch.setattr(layout, "TABLE", path)
    assert run_main(repo) == BROKEN
    assert "BROKEN" in capsys.readouterr().err


def test_no_repository_is_broken(clean_env, capsys):
    assert run_main(clean_env) == BROKEN
    assert "BROKEN" in capsys.readouterr().err


def test_a_damaged_repository_is_broken(repo):
    write(repo, BAD)
    (repo / ".git" / "index").write_bytes(b"junk")
    assert run_main(repo) == BROKEN


# --- the sweep check ------------------------------------------------------

def test_the_sweep_check_returns_a_finding_per_line(repo):
    ctx = {"cfg": config(), "repo_root": repo}
    assert sweep_check.run(ctx) == {}
    write(repo, BAD)
    assert sweep_check.run(ctx) == {f"{BAD}: belongs in docs/handoffs/; should be {GOOD}": ""}
    assert (sweep_check.NAME, sweep_check.LABEL) == ("layout", "layout")


def test_the_sweep_check_raises_when_it_cannot_run(clean_env):
    assert sweep_check.run({"cfg": config(), "repo_root": clean_env}) == {}  # no repository: nothing to check
    (clean_env / ".git").mkdir()  # something that should be a repository and is not one
    with pytest.raises(RuntimeError):
        sweep_check.run({"cfg": config(), "repo_root": clean_env})
