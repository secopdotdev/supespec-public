"""orchkit.layout: the reader of layout.toml, the project standard."""

import ast
import datetime
from pathlib import Path

import pytest

from orchkit import layout

PACKAGE = Path(__file__).resolve().parents[2] / "plugins" / "supespec" / "orchkit"
TABLE = (PACKAGE / "layout.toml").read_text(encoding="utf-8")
DAY = datetime.date(2026, 12, 25)
TEMPLATED = ["plan", "design", "handoff", "review", "research", "decision", "rca", "acceptance", "finding"]


@pytest.fixture(scope="module")
def table():
    return layout.load()


def broken(tmp_path, old, new):
    assert old in TABLE, old
    path = tmp_path / "layout.toml"
    path.write_text(TABLE.replace(old, new, 1), encoding="utf-8")
    return path


# --- load ----------------------------------------------------------------

def test_load_reads_the_shipped_table(table):
    assert table.types["plan"].place == "docs/superpowers/plans"
    assert table.files["progress"] == "progress.md"
    assert "verify" in table.commands["verbs"]


def test_load_accepts_a_given_path(tmp_path):
    path = tmp_path / "other.toml"
    path.write_text(TABLE, encoding="utf-8")
    assert layout.load(path).types.keys() == layout.load().types.keys()


def test_a_missing_table_is_an_error(tmp_path):
    with pytest.raises(layout.LayoutError, match="nope.toml"):
        layout.load(tmp_path / "nope.toml")


@pytest.mark.parametrize("data", [b"[types", b"\xff\xfe", b""])
def test_bad_or_empty_toml_is_an_error(tmp_path, data):
    path = tmp_path / "layout.toml"
    path.write_bytes(data)
    with pytest.raises(layout.LayoutError):
        layout.load(path)


@pytest.mark.parametrize("old, new, named", [
    ("version = 1", "version = 2", "version"),
    ("version = 1", "version = 1\nsurprise = 1", "surprise"),
    ('template = "plan.md"', 'template = "plan.md"\nplacce = "x"', "placce"),
    ('tests = "tests"', 'tests = "tests"\nspare = "x"', "spare"),
    ('place = "docs/rca"', 'place = "../rca"', "types.rca.place"),
    ('place = "docs/rca"', 'place = "/srv/rca"', "types.rca.place"),
    ('old = ["rca", "docs/rcas"]', 'old = ["a/../.."]', "types.rca.old"),
    ('progress = "progress.md"', 'progress = "../progress.md"', "files.progress"),
    ('old = ["rca", "docs/rcas"]', 'old = "rca"', "types.rca.old"),
    ('place = "docs/rca"', 'place = "docs/{wat}"', "types.rca.place"),
    ('place = "docs/rca"', 'place = "docs/acceptance"', "types.acceptance"),
    ('template = "rca.md"', 'template = "gone.md"', "types.rca.template"),
    ('writer = "debugger-sonnet, auditor-opus"\n', "", "types.rca.writer"),
])
def test_a_broken_table_names_the_key(tmp_path, old, new, named):
    with pytest.raises(layout.LayoutError, match=named.replace(".", r"\.")):
        layout.load(broken(tmp_path, old, new))


def test_python_writes_no_path_the_table_owns(table):
    """The table is the only place a path is written."""
    owned = {t.place for t in table.types.values()} | {o for t in table.types.values() for o in t.old if "/" in o}
    owned |= set(table.files.values())
    source = ast.parse((PACKAGE / "layout.py").read_text(encoding="utf-8"))
    strings = [n.value for n in ast.walk(source) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    assert not [s for s in strings for p in owned if p in s and "\n" not in s]


# --- slug and target -----------------------------------------------------

@pytest.mark.parametrize("text, want", [
    ("Restore Drill", "restore-drill"),
    ("  --A_b.c!! ", "a-b-c"),
    ("Café déjà", "cafe-deja"),
    ("../../etc/passwd", "etc-passwd"),
])
def test_slug(text, want):
    assert layout.slug(text) == want


@pytest.mark.parametrize("text", ["", "   ", "---", "日本語", "/.."])
def test_slug_of_nothing_is_an_error(text):
    with pytest.raises(layout.LayoutError):
        layout.slug(text)


@pytest.mark.parametrize("type_, kw, want", [
    ("plan", {}, "docs/superpowers/plans/2026-12-25-my-topic.md"),
    ("design", {}, "docs/superpowers/specs/2026-12-25-my-topic-design.md"),
    ("review", {}, "docs/reviews/2026-12-25-my-topic-review.md"),
    ("ledger", {}, "docs/reviews/2026-12-25-my-topic-ledger.md"),
    ("research", {}, "docs/research/my-topic/2026-12-25-my-topic.md"),
    ("research", {"folder_topic": "Older Work"}, "docs/research/older-work/2026-12-25-my-topic.md"),
    ("decision", {"number": 7}, "docs/decisions/0007-my-topic.md"),
    ("finding", {}, "docs/findings/my-topic.md"),
    ("spec", {"number": 3}, "specs/003-my-topic"),
    ("constitution", {}, ".specify/memory/constitution.md"),
])
def test_target(table, type_, kw, want):
    assert layout.target(table, type_, "My Topic", day=DAY, **kw) == want


def test_target_takes_an_iso_string_day(table):
    assert layout.target(table, "rca", "x", day="2026-01-02") == "docs/rca/2026-01-02-x.md"


@pytest.mark.parametrize("type_, topic, kw", [
    ("nosuch", "x", {}),
    ("plan", "", {}),
    ("plan", "日本", {}),
    ("decision", "x", {}),
    ("decision", "x", {"number": 0}),
    ("decision", "x", {"number": 10000}),
    ("plan", "x", {"folder_topic": "y"}),
])
def test_target_refuses(table, type_, topic, kw):
    with pytest.raises(layout.LayoutError):
        layout.target(table, type_, topic, day=DAY, **kw)


def test_target_refuses_a_date_that_does_not_exist(table):
    with pytest.raises(layout.LayoutError):
        layout.target(table, "plan", "x", day="2026-13-45")


# --- skipped -------------------------------------------------------------

@pytest.mark.parametrize("rel, want", [
    ("node_modules/a/plan.md", True),
    ("a/b/archive/x.md", True),
    ("scratch-old/x.md", True),
    ("vendor-lib/x.md", True),
    ("docs/README.md", True),
    ("docs/research/t/sources/x.md", True),
    ("docs/plans/x.md", False),
    ("docs/build.md", False),
])
def test_skipped(table, rel, want):
    assert layout.skipped(table, rel) is want


# --- classify ------------------------------------------------------------

@pytest.mark.parametrize("rel, want", [
    ("README.md", "readme"),
    ("CLAUDE.md", "instructions"),
    ("progress.md", "progress"),
    ("roadmap.md", "overview"),
    (".specify/memory/constitution.md", "constitution"),
    ("./docs/superpowers/plans/2026-01-01-a.md", "plan"),
    ("docs/superpowers/plans/reviews/x-ledger.md", "ledger"),
    ("docs/superpowers/plans/reviews/x.md", "review"),
    ("docs/reviews/2026-01-01-a-rulings.md", "rulings"),
    ("docs/reviews/notes.md", "review"),
    ("docs/a/b/reviews/x.md", "review"),
    ("specs/001-foo/plan.md", "spec"),
    ("specs/001-foo/contracts/api.yaml", "spec"),
    ("research/topic/data.csv", "research"),
    ("adr/RESERVED.tsv", "decision"),
    ("contracts/api.md", "contract"),
    ("HANDOFF.md", "handoff"),
    ("notes/big-plan.md", "plan"),
])
def test_classify(table, rel, want):
    assert layout.classify(table, rel) == want


@pytest.mark.parametrize("rel", [
    "", ".", "/etc/plan.md", "../plan.md", "docs/../../plan.md",
    "docs/guide.md", "src/app/plan.py", "contracts/Token.sol", "plans/run.json",
    "tests/fixtures/plan.md", "docs/a/README.md", "specs/foo/plan.md", "reviews.txt",
])
def test_classify_is_none_when_unsure(table, rel):
    assert layout.classify(table, rel) is None
    assert layout.problems(table, rel) == []


@pytest.mark.parametrize("text, want", [
    ("---\ntype: rca\n---\n# x\n", "rca"),
    ('---\r\ndate: 2026-01-01\r\ntype: "handoffs"\r\n---\r\n', "handoff"),
    ("---\ntype: spec\n---\n", None),
    ("---\ntype: user\n---\n", None),
    ("# x\ntype: rca\n", None),
    ("---\ntype: rca\n", None),
    ("", None),
])
def test_classify_reads_frontmatter(table, text, want):
    assert layout.classify(table, "docs/guide.md", text) == want


def test_a_place_beats_frontmatter(table):
    assert layout.classify(table, "docs/rca/x.md", "---\ntype: plan\n---\n") == "rca"


# --- problems ------------------------------------------------------------

@pytest.mark.parametrize("rel", [
    "docs/superpowers/plans/2026-01-01-a.md",
    "docs/superpowers/plans/small-changes.md",
    "docs/superpowers/plans/2026-01-01-a.md.tasks.json",
    "docs/superpowers/specs/2026-01-01-a-design.md",
    "docs/reviews/2026-01-01-a-review.md",
    "docs/reviews/2026-01-01-a-ledger.md",
    "docs/decisions/0001-a.md",
    "docs/decisions/operator-rulings.md",
    "docs/decisions/RESERVED.tsv",
    "docs/findings/a-thing.md",
    "specs/001-Foo_Bar/Anything At All.md",
    "docs/research/topic/Notes.md",
    "docs/research/topic/proto/My File.py",
    "docs/research/topic/reviews/x.md",
    "README.md",
    "node_modules/x/HANDOFF.md",
])
def test_no_problems(table, rel):
    assert layout.problems(table, rel) == []


def rights(found):
    return {p.kind: p.right for p in found}


@pytest.mark.parametrize("rel, want", [
    ("docs/plans/2026-01-01-foo.md", {"place": "docs/superpowers/plans/2026-01-01-foo.md"}),
    ("docs/plans/2026-01-01-foo-plan.md", {"place": "docs/superpowers/plans/2026-01-01-foo.md",
                                           "name": "docs/superpowers/plans/2026-01-01-foo.md"}),
    ("docs/superpowers/plans/Foo_Bar-2026-01-01.md", {"name": "docs/superpowers/plans/2026-01-01-foo-bar.md"}),
    ("docs/reviews/2026-01-01-foo.md", {"name": "docs/reviews/2026-01-01-foo-review.md"}),
    ("docs/superpowers/specs/2026-01-01-foo.md", {"name": "docs/superpowers/specs/2026-01-01-foo-design.md"}),
    ("docs/handoffs/old/2026-01-01-a.md", {"place": "docs/handoffs/2026-01-01-old-a.md",
                                           "name": "docs/handoffs/2026-01-01-old-a.md"}),
    ("adr/7-use-x.md", {"place": "docs/decisions/0007-use-x.md", "name": "docs/decisions/0007-use-x.md"}),
    ("docs/adr/ADR-012-y.md", {"place": "docs/decisions/0012-y.md", "name": "docs/decisions/0012-y.md"}),
    ("adr/RESERVED.tsv", {"place": "docs/decisions/RESERVED.tsv"}),
    ("findings/Bad_Thing.md", {"place": "docs/findings/bad-thing.md", "name": "docs/findings/bad-thing.md"}),
    ("research/My Topic/sub/Raw.txt", {"place": "docs/research/my-topic/sub/Raw.txt",
                                      "name": "docs/research/my-topic/sub/Raw.txt"}),
    ("research/topic/notes.md", {"place": "docs/research/topic/notes.md"}),
    ("docs/research/My_Topic/notes.md", {"name": "docs/research/my-topic/notes.md"}),
    ("docs/research/2026-01-01-foo.md", {"place": "docs/research/foo/2026-01-01-foo.md"}),
])
def test_problems_and_the_right_path(table, rel, want):
    assert rights(layout.problems(table, rel)) == want


def test_a_declared_research_file_has_its_name_judged(table):
    text = "---\ntype: research\n---\n"
    found = layout.problems(table, "docs/research/t/2026-01-01-ok.md", text)
    assert found == []
    [problem] = layout.problems(table, "docs/research/t/notes.md", text)
    assert (problem.kind, problem.right) == ("name", None)
    assert "date" in problem.why


@pytest.mark.parametrize("rel, missing", [
    ("docs/plans/foo.md", "date"),
    ("docs/superpowers/plans/2026-13-45-foo.md", "date"),
    ("HANDOFF.md", "date"),
    ("docs/decisions/use-x.md", "number"),
    ("docs/findings/日本.md", "topic"),
])
def test_right_is_none_when_a_person_is_needed(table, rel, missing):
    found = layout.problems(table, rel)
    assert found and all(p.right is None for p in found)
    assert any(missing in p.why for p in found)


@pytest.mark.parametrize("rel", ["docs/plans/2026-01-01-foo-plan.md", "findings/A.md", "docs/reviews/2026-01-01-x.md",
                                 "research/T T/a.md", "adr/1-a.md", "docs/a/reviews/2026-01-01-b.md"])
def test_a_right_path_has_no_problem_of_its_own(table, rel):
    for problem in layout.problems(table, rel):
        assert layout.problems(table, problem.right) == []


@pytest.mark.parametrize("rel, want", [
    ("findings/group/x.md", "docs/findings/group-x.md"),
    ("docs/findings/group/x.md", "docs/findings/group-x.md"),
    ("findings/Big Group/deep/x.md", "docs/findings/big-group-deep-x.md"),
    ("findings/group/group-x.md", "docs/findings/group-x.md"),
    ("findings/group/group.md", "docs/findings/group.md"),
    ("findings/group/grouped.md", "docs/findings/group-grouped.md"),
    ("docs/plans/v2/2026-01-01-a-plan.md", "docs/superpowers/plans/2026-01-01-v2-a.md"),
    ("docs/reviews/r19/2026-01-01-a-ledger.md", "docs/reviews/2026-01-01-r19-a-ledger.md"),
    ("adr/api/3-x.md", "docs/decisions/0003-api-x.md"),
    ("adr/api/operator-rulings.md", "docs/decisions/operator-rulings.md"),
])
def test_a_subfolder_becomes_a_topic_prefix(table, rel, want):
    found = layout.problems(table, rel)
    assert found and {p.right for p in found} == {want}
    assert layout.problems(table, want) == []


@pytest.mark.parametrize("rel, want", [
    ("reviews/2026-01-01-x-rereview.md", "docs/reviews/2026-01-01-x-re-review.md"),
    ("docs/reviews/2026-01-01-rereview.md", "docs/reviews/2026-01-01-re-review.md"),
])
def test_a_rereview_is_a_re_review(table, rel, want):
    assert {p.right for p in layout.problems(table, rel)} == {want}
    assert layout.problems(table, want) == []


@pytest.mark.parametrize("name, want", [("evidence", True), ("sources", True), ("run-evidence", True),
                                        ("tests", False), ("archive", False)])
def test_supporting_folders(table, name, want):
    assert layout.supporting(table, name) is want


def test_kept():
    keep = ["a.md", "d/"]
    assert [layout.kept(keep, rel) for rel in ("a.md", "d/x/y.md", "da/x.md", "b.md")] == [True, True, False, False]


def test_a_subfolder_with_no_ascii_name_needs_a_person(table):
    found = layout.problems(table, "findings/日本/x.md")
    assert found and all(p.right is None for p in found)


@pytest.mark.parametrize("rel", ["docs/acceptance/2026-01-01-pilot-evidence/a.md", "x-evidence/plan.md"])
def test_a_folder_of_evidence_is_skipped(table, rel):
    assert layout.skipped(table, rel)
    assert layout.problems(table, rel) == []


def test_the_suffix_is_for_folders_only(table):
    assert not layout.skipped(table, "docs/findings/no-evidence")
    assert not layout.skipped(table, "docs/evidence-notes/x.md")


@pytest.mark.parametrize("text, want", [
    ("supespec 0.4.0 routing", "supespec-0.4.0-routing"),
    ("v1.2", "v1.2"),
    ("a.b", "a-b"),
    ("1..2", "1-2"),
    (".5 x 5.", "5-x-5"),
    ("v.1", "v-1"),
])
def test_slug_keeps_a_dot_only_between_digits(text, want):
    assert layout.slug(text) == want


@pytest.mark.parametrize("rel", ["docs/superpowers/plans/2026-11-17-supespec-0.4.0-routing.md",
                                 "docs/findings/python-3.14.md", "docs/research/python-3.14/2026-01-01-a.md"])
def test_a_version_number_is_a_good_name(table, rel):
    assert layout.problems(table, rel) == []


@pytest.mark.parametrize("rel, want", [
    ("docs/findings/a.b.md", "docs/findings/a-b.md"),
    ("docs/plans/2026-01-01-v0.4.0.md", "docs/superpowers/plans/2026-01-01-v0.4.0.md"),
])
def test_other_dots_are_not(table, rel, want):
    assert {p.right for p in layout.problems(table, rel)} == {want}


def test_a_version_is_not_a_decision_number(table):
    assert all(p.right is None for p in layout.problems(table, "adr/1.5-upgrade.md"))


# --- the map and the templates -------------------------------------------

def test_as_map(table):
    lines = layout.as_map(table).splitlines()
    assert lines[0] == "# Generated by orchkit layout map; change layout.toml"
    rows = [line.split("\t") for line in lines if not line.startswith("#")]
    assert all(len(row) == 4 for row in rows)
    types = [row[0] for row in rows]
    assert len(types) == len(set(types))
    assert set(types) == set(table.types) | {"progress", "overview", "done", "intent", "state", "scratch", "sdd",
                                             "worktree"}
    by = {row[0]: row for row in rows}
    assert by["plan"][1:3] == ["docs/superpowers/plans/", "YYYY-MM-DD-topic.md"]
    assert by["decision"][2] == "NNNN-topic.md"
    assert by["progress"][1] == "progress.md"
    assert "STATE.md" in by["state"][2]
    assert by["worktree"][1] == ".claude/worktrees/<name>/"


def test_every_templated_type_is_the_listed_set(table):
    assert sorted(t for t, v in table.types.items() if v.template) == sorted(TEMPLATED)


@pytest.mark.parametrize("name", TEMPLATED)
def test_template(table, name):
    path = table.template_path(name)
    text = path.read_text(encoding="utf-8")
    head = text.split("---\n")[1]
    keys = [line.split(":")[0] for line in head.splitlines()]
    assert {"type", "date", "item", "status"} <= set(keys)
    assert f"type: {name}\n" in head and "date: {{DATE}}\n" in head and "item: {{ITEM}}\n" in head
    assert "{{TITLE}}" in text
    assert set(__import__("re").findall(r"\{\{(\w+)\}\}", text)) <= {"TITLE", "DATE", "ITEM", "NUMBER"}
    if name == "plan":
        assert "| ID | Task | Done when | Needs | State | Proof |" in text
    if name == "finding":
        assert {"id", "severity"} <= set(keys)


def test_a_type_without_a_template_says_so(table):
    with pytest.raises(layout.LayoutError):
        table.template_path("spec")
