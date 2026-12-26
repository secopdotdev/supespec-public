"""The project standard wired in: the commands through `bin/orchkit`, the rulings place, the starter lines, the round
trip migrate, check, progress check, and the gate that no Python file of orchkit writes a path `layout.toml` owns."""

import ast
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from orchkit import cli, config, layout, progress_build, progress_starter

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "supespec"
PACKAGE = PLUGIN / "orchkit"
LAUNCHER = PLUGIN / "bin" / "orchkit"
TABLE = layout.load()

# (file in orchkit, or "*" for every file; the path or name of the table): why it may be written there.
ALLOWED = {
    ("*", ".supespec/orchkit.toml"): "the config file's own name: found before anything is read, and named in messages",
    ("progress.py", "progress.md"): "the package's template of that name, not a project's page",
    ("progress_starter.py", "progress.md"): "the package's template of that name, not a project's page",
}


def _git(root, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.invalid", GIT_CONFIG_GLOBAL="/dev/null")
    return subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True, text=True).stdout


def _put(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _commit(root, message="c"):
    _git(root, "add", "--all", "--", ".")
    _git(root, "commit", "-q", "--allow-empty", "-m", message)


def _repo(path, files=None):
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    for rel, text in {"README.md": "x\n", ".supespec/orchkit.toml": '[project]\nintegration_branch = "main"\n',
                      **(files or {})}.items():
        _put(path, rel, text)
    _commit(path, "first")
    return path


def _run(cwd, *args, launcher=LAUNCHER):
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCHKIT_") and k != "PYTHONPATH"}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.invalid", ORCHKIT_LEDGER_DIR=str(cwd.parent / "ledger"))
    return subprocess.run([str(launcher), *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=90)


@pytest.fixture(params=["main", "linked"])
def tree(request, tmp_path):
    """A project on a work branch: the main checkout, or a linked worktree of it with the main checkout left clean."""
    root = _repo(tmp_path / "proj")
    if request.param == "main":
        _git(root, "switch", "-q", "-c", "work")
        return root
    linked = tmp_path / "linked"
    _git(root, "worktree", "add", "-q", "-b", "work", str(linked))
    return linked


def _other(tree):
    return tree.parent / "proj" if tree.name == "linked" else None


# ---------------------------------------------------------------- the commands

@pytest.mark.launcher_python
def test_new_writes_into_the_tree_it_runs_in(tree):
    done = _run(tree, "new", "handoff", "nightly", "backup")
    assert done.returncode == 0, done.stderr
    rel = done.stdout.strip()
    assert rel.startswith(f"{layout.place(TABLE, 'handoff')}/") and (tree / rel).is_file()
    if _other(tree):
        assert not (_other(tree) / rel).exists()


@pytest.mark.launcher_python
def test_layout_check_judges_the_tree_it_runs_in(tree):
    assert _run(tree, "layout", "check").returncode == 0
    _put(tree, "docs/handoff/note.md", "# Note\n")
    done = _run(tree, "layout", "check")
    assert done.returncode == 1 and done.stdout.startswith("docs/handoff/note.md:"), done.stdout + done.stderr


@pytest.mark.launcher_python
def test_layout_check_reads_the_config_of_its_own_tree(tree):
    _put(tree, "docs/handoff/old.md", "# Old\n")
    _commit(tree, "old")
    _git(tree, "branch", "-f", "main", "HEAD") if not _other(tree) else _git(_other(tree), "merge", "-q", "work")
    assert _run(tree, "layout", "check").returncode == 0  # nothing added since the integration branch
    _put(tree, ".supespec/orchkit.toml", '[project]\nintegration_branch = "main"\n[layout]\nmigrated = true\n')
    done = _run(tree, "layout", "check")
    assert done.returncode == 1 and "docs/handoff/old.md" in done.stdout, done.stdout + done.stderr


@pytest.mark.launcher_python
def test_layout_migrate_moves_files_of_the_tree_it_runs_in(tree):
    _put(tree, "docs/handoff/2026-01-02-note.md", "# Note\n")
    _commit(tree, "old")
    dry = _run(tree, "layout", "migrate")
    assert dry.returncode == 0 and "docs/handoffs/2026-01-02-note.md" in dry.stdout, dry.stderr
    done = _run(tree, "layout", "migrate", "--apply")
    assert done.returncode == 0, done.stdout + done.stderr
    assert (tree / "docs/handoffs/2026-01-02-note.md").is_file()
    if _other(tree):
        assert _git(_other(tree), "status", "--porcelain") == ""


@pytest.mark.launcher_python
def test_layout_migrate_does_not_need_a_config_orchkit_can_load(tmp_path):
    root = _repo(tmp_path / "proj", {".supespec/orchkit.toml": "[other]\nkey = 1\n"})
    done = _run(root, "layout", "migrate")
    assert done.returncode == 0, done.stderr


@pytest.mark.launcher_python
def test_layout_map_prints_the_table(tree):
    done = _run(tree, "layout", "map")
    assert done.returncode == 0 and done.stdout.rstrip("\n") == layout.as_map(TABLE).rstrip("\n"), done.stderr


@pytest.mark.launcher_python
def test_layout_needs_a_verb(tmp_path):
    root = _repo(tmp_path / "proj")
    done = _run(root, "layout")
    assert done.returncode == 64 and "check, migrate, map" in done.stderr


@pytest.mark.launcher_python
def test_a_bad_table_is_one_line_and_exit_2_and_version_still_works(tmp_path):
    copy = tmp_path / "plugin"
    shutil.copytree(PLUGIN, copy, ignore=shutil.ignore_patterns("__pycache__"))
    (copy / "orchkit" / "layout.toml").write_text("version = [\n", encoding="utf-8")
    launcher = copy / "bin" / "orchkit"
    root = _repo(tmp_path / "proj")
    assert _run(root, "--version", launcher=launcher).returncode == 0
    for args in (("new", "handoff", "x"), ("layout", "check"), ("layout", "migrate"), ("layout", "map"),
                 ("progress", "check"), ("sweep",)):
        done = _run(root, *args, launcher=launcher)
        assert done.returncode == 2, (args, done.stdout, done.stderr)
        lines = done.stderr.strip().splitlines()
        assert len(lines) == 1 and "layout" in lines[0], (args, done.stderr)


def test_the_sweep_runs_the_layout_check():
    from orchkit import sweep
    assert "layout" in [check.NAME for check in sweep.BUILTIN]


def test_the_new_commands_are_listed():
    assert {"new", "layout"} <= set(cli.COMMANDS)
    assert not {"new", "layout"} & cli.STATE_COMMANDS


# ---------------------------------------------------------------- the table's places

def test_config_defaults_come_from_the_table():
    got = config.defaults()
    assert got["progress"]["plan_dir"] == layout.place(TABLE, "plan")
    assert got["progress"]["page"] == TABLE.files["progress"]
    assert got["progress"]["done_page"] == TABLE.files["done"]
    assert got["progress"]["overview"] == TABLE.files["overview"]
    assert got["project"]["worktrees"] == ".claude/worktrees"


def test_a_rulings_file_goes_to_the_table_s_place(tmp_path):
    rel = progress_build.rulings_relpath(tmp_path, "docs/superpowers/plans/2026-01-02-mail.md")
    assert rel == "docs/reviews/2026-01-02-mail-rulings.md"
    assert not layout.problems(TABLE, rel)


def test_an_old_rulings_file_beside_the_plan_is_kept(tmp_path):
    old = "docs/superpowers/plans/reviews/2026-01-02-mail-rulings.md"
    _put(tmp_path, old, "x\n")
    assert progress_build.rulings_relpath(tmp_path, "docs/superpowers/plans/2026-01-02-mail.md") == old


def test_a_plan_with_no_date_in_its_name_gets_a_standard_one_and_keeps_it(tmp_path, monkeypatch):
    plan = "docs/superpowers/plans/small-changes.md"
    _put(tmp_path, plan, "---\ndate: 2026-03-04\n---\n")
    first = progress_build.rulings_relpath(tmp_path, plan)
    assert first == "docs/reviews/2026-03-04-small-changes-rulings.md"
    _put(tmp_path, first, "x\n")
    _put(tmp_path, plan, "---\ndate: 2026-05-06\n---\n")
    assert progress_build.rulings_relpath(tmp_path, plan) == first
    assert progress_build.rulings_stem(Path(first).name, {"small-changes"}) == "small-changes"


@pytest.mark.parametrize("before", ["", "# Project\n", f"- {TABLE.instructions['worktrees']}\n"])
def test_the_starter_writes_the_worktree_line_once(tmp_path, before):
    if before:
        _put(tmp_path, "CLAUDE.md", before)
    progress_starter._doctrine(tmp_path)
    progress_starter._doctrine(tmp_path)
    assert (tmp_path / "CLAUDE.md").read_text(encoding="utf-8").count(TABLE.instructions["worktrees"]) == 1


# ---------------------------------------------------------------- the round trip

def _split_project(tmp_path):
    """A split project in the old places, committed on main: one plan, its page, a done handoff; on a `work` branch."""
    settings = ('[project]\nintegration_branch = "main"\n'
                '[progress]\nplan_dir = "docs/plans"\nplans = ["docs/plans/*.md"]\n')
    root = _repo(tmp_path / "proj", {".supespec/orchkit.toml": settings, ".gitignore": ".scratch/\n.superpowers/\n"})
    assert _run(root, "progress", "init").returncode == 0
    _commit(root, "page")
    added = _run(root, "progress", "add", "--title", "Nightly backup", "--requirement", "Back it up.",
                 "--task", "Copy the files :: the copy exists")
    assert added.returncode == 0, added.stdout + added.stderr
    plan = next((root / "docs/plans").glob("*-nightly-backup.md")).name
    _put(root, f"docs/plans/reviews/{plan.removesuffix('.md')}-rulings.md", "# Rulings\n")
    _put(root, "docs/handoff/2026-01-02-stop.md", "---\nstatus: done\n---\n# Stop\n")
    _commit(root, "plan")
    assert _run(root, "progress", "check").returncode == 0
    _git(root, "switch", "-q", "-c", "work")
    return root, plan


def _migrated(tmp_path):
    root, plan = _split_project(tmp_path)
    moved = _run(root, "layout", "migrate", "--apply", "--commit")
    assert moved.returncode == 0, moved.stdout + moved.stderr
    if _git(root, "status", "--porcelain"):
        _commit(root, "settings")
    return root, plan


def _branch_edit_lines(done):
    return [line for line in done.stdout.splitlines() if line.startswith("branch-edit:")]


@pytest.mark.launcher_python
def test_migrate_then_check_then_progress_check_on_a_split_project(tmp_path):
    root, plan = _migrated(tmp_path)
    assert (root / "docs/superpowers/plans" / plan).is_file()
    assert (root / "docs/reviews" / f"{plan.removesuffix('.md')}-rulings.md").is_file()
    assert "docs/superpowers/plans" in (root / "progress.md").read_text(encoding="utf-8")
    checked = _run(root, "layout", "check", "--all")
    assert checked.returncode == 0, checked.stdout + checked.stderr
    progress = _run(root, "progress", "check")  # on the migration branch: only paths changed
    assert progress.returncode == 0, progress.stdout + progress.stderr
    _git(root, "switch", "-q", "main")
    _git(root, "merge", "-q", "work")
    progress = _run(root, "progress", "check")
    assert progress.returncode == 0, progress.stdout + progress.stderr


@pytest.mark.launcher_python
def test_a_migration_branch_that_also_flips_a_state_fails(tmp_path):
    root, plan = _migrated(tmp_path)
    path = root / "docs/superpowers/plans" / plan
    text = path.read_text(encoding="utf-8")
    assert "| build |" in text
    path.write_text(text.replace("| build |", "| yours |", 1), encoding="utf-8")
    _commit(root, "flip")
    done = _run(root, "progress", "check")
    assert done.returncode == 1 and any(plan in line for line in _branch_edit_lines(done)), done.stdout


@pytest.mark.launcher_python
@pytest.mark.parametrize("old, new", [("| build |", "| yours |"), ("Nightly backup", "Weekly backup")])
def test_a_migration_branch_that_also_edits_the_page_fails(tmp_path, old, new):
    root, _plan = _migrated(tmp_path)
    page = root / "progress.md"
    text = page.read_text(encoding="utf-8")
    assert old in text
    page.write_text(text.replace(old, new, 1), encoding="utf-8")
    _commit(root, "edit")
    done = _run(root, "progress", "check")
    assert done.returncode == 1 and any("progress.md" in line for line in _branch_edit_lines(done)), done.stdout


@pytest.mark.launcher_python
def test_a_normal_branch_that_rewrites_a_path_fails(tmp_path):
    root, plan = _split_project(tmp_path)
    (root / "docs/superpowers/plans").mkdir(parents=True)
    _git(root, "mv", f"docs/plans/{plan}", f"docs/superpowers/plans/{plan}")
    page = root / "progress.md"
    page.write_text(page.read_text(encoding="utf-8").replace("docs/plans/", "docs/superpowers/plans/"), encoding="utf-8")
    _commit(root, "by hand")
    done = _run(root, "progress", "check")
    assert done.returncode == 1 and any("progress.md" in line for line in _branch_edit_lines(done)), done.stdout


# ---------------------------------------------------------------- the sweep's view

def _sweep_ctx(root, seconds=7.0):
    cfg = config.defaults()
    return {"cfg": cfg, "repo_root": root, "remaining": lambda: seconds}


def test_the_sweep_check_gives_each_git_call_no_more_than_the_time_left(tmp_path, monkeypatch):
    from orchkit import layout_check
    from orchkit.checks import layout as check
    root = _repo(tmp_path / "proj")
    seen, real = [], subprocess.run

    def spy(*args, **kwargs):
        seen.append(kwargs.get("timeout"))
        return real(*args, **kwargs)

    monkeypatch.setattr(layout_check.subprocess, "run", spy)
    check.run(_sweep_ctx(root))
    assert seen and max(seen) <= 7.0
    with pytest.raises(layout_check.CheckError, match="budget"):
        check.run(_sweep_ctx(root, 0.0))


def test_the_sweep_check_has_nothing_to_check_without_a_repository(tmp_path):
    from orchkit.checks import layout as check
    (tmp_path / "plain").mkdir()
    assert check.run(_sweep_ctx(tmp_path / "plain")) == {}


@pytest.mark.parametrize("broken", ["empty .git", "a .git file that leads nowhere", "no folder"])
def test_the_sweep_check_stays_broken_on_any_other_git_failure(tmp_path, broken):
    from orchkit import layout_check
    from orchkit.checks import layout as check
    root = tmp_path / "proj"
    if broken != "no folder":
        root.mkdir()
        if broken == "empty .git":
            (root / ".git").mkdir()
        else:
            (root / ".git").write_text("gitdir: /nowhere\n", encoding="utf-8")
    with pytest.raises(layout_check.CheckError):
        check.run(_sweep_ctx(root))


def test_an_undated_plan_s_rulings_file_is_found_again_on_another_day(tmp_path, monkeypatch):
    plan = "docs/superpowers/plans/small-changes.md"
    _put(tmp_path, plan, "# Small changes\n")
    monkeypatch.setenv("ORCHKIT_NOW", "1795435200")  # 2026-11-23
    first = progress_build.rulings_relpath(tmp_path, plan)
    assert first == "docs/reviews/2026-11-23-small-changes-rulings.md"
    _put(tmp_path, first, "x\n")
    monkeypatch.setenv("ORCHKIT_NOW", str(1795435200 + 3 * 86400))
    assert progress_build.rulings_relpath(tmp_path, plan) == first


# ---------------------------------------------------------------- the gate

def _owned():
    """(patterns a string may not hold, bare file names a string may not be): the document paths of the table."""
    places = {layout.place(TABLE, key) for key in TABLE.types}
    paths = places | {p for p in TABLE.files.values() if "/" in p} | set(TABLE.generated)
    patterns = {p: re.compile(rf"(?<![\w.-]){re.escape(p)}(?![\w-])") for p in sorted(paths) if "/" in p}
    # a one-word place (`specs`) is a path only with a `/` after it
    patterns |= {p: re.compile(rf"(?<![\w./-]){re.escape(p)}/") for p in sorted(paths) if "/" not in p}
    return patterns, {p for p in TABLE.files.values() if "/" not in p}


def _docstrings(tree):
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def _divided(node):
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return [*_divided(node.left), *_divided(node.right)]
    return [node]


def _joined(parts):
    """Each run of two or more neighbouring string constants, as one path."""
    run = []
    for part in [*parts, None]:
        if isinstance(part, ast.Constant) and isinstance(part.value, str):
            run.append(part.value)
            continue
        if len(run) > 1:
            yield "/".join(run)
        run = []


def _strings(source):
    tree = ast.parse(source)
    skip = _docstrings(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
            yield node.value
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            yield from _joined(_divided(node))
        elif isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if name in ("join", "joinpath", "Path", "PurePosixPath"):
                yield from _joined(node.args)


def _literals(folder):
    patterns, names = _owned()
    found = set()
    for file in sorted(folder.rglob("*.py")):
        for text in _strings(file.read_text(encoding="utf-8")):
            owned = [path for path, pattern in patterns.items() if pattern.search(text)]
            owned += [text] if text in names else []
            found |= {(file.relative_to(folder).as_posix(), path) for path in owned}
    return found


def _unlisted(found):
    return sorted((file, path) for file, path in found if (file, path) not in ALLOWED and ("*", path) not in ALLOWED)


def test_no_python_file_writes_a_path_the_table_owns():
    assert _unlisted(_literals(PACKAGE)) == []


def test_every_allowed_literal_is_still_there():
    found = _literals(PACKAGE)
    found |= {("*", path) for _file, path in found}
    assert set(ALLOWED) <= found


@pytest.mark.parametrize("planted", [
    'X = "docs/handoffs"', 'X = root / "docs" / "handoffs"', 'X = os.path.join(root, "docs", "reviews", name)',
    'X = f"{root}/docs/progress-done.md"', 'X = ["specs/*/"]', 'X = root / "progress.md"'])
def test_the_gate_fails_on_a_planted_path(tmp_path, planted):
    (tmp_path / "planted.py").write_text(f'"""docs/handoffs in a docstring is prose."""\n{planted}\n', encoding="utf-8")
    assert _unlisted(_literals(tmp_path))
