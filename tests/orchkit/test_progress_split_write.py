"""`orchkit progress split`: the files it builds and writes. Invented pages; the date is passed in."""
import json
from types import SimpleNamespace

import pytest

from orchkit import progress_index as pi, progress_split_write as sw, progress_write
from test_progress_read import git, make_repo, run

TODAY = "2030-05-05"
PLANS = "docs/superpowers/plans"
SMALL = f"{PLANS}/small-changes.md"
CFG = {"progress": {"page": "progress.md", "plan_dir": PLANS, "done_page": "docs/progress-done.md",
                    "overview": "roadmap.md"}, "project": {"integration_branch": "main"}}
RULINGS = "## Operator rulings\r\n\r\n- Keep it small.  \r\n\r\n```\r\n## not a heading\r\n```\r\n\r\n"
PAGE = """# Progress

**Goal:** Ship the widget.

## Sequence to 100%

| Item | Done when | Check | Needs | State |
|---|---|---|---|---|
| A-1 | parts listed | `make list` | - | done 2029-01-02 |
| B-1 | frame built | frame stands | C-1 | open |
| C-1 | paint chosen | swatch | B-1 | open |
| D-1 | key bought | receipt | - | blocked |
| E-1 | logo drawn | | - | done |

## Waiting on you

| Question | Plan | Blocks |
|---|---|---|
| Which paint? Pick: blue | C-1 | painting |

## Carry-over

| Open task | From plan | Why it is open | Target plan |
|---|---|---|---|
| sand the edges | A-1 | no sander | nowhere |

## Deferred

| Date | Idea | Source plan | Suggested for |
|---|---|---|---|
| 2029-01-01 | a second widget | B-1 | - |

## Steps only you can do

1. Sign the form:
   ```
   sign --now
   ```

## Resume point

halfway through the frame

""".replace("\n", "\r\n") + RULINGS


def tree(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() if p.is_file() else None
            for p in root.rglob("*") if ".git" not in p.relative_to(root).parts}


def put(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


@pytest.fixture
def proj(tmp_path):
    root = tmp_path / "proj"
    put(root, "progress.md", PAGE)
    return root


def split(root):
    result = sw.build(root, CFG, TODAY)
    sw.write(root, result.files)
    return result


def text(root, rel):
    return (root / rel).read_bytes().decode("utf-8")


def rows(root):
    return {r.id: r for r in pi.read_index(text(root, "progress.md"))}


def tasks(root, path):
    return pi.read_plan(text(root, path)).tasks


def all_tasks(root, result):
    return {t.id: t for _id, path, _new in result.plans for t in tasks(root, path)}


def test_build_writes_nothing(proj):
    before = tree(proj)
    sw.build(proj, CFG, TODAY)
    assert tree(proj) == before


def test_archive_equals_input_and_rulings_are_byte_for_byte(proj):
    split(proj)
    assert (proj / sw.ARCHIVE).read_bytes() == PAGE.encode()
    assert (proj / sw.RULINGS).read_bytes() == RULINGS.encode()


def test_index_plans_done_page_and_settings(proj):
    result = split(proj)
    page = text(proj, "progress.md")
    assert "**Goal:** Ship the widget." in page and "halfway" not in page and "A-1" not in page
    by_path = {path: ident for ident, path, _ in result.plans}
    assert all(path == rows(proj)[i].path for path, i in by_path.items() if i in rows(proj))
    finished = result.ids["E-1"].partition(".")[0]
    assert all_tasks(proj, result)[result.ids["E-1"]].proof == "split: recorded done on the old page"
    assert finished not in rows(proj)
    assert f"| {finished} |" in text(proj, "docs/progress-done.md")
    done = all_tasks(proj, result)[result.ids["A-1"]]
    assert (done.state.kind, done.state.arg, done.proof) == ("done", "2029-01-02", "`make list`")
    assert all_tasks(proj, result)[result.ids["D-1"]].state.arg == "you"
    assert text(proj, "roadmap.md").startswith("For people.")
    deny = json.loads(text(proj, ".claude/settings.json"))["permissions"]["deny"]
    assert {"Read(./roadmap.md)", "Read(./docs/progress-archive.md)"} <= set(deny)
    assert not any("halfway" in (data or b"").decode() for rel, data in tree(proj).items()
                   if rel not in (sw.ARCHIVE, "progress.md"))


def test_section_rows_become_tasks(proj):
    result = split(proj)
    every = all_tasks(proj, result)
    made = {every[i].title: (i, every[i]) for i in result.extra}
    paint_id, paint = made["Which paint?"]
    assert paint_id.partition(".")[0] == result.ids["C-1"].partition(".")[0]
    assert paint.state.arg == "you"
    path = rows(proj)[paint_id.partition(".")[0]].path
    assert "Waiting on you: Which paint? Pick: blue" in text(proj, path)
    sand_id, sand = made["sand the edges"]  # its source is a done row, whose plan takes no open task
    assert sand_id.startswith("S.") and result.ids["A-1"].partition(".")[0] not in rows(proj)
    assert "no sander" in sand.done_when and sand.state.kind == "open"
    assert made["a second widget (Later)"][0].partition(".")[0] == result.ids["B-1"].partition(".")[0]
    step_id, step = made["Sign the form:"]
    assert step_id.startswith("S.") and step.state.arg == "you"
    assert "sign --now" in text(proj, SMALL)


def test_a_cycle_between_plans_is_broken_and_listed(proj):
    result = split(proj)
    b, c = (result.ids[i] for i in ("B-1", "C-1"))
    assert result.cycles == [(b, c)]  # the earlier task loses its need
    every = all_tasks(proj, result)
    assert every[b].state.kind == "open" and pi.waits(every[c].state) == [b]
    assert any(old == b and "cycle" in why for old, why in result.unmatched)
    assert f"on {c} left out" in text(proj, rows(proj)[b.partition(".")[0]].path)


def test_a_broken_cycle_leaves_the_source_lines_for_the_later_checks(proj, monkeypatch):
    seen: list = []
    account = sw.accounting.account

    def with_a_leftover(page, placed, rows_seen):
        return [*account(page, placed, rows_seen), SimpleNamespace(line=min(rows_seen), heading="Plans")]

    monkeypatch.setattr(sw.accounting, "account", with_a_leftover)
    monkeypatch.setattr(sw.source_check, "unmoved_refusal", lambda source, line: seen.append(source))
    assert split(proj).cycles
    assert seen and all(isinstance(source, list) for source in seen)


def test_a_full_small_plan_spills_into_a_new_plan(proj):
    put(proj, "progress.md", "# Progress\n\n## Deferred\n\n" + "".join(f"- idea {n}\n" for n in range(20)))
    result = split(proj)
    assert len(tasks(proj, SMALL)) == 15
    assert len(result.extra) == 20 and len(all_tasks(proj, result)) == 20


def test_a_standard_plan_gets_a_row_and_is_not_changed(proj):
    rel = f"{PLANS}/2029-01-01-old.md"
    standard = ("---\ntype: plan\ndate: 2029-01-01\nitem: R10\nstatus: open\n---\n# Old work Implementation Plan\n\n"
                "## Tasks\n\n| ID | Task | Done when | Needs | State | Proof |\n|---|---|---|---|---|---|\n"
                "| R10.1 | t | d | - | open | |\n")
    put(proj, rel, standard)
    result = split(proj)
    assert text(proj, rel) == standard
    assert rows(proj)["R10"].path == rel
    assert result.ids["B-1"] == "R11.1"  # the first row that can start


def test_a_linked_plan_takes_the_table(proj):
    rel = f"{PLANS}/frame.md"
    put(proj, rel, "# Frame Implementation Plan\n\n### Task 1: cut\n\ntext kept\n")
    put(proj, "progress.md", PAGE.replace("frame stands", f"[plan]({rel})"))
    result = split(proj)
    assert result.ids["B-1"].endswith(".2")
    body = text(proj, rel)
    assert "### Task 1: cut\n\ntext kept\n" in body and "## Notes\n\n### R1.2\n" in body
    assert result.ids["B-1"] in [t.id for t in tasks(proj, rel)]


def test_progress_check_passes_on_the_result(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    repo = make_repo(tmp_path / "repo", {"progress.md": PAGE})
    split(repo)
    git(repo, "add", "--", "progress.md", "docs", ".claude")
    git(repo, "commit", "-m", "split")
    monkeypatch.chdir(repo)
    code, out, err = run(capsys, "check")
    assert code == 0, out + err


def test_a_failure_in_the_last_write_leaves_the_tree_unchanged(proj, monkeypatch):
    put(proj, ".claude/settings.json", '{"model": "x"}\n')
    result = sw.build(proj, CFG, TODAY)
    assert list(result.files)[-1] == "progress.md"
    before, real = tree(proj), progress_write.save

    def failing(root, path, body):
        if path.name == "progress.md" and body != PAGE:
            raise OSError("disk full")
        real(root, path, body)

    monkeypatch.setattr(progress_write, "save", failing)
    with pytest.raises(OSError):
        sw.write(proj, result.files)
    assert tree(proj) == before


@pytest.mark.parametrize("rel", ["progress.md", "docs", PLANS, ".claude/settings.json"])
def test_a_symlink_is_refused(tmp_path, proj, rel):
    outside = tmp_path / "outside"
    target = proj / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    if rel == "progress.md":
        target.rename(outside)
    elif rel.endswith(".json"):
        outside.write_bytes(b"{}")
    else:
        outside.mkdir()
    target.symlink_to(outside)
    before = tree(tmp_path)
    with pytest.raises(progress_write.Refused):
        split(proj)
    assert tree(tmp_path) == before


def test_write_refuses_a_path_outside_the_repo(proj):
    with pytest.raises(progress_write.Refused):
        sw.write(proj, {"a.md": b"x", "../out.md": b"x"})
    assert not (proj / "a.md").exists()


@pytest.mark.parametrize("rel", [sw.ARCHIVE, sw.RULINGS, "roadmap.md"])
def test_a_hand_written_file_is_never_written_over(proj, rel):
    put(proj, rel, "mine\n")
    before = tree(proj)
    with pytest.raises(progress_write.Refused):
        split(proj)
    assert tree(proj) == before


def test_a_split_page_is_refused(proj):
    split(proj)
    with pytest.raises(progress_write.Refused):
        sw.build(proj, CFG, TODAY)


def test_waiting_and_steps_headings_at_h3_become_tasks(tmp_path):
    root = tmp_path / "h3"
    put(root, "progress.md", PAGE.split("## Waiting on you")[0] + """### Waiting on you

- Which colour?

## Notes

### Steps only you can do

1. Sign the form
2. Post the key:
   ```
   post --now
   ```

### Other

- kept aside
""")
    result = split(root)
    every = all_tasks(root, result)
    made = {every[i].title: every[i] for i in result.extra}
    assert set(made) == {"Which colour?", "Sign the form", "Post the key:"}
    assert all(t.state.arg == "you" for t in made.values())
    assert [f.name for f in result.left] == ["kept aside"]
    assert "post --now" in text(root, SMALL)
    assert "Which colour" not in text(root, "progress.md")


def test_h3_steps_before_the_first_section_are_not_copied_into_the_header(tmp_path):
    root = tmp_path / "top"
    put(root, "progress.md", "# Progress\n\n**Goal:** Ship.\n\n### Steps only you can do\n\n- Sign the form\n")
    result = split(root)
    assert [t.title for t in all_tasks(root, result).values()] == ["Sign the form"]
    page = text(root, "progress.md")
    assert "**Goal:** Ship." in page and "Sign the form" not in page and not result.left
