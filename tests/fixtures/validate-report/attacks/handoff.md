Handoff: Review: P5 fixture attacks
Objective: Review abc1234 against the fixture spec
Source: tests/fixtures/validate-report/attacks/handoff.md
Worktree path: /tmp/fixture-worktree
Report path: tests/fixtures/validate-report/attacks/pass-review.md
Project rules: .supespec/project-rules.md
TDD: no
Test-first: no
Checkpoint commits on the task branch are allowed and expected.

## Task
Tier: T2 review — fixture
Check command: `$ python3 -I plugins/supespec/scripts/validate-report tests/fixtures/validate-report/attacks/pass-review.md`

**Files:**
- Read: `src/a.py`

**Steps:**
- [ ] **Step 1: Re-run each Evidence command and compare its output**

**Attack list:**
- an empty input is rejected
- a rename of a locked path counts as touched

## Review Focus

- Unreadable record on resume: a corrupted record must never read as no record
