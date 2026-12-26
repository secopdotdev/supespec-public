"""The findings of the project standard review (2026-12-25), each as its proof, on real temporary repositories."""

import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from orchkit import BROKEN, OK, REPORT, USAGE, layout, layout_check, layout_migrate
from test_layout_migrate import (config, git, identity, moves, put, read, repo, report, run, snapshot, status,
                                 unplaced)  # noqa: F401  (identity is an autouse fixture)

ALPHA = "docs/plans/2026-01-02-alpha.md"
NEW_ALPHA = "docs/superpowers/plans/2026-01-02-alpha.md"


# --- F1: folders that programs read as data -------------------------------

GLOB_LINE = 'rows = (root / "findings").glob("*.md")\n'

READS = [
    ("src/a.py", 'rows = (root / "findings").glob("*.md")\n'),
    ("src/a.py", 'BASE = "findings"\nrows = (root / BASE).glob("*.md")\n'),
    ("src/a.py", "for p in Path('findings').iterdir(): pass\n"),
    ("src/a.py", 'names = os.listdir(os.path.join(root, "findings"))\n'),
    ("src/a.js", "const d = path.join(__dirname, '..', 'findings', name);\n"),
    ("src/a.py", 'for d in ("findings", "other"): rows += (root / d).glob("*.md")\n'),
    ("src/a.py", 'open(f"{root}/findings/{name}.md")\n'),
    ("scripts/x.sh", "for f in findings/*.md; do cat $f; done\n"),
    ("scripts/x.sh", "ls findings | wc -l\n"),
    ("scripts/x.sh", 'cat "$ROOT/findings/$1"\n'),
    ("Dockerfile", "COPY findings/ /app/findings/\n"),
    ("build.yaml", "data_dir: findings\n"),
]


@pytest.mark.parametrize("name, code", READS)
def test_a_folder_read_as_data_stays_whole_and_says_where(tmp_path, capsys, name, code):
    root = repo(tmp_path, {"findings/one.md": "# one\n", "findings/two.md": "# two\n", name: code,
                           "docs/plans/2026-01-01-a.md": "# a\n"})
    got, data = report(root, capsys, "--apply", "--commit")
    assert got == OK, data
    assert list(moves(data)) == ["docs/plans/2026-01-01-a.md"]
    assert f"{name}:" in unplaced(data)["findings/one.md"]
    assert any(line.startswith(f"{name}:") and "findings/" in line for line in data["check_by_hand"])
    assert read(root, name) == code
    assert "findings/" in config(root)["layout"]["keep"]
    put(root, "findings/later.md", "# a new file in a folder that stays is not judged\n")
    cfg = {"project": {"integration_branch": "main"}, "layout": config(root)["layout"]}
    assert layout_check.find(root, cfg) == []


@pytest.mark.parametrize("code", [
    'M = root / "research" / "mappings"\n',
    'M = os.path.join(here, "..", "research", "mappings")\n',
    'R = root / "research"\nM = R / "mappings"\n',
    'def f(base): return sorted((base / "mappings").rglob("*.json"))\n',
    'G = "research/mappings/*.json"\n',
])
def test_a_topic_folder_read_as_data_stays(tmp_path, capsys, code):
    root = repo(tmp_path, {"research/mappings/a.json": "{}\n", "research/other/n.md": "# n\n", "src/t.py": code})
    _, data = report(root, capsys)
    left = unplaced(data)
    assert "src/t.py:" in left["research/mappings/a.json"]
    assert "research/mappings/a.json" not in moves(data)


def test_only_the_folder_that_is_read_stays(tmp_path, capsys):
    root = repo(tmp_path, {
        "research/mappings/a.json": "{}\n", "research/other/n.md": "# n\n",
        "src/t.py": 'M = root / "research" / "mappings"\n',
        "installer.spec": "datas = [('research/other/n.md', 'x')]\n",
    })
    _, data = report(root, capsys)
    assert list(moves(data)) == ["research/other/n.md"]


@pytest.mark.parametrize("name, code", [
    ("src/a.py", "P = 'docs/adr/0001-x.md'\n"),  # an exact file path: the rewrite handles it
    ("src/a.py", 'D = "docs/adr"\n'),  # an exact folder path that moves whole
    ("src/a.py", 'n = report["adr"]\nm = {"adr": 1}\nk = row.get("adr")\n'),  # keys, not folders
    ("src/a.py", "# adr/ holds the old records\n"),
    ("web/app.py", 'app.get("/adr/")\n'),  # a route
    ("src/a.py", "x = self.adr\ny = 'quadr'\n"),
])
def test_what_is_not_a_read_does_not_hold_the_folder(tmp_path, capsys, name, code):
    root = repo(tmp_path, {"docs/adr/0001-x.md": "# x\n", "adr/0002-y.md": "# y\n", name: code})
    _, data = report(root, capsys)
    assert {"docs/adr/0001-x.md", "adr/0002-y.md"} <= set(moves(data)), data["unplaced"]


def test_a_flattened_subfolder_read_by_a_program_stays(tmp_path, capsys):
    root = repo(tmp_path, {"docs/findings/health/a.md": "# a\n",
                           "src/a.py": 'D = ROOT / "docs" / "findings" / "health"\n'})
    _, data = report(root, capsys)
    assert data["moves"] == [] and "src/a.py:1" in unplaced(data)["docs/findings/health/a.md"]


# Each rule of what holds a folder, as a held case beside a control that is not held.
ONE = {"findings/one.md": "# one\n"}
GLOB = 'rows = (root / "findings").glob("*.md")\n'


def planned(tmp_path, capsys, files):
    tmp_path.mkdir(exist_ok=True)
    _, data = report(repo(tmp_path, {**ONE, **files}), capsys)
    return data


def held(data):
    return "findings/one.md" not in moves(data)


# 1: only live program code holds.
@pytest.mark.parametrize("name", ["tests/test_a.py", "pkg/fixtures/sample.py", "conftest.py", "src/thing.test.js",
                                  "docs/tools/once.py", "research/t/once.py", "reviews/once.py",
                                  "archive/old.py"])
def test_a_test_or_a_script_among_the_documents_is_listed_and_holds_nothing(tmp_path, capsys, name):
    data = planned(tmp_path, capsys, {name: GLOB})
    assert not held(data), data["unplaced"]
    assert any(line.startswith(f"{name}:1: names findings/, which holds nothing") for line in data["check_by_hand"])


@pytest.mark.parametrize("name", ["src/a.py", "tools/sources/read.py", "scripts/test-connection.py"])
def test_the_same_line_in_live_code_holds(tmp_path, capsys, name):
    data = planned(tmp_path, capsys, {name: GLOB})
    assert held(data)
    assert data["held"] == [{"folder": "findings/", "files": 1, "read_by": f"{name}:1"}]


# 2: only a real read of the repository's own folder holds.
@pytest.mark.parametrize("name, code", [
    ("src/a.py", 'rows = os.listdir(os.path.join(os.path.dirname(__file__), "findings"))\n'),
    ("src/a.py", 'FINDINGS_DIR = "findings"\n'),
    ("src/a.py", 'name = "findings"\nrows = (root / name).iterdir()\n'),
    ("src/a.py", 'DIRS = ["findings"]\nfor d in DIRS:\n    rows = os.listdir(d)\n'),
    ("src/a.py", 'def load(kind):\n    return open(root + "/" + kind)\n\n\nx = load("findings")\n'),
    ("src/a.py", 'def load(kind):\n    return list((root / kind).iterdir())\n\n\nx = load("findings")\n'),
    ("src/a.py", 'cfg = {"dir": "findings"}\n'),
    ("src/a.py", 'subprocess.run("ls findings", shell=True)\n'),
    ("src/a.py", 'subprocess.run(["ls", "findings"])\n'),
    ("conf.yaml", "dirs:\n  - findings\n"),
    ("run.sh", "DIR=findings\nls $DIR\n"),
    ("run.ps1", "$d = Join-Path $repo 'findings'\n"),
    ("CMakeLists.txt", 'file(GLOB rows "findings/*.md")\n'),
])
def test_a_read_holds(tmp_path, capsys, name, code):
    assert held(planned(tmp_path, capsys, {name: code}))


@pytest.mark.parametrize("name, code", [
    ("src/a.py", 'KINDS = ("findings", "diagnosis")\nfor kind in KINDS:\n    row = table[kind]\n'),
    ("src/a.py", 'if kind == "findings" or "findings" in parts:\n    label = "findings"\n'),
    ("src/a.py", 'KINDS = ("findings", "other")\nhint = "|".join(KINDS)\n'),
    ("src/a.py", 'SKIP_DIRS = {"findings", "other"}\nif SKIP_DIRS & set(parts):\n    pass\n'),
    ("src/a.py", 'RECORD_DIRS = {"findings"}\nrecord = any(part in RECORD_DIRS for part in parts)\n'),
    ("src/a.py", 'WORDS = {"findings": "findings"}\nP = "docs/findings"\n'),
    ("src/a.py", 'ok = dirs[:2] == ["docs", "findings"]\n'),
    ("src/a.py", 'def f(report, key):\n    return open(report)\n\n\nx = f(r, "findings")\n'),
    ("src/a.py", 'FIELDS = ("repo", "git", "findings")\n'),
    ("src/a.py", 'n = parts.index("findings") + 1\n'),
    ("src/a.py", 'STANDARD_FOLDERS = ("findings",)\nnames = frozenset(STANDARD_FOLDERS)\n'),
    ("src/a.py", 'def section(report, name):\n    return report.get(name)\n\n\ndef f(name):\n    return open(name)\n\n\nx = section(r, "findings")\n'),
    ("src/a.py", 'def cap(section):\n    return "/#" + section\n\n\nx = cap("findings")\n'),
    ("ci.yml", "paths:\n  - '!findings/**'\n"),
    ("tools/x-evidence/once.py", GLOB_LINE),
    ("src/a.py", 'PLUGIN = Path("src") / "findings"\n'),
    ("src/a.py", 'parser.add_argument("findings", choices=["findings"])\n'),
    ("route.sh", "jq '(.kinds | keys[] | select(IN(\"findings\",\"diagnosis\") | not))' x.json\n"),
    ("route.sh", 'jq \'(["findings","diagnosis"][] as $k | .kinds[$k])\' x.json\n'),
    ("conf.json", '{"category": "findings", "tags": ["findings"]}\n'),
    ("conf.yaml", "kinds:\n  - findings\n"),
    ("src/a.py", 'def f():\n    """Reads findings/*.md."""\n    return 1  # findings/*.md\n'),
    ("db/seed.sql", "INSERT INTO t VALUES ('A finding from findings/*.md.');\n"),
    ("src/a.py", 'url = f"{GRAPH_BASE}/findings/list"\n'),
])
def test_a_bare_word_or_prose_holds_nothing(tmp_path, capsys, name, code):
    data = planned(tmp_path, capsys, {name: code})
    assert not held(data), data["unplaced"]


# 3: the narrowest folder.
def test_code_that_lists_the_place_holds_all_of_it_and_a_named_topic_only_that(tmp_path, capsys):
    files = {"research/maps/a.json": "{}\n", "research/other/n.md": "# n\n"}
    for at in ("t", "0", "1"):
        (tmp_path / at).mkdir()
    topic = repo(tmp_path / "t", {**files, "src/a.py": 'M = root / "research" / "maps"\n'})
    _, data = report(topic, capsys)
    assert list(moves(data)) == ["research/other/n.md"]
    assert [row["folder"] for row in data["held"]] == ["research/maps/"]
    for at, code in enumerate(['rows = os.listdir(root / "research")\n', 'M = root / "research" / topic\n']):
        _, data = report(repo(tmp_path / str(at), {**files, "src/a.py": code}), capsys)
        assert data["moves"] == [] and data["held"] == [{"folder": "research/", "files": 2, "read_by": "src/a.py:1"}]


# 4: an exact path that the rewrite updates is no read.
@pytest.mark.parametrize("name, code", [
    ("src/a.py", 'P = root / "research/t/n.md"\n'),
    ("src/a.py", 'D = root / "research/t"\nrows = os.listdir("research/t")\n'),
    ("run.sh", "cat research/t/n.md\n"),
])
def test_an_exact_path_the_rewrite_updates_holds_nothing(tmp_path, capsys, name, code):
    root = repo(tmp_path, {"research/t/n.md": "# n\n", name: code})
    got, data = report(root, capsys, "--apply")
    assert got == OK and data["held"] == [] and list(moves(data)) == ["research/t/n.md"], data
    assert "docs/research/t" in read(root, name)


@pytest.mark.parametrize("name, code", [
    ("run.sh", 'cat "$ROOT/research/t/n.md"\n'),
    ("run.sh", 'ls "$ROOT/research/t"\n'),
    ("src/a.py", 'P = "../research/t/n.md"\n'),
    ("src/a.py", 'P = "research/t/" + name\n'),
])
def test_a_path_the_rewrite_cannot_update_holds(tmp_path, capsys, name, code):
    root = repo(tmp_path, {"research/t/n.md": "# n\n", name: code})
    _, data = report(root, capsys)
    assert data["moves"] == [] and f"{name}:1" in unplaced(data)["research/t/n.md"]


# 5: captured output and permission patterns are listed; a hook command beside them holds.
@pytest.mark.parametrize("name, code", [
    ("data/run.tsv", "a\tfindings/*.md\n"),
    ("data/run.csv", "a,findings/*.md\n"),
    ("logs/run.log", "read findings/*.md\n"),
    (".claude/settings.json", '{"permissions": {"allow": ["Read(findings/**)", "Bash(ls findings/:*)"]}}\n'),
])
def test_output_and_permission_patterns_are_listed_and_hold_nothing(tmp_path, capsys, name, code):
    data = planned(tmp_path, capsys, {name: code})
    assert not held(data), data["unplaced"]
    assert any(line.startswith(f"{name}:1:") for line in data["check_by_hand"]), data["check_by_hand"]


def test_a_hook_command_in_settings_holds_and_an_exact_permission_is_rewritten(tmp_path, capsys):
    hooked = '{"hooks": [{"command": "cat findings/*.md"}]}\n'
    assert held(planned(tmp_path / "a", capsys, {".claude/settings.json": hooked}))
    (tmp_path / "b").mkdir()
    root = repo(tmp_path / "b", {"research/t/run.py": "pass\n", "research/t/n.md": "# n\n",
                                 ".claude/settings.json": '{"allow": ["Bash(python3 research/t/run.py:*)"]}\n'})
    got, data = report(root, capsys, "--apply")
    assert got == OK and data["held"] == [], data
    assert "docs/research/t/run.py:*)" in read(root, ".claude/settings.json")


def test_the_summary_gives_one_line_for_each_held_folder(tmp_path, capsys):
    root = repo(tmp_path, {**ONE, "findings/two.md": "# two\n", "src/a.py": GLOB})
    assert run(root) == OK
    out = capsys.readouterr().out
    assert "  findings/: holds back 2 files, read as data by src/a.py:1\n" in out
    assert "findings/one.md: a program" not in out


# --- F2: a one-word folder name in code -----------------------------------

def test_a_one_word_folder_name_in_code_is_listed_and_never_rewritten(tmp_path, capsys):
    code = 'BASE = "/reviews/"\nr = client.get("/plans/")\n'
    nginx = "location /reviews/ { proxy_pass http://x; }\n"
    html = '<a href="/reviews">R</a> <a href="/plans/">P</a>\n'
    root = repo(tmp_path, {"reviews/a-review.md": "# a\n", "plans/2026-01-01-b.md": "# b\n",
                           "src/app.py": code, "site.conf": nginx, "web/index.html": html})
    got, data = report(root, capsys, "--apply")
    assert got == OK, data
    assert len(moves(data)) == 2
    assert read(root, "src/app.py") == code and read(root, "site.conf") == nginx
    assert read(root, "web/index.html") == html
    hand = "\n".join(data["check_by_hand"])
    assert "src/app.py:1:" in hand and "site.conf:1:" in hand and "web/index.html:1:" in hand


# --- F3: the older settings file ------------------------------------------

def test_apply_refuses_a_project_with_only_the_older_settings_file(tmp_path, capsys):
    root = repo(tmp_path, {ALPHA: "# a\n", ".orchkit.toml": '[project]\nintegration_branch = "develop"\n'})
    assert run(root, "--apply") == USAGE
    assert "move it to .supespec/orchkit.toml first" in capsys.readouterr().err
    assert not (root / ".supespec").exists() and status(root) == ""


# --- F4: the restore ------------------------------------------------------

BASE = {ALPHA: "# Alpha\n[x](../adr/0001-x.md)\n", "docs/adr/0001-x.md": "# X\n", "README.md": ALPHA + "\n"}


def hook(root, name, text):
    path = root / ".git/hooks" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"#!/bin/sh\n{text}")
    path.chmod(0o755)


def test_a_restore_that_cannot_finish_says_so_and_gives_the_command(tmp_path, capsys, monkeypatch):
    root = repo(tmp_path, BASE)
    head = git(root, "rev-parse", "HEAD").strip()
    monkeypatch.setattr(layout_migrate, "LOCK_WAIT_S", 0.2)

    def failing(path, data):
        (root / ".git/index.lock").write_text("")
        raise OSError("disk full")

    monkeypatch.setattr(layout_migrate, "_write", failing)
    assert run(root, "--apply", "--commit") == BROKEN
    err = capsys.readouterr().err
    assert "NOT restored" in err and f"reset --hard {head}" in err and "as it was" not in err


def test_the_restore_waits_for_a_lock_that_goes(tmp_path, monkeypatch, capsys):
    root = repo(tmp_path, BASE)
    before = snapshot(root)

    def failing(path, data):
        lock = root / ".git/index.lock"
        lock.write_text("")
        threading.Timer(0.5, lock.unlink).start()
        raise OSError("disk full")

    monkeypatch.setattr(layout_migrate, "_write", failing)
    assert run(root, "--apply") == REPORT
    assert "the tree is as it was" in capsys.readouterr().err
    assert snapshot(root) == before and status(root) == ""


def test_a_file_error_inside_the_restore_does_not_skip_the_rest(tmp_path, monkeypatch, capsys):
    root = repo(tmp_path, BASE)
    head = git(root, "rev-parse", "HEAD").strip()

    def failing(path, data):
        os.chmod(root / "docs/superpowers/plans", 0o555)  # the restore cannot unlink here
        raise OSError("disk full")

    monkeypatch.setattr(layout_migrate, "_write", failing)
    try:
        assert run(root, "--apply") == BROKEN
        err = capsys.readouterr().err
        assert "NOT restored" in err and head in err
        assert (root / "docs/adr/0001-x.md").is_file()  # the other steps still ran
    finally:
        os.chmod(root / "docs/superpowers/plans", 0o755)


def test_a_hook_that_stages_a_file_and_refuses_is_reported(tmp_path, capsys):
    root = repo(tmp_path, BASE)
    head = git(root, "rev-parse", "HEAD").strip()
    hook(root, "pre-commit", f"echo x >> {tmp_path}/n\nif [ $(wc -l < {tmp_path}/n) -eq 2 ]; then\n"
                             "echo g > gen.txt; git add gen.txt; exit 1\nfi\n")
    assert run(root, "--apply", "--commit") == BROKEN
    err = capsys.readouterr().err
    assert "NOT restored" in err and head in err and "gen.txt" in err


@pytest.mark.parametrize("flag", ["--skip-worktree", "--assume-unchanged"])
def test_apply_refuses_a_hidden_file_it_would_edit(tmp_path, capsys, flag):
    root = repo(tmp_path, BASE)
    git(root, "update-index", flag, "README.md")
    put(root, "README.md", f"{ALPHA} local\n")
    assert run(root, "--apply") == USAGE
    assert "README.md" in capsys.readouterr().err and (root / ALPHA).is_file()


@pytest.mark.parametrize("signum", [signal.SIGHUP, signal.SIGTERM])
def test_a_closed_terminal_or_a_kill_restores(tmp_path, monkeypatch, signum):
    root = repo(tmp_path, BASE)
    before, head = snapshot(root), git(root, "rev-parse", "HEAD")
    previous = signal.signal(signum, signal.SIG_IGN)
    monkeypatch.setattr(layout_migrate, "_write", lambda path, data: os.kill(os.getpid(), signum))
    try:
        with pytest.raises(KeyboardInterrupt):
            run(root, "--apply", "--commit")
    finally:
        signal.signal(signum, previous)
    assert snapshot(root) == before and status(root) == "" and git(root, "rev-parse", "HEAD") == head


def test_a_kill_during_a_slow_git_add_leaves_no_lock(tmp_path):
    root = repo(tmp_path, {**BASE, "src/a.py": f"P='{ALPHA}'\n", ".gitattributes": "*.py filter=slow\n"})
    flag = tmp_path / "in-filter"
    git(root, "config", "filter.slow.clean",
        f"sh -c 'if grep -q superpowers {root}/src/a.py; then touch {flag}; sleep 3; fi; cat'")
    before, head = snapshot(root), git(root, "rev-parse", "HEAD")

    def kill():
        for _ in range(600):
            if flag.exists():
                return os.kill(os.getpid(), signal.SIGTERM)
            threading.Event().wait(0.05)

    previous = signal.signal(signal.SIGTERM, signal.SIG_IGN)
    killer = threading.Thread(target=kill)
    killer.start()
    try:
        with pytest.raises(KeyboardInterrupt):
            run(root, "--apply", "--commit")
    finally:
        killer.join()
        signal.signal(signal.SIGTERM, previous)
    assert flag.exists() and not (root / ".git/index.lock").exists()
    assert snapshot(root) == before and git(root, "rev-parse", "HEAD") == head


def test_a_second_migration_at_the_same_time_is_refused(tmp_path, capsys, monkeypatch):
    root = repo(tmp_path, BASE)
    real, seen = layout_migrate._write, []

    def nested(path, data):
        if not seen:
            seen.append(subprocess.run(["python3", "-c", "import sys; from orchkit import layout_migrate as m; "
                                        "sys.exit(m.main(sys.argv[1:], {}))", "--root", str(root), "--apply"],
                                       capture_output=True, text=True,
                                       env={**os.environ, "PYTHONPATH": str(layout.TABLE.parent.parent)}))
        real(path, data)

    monkeypatch.setattr(layout_migrate, "_write", nested)
    assert run(root, "--apply") == OK
    assert seen[0].returncode == USAGE and "another layout migrate" in seen[0].stderr


# --- F5: another session's edit -------------------------------------------

@pytest.mark.parametrize("victim", ["README.md", NEW_ALPHA])
def test_an_edit_saved_during_the_run_stops_it_and_is_kept(tmp_path, monkeypatch, capsys, victim):
    root = repo(tmp_path, BASE)
    real = layout_migrate._batches

    def edit(moved):
        steps = list(real(moved))
        yield from steps
        old = victim if (root / victim).exists() else ALPHA
        with open(root / old, "a", encoding="utf-8") as handle:
            handle.write("OTHER SESSION EDIT\n")

    monkeypatch.setattr(layout_migrate, "_batches", edit)
    assert run(root, "--apply") == REPORT
    err = capsys.readouterr().err
    old = ALPHA if victim == NEW_ALPHA else victim
    assert "OTHER SESSION EDIT" in read(root, old) and old in err and "as it was" not in err
    assert [line[3:] for line in status(root).splitlines()] == [old]


# --- F6: the shared branch ------------------------------------------------

@pytest.mark.parametrize("branch", ["master", "trunk", "main"])
def test_apply_refuses_the_usual_shared_branches_without_a_config(tmp_path, capsys, branch):
    root = repo(tmp_path, BASE)
    git(root, "branch", "-M", "main", "old-main") if branch != "main" else None
    git(root, "switch", "-q", "-C", branch)
    assert run(root, "--apply", "--commit") == USAGE
    assert "integration_branch" in capsys.readouterr().err


def test_apply_refuses_the_branch_origin_head_names(tmp_path, capsys):
    root = repo(tmp_path, BASE, branch="develop")
    git(root, "update-ref", "refs/remotes/origin/develop", "HEAD")
    git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
    assert run(root, "--apply") == USAGE
    git(root, "switch", "-q", "-c", "work")
    assert run(root, "--apply") == OK


# --- F7: a check that could not compare -----------------------------------

def test_the_check_fails_when_it_cannot_find_the_integration_branch(tmp_path, capsys):
    root = repo(tmp_path, {"docs/plans/bad.md": "# bad\n"})
    cfg = {"project": {"integration_branch": "mian"}, "layout": {}}
    ctx = {"cfg": cfg, "repo_root": root, "worktree_root": root}
    assert layout_check.main([], ctx) == BROKEN
    assert "integration_branch" in capsys.readouterr().err
    assert layout_check.main(["--all"], ctx) == REPORT
    cfg["layout"] = {"migrated": True}
    assert layout_check.main([], ctx) == REPORT


# --- F9: --root -----------------------------------------------------------

def test_check_root_uses_that_trees_own_settings(tmp_path, capsys):
    root = repo(tmp_path, {"docs/plans/bad.md": "# bad\n"}, branch="work")
    mine = {"project": {"integration_branch": "main"}, "layout": {"keep": ["docs/plans/bad.md"]}}
    ctx = {"cfg": mine, "repo_root": tmp_path, "worktree_root": tmp_path}
    git(root, "switch", "-q", "-c", "more")
    put(root, "docs/plans/worse.md", "# w\n")
    assert layout_check.main(["--root", str(root)], ctx) == REPORT
    assert "docs/plans/worse.md" in capsys.readouterr().out
    put(root, ".supespec/orchkit.toml", '[project]\nintegration_branch = "main"\n\n[layout]\nkeep = ["docs/plans/"]\n')
    assert layout_check.main(["--root", str(root)], ctx) == OK


# --- F10: output to a closed pipe -----------------------------------------

def test_a_closed_pipe_after_the_apply_is_success(tmp_path, monkeypatch, capsys):
    root = repo(tmp_path, BASE)

    def closed(data):
        raise BrokenPipeError(32, "Broken pipe")

    monkeypatch.setattr(layout_migrate, "_show", closed)
    assert run(root, "--apply", "--commit") == OK
    assert "failed" not in capsys.readouterr().err


def test_a_real_closed_pipe_exits_zero(tmp_path):
    files = {f"docs/plans/2026-01-02-item{i}-with-a-long-name-to-fill-the-pipe.md": f"# item {i}\n" for i in range(900)}
    root = repo(tmp_path, files)
    env = {**os.environ, "PYTHONPATH": str(layout.TABLE.parent.parent)}
    command = ["python3", "-c", "import sys; from orchkit import layout_migrate as m; "
               "sys.exit(m.main(sys.argv[1:], {}))", "--root", str(root), "--apply", "--commit"]
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    proc.stdout.readline()
    proc.stdout.close()
    err = proc.stderr.read().decode()
    assert proc.wait() == 0, err
    assert "failed" not in err and "Exception ignored" not in err


# --- F11: a flattened subfolder is named ----------------------------------

def test_a_mention_of_a_flattened_subfolder_is_listed(tmp_path, capsys):
    root = repo(tmp_path, {"docs/findings/health/a.md": "# a\n", "notes.md": "see docs/findings/health/\n"})
    _, data = report(root, capsys)
    assert moves(data) == {"docs/findings/health/a.md": "docs/findings/health-a.md"}
    assert any(line.startswith("notes.md:1:") for line in data["check_by_hand"])


# --- minor findings, listed for a person ----------------------------------

def test_a_github_link_and_a_script_that_counts_folders_are_listed(tmp_path, capsys):
    link = f"[a](https://github.com/o/r/blob/main/{ALPHA})\n"
    html = f'<a href="https://github.com/o/r/blob/main/{ALPHA}">a</a>\n'
    root = repo(tmp_path, {ALPHA: "# a\n", "notes.md": link, "page.html": html,
                           "research/topic/apply.py": "ROOT = Path(__file__).resolve().parents[2]\n",
                           "research/topic/n.md": "# n\n"})
    _, data = report(root, capsys, "--apply")
    assert read(root, "notes.md") == link and read(root, "page.html") == html
    hand = "\n".join(data["check_by_hand"])
    assert "notes.md:1:" in hand and "page.html:1:" in hand
    assert "docs/research/topic/apply.py:1: finds folders by counting" in hand


def test_archived_mentions_are_listed_and_a_shallow_clone_is_refused(tmp_path, capsys):
    root = repo(tmp_path, {ALPHA: "# a\n", "docs/archive/old.md": f"see {ALPHA}\n"})
    _, data = report(root, capsys)
    assert any(line.startswith("docs/archive/old.md:1:") for line in data["check_by_hand"])
    git(root, "commit", "-q", "--allow-empty", "-m", "two")
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{root}", str(tmp_path / "shallow")], check=True)
    git(tmp_path / "shallow", "switch", "-q", "-c", "work2")
    assert run(tmp_path / "shallow", "--apply") == USAGE
    assert "shallow" in capsys.readouterr().err


# --- the map's guidance lines ---------------------------------------------

def test_the_map_carries_the_notes_and_stays_small(tmp_path):
    table = layout.load()
    text = layout.as_map(table)
    assert len(text.encode()) <= 2900
    lines = text.splitlines()
    assert lines[1:1 + len(table.notes)] == [f"# {note}" for note in table.notes] and len(table.notes) == 4
    assert table.notes[0].startswith("One canonical copy") and "a hook blocks it" in table.notes[3]
    assert "orchkit/templates" not in text


@pytest.mark.parametrize("bad", ['["a\\nb"]', '["a\\tb"]', '"a"', '[""]', "[1]"])
def test_a_bad_note_is_refused(tmp_path, bad):
    text = layout.TABLE.read_text(encoding="utf-8")
    start = text.index("notes = [")
    end = text.index("\n]\n", start) + 3
    path = tmp_path / "layout.toml"
    path.write_text(f"{text[:start]}notes = {bad}\n{text[end:]}", encoding="utf-8")
    with pytest.raises(layout.LayoutError, match="notes"):
        layout.load(path)


# --- F8: a migration branch may only change paths --------------------------

PLAN = ("---\ntype: plan\ndate: 2026-01-02\nitem: {i}\nstatus: open\n---\n# {t}\n\n## Tasks\n\n"
        "| ID | Task | Done when | Needs | State | Proof |\n|---|---|---|---|---|---|\n"
        "| {i}.1 | do {t} | `true` exits 0 | - | open | {proof} |\n| {i}.2 | more {t} | `true` exits 0 | - | open | |\n")
BETA = "docs/plans/2026-01-03-beta.md"
NEW_BETA = "docs/superpowers/plans/2026-01-03-beta.md"
PAGE = ("# Progress\n\n## Sequence to 100%\n\n| ID | Plan | Needs | Touches | State | Tasks | Proof |\n"
        f"|---|---|---|---|---|---|---|\n| R1 | [Alpha]({ALPHA}) | - | - | open | 0/2 | docs/adr/0001-x.md |\n"
        f"| R2 | [Beta]({BETA}) | - | - | open | 0/2 | |\n")
LAUNCHER = layout.TABLE.parent.parent / "bin" / "orchkit"


def migrated(tmp_path, long_title="alpha"):
    root = repo(tmp_path, {ALPHA: PLAN.format(i="R1", t=long_title, proof="docs/adr/0001-x.md"),
                           BETA: PLAN.format(i="R2", t="beta", proof=""), "docs/adr/0001-x.md": "# X\n",
                           "progress.md": PAGE, "README.md": "hi\n",
                           ".supespec/orchkit.toml": '[project]\nintegration_branch = "main"\n'})
    assert run(root, "--apply", "--commit") == OK
    return root


def branch_edits(root):
    git(root, "add", "--all", "--", ".")
    git(root, "commit", "-q", "--allow-empty", "-m", "attack")
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCHKIT_") and k != "PYTHONPATH"}
    env["ORCHKIT_LEDGER_DIR"] = str(root.parent / "ledger")
    done = subprocess.run([str(LAUNCHER), "progress", "check"], cwd=root, env=env, capture_output=True, text=True,
                          timeout=90)
    assert done.returncode in (OK, REPORT), done.stderr
    return [line for line in done.stdout.splitlines() if line.startswith("branch-edit")]


def change(root, rel, old, new):
    text = read(root, rel)
    assert old in text
    put(root, rel, text.replace(old, new, 1))


def rewrite_all(root, rel, edit):
    """The table changed, and so much else that git sees a delete and an add, not a rename."""
    head, _, table = read(root, rel).partition("## Tasks")
    head = "---\n" + head.split("---\n")[1] + "---\n# new\n\n" + "entirely different prose\n" * 80
    put(root, rel, f"{head}\n## Tasks{edit(table)}")


def test_an_honest_migration_has_no_branch_edit(tmp_path):
    assert branch_edits(migrated(tmp_path)) == []


def test_a_migration_by_hand_in_one_commit_has_no_branch_edit(tmp_path):
    root = repo(tmp_path, {ALPHA: PLAN.format(i="R1", t="alpha", proof="docs/adr/0001-x.md"),
                           BETA: PLAN.format(i="R2", t="beta", proof=""), "docs/adr/0001-x.md": "# X\n",
                           "progress.md": PAGE, ".supespec/orchkit.toml": '[project]\nintegration_branch = "main"\n'})
    assert run(root, "--apply") == OK
    assert branch_edits(root) == []


@pytest.mark.parametrize("edit", [
    lambda t: t.replace("| open |", "| done 2026-01-05 |", 1),
    lambda t: "".join(line for line in t.splitlines(True) if not line.startswith("| R1.2")),
])
def test_a_state_change_hidden_by_a_full_rewrite_is_still_seen(tmp_path, edit):
    root = migrated(tmp_path)
    rewrite_all(root, NEW_ALPHA, edit)
    assert any("R1" in line for line in branch_edits(root))


def test_a_path_changed_to_another_existing_file_is_a_branch_edit(tmp_path):
    root = migrated(tmp_path)
    change(root, NEW_ALPHA, "docs/decisions/0001-x.md", "README.md")
    assert any(NEW_ALPHA.rsplit("/", 1)[1] in line for line in branch_edits(root))


def test_a_proof_on_the_page_changed_to_another_file_is_a_branch_edit(tmp_path):
    root = migrated(tmp_path)
    change(root, "progress.md", "docs/decisions/0001-x.md", "README.md")
    assert any("progress.md" in line for line in branch_edits(root))


def test_a_plan_that_leaves_the_page_is_named(tmp_path):
    root = migrated(tmp_path)
    page = read(root, "progress.md")
    put(root, "progress.md", "".join(line for line in page.splitlines(True) if not line.startswith("| R2")))
    assert any("R2" in line and "gone" in line for line in branch_edits(root))


def test_two_plans_that_swap_files_are_seen(tmp_path):
    root = migrated(tmp_path)
    page = read(root, "progress.md").replace(NEW_ALPHA, "@@").replace(NEW_BETA, NEW_ALPHA).replace("@@", NEW_BETA)
    put(root, "progress.md", page)
    assert branch_edits(root) != []


def test_a_type_note_is_in_the_holds_column():
    rows = {line.split("\t")[0]: line.split("\t")[3] for line in layout.as_map(layout.load()).splitlines()
            if not line.startswith("#")}
    assert "Proposed until merge, then Accepted; updated if replaced" in rows["decision"]
    assert "`sources/` and `evidence/` go inside the topic folder" in rows["research"]


@pytest.mark.parametrize("bad", ['"a\\nb"', '"a\\tb"', '""', "1", '["a"]'])
def test_a_bad_type_note_is_refused(tmp_path, bad):
    text = layout.TABLE.read_text(encoding="utf-8")
    path = tmp_path / "layout.toml"
    path.write_text(text.replace("[types.rca]\n", f"[types.rca]\nnote = {bad}\n", 1), encoding="utf-8")
    with pytest.raises(layout.LayoutError, match="types.rca.note"):
        layout.load(path)


@pytest.mark.parametrize("name, code", [
    ("src/a.py", 'D = root / "docs"\nP = root / "docs" / name\nG = "docs/**"\n'),  # nothing leaves docs/
    ("data/catalog.json", '{"description": "keeps notes under adr/ and research/ for later"}\n'),  # prose in data
])
def test_a_folder_nothing_leaves_and_prose_in_data_hold_nothing(tmp_path, capsys, name, code):
    root = repo(tmp_path, {"docs/adr/0001-x.md": "# x\n", "adr/0002-y.md": "# y\n", "research/t/n.md": "# n\n",
                           name: code})
    _, data = report(root, capsys)
    assert {"docs/adr/0001-x.md", "adr/0002-y.md", "research/t/n.md"} <= set(moves(data)), data["unplaced"]


def test_a_json_value_that_is_a_folder_still_holds_it(tmp_path, capsys):
    root = repo(tmp_path, {"adr/0002-y.md": "# y\n", "app.json": '{"dir": "adr/*.md"}\n'})
    _, data = report(root, capsys)
    assert data["moves"] == []


def hand(data, name):
    return [line for line in data["check_by_hand"] if line.startswith(f"{name}:")]


# --- R1: a folder named by a bare word is never moved silently -------------

GLOB_BY = "rows = list((ROOT / {}).glob('*.md'))\n"

BARE = {
    "argparse default": ("src/a.py", 'p.add_argument("--dir", default="findings")\n' + GLOB_BY.format("args.dir")),
    "argparse choices": ("src/a.py", 'p.add_argument("kind", choices=["findings", "x"])\n' + GLOB_BY.format("args.kind")),
    "typer option": ("src/a.py", 'def main(folder: Path = typer.Option("findings")):\n    list(folder.iterdir())\n'),
    "settings field": ("src/a.py", 'class S(BaseSettings):\n    findings_dir: Path = Field("findings")\n'),
    "table of folders": ("src/a.py", 'PLACES = {"f": "findings"}\n' + GLOB_BY.format("PLACES[kind]")),
    "use before for": ("src/a.py", 'KINDS = ("findings", "x")\nrows = [list((ROOT / k).glob("*.md")) for k in KINDS]\n'),
    "attribute": ("src/a.py", 'class L:\n    name = "findings"\n' + GLOB_BY.format("L.name")),
    "enum member": ("src/a.py", 'class Kind(StrEnum):\n    FINDING = "findings"\n'),
    "constant for elsewhere": ("src/names.py", 'FINDINGS = "findings"\n'),
    "allowed names": ("src/a.py", 'if kind not in ("findings",):\n    raise ValueError\n' + GLOB_BY.format("kind")),
    "format": ("src/a.py", 'P = "{}/{}.md".format("findings", name)\n'),
    "percent": ("src/a.py", 'P = "%s/%s.md" % ("findings", name)\n'),
    "call elsewhere": ("src/a.py", 'from store import fetch\nrows = fetch("findings")\n'),
    "address-like root": ("src/a.py", 'x = open(f"{api_root}/findings/{name}.md")\n'),
    "address inside a word": ("src/a.py", 'x = open(f"{capital}/findings/{name}.md")\n'),
    "absolute in a container": ("Dockerfile", 'CMD ["python3", "load.py", "/app/findings"]\n'),
    "path test": ("src/a.py", 'rows = [p for p in files() if p.split("/")[0] == "findings"]\n'),
    "go slice": ("main.go", 'for _, d := range []string{"findings", "x"} { os.ReadDir(d) }\n'),
    "js forEach": ("src/a.js", '["findings"].forEach((d) => fs.readdirSync(path.join(root, d)));\n'),
    "js template": ("src/a.js", "const d = path.join(root, `findings`);\n"),
    "workflow directory": (".github/workflows/x.yml", "    working-directory: findings\n"),
    "toml source": ("tool.toml", 'source = "findings"\n'),
    "yaml input": ("tool.yaml", "input: findings\n"),
    "yaml from": ("sync.yaml", "jobs:\n  - from: findings\n    to: s3\n"),
    "yaml flow list": ("tool.yaml", "set: [x, findings]\n"),
    "json input": ("tool.json", '{"input": "findings"}\n'),
    "package files": ("package.json", '{"files": ["findings", "src"]}\n'),
    "pyproject include": ("pyproject.toml", '[tool.x]\ninclude = ["findings", "src"]\n'),
    "makefile dependency": ("Makefile", "build: src findings\n\tpython3 load.py $^\n"),
    "shell option": ("run.sh", "python3 load.py --source findings\n"),
    "shell test": ("run.sh", "[ -d findings ] && python3 load.py\n"),
    "bash array": ("run.sh", 'SRC=(findings x)\nfor d in "${SRC[@]}"; do cat "$d"/*.md; done\n'),
}


@pytest.mark.parametrize("name, code", BARE.values(), ids=BARE)
def test_a_folder_named_by_a_bare_word_is_listed_and_still_not_held(tmp_path, capsys, name, code):
    data = planned(tmp_path, capsys, {name: code})
    assert not held(data), data["unplaced"]
    assert any("findings" in line and " findings/" in line for line in hand(data, name)), data["check_by_hand"]


def test_the_word_of_a_folder_below_another_is_listed(tmp_path, capsys):
    root = repo(tmp_path, {"research/maps/a.json": "{}\n",
                           "src/a.py": 'R = settings.root\nfor t in ("maps",):\n    open(R / t / "a.json")\n'})
    _, data = report(root, capsys)
    assert any("research/maps/" in line for line in hand(data, "src/a.py")), data["check_by_hand"]


@pytest.mark.parametrize("name, code", [
    ("src/a.py", 'P = "docs/findings"\nQ = ROOT / "docs/findings/a.md"\n'),  # the new place
    ("src/a.py", 'def f():\n    """Loads "findings"."""\n    return 1  # "findings"\n'),
    ("src/a.py", 'log("no findings")\nfindings = []\n'),
    ("data/catalog.json", '{"description": "keeps notes under findings/ for later"}\n'),
    ("ci.yaml", "name: check the findings\n"),
])
def test_prose_and_the_new_place_are_not_listed_as_the_word(tmp_path, capsys, name, code):
    data = planned(tmp_path, capsys, {name: code, "docs/note.md": "# n\n"})
    assert not [line for line in hand(data, name) if "has the word" in line], data["check_by_hand"]


def test_a_reinclude_in_an_ignore_file_reads_the_folder(tmp_path, capsys):
    assert held(planned(tmp_path, capsys, {".dockerignore": "*\n!src\n!findings/**\n"}))


# --- R2: a variable or pattern below a folder that others leave ------------

TWO = {"docs/plans/2026-01-02-a.md": "# a\n", "docs/adr/0001-x.md": "# x\n",
       "docs/findings/health/b.md": "# b\n"}

BELOW = {
    "f-string": ("src/a.py", 'open(f"docs/{kind}/{name}.md")\n'),
    "joined loop": ("src/a.py", 'for sub in ("plans", "adr"):\n    rows = list((ROOT / "docs" / sub).glob("*.md"))\n'),
    "os.path.join": ("src/a.py", 'p = os.path.join(root, "docs", kind)\n'),
    "base then loop": ("src/a.py", 'DOCS = ROOT / "docs"\nfor k in KINDS:\n    list((DOCS / k).glob("*.md"))\n'),
    "concatenated": ("src/a.js", "const d = 'docs/' + kind;\n"),
    "shell variable": ("run.sh", "for k in plans adr; do\n  cat docs/$k/*.md\ndone\n"),
    "brace": ("run.sh", "cat docs/{plans,adr}/*.md\n"),
    "star": ("run.sh", "cat docs/*/2026-*.md\n"),
    "regex": ("src/a.py", 'P = re.compile(r"^docs/(plans|adr)/.*\\.md$")\n'),
    "flattened by variable": ("src/a.py", 'rows = list((ROOT / "docs/findings" / kind).glob("*.md"))\n'),
    "flattened by name": ("src/a.py", 'p = f"docs/findings/{topic}"\n'),
}


@pytest.mark.parametrize("name, code", BELOW.values(), ids=BELOW)
def test_a_pick_below_a_folder_that_others_leave_is_listed(tmp_path, capsys, name, code):
    _, data = report(repo(tmp_path, {**TWO, name: code}), capsys)
    assert any("reads below docs" in line for line in hand(data, name)), data["check_by_hand"]


@pytest.mark.parametrize("name, code", [
    ("ci.yml", "paths:\n  - 'docs/**'\n"),
    ("src/a.py", 'G = "docs/**/*.md"\n'),
    ("src/a.py", 'rows = list((ROOT / "docs").rglob("*.md"))\n'),
])
def test_all_of_a_folder_is_read_as_well_afterwards(tmp_path, capsys, name, code):
    _, data = report(repo(tmp_path, {**TWO, name: code}), capsys)
    assert not [line for line in hand(data, name) if "reads below" in line], data["check_by_hand"]


PAST_STARS = {
    "shell loop": ("run.sh", "for f in docs/**/adr/*.md; do cat $f; done\n"),
    "makefile": ("Makefile", "all:\n\tcat docs/**/adr/*.md\n"),
    "yaml list": (".github/workflows/x.yml", "on:\n  push:\n    paths:\n      - docs/**/adr/**\n"),
    "yaml flow": (".github/workflows/x.yml", "on:\n  push:\n    paths: ['docs/**/adr/*.md']\n"),
    "codeowners": (".github/CODEOWNERS", "docs/**/adr/ @me\n"),
    "folder last": ("run.sh", "ls -d docs/**/adr\n"),
    "braces": ("run.sh", "cat docs/**/{adr,plans}/*.md\n"),
    "json": ("tool.json", '{"include": ["docs/**/adr/*.md"]}\n'),
    "rglob": ("src/a.py", 'rows = list((ROOT / "docs").rglob("adr/*.md"))\n'),
}


@pytest.mark.parametrize("name, code", PAST_STARS.values(), ids=PAST_STARS)
def test_a_folder_named_past_the_stars_is_listed(tmp_path, capsys, name, code):
    _, data = report(repo(tmp_path, {**TWO, name: code}), capsys)
    assert any("reads below docs" in line for line in hand(data, name)), data["check_by_hand"]


AFTER_A_VARIABLE = {
    "variable": ("run.sh", "cat $DOCS/adr/*.md | wc -l\n"),
    "quoted variable": ("run.sh", 'cat "$DOCS"/adr/*.md\n'),
    "braced variable": ("run.sh", "ls ${DOCS}/adr\n"),
    "command": ("run.sh", "ls $(git rev-parse --show-toplevel)/adr\n"),
    "makefile variable": ("Makefile", "all:\n\tcat $(D)/adr/*.md\n"),
    "workflow expression": (".github/workflows/x.yml", "      - run: ls ${{ env.DOCS }}/adr\n"),
    "stars": (".github/CODEOWNERS", "**/adr/ @me\n"),
    "assigned list": ("run.sh", 'KINDS="adr plans"\nfor k in $KINDS; do cat ${DOCS}/$k/*.md; done\n'),
    "exported list": ("run.sh", "export KINDS='plans adr'\n"),
    "loop list": ("run.sh", "for k in adr plans; do cat ${DOCS}/$k/*.md; done\n"),
    "list on a command line": (".github/workflows/x.yml", '      - run: KINDS="x adr" make\n'),
}


@pytest.mark.parametrize("name, code", AFTER_A_VARIABLE.values(), ids=AFTER_A_VARIABLE)
def test_a_shell_word_after_a_variable_or_in_an_assigned_list_is_listed(tmp_path, capsys, name, code):
    _, data = report(repo(tmp_path, {**TWO, name: code}), capsys)
    assert "docs/adr/0001-x.md" in moves(data), data["unplaced"]
    assert any("has the word adr " in line and "docs/adr/" in line for line in hand(data, name)), data["check_by_hand"]


def test_a_shell_loop_over_an_assigned_list_of_folders_is_listed(tmp_path, capsys):
    data = planned(tmp_path, capsys, {"run.sh": 'DIRS="findings reviews"\nfor d in $DIRS; do ls $d; done\n'})
    assert any("has the word findings " in line for line in hand(data, "run.sh")), data["check_by_hand"]


@pytest.mark.parametrize("name, code", [
    ("run.sh", 'cat "$feature_dir/adr.md"\n'),  # a file
    ("run.sh", 'echo "no adr yet"\n'),
    ("run.sh", 'tool --note="no adr yet"\n'),
    ("run.sh", 'MSG="adr-less adrs"\n'),
    ("tool.toml", 'description = "the adr list"\n'),
])
def test_prose_and_a_file_are_not_a_shell_word(tmp_path, capsys, name, code):
    _, data = report(repo(tmp_path, {**TWO, name: code}), capsys)
    assert not [line for line in hand(data, name) if "has the word" in line], data["check_by_hand"]


@pytest.mark.parametrize("name, code", [
    ("ci.yml", "paths:\n  - docs/**\n"),
    ("CODEOWNERS", "docs/** @me\n"),
    ("run.sh", "cat docs/**/*\n"),
    ("run.sh", "cat docs/**/*.{md,mdx}\n"),
    ("run.sh", "cat docs/**/2026-*.md docs/**/README.md\n"),
    ("src/a.py", 'rows = list((ROOT / "docs").rglob("2026-*.md"))\n'),
])
def test_stars_that_name_no_folder_take_all_of_it(tmp_path, capsys, name, code):
    _, data = report(repo(tmp_path, {**TWO, name: code}), capsys)
    assert not [line for line in hand(data, name) if "reads below" in line], data["check_by_hand"]


@pytest.mark.parametrize("name, code, says", [
    ("run.sh", 'DIRS="findings x"\nx=1\n[ -d findings ] && python3 load.py\n', "has the word findings"),
    ("src/a.py", 'URL = f"{api}/findings"\np.add_argument("--dir", default="findings")\n', "has the word findings"),
    ("src/a.py", 'open(f"docs/{kind}/x.md")\nx = 1\nopen(f"docs/{other}/y.md")\n', "reads below docs/"),
])
def test_a_line_counts_the_other_places_in_its_file(tmp_path, capsys, name, code, says):
    data = planned(tmp_path, capsys, {name: code, **TWO})
    line = next(line for line in hand(data, name) if says in line)
    assert line.startswith(f"{name}:1:") and line.endswith("(and 1 more lines)"), line


# --- R3: a write that stops partway ----------------------------------------

@pytest.mark.parametrize("cause", ["disk full", "kill"])
@pytest.mark.parametrize("nth", [0, 1, 2])  # a moved file, a file in place, the settings
def test_a_cut_off_write_is_put_back_and_blamed_on_no_one(tmp_path, monkeypatch, capsys, nth, cause):
    root = repo(tmp_path, {**BASE, ".supespec/orchkit.toml": '[project]\nintegration_branch = "main"\n'})
    before = snapshot(root)
    real, seen = Path.write_bytes, []

    def cut(path, data):
        seen.append(path)
        if len(seen) - 1 != nth:
            return real(path, data)
        real(path, data[:len(data) // 2])
        if cause == "kill":
            os.kill(os.getpid(), signal.SIGTERM)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "write_bytes", cut)
    previous = signal.signal(signal.SIGTERM, signal.SIG_IGN)
    try:
        if cause == "kill":
            with pytest.raises(KeyboardInterrupt):
                run(root, "--apply", "--commit")
        else:
            assert run(root, "--apply", "--commit") == REPORT
    finally:
        signal.signal(signal.SIGTERM, previous)
    err = capsys.readouterr().err
    assert len(seen) > nth and "another session" not in err, err
    assert snapshot(root) == before and status(root) == ""


def test_a_rewritten_script_stays_executable(tmp_path, capsys):
    root = repo(tmp_path, {ALPHA: "# a\n", "run.sh": f"cat {ALPHA}\n"})
    (root / "run.sh").chmod(0o755)
    git(root, "commit", "-q", "-m", "mode", "--", "run.sh")
    assert run(root, "--apply", "--commit") == OK
    assert NEW_ALPHA in read(root, "run.sh") and git(root, "ls-files", "-s", "run.sh").startswith("100755")


def test_a_closed_standard_output_is_success(tmp_path, monkeypatch):
    root = repo(tmp_path, BASE)
    monkeypatch.setattr(sys, "stdout", None)
    assert run(root, "--apply", "--commit") == OK


# --- R4: a held current place is still judged ------------------------------

PLANS = "docs/superpowers/plans"


@pytest.mark.parametrize("code, folder", [
    (f'rows = (ROOT / "{PLANS}").glob("*.md")\n', PLANS),
    (f"for f in {PLANS}/*.md; do cat $f; done\n", PLANS),
    ('rows = (ROOT / "docs" / "superpowers").rglob("*.md")\n', PLANS),
    (f'rows = (ROOT / "{PLANS}/more").glob("*.md")\n', f"{PLANS}/more"),
])
def test_files_added_to_a_held_current_place_are_judged(tmp_path, capsys, code, folder):
    name = "run.sh" if code.startswith("for ") else "src/a.py"
    undated = "---\ntype: plan\ndate: 2026-01-02\n---\n# p\n"  # it would be renamed
    leaves = f"{folder}/reviews/2026-01-03-a-review.md"  # it would leave, so the folder is one the move empties
    root = repo(tmp_path, {f"{folder}/alpha-plan.md": undated, leaves: "# a review\n", name: code,
                           ".supespec/orchkit.toml": '[project]\nintegration_branch = "main"\n'})
    got, data = report(root, capsys, "--apply", "--commit")
    assert got == OK and data["held"] and data["moves"] == [], data
    cfg = {"project": {"integration_branch": "main"}, "layout": config(root)["layout"]}
    assert layout_check.find(root, cfg) == [], config(root)["layout"]
    put(root, f"{folder}/Bad Name.md", "# no date\n")
    assert any(f"{folder}/Bad Name.md" in line for line in layout_check.find(root, cfg))


def test_the_line_names_the_program_before_a_data_dump_that_mentions_the_folder(tmp_path, capsys):
    root = repo(tmp_path, {"findings/one.md": "# one\n", "db/dump.sql": "INSERT ('findings/*.md');\n",
                           "populate/read.py": 'rows = (root / "findings").glob("*.md")\n'})
    _, data = report(root, capsys)
    assert unplaced(data)["findings/one.md"].endswith("populate/read.py:1")
    line = next(line for line in data["check_by_hand"] if "as data" in line)
    assert line.startswith("populate/read.py:1:") and "db/dump.sql:1" in line
