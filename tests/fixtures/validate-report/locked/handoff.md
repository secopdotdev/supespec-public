Handoff: P5 fixture locked tests
Objective: change src/a.py without touching the locked tests
Source: docs/superpowers/specs/2026-11-17-supespec-0-6-0-design.md B3
Worktree path: /tmp/fixture-worktree
Report path: .scratch/p5/locked-impl.md
Project rules: .supespec/project-rules.md
TDD: no
Test-first: no
Tests: locked tests/test_locked.py
Checkpoint commits on the task branch are allowed and expected.

## Task
Tier: T2 build — fixture
Check command: `$ python3 -m pytest tests/ -q`

**Files:**
- Modify: `src/a.py`

**Interfaces:**
- Consumes: None.
- Produces: None.

**Steps:**
- [ ] **Step 1: No failing test: fixture**
- [ ] **Step 2: Implement**
