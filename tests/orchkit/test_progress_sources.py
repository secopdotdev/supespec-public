"""Source readers for the progress page: plans, specs, git and STATE.md. Git tests use real repos under tmp_path."""
import os
import subprocess
from pathlib import Path

import pytest

from orchkit import config, progress_sources as src

PLAN_DIR = "docs/superpowers/plans"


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


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    git(root, "init", "-b", "main")
    commit(root, "README.md")
    return root


def state_text(plan, updated, done="8/12; last T8 a1b2c3d", status="building"):
    return (
        f"# STATE {plan}\nUpdated: {updated}\nStatus: {status}\nDone: {done}\nNext: T9\nBlockers: none\n"
        "Ledger: .superpowers/sdd/run-1/ledger.md\nHandoff: none\nQuestions: none\n"
    )


def test_plans_name_summary_spec_and_heading_total(tmp_path):
    write(tmp_path, f"{PLAN_DIR}/card-pay.md",
          "# Card Payment Implementation Plan\n\n**Goal:** Customers pay by card.\n"
          "**Spec:** specs/003-pay/spec.md\n\n### Task 1: a\n### Task 2: b\n### Task 3: c\n")
    write(tmp_path, "specs/003-pay/spec.md", "s\n")  # a `**Spec:**` hit counts only when the folder is a listed spec
    [plan] = src.plans(tmp_path, config.defaults())
    assert plan.path == f"{PLAN_DIR}/card-pay.md"
    assert plan.name == "Card Payment"
    assert plan.summary == "Customers pay by card."
    assert plan.spec_dir == "specs/003-pay"
    assert plan.heading_total == 3


def test_plans_exclude_review_files(tmp_path):
    write(tmp_path, f"{PLAN_DIR}/x.md", "# X Implementation Plan\n")
    write(tmp_path, f"{PLAN_DIR}/x-review.md", "# X Review\n")
    assert [p.path for p in src.plans(tmp_path, config.defaults())] == [f"{PLAN_DIR}/x.md"]


def test_plan_without_goal_has_no_summary(tmp_path):
    write(tmp_path, f"{PLAN_DIR}/pay-flow.md", "no heading here\n### Task 1: a\n")
    [plan] = src.plans(tmp_path, config.defaults())
    assert plan.summary is None
    assert plan.name == "pay flow"
    assert plan.heading_total == 1


def test_plan_spec_dir_from_slug_and_specs_listing(tmp_path):
    write(tmp_path, f"{PLAN_DIR}/2026-01-01-pay-flow.md", "# Pay Flow Implementation Plan\n")
    write(tmp_path, "specs/003-pay-flow/spec.md", "s\n")
    write(tmp_path, "specs/004-other/spec.md", "s\n")
    cfg = config.defaults()
    assert src.specs(tmp_path, cfg) == ["specs/003-pay-flow", "specs/004-other"]
    [plan] = src.plans(tmp_path, cfg)
    assert plan.spec_dir == "specs/003-pay-flow"


def test_states_found_in_other_worktree(repo, tmp_path):
    wt = tmp_path / "wt-pay"
    git(repo, "worktree", "add", "-b", "pay-wt", str(wt))
    write(wt, ".superpowers/sdd/run-1/STATE.md", state_text(f"{PLAN_DIR}/pay-flow.md", "2026-11-21T10:00:00Z"))
    found = src.states(repo, config.defaults())
    st = found[f"{PLAN_DIR}/pay-flow.md"]
    assert (st.done, st.total, st.last) == (8, 12, "T8 a1b2c3d")
    assert st.branch == "pay-wt"
    assert st.worktree == wt.resolve()
    assert st.status == "building"
    assert st.next == "T9"
    assert st.blockers is None


def test_states_two_worktrees_newest_wins(repo, tmp_path):
    plan = f"{PLAN_DIR}/pay-flow.md"
    for name, updated, done in (("a", "2026-11-21T10:00:00Z", "3/12; last T3 aaaaaaa"),
                                ("b", "2026-11-21T12:30:00Z", "9/12; last T9 bbbbbbb")):
        wt = tmp_path / f"wt-{name}"
        git(repo, "worktree", "add", "-b", f"br-{name}", str(wt))
        write(wt, ".superpowers/sdd/run-1/STATE.md", state_text(plan, updated, done))
    st = src.states(repo, config.defaults())[plan]
    assert st.updated == "2026-11-21T12:30:00Z"
    assert st.done == 9
    assert st.branch == "br-b"
    assert st.count == 2  # the resume row renders this as "2 states"


def test_states_claude_worktrees_layout_counts_once(repo):
    wt = repo / ".claude" / "worktrees" / "wt"
    git(repo, "worktree", "add", "-b", "wt-branch", str(wt))
    write(wt, ".superpowers/sdd/run-1/STATE.md", state_text(f"{PLAN_DIR}/pay-flow.md", "2026-11-21T10:00:00Z"))
    st = src.states(repo, config.defaults())[f"{PLAN_DIR}/pay-flow.md"]
    assert st.count == 1
    assert st.branch == "wt-branch"
    # Run from inside the worktree: the same file, still once.
    assert src.states(wt, config.defaults())[f"{PLAN_DIR}/pay-flow.md"].count == 1


def test_states_skips_malformed_and_keeps_bare_names(repo):
    write(repo, ".superpowers/sdd/bad/STATE.md", "\xff garbage with no header\nDone: x/y\n")
    write(repo, ".superpowers/sdd/empty/STATE.md", "")
    write(repo, ".superpowers/sdd/ok/STATE.md",
          "# STATE pay-flow\nUpdated: not a date\nStatus: waiting\nDone: 0/0; last none\nBlockers: db down\n- second\n")
    found = src.states(repo, config.defaults())
    assert list(found) == ["pay-flow"]
    st = found["pay-flow"]
    assert (st.done, st.total) == (0, 0)
    assert st.blockers == "db down; second"
    assert st.branch == "main"


def test_states_absolute_plan_path_is_made_repo_relative(repo):
    write(repo, ".superpowers/sdd/ok/STATE.md", state_text(f"{repo}/{PLAN_DIR}/pay-flow.md", "2026-11-21T10:00:00Z"))
    assert list(src.states(repo, config.defaults())) == [f"{PLAN_DIR}/pay-flow.md"]


def test_reachable_true_false_none(repo):
    merged = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-b", "feature")
    tip = commit(repo, "f.txt")
    git(repo, "checkout", "main")
    assert src.reachable(repo, merged, "main") is True
    assert src.reachable(repo, tip, "main") is False
    assert src.reachable(repo, "deadbeef", "main") is None


def test_unmerged_branches_lists_live_branch_only(repo):
    git(repo, "branch", "already-merged")
    git(repo, "checkout", "-b", "live")
    commit(repo, "f.txt")
    git(repo, "checkout", "main")
    assert src.unmerged_branches(repo, "main") == ["live"]


def test_merged_by_subject_finds_merge(repo):
    git(repo, "checkout", "-b", "pay-flow")
    commit(repo, "f.txt")
    git(repo, "checkout", "main")
    commit(repo, "g.txt")
    git(repo, "merge", "--no-ff", "pay-flow", "-m", "Merge branch 'pay-flow'")
    merge = git(repo, "rev-parse", "HEAD")
    plan = src.PlanInfo(f"{PLAN_DIR}/pay-flow.md", "Pay Flow", None, None, None)
    other = src.PlanInfo(f"{PLAN_DIR}/refunds.md", "Refunds", None, None, None)
    assert src.merged_by_subject(repo, plan, "main") == merge
    assert src.merged_by_subject(repo, other, "main") is None


def test_current_branch_and_detached(repo):
    assert src.current_branch(repo) == "main"
    assert src.head(repo) == git(repo, "rev-parse", "--short=7", "HEAD")
    git(repo, "checkout", "--detach")
    assert src.current_branch(repo) is None


def test_git_helpers_outside_a_repo_return_none(tmp_path):
    assert src.current_branch(tmp_path) is None
    assert src.head(tmp_path) is None
    assert src.unmerged_branches(tmp_path, "main") == []
    assert src.states(tmp_path, config.defaults()) == {}


# ---- fix round 1: guarded predicates, whole-slug matching, BOM --------------------------------------------------


def merge_branch(repo, branch, subject, base="main"):
    """Commit once on a new branch from `base`, then merge it back with --no-ff and `subject`."""
    git(repo, "checkout", "-b", branch, base)
    commit(repo, f"{branch}.txt")
    git(repo, "checkout", base)
    git(repo, "merge", "--no-ff", branch, "-m", subject)
    return git(repo, "rev-parse", "HEAD")


def plan_info(stem):
    return src.PlanInfo(f"{PLAN_DIR}/{stem}.md", stem, None, None, None)


def test_merged_by_subject_ignores_plain_and_squash_commits(repo):
    commit(repo, "a.txt", msg="pay-flow: add the card form")
    commit(repo, "b.txt", msg="Squash pay-flow into main (#12)")
    commit(repo, "c.txt", msg="Merge branch 'pay-flow'")  # merge-shaped subject on a one-parent commit
    assert src.merged_by_subject(repo, plan_info("pay-flow"), "main") is None


def test_merged_by_subject_follows_first_parent_only(repo):
    git(repo, "checkout", "-b", "inner")
    commit(repo, "i.txt")
    git(repo, "checkout", "-b", "outer", "main")
    commit(repo, "o.txt")
    git(repo, "merge", "--no-ff", "inner", "-m", "Merge branch 'refunds'")
    git(repo, "checkout", "main")
    git(repo, "merge", "--no-ff", "outer", "-m", "Merge branch 'outer'")
    # The refunds merge sits on the side branch, not on main's first-parent line.
    assert src.merged_by_subject(repo, plan_info("refunds"), "main") is None
    assert src.merged_by_subject(repo, plan_info("outer"), "main") == git(repo, "rev-parse", "HEAD")


def test_merged_by_subject_ignores_case(repo):
    merge = merge_branch(repo, "pay-flow", "Merge branch 'PAY-FLOW' into main")
    assert src.merged_by_subject(repo, plan_info("pay-flow"), "main") == merge


def test_merged_by_subject_strips_date_prefix_from_stem(repo):
    merge = merge_branch(repo, "pay-flow", "Merge branch 'pay-flow'")
    assert src.merged_by_subject(repo, plan_info("2026-11-21-pay-flow"), "main") == merge


def test_merged_by_subject_matches_whole_slug_only(repo):
    merge_branch(repo, "pay-flow-v2", "Merge branch 'pay-flow-v2'")
    merge_branch(repo, "payment", "Merge branch 'payment'")
    assert src.merged_by_subject(repo, plan_info("pay"), "main") is None
    assert src.merged_by_subject(repo, plan_info("pay-flow"), "main") is None
    assert src.merged_by_subject(repo, plan_info("supespec-0.9.0"), "main") is None


def test_merged_by_subject_accepts_numbered_branch_and_remote_style_subjects(repo):
    numbered = merge_branch(repo, "031-pay-flow", "Merge branch '031-pay-flow'")
    assert src.merged_by_subject(repo, plan_info("2026-11-21-pay-flow"), "main") == numbered
    dotted = merge_branch(repo, "release", "Merge pull request #4 from team/supespec-0.9.0")
    assert src.merged_by_subject(repo, plan_info("2026-11-20-supespec-0.9.0"), "main") == dotted
    assert src.merged_by_subject(repo, plan_info("supespec-0.9"), "main") is None


def test_merged_by_subject_normalizes_dots_underscores_and_numbers(repo):
    port = merge_branch(repo, "014-orchkit-port", "Merge pull request #14 from secopdotdev/014-orchkit-port")
    six = merge_branch(repo, "015-supespec-0.6.0", "Merge pull request #15 from secopdotdev/015-supespec-0.6.0")
    savings = merge_branch(repo, "025-supespec-0.8.0-savings", "Merge pull request #25 from secopdotdev/025-supespec-0.8.0-savings")
    merge_branch(repo, "029-supespec-0.9.0", "Merge pull request #30 from secopdotdev/029-supespec-0.9.0")
    merge_branch(repo, "ci/local-first", "Merge pull request #10 from secopdotdev/ci/local-first")
    assert src.merged_by_subject(repo, plan_info("2026-11-17-orchkit-port"), "main") == port
    assert src.merged_by_subject(repo, plan_info("2026-11-17-supespec-0-6-0"), "main") == six
    assert src.merged_by_subject(repo, plan_info("2026-11-19-supespec-0-8-0-savings"), "main") == savings
    assert src.merged_by_subject(repo, plan_info("2026-11-21-supespec-0-9-0-fixes"), "main") is None
    assert src.merged_by_subject(repo, plan_info("2026-11-10-ci"), "main") is None


def test_plans_skip_fenced_blocks(tmp_path):
    write(tmp_path, f"{PLAN_DIR}/fenced.md",
          "```\n# Fake Title\n**Goal:** fake goal\n**Spec:** specs/999-fake/spec.md\n### Task 9: fake\n```\n"
          "~~~\n### Task 8: fake\n~~~\n"
          "# Real Implementation Plan\n**Goal:** real goal\n**Spec:** specs/001-real/spec.md\n### Task 1: a\n")
    write(tmp_path, "specs/001-real/spec.md", "s\n")  # both folders exist, so only the fence tells the real one from the fake
    write(tmp_path, "specs/999-fake/spec.md", "s\n")
    [plan] = src.plans(tmp_path, config.defaults())
    assert (plan.name, plan.summary, plan.spec_dir, plan.heading_total) == ("Real", "real goal", "specs/001-real", 1)


def test_plans_and_specs_list_the_right_kind_of_entry(tmp_path):
    write(tmp_path, f"{PLAN_DIR}/real.md", "# Real Implementation Plan\n")
    (tmp_path / PLAN_DIR / "folder.md").mkdir()
    write(tmp_path, "specs/001-real/spec.md", "s\n")
    write(tmp_path, "specs/README.md", "not a spec folder\n")
    cfg = config.defaults()
    assert [p.path for p in src.plans(tmp_path, cfg)] == [f"{PLAN_DIR}/real.md"]
    assert src.specs(tmp_path, cfg) == ["specs/001-real"]


def test_plans_exclude_matches_a_path_pattern(tmp_path):
    write(tmp_path, f"{PLAN_DIR}/old-a.md", "# A\n")
    write(tmp_path, f"{PLAN_DIR}/new-b.md", "# B\n")
    cfg = config.defaults()
    cfg["progress"]["plans_exclude"] = [f"{PLAN_DIR}/old-*.md"]
    assert [p.path for p in src.plans(tmp_path, cfg)] == [f"{PLAN_DIR}/new-b.md"]


def test_spec_line_naming_a_design_file_or_a_missing_folder_is_not_a_spec_dir(tmp_path):
    # Kills: taking any `specs/<name>` hit of a `**Spec:**` line as the spec folder (it names a design file here).
    write(tmp_path, f"{PLAN_DIR}/a.md", "# A\n\n**Spec:** specs/2026-11-17-supespec-0-6-0-design.md\n")
    write(tmp_path, f"{PLAN_DIR}/pay-flow.md", "# B\n\n**Spec:** `specs/2026-11-22-pay-design.md`\n")
    write(tmp_path, f"{PLAN_DIR}/c.md", "# C\n\n**Spec:** specs/009-ghost/spec.md\n")
    write(tmp_path, "specs/006-pay-flow/spec.md", "s\n")
    by_path = {p.path: p for p in src.plans(tmp_path, config.defaults())}
    assert by_path[f"{PLAN_DIR}/a.md"].spec_dir is None
    assert by_path[f"{PLAN_DIR}/pay-flow.md"].spec_dir == "specs/006-pay-flow"  # falls back to the slug rule
    assert by_path[f"{PLAN_DIR}/c.md"].spec_dir is None


def test_spec_dir_fallback_needs_a_whole_word_slug(tmp_path):
    write(tmp_path, f"{PLAN_DIR}/banana.md", "# Banana\n")
    write(tmp_path, f"{PLAN_DIR}/2026-02-02-pay-flow-v2.md", "# Pay\n")
    write(tmp_path, "specs/005-a/spec.md", "s\n")
    write(tmp_path, "specs/006-pay-flow/spec.md", "s\n")
    by_path = {p.path: p for p in src.plans(tmp_path, config.defaults())}
    assert by_path[f"{PLAN_DIR}/banana.md"].spec_dir is None
    assert by_path[f"{PLAN_DIR}/2026-02-02-pay-flow-v2.md"].spec_dir == "specs/006-pay-flow"


def test_plans_and_states_read_a_utf8_bom(repo):
    write(repo, f"{PLAN_DIR}/bom-plan.md", "\ufeff# Bom Plan Implementation Plan\n**Goal:** g\n")
    [plan] = src.plans(repo, config.defaults())
    assert (plan.name, plan.summary) == ("Bom Plan", "g")
    write(repo, ".superpowers/sdd/ok/STATE.md",
          "\ufeff" + state_text(f"{PLAN_DIR}/bom-plan.md", "2026-11-21T10:00:00Z"))
    assert list(src.states(repo, config.defaults())) == [f"{PLAN_DIR}/bom-plan.md"]


def two_worktree_states(repo, tmp_path, first, second):
    """Plan state in worktrees wt-a and wt-b (in that order), given as (updated, done) pairs."""
    plan = f"{PLAN_DIR}/pay-flow.md"
    for name, (updated, done) in (("a", first), ("b", second)):
        wt = tmp_path / f"wt-{name}"
        git(repo, "worktree", "add", "-b", f"br-{name}", str(wt))
        write(wt, ".superpowers/sdd/run-1/STATE.md", state_text(plan, updated, done))
    return plan


@pytest.mark.parametrize("bad_first", [True, False])
def test_states_malformed_updated_loses_to_a_valid_one(repo, tmp_path, bad_first):
    good, bad = ("2020-01-01T00:00:00Z", "5/12; last T5 aaaaaaa"), ("yesterday-ish", "1/12; last T1 bbbbbbb")
    plan = two_worktree_states(repo, tmp_path, bad if bad_first else good, good if bad_first else bad)
    st = src.states(repo, config.defaults())[plan]
    assert st.done == 5
    assert st.count == 2


@pytest.mark.parametrize("newer", ["a", "b"])
def test_states_equal_updated_ties_break_on_file_mtime(repo, tmp_path, newer):
    same = ("2026-11-21T10:00:00Z", "4/12; last T4 aaaaaaa")
    plan = two_worktree_states(repo, tmp_path, same, same)
    for name, stamp in (("a", 1_700_000_000), ("b", 1_700_000_000)):
        path = tmp_path / f"wt-{name}" / ".superpowers/sdd/run-1/STATE.md"
        os.utime(path, (stamp + (1000 if name == newer else 0),) * 2)
    assert src.states(repo, config.defaults())[plan].branch == f"br-{newer}"


def test_states_symlinked_file_counts_once(repo, tmp_path):
    plan = f"{PLAN_DIR}/pay-flow.md"
    wt_a, wt_b = tmp_path / "wt-a", tmp_path / "wt-b"
    git(repo, "worktree", "add", "-b", "br-a", str(wt_a))
    git(repo, "worktree", "add", "-b", "br-b", str(wt_b))
    real = write(wt_a, ".superpowers/sdd/run-1/STATE.md", state_text(plan, "2026-11-21T10:00:00Z"))
    link = wt_b / ".superpowers/sdd/run-1/STATE.md"
    link.parent.mkdir(parents=True)
    link.symlink_to(real)
    st = src.states(repo, config.defaults())[plan]
    assert st.count == 1
    assert st.file == real.resolve()
    assert st.branch == "br-a"


def test_states_dot_slash_plan_key_matches_plain_key(repo):
    write(repo, ".superpowers/sdd/ok/STATE.md", state_text(f"./{PLAN_DIR}/pay-flow.md", "2026-11-21T10:00:00Z"))
    assert list(src.states(repo, config.defaults())) == [f"{PLAN_DIR}/pay-flow.md"]


def test_states_fresh_init_has_no_last_and_empty_name_is_skipped(repo):
    write(repo, ".superpowers/sdd/fresh/STATE.md",
          "# STATE pay-flow\nUpdated: 2026-11-21T10:00:00Z\nStatus: building\nDone: 0/0; last none none\n"
          "Next: none\nBlockers: none\n")
    write(repo, ".superpowers/sdd/unnamed/STATE.md", "# STATE \nDone: 1/2; last T1 abc1234\n")
    found = src.states(repo, config.defaults())
    assert list(found) == ["pay-flow"]
    assert (found["pay-flow"].done, found["pay-flow"].total, found["pay-flow"].last) == (0, 0, None)
    assert found["pay-flow"].next is None


# ---- root cause: the merge-subject grammar and the spec fallback, one row per production ------------------------

# (plan stem, merge subject, expected names_plan). Accepted: exactly the three shapes git and GitHub write; the source
# branch's last `/` segment, less one `YYYY-MM-DD-` then one `NNN-`, lowercased, must EQUAL the plan stem's slug.
SUBJECT_TABLE = [
    ("pay-flow", "Merge branch 'pay-flow'", True),
    ("pay-flow", "Merge branch 'pay-flow' into release", True),
    ("pay-flow", "Merge branch 'pay-flow' of github.com:o/r", True),
    ("pay-flow", "Merge branch 'pay-flow' of github.com:o/r into main", True),
    ("pay-flow", "Merge remote-tracking branch 'origin/pay-flow'", True),
    ("pay-flow", "Merge remote-tracking branch 'origin/pay-flow' into release", True),
    ("pay-flow", "Merge remote-tracking branch 'origin/feat/pay-flow'", True),
    ("pay-flow", "Merge pull request #7 from team/pay-flow", True),
    ("pay-flow", "Merge pull request #7 from team/feat/pay-flow", True),
    ("pay-flow", "Merge branch 'feat/pay-flow'", True),
    ("2026-11-21-pay-flow", "Merge branch '031-pay-flow'", True),
    ("pay-flow", "Merge branch '2026-11-20-pay-flow'", False),  # branch side strips digits and `-` once, not a date
    ("031-pay-flow", "Merge branch 'pay-flow'", False),  # plan side strips a date only, never `NNN-`
    ("Pay-Flow", "Merge branch 'pay-flow'", True),
    ("pay-flow", "Merge branch 'PAY-FLOW'", True),
    ("2026-11-17-orchkit-port", "Merge pull request #14 from secopdotdev/014-orchkit-port", True),
    ("supespec-0.9.0", "Merge pull request #30 from secopdotdev/029-supespec-0.9.0", True),
    # operator rule: normalized plan slug == normalized branch slug (lowercase, `.` and `_` become `-`)
    ("2026-11-17-orchkit-port", "Merge pull request #14 from secopdotdev/014-orchkit-port", True),
    ("2026-11-15-supespec-0-6-0", "Merge pull request #15 from secopdotdev/015-supespec-0.6.0", True),
    ("2026-11-19-supespec-0-8-0-savings", "Merge pull request #25 from secopdotdev/025-supespec-0.8.0-savings", True),
    ("2026-11-21-supespec-0-9-0-fixes", "Merge pull request #30 from secopdotdev/029-supespec-0.9.0", False),
    ("pay-flow-2", "Merge branch 'pay_flow_2'", True),
    ("pay_flow", "Merge branch 'pay-flow'", True),
    ("pay.flow", "Merge branch 'pay-flow'", True),
    ("pay-flow", "Merge branch 'pay.flow'", True),
    ("v1.2", "Merge branch 'v1-2'", True),
    ("v1-2", "Merge branch 'v1.2'", True),
    ("pay-flow", "Merge branch 'PAY_FLOW'", True),
    ("PAY.FLOW", "Merge branch 'pay_flow'", True),
    ("2026-11-21-pay-flow", "Merge branch 'feat/031-pay-flow'", True),
    ("2026-11-21-pay-flow", "Merge branch '2026-11-21-pay-flow'", False),  # a date on the branch is not digits-and-dash
    ("pay-flow", "Merge branch '31-031-pay-flow'", False),  # only one leading digits-dash run goes
    ("2026-11-21-pay-flow", "Merge branch 'pay-flow'", True),
    ("pay-flow", "Merge branch 'pay-flow'", True),
    ("ci", "Merge pull request #10 from secopdotdev/ci/local-first", False),
    ("ci", "Merge branch 'ci/local-first'", False),
    ("pay", "Merge branch 'pay_flow'", False),  # plan slug is a prefix of the branch slug
    ("pay-flow", "Merge branch 'pay.flow.v2'", False),
    ("pay-flow-v2", "Merge branch 'pay_flow'", False),  # branch slug is a prefix of the plan slug
    ("pay.flow.v2", "Merge branch 'pay-flow'", False),
    ("pay-flow", "Merge branch '031'", False),  # digits-only branch name
    ("031", "Merge branch '031-'", False),
    ("2026-11-21-", "Merge branch '2026'", False),
    ("pay-flow", "Merge branch '12345-'", False),
    ("pay", "Merge branch 'pay-flow'", False),
    ("pay-flow", "Merge branch 'pay'", False),
    ("pay-flow", "Merge branch 'prepay-flow'", False),
    ("pay-flow", "Merge branch 'feature-pay-flow'", False),
    ("pay-flow", "Merge branch 'pay-flow-v2'", False),
    ("pay-flow", "Merge branch 'pay_flow'", True),
    ("pay-flow", "Merge branch 'pay-flow_x'", False),
    ("pay-flow", "Merge branch 'x_pay-flow'", False),
    ("a.b", "Merge branch 'axb'", False),
    ("supespec-0.9", "Merge pull request #30 from o/029-supespec-0.9.0", False),
    ("pay-flow", "Merge branch '12-34-pay-flow'", False),
    ("pay-flow", "Merge branch 'pay-2026-11-21-flow'", False),
    ("pay-flow", "Merge pull request #9 from o/revert-7-pay-flow", False),
    ("pay-flow", "Merge branch 'main' into pay-flow", False),
    ("pay-flow", "Merge remote-tracking branch 'origin/main' into pay-flow", False),
    ("supespec-flow-plugin-build",
     "Merge remote-tracking branch 'origin/main' into 009-supespec-flow-plugin-build", False),
    ("supespec", "Merge supespec 0.4.0: main-session planning, Haiku routing, leaner agents (#13)", False),
    ("main-session", "Merge supespec 0.4.0: main-session planning, Haiku routing, leaner agents (#13)", False),
    ("ci", "Merge pull request #10 from secopdotdev/ci/local-first", False),
    ("pay-flow", "Merge pay-flow hotfix", False),
    ("pay-flow", "Merge pay-flow.", False),
    ("pay-flow", "Merge branch 'pay-flow' (reverted)", False),
    ("pay-flow", "Revert \"Merge branch 'pay-flow'\"", False),
    ("pay-flow", "Merge pull request #7 from team/pay-flow (reverted)", False),
    ("pay-flow", "Reverts Merge pull request #7 from team/pay-flow", False),
    ("pay-flow", "Merge pull request #7 from pay-flow", False),
    ("pay-flow", "Merge pull request #x7 from o/pay-flow", False),
    ("pay-flow", "Merge branches 'pay-flow' and 'refunds'", False),
    ("pay-flow", "Merge tag 'pay-flow'", False),
    ("pay-flow", "merge branch 'pay-flow'", False),
    ("2026-11-21-", "Merge branch '031-'", False),
]


@pytest.mark.parametrize("stem, subject, expected", SUBJECT_TABLE)
def test_names_plan_grammar_table(stem, subject, expected):
    assert src.names_plan(subject, stem) is expected


@pytest.mark.parametrize("stem, subject, expected", [
    ("x-sdd-plan", "Merge branch 'x'", True),
    ("2026-11-23-x-sdd-plan", "Merge pull request #3 from team/x", True),
    ("2026-11-23-x-sdd-plan", "Merge branch 'feat/031-x'", True),
    ("x-sdd-plan", "Merge branch 'x-sdd-plan'", True),  # a branch named like the stem still matches
    ("x-sdd-plan", "Merge branch 'xy'", False),
    ("x-sdd-plan", "Merge branch 'x-sdd'", False),
    ("-sdd-plan", "Merge branch ''", False),
    ("x", "Merge branch 'x-sdd-plan'", False),
])
def test_sdd_plan_stem_matches_branch(stem, subject, expected):
    # Kills: leaving `-sdd-plan` on the plan slug (the merge of branch `x` then never lands plan `x-sdd-plan`).
    assert src.names_plan(subject, stem) is expected


def test_plan_slug_strips_a_trailing_sdd_plan_only():
    assert src.plan_slug("2026-11-23-pay-sdd-plan") == "pay"
    assert src.plan_slug("sdd-plan-pay") == "sdd-plan-pay"


def test_merged_by_subject_reads_only_the_source_branch_name(repo):
    # A real origin/main subject shape: the branch `ci/local-first` is not the plan `ci`.
    merge_branch(repo, "ci/local-first", "Merge pull request #10 from team/ci/local-first")
    assert src.merged_by_subject(repo, plan_info("2026-10-01-ci"), "main") is None
    landed = merge_branch(repo, "014-ci", "Merge pull request #11 from team/014-ci")
    assert src.merged_by_subject(repo, plan_info("2026-10-01-ci"), "main") == landed


SPEC_TABLE = [
    ("pay-flow", ["specs/006-pay"], "specs/006-pay"),
    ("x-pay-y", ["specs/006-pay"], "specs/006-pay"),
    ("x-pay", ["specs/006-pay"], "specs/006-pay"),
    ("pay", ["specs/006-pay"], "specs/006-pay"),
    ("payment-x", ["specs/006-pay"], None),
    ("prepay-x", ["specs/006-pay"], None),
    ("x-prepay", ["specs/006-pay"], None),
    ("banana", ["specs/005-a"], None),
    ("pay-flow", ["specs/006-pay", "specs/007-pay-flow"], "specs/007-pay-flow"),
    ("a--b", ["specs/006-"], None),
    ("2026-01-01-foo-bar", ["specs/001-foo", "specs/002-bar"], "specs/001-foo"),  # equal length: the first wins
    ("2026-11-21-progress-snapshot", ["specs/012-progress-snapshot"], "specs/012-progress-snapshot"),
]


@pytest.mark.parametrize("stem, spec_dirs, expected", SPEC_TABLE)
def test_spec_fallback_table(stem, spec_dirs, expected):
    assert src.spec_fallback(stem, spec_dirs) == expected


def test_spec_folder_without_spec_md_is_not_linked(tmp_path):
    # Kills: linking the bare folder (a link to a directory is no spec; the page then claims one that does not exist).
    from orchkit import progress_build as pb, progress_page as pp
    write(tmp_path, "specs/009-draft/notes.txt", "x\n")
    write(tmp_path, "specs/010-real/spec.md", "# Real\n")
    git(tmp_path, "init", "-b", "main")
    git(tmp_path, "add", "specs")
    git(tmp_path, "commit", "-m", "specs")
    page = pp.parse((Path(__file__).parent / "fixtures" / "progress-legacy.md").read_text(encoding="utf-8"))
    zones = pb.build(tmp_path, config.defaults(), page)
    rows = [c for _i, c in pp._data_rows(zones["plans"])]
    firsts = sorted(r[0] for r in rows)
    assert firsts == ["no plan: 009-draft (no spec.md)", "no plan: [Real](specs/010-real/spec.md)"]


def test_locked_branches_parses_bare_and_reasoned_locks(repo, tmp_path):
    for name, reason in (("bare", None), ("why", "live session 42"), ("free", False)):
        git(repo, "worktree", "add", "-b", name, str(tmp_path / name))
        if reason is not False:
            git(repo, "worktree", "lock", *(["--reason", reason] if reason else []), str(tmp_path / name))
    assert src.locked_branches(repo) == {"bare", "why"}
    assert src.locked_branches(tmp_path / "nowhere") == set()


def test_a_rulings_file_is_never_a_plan_even_with_plans_exclude_overridden(tmp_path):
    write(tmp_path, f"{PLAN_DIR}/x.md", "# X Implementation Plan\n")
    write(tmp_path, f"{PLAN_DIR}/reviews/x-rulings.md", "# Rulings\n")
    cfg = config.defaults()
    cfg["progress"]["plans"] = [f"{PLAN_DIR}/**/*.md"]
    cfg["progress"]["plans_exclude"] = ["old-*.md"]
    assert [p.path for p in src.plans(tmp_path, cfg)] == [f"{PLAN_DIR}/x.md"]


# ---- folders from the installed doc map --------------------------------------------------------------------------

DOC_MAP = (
    "# Doc map. Repo-relative paths.\n"
    "# type\tpath\tname\tholds\n"
    "progress\tprogress.md at root\t\tone row per plan\n"
    "plan\tdocs/plans/\tYYYY-MM-DD-topic.md\tplan-header.md\n"
    "spec\tspecs/<NNN>-name/\t\tSpec Kit names\n"
    "design\tdocs/designs/\tYYYY-MM-DD-topic-design.md\t\n"
)


def load_with_map(tmp_path, text=None, toml=""):
    """`config.load` for a project at tmp_path, with `text` installed as the doc map under the test HOME."""
    if text is not None:
        write(Path(os.environ["HOME"]), ".claude/doctrine/doc-map.tsv", text)
    return config.load(write(tmp_path, ".supespec/orchkit.toml", toml))["progress"]


def test_the_doc_map_adds_plan_and_spec_folders_to_the_defaults(tmp_path):
    base = config.defaults()["progress"]
    got = load_with_map(tmp_path, DOC_MAP.replace("specs/<NNN>-name/", "docs/specs/<NNN>-name/"))
    assert got["plans"] == [*base["plans"], "docs/plans/*.md"]
    assert got["specs"] == [*base["specs"], "docs/specs/*/"]
    assert got["plan_dir"] == base["plan_dir"]


def test_a_doc_map_folder_already_in_the_defaults_is_not_listed_twice(tmp_path):
    got = load_with_map(tmp_path, DOC_MAP.replace("docs/plans/", "docs/superpowers/plans/"))
    assert got["plans"] == config.defaults()["progress"]["plans"]
    assert got["specs"] == config.defaults()["progress"]["specs"]


def test_a_config_key_wins_over_the_doc_map(tmp_path):
    got = load_with_map(tmp_path, DOC_MAP.replace("specs/<", "more/<"), '[progress]\nplans = ["mine/*.md"]\n')
    assert got["plans"] == ["mine/*.md"]
    assert got["specs"] == [*config.defaults()["progress"]["specs"], "more/*/"]


@pytest.mark.parametrize("path", ["../out/", "docs/../../out/", "/abs/plans/", "docs/plans/ or plans/", ""])
def test_the_doc_map_takes_only_relative_folders_without_dot_dot(tmp_path, path):
    got = load_with_map(tmp_path, f"plan\t{path}\tx.md\t\nspec\t{path}\t\t\n")
    assert got["plans"] == config.defaults()["progress"]["plans"]
    assert got["specs"] == config.defaults()["progress"]["specs"]


@pytest.mark.parametrize("data", [None, b"plan docs/plans/ spaces not tabs\n", b"plan\tdocs/plans/\n", b"\xff\xfe\x00"])
def test_a_missing_or_malformed_doc_map_means_the_defaults(tmp_path, data):
    if data is not None:
        write(Path(os.environ["HOME"]), ".claude/doctrine/doc-map.tsv", "").write_bytes(data)
    got = load_with_map(tmp_path)
    assert got["plans"] == config.defaults()["progress"]["plans"]
    assert got["specs"] == config.defaults()["progress"]["specs"]


def test_a_rulings_file_in_a_top_level_reviews_folder_is_not_a_plan():
    """The rulings pattern must not need a directory above `reviews/`."""
    assert src._is_rulings("reviews/x-rulings.md")
    assert src._is_rulings("docs/plans/reviews/x-rulings.md")
    assert not src._is_rulings("myreviews/x-rulings.md")
    assert not src._is_rulings("reviews/x.md")
