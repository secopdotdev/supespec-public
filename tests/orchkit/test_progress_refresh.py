"""`orchkit progress refresh` and `adopt`: zone bodies from real git repos under tmp_path. No network."""
import re
import subprocess
from pathlib import Path

import pytest

from orchkit import cli, progress, progress_page as pp

PLANS = "docs/superpowers/plans"
NOW = 1795435200  # 2026-11-23T12:00:00Z
OBJECTIVES_HEAD = "| Requirement | Spec stories | Plans | Done |\n|---|---|---|---|\n"
CONFLICT = re.compile(r"^(<{7}|={7}|>{7})( |$)", re.M)


def git(cwd, *args):
    cmd = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false", *args]
    done = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, f"git {args}: {done.stderr}"
    return done.stdout.strip()


def commit(cwd, name, text="x\n", msg=None):
    path = Path(cwd) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    git(cwd, "add", name)
    git(cwd, "commit", "-m", msg or f"add {name}")
    return git(cwd, "rev-parse", "HEAD")


def write(root, rel, text):
    path = Path(root) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def plan_text(title, goal, tasks=3, spec=None):
    spec_line = f"**Spec:** specs/{spec}/spec.md\n" if spec else ""
    return f"# {title} Implementation Plan\n\n**Goal:** {goal}\n{spec_line}\n" + "".join(f"### Task {n}: step\n" for n in range(1, tasks + 1))


def state_text(plan, updated="2026-11-23T11:00:00Z", done="8/12; last T8 a1b2c3d", blockers="none", status="building"):
    return (f"# STATE {plan}\nUpdated: {updated}\nStatus: {status}\nDone: {done}\nNext: T9\nBlockers: {blockers}\n"
            "Ledger: .superpowers/sdd/run-1/ledger.md\nHandoff: none\nQuestions: none\n")


def merge_branch(repo, name, subject=None):
    git(repo, "checkout", "-b", name)
    commit(repo, f"{name}.txt")
    git(repo, "checkout", "main")
    git(repo, "merge", "--no-ff", name, "-m", subject or f"Merge branch '{name}'")


def run(cwd, monkeypatch, *args):
    monkeypatch.chdir(cwd)
    return cli.main(["progress", *args])


def zone_rows(text, zone):
    return [cells for _i, cells in pp._data_rows(pp.parse(text).zones[zone])]


def row_of(text, plan_path, zone="plans"):
    for cells in zone_rows(text, zone):
        if f"({plan_path})" in cells[0]:
            return cells
    raise AssertionError(f"no row for {plan_path}")


def outside(text):
    """The page with every zone body cut out: the hand-written bytes."""
    spans = sorted(pp.parse(text).spans.values(), reverse=True)
    for start, end in spans:
        text = text[:start] + text[end:]
    return text


def set_cell(text, plan_path, index, value):
    """Set one cell of the Plans-table row of `plan_path` (the other tables link plans too)."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("|") and f"({plan_path})" in line and len(pp._cells(line)) == 5:
            cells = pp._cells(line)
            cells[index] = value
            lines[i] = "| " + " | ".join(cells) + " |"
            return "\n".join(lines)
    raise AssertionError(plan_path)


def set_note(text, plan_path, note):
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("|") and f"({plan_path})" in line:
            cells = pp._cells(line)
            if len(cells) != 5:  # an Objectives row links the plan too
                continue
            cells[4] = note.replace("|", "\\|")
            lines[i] = "| " + " | ".join(cells) + " |"
            return "\n".join(lines)
    raise AssertionError(plan_path)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setenv("ORCHKIT_TEST_CLOCK", "1")
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW))


@pytest.fixture(autouse=True)
def legacy_template(monkeypatch):
    """`init` and `adopt` write the legacy page here: these tests cover the old layout."""
    text = (Path(__file__).parent / "fixtures" / "progress-legacy.md").read_text(encoding="utf-8")
    monkeypatch.setattr(progress, "_template", lambda: text)


class Project:
    pay =f"{PLANS}/pay-flow.md"
    mail = f"{PLANS}/mail-receipts.md"
    site = f"{PLANS}/docs-site.md"

    def __init__(self, tmp_path, monkeypatch):
        self.main = tmp_path / "proj"
        self.main.mkdir()
        self.feat = tmp_path / "feat"
        git(self.main, "init", "-b", "main")
        commit(self.main, "README.md")
        write(self.main, "specs/003-pay/spec.md", "# Feature Specification: Card Payments\n\nstory\n")
        write(self.main, self.pay, plan_text("Card Payment", "Customers pay by card.", 3, "003-pay"))
        write(self.main, self.mail, plan_text("Receipt Emails", "A receipt email is sent after each payment.", 12))
        write(self.main, self.site, plan_text("Docs Site", "Publish the user documentation.", 0))
        git(self.main, "add", "specs", PLANS)
        git(self.main, "commit", "-m", "plans and spec")
        merge_branch(self.main, "pay-flow")
        assert run(self.main, monkeypatch, "adopt") == 0
        page = self.page_text()
        page = page.replace(OBJECTIVES_HEAD, OBJECTIVES_HEAD
                            + f"| Pay by card | [story](specs/003-pay/spec.md#us1) | [pay]({self.pay}) | ⬜ |\n"
                            + f"| Receipt emails | | [mail]({self.mail}) | ⬜ |\n", 1)
        (self.main / "progress.md").write_text(page)
        git(self.main, "add", "progress.md")
        git(self.main, "commit", "-m", "progress page")
        git(self.main, "worktree", "add", "-b", "mail-receipts", str(self.feat))
        write(self.feat, ".superpowers/sdd/run-1/STATE.md", state_text(self.mail))

    def page_text(self, root=None):
        return ((root or self.main) / "progress.md").read_text(encoding="utf-8")

    def feat_work(self):
        return commit(self.feat, "receipts.txt")


@pytest.fixture
def proj(tmp_path, monkeypatch):
    return Project(tmp_path, monkeypatch)


def test_refresh_fills_header_plans_missing_resume(proj, monkeypatch):
    assert run(proj.main, monkeypatch, "refresh") == 0
    text = proj.page_text()
    page = pp.parse(text)
    head7 = git(proj.main, "rev-parse", "--short=7", "HEAD")
    assert "- Plans merged: ▰▰▰▱▱▱▱▱▱▱ 1/3\n" in page.zones["header"]
    assert f"- Refreshed: 2026-11-23 ({head7})" in page.zones["header"]
    assert "- Branch of record: main" in page.zones["header"]
    merge_sha = git(proj.main, "log", "--first-parent", "--merges", "-1", "--format=%h", "--abbrev=7")
    pay = row_of(text, proj.pay)
    assert pay[2] == f"✅ {merge_sha}"
    assert pay[3] == "▰▰▰▰▰▰▰▰▰▰ 3/3"
    mail = row_of(text, proj.mail)
    assert mail[2] == "🔶" and mail[3] == "▰▰▰▰▰▰▰▱▱▱ 8/12"
    assert "Card Payments" in pay[1] and "(specs/003-pay/spec.md)" in pay[1]
    assert [c[0] for c in zone_rows(text, "missing")] == ["Receipt emails"]
    assert "🔶 ▰▰▰▰▰▰▰▱▱▱ 8/12" in zone_rows(text, "missing")[0][2]
    assert [o.done_cell for o in page.objectives] == ["✅", "🔶"]
    resume = zone_rows(text, "resume")
    mail_resume = next(c for c in resume if proj.mail in c[0])
    assert mail_resume[3] == "`mail-receipts` at ../feat"  # relative to the project root, never absolute
    assert ".superpowers/sdd/run-1/STATE.md" in mail_resume[4]
    assert mail_resume[1] == "T8 a1b2c3d" and mail_resume[2] == "T9"
    assert not any(proj.pay in c[0] for c in resume)


def test_refresh_is_idempotent(proj, monkeypatch):
    assert run(proj.main, monkeypatch, "refresh") == 0
    first = (proj.main / "progress.md").read_bytes()
    assert run(proj.main, monkeypatch, "refresh") == 0
    assert (proj.main / "progress.md").read_bytes() == first


def test_note_survives_refresh(proj, monkeypatch):
    run(proj.main, monkeypatch, "refresh")
    (proj.main / "progress.md").write_text(set_note(proj.page_text(), proj.mail, "waits on mail provider | key"))
    assert run(proj.main, monkeypatch, "refresh") == 0
    text = proj.page_text()
    assert pp.parse(text).notes[proj.mail] == "waits on mail provider | key"
    assert run(proj.main, monkeypatch, "refresh") == 0
    assert proj.page_text() == text


def test_refresh_keeps_note_of_deleted_plan_visible(proj, monkeypatch):
    run(proj.main, monkeypatch, "refresh")
    (proj.main / "progress.md").write_text(set_note(proj.page_text(), proj.site, "keep for the launch"))
    (proj.main / proj.site).unlink()
    assert run(proj.main, monkeypatch, "refresh") == 0
    text = proj.page_text()
    assert not any(proj.site in c[0] for c in zone_rows(text, "plans"))
    assert f"Dropped notes:\n\n- {proj.site}: keep for the launch\n" in pp.parse(text).zones["plans"]
    assert run(proj.main, monkeypatch, "refresh") == 0
    assert proj.page_text() == text  # kept until a person deletes the line
    write(proj.main, proj.site, plan_text("Docs Site", "Publish the user documentation.", 0))
    assert run(proj.main, monkeypatch, "refresh") == 0  # the file is back: the note returns to its row
    back = proj.page_text()
    assert "Dropped notes" not in back and row_of(back, proj.site)[4] == "keep for the launch"


def test_merging_mark_only_with_finishing(proj, monkeypatch):
    tip = proj.feat_work()
    assert run(proj.feat, monkeypatch, "refresh") == 0
    assert row_of(proj.page_text(proj.feat), proj.mail)[2] == "🔶"
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    text = proj.page_text(proj.feat)
    assert row_of(text, proj.mail)[2] == f"merging (tip {tip[:7]})"
    assert "2/3" in pp.parse(text).zones["header"]  # a merging row counts as merged


def test_plain_refresh_keeps_an_existing_merging_mark(proj, monkeypatch):
    tip = proj.feat_work()
    run(proj.feat, monkeypatch, "refresh", "--finishing")
    git(proj.feat, "add", "progress.md")
    git(proj.feat, "commit", "-m", "finish ledger")
    assert run(proj.feat, monkeypatch, "refresh") == 0
    assert row_of(proj.page_text(proj.feat), proj.mail)[2] == f"merging (tip {tip[:7]})"


def test_merging_then_merged_records_landed(proj, monkeypatch):
    tip = proj.feat_work()
    run(proj.feat, monkeypatch, "refresh", "--finishing")
    git(proj.feat, "add", "progress.md")
    git(proj.feat, "commit", "-m", "finish ledger")
    git(proj.main, "merge", "--no-ff", "mail-receipts", "-m", "integrate receipts")  # a subject that names no branch
    assert run(proj.main, monkeypatch, "refresh") == 0
    text = proj.page_text()
    assert row_of(text, proj.mail)[2] == f"✅ {tip[:7]}"
    assert pp.parse(text).landed[proj.mail] == tip[:7]
    assert run(proj.main, monkeypatch, "refresh") == 0
    assert proj.page_text() == text
    assert pp.parse(text).landed[proj.mail] == tip[:7]


def test_finishing_without_a_state_in_this_worktree_is_broken(proj, monkeypatch, capsys):
    before = (proj.main / "progress.md").read_bytes()
    assert run(proj.main, monkeypatch, "refresh", "--finishing") == 2
    assert "STATE.md" in capsys.readouterr().err
    assert (proj.main / "progress.md").read_bytes() == before


def stopped_run(proj, updated):
    """A second STATE.md in the feature worktree: a stopped run of the Docs Site plan (it sorts before the Mail plan)."""
    write(proj.feat, ".superpowers/sdd/run-0/STATE.md", state_text(proj.site, updated=updated, done="1/2; last T1 abc1234"))


def test_finishing_picks_the_state_of_the_current_branch_over_a_newer_stopped_run(proj, monkeypatch):
    # Kills: `named[0]` (the first plan in path order, here the stopped Docs Site) or newest-first without the branch rule.
    tip = proj.feat_work()
    stopped_run(proj, "2026-11-23T11:59:00Z")  # newer than the Mail state, and first in plan-path order
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    text = proj.page_text(proj.feat)
    assert row_of(text, proj.mail)[2] == f"merging (tip {tip[:7]})"
    assert row_of(text, proj.site)[2] != f"merging (tip {tip[:7]})"


def test_finishing_without_a_matching_branch_takes_the_newest_updated(proj, monkeypatch):
    # Kills: dropping the `Updated:` ranking (the Docs Site state sorts first, so a first-in-order pick takes it).
    git(proj.feat, "checkout", "-b", "wip-unrelated")
    tip = proj.feat_work()
    stopped_run(proj, "2026-11-20T11:00:00Z")  # older than the Mail state
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    assert row_of(proj.page_text(proj.feat), proj.mail)[2] == f"merging (tip {tip[:7]})"


def test_finishing_with_a_tie_is_broken_and_names_the_candidates(proj, monkeypatch, capsys):
    # Kills: picking one of two equally new states instead of exit 2.
    git(proj.feat, "checkout", "-b", "wip-unrelated")
    stopped_run(proj, "2026-11-23T11:00:00Z")  # the same Updated as the Mail state
    before = (proj.feat / "progress.md").read_bytes()
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 2
    err = capsys.readouterr().err
    assert proj.site in err and proj.mail in err
    assert (proj.feat / "progress.md").read_bytes() == before


def bridge_worktree(proj, name, plan_rel):
    """A branch of its own with a plan at `plan_rel`, committed before the worktree exists (as the bridge commits its plan)."""
    write(proj.main, plan_rel, plan_text("Gizmo", "Ship the gizmo.", 2))
    git(proj.main, "add", plan_rel)
    git(proj.main, "commit", "-m", "plan")
    wt = proj.feat.parent / name
    git(proj.main, "worktree", "add", "-b", name, str(wt))
    commit(wt, f"{name}.txt")
    return wt


def init_state(wt, monkeypatch, plan_rel):
    """The `state init` line the flow runs (bridge.md S3d)."""
    stem = Path(plan_rel).stem
    (wt / ".superpowers/sdd" / stem).mkdir(parents=True)
    monkeypatch.chdir(wt)
    return cli.main(["state", "init", f".superpowers/sdd/{stem}", "--plan", plan_rel, "--ledger", f".superpowers/sdd/{stem}/progress.md"])


def test_bridge_plan_path_is_listed_and_finishes(proj, monkeypatch):
    # Kills: dropping `specs/*/*-sdd-plan.md` from the default `[progress] plans` (the plan is then "not one of the listed plans").
    plan = "specs/005-gizmo/005-gizmo-sdd-plan.md"
    wt = bridge_worktree(proj, "005-gizmo", plan)
    assert init_state(wt, monkeypatch, plan) == 0
    assert run(wt, monkeypatch, "refresh") == 0
    assert "🔶" in row_of(proj.page_text(wt), plan)[2]
    assert any(plan in c[0] for c in zone_rows(proj.page_text(wt), "resume"))
    assert run(wt, monkeypatch, "refresh", "--finishing") == 0
    assert row_of(proj.page_text(wt), plan)[2].startswith("merging (tip ")


def test_finishing_a_plan_without_the_bridge_needs_state_init_first(proj, monkeypatch, capsys):
    # A Superpowers Only plan never ran the bridge's `state init`: S7a runs it first (bridge.md), and only then can the refresh finish.
    # Kills: removing the `state init` instruction from the S7a section, or the write-back step's scope, of bridge.md.
    bridge = (Path(cli.__file__).parent.parent / "skills/flow/bridge.md").read_text(encoding="utf-8")
    s7a = bridge.split("## Finish Seam (S7a)")[1]
    assert s7a.index("state init") < s7a.index("progress refresh --finishing") and "no\n`.superpowers/sdd/<plan-stem>/STATE.md`" in s7a
    assert "of any plan SDD builds" in bridge.split("State Write-Back step", 1)[1][:120]
    plan = f"{PLANS}/gizmo.md"
    wt = bridge_worktree(proj, "gizmo", plan)
    assert run(wt, monkeypatch, "refresh", "--finishing") == 2
    assert "needs a STATE.md in this worktree" in capsys.readouterr().err
    assert init_state(wt, monkeypatch, plan) == 0
    assert run(wt, monkeypatch, "refresh", "--finishing") == 0
    assert row_of(proj.page_text(wt), plan)[2].startswith("merging (tip ")


def test_refresh_rejects_unknown_argument(proj, monkeypatch):
    assert run(proj.main, monkeypatch, "refresh", "--now") == 64
    assert run(proj.main, monkeypatch, "adopt", "extra") == 64


def test_refresh_in_worktree_leaves_main_untouched(proj, monkeypatch):
    before = (proj.main / "progress.md").read_bytes()
    assert run(proj.feat, monkeypatch, "refresh") == 0
    assert (proj.main / "progress.md").read_bytes() == before
    assert git(proj.main, "status", "--short") == ""
    assert "🔶" in row_of(proj.page_text(proj.feat), proj.mail)[2]


def test_resume_row_shows_blockers_and_age(proj, monkeypatch):
    write(proj.feat, ".superpowers/sdd/run-1/STATE.md", state_text(proj.mail, blockers="waits on key"))
    assert run(proj.main, monkeypatch, "refresh") == 0
    mail = next(c for c in zone_rows(proj.page_text(), "resume") if proj.mail in c[0])
    assert "waits on key" in mail[1]
    assert "updated 1 h" in mail[4]


def test_resume_row_says_two_states_and_no_state(proj, monkeypatch):
    write(proj.main, ".superpowers/sdd/run-2/STATE.md", state_text(proj.mail, updated="2026-11-23T09:00:00Z"))
    assert run(proj.main, monkeypatch, "refresh") == 0
    resume = zone_rows(proj.page_text(), "resume")
    mail = next(c for c in resume if proj.mail in c[0])
    assert "(2 states)" in mail[4] and "updated 1 h" in mail[4]  # the newest wins
    site = next(c for c in resume if proj.site in c[0])
    assert site[4] == "no state"


def test_long_goal_is_trimmed(proj, monkeypatch):
    goal = " ".join(["customers"] * 40 + ["pay"] * 40)
    assert len(goal) >= 500
    write(proj.main, proj.pay, plan_text("Card Payment", goal, 3, "003-pay"))
    assert run(proj.main, monkeypatch, "refresh") == 0
    delivers = row_of(proj.page_text(), proj.pay)[1]
    summary, link = delivers.split(" ([", 1)
    assert summary.endswith("…") and len(summary) <= 81
    assert link == "Card Payments](specs/003-pay/spec.md))"


def test_fresh_state_renders_dash(proj, monkeypatch):
    write(proj.feat, ".superpowers/sdd/run-1/STATE.md", state_text(proj.mail, done="0/0; last none none"))
    assert run(proj.main, monkeypatch, "refresh") == 0
    mail = row_of(proj.page_text(), proj.mail)
    assert mail[2] == "🔶" and mail[3] == "–"


def test_goal_line_never_rewritten(proj, monkeypatch):
    text = proj.page_text().replace("**Goal:** Replace this line with one sentence saying what done means for the whole project.",
                                    "**Goal:**   Ship  the   payment | flow <b>now</b>  ")
    text = text.replace("## Deferred\n", "## Deferred\n\nhand line | kept\n")
    (proj.main / "progress.md").write_text(text)
    assert run(proj.main, monkeypatch, "refresh") == 0
    after = proj.page_text()
    assert "**Goal:**   Ship  the   payment | flow <b>now</b>  \n" in after
    assert outside(after) == outside(text)


def test_merged_plan_without_count_shows_dash(proj, monkeypatch):
    write(proj.main, proj.pay, "# Card Payment Implementation Plan\n\n**Goal:** Customers pay by card.\n")
    assert run(proj.main, monkeypatch, "refresh") == 0
    pay = row_of(proj.page_text(), proj.pay)
    assert pay[2].startswith("✅ ") and pay[3] == "–"


def test_refresh_settles_conflict_inside_zones_only(proj, monkeypatch, capsys):
    run(proj.main, monkeypatch, "refresh")
    clean = proj.page_text()
    page = pp.parse(clean)
    plans_body = page.zones["plans"]
    conflicted = pp.render(page, {
        "plans": plans_body.rstrip("\n") + "\n<<<<<<< HEAD\n| ours | x | ⬜ | – | |\n=======\n| theirs | y | ⬜ | – | |\n>>>>>>> other\n\n",
        "objective-marks": page.zones["objective-marks"].rstrip("\n")
        + "\n<<<<<<< HEAD\n| Extra | | | ✅ |\n=======\n| Extra | | | ⬜ |\n>>>>>>> other\n\n",
    })
    assert CONFLICT.search(conflicted)
    (proj.main / "progress.md").write_text(conflicted)
    assert run(proj.main, monkeypatch, "refresh") == 0
    settled = proj.page_text()
    assert not CONFLICT.search(settled)
    assert outside(settled) == outside(clean)
    assert [z for z in pp.ZONES if pp.parse(settled).zones[z] != page.zones[z]] == ["objective-marks", "missing"]  # the hand row and its Missing row
    assert [c[0] for c in zone_rows(settled, "objective-marks")].count("Extra") == 1
    capsys.readouterr()
    # a marker outside the zones is not settled
    bad = clean.replace("## Deferred\n", "## Deferred\n\n<<<<<<< HEAD\nours\n=======\ntheirs\n>>>>>>> other\n")
    (proj.main / "progress.md").write_text(bad)
    assert run(proj.main, monkeypatch, "refresh") == 2
    assert "conflict marker outside" in capsys.readouterr().err
    assert proj.page_text() == bad


def test_refresh_unborn_head_is_broken(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "empty"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    assert run(repo, monkeypatch, "init") == 0
    before = (repo / "progress.md").read_bytes()
    capsys.readouterr()
    assert run(repo, monkeypatch, "refresh") == 2
    assert "no commit yet" in capsys.readouterr().err
    assert (repo / "progress.md").read_bytes() == before


def test_refresh_without_a_page_is_broken(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "p"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    commit(repo, "README.md")
    assert run(repo, monkeypatch, "refresh") == 2
    assert "no page" in capsys.readouterr().err


def test_adopt_lists_new_rows_then_nothing(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "p"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    commit(repo, "README.md")
    for n in range(5):
        write(repo, f"{PLANS}/plan-{n}.md", plan_text(f"Plan {n}", f"Goal {n}.", 2))
    write(repo, "specs/001-alpha/spec.md", "# Alpha\n")
    write(repo, "specs/002-beta/spec.md", "# Beta\n")
    git(repo, "add", "specs", PLANS)
    git(repo, "commit", "-m", "work")
    assert run(repo, monkeypatch, "adopt") == 0
    lines = capsys.readouterr().out.splitlines()
    assert sorted(lines) == sorted([f"added plan {PLANS}/plan-{n}.md" for n in range(5)]
                                   + ["added spec specs/001-alpha/spec.md", "added spec specs/002-beta/spec.md"])
    first = (repo / "progress.md").read_bytes()
    assert run(repo, monkeypatch, "adopt") == 0
    assert capsys.readouterr().out == ""
    assert (repo / "progress.md").read_bytes() == first
    row = row_of((repo / "progress.md").read_text(), "specs/001-alpha/spec.md")
    assert row[0] == "no plan: [Alpha](specs/001-alpha/spec.md)"


def test_group_row_collapses_old_merged_plans(proj, monkeypatch):
    for name in ("old-a", "old-b"):
        write(proj.main, f"{PLANS}/{name}.md", plan_text(name, f"Early {name}.", 1))
    git(proj.main, "add", PLANS)
    git(proj.main, "commit", "-m", "old plans")
    merge_branch(proj.main, "old-a")
    merge_branch(proj.main, "old-b")
    text = proj.page_text().replace("- none yet", f"- {PLANS}/old-*.md: Early groundwork")
    (proj.main / "progress.md").write_text(text)
    assert run(proj.main, monkeypatch, "refresh") == 0
    after = proj.page_text()
    rows = zone_rows(after, "plans")
    assert not any("old-a" in c[0] or "old-b" in c[0] for c in rows)
    group = next(c for c in rows if c[0].startswith("Early groundwork"))
    assert group[0] == "Early groundwork (2 plans)"
    assert set(pp.parse(after).landed) >= {f"{PLANS}/old-a.md", f"{PLANS}/old-b.md"}
    assert "3/5" in pp.parse(after).zones["header"]
    assert run(proj.main, monkeypatch, "refresh") == 0
    assert proj.page_text() == after


def test_unclassified_marked_until_linked_or_noted(proj, monkeypatch):
    run(proj.main, monkeypatch, "refresh")
    site = row_of(proj.page_text(), proj.site)
    assert site[2] == "⬜ unclassified" and site[4] == ""
    (proj.main / "progress.md").write_text(set_note(proj.page_text(), proj.site, "later"))
    run(proj.main, monkeypatch, "refresh")
    site = row_of(proj.page_text(), proj.site)
    assert site[2] == "⬜" and site[4] == "later"
    (proj.main / "progress.md").write_text(set_note(proj.page_text(), proj.site, ""))
    run(proj.main, monkeypatch, "refresh")
    assert row_of(proj.page_text(), proj.site)[2] == "⬜ unclassified"
    text = proj.page_text().replace(OBJECTIVES_HEAD, OBJECTIVES_HEAD + f"| Docs | | [site]({proj.site}) | ⬜ |\n", 1)
    (proj.main / "progress.md").write_text(text)
    run(proj.main, monkeypatch, "refresh")
    after = proj.page_text()
    assert row_of(after, proj.site)[2] == "⬜"
    assert "nobody yet" not in after and any(c[0] == "Docs" and "docs-site" in c[1] for c in zone_rows(after, "missing"))


def test_unplanned_objective_reads_nobody_yet(proj, monkeypatch):
    text = proj.page_text().replace(OBJECTIVES_HEAD, OBJECTIVES_HEAD + "| Offline mode | | | ⬜ |\n", 1)
    (proj.main / "progress.md").write_text(text)
    assert run(proj.main, monkeypatch, "refresh") == 0
    row = next(c for c in zone_rows(proj.page_text(), "missing") if c[0] == "Offline mode")
    assert row[1] == "nobody yet"


def test_a_row_with_no_closing_pipe_is_broken_input(proj, monkeypatch, capsys):  # ruling R-a
    text = proj.page_text().replace(OBJECTIVES_HEAD, OBJECTIVES_HEAD + f"| Broken | | [mail]({proj.mail}) | ⬜\n", 1)
    (proj.main / "progress.md").write_text(text)
    capsys.readouterr()
    assert run(proj.main, monkeypatch, "refresh") == 2
    err = capsys.readouterr().err
    assert "Objectives table" in err and "pipe" in err
    assert "Traceback" not in err
    assert proj.page_text() == text


def test_crlf_page_gets_crlf_zones(proj, monkeypatch):  # ruling R-b
    crlf = proj.page_text().replace("\n", "\r\n")
    (proj.main / "progress.md").write_bytes(crlf.encode())
    write(proj.main, proj.pay, plan_text("Card Payment", "Customers pay by credit card.", 3, "003-pay"))
    assert run(proj.main, monkeypatch, "refresh") == 0
    raw = (proj.main / "progress.md").read_bytes()
    assert raw != crlf.encode()
    assert not re.search(rb"(?<!\r)\n", raw)
    assert b"credit card" in raw
    assert outside(raw.decode()) == outside(crlf)
    assert run(proj.main, monkeypatch, "refresh") == 0
    assert (proj.main / "progress.md").read_bytes() == raw


@pytest.mark.parametrize("verb", ["init", "adopt", "refresh"])
@pytest.mark.parametrize("value", ["ABS", "../outside.md", "docs/../../outside.md", ""])
def test_page_setting_must_stay_inside_the_tree(verb, value, tmp_path, monkeypatch, capsys):  # ruling R-c
    repo = tmp_path / "p"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    commit(repo, "README.md")
    value = str(tmp_path / "outside.md") if value == "ABS" else value
    write(repo, ".supespec/orchkit.toml", f'[progress]\npage = "{value}"\n')
    capsys.readouterr()
    assert run(repo, monkeypatch, verb) == 2
    err = capsys.readouterr().err
    assert "[progress] page" in err
    assert not (tmp_path / "outside.md").exists() and not (tmp_path.parent / "outside.md").exists()
    assert not (repo / "progress.md").exists()


def test_page_setting_guard_accepts_a_relative_path():
    from orchkit import config
    cfg = config.defaults()
    cfg["progress"]["page"] = "docs/status.md"
    assert progress.page_setting_problem({"cfg": cfg}) is None
    cfg["progress"]["page"] = "C:\\evil.md"
    assert progress.page_setting_problem({"cfg": cfg})
    cfg["progress"]["page"] = "a\\..\\b.md"
    assert progress.page_setting_problem({"cfg": cfg})


def test_page_in_a_subfolder_links_relative_to_the_page(tmp_path, monkeypatch):
    repo = tmp_path / "p"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    commit(repo, "README.md")
    write(repo, f"{PLANS}/solo.md", plan_text("Solo", "Do it.", 2))
    git(repo, "add", PLANS)
    git(repo, "commit", "-m", "plan")
    write(repo, ".supespec/orchkit.toml", '[progress]\npage = "docs/status.md"\n')
    assert run(repo, monkeypatch, "adopt") == 0
    text = (repo / "docs" / "status.md").read_text()
    assert row_of(text, "superpowers/plans/solo.md")[0] == "[Solo](superpowers/plans/solo.md)"
    (repo / "docs" / "status.md").write_text(set_note(text, "superpowers/plans/solo.md", "hand"))
    assert run(repo, monkeypatch, "refresh") == 0
    assert row_of((repo / "docs" / "status.md").read_text(), "superpowers/plans/solo.md")[4] == "hand"


def test_landed_sha_off_the_branch_is_not_merged_and_not_dropped(proj, monkeypatch):
    tip = proj.feat_work()  # a commit on the feature branch only
    page = pp.parse(proj.page_text())
    (proj.main / "progress.md").write_text(pp.render(page, {"landed": f"- {proj.mail}: {tip[:7]}\n\n"}))
    assert run(proj.main, monkeypatch, "refresh") == 0
    text = proj.page_text()
    assert row_of(text, proj.mail)[2] == "🔶"
    assert pp.parse(text).landed[proj.mail] == tip[:7]  # never removed
    assert pp.parse(text).landed[proj.pay]  # the subject match added the merged plan


def agent_worktree(proj, plan, name="agent-abc123def"):
    path = proj.main / ".claude" / "worktrees" / name
    git(proj.main, "worktree", "add", "-b", f"worktree-{name}", str(path))
    write(path, ".superpowers/sdd/run-1/STATE.md", state_text(plan))
    return path


def test_agent_ids_never_reach_the_page(proj, monkeypatch):  # fix round 1, B1
    agent = agent_worktree(proj, proj.site)
    for cwd in (proj.main, agent):
        assert run(cwd, monkeypatch, "refresh") == 0
        text = proj.page_text(cwd)
        assert not re.search(r"agent-[0-9a-f]{6,}", text)
        assert "agent-…" in text
    main_site = next(c for c in zone_rows(proj.page_text(), "resume") if proj.site in c[0])
    assert main_site[3] == "`worktree-agent-…` at .claude/worktrees/agent-…"  # relative to the project root


def test_a_state_file_linked_from_outside_every_worktree_is_named_relatively(proj, monkeypatch, tmp_path):
    write(tmp_path / "outside-run", "STATE.md", state_text(proj.site))
    link = proj.main / ".superpowers" / "sdd" / "run-9"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(tmp_path / "outside-run")
    assert run(proj.main, monkeypatch, "refresh") == 0
    text = proj.page_text()
    assert "outside-run/STATE.md updated" in text
    assert str(tmp_path.resolve()) not in text  # the page is committed: no full path


def test_scrub_replaces_each_agent_id():
    from orchkit import progress_build as pb
    assert pb.scrub("a agent-abc123def and agent-0123456789ab.") == "a agent-… and agent-…."
    assert pb.scrub("agent-abc12 agent-xyz123 reagent") == "agent-abc12 agent-xyz123 reagent"  # short or non-hex: left
    assert pb.scrub("reagent-abc123def xagent-abc123def") == "reagent-abc123def xagent-abc123def"  # no boundary before: left


def test_objective_with_one_merged_and_one_open_plan_is_not_done(proj, monkeypatch):  # B2
    text = proj.page_text().replace(OBJECTIVES_HEAD, OBJECTIVES_HEAD
                                    + f"| Both | | [pay]({proj.pay}), [mail]({proj.mail}) | ⬜ |\n", 1)
    (proj.main / "progress.md").write_text(text)
    assert run(proj.main, monkeypatch, "refresh") == 0
    after = proj.page_text()
    both = next(o for o in pp.parse(after).objectives if o.requirement == "Both")
    assert both.done_cell == "🔶"
    assert "Both" in [c[0] for c in zone_rows(after, "missing")]


def test_raw_html_in_source_text_is_escaped(proj, monkeypatch):  # B3
    write(proj.main, "specs/003-pay/spec.md", "# Feature Specification: Pay <i>now</i> <!-- s -->\n")
    write(proj.main, proj.pay, plan_text("Card <b>Payment</b>", "Pay <!-- c --> by <u>card</u>.", 3, "003-pay"))
    write(proj.feat, ".superpowers/sdd/run-1/STATE.md",
          state_text(proj.mail, done="8/12; last T8 <em>x</em>", blockers="<!-- b -->").replace("Next: T9", "Next: <s>T9</s>"))
    assert run(proj.main, monkeypatch, "refresh") == 0
    zones = pp.parse(proj.page_text()).zones
    for name in ("header", "missing", "plans", "landed", "resume"):
        assert not re.search(r"<[A-Za-z!/]", zones[name]), (name, zones[name])
    assert "Card &lt;b>Payment&lt;/b>" in zones["plans"] and "&lt;!-- c -->" in zones["plans"]
    assert "&lt;em>x&lt;/em>" in zones["resume"] and "&lt;s>T9&lt;/s>" in zones["resume"]


def test_landed_sha_that_does_not_resolve_is_not_merged(proj, monkeypatch):  # B4
    page = pp.parse(proj.page_text())
    (proj.main / "progress.md").write_text(pp.render(page, {"landed": f"- {proj.mail}: deadbeef1234\n\n"}))
    assert run(proj.main, monkeypatch, "refresh") == 0
    text = proj.page_text()
    assert row_of(text, proj.mail)[2] == "🔶"
    assert pp.parse(text).landed[proj.mail] == "deadbeef1234"


@pytest.mark.parametrize("tip", ["deadbeef1234", "FEAT"])
def test_merging_row_not_in_head_history_is_not_carried(proj, monkeypatch, tip):  # B5
    work = proj.feat_work()  # on the feature branch only: not an ancestor of main's HEAD
    run(proj.main, monkeypatch, "refresh")
    sha = work[:7] if tip == "FEAT" else tip
    (proj.main / "progress.md").write_text(set_cell(proj.page_text(), proj.mail, 2, f"merging (tip {sha})"))
    assert run(proj.main, monkeypatch, "refresh") == 0
    assert row_of(proj.page_text(), proj.mail)[2] == "🔶"


def test_blocked_state_reads_blocked_mark(proj, monkeypatch):  # B6
    write(proj.feat, ".superpowers/sdd/run-1/STATE.md", state_text(proj.mail, status="blocked", blockers="waits on key"))
    assert run(proj.main, monkeypatch, "refresh") == 0
    mail = row_of(proj.page_text(), proj.mail)
    assert mail[2] == "⛔" and mail[3] == "▰▰▰▰▰▰▰▱▱▱ 8/12"


def test_group_collapses_only_merged_plans(proj, monkeypatch):  # B7
    text = proj.page_text().replace("- none yet", f"- {PLANS}/*.md: Everything so far")
    (proj.main / "progress.md").write_text(text)
    assert run(proj.main, monkeypatch, "refresh") == 0
    rows = zone_rows(proj.page_text(), "plans")
    assert [c[0] for c in rows if c[0].startswith("Everything")] == ["Everything so far (1 plans)"]
    assert not any(proj.pay in c[0] for c in rows)
    assert row_of(proj.page_text(), proj.mail)[2] == "🔶"  # still its own row
    assert row_of(proj.page_text(), proj.site)[2] == "⬜ unclassified"


def test_spec_with_a_plan_gets_no_plan_row(proj, monkeypatch):  # B8
    write(proj.main, "specs/004-lonely/spec.md", "# Lonely\n")
    assert run(proj.main, monkeypatch, "refresh") == 0
    firsts = [c[0] for c in zone_rows(proj.page_text(), "plans") if c[0].startswith("no plan:")]
    assert firsts == ["no plan: [Lonely](specs/004-lonely/spec.md)"]  # pay-flow's spec 003-pay has a plan


def test_spec_folder_without_spec_md_keeps_its_note_across_refresh(proj, monkeypatch):
    write(proj.main, "specs/004-draft/notes.txt", "x\n")
    assert run(proj.main, monkeypatch, "refresh") == 0
    row = [c for c in zone_rows(proj.page_text(), "plans") if "004-draft" in c[0]][0]
    assert row[0] == "no plan: 004-draft (no spec.md)" and row[2] == "⬜ unclassified"
    lines = proj.page_text().split("\n")
    i = next(n for n, line in enumerate(lines) if line.startswith("| no plan:") and "004-draft" in line)
    cells = pp._cells(lines[i])
    cells[4] = "waiting on the author"
    lines[i] = "| " + " | ".join(cells) + " |"
    text = "\n".join(lines)
    (proj.main / "progress.md").write_text(text)
    assert run(proj.main, monkeypatch, "refresh") == 0
    row = [c for c in zone_rows(proj.page_text(), "plans") if "004-draft" in c[0]][0]
    assert row[2] == "⬜" and row[4] == "waiting on the author"


def test_refresh_prints_the_origin_note_once(proj, tmp_path, monkeypatch, capsys):
    clone = tmp_path / "clone"
    git(tmp_path, "clone", str(proj.main), str(clone))
    git(clone, "checkout", "-b", "work")
    git(clone, "branch", "-D", "main")
    capsys.readouterr()
    assert run(clone, monkeypatch, "refresh") == 0
    assert capsys.readouterr().err.count("NOTE integration_branch main resolved to origin/main") == 1


def test_uncovered_specs_are_unclassified_like_uncovered_plans(proj, monkeypatch, capsys):
    # Kills: writing a plain `⬜` for every `no plan:` row (FR-014: one unclassified row per uncovered spec directory).
    write(proj.main, "specs/004-lonely/spec.md", "# Lonely\n")
    write(proj.main, "specs/005-claimed/spec.md", "# Claimed\n")
    write(proj.main, "specs/006-storied/spec.md", "# Storied\n")
    text = proj.page_text().replace(OBJECTIVES_HEAD, OBJECTIVES_HEAD + "| Storied | [story](specs/006-storied/spec.md#us1) | | ⬜ |\n", 1)
    (proj.main / "progress.md").write_text(text)
    assert run(proj.main, monkeypatch, "refresh") == 0
    lonely = [c for c in zone_rows(proj.page_text(), "plans") if "004-lonely" in c[0]][0]
    assert lonely[2] == "⬜ unclassified"
    first = proj.page_text()
    claimed = [c for c in zone_rows(first, "plans") if "005-claimed" in c[0]][0]
    assert claimed[2] == "⬜ unclassified"
    assert [c for c in zone_rows(first, "plans") if "006-storied" in c[0]][0][2] == "⬜"  # an objective names it
    (proj.main / "progress.md").write_text(set_note(first, "specs/005-claimed/spec.md", "later"))
    assert run(proj.main, monkeypatch, "refresh") == 0
    assert [c for c in zone_rows(proj.page_text(), "plans") if "005-claimed" in c[0]][0][2] == "⬜"
    capsys.readouterr()
    assert run(proj.main, monkeypatch, "check", "--strict") == 1
    assert capsys.readouterr().out.count("is unclassified") == 2  # the Docs Site plan and the Lonely spec


def test_hand_cells_of_the_objectives_table_keep_an_agent_id(proj, monkeypatch):  # fix round 1, scrub scope
    text = proj.page_text().replace(OBJECTIVES_HEAD, OBJECTIVES_HEAD + "| Offline agent-abc123def mode | | | ⬜ |\n", 1)
    (proj.main / "progress.md").write_text(text)
    assert run(proj.main, monkeypatch, "refresh") == 0
    after = pp.parse(proj.page_text())
    assert "| Offline agent-abc123def mode | | | ⬜ |\n" in after.zones["objective-marks"]  # hand bytes, byte for byte
    assert "agent-abc123def" not in after.zones["missing"] and "Offline agent-… mode" in after.zones["missing"]
    assert run(proj.main, monkeypatch, "refresh") == 0
    assert pp.parse(proj.page_text()).zones["objective-marks"] == after.zones["objective-marks"]


def test_hand_note_bytes_survive_a_refresh_and_keep_an_agent_id(proj, monkeypatch):
    # Kills: `" ".join(text.split())` in `_note_cell` (a double space collapses), and scrubbing the Note column or the
    # Dropped notes lines (the agent id becomes `agent-…`).
    note = "waits  on key | see agent-4f2a9c1 and a trailing slash\\"
    run(proj.main, monkeypatch, "refresh")
    (proj.main / "progress.md").write_text(set_note(proj.page_text(), proj.mail, note))
    assert run(proj.main, monkeypatch, "refresh") == 0
    text = proj.page_text()
    assert row_of(text, proj.mail)[4] == note.replace("|", "\\|")  # the pipe is escaped again, nothing else moves
    assert pp.parse(text).notes[proj.mail] == note
    assert "agent-4f2a9c1" not in pp.parse(text).zones["resume"] + pp.parse(text).zones["missing"]
    (proj.main / proj.mail).unlink()  # the plan goes: its Note moves to a Dropped notes line, bytes unchanged
    assert run(proj.main, monkeypatch, "refresh") == 0
    assert f"- {proj.mail}: {note}" in pp.parse(proj.page_text()).zones["plans"]
    assert run(proj.main, monkeypatch, "refresh") == 0


def test_plan_named_agent_feedback_is_not_an_agent_id(proj, monkeypatch):  # fix round 2
    plan = f"{PLANS}/2026-01-01-agent-feedback.md"
    write(proj.main, plan, plan_text("Agent Feedback", "Collect feedback.", 2))
    git(proj.main, "add", plan)
    git(proj.main, "commit", "-m", "agent feedback plan")
    run(proj.main, monkeypatch, "refresh")
    (proj.main / "progress.md").write_text(set_note(proj.page_text(), plan, "my careful note"))
    merge_branch(proj.main, "007-agent-feedback")  # the subject match writes a landed line (branch side strips `NNN-` only)
    for _ in range(2):
        assert run(proj.main, monkeypatch, "refresh") == 0
        text = proj.page_text()
        row = row_of(text, plan)
        assert row[0] == f"[Agent Feedback]({plan})" and row[4] == "my careful note" and row[2].startswith("✅ ")
        assert pp.parse(text).landed[plan]
        assert "Dropped notes" not in text and "agent-…" not in text


# ---- the behind-upstream line: the branch of record is behind its upstream; a notice, never a failure --------------

BEHIND = "behind: local main is {n} commits behind origin/main; update it to see recent merges"


def upstream_pair(tmp_path, upstream_commits=0, local_commits=0, fetch=True, remote="origin"):
    """A local "remote" repo `up` and its clone `clone` (with a page); `upstream_commits` land upstream, then are fetched."""
    up = tmp_path / "up"
    up.mkdir()
    git(up, "init", "-b", "main")
    commit(up, "README.md")
    git(tmp_path, "clone", "-o", remote, str(up), "clone")
    clone = tmp_path / "clone"
    for i in range(upstream_commits):
        commit(up, f"up{i}.txt")
    for i in range(local_commits):
        commit(clone, f"local{i}.txt")
    if fetch:
        git(clone, "fetch", remote)
    return clone


def behind_lines(out):
    return [ln for ln in out.splitlines() if ln.startswith("behind:")]


def adopted(tmp_path, monkeypatch, capsys, **kw):
    clone = upstream_pair(tmp_path, **kw)
    assert run(clone, monkeypatch, "adopt") == 0
    capsys.readouterr()
    return clone


@pytest.mark.parametrize("n", [1, 3])
def test_refresh_prints_one_behind_line_without_failing(tmp_path, monkeypatch, capsys, n):
    clone = adopted(tmp_path, monkeypatch, capsys, upstream_commits=n)
    assert run(clone, monkeypatch, "refresh") == 0
    assert behind_lines(capsys.readouterr().out) == [BEHIND.format(n=n)]


def test_check_prints_one_behind_line_and_keeps_its_exit_code(tmp_path, monkeypatch, capsys):
    clone = adopted(tmp_path, monkeypatch, capsys, upstream_commits=2)
    git(clone, "add", "progress.md")
    git(clone, "commit", "-m", "page")
    quiet = run(clone, monkeypatch, "check")
    out = capsys.readouterr().out
    assert behind_lines(out) == [BEHIND.format(n=2)]
    assert "behind:" not in out.replace(behind_lines(out)[0], "")  # not repeated, and not a rule hit line
    # the same repo, with the upstream commits not fetched: same exit code, no line
    (tmp_path / "second").mkdir()
    other = adopted(tmp_path / "second", monkeypatch, capsys)
    git(other, "add", "progress.md")
    git(other, "commit", "-m", "page")
    assert run(other, monkeypatch, "check") == quiet
    assert behind_lines(capsys.readouterr().out) == []


def test_behind_line_is_a_plain_line_not_a_rule_hit(tmp_path, monkeypatch, capsys):
    clone = adopted(tmp_path, monkeypatch, capsys, upstream_commits=1)
    git(clone, "add", "progress.md")
    git(clone, "commit", "-m", "page")
    run(clone, monkeypatch, "check")
    [line] = behind_lines(capsys.readouterr().out)
    assert not re.match(r"^[a-z]+(-[a-z]+)+: ", line)  # a rule hit reads `<rule-name>: <message>`


@pytest.mark.parametrize("verb", ["check", "refresh"])
def test_no_behind_line_when_up_to_date(tmp_path, monkeypatch, capsys, verb):
    clone = adopted(tmp_path, monkeypatch, capsys)
    run(clone, monkeypatch, verb)
    assert behind_lines(capsys.readouterr().out) == []


@pytest.mark.parametrize("verb", ["check", "refresh"])
def test_no_behind_line_when_only_ahead_of_upstream(tmp_path, monkeypatch, capsys, verb):
    clone = adopted(tmp_path, monkeypatch, capsys, local_commits=2)
    run(clone, monkeypatch, verb)
    assert behind_lines(capsys.readouterr().out) == []


@pytest.mark.parametrize("verb", ["check", "refresh"])
def test_behind_line_when_diverged_counts_only_what_is_missing(tmp_path, monkeypatch, capsys, verb):
    clone = adopted(tmp_path, monkeypatch, capsys, upstream_commits=2, local_commits=3)
    run(clone, monkeypatch, verb)
    assert behind_lines(capsys.readouterr().out) == [BEHIND.format(n=2)]


@pytest.mark.parametrize("verb", ["check", "refresh"])
def test_no_behind_line_without_an_upstream(tmp_path, monkeypatch, capsys, verb):
    repo = tmp_path / "solo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    commit(repo, "README.md")
    assert run(repo, monkeypatch, "adopt") == 0
    capsys.readouterr()
    run(repo, monkeypatch, verb)
    assert behind_lines(capsys.readouterr().out) == []


def test_behind_line_never_fetches(tmp_path, monkeypatch, capsys):
    clone = adopted(tmp_path, monkeypatch, capsys, upstream_commits=2, fetch=False)
    run(clone, monkeypatch, "refresh")
    assert behind_lines(capsys.readouterr().out) == []  # unfetched upstream commits are invisible: no network


def test_behind_names_the_branch_of_record_not_the_checked_out_one(tmp_path, monkeypatch, capsys):
    clone = adopted(tmp_path, monkeypatch, capsys, upstream_commits=2)
    git(clone, "checkout", "-b", "feature")  # no upstream; main still is behind
    run(clone, monkeypatch, "refresh")
    assert behind_lines(capsys.readouterr().out) == [BEHIND.format(n=2)]


def test_behind_line_names_the_upstream_the_branch_tracks(tmp_path, monkeypatch, capsys):
    clone = adopted(tmp_path, monkeypatch, capsys, upstream_commits=2, remote="mirror")
    run(clone, monkeypatch, "refresh")
    assert behind_lines(capsys.readouterr().out) == ["behind: local main is 2 commits behind mirror/main; update it to see recent merges"]


# ---------------------------------------------------------------- Task 10 fix round 1

def misnamed_branch_repo(tmp_path, name="trunk"):
    """A repo whose only branch is not the configured `main`, so the integration branch resolves to nothing."""
    repo = tmp_path / "mis"
    repo.mkdir()
    git(repo, "init", "-b", name)
    commit(repo, "README.md")
    write(repo, f"{PLANS}/pay-flow.md", plan_text("Card Payment", "Customers pay by card.", 3))
    git(repo, "add", PLANS)
    git(repo, "commit", "-m", "plan")
    return repo


def test_refresh_with_an_unresolvable_integration_branch_is_broken_and_names_the_key(proj, monkeypatch, capsys):
    # Kills: swallowing the ConfigError of `integration.resolve` (the page then lost its merged rows, exit 0).
    git(proj.main, "worktree", "remove", "--force", str(proj.feat))
    git(proj.main, "branch", "-m", "main", "trunk")
    before = (proj.main / "progress.md").read_bytes()
    capsys.readouterr()
    assert run(proj.main, monkeypatch, "refresh") == 2
    err = capsys.readouterr().err
    assert "integration_branch" in err and '"main"' in err and "trunk" in err
    assert (proj.main / "progress.md").read_bytes() == before


def test_adopt_with_an_unresolvable_integration_branch_is_broken_and_writes_no_page(tmp_path, monkeypatch, capsys):
    repo = misnamed_branch_repo(tmp_path)
    capsys.readouterr()
    assert run(repo, monkeypatch, "adopt") == 2
    err = capsys.readouterr().err
    assert "integration_branch" in err and '"main"' in err
    assert not (repo / "progress.md").exists()


def test_adopt_over_an_existing_page_with_an_unresolvable_integration_branch_leaves_it(tmp_path, monkeypatch, capsys):
    repo = misnamed_branch_repo(tmp_path)
    write(repo, ".supespec/orchkit.toml", '[project]\nintegration_branch = "trunk"\n')
    assert run(repo, monkeypatch, "adopt") == 0
    (repo / ".supespec/orchkit.toml").write_text('[project]\nintegration_branch = "main"\n')
    before = (repo / "progress.md").read_bytes()
    capsys.readouterr()
    assert run(repo, monkeypatch, "adopt") == 2
    assert "integration_branch" in capsys.readouterr().err
    assert (repo / "progress.md").read_bytes() == before


def test_refresh_reads_merged_rows_from_origin_when_there_is_no_local_main(proj, tmp_path, monkeypatch):
    # Kills: `build` reading the raw branch name (no local main: every merged row would turn unmerged).
    clone = tmp_path / "clone"
    git(tmp_path, "clone", str(proj.main), str(clone))
    git(clone, "checkout", "-b", "work")
    git(clone, "branch", "-D", "main")
    merge_sha = git(clone, "log", "--first-parent", "--merges", "-1", "--format=%h", "--abbrev=7", "origin/main")
    assert run(clone, monkeypatch, "refresh") == 0
    assert row_of(proj.page_text(clone), proj.pay)[2] == f"✅ {merge_sha}"


def test_delivers_cell_of_a_spec_folder_without_spec_md_is_plain_text(proj, monkeypatch):
    # Kills: linking the folder in the Delivers cell (the folder has no spec.md to link).
    write(proj.main, "specs/005-draft/notes.txt", "x\n")
    write(proj.main, f"{PLANS}/draft-plan.md", plan_text("Draft Plan", "Draft the thing.", 2, "005-draft"))
    assert run(proj.main, monkeypatch, "refresh") == 0
    cell = row_of(proj.page_text(), f"{PLANS}/draft-plan.md")[1]
    assert "(005-draft (no spec.md))" in cell
    assert "](specs/005-draft" not in cell and "](../specs/005-draft" not in cell


def test_finishing_picks_the_state_of_a_branch_named_like_the_plan_stem_with_sdd_plan(proj, monkeypatch):
    # Kills: `_finishing_state` comparing only the stripped plan slug (branch `x-sdd-plan` is not `x`).
    plan = f"{PLANS}/gizmo-sdd-plan.md"
    wt = bridge_worktree(proj, "gizmo-sdd-plan", plan)
    assert init_state(wt, monkeypatch, plan) == 0
    write(wt, ".superpowers/sdd/run-0/STATE.md", state_text(proj.site, updated="2026-11-24T00:00:00Z", done="1/2; last T1 abc1234"))
    assert run(wt, monkeypatch, "refresh", "--finishing") == 0
    text = proj.page_text(wt)
    assert row_of(text, plan)[2].startswith("merging (tip ")
    assert not row_of(text, proj.site)[2].startswith("merging")


# ---------------------------------------------------------------- C3: rulings and deferred findings carried (Task 8)

LEDGER = ".superpowers/sdd/run-1/ledger.md"  # the `Ledger:` line of `state_text`
RULINGS = "docs/reviews/2026-11-23-mail-receipts-rulings.md"  # the table's rulings place, dated: the plan's name has none
LEDGER_TEXT = ("T1: merged\n"
               "T2: Ruling: keep the retry loop as written\n"
               "- T3: Ruling (R-a): receipts are plain text\n"
               "T3: deferred F1: stale cache key in mailer: minor, no user effect\n"
               "T4: note: deferred F2: log line too long: cosmetic\n"
               "T4: fix round\n")


def carry_rows(text):
    return pp.parse(text).carry_over


def test_finishing_writes_the_rulings_file_and_one_carry_over_row_per_deferral(proj, monkeypatch, capsys):
    # Kills: no harvest, a row per ledger line instead of per deferral, `L<n>:` left in the file, the `note:` shape not read.
    write(proj.feat, LEDGER, LEDGER_TEXT)
    capsys.readouterr()
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    out = capsys.readouterr().out
    assert "added carry-over mail-receipts: F1" in out and "added carry-over mail-receipts: F2" in out
    body = (proj.feat / RULINGS).read_text(encoding="utf-8")
    assert "Ruling: keep the retry loop as written" in body and "Ruling (R-a): receipts are plain text" in body
    assert "T3: deferred F1: stale cache key in mailer: minor, no user effect" in body
    assert "T4: deferred F2: log line too long: cosmetic" in body
    assert not re.search(r"\bL\d+:", body)
    cells = [c for _i, c in pp._data_rows(pp._section_text(proj.page_text(proj.feat), "Carry-over"))]
    assert cells == [["F1: stale cache key in mailer: minor, no user effect", "mail-receipts", "deferred at review (T3)", "unassigned"],
                     ["F2: log line too long: cosmetic", "mail-receipts", "deferred at review (T4)", "unassigned"]]


def test_a_second_finishing_run_adds_no_row_and_rewrites_the_file_identically(proj, monkeypatch, capsys):
    # Kills: no idempotence key (rows doubled), a volatile line in the file.
    proj.feat_work()  # an unmerged branch, as a finishing one is
    write(proj.feat, LEDGER, LEDGER_TEXT)
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    page, body = proj.page_text(proj.feat), (proj.feat / RULINGS).read_text(encoding="utf-8")
    capsys.readouterr()
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    again = capsys.readouterr().out
    assert "added carry-over" not in again
    assert "rulings: wrote" not in again and "already current" in again  # an identical file is not "wrote"
    assert proj.page_text(proj.feat) == page and (proj.feat / RULINGS).read_text(encoding="utf-8") == body
    (proj.feat / RULINGS).write_text("stale\n", encoding="utf-8")
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    assert (proj.feat / RULINGS).read_text(encoding="utf-8") == body  # overwritten each run


def test_harvest_touches_only_the_carry_over_table(proj, monkeypatch):
    # Kills: a harvest that rewrites other hand text; the other zones and sections must be what a plain finishing gives.
    proj.feat_work()
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    before = proj.page_text(proj.feat)
    write(proj.feat, LEDGER, LEDGER_TEXT)
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    after = proj.page_text(proj.feat)
    gone = [ln for ln in after.splitlines(keepends=True) if ln not in before.splitlines(keepends=True)]
    assert len(gone) == 2 and all(ln.startswith("| F") for ln in gone)
    assert after.replace("".join(gone), "") == before


def test_a_hand_edited_row_still_counts_as_the_row(proj, monkeypatch, capsys):
    # Kills: keying on the whole row text (a hand edit of Why/Target would add the row again).
    proj.feat_work()
    write(proj.feat, LEDGER, LEDGER_TEXT)
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    page = proj.page_text(proj.feat).replace("| unassigned |", "| 2026-12-plan |")
    (proj.feat / "progress.md").write_text(page, encoding="utf-8")
    capsys.readouterr()
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    assert "added carry-over" not in capsys.readouterr().out and proj.page_text(proj.feat) == page


def test_a_row_of_another_plan_does_not_cover_the_deferral(proj, monkeypatch, capsys):
    # Kills: keying on the finding alone (the key is plan stem + finding).
    write(proj.feat, LEDGER, LEDGER_TEXT)
    page = proj.page_text(proj.feat).replace(
        "| Open task | From plan | Why it is open | Target plan |\n|---|---|---|---|\n",
        "| Open task | From plan | Why it is open | Target plan |\n|---|---|---|---|\n| F1: stale cache key in mailer: old | pay-flow | x | y |\n", 1)
    (proj.feat / "progress.md").write_text(page, encoding="utf-8")
    capsys.readouterr()
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    assert "added carry-over mail-receipts: F1" in capsys.readouterr().out


def test_a_plain_refresh_never_harvests(proj, monkeypatch):
    # Kills: harvesting without --finishing.
    write(proj.feat, LEDGER, LEDGER_TEXT)
    before = proj.page_text(proj.feat)
    assert run(proj.feat, monkeypatch, "refresh") == 0
    assert not (proj.feat / RULINGS).exists() and carry_rows(proj.page_text(proj.feat)) == carry_rows(before) == []


def test_rulings_file_is_written_even_with_no_deferral(proj, monkeypatch):
    # Kills: skipping the file when there is nothing to carry (the rulings still need a committed home).
    write(proj.feat, LEDGER, "T1: merged\nT2: Ruling: only a ruling\n")
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    body = (proj.feat / RULINGS).read_text(encoding="utf-8")
    assert "Ruling: only a ruling" in body and not re.search(r"T\d+: deferred", body)
    assert carry_rows(proj.page_text(proj.feat)) == []


@pytest.mark.parametrize("state_ledger", ["none", "missing"])
def test_a_project_with_no_ledger_yet_says_so_and_does_not_crash(proj, monkeypatch, capsys, state_ledger):
    # Kills: a crash on a missing ledger; silence about what was (not) written.
    if state_ledger == "none":
        write(proj.feat, ".superpowers/sdd/run-1/STATE.md", state_text(proj.mail).replace(f"Ledger: {LEDGER}", "Ledger: none"))
    capsys.readouterr()
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    out = capsys.readouterr().out
    assert "no rulings file written" in out and "no ledger" in out
    assert not (proj.feat / RULINGS).exists()
    assert row_of(proj.page_text(proj.feat), proj.mail)[2].startswith("merging (tip ")  # the refresh itself still finished


def test_non_default_plan_layout_places_the_rulings_file_in_the_table_s_place(tmp_path, monkeypatch, capsys):
    # Kills: a hard-coded docs/superpowers/plans directory; a Python- or layout-specific assumption (a Go project, plans in work/plans).
    repo = tmp_path / "gop"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    commit(repo, "main.go", "package main\n")
    plan = "work/plans/gateway.md"
    write(repo, plan, plan_text("Gateway", "Ship the gateway.", 2))
    write(repo, ".supespec/orchkit.toml", '[progress]\nplans = ["work/plans/*.md"]\n')
    git(repo, "add", "work", ".supespec")
    git(repo, "commit", "-m", "plan")
    assert run(repo, monkeypatch, "adopt") == 0
    git(repo, "add", "progress.md")
    git(repo, "commit", "-m", "page")
    git(repo, "checkout", "-b", "gateway")
    write(repo, ".superpowers/sdd/run-1/STATE.md", state_text(plan))
    write(repo, LEDGER, "T1: Ruling: use net/http\nT2: deferred G1: no timeout on the dial: later\n")
    commit(repo, "gateway.go", "package main\n")
    capsys.readouterr()
    assert run(repo, monkeypatch, "refresh", "--finishing") == 0
    assert "added carry-over gateway: G1" in capsys.readouterr().out
    body = (repo / "docs/reviews/2026-11-23-gateway-rulings.md").read_text(encoding="utf-8")
    assert "Ruling: use net/http" in body and "T2: deferred G1: no timeout on the dial: later" in body
    assert not (repo / "work/plans/reviews").exists() and not (repo / "docs/superpowers").exists()


def test_two_tasks_with_the_same_finding_text_get_two_rows_and_neither_hides_the_other(proj, monkeypatch, capsys):
    # Kills: harvest dedup and carry_covers keyed on the finding text alone (task T4's row swallowed by T3's).
    write(proj.feat, LEDGER, "T3: deferred F1: stale key: a\nT4: deferred F1: stale key: b\n")
    capsys.readouterr()
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    cells = [c for _i, c in pp._data_rows(pp._section_text(proj.page_text(proj.feat), "Carry-over"))]
    assert [c[2] for c in cells] == ["deferred at review (T3)", "deferred at review (T4)"]
    capsys.readouterr()
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    assert "added carry-over" not in capsys.readouterr().out  # idempotent per task


def test_an_untagged_old_row_still_covers_a_deferral_of_any_task(proj, monkeypatch, capsys):
    # Kills: a task match that breaks rows stored without a `(T<n>)` tag.
    write(proj.feat, LEDGER, "T3: deferred F1: stale key: a\n")
    page = proj.page_text(proj.feat).replace(
        "| Open task | From plan | Why it is open | Target plan |\n|---|---|---|---|\n",
        "| Open task | From plan | Why it is open | Target plan |\n|---|---|---|---|\n| F1: stale key: a | mail-receipts | old | y |\n", 1)
    (proj.feat / "progress.md").write_text(page, encoding="utf-8")
    capsys.readouterr()
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    assert "added carry-over" not in capsys.readouterr().out


def test_a_carry_over_table_with_reordered_columns_is_read_by_header_and_adds_no_second_row(proj, monkeypatch, capsys):
    # Kills: Carry-over rows read by position while rows are written by header (the row re-added on every run).
    proj.feat_work()  # an unmerged branch, as a finishing one is
    write(proj.feat, LEDGER, "T3: deferred F1: stale key: a\n")
    page = proj.page_text(proj.feat).replace(
        "| Open task | From plan | Why it is open | Target plan |\n|---|---|---|---|\n",
        "| From plan | Open task | Target plan | Why it is open |\n|---|---|---|---|\n", 1)
    (proj.feat / "progress.md").write_text(page, encoding="utf-8")
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    first = proj.page_text(proj.feat)
    capsys.readouterr()
    assert run(proj.feat, monkeypatch, "refresh", "--finishing") == 0
    assert "added carry-over" not in capsys.readouterr().out
    assert proj.page_text(proj.feat) == first
