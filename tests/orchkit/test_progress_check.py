"""`orchkit progress check`: the gate and its rule table, on real git repos under tmp_path. No network.

One right fixture (the `Project` of test_progress_refresh, refreshed and classified), then single-change mutations; each
wrong-input test asserts the exit code and that exactly one rule is named. Every rule has a mutation that kills it.
"""
import os
import re
import shutil
from pathlib import Path

import pytest
from test_progress_refresh import (NOW, OBJECTIVES_HEAD, PLANS, Project, commit, git, legacy_template,  # noqa: F401
                                   plan_text, run, set_cell, set_note, write)

from orchkit import cli, config, progress_build as pb, progress_check, progress_page as pp

PAGE = "progress.md"
RULE_LINE = re.compile(r"^([a-z-]+): ")
ALL_NAMES = progress_check.RULES + (progress_check.UNCLASSIFIED_RULE, progress_check.HAND_TICK_RULE)
CARRY_HEAD = "| Open task | From plan | Why it is open | Target plan |\n|---|---|---|---|\n"


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setenv("ORCHKIT_TEST_CLOCK", "1")
    monkeypatch.setenv("ORCHKIT_NOW", str(NOW))


class Right(Project):
    """The shared right fixture, refreshed, with the third plan claimed by a Note, a planless objective, committed."""

    def __init__(self, tmp_path, monkeypatch):
        super().__init__(tmp_path, monkeypatch)
        self.mp = monkeypatch
        assert run(self.main, monkeypatch, "refresh") == 0
        text = set_note(self.page_text(), self.site, "internal tooling, no objective")
        text = text.replace("|---|---|---|---|\n", "|---|---|---|---|\n| Docs published | | unplanned since 2026-11-20 | ⬜ |\n", 1)
        self.write_page(text)
        assert run(self.main, monkeypatch, "refresh") == 0
        git(self.main, "add", PAGE)
        git(self.main, "commit", "-m", "classified page")
        git(self.feat, "merge", "main")
        self.worked = 0
        self.work()  # the branch is unmerged, as a live one is

    def work(self):
        self.worked += 1
        return commit(self.feat, f"receipts-{self.worked}.txt")

    def write_page(self, text, root=None):
        ((root or self.main) / PAGE).write_text(text, encoding="utf-8")

    def edit(self, fn, settle=True):
        """Write `fn(page text)`. `settle` then rewrites what a refresh derives from the plan rows (the Done cells, the
        Missing table, the `Plans merged` bar), so a hand edit of one rule's input breaks that rule alone; the tests of
        the consistency rule itself pass `settle=False`."""
        text = fn(self.page_text())
        self.write_page(settled(self, text) if settle else text)

    def gate(self, capsys, *args, root=None):
        capsys.readouterr()
        code = run(root or self.main, self.mp, "check", *args)
        return code, capsys.readouterr().out.splitlines()

    def cfg(self):
        return config.load(None, start=self.main)

    def result(self, disabled=frozenset(), strict=False):
        return progress_check.run(self.main, self.cfg(), self.page_text(), strict, frozenset(disabled))

    def unmerged_branch(self, name="hotfix"):
        git(self.main, "checkout", "-b", name)
        sha = commit(self.main, f"{name}.txt")
        git(self.main, "checkout", "main")
        return sha


def settled(proj, text):
    """`text` with the Done cells, the Missing table and the header bar rewritten from the plan rows it holds."""
    try:
        page = pp.parse(text)
        judged, marks, missing, want = progress_check.page_view(progress_check._Page(proj.main, proj.cfg(), page))
        zones = {"missing": pb.scrub(pb.missing_zone(page.objectives, missing)),
                 "header": re.sub(r"(- Plans merged: ).*", lambda m: m.group(1) + want, page.zones["header"])}
        try:
            zones["objective-marks"] = pp.with_done(page.zones["objective-marks"], marks)
        except ValueError:
            pass  # a row that cannot take a Done mark is the test's own input
        return pp.render(page, zones)
    except (pp.PageError, ValueError, KeyError):
        return text


@pytest.fixture
def proj(tmp_path, monkeypatch):
    return Right(tmp_path, monkeypatch)


def named(lines):
    return {m.group(1) for line in lines if (m := RULE_LINE.match(line)) and m.group(1) in ALL_NAMES}


def only(code, lines, rule):
    assert (code, named(lines)) == (1, {rule}), lines


def zone_edit(text, zone, fn):
    page = pp.parse(text)
    return pp.render(page, {zone: fn(page.zones[zone])})


def set_landed(text, path, sha):
    def body(old):
        lines = [ln for ln in old.split("\n") if ln.startswith("- ") and not ln.startswith(f"- {path}:")]
        return "\n".join(lines + [f"- {path}: {sha}"]) + "\n\n"
    return zone_edit(text, "landed", body)


def claim_merged(text, plan, sha, landed=None):
    return set_landed(set_cell(text, plan, 2, f"✅ {sha}"), plan, landed or sha)


def edit_row(text, plan, fn):
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("|") and f"({plan})" in line and len(pp._cells(line)) == 5:
            lines[i] = "| " + " | ".join(fn(pp._cells(line))) + " |"
            return "\n".join(lines)
    raise AssertionError(plan)


def add_group(text, glob, name):
    return text.replace("- none yet", f"- {glob}: {name}", 1)


def add_carry(text, task, plan):
    return text.replace(CARRY_HEAD, CARRY_HEAD + f"| {task} | {plan} | not needed yet | later |\n", 1)


def add_objective(text, row):
    return text.replace("|---|---|---|---|\n", "|---|---|---|---|\n" + row + "\n", 1)


# ---------------------------------------------------------------- one wrong input per rule

def m_ledger_readable(p):
    p.write_page("")


def m_required_sections(p):
    p.write_page("# Progress\n")


def m_generated_zone(p):
    p.edit(lambda t: set_cell(t, p.pay, 0, f"[Card Payments Renamed]({p.pay})"))


def m_plan_covered(p):
    write(p.main, f"{PLANS}/extra.md", plan_text("Extra", "More.", 1))


def m_spec_covered(p):
    write(p.main, "specs/004-new/spec.md", "# New\n")


def m_row_points(p):
    (p.main / p.site).unlink()


def m_merged_true(p):
    sha = p.work()[:7]
    p.edit(lambda t: claim_merged(set_cell(t, p.mail, 3, "▰▰▰▰▰▰▰▰▰▰ 12/12"), p.mail, sha))


def m_tasks_resolved(p):
    p.edit(lambda t: set_note(set_cell(t, p.pay, 3, "▰▰▰▰▰▰▰▱▱▱ 2/3"), p.pay, "carried to Receipt emails"))


def m_objective(p):
    p.edit(lambda t: add_objective(t, "| Audit log | | | ⬜ |"))


def m_branch(p):
    p.unmerged_branch()


def m_unfinished(p):
    (p.feat / ".superpowers/sdd/run-1/STATE.md").unlink()


def m_row_shape(p):
    p.edit(lambda t: set_cell(t, p.mail, 2, "done"))


RULINGS_FILE = f"{PLANS}/reviews/mail-receipts-rulings.md"
RULINGS_BODY = "# Rulings\n\n- Ruling: keep it\n\n# Deferred findings\n\n- T3: deferred F1: stale key: minor\n"


def m_deferral(p):
    write(p.main, RULINGS_FILE, RULINGS_BODY)


def m_second_page(p):
    write(p.main, "docs/progress.md", "# Progress\n")
    git(p.main, "add", "docs/progress.md")


def test_committed_run_ledgers_are_not_a_second_log(proj, capsys):
    for rel in (".superpowers/sdd/x/progress.md", "docs/research/y/sdd/z/progress.md"):
        write(proj.main, rel, "# ledger\n")
        git(proj.main, "add", "-f", rel)
    assert "one-progress-page" not in {p.rule for p in proj.result()}


MUTATIONS = {
    "ledger-readable": m_ledger_readable,
    "required-sections-present": m_required_sections,
    "generated-zone-current": m_generated_zone,
    "every-plan-file-covered": m_plan_covered,
    "every-spec-directory-covered": m_spec_covered,
    "row-points-to-real-file": m_row_points,
    "merged-row-is-true": m_merged_true,
    "merged-row-tasks-resolved": m_tasks_resolved,
    "objective-has-plans": m_objective,
    "in-flight-branch-claimed": m_branch,
    "unfinished-plan-has-state": m_unfinished,
    "row-shape": m_row_shape,
    "deferrals-have-carry-rows": m_deferral,
    "one-progress-page": m_second_page,
}


def test_gate_mutations_cover_every_rule():
    assert set(MUTATIONS) == set(progress_check.RULES) and len(progress_check.RULES) == 14


@pytest.mark.parametrize("rule", progress_check.RULES)
def test_gate_every_rule_is_live(rule, proj, capsys):
    assert proj.gate(capsys) == (0, [])
    MUTATIONS[rule](proj)
    code, lines = proj.gate(capsys)
    only(code, lines, rule)  # the fixture exercises this rule alone
    assert [p.rule for p in proj.result()] and {p.rule for p in proj.result()} == {rule}
    assert proj.result(disabled={rule}) == []  # with the rule disabled the same input passes
    assert {p.rule for p in proj.result(disabled=set(progress_check.RULES) - {rule})} == {rule}


# ---------------------------------------------------------------- the design's test table

def test_gate_empty_file(proj, capsys):
    proj.write_page("")
    only(*proj.gate(capsys), "ledger-readable")


def test_gate_whitespace_only(proj, capsys):
    proj.write_page("\n\n  \n")
    only(*proj.gate(capsys), "ledger-readable")


def test_gate_title_only(proj, capsys):
    proj.write_page("# Progress\n")
    only(*proj.gate(capsys), "required-sections-present")


def test_gate_no_page(proj, capsys):
    (proj.main / PAGE).unlink()
    code, lines = proj.gate(capsys)
    assert (code, lines) == (2, [])


def test_gate_not_a_repository(tmp_path, monkeypatch, capsys):
    bare = tmp_path / "plain"
    bare.mkdir()
    (bare / PAGE).write_text("# Progress\n")
    assert not (bare / ".git").exists()
    monkeypatch.chdir(bare)
    capsys.readouterr()
    assert cli.main(["progress", "check"]) == 2
    out = capsys.readouterr()
    assert out.out == "" and "not a git repository" in out.err


def test_gate_unreadable_page_is_broken(proj, capsys):
    (proj.main / PAGE).write_bytes(b"# Progress\n\xff\xfe\n")
    capsys.readouterr()
    assert run(proj.main, proj.mp, "check") == 2
    assert "cannot read" in capsys.readouterr().err


def test_gate_page_setting_outside_the_tree_is_broken(proj, capsys):
    write(proj.main, ".supespec/orchkit.toml", '[progress]\npage = "../progress.md"\n')
    capsys.readouterr()
    (proj.main.parent / PAGE).write_text((proj.main / PAGE).read_text())  # the page the setting points at exists
    assert run(proj.main, proj.mp, "check") == 2
    assert "contains '..'" in capsys.readouterr().err


def test_gate_unborn_head_is_broken(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "fresh"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    (repo / PAGE).write_text("# Progress\n")
    monkeypatch.chdir(repo)
    capsys.readouterr()
    assert cli.main(["progress", "check"]) == 2
    assert "no commit yet" in capsys.readouterr().err


def test_gate_branch_of_record_that_does_not_resolve_is_broken(tmp_path, monkeypatch, capsys):
    # Kills: dropping the branch test in `broken_input` (an unmerged branch then goes unnoticed on a `master` repo).
    repo = tmp_path / "old-style"
    repo.mkdir()
    git(repo, "init", "-b", "master")
    commit(repo, "README.md")
    write(repo, f"{PLANS}/p.md", plan_text("P", "Goal.", 1))
    git(repo, "add", PLANS)
    git(repo, "commit", "-m", "plan")
    write(repo, ".supespec/orchkit.toml", '[project]\nintegration_branch = "master"\n')  # adopt refuses a branch of record that does not resolve
    assert run(repo, monkeypatch, "adopt") == 0
    (repo / ".supespec/orchkit.toml").unlink()  # old-style repo: the default `main` is not there
    git(repo, "checkout", "-b", "hot")
    commit(repo, "hot.txt")
    git(repo, "checkout", "master")
    capsys.readouterr()
    assert run(repo, monkeypatch, "check") == 2
    out = capsys.readouterr()
    assert out.out == "" and "branch of record main does not resolve" in out.err
    write(repo, ".supespec/orchkit.toml", '[project]\nintegration_branch = "master"\n')
    code = run(repo, monkeypatch, "check")
    assert code == 1 and "in-flight-branch-claimed: the unmerged branch hot" in capsys.readouterr().out  # judged now


def test_gate_nothing_to_index(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "empty"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    commit(repo, "README.md")
    assert run(repo, monkeypatch, "adopt") == 0
    capsys.readouterr()
    assert run(repo, monkeypatch, "check") == 0
    assert capsys.readouterr().out == ""


def test_gate_conflict_marker_outside_the_zones_is_broken_input_like_refresh(proj, capsys):
    # Kills: dropping the `_conflicts_outside_zones` call from `_check` (check passed while refresh refused the same page).
    text = proj.page_text()
    proj.write_page(text.replace("# Progress\n", "# Progress\n\n<<<<<<< HEAD\nmine\n=======\ntheirs\n>>>>>>> other\n", 1))
    assert "<<<<<<< HEAD" in proj.page_text()
    capsys.readouterr()
    assert run(proj.main, proj.mp, "check") == 2
    out = capsys.readouterr()
    assert out.out == "" and "conflict marker outside the generated zones" in out.err
    assert run(proj.main, proj.mp, "refresh") == 2
    proj.write_page(text)
    assert proj.gate(capsys) == (0, [])


def test_gate_unindexed_plan(proj, capsys):
    m_plan_covered(proj)
    only(*proj.gate(capsys), "every-plan-file-covered")


def test_gate_unindexed_spec(proj, capsys):
    m_spec_covered(proj)
    only(*proj.gate(capsys), "every-spec-directory-covered")


def test_gate_stale_generated_zone(proj, capsys):
    m_generated_zone(proj)
    only(*proj.gate(capsys), "generated-zone-current")


def test_gate_false_merged_claim_names_one_rule(proj, capsys):
    m_merged_true(proj)
    code, lines = proj.gate(capsys)
    only(code, lines, "merged-row-is-true")
    assert "not reachable from main" in lines[0]


def test_gate_mistyped_sha_names_one_rule(proj, capsys):
    proj.edit(lambda t: claim_merged(set_cell(t, proj.mail, 3, "▰▰▰▰▰▰▰▰▰▰ 12/12"), proj.mail, "deadbee"))
    code, lines = proj.gate(capsys)
    only(code, lines, "merged-row-is-true")
    assert "does not resolve" in lines[0]
    assert "generated-zone-current" not in "\n".join(lines)


def test_gate_objective_without_plan(proj, capsys):
    m_objective(proj)
    only(*proj.gate(capsys), "objective-has-plans")


def test_gate_objective_names_a_ghost_plan(proj, capsys):
    proj.edit(lambda t: add_objective(t, f"| Ghost | | [ghost]({PLANS}/ghost.md) | ⬜ |"))
    code, lines = proj.gate(capsys)
    only(code, lines, "objective-has-plans")
    assert "ghost.md" in lines[0]


def test_gate_unclaimed_branch(proj, capsys):
    m_branch(proj)
    code, lines = proj.gate(capsys)
    only(code, lines, "in-flight-branch-claimed")
    assert "hotfix" in lines[0]


def test_gate_unfinished_plan_no_state(proj, capsys):
    m_unfinished(proj)
    code, lines = proj.gate(capsys)
    only(code, lines, "unfinished-plan-has-state")
    assert "mail-receipts" in lines[0]


def test_gate_unfinished_plan_no_state_with_dots_in_the_branch_name(proj, capsys):
    # Kills: comparing `src._slug` (no `.`/`_` fold) instead of `plan_slug` and `branch_slug`, the merge rule's slugs.
    git(proj.main, "worktree", "remove", "--force", str(proj.feat))
    git(proj.main, "worktree", "add", "-b", "025-mail.receipts", str(proj.feat))
    code, lines = proj.gate(capsys)
    only(code, lines, "unfinished-plan-has-state")
    assert "025-mail.receipts" in lines[0]


def test_gate_carried_to_nothing(proj, capsys):
    m_tasks_resolved(proj)
    only(*proj.gate(capsys), "merged-row-tasks-resolved")


def test_gate_bad_status_names_the_row(proj, capsys):
    m_row_shape(proj)
    code, lines = proj.gate(capsys)
    only(code, lines, "row-shape")
    assert "Receipt Emails" in lines[0] and "'done'" in lines[0]


def test_gate_short_row_names_the_row(proj, capsys):
    proj.edit(lambda t: edit_row(t, proj.mail, lambda cells: cells[:4]))
    code, lines = proj.gate(capsys)
    only(code, lines, "row-shape")
    assert "Receipt Emails" in lines[0] and "4 cells, expected 5" in lines[0]


def test_gate_short_row_with_a_lost_status_cell_gives_one_line(proj, capsys):
    proj.edit(lambda t: edit_row(t, proj.mail, lambda cells: cells[:2] + cells[3:]))
    code, lines = proj.gate(capsys)
    only(code, lines, "row-shape")
    assert len(lines) == 1  # the row is judged by its cell count only, not again by a shifted status


def test_gate_plans_table_without_a_header_is_judged_at_five_cells(proj):
    def headerless(body):
        rows = [ln for ln in body.split("\n") if ln.startswith("|") and not ln.startswith("| Plan |") and not ln.startswith("|---")]
        rows = ["| " + " | ".join(pp._cells(r)[:4]) + " |" for r in rows]
        return "\n".join(rows) + "\n\n"
    proj.edit(lambda t: zone_edit(t, "plans", headerless))
    assert "row-shape" in {p.rule for p in proj.result()}


def test_gate_objective_done_mark_blocked_is_a_status_mark(proj):
    proj.edit(lambda t: add_objective(t, f"| Stuck | | [m]({PLANS}/mail-receipts.md) | ⛔ |"))
    assert "row-shape" not in {p.rule for p in proj.result()}


def test_gate_opted_out_skip(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "declined"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    commit(repo, ".supespec/progress-declined", "no\n")
    capsys.readouterr()
    assert run(repo, monkeypatch, "check") == 0
    assert "opted out" in capsys.readouterr().out
    assert not (repo / PAGE).exists()


def test_gate_note_survives_refresh(proj, capsys):
    proj.edit(lambda t: set_note(t, proj.mail, "waits on the mail provider"))
    assert proj.gate(capsys) == (0, [])
    assert run(proj.main, proj.mp, "refresh") == 0
    assert pp.parse(proj.page_text()).notes[proj.mail] == "waits on the mail provider"
    assert proj.gate(capsys) == (0, [])


def test_gate_merged_plan_with_no_count(proj, capsys, tmp_path):
    from test_progress_refresh import merge_branch
    merge_branch(proj.main, "docs-site")
    assert run(proj.main, proj.mp, "refresh") == 0
    assert pp.parse(proj.page_text()).landed[proj.site]
    row = [cells for _i, cells in pp._data_rows(pp.parse(proj.page_text()).zones["plans"]) if proj.site in cells[0]][0]
    assert row[2].startswith("✅ ") and row[3] == "–"
    assert proj.gate(capsys) == (0, [])


def test_gate_merging_mark(proj, capsys):
    proj.work()
    assert run(proj.feat, proj.mp, "refresh", "--finishing") == 0
    row = [c for _i, c in pp._data_rows(pp.parse(proj.page_text(proj.feat)).zones["plans"]) if proj.mail in c[0]][0]
    assert re.fullmatch(r"merging \(tip [0-9a-f]{7}\)", row[2])
    assert proj.gate(capsys, root=proj.feat) == (0, [])
    git(proj.feat, "add", PAGE)
    git(proj.feat, "commit", "-m", "page at finish")
    git(proj.main, "merge", "--no-ff", "mail-receipts", "-m", "Merge branch 'mail-receipts'")
    assert run(proj.main, proj.mp, "refresh") == 0
    row = [c for _i, c in pp._data_rows(pp.parse(proj.page_text()).zones["plans"]) if proj.mail in c[0]][0]
    assert re.fullmatch(r"✅ [0-9a-f]{7}", row[2])
    assert proj.gate(capsys) == (0, [])


def test_gate_stamp_and_resume_not_gated(proj, capsys):
    def change(text):
        text = text.replace("- Refreshed: 2026-11-23", "- Refreshed: 2026-01-01")
        return zone_edit(text, "resume", lambda body: body.replace("T9", "something else"))
    proj.edit(change)
    assert "2026-01-01" in proj.page_text() and "something else" in proj.page_text()
    assert proj.gate(capsys) == (0, [])


def done_cells(proj):
    return {o.requirement: o.done_cell for o in pp.parse(proj.page_text()).objectives}


def zone_messages(proj):
    return [p.message for p in proj.result() if p.rule == "generated-zone-current"]


def test_gate_forged_done_cell_fails(proj, capsys):
    # Kills: deleting the Done-cell loop in `_page_consistency` (the mail plan is 🔶, so ✅ is a false claim).
    proj.edit(lambda t: t.replace("| Receipt emails | | [mail](docs/superpowers/plans/mail-receipts.md) | 🔶 |",
                                  "| Receipt emails | | [mail](docs/superpowers/plans/mail-receipts.md) | ✅ |"), settle=False)
    assert done_cells(proj)["Receipt emails"] == "✅"
    only(*proj.gate(capsys), "generated-zone-current")
    assert any("'Receipt emails' is marked ✅" in m for m in zone_messages(proj))
    assert proj.gate(capsys, "--strict")[0] == 1


def test_gate_emptied_missing_zone_fails(proj, capsys):
    # Kills: deleting the Missing comparison in `_page_consistency`.
    proj.edit(lambda t: zone_edit(t, "missing", lambda body: "*Nothing missing: every objective is done.*\n\n"), settle=False)
    only(*proj.gate(capsys), "generated-zone-current")
    assert zone_messages(proj) == ["the missing zone differs from the objectives and plan rows on this page; run `orchkit progress refresh`"]


def test_gate_edited_missing_text_and_plan_state_fail(proj, capsys):
    # Kills: leaving `missing` fully blanked in `mask` with no consistency check (the Missing text and its Plan state).
    proj.edit(lambda t: zone_edit(t, "missing", lambda body: body.replace("Receipt emails", "Receipts")), settle=False)
    only(*proj.gate(capsys), "generated-zone-current")
    proj.edit(lambda t: zone_edit(t, "missing", lambda body: body.replace("Receipts", "Receipt emails").replace("8/12", "9/12")), settle=False)
    only(*proj.gate(capsys), "generated-zone-current")


def test_gate_forged_header_count_fails(proj, capsys):
    # Kills: deleting the `Plans merged` comparison in `_page_consistency`.
    proj.edit(lambda t: t.replace("- Plans merged: ▰▰▰▱▱▱▱▱▱▱ 1/3", "- Plans merged: ▰▰▰▰▰▰▰▰▰▰ 3/3"), settle=False)
    only(*proj.gate(capsys), "generated-zone-current")
    assert zone_messages(proj) == ["the header says Plans merged ▰▰▰▰▰▰▰▰▰▰ 3/3, but the plan rows on this page make it ▰▰▰▱▱▱▱▱▱▱ 1/3"]


def test_gate_forged_plan_state_and_tasks_fail(proj, capsys):
    # Kills: judging the Missing table by the objective text alone (the plan row's Status and Tasks feed its Plan state).
    proj.edit(lambda t: set_cell(t, proj.mail, 3, "▰▱▱▱▱▱▱▱▱▱ 1/12"), settle=False)
    only(*proj.gate(capsys), "generated-zone-current")
    proj.edit(lambda t: set_cell(set_cell(t, proj.mail, 3, "▰▰▰▰▰▰▰▱▱▱ 8/12"), proj.mail, 2, "⛔"), settle=False)
    only(*proj.gate(capsys), "generated-zone-current")


def test_gate_the_reviewers_false_done_page_fails_strict(proj, capsys):
    # The branch review's attack A7: objective ✅, Missing emptied, header 1/1 on one hand-edited page.
    def forge(text):
        text = text.replace("| [mail](docs/superpowers/plans/mail-receipts.md) | 🔶 |", "| [mail](docs/superpowers/plans/mail-receipts.md) | ✅ |")
        text = zone_edit(text, "missing", lambda body: "*Nothing missing: every objective is done.*\n\n")
        return text.replace("- Plans merged: ▰▰▰▱▱▱▱▱▱▱ 1/3", "- Plans merged: ▰▰▰▰▰▰▰▰▰▰ 3/3")
    proj.edit(forge, settle=False)
    code, lines = proj.gate(capsys, "--strict")
    assert (code, named(lines)) == (1, {"generated-zone-current"}) and len(lines) == 3, lines


def test_gate_honest_page_in_merge_lag_stays_clean(proj, capsys):
    # The plan merges while the page still says 🔶: the page's own rows still agree, so nothing fires until the refresh.
    proj.work()
    git(proj.main, "merge", "--no-ff", "mail-receipts", "-m", "Merge branch 'mail-receipts'")
    assert proj.gate(capsys) == (0, [])
    assert proj.gate(capsys, "--strict") == (0, [])
    assert run(proj.main, proj.mp, "refresh") == 0
    assert done_cells(proj)["Receipt emails"] == "✅"
    assert proj.gate(capsys, "--strict") == (0, [])


def test_gate_objective_done_through_a_group_row_is_consistent(proj, capsys):
    # Kills: dropping the landed-zone branch of `_page_plans` (a folded plan has no row of its own).
    group_mail(proj)
    git(proj.main, "merge", "--no-ff", "mail-receipts", "-m", "Merge branch 'mail-receipts'")
    assert run(proj.main, proj.mp, "refresh") == 0
    assert "Mail plans (1 plans)" in proj.page_text() and done_cells(proj)["Receipt emails"] == "✅"
    assert proj.gate(capsys, "--strict") == (0, [])
    proj.edit(lambda t: zone_edit(t, "missing", lambda body: "*No objectives listed yet.*\n\n"), settle=False)
    only(*proj.gate(capsys), "generated-zone-current")


def test_gate_right_input(proj, capsys):
    assert proj.gate(capsys) == (0, [])
    assert proj.result() == []


def test_gate_right_input_after_refresh(proj, capsys):
    assert run(proj.main, proj.mp, "refresh") == 0
    assert proj.gate(capsys) == (0, [])
    once = (proj.main / PAGE).read_bytes()
    assert run(proj.main, proj.mp, "refresh") == 0
    assert (proj.main / PAGE).read_bytes() == once


def test_gate_adopt_rerun(proj, capsys):
    capsys.readouterr()
    assert run(proj.main, proj.mp, "adopt") == 0
    assert capsys.readouterr().out == ""
    assert proj.gate(capsys) == (0, [])


def test_gate_merge_touching_only_the_page(proj, capsys):
    git(proj.main, "checkout", "-b", "page-only")
    proj.edit(lambda t: t.replace("- Refreshed: 2026-11-23", "- Refreshed: 2026-11-24"))
    git(proj.main, "add", PAGE)
    git(proj.main, "commit", "-m", "stamp")
    git(proj.main, "checkout", "main")
    git(proj.main, "merge", "--no-ff", "page-only", "-m", "Merge branch 'page-only'")
    git(proj.main, "branch", "-d", "page-only")
    assert proj.gate(capsys) == (0, [])


# ---------------------------------------------------------------- extra rows: posture

def test_gate_strict_fails_unclassified(proj, capsys):
    proj.edit(lambda t: set_note(t, proj.site, ""))
    assert run(proj.main, proj.mp, "refresh") == 0
    code, lines = proj.gate(capsys, "--strict")
    only(code, lines, "unclassified")
    assert len(lines) == 1 and "Docs Site" in lines[0]


def test_gate_prints_unclassified_count_without_strict(proj, capsys):
    proj.edit(lambda t: set_note(t, proj.site, ""))
    assert run(proj.main, proj.mp, "refresh") == 0
    assert proj.gate(capsys) == (0, ["unclassified: 1 rows"])
    assert proj.gate(capsys, "--strict")[0] == 1


def test_gate_strict_passes_classified_page(proj, capsys):
    assert proj.gate(capsys, "--strict") == (0, [])


def test_gate_unknown_flag_is_usage(proj, capsys):
    assert proj.gate(capsys, "--loose")[0] == 64
    assert proj.gate(capsys, "extra")[0] == 64


# ---------------------------------------------------------------- merging rows and lag

def finish(proj, commit_page):
    proj.work()
    assert run(proj.feat, proj.mp, "refresh", "--finishing") == 0
    if commit_page:
        git(proj.feat, "add", PAGE)
        git(proj.feat, "commit", "-m", "page at finish")


def test_gate_merging_row_after_merge_passes(proj, capsys):
    finish(proj, True)
    git(proj.main, "merge", "--no-ff", "mail-receipts", "-m", "Merge branch 'mail-receipts'")
    code, lines = proj.gate(capsys)
    assert code == 0 and named(lines) == set()
    assert lines == ["lag: Receipt Emails merged; run orchkit progress refresh"]


def group_mail(proj):
    """A group glob that claims the mail plan, on main and on the feature branch, before the plan merges."""
    proj.edit(lambda t: add_group(t, f"{PLANS}/mail-*.md", "Mail plans"))
    assert run(proj.main, proj.mp, "refresh") == 0
    git(proj.main, "add", PAGE)
    git(proj.main, "commit", "-m", "group the mail plans")
    git(proj.feat, "merge", "main")


def test_gate_grouped_plan_after_finish_and_merge_is_lag_not_staleness(proj, capsys):
    group_mail(proj)
    finish(proj, True)
    assert proj.gate(capsys, root=proj.feat) == (0, [])
    git(proj.main, "merge", "--no-ff", "mail-receipts", "-m", "Merge branch 'mail-receipts'")
    code, lines = proj.gate(capsys)
    assert (code, lines) == (0, ["lag: Receipt Emails merged; run orchkit progress refresh"])
    assert run(proj.main, proj.mp, "refresh") == 0
    assert "Mail plans (1 plans)" in proj.page_text()  # the next refresh folds the plan into its group row
    assert proj.gate(capsys) == (0, [])


def test_gate_grouped_plan_merged_without_a_finishing_row_is_lag_not_staleness(proj, capsys):
    group_mail(proj)
    git(proj.main, "merge", "--no-ff", "mail-receipts", "-m", "Merge branch 'mail-receipts'")
    assert proj.gate(capsys) == (0, [])
    assert run(proj.main, proj.mp, "refresh") == 0
    assert "Mail plans (1 plans)" in proj.page_text()
    assert proj.gate(capsys) == (0, [])


def test_gate_grouped_page_still_catches_a_hand_edit(proj, capsys):
    group_mail(proj)
    git(proj.main, "merge", "--no-ff", "mail-receipts", "-m", "Merge branch 'mail-receipts'")
    proj.edit(lambda t: set_cell(t, proj.mail, 0, f"[Renamed]({proj.mail})"))
    only(*proj.gate(capsys), "generated-zone-current")


def test_gate_merging_row_after_s7a_commit_passes(proj, capsys):
    finish(proj, True)
    tip = re.search(r"merging \(tip ([0-9a-f]+)\)", proj.page_text(proj.feat)).group(1)
    assert git(proj.feat, "rev-parse", "HEAD") != git(proj.feat, "rev-parse", tip)
    git(proj.feat, "merge-base", "--is-ancestor", tip, "HEAD")
    assert proj.gate(capsys, root=proj.feat) == (0, [])


def test_gate_merging_row_at_head_passes(proj, capsys):
    finish(proj, False)
    assert proj.gate(capsys, root=proj.feat) == (0, [])


def test_gate_merging_row_with_unknown_tip_fails(proj, capsys):
    proj.edit(lambda t: set_cell(t, proj.mail, 2, "merging (tip deadbee)"))
    code, lines = proj.gate(capsys)
    only(code, lines, "merged-row-is-true")
    assert "merging (tip deadbee)" in lines[0]


def test_gate_merging_row_on_a_branch_not_yet_merged_fails_from_main(proj, capsys):
    sha = proj.work()[:7]
    proj.edit(lambda t: set_cell(t, proj.mail, 2, f"merging (tip {sha})"))
    only(*proj.gate(capsys), "merged-row-is-true")
    assert proj.gate(capsys, root=proj.feat) == (0, [])  # from the branch it is an ancestor of HEAD


# ---------------------------------------------------------------- merged-row-is-true

def test_gate_landed_line_without_row_fails(proj, capsys):
    sha = git(proj.main, "rev-parse", "HEAD")
    proj.edit(lambda t: set_landed(t, f"{PLANS}/ghost.md", sha[:7]))
    code, lines = proj.gate(capsys)
    only(code, lines, "merged-row-is-true")
    assert "ghost.md" in lines[0] and "no row" in lines[0]


def test_gate_merged_row_without_landed_line_fails(proj, capsys):
    proj.edit(lambda t: zone_edit(t, "landed", lambda body: "*No merged plan recorded yet.*\n\n"))
    code, lines = proj.gate(capsys)
    only(code, lines, "merged-row-is-true")
    assert "no line for" in lines[0]


def test_gate_merged_row_disagrees_with_landed_line(proj, capsys):
    proj.edit(lambda t: re.sub(r"✅ [0-9a-f]{7}", "✅ 1234567", t, count=1))
    code, lines = proj.gate(capsys)
    only(code, lines, "merged-row-is-true")
    assert "1234567" in lines[0]


def test_gate_merged_row_sha_differing_in_the_last_of_seven_digits_fails(proj, capsys):
    def change(text):
        sha = re.search(r"✅ ([0-9a-f]{7})", text).group(1)
        other = sha[:6] + ("0" if sha[6] != "0" else "1")
        return text.replace(f"✅ {sha}", f"✅ {other}", 1)
    proj.edit(change)
    code, lines = proj.gate(capsys)
    only(code, lines, "merged-row-is-true")
    assert "but the landed line" in lines[0]


def test_gate_merged_claim_is_judged_against_the_branch_of_record_not_head(proj, capsys):
    sha = proj.work()[:7]
    text = claim_merged(set_cell(proj.page_text(proj.feat), proj.mail, 3, "▰▰▰▰▰▰▰▰▰▰ 12/12"), proj.mail, sha)
    proj.write_page(settled(proj, text), proj.feat)
    code, lines = proj.gate(capsys, root=proj.feat)
    only(code, lines, "merged-row-is-true")
    assert "not reachable from main" in lines[0]


def test_gate_a_spec_row_claiming_a_merge_names_no_plan_file(proj, capsys):
    write(proj.main, "specs/004-audit/spec.md", "# Feature Specification: Audit Trail\n")
    assert run(proj.main, proj.mp, "refresh") == 0
    proj.edit(lambda t: t.replace("| ⬜ unclassified | – |  |\n", "| ✅ abc1234 | – |  |\n", 1) if "no plan: [Audit Trail]" in t else t)
    assert "✅ abc1234" in proj.page_text()
    code, lines = proj.gate(capsys)
    only(code, lines, "merged-row-is-true")
    assert "names no plan file" in lines[0]


def test_gate_objective_row_that_cannot_take_a_done_mark_is_a_stale_zone(proj, capsys):
    proj.edit(lambda t: add_objective(t, f"| Open end | | [m]({PLANS}/mail-receipts.md) | ⬜"))  # no closing pipe
    code, lines = proj.gate(capsys)
    only(code, lines, "generated-zone-current")
    assert "Done mark" in lines[0]


def test_gate_merged_row_sha_compare_is_case_blind(proj, capsys):
    proj.edit(lambda t: re.sub(r"✅ ([0-9a-f]{7})", lambda m: "✅ " + m.group(1).upper(), t, count=1))
    assert proj.gate(capsys) == (0, [])


def test_gate_landed_sha_in_full_matches_its_short_row(proj, capsys):
    full = git(proj.main, "log", "--first-parent", "--merges", "-1", "--format=%H")
    proj.edit(lambda t: set_landed(t, proj.pay, full))
    assert proj.gate(capsys) == (0, [])


def test_gate_row_with_a_sha_of_six_digits_is_a_bad_shape(proj, capsys):
    proj.edit(lambda t: set_cell(t, proj.mail, 2, "✅ abc123"))
    only(*proj.gate(capsys), "row-shape")


def test_gate_group_row_with_a_sha_names_no_plan(proj, capsys):
    proj.edit(lambda t: add_group(t, f"{PLANS}/pay-*.md", "Pay plans"))
    assert run(proj.main, proj.mp, "refresh") == 0
    proj.edit(lambda t: re.sub(r"(\| Pay plans \(1 plans\) \| `[^`]*` \| )✅", r"\1✅ abc1234", t))
    code, lines = proj.gate(capsys)
    only(code, lines, "merged-row-is-true")
    assert "names no plan file" in lines[0]


# ---------------------------------------------------------------- groups, specs, links

def test_gate_group_row_covers_merged_plans(proj, capsys):
    proj.edit(lambda t: add_group(t, f"{PLANS}/pay-*.md", "Pay plans"))
    assert run(proj.main, proj.mp, "refresh") == 0
    text = proj.page_text()
    assert "Pay plans (1 plans)" in text and f"({proj.pay})" not in pp.parse(text).zones["plans"]
    assert pp.parse(text).landed[proj.pay]
    assert proj.gate(capsys) == (0, [])  # the plan, its landed line and its spec are all covered by the group


def test_gate_group_glob_matching_nothing_names_only_row_points(proj, capsys):
    proj.edit(lambda t: add_group(t, "docs/old/*.md", "Old plans"))
    code, lines = proj.gate(capsys)
    only(code, lines, "row-points-to-real-file")
    assert "docs/old/*.md" in lines[0]


def test_gate_row_points_to_deleted_file(proj, capsys):
    m_row_points(proj)
    code, lines = proj.gate(capsys)
    only(code, lines, "row-points-to-real-file")
    assert "docs-site.md" in lines[0]


def test_gate_objective_plan_link_with_an_anchor_still_names_the_plan(proj, capsys):
    proj.edit(lambda t: add_objective(t, f"| Anchored | | [site]({PLANS}/docs-site.md#goal) | ⬜ |"))
    assert proj.gate(capsys) == (0, [])
    proj.edit(lambda t: add_objective(t, f"| Ghost anchored | | [g]({PLANS}/ghost.md#goal) | ⬜ |"))
    only(*proj.gate(capsys), "objective-has-plans")


def test_gate_row_link_outside_the_tree_fails(proj, capsys):
    outside = proj.main.parent / "outside.md"
    outside.write_text("x\n")
    proj.edit(lambda t: set_cell(t, proj.mail, 0, "[Receipt Emails](../outside.md)"))
    code, lines = proj.gate(capsys)
    assert (code, named(lines)) == (1, {"row-points-to-real-file", "every-plan-file-covered"})


def test_gate_spec_without_plan_has_a_row_and_a_deleted_one_fails(proj, capsys):
    write(proj.main, "specs/004-audit/spec.md", "# Feature Specification: Audit Trail\n")
    assert run(proj.main, proj.mp, "refresh") == 0
    assert "no plan: [Audit Trail]" in proj.page_text()
    assert proj.gate(capsys) == (0, ["unclassified: 1 rows"])  # an uncovered spec folder reads unclassified, like a plan
    proj.edit(lambda t: set_note(t, "specs/004-audit/spec.md", "later"))
    assert run(proj.main, proj.mp, "refresh") == 0
    assert proj.gate(capsys) == (0, [])
    shutil.rmtree(proj.main / "specs/004-audit")
    code, lines = proj.gate(capsys)
    only(code, lines, "row-points-to-real-file")
    assert "specs/004-audit/spec.md" in lines[0]


def test_gate_spec_named_by_another_rows_link_is_covered(proj, capsys):
    write(proj.main, "specs/003-pay/extra.md", "x\n")  # same folder, not a new one
    assert proj.gate(capsys) == (0, [])


def test_gate_spec_folder_with_a_longer_name_is_not_covered_by_a_shorter_link(proj, capsys):
    write(proj.main, "specs/003-pay-later/spec.md", "# Later\n")
    only(*proj.gate(capsys), "every-spec-directory-covered")


def test_gate_page_in_a_subfolder_links_relative_to_itself(proj, capsys):
    write(proj.main, ".supespec/orchkit.toml", '[progress]\npage = "docs/status.md"\n')
    text = proj.page_text().replace("](docs/superpowers", "](../docs/superpowers").replace("](specs/", "](../specs/")
    write(proj.main, "docs/status.md", text)
    (proj.main / PAGE).unlink()
    assert run(proj.main, proj.mp, "refresh") == 0
    assert "| [Card Payment](superpowers/plans/pay-flow.md) |" in (proj.main / "docs/status.md").read_text()
    assert proj.gate(capsys) == (0, [])
    (proj.main / "docs/status.md").write_text((proj.main / "docs/status.md").read_text().replace(
        "| Receipt emails |", f"| Ghost | | [g](../{PLANS}/ghost.md) | ⬜ |\n| Receipt emails |", 1))
    assert run(proj.main, proj.mp, "refresh") == 0
    only(*proj.gate(capsys), "objective-has-plans")


def test_gate_a_longer_spec_folder_name_does_not_cover_a_shorter_one(proj, capsys):
    write(proj.main, "specs/004-ab/spec.md", "# Longer\n")
    write(proj.main, f"{PLANS}/longer.md", plan_text("Longer", "Do more.", 1, "004-ab"))
    assert run(proj.main, proj.mp, "refresh") == 0
    proj.edit(lambda t: set_note(t, f"{PLANS}/longer.md", "claimed"))
    assert run(proj.main, proj.mp, "refresh") == 0
    assert proj.gate(capsys) == (0, [])
    write(proj.main, "specs/004-a/spec.md", "# Shorter\n")
    only(*proj.gate(capsys), "every-spec-directory-covered")


def test_gate_a_group_covers_only_the_specs_of_its_own_plans(proj, capsys):
    proj.edit(lambda t: add_group(t, f"{PLANS}/pay-*.md", "Pay plans"))
    assert run(proj.main, proj.mp, "refresh") == 0
    assert proj.gate(capsys) == (0, [])
    write(proj.main, "specs/005-other/spec.md", "# Other\n")
    only(*proj.gate(capsys), "every-spec-directory-covered")


def test_gate_group_glob_that_matches_a_file_that_is_no_plan_points_to_a_real_file(proj, capsys):
    proj.edit(lambda t: add_group(t, "READ*.md", "Readmes"))
    assert proj.gate(capsys) == (0, [])


def test_gate_group_glob_whose_star_crosses_folders_matches_the_plan(proj, capsys):
    proj.edit(lambda t: add_group(t, "docs/*pay-flow.md", "Pay plans"))
    assert run(proj.main, proj.mp, "refresh") == 0
    assert "Pay plans (1 plans)" in proj.page_text()
    assert proj.gate(capsys) == (0, [])


def test_gate_row_shape_other_rows(proj, capsys):
    proj.edit(lambda t: t.replace("| ⬜ |\n", "| maybe |\n", 1), settle=False)  # first Objectives row's Done mark
    code, lines = proj.gate(capsys)
    only(code, lines, "row-shape")
    assert "Objectives row 1" in lines[0]


def test_gate_row_shape_objective_with_a_missing_cell(proj, capsys):
    proj.edit(lambda t: add_objective(t, f"| Short | [m]({PLANS}/mail-receipts.md) | ⬜ |"), settle=False)
    code, lines = proj.gate(capsys)
    only(code, lines, "row-shape")
    assert "Objectives row 1 (Short)" in lines[0] and "3 cells, expected 4" in lines[0]
    proj.edit(lambda t: t.replace("| Short | [m]", "| Long | | [m]").replace("mail-receipts.md) | ⬜ |\n", "mail-receipts.md) | ⬜ | more |\n", 1), settle=False)
    code, lines = proj.gate(capsys)
    only(code, lines, "row-shape")
    assert "Objectives row 1 (Long)" in lines[0] and "5 cells, expected 4" in lines[0]


@pytest.mark.parametrize("status", ["🔶", "⬜", "⛔", "⬜ unclassified", "✅ abc1234", "✅ ABC1234", f"✅ {'a' * 40}",
                                    "merging (tip abc1234)", f"merging (tip {'a' * 40})"])
def test_gate_row_shape_accepts_every_status_mark(proj, status):
    proj.edit(lambda t: set_cell(t, proj.mail, 2, status))
    assert "row-shape" not in {p.rule for p in proj.result()}


@pytest.mark.parametrize("status", ["", "✅", "done", "✅ abc123", f"✅ {'a' * 41}", "✅ abc123g", "✅abc1234", "✅ abc1234 x",
                                    "🔶 x", "unclassified", "⬜ unclassified x", "merging abc1234", "merging (tip abc123)",
                                    "merging (tip abc1234) x", "Merging (tip abc1234)", "⬜unclassified"])
def test_gate_row_shape_refuses_a_bad_status(proj, status):
    proj.edit(lambda t: set_cell(t, proj.mail, 2, status))
    assert "row-shape" in {p.rule for p in proj.result()}


# ---------------------------------------------------------------- merged-row-tasks-resolved

def partly_done(proj, note=None, carry=None, status_row="pay"):
    def change(text):
        text = set_cell(text, proj.pay, 3, "▰▰▰▰▰▰▰▱▱▱ 2/3")
        if note:
            text = set_note(text, proj.pay, note)
        if carry:
            text = add_carry(text, "Task 3: refund", carry)
        return text
    proj.edit(change)


@pytest.mark.parametrize("note,carry,fails", [
    (None, None, True),
    ("carried to Receipt emails", None, True),
    ("dropped: operator ruling 2026-11-20", None, False),
    ("not dropped: yet", None, True),
    (None, "Card Payment", False),
    (None, "card payment", False),
    (None, "[Card Payment](docs/superpowers/plans/pay-flow.md)", False),
    (None, "docs/superpowers/plans/pay-flow.md", False),
    (None, "pay-flow", False),
    (None, "[Card Payment](elsewhere.md)", False),
    (None, "[Something else](elsewhere.md)", True),
    (None, "Receipt Emails", True),
])
def test_gate_merged_row_tasks_resolved_table(proj, capsys, note, carry, fails):
    partly_done(proj, note, carry)
    code, lines = proj.gate(capsys)
    if fails:
        only(code, lines, "merged-row-tasks-resolved")
    else:
        assert (code, lines) == (0, [])


def test_gate_carry_over_names_the_plan_by_its_path_from_a_page_in_a_subfolder(proj, capsys):
    write(proj.main, ".supespec/orchkit.toml", '[progress]\npage = "docs/status.md"\n')
    text = proj.page_text().replace("](docs/superpowers", "](../docs/superpowers").replace("](specs/", "](../specs/")
    write(proj.main, "docs/status.md", text)
    (proj.main / PAGE).unlink()
    assert run(proj.main, proj.mp, "refresh") == 0
    page = proj.main / "docs/status.md"
    page.write_text(set_cell(page.read_text(), "superpowers/plans/pay-flow.md", 3, "▰▰▰▰▰▰▰▱▱▱ 2/3"))
    only(*proj.gate(capsys), "merged-row-tasks-resolved")
    page.write_text(add_carry(page.read_text(), "Task 3: refund", f"{PLANS}/pay-flow.md"))
    assert proj.gate(capsys) == (0, [])


def test_gate_merged_row_with_every_task_done_or_no_count_passes(proj, capsys):
    assert proj.gate(capsys) == (0, [])  # pay is 3/3
    proj.edit(lambda t: set_cell(t, proj.pay, 3, "–"))
    assert proj.gate(capsys) == (0, [])
    proj.edit(lambda t: set_cell(t, proj.pay, 3, "▰▰▰▰▰▰▰▰▰▰ 4/3"))
    assert proj.gate(capsys) == (0, [])


def test_gate_open_plan_with_a_partial_count_is_not_judged(proj, capsys):
    proj.edit(lambda t: set_cell(t, proj.mail, 3, "▰▱▱▱▱▱▱▱▱▱ 1/12"))
    assert proj.gate(capsys) == (0, [])


def test_gate_merged_row_tasks_of_a_group_row_are_not_judged(proj, capsys):
    proj.edit(lambda t: add_group(t, f"{PLANS}/pay-*.md", "Pay plans"))
    assert run(proj.main, proj.mp, "refresh") == 0
    assert proj.gate(capsys) == (0, [])


# ---------------------------------------------------------------- objective-has-plans

def test_gate_objective_with_unplanned_since_passes(proj, capsys):
    assert "unplanned since 2026-11-20" in proj.page_text()
    assert proj.gate(capsys) == (0, [])


def test_gate_objective_with_only_a_spec_link_is_planless(proj, capsys):
    proj.edit(lambda t: add_objective(t, "| Spec only | [story](specs/003-pay/spec.md#us2) | | ⬜ |"))
    only(*proj.gate(capsys), "objective-has-plans")


def test_hand_tick_without_plan_warns(proj, capsys):
    # Kills: leaving a hand-ticked, planless objective silent (the gate then passes a claim nothing backs).
    proj.edit(lambda t: add_objective(t, "| Done by hand | | | ✅ |"))
    assert proj.gate(capsys) == (0, ['WARN objective "Done by hand": ticked by hand with no plan'])


def test_hand_tick_without_plan_fails_strict(proj, capsys):
    proj.edit(lambda t: add_objective(t, "| Done by hand | | | ✅ |"))
    code, lines = proj.gate(capsys, "--strict")
    only(code, lines, "objective-hand-tick")
    assert not any(line.startswith("WARN") for line in lines)


def test_hand_tick_with_unplanned_since_is_not_warned(proj, capsys):
    proj.edit(lambda t: add_objective(t, "| Done by hand | | unplanned since 2026-11-20 | ✅ |"))
    assert proj.gate(capsys, "--strict") == (0, [])


def test_spec_folder_without_spec_md_passes_the_gate(proj, capsys):
    write(proj.main, "specs/009-draft/notes.txt", "x\n")
    git(proj.main, "add", "specs")
    git(proj.main, "commit", "-m", "draft folder")
    assert run(proj.main, proj.mp, "refresh") == 0
    assert "no plan: 009-draft (no spec.md)" in proj.page_text()
    code, lines = proj.gate(capsys)
    assert code == 0 and not any(line.startswith(("every-spec", "row-points")) for line in lines), lines


def test_progress_check_uses_origin_when_no_local_main(proj, tmp_path, capsys):
    clone = tmp_path / "clone"
    git(tmp_path, "clone", str(proj.main), str(clone))
    git(clone, "checkout", "-b", "work")
    git(clone, "branch", "-D", "main")
    assert git(clone, "branch", "--list", "main") == ""
    capsys.readouterr()
    code = run(clone, proj.mp, "check")
    out = capsys.readouterr()
    assert (code, out.out) == (0, ""), out.err
    assert out.err.count("NOTE integration_branch main resolved to origin/main") == 1
    assert "does not resolve" not in out.err


def test_gate_objective_naming_a_plan_covered_by_a_group_is_not_a_ghost(proj, capsys):
    ghost = f"| Old one | | [old]({PLANS}/pay-old.md) | ⬜ |"
    proj.edit(lambda t: add_objective(t, ghost))
    only(*proj.gate(capsys), "objective-has-plans")
    proj.edit(lambda t: t.replace(ghost + "\n", ""))
    proj.edit(lambda t: add_group(t, f"{PLANS}/pay-*.md", "Pay plans"))
    assert run(proj.main, proj.mp, "refresh") == 0
    proj.edit(lambda t: add_objective(t, ghost))
    assert proj.gate(capsys) == (0, [])


def test_gate_objective_naming_a_plan_file_that_exists_passes(proj, capsys):
    proj.edit(lambda t: add_objective(t, f"| Docs site | | [site]({PLANS}/docs-site.md) | ⬜ |"))
    assert proj.gate(capsys) == (0, [])


# ---------------------------------------------------------------- in-flight-branch-claimed

CLAIMS = [
    ("pay", "see pay for details", True),
    ("pay", "payment", False),
    ("pay", "prepay", False),
    ("pay", "pay-flow", False),
    ("pay", "repay.", False),
    ("pay", "`pay`", True),
    ("pay", "(pay)", True),
    ("pay", "\"pay\", then more", True),
    ("pay", "'pay';", True),
    ("pay", "pay: waits", True),
    ("pay", "PAY", False),
    ("pay_flow", "pay_flow", True),
    ("pay_flow", "pay", False),
    ("pay", "pay_flow", False),
    ("pay_flow", "pay flow", False),
    ("feature/pay", "feature/pay", True),
    ("feature/pay", "`feature/pay`.", True),
    ("feature/pay", "feature", False),
    ("feature/pay", "pay", False),
    ("feature/pay", "feature/payment", False),
    ("feature/pay", "xfeature/pay", False),
    ("pay", "feature/pay", False),
    ("pay", "", False),
    ("pay", "***pay***", False),
    ("pay", "pay/", False),
    ("pay", "/pay", False),
    ("pay", "-pay-", False),
    ("feature/pay", "feature/pay/", False),
    ("030-scoped-context-hook-trim", "030-scoped-context-hook-trim: 2 unlanded commits", True),
    ("pay", "payment | later | pay", True),
    ("pay", "payment | repay", False),
]


@pytest.mark.parametrize("branch,text,claimed", CLAIMS)
def test_gate_branch_named_means_a_whole_token(branch, text, claimed):
    assert progress_check.names_branch(branch, text) is claimed


@pytest.mark.parametrize("note,claimed", [
    ("payment", False), ("prepay", False), ("pay-flow", False), ("feature/pay", False), ("pay_", False),
    ("see `pay`.", True), ("pay", True), ("(pay)", True), ("waits on pay, then ships", True),
])
def test_gate_branch_claim_through_a_note(proj, capsys, note, claimed):
    proj.unmerged_branch("pay")
    proj.edit(lambda t: set_note(t, proj.site, note))
    code, lines = proj.gate(capsys)
    if claimed:
        assert (code, lines) == (0, [])
    else:
        only(code, lines, "in-flight-branch-claimed")
        assert "pay" in lines[0]


def add_row(text, heading, row):
    """Insert `row` as the first data row of the first table under `## heading`."""
    start = text.index(f"## {heading}\n")
    sep = text.index("|---", start)
    end = text.index("\n", sep) + 1
    return text[:end] + row + "\n" + text[end:]


@pytest.mark.parametrize("heading,row", [
    ("Waiting on you", "| delete pay, then close | 0.7.0 | nothing |"),
    ("Waiting on you", "| a question | pay | nothing |"),
    ("Waiting on you", "| a question | 0.7.0 | blocked by `pay`. |"),
    ("Deferred", "| 2026-11-22 | park the idea (see pay) | review cost | operator |"),
    ("Carry-over", "| an open task | pay: later | not needed yet | later |"),
])
def test_gate_branch_claim_through_a_row_of_any_section(proj, capsys, heading, row):
    proj.unmerged_branch("pay")
    only(*proj.gate(capsys), "in-flight-branch-claimed")
    proj.edit(lambda t: add_row(t, heading, row))
    assert proj.gate(capsys) == (0, [])


def test_gate_branch_named_only_in_a_generated_delivers_cell_is_not_claimed(proj, capsys):
    proj.unmerged_branch("pay")
    plans = pp.parse(proj.page_text()).zones["plans"]
    assert any(progress_check.names_branch("pay", cells[1]) for _i, cells in pp._data_rows(plans))  # the fixture's Delivers says "Customers pay by card."
    only(*proj.gate(capsys), "in-flight-branch-claimed")


def test_gate_branch_claim_through_a_hand_cell_of_an_objective(proj, capsys):
    proj.unmerged_branch("pay")
    proj.edit(lambda t: add_objective(t, "| Ship pay | | unplanned since 2026-11-20 | ⬜ |"))
    assert proj.gate(capsys) == (0, [])


def test_row_texts_read_hand_cells_only():
    text = ("## Objectives\n\n| Requirement | Plans | Done |\n|---|---|---|\n| req-hand | plan-hand | done-cell |\n\n"
            "## Missing\n\n| Spec |\n|---|\n| missing-cell |\n\n"
            "## Plans\n\n| Plan | Delivers | Status | Tasks | Note |\n|---|---|---|---|---|\n| plan-cell | delivers-cell | s | t | note-cell |\n\n"
            "## Resume point\n\n| Plan |\n|---|\n| resume-cell |\n\n"
            "## Waiting on you\n\n| Q |\n|---|\n| waiting-cell |\n\n"
            "## Carry-over\n\n| T |\n|---|\n| carry-cell |\n\n"
            "## Deferred\n\n| D |\n|---|\n| deferred-cell |\n\n"
            "## Parking lot\n\n| P |\n|---|\n| parking-cell |\n")
    got = " ".join(progress_check._row_texts(text)).split()
    assert {t for t in got if t.endswith("-cell") or t.endswith("-hand")} == {
        "req-hand", "plan-hand", "waiting-cell", "carry-cell", "deferred-cell", "parking-cell"}


def test_gate_branch_claim_through_a_row_after_a_closed_fence(proj, capsys):
    proj.unmerged_branch("pay")
    proj.edit(lambda t: t.replace("## Deferred\n", "## Deferred\n\n````\n```\n````\n\n~~~\nx\n~~~\n\n| a | b |\n|---|---|\n| a thing | pay |\n", 1))
    assert proj.gate(capsys) == (0, [])


def test_gate_branch_claim_through_a_hand_section_table(proj, capsys):
    proj.unmerged_branch("pay")
    proj.edit(lambda t: t.rstrip("\n") + "\n\n## Parking lot\n\n| Item | Branch |\n|---|---|\n| a thing | pay |\n")
    assert proj.gate(capsys) == (0, [])


@pytest.mark.parametrize("row", [
    "| delete payment? | 0.7.0 | nothing |",
    "| a question | prepay | pay-flow |",
])
def test_gate_branch_in_a_row_only_as_part_of_a_longer_token_is_not_claimed(proj, capsys, row):
    proj.unmerged_branch("pay")
    proj.edit(lambda t: add_row(t, "Waiting on you", row))
    only(*proj.gate(capsys), "in-flight-branch-claimed")


@pytest.mark.parametrize("edit", [
    lambda t: t.replace("## Deferred\n", "## Deferred\n\nthe branch pay is parked here.\n", 1),
    lambda t: t.replace("## Waiting on you\n", "## Waiting on you\n\n### pay\n", 1),
    lambda t: t.replace("## Deferred\n", "## Deferred\n\n- pay\n", 1),
    lambda t: t.replace("## Deferred\n", "## Deferred\n\n```\n| a thing | pay |\n```\n", 1),
    lambda t: t.replace("## Deferred\n", "## Deferred\n\n````\n```\n| a thing | pay |\n````\n", 1),
    lambda t: t.replace("## Deferred\n", "## Deferred\n\n~~~\n```\n| a thing | pay |\n~~~\n", 1),
    lambda t: t.replace("## Deferred\n", "## Deferred\n\n```\n| a thing | pay |\n", 1),
], ids=["prose", "heading", "bullet", "fenced-row", "nested-fence", "tilde-vs-backtick", "unclosed-fence"])
def test_gate_branch_named_outside_a_row_and_the_resume_zone_is_not_claimed(proj, capsys, edit):
    proj.unmerged_branch("pay")
    proj.edit(edit)
    only(*proj.gate(capsys), "in-flight-branch-claimed")


def test_gate_branch_claim_through_a_dropped_note(proj, capsys):
    proj.unmerged_branch("pay")
    (proj.main / proj.site).unlink()
    assert run(proj.main, proj.mp, "refresh") == 0
    assert "Dropped notes:" in proj.page_text()
    proj.edit(lambda t: t.replace("internal tooling, no objective", "closed with branch pay"))
    assert proj.gate(capsys) == (0, [])


def test_gate_branch_claim_through_the_resume_zone(proj, capsys):
    # mail-receipts is unmerged and named only in the resume zone
    assert "mail-receipts" in pp.parse(proj.page_text()).zones["resume"]
    assert "mail-receipts" not in "".join(pp.parse(proj.page_text()).notes.values())
    assert proj.gate(capsys) == (0, [])
    proj.edit(lambda t: zone_edit(t, "resume", lambda body: body.replace("mail-receipts", "mail")))
    only(*proj.gate(capsys), "in-flight-branch-claimed")


def test_gate_branch_claim_through_ignore_branches(proj, capsys):
    proj.unmerged_branch("hotfix-1")
    only(*proj.gate(capsys), "in-flight-branch-claimed")
    write(proj.main, ".supespec/orchkit.toml", '[progress]\nignore_branches = ["hotfix-*"]\n')
    assert proj.gate(capsys) == (0, [])
    write(proj.main, ".supespec/orchkit.toml", '[progress]\nignore_branches = ["hotfix"]\n')
    only(*proj.gate(capsys), "in-flight-branch-claimed")


def test_gate_branch_is_unmerged_against_the_branch_of_record_not_head(proj, capsys):
    text = zone_edit(proj.page_text(proj.feat), "resume", lambda body: body.replace("mail-receipts", "mail"))
    proj.write_page(text, proj.feat)
    only(*proj.gate(capsys, root=proj.feat), "in-flight-branch-claimed")  # the branch checked out is still unmerged into main


def _agent_worktree(proj, name, lock=None):
    proj.unmerged_branch(name)
    wt = proj.main.parent / f"wt-{name}"
    git(proj.main, "worktree", "add", str(wt), name)
    if lock is not None:
        git(proj.main, "worktree", "lock", *(["--reason", lock] if lock else []), str(wt))


@pytest.mark.parametrize("reason", ["", "live session 42"])
def test_gate_locked_agent_worktree_is_skipped_with_a_note(proj, reason):
    _agent_worktree(proj, "worktree-agent-x", lock=reason)
    notes = []
    res = progress_check.run(proj.main, proj.cfg(), proj.page_text(), False, frozenset(), notes)
    assert not [p for p in res if "worktree-agent-x" in p.message]
    assert any(n.startswith("skipped: locked by a live session") and "worktree-agent-x" in n for n in notes)


def test_gate_unlocked_agent_worktree_is_a_finding(proj):
    _agent_worktree(proj, "worktree-agent-x")
    notes = []
    res = progress_check.run(proj.main, proj.cfg(), proj.page_text(), False, frozenset(), notes)
    assert [p for p in res if "worktree-agent-x" in p.message]
    assert not any("locked by a live session" in n for n in notes)


def test_gate_locked_non_agent_branch_is_still_a_finding(proj):
    _agent_worktree(proj, "hotfix-2", lock="busy")
    res = progress_check.run(proj.main, proj.cfg(), proj.page_text(), False, frozenset(), [])
    assert [p for p in res if "hotfix-2" in p.message]


def test_gate_merged_branch_needs_no_claim(proj, capsys):
    git(proj.main, "branch", "already-merged")
    assert proj.gate(capsys) == (0, [])


# ---------------------------------------------------------------- unfinished-plan-has-state

def test_gate_blocked_plan_without_state_fails(proj, capsys):
    proj.edit(lambda t: set_cell(t, proj.mail, 2, "⛔"))
    assert proj.gate(capsys) == (0, [])
    m_unfinished(proj)
    only(*proj.gate(capsys), "unfinished-plan-has-state")


def test_gate_unfinished_plan_with_a_state_in_another_worktree_passes(proj, capsys):
    assert proj.gate(capsys) == (0, [])
    assert proj.gate(capsys, root=proj.feat) == (0, [])


def test_gate_unfinished_plan_whose_branch_has_no_worktree_passes(proj, capsys):
    m_unfinished(proj)
    git(proj.main, "worktree", "remove", "--force", str(proj.feat))
    assert proj.gate(capsys) == (0, [])  # the branch has no worktree on this machine: nothing to judge


def test_gate_unfinished_plan_of_another_slug_is_not_judged(proj, capsys):
    proj.edit(lambda t: set_cell(t, proj.site, 2, "🔶"))
    assert proj.gate(capsys) == (0, [])


def test_gate_unfinished_plan_with_a_dated_branch_name(proj, capsys):
    m_unfinished(proj)
    git(proj.main, "worktree", "remove", "--force", str(proj.feat))
    git(proj.main, "worktree", "add", "-b", "feature/2026-11-01-001-mail-receipts", str(proj.feat), "main")
    only(*proj.gate(capsys), "unfinished-plan-has-state")


def test_gate_unfinished_plan_is_matched_to_its_branch_without_regard_to_case(proj, tmp_path):
    write(proj.main, f"{PLANS}/Billing-Export.md", plan_text("Billing Export", "Export bills.", 2))
    assert run(proj.main, proj.mp, "refresh") == 0
    proj.edit(lambda t: set_note(t, f"{PLANS}/Billing-Export.md", "claimed"))
    assert run(proj.main, proj.mp, "refresh") == 0
    proj.edit(lambda t: set_cell(t, f"{PLANS}/Billing-Export.md", 2, "🔶"))
    assert proj.result() == []  # no worktree for it yet
    git(proj.main, "worktree", "add", "-b", "billing-export", str(tmp_path / "billing"), "main")
    assert {p.rule for p in proj.result()} == {"unfinished-plan-has-state"}


def test_gate_unfinished_plan_with_two_worktrees_of_its_slug_is_one_problem(proj, tmp_path):
    (proj.feat / ".superpowers/sdd/run-1/STATE.md").unlink()
    git(proj.main, "worktree", "add", "-b", "feature/mail-receipts", str(tmp_path / "second"), "main")
    got = [p for p in proj.result() if p.rule == "unfinished-plan-has-state"]
    assert len(got) == 1


def test_gate_a_detached_worktree_is_no_problem(proj, tmp_path):
    git(proj.main, "worktree", "add", "--detach", str(tmp_path / "loose"), "main")
    assert proj.result() == []
    proj.edit(lambda t: set_cell(t, proj.site, 2, "🔶"))
    assert {p.rule for p in proj.result()} == set()


def test_gate_unfinished_plan_state_invalid_counts_as_missing(proj, capsys):
    (proj.feat / ".superpowers/sdd/run-1/STATE.md").write_text("no header here\n")
    only(*proj.gate(capsys), "unfinished-plan-has-state")


# ---------------------------------------------------------------- staleness

def test_gate_staleness_header_branch_of_record(proj, capsys):
    proj.edit(lambda t: t.replace("- Branch of record: main", "- Branch of record: trunk"))
    only(*proj.gate(capsys), "generated-zone-current")


def test_gate_staleness_a_delivers_summary_edited(proj, capsys):
    proj.edit(lambda t: t.replace("Customers pay by card.", "Customers pay by cash."))
    only(*proj.gate(capsys), "generated-zone-current")


def test_gate_a_row_removed_from_the_plans_zone_is_an_uncovered_plan(proj, capsys):
    proj.edit(lambda t: zone_edit(t, "plans", lambda body: "".join(
        ln + "\n" for ln in body.split("\n")[:-1] if f"({proj.site})" not in ln) + "\n"))
    only(*proj.gate(capsys), "every-plan-file-covered")


def test_gate_staleness_conflict_marker_inside_the_objectives_zone(proj, capsys):
    proj.edit(lambda t: zone_edit(t, "objective-marks", lambda body: "<<<<<<< ours\n" + body.rstrip("\n") + "\n=======\n>>>>>>> theirs\n\n"))
    only(*proj.gate(capsys), "generated-zone-current")


def test_gate_staleness_is_not_raised_by_a_merge_landing(proj, capsys):
    proj.work()
    git(proj.main, "merge", "--no-ff", "mail-receipts", "-m", "Merge branch 'mail-receipts'")
    code, lines = proj.gate(capsys)
    assert (code, named(lines)) == (0, set())


def test_gate_staleness_is_not_raised_by_a_state_change(proj, capsys):
    state = proj.feat / ".superpowers/sdd/run-1/STATE.md"
    state.write_text(state.read_text().replace("Done: 8/12", "Done: 11/12"))
    assert proj.gate(capsys) == (0, [])


def test_gate_staleness_is_judged_after_a_structural_failure_is_cleared(proj, capsys):
    m_plan_covered(proj)
    m_generated_zone(proj)
    only(*proj.gate(capsys), "every-plan-file-covered")  # one rule named, not two
    (proj.main / PLANS / "extra.md").unlink()
    only(*proj.gate(capsys), "generated-zone-current")


@pytest.mark.parametrize("structural", ["row-shape", "every-plan-file-covered", "every-spec-directory-covered",
                                        "row-points-to-real-file"])
def test_gate_staleness_is_suppressed_by_each_structural_rule(proj, structural):
    MUTATIONS["generated-zone-current"](proj)
    assert {p.rule for p in proj.result()} == {"generated-zone-current"}
    MUTATIONS[structural](proj)
    got = {p.rule for p in proj.result()}
    assert got == {structural}, got
    assert {p.rule for p in proj.result(disabled={structural})} == set()  # a disabled rule still suppresses


def test_gate_staleness_runs_when_a_claim_rule_fires(proj):
    MUTATIONS["generated-zone-current"](proj)
    MUTATIONS["in-flight-branch-claimed"](proj)
    assert {p.rule for p in proj.result()} == {"generated-zone-current", "in-flight-branch-claimed"}


def test_gate_crlf_page_is_current(proj, capsys):
    proj.write_page(proj.page_text().replace("\n", "\r\n"))
    assert proj.gate(capsys) == (0, [])


# ---------------------------------------------------------------- fresh clone, writes, api

def test_gate_page_from_local_state_passes_on_fresh_clone(proj, capsys, tmp_path):
    clone = tmp_path / "clone"
    git(tmp_path, "clone", str(proj.main), str(clone))
    assert not (clone / ".superpowers").exists()
    assert "mail-receipts" in (clone / PAGE).read_text()
    assert proj.gate(capsys, root=clone) == (0, [])


def snapshot(base):
    out = {}
    for path in sorted(Path(base).rglob("*")):
        if path.is_file():
            st = path.stat()
            out[str(path)] = (st.st_mtime_ns, path.read_bytes())
    return out


def test_check_never_writes(proj, capsys, tmp_path):
    proj.unmerged_branch("stray")
    proj.edit(lambda t: t.replace("- Branch of record: main", "- Branch of record: trunk"))
    before = snapshot(tmp_path)
    assert proj.gate(capsys)[0] == 1
    assert proj.gate(capsys, "--strict")[0] == 1
    assert proj.gate(capsys, root=proj.feat)[0] == 1
    assert snapshot(tmp_path) == before


def test_check_never_writes_on_a_missing_page(proj, capsys, tmp_path):
    (proj.main / PAGE).unlink()
    before = snapshot(tmp_path)
    assert proj.gate(capsys)[0] == 2
    assert snapshot(tmp_path) == before and not (proj.main / PAGE).exists()


def test_run_text_none_is_a_missing_page(proj):
    problems = progress_check.run(proj.main, proj.cfg(), None, False)
    assert [(p.rule, p.message) for p in problems] == [("ledger-readable", "no page")]
    assert progress_check.run(proj.main, proj.cfg(), None, False, frozenset({"ledger-readable"})) == []
    assert progress_check.broken_input(proj.main, None) == "no page"
    assert progress_check.broken_input(proj.main, "x") is None


def test_rules_are_exactly_the_fourteen_named():
    assert progress_check.RULES == (
        "ledger-readable", "required-sections-present", "generated-zone-current", "every-plan-file-covered",
        "every-spec-directory-covered", "row-points-to-real-file", "merged-row-is-true", "merged-row-tasks-resolved",
        "objective-has-plans", "in-flight-branch-claimed", "unfinished-plan-has-state", "row-shape",
        "deferrals-have-carry-rows", "one-progress-page")


def test_gate_second_page_skips_templates_archived_ledgers_and_untracked_files(proj, capsys):
    exempt = ("kit/templates/progress.md", "docs/research/x/ledgers/run-1/progress.md")
    for path in exempt:
        write(proj.main, path, "# Progress\n")
        git(proj.main, "add", path)
    write(proj.main, "scratch/progress.md", "# Progress\n")  # untracked
    assert proj.result() == []


def test_problem_lines_have_the_rule_name_first(proj, capsys):
    m_branch(proj)
    _code, lines = proj.gate(capsys)
    assert all(RULE_LINE.match(line) for line in lines)


def test_gate_output_never_holds_an_agent_id(proj, capsys):
    m_row_shape(proj)
    _code, lines = proj.gate(capsys)
    assert not re.search(r"agent-[0-9a-f]{6,}", "\n".join(lines))


def test_gate_open_plan_stem_ending_sdd_plan_is_matched_to_a_branch_of_the_same_name(proj, tmp_path):
    # Kills: `_branch_of_plan` comparing only the stripped plan slug (branch `gizmo-sdd-plan` is not `gizmo`).
    plan = f"{PLANS}/gizmo-sdd-plan.md"
    write(proj.main, plan, plan_text("Gizmo", "Ship the gizmo.", 2))
    assert run(proj.main, proj.mp, "refresh") == 0
    proj.edit(lambda t: set_note(t, plan, "claimed"))
    assert run(proj.main, proj.mp, "refresh") == 0
    proj.edit(lambda t: set_cell(t, plan, 2, "🔶"))
    assert proj.result() == []  # no worktree for it yet
    git(proj.main, "worktree", "add", "-b", "gizmo-sdd-plan", str(tmp_path / "gizmo"), "main")
    assert {p.rule for p in proj.result()} == {"unfinished-plan-has-state"}
    git(proj.main, "worktree", "remove", "--force", str(tmp_path / "gizmo"))
    git(proj.main, "worktree", "add", "-b", "gizmo", str(tmp_path / "gizmo2"), "main")
    assert {p.rule for p in proj.result()} == {"unfinished-plan-has-state"}  # the stripped slug matches too


@pytest.mark.parametrize("branch,stem,matches", [
    ("gizmo", "gizmo-sdd-plan", True),
    ("gizmo-sdd-plan", "gizmo-sdd-plan", True),
    ("007-gizmo-sdd-plan", "2026-11-23-gizmo-sdd-plan", True),
    ("1-2-gizmo-sdd-plan", "2-gizmo-sdd-plan", True),  # only the slug that keeps `-sdd-plan` sees this pair; the date and number fallback does not
    ("gizmo-sdd", "gizmo-sdd-plan", False),
    ("plan", "gizmo-sdd-plan", False),
])
def test_branch_of_plan_matches_a_stem_ending_sdd_plan(branch, stem, matches):
    # Kills: `_branch_of_plan` comparing only `plan_slug(stem)` (the `-sdd-plan` strip) to the branch slug.
    assert progress_check._branch_of_plan(branch, stem) is matches


# ---------------------------------------------------------------- deferrals-have-carry-rows (C3, Task 8)

def test_gate_a_deferral_with_no_carry_over_row_fails_and_passes_once_the_row_exists(proj, capsys):
    # Kills: the rule not reading the rulings file, or not matching a row of the same plan and finding.
    write(proj.main, RULINGS_FILE, RULINGS_BODY)
    code, lines = proj.gate(capsys)
    only(code, lines, "deferrals-have-carry-rows")
    assert any("F1" in ln and "mail-receipts" in ln for ln in lines)
    proj.edit(lambda t: add_carry(t, "F1: stale key: minor", "mail-receipts"))
    assert proj.gate(capsys) == (0, [])


def test_gate_a_carry_row_of_another_plan_or_finding_does_not_cover_the_deferral(proj, capsys):
    # Kills: keying on the plan alone or the finding alone.
    write(proj.main, RULINGS_FILE, RULINGS_BODY)
    proj.edit(lambda t: add_carry(t, "F1: stale key: minor", "pay-flow"))
    only(*proj.gate(capsys), "deferrals-have-carry-rows")
    proj.edit(lambda t: add_carry(t.replace("| F1: stale key: minor | pay-flow |", "| x | y |"), "F2: other", "mail-receipts"))
    only(*proj.gate(capsys), "deferrals-have-carry-rows")


def test_gate_a_plan_with_no_rulings_file_passes_and_a_ruling_alone_never_fails(proj, capsys):
    # Kills: failing on a plan that has no rulings file, or on a ruling that is not a deferral.
    assert proj.gate(capsys) == (0, [])
    write(proj.main, RULINGS_FILE, "# Rulings\n\n- Ruling: keep it\n\n# Deferred findings\n\nNone.\n")
    assert proj.gate(capsys) == (0, [])


def test_gate_reads_the_committed_rulings_file_never_the_ledger(proj, capsys):
    # Kills: a read of the ledger (git-ignored, cleaned up after the finish).
    write(proj.feat, ".superpowers/sdd/run-1/ledger.md", "T3: deferred F9: only in the ledger: x\n")
    write(proj.main, ".superpowers/sdd/run-1/ledger.md", "T3: deferred F9: only in the ledger: x\n")
    assert proj.gate(capsys) == (0, [])


def test_gate_the_rulings_file_beside_a_plan_in_a_non_default_layout(tmp_path, monkeypatch, capsys):
    # Kills: a hard-coded plans directory in the rulings lookup (a Go project, plans in work/plans).
    repo = tmp_path / "gop"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    commit(repo, "main.go", "package main\n")
    write(repo, "work/plans/gateway.md", plan_text("Gateway", "Ship the gateway.", 2))
    write(repo, ".supespec/orchkit.toml", '[progress]\nplans = ["work/plans/*.md"]\n')
    git(repo, "add", "work", ".supespec")
    git(repo, "commit", "-m", "plan")
    assert run(repo, monkeypatch, "adopt") == 0
    capsys.readouterr()
    assert run(repo, monkeypatch, "check") == 0
    write(repo, "work/plans/reviews/gateway-rulings.md", "- T2: deferred G1: no dial timeout: later\n")
    capsys.readouterr()
    assert run(repo, monkeypatch, "check") == 1
    assert "deferrals-have-carry-rows: " in capsys.readouterr().out
