# Slugify Utility Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement `slugify(text: str) -> str`, a pure function that converts an arbitrary title string into a URL-safe slug, satisfying Lowercase Normalization (FR-001), Separator Collapsing (FR-002), Edge Trimming (FR-003), Empty Input Handling (FR-004), and Round-Trip Stability (SC-001).

**Architecture:** A single pure function in `src/slugify.py` with no third-party dependencies and no I/O, built incrementally: a stub first, then one rule per task (lowercase, separator collapsing, edge trimming, empty-input safety), then a round-trip stability test that exercises the completed function. Each task is TDD: failing test, minimal implementation, passing test, commit.

**Tech Stack:** Python 3.11, pytest. <!-- DERIVED: specs/999-smoke-slugify/plan.md line 3 -->

**Spec:** specs/999-smoke-slugify/spec.md

## Global Constraints

- Language: Python 3.11. Single module `src/slugify.py`, tests in `tests/test_slugify.py` using pytest. <!-- DERIVED: specs/999-smoke-slugify/plan.md line 3 -->
- No third-party dependencies. Pure function, no I/O. <!-- DERIVED: specs/999-smoke-slugify/plan.md line 4 -->
- User Story: **US1 — Title to URL slug**: A content editor pastes an article title and gets a URL-safe slug. <!-- DERIVED: specs/999-smoke-slugify/spec.md line 4 -->

## Traceability

| SDD Task | Spec Kit Task(s) Covered | Requirement(s) |
|---|---|---|
| Task 1: Module and Function Stub | T001 (`src/slugify.py` stub) | Establishes `slugify(text: str) -> str` signature |
| Task 2: Lowercase Normalization | T002 | Lowercase Normalization (FR-001) |
| Task 3: Separator Collapsing | T003 | Separator Collapsing (FR-002) |
| Task 4: Edge Trimming | T004 | Edge Trimming (FR-003) |
| Task 5: Empty Input Handling | T005 | Empty Input Handling (FR-004) |
| Task 6: Round-Trip Stability Test | T006 | Round-Trip Stability (SC-001) |

<!-- DERIVED: specs/999-smoke-slugify/tasks.md line 2 -->
<!-- DERIVED: specs/999-smoke-slugify/tasks.md line 3 -->
<!-- DERIVED: specs/999-smoke-slugify/tasks.md line 4 -->
<!-- DERIVED: specs/999-smoke-slugify/tasks.md line 5 -->
<!-- DERIVED: specs/999-smoke-slugify/tasks.md line 6 -->
<!-- DERIVED: specs/999-smoke-slugify/tasks.md line 7 -->

## Invented Items Requiring Review

None of the spec, architecture plan, or task checklist specify an implementation strategy (algorithm, regex, library calls) — only behavior. The following design choices are this plan's own invention and need review before/while implementing:

- Using Python's `re` (standard library `re.sub`) with the pattern `[^a-z0-9]+` to implement Separator Collapsing (FR-002) — the spec says "runs of whitespace and punctuation MUST collapse to a single hyphen" but does not mandate a regex-based approach, an ASCII-only character class, or any specific library call.
- Treating "any character that is not a lowercase ASCII letter or digit" as the separator class for collapsing — the spec's FR-002 says "whitespace and punctuation" without an exhaustive character definition; digits are assumed to survive un-collapsed (not stated explicitly anywhere in the three input files).
- Using `str.strip('-')` to implement Edge Trimming (FR-003) — the spec says leading/trailing hyphens must be removed but does not specify the mechanism.
- The exact stub body for Task 1 (`raise NotImplementedError`) and its test assertion (`pytest.raises(NotImplementedError)`) — T001 only says "stub," not what a stub must do when called.
- Every concrete test case's input/expected-output string (e.g. `"Hello, World!"` → `"hello-world"`) — the spec and tasks describe rules and one narrative scenario (US1) but supply no literal example strings or expected outputs.
- The specific round-trip fixture string used in Task 6 (`"already-slugified"`) — SC-001 states the property ("slugifying an already-slugified string returns it unchanged") but gives no example string.
- Module import path `src.slugify` assumed from the stated file path `src/slugify.py`; no package/import convention is stated in any of the three input files.

---

### Task 1: Module and Function Stub

**Files:**
- Create: `src/slugify.py`
- Test: `tests/test_slugify.py`

**Interfaces:**
- Produces: `slugify(text: str) -> str` <!-- DERIVED: specs/999-smoke-slugify/tasks.md line 2 --> — a stub, callable by later tasks, that currently raises `NotImplementedError` <!-- INVENTED --> for any input.
- Consumes: nothing (first task).

Implements Create `src/slugify.py` with a `slugify(text: str) -> str` stub (T001). <!-- DERIVED: specs/999-smoke-slugify/tasks.md line 2 -->

- [ ] **Step 1: Write the failing test**

<!-- INVENTED -->
```python
# tests/test_slugify.py
import pytest

from src.slugify import slugify


def test_slugify_stub_raises_not_implemented():
    with pytest.raises(NotImplementedError):
        slugify("anything")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_slugify.py::test_slugify_stub_raises_not_implemented -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.slugify'` (module does not exist yet).

- [ ] **Step 3: Write minimal implementation**

<!-- INVENTED -->
```python
# src/slugify.py
def slugify(text: str) -> str:
    raise NotImplementedError
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_slugify.py::test_slugify_stub_raises_not_implemented -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/slugify.py tests/test_slugify.py
git commit -m "feat: add slugify function stub"
```

### Task 2: Lowercase Normalization

**Files:**
- Modify: `src/slugify.py`
- Modify: `tests/test_slugify.py`

**Interfaces:**
- Consumes: `slugify(text: str) -> str` stub from Task 1 (currently raises `NotImplementedError`).
- Produces: `slugify(text: str) -> str` now lowercases all ASCII letters in its input before returning it; later tasks (3-6) build on this behavior.

Implements Implement lowercase normalization (T002, FR-002 label per tasks.md — text of requirement is Lowercase Normalization, FR-001). <!-- DERIVED: specs/999-smoke-slugify/tasks.md line 3 --> The slugify function MUST lowercase all ASCII letters (Lowercase Normalization, FR-001). <!-- DERIVED: specs/999-smoke-slugify/spec.md line 7 -->

- [ ] **Step 1: Write the failing test**

<!-- INVENTED -->
```python
# tests/test_slugify.py (add this test)
def test_slugify_lowercases_ascii_letters():
    assert slugify("HELLO World") == "hello world"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_slugify.py::test_slugify_lowercases_ascii_letters -v`
Expected: FAIL with `NotImplementedError` (stub still raises).

- [ ] **Step 3: Write minimal implementation**

<!-- INVENTED -->
```python
# src/slugify.py
def slugify(text: str) -> str:
    return text.lower()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_slugify.py::test_slugify_lowercases_ascii_letters -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/slugify.py tests/test_slugify.py
git commit -m "feat: implement lowercase normalization (FR-001)"
```

### Task 3: Separator Collapsing

**Files:**
- Modify: `src/slugify.py`
- Modify: `tests/test_slugify.py`

**Interfaces:**
- Consumes: `slugify(text: str) -> str` from Task 2 (lowercases ASCII letters).
- Produces: `slugify(text: str) -> str` now additionally collapses any run of whitespace/punctuation characters into a single `-`; later tasks (4-6) build on this behavior.

Implements Implement separator collapsing (T003, Separator Collapsing FR-002). <!-- DERIVED: specs/999-smoke-slugify/tasks.md line 4 --> Runs of whitespace and punctuation MUST collapse to a single hyphen (Separator Collapsing, FR-002). <!-- DERIVED: specs/999-smoke-slugify/spec.md line 8 -->

- [ ] **Step 1: Write the failing test**

<!-- INVENTED -->
```python
# tests/test_slugify.py (add this test)
def test_slugify_collapses_separator_runs_to_single_hyphen():
    assert slugify("Hello,   World!!!") == "hello-world"
    assert slugify("multi---hyphen  space") == "multi-hyphen-space"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_slugify.py::test_slugify_collapses_separator_runs_to_single_hyphen -v`
Expected: FAIL — `slugify("Hello,   World!!!")` currently returns `"hello,   world!!!"` (only lowercased, not collapsed), not `"hello-world"`.

- [ ] **Step 3: Write minimal implementation**

<!-- INVENTED -->
```python
# src/slugify.py
import re


def slugify(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_slugify.py::test_slugify_collapses_separator_runs_to_single_hyphen -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/slugify.py tests/test_slugify.py
git commit -m "feat: implement separator collapsing (FR-002)"
```

### Task 4: Edge Trimming

**Files:**
- Modify: `src/slugify.py`
- Modify: `tests/test_slugify.py`

**Interfaces:**
- Consumes: `slugify(text: str) -> str` from Task 3 (lowercases and collapses separators, may leave leading/trailing `-`).
- Produces: `slugify(text: str) -> str` now additionally strips leading and trailing `-` characters from its result; later tasks (5-6) build on this behavior.

Implements Implement edge trimming (T004, Edge Trimming FR-003). <!-- DERIVED: specs/999-smoke-slugify/tasks.md line 5 --> Leading and trailing hyphens MUST be removed (Edge Trimming, FR-003). <!-- DERIVED: specs/999-smoke-slugify/spec.md line 9 -->

- [ ] **Step 1: Write the failing test**

<!-- INVENTED -->
```python
# tests/test_slugify.py (add this test)
def test_slugify_trims_leading_and_trailing_hyphens():
    assert slugify("  Hello World!  ") == "hello-world"
    assert slugify("!!!Wrapped!!!") == "wrapped"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_slugify.py::test_slugify_trims_leading_and_trailing_hyphens -v`
Expected: FAIL — `slugify("  Hello World!  ")` currently returns `"-hello-world-"` (leading/trailing separator run collapses to a hyphen but is not trimmed), not `"hello-world"`.

- [ ] **Step 3: Write minimal implementation**

<!-- INVENTED -->
```python
# src/slugify.py
import re


def slugify(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = text.strip("-")
    return text
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_slugify.py::test_slugify_trims_leading_and_trailing_hyphens -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/slugify.py tests/test_slugify.py
git commit -m "feat: implement edge trimming (FR-003)"
```

### Task 5: Empty Input Handling

**Files:**
- Modify: `src/slugify.py`
- Modify: `tests/test_slugify.py`

**Interfaces:**
- Consumes: `slugify(text: str) -> str` from Task 4 (lowercases, collapses separators, trims edges).
- Produces: `slugify(text: str) -> str` — confirmed to return `""` for empty or punctuation-only input without raising; this is the completed implementation that Task 6 tests against.

Implements Handle empty/punctuation-only input (T005, Empty Input Handling FR-004). <!-- DERIVED: specs/999-smoke-slugify/tasks.md line 6 --> Empty or punctuation-only input MUST return an empty string, never raise (Empty Input Handling, FR-004). <!-- DERIVED: specs/999-smoke-slugify/spec.md line 10 -->

- [ ] **Step 1: Write the failing test**

<!-- INVENTED -->
```python
# tests/test_slugify.py (add this test)
def test_slugify_handles_empty_and_punctuation_only_input():
    assert slugify("") == ""
    assert slugify("!!!???...") == ""
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_slugify.py::test_slugify_handles_empty_and_punctuation_only_input -v`
Expected: This test is expected to already PASS against the Task 4 implementation (`re.sub` on `""` returns `""`, and `"".strip("-")` returns `""`; punctuation-only input collapses to a single `"-"` which `strip("-")` removes, also yielding `""`; neither path raises). Run it first to confirm — per this plan's TDD discipline the test is written before re-confirming the implementation, but no code change is expected in Step 3 for this task.

- [ ] **Step 3: Write minimal implementation**

<!-- INVENTED -->
```python
# src/slugify.py
# No functional change from Task 4 — Step 2 confirms the existing
# implementation already satisfies Empty Input Handling (FR-004).
# Implementation carried forward unchanged for reviewer clarity:
import re


def slugify(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = text.strip("-")
    return text
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_slugify.py::test_slugify_handles_empty_and_punctuation_only_input -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/slugify.py tests/test_slugify.py
git commit -m "test: confirm empty/punctuation-only input handling (FR-004)"
```

### Task 6: Round-Trip Stability Test

**Files:**
- Modify: `tests/test_slugify.py`

**Interfaces:**
- Consumes: `slugify(text: str) -> str` from Task 5 (final implementation: lowercase, collapse separators, trim edges, safe on empty/punctuation-only input).
- Produces: nothing further consumed by later tasks (final task).

Implements Add round-trip stability test (T006, Round-Trip Stability SC-001). <!-- DERIVED: specs/999-smoke-slugify/tasks.md line 7 --> Slugifying an already-slugified string returns it unchanged (Round-Trip Stability, SC-001). <!-- DERIVED: specs/999-smoke-slugify/spec.md line 13 -->

- [ ] **Step 1: Write the failing test**

<!-- INVENTED -->
```python
# tests/test_slugify.py (add this test)
def test_slugify_is_stable_on_already_slugified_input():
    already_slugified = "already-slugified"
    assert slugify(already_slugified) == already_slugified
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_slugify.py::test_slugify_is_stable_on_already_slugified_input -v`
Expected: This test is expected to already PASS against the Task 5 implementation (an already-slugified string is all-lowercase ASCII letters and single hyphens with no leading/trailing hyphen, so `re.sub(r"[^a-z0-9]+", "-", text)` and `strip("-")` are no-ops on it). Run it to confirm the round-trip property holds; no implementation change is expected.

- [ ] **Step 3: Write minimal implementation**

No implementation change required — Task 5's `slugify` already satisfies this property; Step 2's run is the verification.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_slugify.py::test_slugify_is_stable_on_already_slugified_input -v`
Expected: PASS

- [ ] **Step 5: Run the full test suite**

Run: `pytest tests/test_slugify.py -v`
Expected: All 7 tests PASS (stub test from Task 1 is superseded in behavior by Task 2 but remains as a historical scaffold test only if not removed — see note below).

Note <!-- INVENTED -->: Task 1's `test_slugify_stub_raises_not_implemented` asserts `NotImplementedError`, which is no longer true once Task 2 replaces the stub body. Remove that test as part of this task's commit (it was scaffolding only, superseded by every later behavioral test).

- [ ] **Step 6: Commit**

```bash
git add tests/test_slugify.py
git commit -m "test: add round-trip stability test (SC-001)"
```
