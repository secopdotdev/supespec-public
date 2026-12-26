"""`orchkit layout migrate` on real temporary git repositories."""

import json
import os
import signal
import subprocess
import tomllib

import pytest

from orchkit import BROKEN, OK, REPORT, USAGE, layout_check, layout_migrate

DATE = "2026-03-04"


@pytest.fixture(autouse=True)
def identity(monkeypatch):
    """`--commit` uses the identity git already has."""
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "t")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "t@example.invalid")


def git(root, *args, when=DATE):
    env = dict(os.environ, GIT_AUTHOR_DATE=f"{when}T18:00:00+00:00", GIT_COMMITTER_DATE=f"{when}T18:00:00+00:00",
               GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.invalid", GIT_CONFIG_GLOBAL="/dev/null")
    out = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=root, env=env, capture_output=True,
                         text=True, check=True)
    return out.stdout


def put(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode())


def repo(tmp_path, files, branch="work"):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    for rel, text in files.items():
        put(root, rel, text)
    git(root, "add", "-f", "--", *files)
    git(root, "commit", "-q", "-m", "first")
    git(root, "switch", "-q", "-c", branch)
    return root


def run(root, *args):
    return layout_migrate.main(["--root", str(root), *args], {})


def report(root, capsys, *args):
    capsys.readouterr()
    code = run(root, "--json", *args)
    out = capsys.readouterr()
    assert out.out, out.err
    return code, json.loads(out.out)


def moves(data):
    return dict((old, new) for old, new, _ in data["moves"])


def unplaced(data):
    return dict(data["unplaced"])


def status(root):
    return git(root, "status", "--porcelain", "--untracked-files=all")


def read(root, rel):
    return (root / rel).read_bytes().decode()


def snapshot(root):
    return {str(p.relative_to(root)): (p.read_bytes(), p.stat().st_mode)
            for p in root.rglob("*") if p.is_file() and ".git" not in p.relative_to(root).parts}


BASE = {
    "docs/plans/2026-01-02-alpha.md": "# Alpha\n\n- [ ] one\n- [x] two\nSee [beta](beta.md#part) and [readme](../../README.md).\n" + "A line that stays as it is.\n" * 8,
    "docs/plans/beta.md": "---\ndate: 2026-02-03\n---\n# Beta\n",
    "research/speed/notes.md": "# Speed\n\n![chart](chart.png) [plan](../../docs/plans/beta.md)\n",
    "research/speed/chart.png": b"\x89PNG\0\0",
    "research/speed/sources/raw.txt": "captured research/speed/notes.md\n",
    "research/cost.md": "# Cost\n",
    "README.md": "[a](docs/plans/2026-01-02-alpha.md) [s](research/speed/notes.md) [r](research/)\n",
    "CLAUDE.md": "Plans live in docs/plans/, research in research/.\nNot myresearch/ or docs/research/.\n",
    "scripts/run": "#!/bin/sh\ncat docs/plans/beta.md ./docs/plans/2026-01-02-alpha.md\n# see docs/plans/*.md\n",
    ".github/workflows/ci.yml": "paths: ['research/speed/notes.md']\n",
    "tests/test_a.py": "# PLAN = root / 'docs' / 'plans'\n",
}


def test_dry_run_changes_nothing_and_reports(tmp_path, capsys):
    root = repo(tmp_path, BASE)
    code, data = report(root, capsys)
    assert code == OK and status(root) == ""
    got = moves(data)
    assert got["docs/plans/2026-01-02-alpha.md"] == "docs/superpowers/plans/2026-01-02-alpha.md"
    assert got["docs/plans/beta.md"] == "docs/superpowers/plans/2026-02-03-beta.md"
    assert got["research/speed/sources/raw.txt"] == "docs/research/speed/sources/raw.txt"
    assert got["research/cost.md"] == f"docs/research/cost/{DATE}-cost.md"
    assert data["counts"]["before"] == data["counts"]["after"]
    assert data["broken"] == []
    assert any(line.startswith("tests/test_a.py:1:") for line in data["check_by_hand"])
    assert any(line.startswith("scripts/run:3:") for line in data["check_by_hand"])


def test_apply_moves_rewrites_keeps_history_and_is_stable(tmp_path, capsys):
    root = repo(tmp_path, BASE)
    os.chmod(root / "scripts/run", 0o755)
    git(root, "commit", "-q", "-m", "mode", "--", "scripts/run")
    code, data = report(root, capsys, "--apply")
    assert code == OK, data
    assert read(root, "CLAUDE.md") == ("Plans live in docs/superpowers/plans/, research in docs/research/.\n"
                                       "Not myresearch/ or docs/research/.\n")
    assert "cat docs/superpowers/plans/2026-02-03-beta.md ./docs/superpowers/plans/2026-01-02-alpha.md\n" in read(root, "scripts/run")
    assert "# see docs/plans/*.md" in read(root, "scripts/run")  # a glob is left for a person
    assert os.access(root / "scripts/run", os.X_OK)
    assert "[beta](2026-02-03-beta.md#part)" in read(root, "docs/superpowers/plans/2026-01-02-alpha.md")
    assert "[readme](../../../README.md)" in read(root, "docs/superpowers/plans/2026-01-02-alpha.md")
    assert "(../../superpowers/plans/2026-02-03-beta.md)" in read(root, "docs/research/speed/notes.md")
    assert "![chart](chart.png)" in read(root, "docs/research/speed/notes.md")
    assert read(root, "docs/research/speed/sources/raw.txt") == "captured research/speed/notes.md\n"
    assert read(root, ".github/workflows/ci.yml") == "paths: ['docs/research/speed/notes.md']\n"
    assert "migrated = true" in read(root, ".supespec/orchkit.toml")
    assert data["counts"]["before"] == data["counts"]["after"]
    git(root, "commit", "-q", "-m", "moved")
    log = git(root, "log", "--follow", "--format=%s", "--", "docs/superpowers/plans/2026-01-02-alpha.md")
    assert log.split()[-1] == "first"
    assert status(root) == ""
    code, again = report(root, capsys, "--apply")
    assert code == OK and again["moves"] == [] and again["edits"] == {} and status(root) == ""


@pytest.mark.parametrize("error", [OSError("disk full"), KeyboardInterrupt(), signal.SIGTERM])
def test_a_failure_half_way_restores_the_tree(tmp_path, monkeypatch, capsys, error):
    root = repo(tmp_path, {**BASE, ".supespec/orchkit.toml": "# mine\n"})
    before, head = snapshot(root), git(root, "rev-parse", "HEAD")
    real, calls = layout_migrate._write, []

    def failing(path, data):
        calls.append(path)
        if len(calls) == 3:
            if error == signal.SIGTERM:
                os.kill(os.getpid(), error)
            raise error
        real(path, data)

    monkeypatch.setattr(layout_migrate, "_write", failing)
    if not isinstance(error, OSError):
        with pytest.raises(KeyboardInterrupt):
            run(root, "--apply")
    else:
        assert run(root, "--apply") == REPORT
    assert snapshot(root) == before
    assert status(root) == "" and git(root, "rev-parse", "HEAD") == head
    assert not (root / "docs/superpowers").exists() and not (root / "docs/research").exists()


def test_refusals(tmp_path, capsys):
    root = repo(tmp_path, BASE)
    put(root, "new.txt", "x")
    assert run(root, "--apply") == USAGE
    (root / "new.txt").unlink()
    git(root, "switch", "-q", "main")
    assert run(root, "--apply") == USAGE
    git(root, "switch", "-q", "work")
    put(tmp_path, "map.tsv", "nothing/here.md\tkeep\n")
    assert run(root, "--map", str(tmp_path / "map.tsv")) == USAGE
    put(tmp_path, "map.tsv", "research/cost.md\t../out.md\n")
    assert run(root, "--map", str(tmp_path / "map.tsv")) == USAGE
    assert run(root, "--bogus") == USAGE
    assert run(tmp_path, "--apply") == BROKEN
    assert status(root) == ""


def test_collisions_and_existing_targets_move_neither(tmp_path, capsys):
    root = repo(tmp_path, {
        "docs/plans/2026-01-01-same.md": "# a\n",
        "plans/2026-01-01-same.md": "# b\n",
        "docs/plans/2026-01-01-taken.md": "# c\n",
        "docs/superpowers/plans/2026-01-01-taken.md": "# d\n",
        "research/topic/a.md": "# a\n",
        "research/topic/b.md": "# b\n",
        "docs/research/topic/a.md": "# other\n",
    })
    _, data = report(root, capsys)
    assert data["moves"] == []
    assert {"docs/plans/2026-01-01-same.md", "plans/2026-01-01-same.md", "docs/plans/2026-01-01-taken.md",
            "research/topic/a.md", "research/topic/b.md"} <= set(unplaced(data))


def test_case_only_spaces_non_ascii_crlf_and_bom(tmp_path, capsys):
    root = repo(tmp_path, {
        "docs/rca/2026-01-01-Big-Outage.md": "# x\n",
        "docs/plans/2026-01-02 Café plan.md": "\ufeff# y\r\n- [ ] z\r\n",
        "index.md": ("[a](docs/plans/2026-01-02%20Caf%C3%A9%20plan.md)\r\n"
                     "[b](<docs/plans/2026-01-02 Café plan.md>)\r\n"
                     "[c]: docs/rca/2026-01-01-Big-Outage.md\r\n"),
    })
    code, data = report(root, capsys, "--apply")
    assert code == OK, data
    new = "docs/superpowers/plans/2026-01-02-cafe.md"
    assert moves(data)["docs/plans/2026-01-02 Café plan.md"] == new
    assert moves(data)["docs/rca/2026-01-01-Big-Outage.md"] == "docs/rca/2026-01-01-big-outage.md"
    assert (root / new).read_bytes() == "\ufeff# y\r\n- [ ] z\r\n".encode()
    assert read(root, "index.md") == (f"[a]({new})\r\n[b](<{new}>)\r\n[c]: docs/rca/2026-01-01-big-outage.md\r\n")


def test_what_a_person_must_decide_is_listed(tmp_path, capsys):
    root = repo(tmp_path, {
        "docs/decisions/use-x.md": "# no number\n",
        "adr/0002-pick.md": "# two\n",
        "reviews/round1/notes.md": "# nested\n",
        "reviews/review.md": "# no topic\n",
        "reviews/build.md": "# Build ledger\n",
        "docs/guides/release-plan.md": "# guide\n",
        "ship-plan.md": "# at the root\n",
        "contracts/api.md": "# md\n",
        "contracts/api.json": "{}\n",
        "scripts/thing": "#!/bin/sh\n",
    })
    os.chmod(root / "scripts/thing", 0o755)
    (root / "docs/plans").mkdir(parents=True)
    os.symlink("../../adr/0002-pick.md", root / "docs/plans/2026-01-01-link.md")
    git(root, "add", "--", "scripts/thing", "docs/plans/2026-01-01-link.md")
    git(root, "commit", "-q", "-m", "more")
    _, data = report(root, capsys)
    got, left = moves(data), unplaced(data)
    assert got == {"reviews/build.md": f"docs/reviews/{DATE}-build-ledger.md",
                   "reviews/round1/notes.md": f"docs/reviews/{DATE}-round1-notes-review.md"}  # the folder stays in the name
    assert {"docs/decisions/use-x.md", "adr/0002-pick.md", "reviews/review.md",
            "docs/guides/release-plan.md", "ship-plan.md", "contracts/api.md", "contracts/api.json", "scripts/thing",
            "docs/plans/2026-01-01-link.md"} <= set(left)


def test_companions_move_only_when_nothing_else_uses_them(tmp_path, capsys):
    root = repo(tmp_path, {
        "docs/rcas/2026-01-01-a.md": "![o](own.png) ![s](shared.png)\n",
        "docs/rcas/own.png": b"\0own",
        "docs/rcas/shared.png": b"\0shared",
        "other.md": "![s](docs/rcas/shared.png)\n",
    })
    code, data = report(root, capsys, "--apply")
    assert code == OK, data
    assert moves(data)["docs/rcas/own.png"] == "docs/rca/own.png"
    assert "docs/rcas/shared.png" not in moves(data)
    assert read(root, "docs/rca/2026-01-01-a.md") == "![o](own.png) ![s](../rcas/shared.png)\n"


def test_map_rows_override_and_keep(tmp_path, capsys):
    root = repo(tmp_path, {
        "docs/plans/2026-01-01-a.md": "# a\n",
        "docs/plans/2026-01-01-b.md": "# b\n",
        "notes.py": "P = 'docs/plans/2026-01-01-b.md'\n",
    })
    put(tmp_path, "map.tsv", "docs/plans/2026-01-01-a.md\tkeep\nnotes.py\tkeep\n")
    _, data = report(root, capsys, "--map", str(tmp_path / "map.tsv"))
    assert list(moves(data)) == ["docs/plans/2026-01-01-b.md"]
    assert data["edits"] == {}
    assert any(line.startswith("notes.py:1:") for line in data["check_by_hand"])


def test_plain_output_says_history_follows_the_commit(tmp_path, capsys):
    root = repo(tmp_path, BASE)
    assert run(root, "--apply") == OK
    out = capsys.readouterr().out
    assert "committed" in out and "could not place" in out and "tracked files" in out


def test_a_move_git_cannot_follow_is_named(tmp_path, capsys):
    root = repo(tmp_path, {"docs/plans/2026-01-01-a.md": "[r](../../README.md)\n", "README.md": "# r\n"})
    code, data = report(root, capsys, "--apply")
    assert code == OK, data
    assert any(line.startswith("docs/superpowers/plans/2026-01-01-a.md:1: more than half") for line in data["check_by_hand"])


def test_case_folders_deep_handoffs_and_captured_output(tmp_path, capsys):
    root = repo(tmp_path, {
        "docs/rca/crash/F-1.md": "# f\n", "docs/rca/crash/notes/a.md": "# a\n",
        "docs/rca/2026-01-01-day/x.md": "# x\n",
        "docs/trim/phase/HANDOFF.md": "# h\n",
        "docs/plans/2026-01-01-a.md": "# a\n",
        "docs/evidence/run.json": '"docs/plans/2026-01-01-a.md"\n"docs/plans/2026-01-01-a.md"\n',
    })
    _, data = report(root, capsys)
    assert list(moves(data)) == ["docs/plans/2026-01-01-a.md"]
    assert {"docs/rca/crash/F-1.md", "docs/rca/2026-01-01-day/x.md", "docs/trim/phase/HANDOFF.md"} <= set(unplaced(data))
    assert [line for line in data["check_by_hand"] if line.startswith("docs/evidence/")] == [
        "docs/evidence/run.json:1: old paths in captured output, left as written: 2"]


def test_a_bare_root_name_is_left_and_a_name_under_a_moved_topic_follows(tmp_path, capsys):
    root = repo(tmp_path, {
        "HANDOFF.md": "# h\n",
        "research/topic/a.md": "# a\n",
        "notes.py": "# write HANDOFF.md\n",
        "ci.yml": "# a: research/topic/probe/\n# b: research/topic/*.tmp\n",
    })
    code, data = report(root, capsys, "--apply")
    assert code == OK, data
    assert read(root, "notes.py") == "# write HANDOFF.md\n"
    assert read(root, "ci.yml") == "# a: docs/research/topic/probe/\n# b: research/topic/*.tmp\n"
    assert any(line.startswith("notes.py:1: a bare file name") for line in data["check_by_hand"])
    assert any(line.startswith("ci.yml:2:") for line in data["check_by_hand"])


def test_a_folder_whose_ignored_files_would_be_exposed_stays(tmp_path, capsys):
    root = repo(tmp_path, {
        "research/kept/a.md": "# a\n", "research/kept/.gitignore": "private/\n",
        "research/moved/a.md": "# a\n", ".gitignore": "scratch-*/\n",
    })
    put(root, "research/kept/private/secret.txt", "s")
    put(root, "research/moved/scratch-1/x.txt", "x")
    code, data = report(root, capsys, "--apply")
    assert code == OK, data
    assert list(moves(data)) == ["research/moved/a.md"]
    assert {"research/kept/a.md", "research/kept/.gitignore"} <= set(unplaced(data))
    assert any(line.startswith("research/moved: 1 ignored entries stay behind") for line in data["check_by_hand"])
    assert not [line for line in status(root).splitlines() if "secret" in line or "scratch-1" in line]


# --- --commit -------------------------------------------------------------

SHORT = {"docs/plans/2026-01-01-a.md": "[r](../../README.md)\n", "README.md": "# r\n",
         "docs/plans/2026-01-01-b.md": "# b\n"}
MOVED = "docs/superpowers/plans/2026-01-01-a.md"


def followed(root, rel):
    return git(root, "log", "--follow", "--format=%s", "--", rel).split("\n")[-2]


def test_commit_makes_a_move_commit_then_a_rewrite_commit(tmp_path, capsys):
    root = repo(tmp_path, SHORT)
    base = git(root, "rev-parse", "HEAD").strip()
    code, data = report(root, capsys, "--apply", "--commit")
    assert code == OK, data
    assert status(root) == "" and len(data["commits"]) == 2
    assert git(root, "rev-list", "--count", f"{base}..HEAD").strip() == "2"
    pure = git(root, "show", "--format=", "--name-status", "-M", data["commits"][0]).split("\n")
    assert {line.split("\t")[0] for line in pure if line} == {"R100"}
    assert read(root, MOVED) == "[r](../../../README.md)\n"
    assert followed(root, MOVED) == "first"
    assert not [line for line in data["check_by_hand"] if "more than half" in line]


def test_commit_needs_apply(tmp_path):
    assert run(repo(tmp_path, SHORT), "--commit") == USAGE


@pytest.mark.parametrize("fail_at", [1, 2])
def test_a_refused_commit_restores_the_branch_and_the_tree(tmp_path, fail_at):
    root = repo(tmp_path, SHORT)
    hook = root / ".git/hooks/pre-commit"
    count = tmp_path / "count"
    hook.write_text(f"#!/bin/sh\necho x >> {count}\ntest $(wc -l < {count}) -ne {fail_at}\n")
    hook.chmod(0o755)
    before, head = snapshot(root), git(root, "rev-parse", "HEAD")
    assert run(root, "--apply", "--commit") == REPORT
    assert git(root, "rev-parse", "HEAD") == head and git(root, "branch", "--show-current").strip() == "work"
    assert snapshot(root) == before and status(root) == ""


def test_a_failure_after_the_move_commit_restores(tmp_path, monkeypatch):
    root = repo(tmp_path, SHORT)
    before, head = snapshot(root), git(root, "rev-parse", "HEAD")

    def failing(path, data):
        assert git(root, "rev-parse", "HEAD") != head
        raise OSError("disk full")

    monkeypatch.setattr(layout_migrate, "_write", failing)
    assert run(root, "--apply", "--commit") == REPORT
    assert git(root, "rev-parse", "HEAD") == head and snapshot(root) == before and status(root) == ""


# --- what stays is remembered --------------------------------------------

def config(root):
    return tomllib.loads(read(root, ".supespec/orchkit.toml"))


def check(root):
    cfg = {"project": {"integration_branch": "main"}, **{"layout": config(root)["layout"]}}
    return layout_check.find(root, cfg)


def test_files_left_in_place_are_kept_and_check_skips_them(tmp_path, capsys):
    root = repo(tmp_path, {
        "docs/decisions/use-x.md": "# no number\n",
        "reviews/a/notes/x.md": "# x\n", "reviews/a/notes/y.md": "# y\n",
        "docs/plans/2026-01-01-ok.md": "# ok\n",
        ".supespec/orchkit.toml": '[project]\nintegration_branch = "main"\n\n[layout]\nkeep = [\n  "gone.md",\n]\n',
    })
    code, data = report(root, capsys, "--apply", "--commit")
    assert code == OK, data
    assert config(root)["layout"] == {"migrated": True,
                                      "keep": ["docs/decisions/use-x.md", "gone.md", "reviews/a/"]}  # never an old place itself
    assert check(root) == ["gone.md: in [layout] keep, but there is no such file"]
    written = read(root, ".supespec/orchkit.toml")
    code, again = report(root, capsys, "--apply", "--commit")
    assert code == OK and again["moves"] == [] and again["commits"] == []
    assert read(root, ".supespec/orchkit.toml") == written and status(root) == ""
    capsys.readouterr()
    cfg = {"project": {"integration_branch": "main"}, "layout": config(root)["layout"]}
    assert layout_check.main(["--all"], {"cfg": cfg, "repo_root": root, "worktree_root": root}) == REPORT
    assert capsys.readouterr().out.splitlines()[-1] == "3 files kept by [layout] keep"


# --- supporting folders ---------------------------------------------------

def test_a_supporting_folder_moves_whole_with_its_old_place(tmp_path, capsys):
    root = repo(tmp_path, {
        "findings/x.md": "[log](evidence/Run 1.txt)\n".replace(" ", "%20"), "findings/evidence/Run 1.txt": "ran\n",
        "findings/evidence/check.sh": "true\n", "research/pilot-evidence/Note.md": "# n\n",
    })
    code, data = report(root, capsys, "--apply")
    assert code == OK, data
    got = moves(data)
    assert got["findings/evidence/Run 1.txt"] == "docs/findings/evidence/Run 1.txt"
    assert got["findings/evidence/check.sh"] == "docs/findings/evidence/check.sh"
    assert got["research/pilot-evidence/Note.md"] == "docs/research/pilot-evidence/Note.md"
    assert data["unplaced"] == [] and data["broken"] == []
    git(root, "commit", "-q", "-m", "moved")
    assert report(root, capsys)[1]["moves"] == []


# --- .gitignore -----------------------------------------------------------

def test_a_folder_a_gitignore_speaks_of_stays_and_no_gitignore_is_edited(tmp_path, capsys):
    rules = ("# see research/plain/\n"
             "research/licensed/vendor-review-unlicensed/\nresearch/glob*/private/\nnamed/\n")
    root = repo(tmp_path, {
        ".gitignore": rules,
        "research/licensed/a.md": "# a\n", "research/globbed/a.md": "# a\n", "research/named/a.md": "# a\n",
        "research/own/a.md": "# a\n", "research/own/.gitignore": "private/\n",
        "research/plain/a.md": "# a\n",
    })
    # No ignored file exists, as in a fresh worktree.
    code, data = report(root, capsys, "--apply", "--commit")
    assert code == OK, data
    assert list(moves(data)) == ["research/plain/a.md"]
    assert {"research/licensed/a.md", "research/globbed/a.md", "research/named/a.md", "research/own/a.md",
            "research/own/.gitignore"} <= set(unplaced(data))
    assert read(root, ".gitignore") == rules and read(root, "research/own/.gitignore") == "private/\n"
    assert any(line.startswith(".gitignore:") for line in data["check_by_hand"])
