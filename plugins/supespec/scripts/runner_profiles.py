"""Runner profiles shared by `validate-report` and `orchkit suite`.

Each profile reads what one test runner (pytest, cargo, go, jest, vitest, bats) prints. `classify_red_run`
judges a Red run's output (moved here from `validate-report` with no logic change); `read_run` reads the
pass and fail counts and the first error block of any run. Both scripts load this file by explicit path,
because `python3 -I` leaves this directory off `sys.path`; it imports only the standard library.
"""

from __future__ import annotations

import re
from typing import NamedTuple

RED_RUN_NEEDS = 'red run needs pytest -rfE -vv -o addopts="" summary and counts line'
RED_RUN_TRUNCATED = 'red run summary truncated: rerun with -rfE -vv -o addopts=""'
LOAD_EXC_TYPES = ("ImportError", "ModuleNotFoundError", "NameError", "UnboundLocalError", "AttributeError", "SyntaxError", "IndentationError", "TabError")
SUMMARY_HEADER = re.compile(r"^=+ short test summary info =+$")
COUNTS_LINE = re.compile(
    r"^(?:=+ )?((?:\d+ (?:failed|passed|skipped|deselected|xfailed|xpassed|warnings?|errors?|rerun)(?:, )?)+|no tests ran)"
    r" in \d[\d.]*s(?: \([^)]*\))?(?: =+)?$"
)
INTERRUPTED = re.compile(r"^!+ Interrupted: \d+ errors? during collection\b")
ASSERTION_REASONS = ("AssertionError", "assert ", "Failed: DID NOT RAISE")


FULL_FLAGS = (
    re.compile(r"(?<!\S)-rfE(?!\S)"),
    re.compile(r"(?<!\S)-vv(?!\S)"),
    re.compile(r"""(?<!\S)-o\s+addopts=(?:""|'')?(?!\S)"""),
)


def has_full_flags(cmd: str) -> bool:
    """The command carries `-rfE -vv -o addopts=""`: pytest then prints every summary reason in full, even under an ini `addopts = -q`."""
    return all(p.search(cmd) for p in FULL_FLAGS)


def classify_pytest_red_run(text: str, full_flags: bool = False):
    """Classify a Red run's pytest output by its short test summary and counts line only.

    Returns None for a valid red run, else the reason (a string). Tracebacks, captured output, `E   ` lines and
    anything else outside the summary section and the counts line are never read (apart from the one
    `Interrupted: N errors during collection` line).
    """
    lines = [ln.rstrip() for ln in text.split("\n")]
    heads = [i for i, ln in enumerate(lines) if SUMMARY_HEADER.match(ln)]
    if not heads:
        return RED_RUN_NEEDS
    start = heads[-1]
    counts = None
    end = len(lines)
    for i in range(start + 1, len(lines)):
        m = COUNTS_LINE.match(lines[i])
        if m:
            counts, end = m.group(1), i
    if counts is None:
        return RED_RUN_NEEDS
    summary = lines[start + 1:end]
    failed = sum(int(n) for n in re.findall(r"(\d+) failed\b", counts))
    if failed == 0:
        return "the counts line shows 0 failed: not a red run"
    load = None
    if re.search(r"\d+ errors?\b", counts):
        load = f"counts line {counts!r}"
    for ln in lines[start + 1:]:
        if INTERRUPTED.match(ln):
            load = load or ln.strip("! ")
    fails = []
    for ln in summary:
        if ln.startswith("ERROR "):
            if ln.endswith("..."):
                return RED_RUN_TRUNCATED  # pytest cut the line to the terminal width: its reason cannot be read
            load = load or ln[:80]
        elif ln.startswith("FAILED "):
            m = re.match(r"FAILED (.+?) - (.*)$", ln)
            if not m:
                return RED_RUN_TRUNCATED  # no reason at all
            reason = m.group(2)
            if reason.endswith("..."):
                # without the full flags a trailing `...` is pytest's cut; with them it is message text, unless the
                # cut ate an exception name (nothing but a name before the dots)
                cut_name = re.fullmatch(r"[\w.]*", reason[:-3]) is not None
                if not full_flags or cut_name:
                    return RED_RUN_TRUNCATED
            fails.append(reason)
    ok = False
    for reason in fails:
        exc = re.match(r"[\w.]+", reason)
        base = exc.group(0).rsplit(".", 1)[-1] if exc else ""
        if reason.startswith(ASSERTION_REASONS):
            ok = True
        elif base in LOAD_EXC_TYPES:
            load = load or f"FAILED ... - {reason[:60]}"
        elif exc and re.match(r"\s*(?::|\(|$)", reason[exc.end():]):
            ok = True
    if load:
        return f"it shows a load or collection error ({load})"
    if not ok:
        return RED_RUN_TRUNCATED
    return None


# Runner profiles for a Red run that is not pytest. Each reads only the lines its runner prints for a
# failed test or a build/load failure, and refuses the whole output when any load failure shows, even
# beside a genuine assertion failure (a go build error in one package, a jest suite that failed to run).
RED_RUN_LOAD = "it shows a build or load error"
JS_LOAD_REASON = re.compile(r"^(?:ReferenceError|SyntaxError)\b|^(?:Error: )?Cannot find module\b|\bis not a (?:function|constructor)$")
GO_LINE = re.compile(r"\s*--- (?:FAIL|PASS|SKIP): |FAIL\t|ok  \t|\?   \t")
GO_FAIL = re.compile(r"\s*--- FAIL: ")
GO_LOAD = re.compile(r"FAIL\t\S+ \[(?:build failed|setup failed)\]|cannot find (?:package|module)\b|go\.mod file not found")
CARGO_LINE = re.compile(r"test result: (?:ok|FAILED)\.|error(?:\[E\d+\])?: could not compile|error\[E\d+\]|\s*Compiling \S+ v")
CARGO_RESULT = re.compile(r"test result: (?:ok|FAILED)\. \d+ passed; (\d+) failed;")
CARGO_ERROR = re.compile(r"error(?:\[E\d+\])?: (?!test failed, to rerun)")
JEST_COUNTS = re.compile(r"Tests:\s+(?:\d+ \w+, )*\d+ total$")
VITEST_COUNTS = re.compile(r"\s*Tests\s+(?:no tests|\d+ \w+(?: \| \d+ \w+)* \(\d+\))")
VITEST_LOAD = re.compile(r"\s*FAIL\s+\S+ \[ .* \]$|\W*Failed Suites\b|Error: Failed to (?:resolve|load)\b")
BATS_LINE = re.compile(r"1\.\.\d+$|(?:not )?ok \d+ |\d+ tests?, \d+ failures?")
BATS_FAIL = re.compile(r"not ok \d+ |\s*✗ ")
BATS_LOAD = re.compile(
    r"command not found|failed with status 127|No such file or directory|syntax error|\(from function `(?:setup|teardown)(?:_file|_suite)?'|^Error: |Could not find|does not exist"
)


def red_run_count(counts: str, word: str) -> int:
    return sum(int(n) for n in re.findall(rf"(\d+) {word}\b", counts))


def classify_go_red_run(lines):
    load = next((ln.strip()[:80] for ln in lines if GO_LOAD.search(ln)), None)
    if load:
        return f"{RED_RUN_LOAD} ({load})"
    if not any(GO_FAIL.match(ln) for ln in lines):
        return "go test shows no `--- FAIL:` line: not a red run"
    return None


def classify_cargo_red_run(lines):
    load = next((ln[:80] for ln in lines if CARGO_ERROR.match(ln)), None)
    if load:
        return f"{RED_RUN_LOAD} ({load})"
    failed = sum(int(m.group(1)) for ln in lines for m in [CARGO_RESULT.match(ln)] if m)
    if failed == 0:
        return "cargo test shows no failed test in a `test result:` line: not a red run"
    return None


def red_run_js_blocks(lines):
    """For each `● heading` (jest) or `FAIL  file > name` (vitest) block: its heading and first message line."""
    out = []
    for i, ln in enumerate(lines):
        m = re.match(r"\s*● (.*)$", ln) or re.match(r"\s*FAIL\s+(\S.*)$", ln)
        if m:
            nxt = next((x.strip() for x in lines[i + 1:] if x.strip()), "")
            out.append((m.group(1).strip(), nxt))
    return out


def classify_jest_red_run(lines):
    for head, msg in red_run_js_blocks(lines):
        if head == "Test suite failed to run" or JS_LOAD_REASON.search(msg):
            return f"{RED_RUN_LOAD} ({head if head == 'Test suite failed to run' else msg[:80]})"
    counts = next((ln for ln in lines if JEST_COUNTS.match(ln)), "")
    if red_run_count(counts, "failed") == 0:
        return "the jest Tests line shows 0 failed: not a red run"
    return None


def classify_vitest_red_run(lines):
    for ln in lines:
        if VITEST_LOAD.match(ln):
            return f"{RED_RUN_LOAD} ({ln.strip('⎯ ')[:80]})"
    for _head, msg in red_run_js_blocks(lines):
        if JS_LOAD_REASON.search(msg):
            return f"{RED_RUN_LOAD} ({msg[:80]})"
    counts = next((ln for ln in lines if VITEST_COUNTS.match(ln)), "")
    if red_run_count(counts, "failed") == 0:
        return "the vitest Tests line shows 0 failed: not a red run"
    return None


def classify_bats_red_run(lines):
    load = next((ln.strip()[:80] for ln in lines if BATS_LOAD.search(ln)), None)
    if load:
        return f"{RED_RUN_LOAD} ({load})"
    if not any(BATS_FAIL.match(ln) for ln in lines):
        return "bats shows no `not ok` test: not a red run"
    return None


RED_RUN_PROFILES = (
    (CARGO_LINE, classify_cargo_red_run),
    (GO_LINE, classify_go_red_run),
    (JEST_COUNTS, classify_jest_red_run),
    (VITEST_COUNTS, classify_vitest_red_run),
    (BATS_LINE, classify_bats_red_run),
)

PYTEST_LOAD_LINE = re.compile(r"ERROR collecting\b|\d+ errors? in \d[\d.]*s\b|(?:\w+\.)*(?:ImportError|ModuleNotFoundError|NameError|UnboundLocalError|AttributeError|IndentationError|TabError)\b")


def custom_load_marker(lines):
    """The first line of an output that shows a load, build or setup error of any built-in runner, else None.

    A project `[red_run] pattern` never overrides this: load errors are the outputs that carry no profile signature
    line (a pytest collection error without a summary, a cargo run with no manifest), so a loose pattern would accept them.
    """
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        if (INTERRUPTED.match(ln) or PYTEST_LOAD_LINE.match(s) or GO_LOAD.search(s) or CARGO_ERROR.match(s) or JS_LOAD_REASON.search(s)
                or VITEST_LOAD.match(ln) or BATS_LOAD.search(s)):
            return s[:80]
    return None


def classify_red_run(text: str, full_flags: bool = False, pattern=None):
    """Classify a Red run's output; None for a valid red run, else the reason.

    The pytest summary header selects the pytest classifier. Otherwise the first runner profile (cargo, go,
    jest, vitest, bats) whose signature line shows reads it. Output no profile reads is judged by the project's
    `[red_run] pattern` (`pattern()` loads it) once no load, build or setup marker of any runner shows; with none set it needs the pytest form.
    """
    lines = [ln.rstrip() for ln in text.split("\n")]
    if any(SUMMARY_HEADER.match(ln) for ln in lines):
        return classify_pytest_red_run(text, full_flags)
    for sig, classify in RED_RUN_PROFILES:
        if any(sig.match(ln) for ln in lines):
            return classify(lines)
    rx = pattern() if pattern else None
    if rx is None:
        return RED_RUN_NEEDS
    load = custom_load_marker(lines)
    if load:
        return f"{RED_RUN_LOAD} ({load}); red_run.pattern cannot accept it"
    if rx.search(text):
        return None
    return f"the output matches no built-in runner profile and not red_run.pattern {rx.pattern!r}"



# --- read_run: counts and the first error block of any run ---------------------------------------------------


class RunRead(NamedTuple):
    """What a run printed. `runner` is None when no profile reads the output; `passed` and `failed` are None
    when the output carries no count (`failed` of pytest counts its errors too). `error_block` is the first
    error block of the run, else a bounded tail of the output (`is_tail` is True then: no real error block was found)."""

    runner: str | None
    passed: int | None
    failed: int | None
    error_block: list
    is_tail: bool = False


PYTEST_STRONG = re.compile(
    r"=+ (?:test session starts|FAILURES|ERRORS|warnings summary) =+$"
    r"|(?:\S+\.py )?[.FEsxX]+ +\[ *\d+%\]$|\S+\.py [.FEsxX]+$"
    r"|(?:\[gw\d+\] )?\[ *\d+%\] (?:PASSED|FAILED|ERROR) \S+"
    r"|\S+::\S+ (?:PASSED|FAILED|ERROR)\b"
)
PYTEST_WEAK = re.compile(r"[.FEsxX]{2,}$")  # a bare progress line of a run cut off before its first percent
PYTEST_PROGRESS = re.compile(r"(?:\S+\.py )?([.FEsxX]+)(?: +\[ *\d+%\])?$")
PYTEST_VERBOSE = re.compile(r"(?:\[gw\d+\] \[ *\d+%\] (PASSED|FAILED|ERROR) \S+|\S+::\S+ (PASSED|FAILED|ERROR)\b)")
PYTEST_CASE = re.compile(r"_{3,} .* _{3,}$")
PYTEST_SECTION = re.compile(r"=+ .* =+$")
CARGO_TEST_RESULT = re.compile(r"test result: (?:ok|FAILED)\. (\d+) passed; (\d+) failed;")
CARGO_TEST_LINE = re.compile(r"test \S+ \.\.\. (ok|FAILED)$")
BATS_SUMMARY = re.compile(r"(\d+) tests?, (\d+) failures?")
TRACEBACK = "Traceback (most recent call last):"


def _trim(block, max_lines):
    block = [ln.rstrip() for ln in block]
    while block and not block[-1]:
        block.pop()
    return block[:max_lines]


def _traceback(lines, max_lines):
    """The first Python traceback, through its exception line."""
    for i, ln in enumerate(lines):
        if ln.startswith(TRACEBACK):
            j = i + 1
            while j < len(lines) and lines[j].startswith((" ", "\t")):
                j += 1
            return _trim(lines[i:j + 1], max_lines)
    return []


def _until(lines, start, stop):
    """lines[start:] up to (not including) the first later line `stop` accepts."""
    end = next((k for k in range(start + 1, len(lines)) if stop(lines[k])), len(lines))
    return lines[start:end]


def _first(lines, rx):
    return next((i for i, ln in enumerate(lines) if rx.match(ln)), None)


def _count_pytest(lines):
    counts = None
    for ln in lines:
        m = COUNTS_LINE.match(ln)
        if m:
            counts = m.group(1)
    if counts is not None:
        return red_run_count(counts, "passed"), red_run_count(counts, r"(?:failed|errors?)")
    passed = failed = 0
    seen = False
    for ln in lines:
        s = ln.strip()
        v = PYTEST_VERBOSE.match(s)
        if v:
            word = v.group(1) or v.group(2)
            passed, failed, seen = passed + (word == "PASSED"), failed + (word != "PASSED"), True
            continue
        m = PYTEST_PROGRESS.match(s)
        if m:
            seen = True
            passed += m.group(1).count(".")
            failed += m.group(1).count("F") + m.group(1).count("E")
    return (passed, failed) if seen else (None, None)


def _block_pytest(lines, max_lines):
    head = _first(lines, re.compile(r"=+ (?:FAILURES|ERRORS) =+$"))
    if head is not None:
        case = next((i for i in range(head + 1, len(lines)) if PYTEST_CASE.match(lines[i])), None)
        if case is not None:
            return _trim(_until(lines, case, lambda ln: PYTEST_CASE.match(ln) or PYTEST_SECTION.match(ln)), max_lines)
    return _traceback(lines, max_lines)


def _count_cargo(lines):
    results = [m for ln in lines for m in [CARGO_TEST_RESULT.match(ln)] if m]
    if results:
        return sum(int(m.group(1)) for m in results), sum(int(m.group(2)) for m in results)
    tests = [m.group(1) for ln in lines for m in [CARGO_TEST_LINE.match(ln)] if m]
    return (tests.count("ok"), tests.count("FAILED")) if tests else (None, None)


def _block_cargo(lines, max_lines):
    i = _first(lines, re.compile(r"---- .* stdout ----$"))
    if i is not None:
        return _trim(_until(lines, i, lambda ln: ln.startswith(("---- ", "failures:", "test result:"))), max_lines)
    i = _first(lines, CARGO_ERROR)
    if i is not None:  # a compile error: its lines run to the next blank line
        return _trim(_until(lines, i, lambda ln: not ln.strip()), max_lines)
    return _traceback(lines, max_lines)


def _count_go(lines):
    passed = sum(1 for ln in lines if ln.startswith("--- PASS:"))
    failed = sum(1 for ln in lines if ln.startswith("--- FAIL:"))
    return (passed, failed) if passed or failed else (None, None)


def _block_go(lines, max_lines):
    for i, ln in enumerate(lines):
        m = re.match(r"--- FAIL: (\S+)", ln)
        if m:
            start = i
            for k in range(i - 1, -1, -1):
                if lines[k].startswith("--- "):
                    break
                if lines[k].startswith("=== RUN") and lines[k].split()[-1:] == [m.group(1)]:
                    start = k
                    break
            end = i + 1
            while end < len(lines) and lines[end].startswith((" ", "\t")):
                end += 1
            return _trim(lines[start:end], max_lines)
    i = _first(lines, re.compile(r"# \S"))  # a build failure: the compiler's lines, up to the package's FAIL line
    if i is not None and any(GO_LOAD.search(ln) for ln in lines):
        return _trim(_until(lines, i, lambda ln: ln.startswith("FAIL")), max_lines)
    return _traceback(lines, max_lines)


def _count_js(counts_rx):
    def count(lines):
        counts = next((ln for ln in lines if counts_rx.match(ln)), "")
        return red_run_count(counts, "passed"), red_run_count(counts, "failed")

    return count


def _block_jest(lines, max_lines):
    heading = re.compile(r"\s*● (?!Console\b)")
    i = _first(lines, heading)
    if i is not None:
        stop = lambda ln: bool(re.match(r"\s*● ", ln) or re.match(r"Test Suites:|Tests:|Summary of all failing tests", ln))  # noqa: E731
        return _trim(_until(lines, i, stop), max_lines)
    return _traceback(lines, max_lines)


def _block_vitest(lines, max_lines):
    i = _first(lines, re.compile(r"\s*FAIL\s+\S"))
    if i is not None:
        stop = lambda ln: ln.startswith("⎯") or bool(re.match(r"\s*FAIL\s+\S", ln) or re.match(r"\s*Test Files\b", ln))  # noqa: E731
        return _trim(_until(lines, i, stop), max_lines)
    return _traceback(lines, max_lines)


def _count_bats(lines):
    ok = sum(1 for ln in lines if re.match(r"ok \d+ ", ln) or re.match(r"\s*✓ ", ln))
    bad = sum(1 for ln in lines if re.match(r"not ok \d+ ", ln) or re.match(r"\s*✗ ", ln))
    if ok or bad:
        return ok, bad
    m = next((BATS_SUMMARY.search(ln) for ln in lines if BATS_SUMMARY.search(ln)), None)
    return (int(m.group(1)) - int(m.group(2)), int(m.group(2))) if m else (None, None)


def _block_bats(lines, max_lines):
    for i, ln in enumerate(lines):
        if re.match(r"not ok \d+ ", ln):
            end = i + 1
            while end < len(lines) and lines[end].startswith("#"):
                end += 1
            return _trim(lines[i:end], max_lines)
        if re.match(r"\s*✗ ", ln):
            end = i + 1
            while end < len(lines) and lines[end].startswith((" ", "\t")) and lines[end].strip() and not re.match(r"\s*[✓✗] ", lines[end]):
                end += 1
            return _trim(lines[i:end], max_lines)
    return _traceback(lines, max_lines)


def _detect(lines):
    """The runner name whose signature line shows in the output, else None (the order of `classify_red_run`)."""
    if any(SUMMARY_HEADER.match(ln) or COUNTS_LINE.match(ln) or PYTEST_STRONG.match(ln.strip()) for ln in lines):
        return "pytest"
    for name, sig in (("cargo", CARGO_LINE), ("go", GO_LINE), ("jest", JEST_COUNTS), ("vitest", VITEST_COUNTS), ("bats", BATS_LINE)):
        if any(sig.match(ln) for ln in lines):
            return name
    if any(PYTEST_WEAK.match(ln.strip()) for ln in lines):
        return "pytest"
    return None


READERS = {
    "pytest": (_count_pytest, _block_pytest),
    "cargo": (_count_cargo, _block_cargo),
    "go": (_count_go, _block_go),
    "jest": (_count_js(JEST_COUNTS), _block_jest),
    "vitest": (_count_js(VITEST_COUNTS), _block_vitest),
    "bats": (_count_bats, _block_bats),
}


def read_run(out: str, pattern=None, max_lines: int = 40) -> RunRead:
    """Read a run's pass and fail counts and its first error block (at most `max_lines` lines).

    The built-in runner whose signature shows reads the output. Output no runner reads (runner None) is read
    through `pattern`, a project's `[red_run] pattern` (a regex string or compiled): the block starts at the
    first line it matches; with no pattern, or one that matches nothing or is not a valid regex, the block is
    the last `max_lines` lines. A known runner whose output holds no error block gets that tail too.
    """
    lines = [ln.rstrip() for ln in out.split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    name = _detect(lines)
    passed = failed = None
    block = []
    if name:
        count, find = READERS[name]
        passed, failed = count(lines)
        block = find(lines, max_lines)
    else:
        try:
            rx = re.compile(pattern, re.MULTILINE) if isinstance(pattern, str) and pattern else pattern
        except re.error:
            rx = None
        found = rx.search("\n".join(lines)) if rx is not None else None
        if found:
            start = "\n".join(lines).count("\n", 0, found.start())
            block = _trim(lines[start:], max_lines)
    is_tail = not block
    if is_tail:
        block = lines[-max_lines:] if max_lines > 0 else []
    return RunRead(name, passed, failed, block, is_tail)


GO_OK_LINE = re.compile(r"ok  \t")
GO_FAIL_PKG = re.compile(r"FAIL\t")
GO_PANIC = re.compile(r"panic: ")
GO_GOROUTINE = re.compile(r"goroutine \d+ \[")
GO_FAIL_LINE = re.compile(r"\s*--- FAIL")
MAKE_ERROR = re.compile(r"make(?:\[\d+\])?: \*\*\* (?:.*\bError \d+|No rule to make target\b.*)")


def run_is_green(out: str, full_flags: bool = False, pattern=None) -> bool:
    """True when a run is no red run and its runner profile shows no failure.

    A runner that prints counts (pytest, cargo, jest, vitest, bats, go -v) needs `0 failed` and at least one passed test:
    `0 passed` and `no tests ran` are not green. Go without `-v` prints no counts: it is green with an `ok  \\t` line and no
    `--- FAIL:`, `FAIL\\t` or build-failure line. Output no profile reads is green only under a project `[red_run] pattern`
    (`pattern()` loads it) that matches nothing in it, with no load, build or setup marker of any runner showing.
    """
    if classify_red_run(out, full_flags, pattern) is None:
        return False
    read = read_run(out)
    lines = [ln.rstrip() for ln in out.split("\n")]
    if any(MAKE_ERROR.match(ln) for ln in lines):
        return False
    if read.runner is None:
        rx = pattern() if pattern else None
        return rx is not None and custom_load_marker(lines) is None and rx.search(out) is None
    if RED_RUN_LOAD in (classify_red_run(out, full_flags, pattern) or ""):
        return False  # a suite that failed to load or build, whatever counts the rest of the run printed
    if read.runner == "go" and any(GO_FAIL_PKG.match(ln) for ln in lines):
        return False
    if read.runner == "go" and any(GO_PANIC.match(ln) for ln in lines) and any(GO_GOROUTINE.match(ln) or GO_FAIL_LINE.match(ln) for ln in lines):
        return False  # a real panic: its `goroutine N [` trace or a `--- FAIL` line; a bare printed `panic:` stays green
    if read.failed is None:
        return read.runner == "go" and any(GO_OK_LINE.match(ln) for ln in lines)
    return read.failed == 0 and bool(read.passed)
