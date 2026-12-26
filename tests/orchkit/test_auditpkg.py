import subprocess
from pathlib import Path

import pytest

from orchkit import BROKEN, OK, USAGE, auditpkg, config

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]


def git(repo, *args):
    proc = subprocess.run([*GIT, *args], cwd=repo, capture_output=True, check=True)
    return proc.stdout.decode("utf-8", "replace").strip()


def put(repo, rel, text):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        p.write_bytes(text)
    else:
        p.write_text(text)


def commit(repo, msg):
    git(repo, "add", "-A")
    git(repo, "commit", "-m", msg)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q")
    for rel in ("src/a.py", "tests/test_a.py", "docs/guide.md", "scripts/run.sh", "misc/other.txt"):
        put(r, rel, "one\n")
    put(r, "notes/CLASSES.md", "# Classes\n\n| id | class |\n| --- | --- |\n| C1 | shared lock |\n")
    return r


def make_cfg(**audit):
    cfg = config.defaults()
    cfg["classify"].update(risk_terms=["token"], risk_paths=["src/secure*"])
    cfg["audit"].update(
        areas={
            "backend": ["src/**"], "tests": ["tests/**"], "orch": ["scripts/**"], "docs": ["docs/**", "*.md"],
        },
        attack_globs=[], minors_globs=[],
    )
    cfg["audit"].update(audit)
    return cfg


def run(repo, out, base, head, cfg, *extra):
    ctx = {"cfg": cfg, "repo_root": repo}
    return auditpkg.main(["--base", base, "--head", head, "--out", str(out), *extra], ctx)


@pytest.fixture
def two_commits(repo):
    base = commit(repo, "base")
    put(repo, "src/a.py", "one\ntwo\nthree\n")
    put(repo, "src/secure_gate.py", "def check(token):\n    return token\n")
    put(repo, "tests/test_a.py", "one\nx\n")
    put(repo, "docs/guide.md", "changed\n")
    put(repo, "scripts/run.sh", "echo hi\n")
    put(repo, "misc/other.txt", "elsewhere\n")
    put(repo, "README.md", "top\n")
    return repo, base, commit(repo, "head")


def test_index_lists_areas_with_files_lines_and_bytes_risk_areas_first(two_commits, tmp_path, capsys):
    repo, base, head = two_commits
    out = tmp_path / "pkg"
    assert run(repo, out, base, head, make_cfg()) == OK
    index = (out / "INDEX.md").read_text()
    rows = [ln for ln in index.splitlines() if ln.startswith("| ") and not ln.startswith("| area") and "---" not in ln]
    names = [ln.split("|")[1].strip() for ln in rows]
    assert names[0] == "backend"
    assert sorted(names) == ["backend", "docs", "orch", "other", "tests"]
    backend = rows[0].split("|")
    patch = (out / "area-backend.patch").read_bytes()
    assert backend[2].strip() == "2"
    assert backend[3].strip() == "+4/-0"
    assert backend[4].strip() == str(len(patch))


def test_each_area_patch_equals_git_diff_of_its_files(two_commits, tmp_path):
    repo, base, head = two_commits
    out = tmp_path / "pkg"
    run(repo, out, base, head, make_cfg())
    want = subprocess.run(
        ["git", "diff", base, head, "--", "src/a.py", "src/secure_gate.py"], cwd=repo, capture_output=True, check=True
    ).stdout
    assert (out / "area-backend.patch").read_bytes() == want


def test_unmatched_files_go_to_other_and_first_match_wins(two_commits, tmp_path):
    repo, base, head = two_commits
    cfg = make_cfg(areas={"first": ["src/**"], "second": ["src/**", "misc/**"]})
    out = tmp_path / "pkg"
    run(repo, out, base, head, cfg)
    first = (out / "area-first.md").read_text()
    assert "src/a.py" in first and "src/secure_gate.py" in first
    second = (out / "area-second.md").read_text()
    assert "src/a.py" not in second and "misc/other.txt" in second
    other = (out / "area-other.md").read_text()
    assert "README.md" in other and "docs/guide.md" in other


def test_area_md_names_files_diffstat_and_risk_terms(two_commits, tmp_path):
    repo, base, head = two_commits
    out = tmp_path / "pkg"
    run(repo, out, base, head, make_cfg())
    text = (out / "area-backend.md").read_text()
    assert "src/secure_gate.py (+2/-0) [risk path; terms: token]" in text
    assert "src/a.py (+2/-0)" in text and "src/a.py (+2/-0) [" not in text
    assert "2 files, +4/-0" in text


def test_attacks_merge_sections_and_class_rows_deduplicated_with_sources(two_commits, tmp_path):
    repo, base, head = two_commits
    put(repo, "notes/HANDOFF.md", "# H\n\n## Attack list\n\n- forge a token\n- shared lock\n\n## Other\n\n- ignore me\n")
    put(repo, "notes/more.md", "## Attack list\n- Forge a  token\n- replay the send\n")
    cfg = make_cfg(attack_globs=["notes/CLASSES.md", "notes/HANDOFF.md", "notes/more.md"])
    out = tmp_path / "pkg"
    run(repo, out, base, head, cfg)
    text = (out / "attacks.md").read_text()
    assert text.count("forge a token") + text.count("Forge a  token") == 1
    assert "(source: notes/CLASSES.md)" in text and "| C1 | shared lock |" in text
    assert "- forge a token (source: notes/HANDOFF.md)" in text
    assert "replay the send (source: notes/more.md)" in text
    assert "ignore me" not in text
    assert "| id | class |" not in text and "---" not in text
    assert "attacks.md: 4 entries" in (out / "INDEX.md").read_text()


def test_minors_collect_lines_under_minors_headings_deduplicated(two_commits, tmp_path):
    repo, base, head = two_commits
    put(repo, "rep/a-report.md", "## Findings\n- big\n\n## Minors\n- typo in help\n- stale name\n")
    put(repo, "rep/b-report.md", "### Minors\n- typo in help\n- odd spacing\n\n### Next\n- not a minor\n")
    out = tmp_path / "pkg"
    run(repo, out, base, head, make_cfg(minors_globs=["rep/*-report.md"]))
    text = (out / "minors.md").read_text()
    assert text.count("typo in help") == 1
    assert "stale name (source: rep/a-report.md)" in text
    assert "odd spacing (source: rep/b-report.md)" in text
    assert "big" not in text and "not a minor" not in text


def test_plan_and_key_fill_the_globs(two_commits, tmp_path):
    repo, base, head = two_commits
    put(repo, "p7/HANDOFF.md", "## Attack list\n- one attack\n")
    out = tmp_path / "pkg"
    code = run(repo, out, base, head, make_cfg(attack_globs=["p{key}/HANDOFF.md"]), "--key", "7")
    assert code == OK
    assert "one attack" in (out / "attacks.md").read_text()


def test_progress_has_one_unticked_box_per_area(two_commits, tmp_path):
    repo, base, head = two_commits
    out = tmp_path / "pkg"
    run(repo, out, base, head, make_cfg())
    boxes = [ln for ln in (out / "audit-progress.md").read_text().splitlines() if ln.startswith("- [")]
    assert len(boxes) == 5 and all(b.startswith("- [ ] ") for b in boxes)


def test_a_non_empty_out_exits_2_unless_forced(two_commits, tmp_path, capsys):
    repo, base, head = two_commits
    out = tmp_path / "pkg"
    assert run(repo, out, base, head, make_cfg()) == OK
    (out / "audit-progress.md").write_text("- [x] ticked\n")
    capsys.readouterr()
    assert run(repo, out, base, head, make_cfg()) == BROKEN == 2
    assert "not empty" in capsys.readouterr().err
    assert (out / "audit-progress.md").read_text() == "- [x] ticked\n"
    assert run(repo, out, base, head, make_cfg(), "--force") == OK
    assert "- [ ] backend" in (out / "audit-progress.md").read_text()


def test_an_empty_existing_out_is_accepted(two_commits, tmp_path):
    repo, base, head = two_commits
    out = tmp_path / "pkg"
    out.mkdir()
    assert run(repo, out, base, head, make_cfg()) == OK


@pytest.mark.parametrize("argv", [
    [], ["--base", "a", "--head", "b"], ["--base", "a", "--head", "b", "--out"],
    ["--base", "-x", "--head", "b", "--out", "o"], ["--bogus"],
])
def test_bad_arguments_are_usage_errors(argv, capsys):
    assert auditpkg.main(argv, {"cfg": make_cfg(), "repo_root": Path(".")}) == USAGE
    assert "usage: orchkit auditpkg" in capsys.readouterr().err


def test_an_unknown_ref_is_broken_not_a_traceback(two_commits, tmp_path, capsys):
    repo, base, _ = two_commits
    assert run(repo, tmp_path / "pkg", base, "no-such-ref", make_cfg()) == BROKEN
    assert "BROKEN auditpkg" in capsys.readouterr().err


def test_non_utf8_files_and_binary_diffs_do_not_crash(repo, tmp_path):
    base = commit(repo, "base")
    put(repo, "src/latin.py", b"caf\xe9 = 1\n")
    put(repo, "src/blob.bin", b"\x00\x01\xff\xfe")
    put(repo, "notes/bad.md", b"## Attack list\n- caf\xe9 attack\n\xff\xfe\n")
    head = commit(repo, "head")
    out = tmp_path / "pkg"
    assert run(repo, out, base, head, make_cfg(attack_globs=["notes/bad.md"])) == OK
    assert "attack" in (out / "attacks.md").read_text()
    assert "src/blob.bin (+0/-0)" in (out / "area-backend.md").read_text()


def test_an_area_name_cannot_escape_the_out_dir(two_commits, tmp_path):
    repo, base, head = two_commits
    out = tmp_path / "pkg"
    run(repo, out, base, head, make_cfg(areas={"../evil": ["src/**"]}))
    assert not (tmp_path / "evil.md").exists()
    assert (out / "area-.._evil.md").exists()


def test_a_glob_cannot_read_outside_the_repo(two_commits, tmp_path):
    repo, base, head = two_commits
    (tmp_path / "secret.md").write_text("## Attack list\n- outside\n")
    out = tmp_path / "pkg"
    run(repo, out, base, head, make_cfg(attack_globs=["../secret.md"]))
    assert "outside" not in (out / "attacks.md").read_text()


def _names(out):
    index = (out / "INDEX.md").read_text()
    rows = [ln for ln in index.splitlines() if ln.startswith("| ") and not ln.startswith("| area") and "---" not in ln]
    return [ln.split("|")[1].strip() for ln in rows]


def test_risk_area_is_listed_first_even_when_smallest_and_last_by_name(repo, tmp_path):
    base = commit(repo, "base")
    put(repo, "aaa/x.txt", "".join(f"line {i}\n" for i in range(5)))
    put(repo, "bbb/x.txt", "".join(f"line {i}\n" for i in range(50)))
    put(repo, "src/secure_zz.py", "x = 1\n")
    head = commit(repo, "head")
    cfg = make_cfg(areas={"aaa": ["aaa/**"], "bbb": ["bbb/**"], "zrisk": ["src/**"]})
    out = tmp_path / "pkg"
    assert run(repo, out, base, head, cfg) == OK
    assert _names(out) == ["zrisk", "bbb", "aaa"]


def test_patches_and_risk_terms_survive_color_always(two_commits, tmp_path, monkeypatch):
    repo, base, head = two_commits
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "color.ui")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "always")
    out = tmp_path / "pkg"
    assert run(repo, out, base, head, make_cfg()) == OK
    assert b"\x1b[" not in (out / "area-backend.patch").read_bytes()
    assert "terms: token" in (out / "area-backend.md").read_text()


def test_code_fences_do_not_leak_into_attacks(two_commits, tmp_path):
    repo, base, head = two_commits
    put(repo, "notes/H.md", "## Attack list\n\n- real attack\n```\n- fenced item\n## Not heading\n```\n- after fence\n")
    out = tmp_path / "pkg"
    run(repo, out, base, head, make_cfg(attack_globs=["notes/H.md"]))
    text = (out / "attacks.md").read_text()
    assert "```" not in text and "fenced item" not in text and "Not heading" not in text
    assert "real attack" in text and "after fence" in text


def test_an_unfilled_plan_or_key_glob_is_reported_not_silently_none(two_commits, tmp_path, capsys):
    repo, base, head = two_commits
    cfg = make_cfg(attack_globs=["p{key}/HANDOFF.md", "{plan}/ATTACKS.md"])
    out = tmp_path / "pkg"
    capsys.readouterr()
    assert run(repo, out, base, head, cfg) == OK
    attacks = (out / "attacks.md").read_text()
    assert "p{key}/HANDOFF.md" in attacks and "{plan}/ATTACKS.md" in attacks and "skipped" in attacks
    assert "skipped" in (out / "INDEX.md").read_text()
    assert "p{key}/HANDOFF.md" in capsys.readouterr().err


def test_plan_fills_the_plan_glob(two_commits, tmp_path):
    repo, base, head = two_commits
    put(repo, "plan9/ATTACKS.md", "## Attack list\n- plan attack\n")
    out = tmp_path / "pkg"
    assert run(repo, out, base, head, make_cfg(attack_globs=["{plan}/ATTACKS.md"]), "--plan", "plan9") == OK
    text = (out / "attacks.md").read_text()
    assert "plan attack" in text and "skipped" not in text
