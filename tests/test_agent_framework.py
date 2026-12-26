"""Unified Framework (BU-01) checks for the Supespec Agent Bundle (spec 011).

Asserts the shared foundation the nine agent files are drafted against:
the rubric (Rubric As A Durable File, FR-017), the Handoff Contract (Unified
Handoff Contract, FR-018), the Safety Core Block (Inline Safety Core, FR-003),
the Agent Contract data file and the seven templates (Report Through
Templates, FR-009). Where the spec holds the canonical table or text, this
file reads the spec instead of copying it, so the two cannot drift apart.

The three negative controls the spec names (an empty rubric, a nameless
rubric row, a translation naming a missing field) run against mutated copies
of the real files, through the same checks the positive tests use.

Rubric citations resolve against the best-practices doctrine directory when
it is present (`SUPESPEC_BEST_PRACTICES_DIR`, else the `super-doctrine`
checkout beside this repository); when it is absent only the citation format
is checked and a warning says so. Nothing here skips.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import warnings
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "supespec"
REF = PLUGIN / "reference"
TEMPLATES = PLUGIN / "templates"
AGENTS = PLUGIN / "agents"
SPEC = ROOT / "specs" / "011-supespec-agent-bundle" / "spec.md"

RUBRIC = REF / "agent-rubric.md"
HANDOFF = REF / "handoff-contract.md"
CONTRACT = REF / "agent-contract.json"
SAFETY_CORE = REF / "blocks" / "safety-core.md"
CTX7 = REF / "blocks" / "ctx7-chain.md"

REPORT_KINDS = ("implement", "review", "research", "diagnose", "plan", "orchestrate")
GIT_STATE_KINDS = ("implement", "review", "diagnose", "orchestrate")
STATUSES = ("DONE", "DONE_WITH_CONCERNS", "BLOCKED", "NEEDS_CONTEXT")
STATUS_LINE = "Status: " + "|".join(STATUSES)
VERDICTS = ("approve", "approve with fixes", "reject")
HANDOFF_FIELDS = (
    "Objective", "Task", "Files", "Interfaces", "Steps", "Check command", "Tier",
    "Source", "Worktree path", "Report path", "Cause",
)
HANDOFF_HEADER_FIELDS = {"Handoff", "Objective", "Source", "Worktree path", "Report path"}
HANDOFF_BODY_FIELDS = {"Tier", "Files", "Steps", "Check command"}
MAX_TEMPLATE_LINES = 40
RUBRIC_ROW_COUNT = 39
RUBRIC_HEADER = ["#", "Name", "Citation", "Concept", "Applies to", "Kind", "Tier", "Check"]
HANDOFF_HEADER = [
    "Producer", "Output template", "Producer fields", "Consumer",
    "Consumer template", "Consumer fields", "Rule",
]
KIND_RE = re.compile(
    r"^(?:auto:(?P<auto>[a-z0-9-]+(?:,[a-z0-9-]+)*)"
    r"|grep:`(?P<cmd>[^`]+)` (?P<pass>empty|nonempty)"
    r"|judgment)$"
)
CITATION_RE = re.compile(r"^(?P<file>best-practices-[a-z-]+\.md)#(?P<anchor>[a-z0-9-]+)$")
# Claude Code's Write tool refuses a subagent write to these basenames.
GUARDED_BASENAME = re.compile(r"^(?:report|summary|findings|analysis).*\.md$", re.I)
TEMPLATE_READ_PATH = re.compile(
    r"^report-(?:implement|review|research|diagnose|plan|orchestrate|\*|<kind>)\.md$"
)
GUARD_WORDS = ("report", "summary", "findings", "analysis")
MIN_PHRASES, MIN_PHRASE_CHARS = 3, 5
# Home-directory markers, assembled so this file holds none of them literally.
HOME_MARKERS = ("~" + "/", "$" + "HOME", "/" + "home/")


# --- markdown helpers -------------------------------------------------------


def split_row(line: str) -> list[str]:
    cells = re.split(r"(?<!\\)\|", line.strip())
    return [c.strip().replace("\\|", "|") for c in cells[1:-1]]


def tables(text: str):
    """Yield (header, rows) for every markdown table in text."""
    lines = text.splitlines()
    sep = re.compile(r"^\s*\|(?:\s*:?-+:?\s*\|)+\s*$")
    i = 0
    while i < len(lines) - 1:
        if lines[i].lstrip().startswith("|") and sep.match(lines[i + 1]):
            header = split_row(lines[i])
            rows = []
            i += 2
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(split_row(lines[i]))
                i += 1
            yield header, rows
        else:
            i += 1


def table_with_header(text: str, header: list[str]) -> list[list[str]]:
    for found, rows in tables(text):
        if found == header:
            return rows
    return []


def section(text: str, heading: str) -> str:
    """Text under `heading` up to the next heading of the same or higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    out, inside = [], False
    for line in text.splitlines():
        m = re.match(r"^(#+) ", line)
        if inside and m and len(m.group(1)) <= level:
            break
        if inside:
            out.append(line)
        elif line.startswith(heading):
            inside = True
    return "\n".join(out)


def fenced_blocks(text: str) -> list[list[str]]:
    blocks, current = [], None
    for line in text.splitlines():
        if line.startswith("```"):
            if current is None:
                current = []
            else:
                blocks.append(current)
                current = None
        elif current is not None:
            current.append(line)
    return blocks


def backticked(cell: str) -> list[str]:
    return re.findall(r"`([^`]+)`", cell)


def has_field(text: str, field: str) -> bool:
    """A field is a `Name:` line, a `**Name:**` line, a `## Name` heading or a table header cell."""
    f = re.escape(field)
    if re.search(rf"^(?:{f}:|\*\*{f}:\*\*|#+ {f}(?:\s|$))", text, re.M):
        return True
    return any(field in header for header, _ in tables(text))


def normalise(text: str) -> str:
    """Phrase matching form: lower case, backticks removed, escaped pipes unescaped."""
    return text.replace("`", "").replace("\\|", "|").lower()


# --- spec readers -----------------------------------------------------------


def spec_text() -> str:
    return SPEC.read_text(encoding="utf-8")


def spec_safety_core() -> str:
    body = section(spec_text(), "### Safety Core Block")
    lines = [ln[2:] for ln in body.splitlines() if ln.startswith("> ")]
    return "\n".join(lines) + "\n"


def spec_named_checks() -> dict[str, dict[str, str]]:
    """Script name to {check name: tier} from the spec's Named Checks table."""
    checks: dict[str, dict[str, str]] = {}
    script = ""
    for _, rows in tables(section(spec_text(), "### Named Checks")):
        for row in rows:
            script = row[0] or script
            for name in re.findall(r"`([a-z0-9-]+)`", row[1]):
                checks.setdefault(script, {})[name] = row[2]
    return checks


def spec_agent_contract() -> dict[str, dict]:
    agents = {}
    for header, rows in tables(section(spec_text(), "### Agent Contract")):
        if header[0] != "Agent":
            continue
        for row in rows:
            turns = re.search(r"maxTurns (\d+)", row[1])
            agents[row[0]] = {
                "omitClaudeMd": row[2] == "true",
                "tools": row[3].split(),
                "template": f"report-{row[4].split()[0]}.md",
                "words": int(row[5]),
                "maxTurns": int(turns.group(1)) if turns else None,
                "phrases_cell": row[6],
            }
    return agents


def spec_status_actions() -> dict[str, str]:
    for header, rows in tables(section(spec_text(), "### Handoff Contract")):
        for row in rows:
            if row[0] == "any agent":
                pairs = (part.split(": ", 1) for part in row[3].split("; "))
                return {status: action for status, action in pairs}
    return {}


def known_checks() -> dict[str, str]:
    return {name: tier for names in spec_named_checks().values() for name, tier in names.items()}


def best_practices_dir() -> Path | None:
    env = os.environ.get("SUPESPEC_BEST_PRACTICES_DIR")
    if env:
        return Path(env)
    try:
        common = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    found = Path(common).parent.parent / "super-doctrine" / "CLAUDE" / "doctrine" / "best-practices"
    return found if found.is_dir() else None


# --- checks shared by positive tests and negative controls ------------------


def rubric_errors(text: str, checks: dict[str, str]) -> list[str]:
    rows = table_with_header(text, RUBRIC_HEADER)
    errors = []
    if len(rows) != RUBRIC_ROW_COUNT:
        errors.append(f"rubric has {len(rows)} rows, expected {RUBRIC_ROW_COUNT}")
    seen = set()
    for n, row in enumerate(rows, 1):
        if len(row) != len(RUBRIC_HEADER):
            errors.append(f"row {n}: {len(row)} cells, expected {len(RUBRIC_HEADER)}")
            continue
        cells = dict(zip(RUBRIC_HEADER, row))
        name = cells["Name"]
        if not name:
            errors.append(f"row {n}: no name")
        elif name in seen:
            errors.append(f"row {n}: duplicate name {name!r}")
        seen.add(name)
        for citation in cells["Citation"].split("; "):
            if not CITATION_RE.match(citation):
                errors.append(f"row {n}: citation {citation!r} is not best-practices-<file>.md#<anchor>")
        for col in ("Concept", "Applies to", "Check"):
            if not cells[col]:
                errors.append(f"row {n}: empty {col}")
        tier = cells["Tier"].split(" ")[0]
        if tier not in ("gate", "warn"):
            errors.append(f"row {n}: tier {cells['Tier']!r} is not gate or warn")
        kind = KIND_RE.match(cells["Kind"])
        if not kind:
            errors.append(f"row {n}: kind {cells['Kind']!r} is not auto:, grep: or judgment")
        elif kind.group("auto"):
            names = kind.group("auto").split(",")
            unknown = [c for c in names if c not in checks]
            errors.extend(f"row {n}: auto:{c} names no Named Check" for c in unknown)
            if not unknown:
                want = "gate" if any("gate" in checks[c] for c in names) else "warn"
                if tier != want:
                    errors.append(f"row {n}: tier {tier} but its checks make it {want}")
        elif kind.group("cmd") and "{agents}" not in kind.group("cmd"):
            errors.append(f"row {n}: grep command lacks the {{agents}} placeholder")
    return errors


def template_texts(cell: str, template_dir: Path) -> list[tuple[str, str | None]]:
    out = []
    for name in backticked(cell):
        if not name.endswith(".md"):
            continue
        matches = sorted(template_dir.glob(name))
        if not matches:
            out.append((name, None))
        out.extend((p.name, p.read_text(encoding="utf-8")) for p in matches)
    return out


def handoff_errors(text: str, template_dir: Path) -> list[str]:
    rows = table_with_header(text, HANDOFF_HEADER)
    errors = [] if rows else ["handoff contract has no translation rows"]
    for n, row in enumerate(rows, 1):
        if len(row) != len(HANDOFF_HEADER):
            errors.append(f"row {n}: {len(row)} cells, expected {len(HANDOFF_HEADER)}")
            continue
        cells = dict(zip(HANDOFF_HEADER, row))
        if not cells["Producer"] or not cells["Consumer"] or not cells["Rule"]:
            errors.append(f"row {n}: empty producer, consumer or rule")
        sides = []
        for side, tcol, fcol in (("producer", "Output template", "Producer fields"),
                                 ("consumer", "Consumer template", "Consumer fields")):
            if cells[tcol] != "-":
                sides.append((side, cells[tcol], cells[fcol]))
            elif cells[fcol] != "-":
                errors.append(f"row {n}: {side} fields given without a {side} template")
        for side, tcell, fcell in sides:
            found = template_texts(tcell, template_dir)
            fields = backticked(fcell)
            if not found:
                errors.append(f"row {n}: {side} names no template")
            if not fields:
                errors.append(f"row {n}: {side} names no field")
            for tname, ttext in found:
                if ttext is None:
                    errors.append(f"row {n}: {side} template {tname} does not exist")
                    continue
                for field in fields:
                    if not has_field(ttext, field):
                        errors.append(f"row {n}: {side} field `{field}` not in {tname}")
    return errors


def orchestrator_filled(text: str) -> set[str]:
    line = next((ln for ln in text.splitlines() if "orchestrator fills" in ln.lower()), "")
    return set(backticked(line))


def dispatch_coverage_errors(text: str) -> list[str]:
    """Each row that dispatches an executor or reviewer fills every Task Handoff field."""
    filled = orchestrator_filled(text)
    errors = [] if filled else ["no 'orchestrator fills' line"]
    for n, row in enumerate(table_with_header(text, HANDOFF_HEADER), 1):
        cells = dict(zip(HANDOFF_HEADER, row))
        if "task-handoff.md" not in cells["Consumer template"]:
            continue
        if not re.search(r"executor|reviewer", cells["Consumer"]):
            continue
        names = set(backticked(cells["Consumer fields"])) | filled
        need = HANDOFF_HEADER_FIELDS | ({"Task"} if "Task" in names else HANDOFF_BODY_FIELDS)
        missing = sorted(need - names)
        if missing:
            errors.append(f"row {n}: no source for handoff fields {missing}")
    return errors


# --- rubric -------------------------------------------------------------------


def test_rubric_has_39_named_rows_each_with_a_kind():
    assert rubric_errors(RUBRIC.read_text(encoding="utf-8"), known_checks()) == []


def test_rubric_cites_every_validate_agents_check():
    cited = set()
    for row in table_with_header(RUBRIC.read_text(encoding="utf-8"), RUBRIC_HEADER):
        kind = KIND_RE.match(row[5])
        if kind and kind.group("auto"):
            cited.update(kind.group("auto").split(","))
    missing = set(spec_named_checks()["validate-agents"]) - cited
    assert not missing, f"validate-agents checks no rubric row cites: {sorted(missing)}"


def test_rubric_grep_rows_run_without_a_usage_error():
    bad = []
    for row in table_with_header(RUBRIC.read_text(encoding="utf-8"), RUBRIC_HEADER):
        kind = KIND_RE.match(row[5])
        if kind and kind.group("cmd"):
            cmd = kind.group("cmd").replace("{agents}", str(AGENTS))
            run = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=30)
            if run.returncode not in (0, 1):
                bad.append(f"row {row[0]}: exit {run.returncode}: {run.stderr.strip()[:120]}")
    assert not bad, bad


def test_rubric_citations_resolve():
    doctrine = best_practices_dir()
    if doctrine is None:
        warnings.warn("best-practices directory not found: citation anchors checked for format only")
        return
    dead = []
    for row in table_with_header(RUBRIC.read_text(encoding="utf-8"), RUBRIC_HEADER):
        for citation in row[2].split("; "):
            m = CITATION_RE.match(citation)
            target = doctrine / m.group("file") if m else None
            if not m or not target.is_file() or f'id="{m.group("anchor")}"' not in target.read_text(encoding="utf-8"):
                dead.append(f"row {row[0]}: {citation}")
    assert not dead, dead


def test_rubric_check_fails_on_empty_rubric():
    errors = rubric_errors("", known_checks())
    assert any("expected 39" in e for e in errors), errors


def test_rubric_check_fails_on_nameless_row():
    lines = RUBRIC.read_text(encoding="utf-8").splitlines()
    i = next(k for k, ln in enumerate(lines) if ln.startswith("| 1 |"))
    cells = split_row(lines[i])
    cells[1] = ""
    lines[i] = "| " + " | ".join(cells) + " |"
    errors = rubric_errors("\n".join(lines), known_checks())
    assert "row 1: no name" in errors, errors


# --- handoff contract ---------------------------------------------------------


def test_every_handoff_row_names_existing_templates_and_fields():
    assert handoff_errors(HANDOFF.read_text(encoding="utf-8"), TEMPLATES) == []


def test_every_dispatching_row_fills_the_whole_task_handoff():
    assert dispatch_coverage_errors(HANDOFF.read_text(encoding="utf-8")) == []


def test_every_contract_agent_produces_a_handoff_row():
    rows = table_with_header(HANDOFF.read_text(encoding="utf-8"), HANDOFF_HEADER)
    producers = " ".join(row[0] for row in rows)
    agents = json.loads(CONTRACT.read_text(encoding="utf-8"))["agents"]
    missing = [a for a in agents if a not in producers]
    assert not missing, f"agents whose output feeds no consumer: {missing}"


def test_status_to_next_action_follows_the_spec():
    rows = table_with_header(HANDOFF.read_text(encoding="utf-8"), ["Status", "Next action"])
    actions = {r[0].strip("`"): r[1].lower() for r in rows}
    assert sorted(actions) == sorted(STATUSES)
    for status, spec_action in spec_status_actions().items():
        words = re.findall(r"[a-z][a-z-]{3,}", spec_action.lower())
        missing = [w for w in words if w not in actions[status]]
        assert not missing, f"{status} action lacks the spec's {missing}"


def test_every_verdict_has_a_next_action():
    rows = table_with_header(HANDOFF.read_text(encoding="utf-8"), ["Verdict", "Next action"])
    assert sorted(r[0].strip("`") for r in rows) == sorted(VERDICTS)
    assert all(r[1] for r in rows)


def test_handoff_check_fails_on_translation_naming_missing_field():
    lines = HANDOFF.read_text(encoding="utf-8").splitlines()
    i = next(k for k, ln in enumerate(lines) if split_row(ln) == HANDOFF_HEADER) + 2
    cells = split_row(lines[i])
    cells[HANDOFF_HEADER.index("Consumer fields")] = "`No Such Field`"
    lines[i] = "| " + " | ".join(cells) + " |"
    errors = handoff_errors("\n".join(lines), TEMPLATES)
    assert any("`No Such Field` not in" in e for e in errors), errors


def test_report_paths_avoid_the_write_guard_basenames():
    handoff = (TEMPLATES / "task-handoff.md").read_text(encoding="utf-8")
    report_line = next(ln for ln in handoff.splitlines() if ln.startswith("Report path:"))
    assert all(w in report_line for w in GUARD_WORDS), report_line
    contract = HANDOFF.read_text(encoding="utf-8")
    assert any("basename" in ln and all(w in ln for w in GUARD_WORDS) for ln in contract.splitlines())
    files = [RUBRIC, HANDOFF, *TEMPLATES.glob("*.md")]
    hits = []
    for f in files:
        for token in backticked(f.read_text(encoding="utf-8")):
            base = token.rstrip("/").split("/")[-1].split(" ")[-1]
            if GUARDED_BASENAME.match(base) and not TEMPLATE_READ_PATH.match(base):
                hits.append(f"{f.name}: {token}")
    assert not hits, hits


# --- blocks and contract ------------------------------------------------------


def test_safety_core_file_equals_spec_block():
    text = SAFETY_CORE.read_text(encoding="utf-8")
    assert text == spec_safety_core()
    # the six lines of Super-doctrine's marked block, then Supespec's five
    assert text.count("\n- ") == 11 and not text.startswith(">")


def test_ctx7_block_is_one_paragraph_read_on_failure_by_both_ctx7_agents():
    text = CTX7.read_text(encoding="utf-8")
    assert text.strip() and "\n\n" not in text.strip()
    assert "ctx7 library" in text and "ctx7 docs" in text
    head = text.strip().split(". ", 1)[0] + "."
    pointer = "On a `ctx7` failure, read `${CLAUDE_PLUGIN_ROOT}/reference/blocks/ctx7-chain.md` first."
    for agent in ("lookup-haiku", "researcher-sonnet"):
        body = (AGENTS / f"{agent}.md").read_text(encoding="utf-8")
        assert f"{head} {pointer}" in body, agent  # the happy path and the pointer stay; the failure chain is read on demand
        assert text.strip() not in body and "Monthly quota reached" not in body, agent


def test_contract_lists_the_nine_agents_as_the_spec_table_does():
    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))["agents"]
    expected = spec_agent_contract()
    assert len(expected) == 9
    assert sorted(contract) == sorted(expected)
    assert sorted(contract) == sorted(p.stem for p in AGENTS.glob("*.md"))
    for name, want in expected.items():
        got = contract[name]
        assert not {"model", "effort"} & set(got), f"{name}: model and effort live in the map"
        for key in ("omitClaudeMd", "tools", "template", "words", "maxTurns"):
            assert got[key] == want[key], f"{name}.{key}: {got[key]!r} != {want[key]!r}"
        assert (TEMPLATES / got["template"]).is_file(), name
    assert contract["auditor-opus"]["root_cause_template"] == "task-handoff.md"
    # operator, 2026-12-22: Haiku always compacts at 100K (needs Claude Code 2.1.296)
    windows = {name: row["autoCompactWindow"] for name, row in contract.items() if "autoCompactWindow" in row}
    assert windows == {"executor-haiku": 100000, "lookup-haiku": 100000}
    for name in windows:
        front = (AGENTS / f"{name}.md").read_text(encoding="utf-8").split("\n---\n", 1)[0]
        assert "autoCompactWindow: 100000" in front.splitlines(), name


def test_contract_phrases_come_from_the_spec_phrase_column():
    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))["agents"]
    expected = spec_agent_contract()
    for name, got in contract.items():
        phrases = got["phrases"]
        assert len(phrases) >= MIN_PHRASES, f"{name}: {len(phrases)} phrases"
        cell = normalise(expected[name]["phrases_cell"])
        for phrase in phrases:
            assert len(phrase) >= MIN_PHRASE_CHARS, f"{name}: phrase {phrase!r} too short"
            assert normalise(phrase) in cell, f"{name}: phrase {phrase!r} not in the spec's phrase column"
        if "inherits" in got:
            assert got["inherits"] in contract and got["inherits"] in expected[name]["phrases_cell"], name


# --- templates ----------------------------------------------------------------


def evidence_errors(text: str, kind: str) -> list[str]:
    blocks = fenced_blocks(section(text, "## Evidence"))
    errors = [] if blocks else ["no fenced block under ## Evidence"]
    for b, block in enumerate(blocks, 1):
        if not block or not block[0].startswith("$ "):
            errors.append(f"block {b} does not open with a `$ <command>` line")
        for k, line in enumerate(block):
            if line.startswith("$ ") and (k + 1 == len(block) or block[k + 1].startswith("$ ")):
                errors.append(f"block {b}: `{line}` has no output line")
    if kind in GIT_STATE_KINDS and blocks:
        for label, block in (("first", blocks[0]), ("last", blocks[-1])):
            for cmd in ("$ git status --short", "$ git log --oneline -3"):
                if cmd not in block:
                    errors.append(f"{label} evidence block lacks `{cmd}`")
    return errors


def table_headers(text: str) -> list[list[str]]:
    return [header for header, _ in tables(text)]


@pytest.mark.parametrize("kind", REPORT_KINDS)
def test_report_template_holds_its_fields(kind):
    text = (TEMPLATES / f"report-{kind}.md").read_text(encoding="utf-8")
    lines = text.splitlines()
    assert len(lines) <= MAX_TEMPLATE_LINES, f"{len(lines)} lines"
    assert lines[0] == STATUS_LINE
    assert lines[1] == f"Kind: {kind}"
    assert lines[-1] == "Report: <repo-relative path>"
    assert evidence_errors(text, kind) == []
    headers = table_headers(text)
    if kind == "review":
        assert "Verdict: " + "|".join(VERDICTS) in lines
        assert any(ln.startswith("Counts: ") for ln in lines)
        assert any({"Severity", "Finding", "File:line", "Reproduce", "Fix"} <= set(h) for h in headers)
        assert any({"Attack", "Result"} <= set(h) for h in headers)
    if kind == "diagnose":
        assert "Cause: proven|unproven" in lines
    if kind == "plan":
        assert any(ln.startswith("Size: ") for ln in lines)
    if kind == "research":
        assert any({"Claim", "Source", "Kind", "Status"} <= set(h) for h in headers)


def test_task_handoff_template_holds_its_fields():
    text = (TEMPLATES / "task-handoff.md").read_text(encoding="utf-8")
    lines = text.splitlines()
    assert len(lines) <= MAX_TEMPLATE_LINES, f"{len(lines)} lines"
    assert lines[0] == "Handoff: <task name>"
    assert not any(ln.startswith(("Status:", "Report:")) for ln in lines)
    missing = [f for f in HANDOFF_FIELDS if not has_field(text, f)]
    assert not missing, missing
    # base freshness: the controller writes the integration sha into the Worktree line; the executor checks it before the suite
    # the Worktree line holds placeholders only, so filling it leaves a value validate-report parses; the check sits in a standing line
    worktree = next(ln for ln in lines if ln.startswith("Worktree path:"))
    assert worktree == "Worktree path: <absolute path> at base <integration sha>", worktree
    preflight = next(ln for ln in lines if ln.startswith("Preflight:"))
    assert "pwd equals the Worktree path" in preflight and "git merge-base --is-ancestor <sha> HEAD" in preflight and "NEEDS_CONTEXT" in preflight, preflight
    assert "<absolute path>" not in preflight and not (preflight.startswith("Preflight: <") and preflight.endswith(">"))
    # containment: each handoff names its scratch directory and the TMPDIR and basetemp the suites use
    assert has_field(text, "Scratch")
    scratch = next(ln for ln in lines if ln.startswith("Scratch:"))
    assert scratch.startswith("Scratch: .scratch/<task>/") and "TMPDIR" in scratch and "--basetemp" in scratch, scratch
    # git ignores a relative GIT_CEILING_DIRECTORIES, so the line says the directory is used as an absolute path
    assert "Worktree path" in scratch and "<it> is its absolute path" in scratch and "GIT_CEILING_DIRECTORIES=<it>" in scratch, scratch


def test_task_handoff_template_has_one_never_blocking_checkpoint_line():
    lines = (TEMPLATES / "task-handoff.md").read_text(encoding="utf-8").splitlines()
    assert len(lines) <= MAX_TEMPLATE_LINES, f"{len(lines)} lines"
    found = [ln for ln in lines if ln.startswith("Checkpoint:")]
    assert len(found) == 1, found
    line = found[0]
    assert "Rulings needed:" in line and "min_saving_pct" in line and "build anyway" in line
    assert "top callers' share" in line and "expected speedup" in line
    for boundary in ("try/except", "try/catch", "defer/recover", "`?`/Result"):
        assert boundary in line, boundary
    assert "unless the brief says so" in line
    # generic: the line names no language or runner beyond the boundary list
    for word in ("pytest", "python", "npm", "cargo", "go test", "jest", "make "):
        assert word not in line.lower(), word
    # the standing checkpoint-commit sentence stays its own line
    assert "Checkpoint commits on the task branch are allowed and expected." in lines


def test_handoff_contract_names_the_checkpoint_line_and_its_route():
    contract = (PLUGIN / "reference" / "handoff-contract.md").read_text(encoding="utf-8")
    sentences = [s for s in re.split(r"(?<=\.) ", contract) if "`Checkpoint:`" in s]
    assert len(sentences) == 1, sentences
    assert "`Rulings needed:`" in sentences[0] and "min_saving_pct" in sentences[0]


def test_prose_rules_the_final_review_found_unguarded_are_pinned():
    # Each phrase was deleted with every gate green (final branch review of 0.4.0, mutants A14, A18, A20, A21).
    template = (TEMPLATES / "task-handoff.md").read_text(encoding="utf-8")
    protocol = (PLUGIN / "reference" / "review-protocol.md").read_text(encoding="utf-8")
    assert "Re-plan only for plan-only blockers" in protocol
    bridge = FLOW_BRIDGE.read_text(encoding="utf-8")
    assert "a known-cause fix at a single site" in bridge
    contract = (PLUGIN / "reference" / "handoff-contract.md").read_text(encoding="utf-8")
    assert "copies Worktree path and any Project rules from the failed handoff" in contract
    auditor = (AGENTS / "auditor-opus.md").read_text(encoding="utf-8")
    haiku = (AGENTS / "executor-haiku.md").read_text(encoding="utf-8")
    assert "add nothing unasked;" in haiku and "reference/orchkit-handling.md" in haiku
    assert "TaskStop only a child you dispatched" in (AGENTS / "orchestrator-sonnet.md").read_text(encoding="utf-8")
    assert "Source, Tier, Worktree path, Project rules: from the failed handoff" in (REF / "root-cause-mode.md").read_text(encoding="utf-8")
    assert "Root-cause mode: write only a Task Handoff" in auditor and "root-cause-mode.md" in auditor


def test_exactly_seven_templates():
    names = sorted(p.name for p in TEMPLATES.glob("*.md"))
    assert names == sorted([f"report-{k}.md" for k in REPORT_KINDS] + ["task-handoff.md"])


def test_framework_files_hold_no_home_paths():
    files = [RUBRIC, HANDOFF, CONTRACT, SAFETY_CORE, CTX7, *TEMPLATES.glob("*.md")]
    # the safety block's marked part is Super-doctrine's text and names ~/.claude; Supespec's lines after it are checked
    hits = [(f.name, m) for f in files for m in HOME_MARKERS
            if m in f.read_text(encoding="utf-8").split("<!-- safety-core:end -->")[-1]]
    assert not hits, hits


PLANNING_RULES = REF / "planning-rules.md"
FLOW_BRIDGE = PLUGIN / "skills" / "flow" / "bridge.md"
PLANNING_RULE_SECTIONS = ("Tier Line Per Task", "Routing (supespec)", "Scripted Plan Check Criteria")
PLANNING_RULE_BANNED = ("Invented Items", "tick", "verbatim", "5 rounds", "planner")
PLANNING_RULE_PATH = re.compile(r"\b[\w-]+(?:/[\w.-]+)+\.(?:md|json|py)\b")


def test_planning_rules_exists_and_is_short():
    assert PLANNING_RULES.is_file()
    text = PLANNING_RULES.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert len(lines) <= 47, f"{len(lines)} lines"  # 44 before the 0.6.1 Depends and importer rules; 45 in 0.11.0; 47 for the go, rust and js importer forms
    # a reflow to long lines would hide growth from the line count: the width and the bytes are pinned too
    assert max(len(ln) for ln in lines) <= 135, f"a line is {max(len(ln) for ln in lines)} columns wide"
    assert len(text.encode("utf-8")) <= 5020, f"{len(text.encode('utf-8'))} bytes"  # 4,570 in 0.6.1; 0.6.2 adds the seam and secret-file rules (4,569 + 109); 0.11.0 raises it to 4,836 for guard-test discovery and falsifiable acceptance, then to 4,981 for the go, rust and js importer forms, then to 5,020 for the Carry-over clause (0.13.0)
    assert "pre-existing failure" in " ".join(text.split())  # rule 22: the test writer lists each one for the controller's ruling
    bridge = FLOW_BRIDGE.read_text(encoding="utf-8")
    missing = [s for s in PLANNING_RULE_SECTIONS if s not in text or s not in bridge]
    assert not missing, missing
    gone = [p for p in PLANNING_RULE_PATH.findall(text) if not (PLUGIN / p).is_file()]
    assert not gone, gone


def test_bridge_warns_against_subagent_stream_orchestrators_and_points_to_main_sessions():
    # 0.11.0: a subagent stream re-writes its cache after every 5-minute idle (measured $3.25 of $6.31, reference/orchestrator-trial.md).
    # Branch review F7: the warning lives in bridge.md (on demand), not in planning-rules.md, which every planning round reads.
    flat = " ".join(FLOW_BRIDGE.read_text(encoding="utf-8").split())
    warn = flat.split("Stream warning: ")[1].split(" On the operator's answer")[0]
    assert "subagent" in warn and "stream" in warn and "5-minute" in warn and "$3.25 of a $6.31 run" in warn
    assert "separate main sessions" in warn and "reference/orchestrator-trial.md" in warn
    assert "$3.25 of $6.31" in (REF / "orchestrator-trial.md").read_text(encoding="utf-8")  # the figure is the trial file's own
    assert "separate main sessions" not in " ".join(PLANNING_RULES.read_text(encoding="utf-8").split())


def test_planning_rules_pin_each_seams_tests_and_name_a_secret_files_backup_exclusion():
    # 0.6.2 (pilot): 5 suite-fix merges and 27 stale pins at the branch suite; T7 wrote a token file no backup excluded
    text = PLANNING_RULES.read_text(encoding="utf-8")
    flat = " ".join(text.split())
    assert "tests that pin a changed behaviour in each seam the task changes" in flat and "changed-only suite per task" in flat
    assert "writes a secret or token file names its backup exclusion and the test for it" in flat
    assert len(text.encode("utf-8")) <= 4569 + 120 + 147 + 145 + 39, "approved growth over the 0.6.1 file: 120 bytes (0.6.2), 147 (0.11.0: guard-test discovery, falsifiable acceptance) and 145 (0.11.0: go, rust and js importer forms) and 39 (0.13.0: the Carry-over clause)"
    # guard-test discovery: the edited file's basename and headings, over every test dir, find the pins a full path misses
    rule18 = flat.split("18. ")[1].split(" 19. ")[0]
    assert "`git grep -l`" in rule18 and "basename" in rule18 and "headings" in rule18 and "every test dir" in rule18 and "guard test" in rule18, rule18
    # falsifiable acceptance: acceptance commands, not only named tests, fail with the behaviour removed and name a control case
    rule8 = flat.split("8. ")[1].split(" 9. ")[0]
    assert "acceptance command" in rule8 and "must fail if the behaviour" in rule8 and "control case" in rule8, rule8
    assert "acceptance command that passes with its behaviour removed" in flat


def test_planning_rules_drops_the_cycle_drivers():
    text = PLANNING_RULES.read_text(encoding="utf-8").lower()
    hits = [w for w in PLANNING_RULE_BANNED if w.lower() in text]
    assert not hits, hits


def test_orchestrator_names_seats_with_the_plugin_prefix_and_defers_the_full_suite():
    body = (AGENTS / "orchestrator-sonnet.md").read_text(encoding="utf-8")
    flat = " ".join(body.split())
    for seat in ("executor-sonnet", "executor-haiku", "executor-opus"):
        assert not re.search(rf"(?<!supespec:)(?<![\w-]){seat}(?![\w-])", flat), f"bare {seat}"
    assert "Gate: deferred-to-controller <cmd>" in flat and "one bounded wait" not in flat
    assert "rules on each pre-existing failure" not in flat and "for the controller's ruling" in flat


def _flat(agent):
    return " ".join((AGENTS / f"{agent}.md").read_text(encoding="utf-8").split())


def test_locked_test_build_lives_in_executor_sonnet_not_haiku():
    sonnet, haiku = _flat("executor-sonnet"), _flat("executor-haiku")
    assert "`Tests: locked <paths>`: implement until they pass" in sonnet
    assert "the second time any existing test breaks" in sonnet and "first conflict between a locked test and an existing one" not in haiku
    assert "locked" not in haiku.replace("Locked tests are never changed", "")
    assert "Stop on the first unexpected failure" in haiku
    assert "exact text" in haiku and "no code-writing judgment" in haiku


RED_RUN_SENTENCE = (
    'A `Red run` is pytest output run with `-rfE -vv -o addopts=""` (never `-q`), counts line included: assertion failures against stubs only; '
    "ImportError, NameError, AttributeError, SyntaxError, UnboundLocalError, collection errors do not count."
)
TEST_SEAT_POINTER = "${CLAUDE_PLUGIN_ROOT}/reference/test-seat.md"


def test_red_run_sentence_lives_in_the_test_seat_reference_and_both_executors_point_to_it():
    ref = " ".join((PLUGIN / "reference" / "test-seat.md").read_text(encoding="utf-8").split())
    assert RED_RUN_SENTENCE in ref
    for agent in ("executor-sonnet", "executor-opus"):
        flat = _flat(agent)
        assert TEST_SEAT_POINTER in flat, agent
        assert "pytest output run with" not in flat and "counts line included" not in flat, agent  # moved out of the standing body
        assert "`Red run`" in flat, agent
        # the read is triggered by a test seat or a Red run, in the one sentence that holds the pointer
        sentence = [ln for ln in (AGENTS / f"{agent}.md").read_text(encoding="utf-8").splitlines() if TEST_SEAT_POINTER in ln]
        assert len(sentence) == 1 and "Test seat or a `Red run`: read `" + TEST_SEAT_POINTER + "`" in sentence[0], agent


def test_executor_bodies_say_red_run_evidence_is_rfe_pytest_output_with_counts():
    ref = (PLUGIN / "reference" / "handoff-contract.md").read_text(encoding="utf-8")
    assert '`-rfE -vv -o addopts=""`' in ref and "counts line" in ref


def test_orchestrator_test_first_build_seat_is_sonnet_with_the_escalation_ladder():
    flat = _flat("orchestrator-sonnet")
    assert "reference/executor-routing.md`, first match wins" in flat
    assert "executor-haiku" not in flat and "executor-sonnet" not in flat  # the seats live in the one reference
    assert "then the debugger and root-cause rows" in " ".join(ROUTING_REF.read_text(encoding="utf-8").split())
    desc = lambda a: next(ln for ln in (AGENTS / f"{a}.md").read_text(encoding="utf-8").splitlines() if ln.startswith("description:"))
    assert len(desc("executor-haiku")) <= 88


def test_changelog_0_6_0_entry_has_no_stale_or_false_claims():
    entry = (PLUGIN / "CHANGELOG.md").read_text(encoding="utf-8").split("## 0.5.0")[0]
    assert "pending its own commit" not in entry and "stale until" not in entry
    assert "Nothing is registered unless you opt in" not in entry  # the hook is registered everywhere; only its activation is opt-in
    assert "12 lines and 1,200 characters" in entry  # the reply cap change reaches every agent


IMPORTER_GREP = r"""grep -rnE '(from|import) (src|tests)[.a-z_]*(\.<stem>\b| import (.*, )?<stem>\b)'"""


@pytest.mark.parametrize("line,hit", [
    ("from src.chat_client import send", True),
    ("from src import chat_client as lc", True),  # the pilot's Task 6 escape form
    ("from src import a, chat_client", True),
    ("from tests.chat_client import Recorder", True),
    ("from tests import chat_client", True),
    ("from src.discovery import chat_client", True),  # nested package: the pilot's T3 tests/test_ratelimit_http.py form
    ("from src.discovery.chat_client import send", True),
    ("    from src.a.b import x, chat_client", True),
    ("import src.chat_client", True),
    ("import src.discovery.chat_client as lc", True),
    ("from src.other import chat_client_two", False),
    ("from src import chat_client_two", False),
    ("import src.chat_client_two", False),
    ("import chat_client", False),
])
def test_the_importer_grep_finds_every_import_form_of_both_packages(tmp_path, line, hit):
    f = tmp_path / "t.py"
    f.write_text(line + "\n")
    cmd = IMPORTER_GREP.replace("<stem>", "chat_client").replace("grep -rnE ", "grep -E ")
    r = subprocess.run(["bash", "-c", f"{cmd} {f}"], capture_output=True, text=True)
    assert (r.returncode == 0) is hit, (line, r.stdout)


GO_IMPORTER_GREP = """grep -rn '/<dir>"'"""


def test_rule_18_go_importer_form_names_the_package_directory_not_the_file_stem(tmp_path):
    # Branch review F5: a Go import names the package directory (`example.com/m/greet`), never the file stem (`hello`)
    flat = " ".join(PLANNING_RULES.read_text(encoding="utf-8").split())
    rule18 = flat.split("18. ")[1].split(" 19. ")[0]
    assert f"Go `{GO_IMPORTER_GREP}` (<dir> = its dir)" in rule18, rule18
    assert """'/<stem>"'""" not in rule18
    (tmp_path / "greet").mkdir()
    (tmp_path / "cmd").mkdir()
    (tmp_path / "greet" / "hello.go").write_text("package greet\n", encoding="utf-8")
    (tmp_path / "cmd" / "main.go").write_text('package main\n\nimport "example.com/m/greet"\n', encoding="utf-8")
    found = subprocess.run(GO_IMPORTER_GREP.replace("<dir>", "greet"), shell=True, cwd=tmp_path, capture_output=True, text=True)
    assert found.returncode == 0 and "cmd/main.go" in found.stdout, found
    by_stem = subprocess.run(GO_IMPORTER_GREP.replace("<dir>", "hello"), shell=True, cwd=tmp_path, capture_output=True, text=True)
    assert by_stem.returncode == 1, by_stem  # the old form finds no importer of greet/hello.go


def test_contract_and_template_carry_the_0_6_1_pilot_rules():
    contract = " ".join(HANDOFF.read_text(encoding="utf-8").split())
    template = " ".join((TEMPLATES / "task-handoff.md").read_text(encoding="utf-8").split())
    # importers of a Files module join the verify set (the pilot's escapes); one grep covers both import forms and both packages
    for text in (contract, template, " ".join((PLUGIN / "reference" / "planning-rules.md").read_text(encoding="utf-8").split())):
        assert IMPORTER_GREP in text, text[:80]
    for text in (contract, template, " ".join((PLUGIN / "reference" / "planning-rules.md").read_text(encoding="utf-8").split())):
        assert "<stem> = file stem" in text, text[:60]  # not a dotted path: discovery.http_fetch finds nothing
    for text in (contract, template):
        assert "importing files" in text
    assert "verify set" in contract
    # Base advances to the end sha of a validated report's Commit range; Commit: none never advances it (re-check R2)
    assert "end sha of the last validated report's `Commit:` range" in contract and "`Commit: none` report never advances it" in contract
    # line 12 and line 13 agree: Base is filled on every seat round and required there (R3)
    assert "on every seat round, `Base`" in contract and "required on every seat round" in contract and "optional outside" not in contract
    # the Check command placeholder holds one backtick span, not a span inside a span (R4)
    check = next(ln for ln in (TEMPLATES / "task-handoff.md").read_text(encoding="utf-8").splitlines() if ln.startswith("Check command:"))
    assert check.count("`") == 2, check
    assert "(see writing-plans)" in " ".join(PLANNING_RULES.read_text(encoding="utf-8").split())  # rule 11's pointer, restored
    # a full suite runs in a clean worktree, never the live checkout (the pilot's 57 false reds)
    assert "full suite runs in a clean worktree, never in the live checkout" in contract
    assert "clean worktree" in template and "live checkout" in template
    # the final commit has a descriptive title; the controller squashes or renames WIP checkpoints at merge
    assert "descriptive title" in contract and "squashes or renames `WIP:` checkpoint commits at merge" in contract
    assert "descriptive title" in template and "WIP:" in template
    # fix seats take at most eight items (a ninth hit the 120-turn limit); the cap is stated in the contract and the routing's Fix rounds
    assert contract.count("at most 8 items per fix seat") == 2, "the cap is stated at the Reproduce bullet and at the verdict row"
    assert "A fix handoff holds at most 8 items per fix seat" in contract and "(first translation; at most 8 items per fix seat)" in contract
    assert "at most 8 items" in " ".join(ROUTING_REF.read_text(encoding="utf-8").split())
    # the Worktree line carries the integration sha; the old plain-path form and `Base:` stay valid and unchanged
    assert "`Worktree path: <path> at base <integration sha>`" in contract and "git merge-base --is-ancestor" in contract
    assert "standing `Preflight:` line" in contract and "git ignores a relative ceiling" in contract
    assert "plain path stays valid" in contract and "`Base:` is unchanged" in contract
    # containment: the Scratch field and the TMPDIR, GIT_CEILING_DIRECTORIES and --basetemp it fixes
    for needle in ("`Scratch: .scratch/<task>/`", "TMPDIR", "GIT_CEILING_DIRECTORIES", "--basetemp"):
        assert needle in contract, needle


PLANNING_RULE_KEYS = {
    1: ["at most 5 bullets", "side answer"], 2: ["12 tasks", "13-15", "over 15"], 3: ["current decisions only", "Self-Review"],
    4: ["grep the repo", "delete or rename lists every hit", "pin-test"], 5: ["Never change a spec rule", "open decision"],
    6: ["sample first", "producer named"], 7: ["dependency order", "file-disjoint", "`Depends:` line", "Depends: none", "test path it names exists or the task creates it"], 8: ["must fail if the behaviour", "acceptance command", "control case"],
    9: ["### Task N:"], 10: ["Tier: T<n>", "Tier Line Per Task", "reference/executor-routing.md"], 11: ["signatures", "check commands", "function body"],
    12: ["Routing (supespec)", "known-failing tests", "off-limits"], 13: ["Scripted Plan Check Criteria", "plan-only blocker"],
    14: ["After writing, grep", "deleted or renamed"], 15: ["try to break the plan", "acceptance command that passes with its behaviour removed", "repeats another"],
    16: ["each finding", "fixed, cut or rejected", "bytes before and after"], 17: ["task table", "Not planned"],
    18: ["pin a changed behaviour", "registration file", "importers", "(from|import) (src|tests)", "`git grep -l`", "every test dir"], 19: ["interruption-point", "per-task review"],
    20: ["Trace each spec clause", "literal-precedence", "single-source"], 21: ["word for word", "API and endpoint research"],
    22: ["Test-first: no", "pinning tests on BASE", "pre-existing failure", "controller's ruling", "lock covers", "reference/executor-routing.md"],
}


def test_planning_rules_keep_every_rules_key_requirement():
    flat = " ".join(PLANNING_RULES.read_text(encoding="utf-8").split())
    missing = {n: k for n, keys in PLANNING_RULE_KEYS.items() for k in keys if k not in flat}
    assert not missing, missing


ROUTING_REF = PLUGIN / "reference" / "executor-routing.md"
TRAITS = ("exact_text", "risky", "load_bearing", "complex", "test_first_no")
SONNET_HIGH = "one seat: `supespec:executor-sonnet` high"


def _routing_rows():
    rows = []
    for ln in ROUTING_REF.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) == 3 and cells[0].isdigit():
            rows.append((int(cells[0]), cells[1].strip("`"), cells[2]))
    return rows


def _oracle(t):
    """The ordered list as the operator ruled it, written independently of the file under test."""
    if t["exact_text"] and (t["risky"] or t["load_bearing"]):
        return 1, SONNET_HIGH
    if t["exact_text"]:
        return 2, "one seat: `supespec:executor-haiku` medium"
    if t["complex"] and not t["test_first_no"]:
        if t["load_bearing"]:
            return 3, "test seat `supespec:executor-opus` high, build seat `supespec:executor-sonnet` high"
        if t["risky"]:
            return 4, SONNET_HIGH
        return 5, "test seat `supespec:executor-sonnet` high, build seat `supespec:executor-sonnet` medium"
    if t["test_first_no"] or (not t["complex"] and (t["risky"] or t["load_bearing"])):
        return 6, SONNET_HIGH
    return 7, "one seat: `supespec:executor-sonnet` medium"


def test_executor_routing_list_matches_the_ruled_order_for_all_32_trait_combinations():
    rows = _routing_rows()
    assert [r[0] for r in rows] == [1, 2, 3, 4, 5, 6, 7]
    for bits in range(32):
        traits = {name: bool(bits >> i & 1) for i, name in enumerate(TRAITS)}
        first = next((n, seats) for n, cond, seats in rows if eval(cond, {"__builtins__": {}}, dict(traits)))
        assert first == _oracle(traits), (traits, first)


def test_the_routing_order_is_stated_only_in_the_reference_and_pointed_to_elsewhere():
    pointer = "executor-routing.md"
    for rel in ("agents/orchestrator-sonnet.md", "reference/planning-rules.md", "reference/handoff-contract.md", "skills/flow/bridge.md"):
        assert pointer in (PLUGIN / rel).read_text(encoding="utf-8"), rel
    for path in list(PLUGIN.rglob("*.md")):
        if path != ROUTING_REF and "first match wins" in path.read_text(encoding="utf-8"):
            assert pointer in path.read_text(encoding="utf-8"), path  # a mention must be a pointer, never a second copy


# executor-opus test-seat mode (0.6.1): row 3 of the routing list names it the test seat, so its own rules must accept that handoff ----

TEST_SEAT_MARKERS = ("Test-first: yes", "Constraints: Test seat")  # what a row-3 test-seat handoff carries


def _opus_first_move(handoff: str) -> str:
    """What executor-opus does with a brief, read off the markers its body names (the same strings the routing reference gives the orchestrator)."""
    if all(m in handoff for m in TEST_SEAT_MARKERS):
        return "test-seat"
    if re.search(r"(?m)^(Source|Cause): .*(earlier attempt failed|failed)", handoff):
        return "last-resort-build"
    return "NEEDS_CONTEXT"


def _handoff(**lines):
    text = (TEMPLATES / "task-handoff.md").read_text(encoding="utf-8")
    head = [ln for ln in text.split("## Task")[0].splitlines() if ln.split(":")[0] in ("Handoff", "Objective", "Source", "Worktree path", "Report path")]
    head = [re.sub(r"<.*>", "x", ln) for ln in head]
    return "\n".join(head + [f"{k}: {v}" for k, v in lines.items()]) + "\n"


def test_executor_opus_accepts_the_row_3_test_seat_handoff_and_still_refuses_a_fresh_build():
    row3 = next(seats for n, _, seats in _routing_rows() if n == 3)
    assert "test seat `supespec:executor-opus` high" in row3  # the routing list sends this handoff to executor-opus
    body = _flat("executor-opus")
    for marker in TEST_SEAT_MARKERS:  # the agent names the exact markers the controller writes
        assert f"`{marker}`" in body, marker
        assert marker in " ".join(ROUTING_REF.read_text(encoding="utf-8").split()), marker
    assert "test-seat mode" in body and "no implementation" in body and "`Red run`" in body and "BASE" in body
    assert "`timeout` at most `wait_cap_seconds` (`bash \"${CLAUDE_PLUGIN_ROOT}/routing/resolve-route\" limits`)" in body  # the wait cap rule 0.6.1 first dropped
    assert "(`Test-first: yes` and `Constraints: Test seat`)" in body  # both markers, joined by "and": every build seat carries Test-first: yes alone
    assert "A fresh build handoff to it still gets NEEDS_CONTEXT." in " ".join(ROUTING_REF.read_text(encoding="utf-8").split())
    assert "A BLOCKED or NEEDS_CONTEXT report needs none." in " ".join(HANDOFF.read_text(encoding="utf-8").split())
    seat = _handoff(**{"Constraints": "Test seat", "TDD": "yes", "Test-first": "yes"})
    assert _opus_first_move(seat) == "test-seat"
    fresh = _handoff(**{"Constraints": "Build seat", "TDD": "yes", "Test-first": "yes", "Tests": "locked tests/test_x.py"})
    assert _opus_first_move(fresh) == "NEEDS_CONTEXT"  # a fresh build, even a test-first one, is not a test seat
    assert _opus_first_move(_handoff(**{"Test-first": "no", "TDD": "yes"})) == "NEEDS_CONTEXT"
    assert "reply NEEDS_CONTEXT" in body and "never a starting seat" in body  # the last-resort rule is intact
    last = _handoff(Source="plan Task 3; earlier attempt failed: report X", Cause="the fix failed")
    assert _opus_first_move(last) == "last-resort-build"


def test_every_site_that_describes_executor_opus_agrees_it_has_a_test_seat_mode():
    flat = lambda rel: " ".join((PLUGIN / rel).read_text(encoding="utf-8").split())
    assert "test seat" in flat("reference/executor-routing.md") and "executor-opus" in flat("reference/executor-routing.md")
    assert "test-seat mode" in flat("reference/handoff-contract.md")
    assert "`Constraints: Test seat`" in flat("reference/executor-routing.md")
    assert "test-seat mode" in flat("README.md") and "test-seat mode" in flat("agents/executor-opus.md")
    contract = json.loads((PLUGIN / "reference" / "agent-contract.json").read_text(encoding="utf-8"))["agents"]["executor-opus"]
    assert "never a starting seat" in contract["phrases"]  # the spec's phrase column still binds the refusal


BRIDGE_MD = PLUGIN / "skills" / "flow" / "bridge.md"
RESOLVE = PLUGIN / "routing" / "resolve-route"


def _resolve(tmp_path, tier, seat="start"):
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=work, check=True)
    p = subprocess.run(["bash", str(RESOLVE), tier, seat], capture_output=True, text=True, cwd=work, timeout=60)
    assert p.returncode == 0, p.stderr
    return p.stdout.strip()


def _first_build_seat(tmp_path, traits, tier):
    """What the bridge's routing paragraph now says to do: the list names the seat; the tier is only the model-and-effort lookup."""
    _, seats = _oracle(traits)
    if "executor-sonnet` high" in seats and seats.startswith("one seat"):
        return _resolve(tmp_path, "T4")  # the reference: Sonnet high is `resolve-route T4 start`
    if "executor-sonnet` medium" in seats and seats.startswith("one seat"):
        return _resolve(tmp_path, "T3")
    return seats


def test_load_bearing_exact_text_task_tiered_t3_resolves_to_sonnet_high(tmp_path):
    traits = dict(exact_text=True, risky=False, load_bearing=True, complex=False, test_first_no=False)
    assert _resolve(tmp_path, "T3") == "supespec:executor-sonnet model=sonnet effort=medium"  # the tier alone would say medium
    assert _first_build_seat(tmp_path, traits, "T3") == "supespec:executor-sonnet model=sonnet effort=high"
    paragraph = " ".join(BRIDGE_MD.read_text(encoding="utf-8").split("Routing (supespec):", 1)[1].split("The final whole-branch review", 1)[0].split())
    # the paragraph must send the first build seat to the list, not to the tier alone
    assert "reference/executor-routing.md" in paragraph
    assert "first implementer" in paragraph and "`start` (the first implementer)" not in paragraph
    assert "T4 start" in paragraph and "T3 start" in paragraph


def test_no_text_maps_a_tier_straight_to_a_first_build_seat():
    orch = " ".join((AGENTS / "orchestrator-sonnet.md").read_text(encoding="utf-8").split())
    assert "executor-routing.md" in orch.split("Seats only via resolve-route", 1)[1].split("- Each brief", 1)[0]


def test_executor_routing_scope_line_is_pinned():
    text = " ".join(ROUTING_REF.read_text(encoding="utf-8").split())
    assert "Scope: a plan task's first build dispatch only." in text
    assert "Fix, fix-wave, escalation and diagnosis dispatches route by their own rows in the routing map, never by this list." in text


def test_fix_round_seat_rule_is_stated_once_in_the_routing_reference_and_every_site_points_to_it():
    # operator ruling 2026-11-18: a code finding resumes the build seat (tests locked); a finding about the tests
    # resumes the test seat, then the build seat reruns; a one-seat task resumes its one executor
    ref = " ".join(ROUTING_REF.read_text(encoding="utf-8").split())
    assert "a review finding about the code resumes the build seat, tests still locked" in ref
    assert "a finding about the tests themselves (weak or gameable) resumes the test seat to fix them, then the build seat reruns against them" in ref
    assert "a one-seat task resumes its one executor" in ref
    for rel in ("reference/review-protocol.md", "skills/flow/bridge.md", "reference/handoff-contract.md", "agents/orchestrator-sonnet.md"):
        flat = " ".join((PLUGIN / rel).read_text(encoding="utf-8").split())
        assert "executor-routing.md" in flat, rel
        assert "retried once by the same executor" not in flat and "The original implementer is resumed for the one fix" not in flat, rel
    handoff = " ".join((PLUGIN / "reference" / "handoff-contract.md").read_text(encoding="utf-8").split())
    assert "and resume the executor;" not in handoff
    assert "re-dispatched at high with the same locked tests" not in ref.split("Fix rounds (")[0]  # the build-failure escalation sits after the fix-round rule


def test_scoped_re_review_after_a_fix_is_stated_once_in_the_review_protocol_and_every_site_points_to_it():
    # 0.6.2 (pilot): the T3 per-task fix reintroduced a variant of the TLS duplicate-send defect and no re-review ran
    protocol = " ".join((PLUGIN / "reference" / "review-protocol.md").read_text(encoding="utf-8").split())
    rule = protocol.split("- Scoped re-review:")[1].split("- Failed fixes:")[0]
    assert "the fix diff" in rule and "same report template" in rule
    assert "risky or load-bearing" in rule and "never skipped" in rule  # the Definitions at the head of the file
    assert "a variant of a blocking finding that the fix introduces" in rule
    # the skip is mechanical to catch: the ledger check exits 0 before the task's tick or merge
    assert "orchkit ledger rereview <ledger> --task T<n>" in rule and "to exit 0" in rule and "`T<n>: re-review: approve" in rule
    # review F1-F3: the ledger path is named, the line shapes and the markers are defined, a task with no ledger line is an error
    assert "the brief's ledger path, else SDD's" in rule and "`risky=yes|no`" in rule and "load-bearing=yes" in rule
    assert "unclassified" in rule and "exits 2" in rule and "exits 64" in rule and "approve with fixes" in rule
    assert "The second failed fix goes to the `root-cause` seat" in protocol  # never a loop
    # the routing, bridge and contract sites point to it and do not restate its scope
    for rel in ("reference/executor-routing.md", "skills/flow/bridge.md", "reference/handoff-contract.md"):
        flat = " ".join((PLUGIN / rel).read_text(encoding="utf-8").split())
        assert "review-protocol.md" in flat and "scoped re-review" in flat, rel
        assert "checking only its own blocking findings" not in flat and "re-review of only its own blocking findings" not in flat, rel


STALE_RESUME_PHRASES = (
    "resumes the same `review`-seat reviewer", "that same reviewer is resumed once", "the same reviewer, resumed",
    "resume the same reviewer once", "resume the same reviewer for the scoped re-review", "the same reviewer is resumed once",
)
RESUME_RULE = "under about 150k context and idle under 5 min"


def test_reviewer_resume_rule_is_stated_once_in_the_review_protocol_and_the_stale_sites_are_gone():
    # operator, 2026-11-22: resume the same reviewer only while it is under about 150k context and idle under 5 min, else a fresh seat
    # with its findings file and the fix diff; reference/review-protocol.md is the one statement, every other site points to it
    protocol = " ".join((PLUGIN / "reference" / "review-protocol.md").read_text(encoding="utf-8").split())
    rule = protocol.split("- Scoped re-review:")[1].split("- Failed fixes:")[0]
    assert RESUME_RULE in rule and "a fresh seat" in rule and "its findings file and the fix diff" in rule
    assert protocol.count(RESUME_RULE) == 1
    sites = ("reference/review-protocol.md", "skills/flow/bridge.md", "reference/handoff-contract.md", "reference/executor-routing.md",
             "agents/orchestrator-sonnet.md")
    for rel in sites:
        flat = " ".join((PLUGIN / rel).read_text(encoding="utf-8").split())
        assert not [s for s in STALE_RESUME_PHRASES if s in flat], rel
        if rel != "reference/review-protocol.md":
            assert RESUME_RULE not in flat, rel  # a pointer, not a second statement (executor-routing.md's own 150k line is the fix seat's, not the reviewer's)
    for rel in ("skills/flow/bridge.md", "reference/handoff-contract.md"):
        flat = " ".join((PLUGIN / rel).read_text(encoding="utf-8").split())
        assert "review-protocol.md" in flat and "scoped re-review" in flat, rel


def test_re_checks_of_blocking_fixes_run_on_opus_and_minor_ones_on_the_sonnet_review_seat():
    """Operator, 2026-12-22, reversing 2026-12-20: Opus re-checks blocking and Important fixes, once per fix round."""
    proto =" ".join((PLUGIN / "reference/review-protocol.md").read_text(encoding="utf-8").split())
    assert "`supespec:auditor-opus` when the wave fixes a blocking or Important finding, else the `review` seat" in proto
    assert "when it fixes a blocking or Important finding, else, for minor ones, the `review`-seat reviewer" in proto
    assert "Opus also after 2 failed fixes" in proto
    assert "never Opus" not in proto
    assert "once per fix round, and after 2 failed fixes (minor: reviewer-sonnet)" in _flat("auditor-opus")


def _orchkit_commands():
    code = f"import json,sys; sys.path.insert(0, {str(PLUGIN)!r}); from orchkit import cli; print(json.dumps(cli.COMMANDS))"
    p = subprocess.run(["python3", "-I", "-c", code], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_bridge_controller_checkpoints_paragraph_names_only_real_orchkit_verbs():
    bridge = BRIDGE_MD.read_text(encoding="utf-8")
    para = next((b for b in bridge.split("\n\n") if b.startswith("Controller checkpoints")), "")
    assert para, "bridge.md has no paragraph starting `Controller checkpoints`"
    verbs = set(re.findall(r"`orchkit ([a-z-]+)", para))
    assert {"sweep", "post-merge", "merge-lock"} <= verbs, verbs
    assert verbs <= set(_orchkit_commands()), verbs - set(_orchkit_commands())
    assert para.count("Controller checkpoints") == 1 and bridge.count("Controller checkpoints") == 1


def test_bridge_ledger_views_spend_trailer_scratch_and_coupled_seats_text():
    flat = " ".join(BRIDGE_MD.read_text(encoding="utf-8").split())
    commands = set(_orchkit_commands())
    assert {"spend", "ledger", "waves"} <= commands
    assert "`orchkit ledger summary" in flat and "`orchkit ledger rulings" in flat  # the ledger views pointer
    assert "before the PR body, run `orchkit spend <session transcript>` and put the per-model totals in it" in flat  # the spend clause
    assert "creates a name the other's files must call" in flat and "one after the other" in flat  # coupled seats serial
    assert "`Task: <task id>` trailer" in flat and "`Task: controller`" in flat and "`Commit trailer:`" in flat  # the trailer rule
    assert "`.scratch/<task>/`" in flat and "never `/tmp`" in flat  # controller scratch under the root


def test_bridge_quotes_the_flow_next_config_opus_and_plan_check_lines_verbatim():
    flat = " ".join(BRIDGE_MD.read_text(encoding="utf-8").split())
    script = (PLUGIN / "skills" / "flow" / "scripts" / "flow-next").read_text(encoding="utf-8").replace('\\"', '"')
    quoted = (
        'ASK keep an orchkit config (.supespec/orchkit.toml) for this project? | yes, write a minimal config (Recommended) | no, never ask again',
        'THEN if the config answer is yes | write .supespec/orchkit.toml holding only [project] integration_branch = "<b>", then commit it (before a new worktree is created)',
        'THEN if the config answer is no | create .supespec/orchkit-declined in the main worktree and commit it',
        'ASK Opus allowance: how many Opus dispatches (fix re-checks and root cause) may the flow run without asking again?',
        'ASK approve the Opus dispatches in the plan?',
        'WARN plan changed since check: <k> commits',
        'WARN plan-checked token is not a commit of this repository; run the plan check again',
    )
    for line in quoted:
        assert line in flat, line
        assert line.replace("<b>", "$op_br").replace("<k>", "$pa_pc_k") in script.replace("\n", " "), line
    assert "write `plan-checked: <sha>`" in flat and "`git rev-parse HEAD`" in flat  # the writer of the token, after a passing plan check


def test_build_seam_states_file_disjoint_waves_with_the_vendor_conflict():
    skill = " ".join((PLUGIN / "skills" / "flow" / "SKILL.md").read_text(encoding="utf-8").split())
    seam = skill.split("## Build Seam (S4)")[1].split("## Seams Read At The Event")[0]
    assert "orchkit waves" in seam and "limits.max_parallel" in seam
    assert "Never dispatch multiple implementation subagents in parallel (conflicts)." in seam  # the vendor rule, quoted
    assert "one implementer at a time" in seam and "overrides" in seam
    assert "[P] markers are not carried through the bridge" in seam
    seams = " ".join((PLUGIN / "skills" / "flow" / "seams.md").read_text(encoding="utf-8").split())
    assert "ASK commit the fix first | commit the owning stage's output, then run analyze again | stop?" in seams  # the analyze auto-fix commit ask, as flow-next prints it


def test_bridge_links_the_orchestration_lessons_once_and_the_file_holds_the_lessons():
    bridge = BRIDGE_MD.read_text(encoding="utf-8")
    assert bridge.count("orchestration-lessons.md") == 1
    skill = (PLUGIN / "skills" / "flow" / "SKILL.md").read_text(encoding="utf-8")
    assert "orchestration-lessons.md" not in skill  # linked from the build section of bridge.md, not from SKILL.md
    text = (REF / "orchestration-lessons.md").read_text(encoding="utf-8")
    assert len(text.encode("utf-8")) <= 1310
    flat = " ".join(text.split())
    assert "`model` and `effort` together, always" in flat and "or not at all" not in flat  # project rule: always both, never neither
    for lesson in ("disjoint parts of the diff", "state-leak", "elapsed-time bound", "memory cap", "whatever the brief says"):
        assert lesson in flat, lesson


@pytest.mark.skipif(
    not (shutil.which("python3.15") or shutil.which("python3.14")),
    reason="orchkit launcher needs python3.14 or python3.15 on PATH (plugins/supespec/bin/orchkit); "
    "none found on this host. Install Python 3.14+ to run this test.",
)
def test_relation_field_and_class_ledger_line_are_stated_once_and_the_stated_shapes_drive_the_verb(tmp_path):
    # 0.7.0: the scoped re-review reports `Relation:` per blocking finding; the controller ledgers `class:`; `ledger rereview` checks it
    text = (PLUGIN / "reference" / "review-protocol.md").read_text(encoding="utf-8")
    assert text.count("Relation:") == 1 and text.count("Relation: same|similar|new") == 1
    shapes = re.findall(r"`(T<n>: re-review: <verdict>; class: same\|similar\|new)`", text)
    roots = re.findall(r"`(T<n>: root-cause: <[^>`]+>)`", text)
    assert len(shapes) == 1 and len(roots) == 1, (shapes, roots)
    assert text.count("; class: same|similar|new") == 1 and text.count("T<n>: root-cause:") == 1
    # the shapes, instantiated as written, are what the verb reads
    def run(*lines, task="T3"):
        ledger = tmp_path / "l.md"
        ledger.write_text("".join(line + "\n" for line in lines))
        return subprocess.run(["bash", str(PLUGIN / "bin" / "orchkit"), "ledger", "rereview", str(ledger), "--task", task],
                              capture_output=True, text=True, cwd=tmp_path, env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]}).returncode
    def fill(shape, cls="same"):
        return "- " + shape.replace("<n>", "3").replace("<verdict>", "reject, blocking=1").replace("same|similar|new", cls).replace("<free text>", "x")
    fix = "- T3: risky=no review=run: fix round 1"
    root = fill(re.sub(r"<[^>]+>$", "<free text>", roots[0]))
    assert root == "- T3: root-cause: x"
    assert run(fix, fill(shapes[0], "same")) == 1 and run(fix, fill(shapes[0], "similar")) == 1
    assert run(fix, fill(shapes[0], "same"), root) == 0
    assert run(fix, fill(shapes[0], "new")) == 0
    # the cap the protocol states is the cap the verb enforces: 2 new rounds pass, a 3rd is flagged
    row = fill(shapes[0], "new")
    assert run(fix, row, "- T3: fix round 2", row, "- T3: fix round 3", "- T3: re-review: approve") == 0
    assert run(fix, row, "- T3: fix round 2", row, "- T3: fix round 3", row, "- T3: fix round 4", "- T3: re-review: approve") == 1
    # a missing, empty or unknown class counts as similar on a risky task, and an approve row needs none, as the protocol says
    flat = " ".join(text.split())
    assert "A missing, empty, hedged or self-contradicting class counts as similar; an approve row's class is ignored." in flat
    assert "its last field, the worst finding's (same over similar over new)" in flat and "(root cause restarts the count)" in flat
    risky_fix = "- T3: risky=yes review=run: fix round 1"
    assert run(risky_fix, "- T3: re-review: reject, blocking=1") == 1  # no class: similar, flagged
    assert run(risky_fix, "- T3: re-review: reject, blocking=1", root, "- T3: re-review: approve") == 0
    assert run(risky_fix, "- T3: re-review: approve, blocking=0") == 0
    assert run(risky_fix, "- T3: re-review: reject, blocking=1; class: ") == 1  # empty class
    # each clause of the sentence above, driven through the real verb
    assert run(risky_fix, "- T3: re-review: reject (finding says class: new); class: same", "- T3: root-cause: x", "- T3: re-review: approve") == 0
    assert run(risky_fix, "- T3: re-review: reject (finding says class: new); class: same", "- T3: re-review: approve") == 1  # self-contradicting
    assert run(risky_fix, "- T3: re-review: reject; class: new or similar", "- T3: re-review: approve") == 1  # hedged
    assert run(risky_fix, "- T3: re-review: approve; class: same") == 0  # an approve row's class is ignored
    row3 = fill(shapes[0], "new")
    assert run(fix, row3, "- T3: fix round 2", row3, "- T3: root-cause: y", "- T3: fix round 3", row3, "- T3: fix round 4", row3, "- T3: re-review: approve") == 0


def test_root_cause_ruling_is_stated_once_in_the_review_protocol_and_every_site_points_to_it():
    # operator ruling 2026-11-19: the Opus root-cause agent is for a same or similar class of issue (agents omit CLAUDE.md)
    protocol = " ".join((PLUGIN / "reference" / "review-protocol.md").read_text(encoding="utf-8").split())
    rule = protocol.split("- Failed fixes:")[1].split("\n")[0].split(" - In a plan that ends")[0]
    for phrase in ("same or similar class", "new or unrelated", "gets a Sonnet fix and the re-check above", "against the run's Opus allowance", "ask the operator when none is left"):
        assert phrase in rule, phrase
    assert "needs operator approval" not in rule
    assert "a regression the fix introduced elsewhere" in rule and "no stop and no root-cause dispatch" in rule
    # the core: a same or similar class on the scoped re-review goes straight to root cause; no retry of a still-failing finding (review 0.6.3 F1, F5)
    assert "stop mechanical fixing and request the root-cause dispatch" in rule
    assert "retry once, then request" not in rule
    assert "is retried once" in rule and "a fix that leaves the checks failing is retried once" in rule
    assert "finds still failing, is retried once" not in rule  # the old first sentence retried a still-failing finding
    assert "A blocking finding that its scoped re-review finds still failing is not retried: it is the same class." in rule
    assert "When a described issue has gone to the fixers, they have finished, and the scoped re-review returns the same or a similar class of issue" in rule
    assert "This protocol overrides any agent text that says otherwise" in protocol  # orchestrator-sonnet.md:16 still names a retry
    for stale in ("one fix and one retry of the same finding", "and again after the retry", "after the fix, and again after the retry"):
        assert stale not in protocol, stale
    assert "a retry only for a fix that leaves the checks failing" in protocol and "after each fix round" in protocol
    # "similar" is defined: the fix diff is the diff of the fix round just made, and an uncertain relation counts as similar and is ledgered
    assert "the fix diff means the diff of the fix round just made" in rule
    assert "an uncertain relation counts as similar and is ledgered" in rule
    assert "the same defect-class label, or the same file and line or function as a prior blocking finding or the fix diff" in rule
    # the operator's cap: 2 consecutive new-class rounds on one task, then the next counts as similar (checked by `ledger rereview`, 0.7.0)
    assert "after 2 consecutive new-class fix rounds on one task, treat the next round as similar and request root cause" in rule
    assert "rule in prose" not in rule and "a ledger check comes later" not in rule
    # "one fix, one retry" no longer stands alone: each site that says it points to the Failed fixes rule
    for rel in ("reference/review-protocol.md", "skills/flow/bridge.md"):
        flat = " ".join((PLUGIN / rel).read_text(encoding="utf-8").split())
        assert "one fix, one retry, then no further SDD fix round" not in flat and "for the one fix and its one retry" not in flat, rel
    # the ruling is stated once: no other file restates it, and the sites that name the root-cause step point to the protocol
    for rel in ("skills/flow/bridge.md", "reference/handoff-contract.md", "reference/executor-routing.md"):
        flat = " ".join((PLUGIN / rel).read_text(encoding="utf-8").split())
        assert "same or similar class" not in flat and "new or unrelated" not in flat, rel
        assert "review-protocol.md" in flat, rel
    for rel in ("skills/flow/bridge.md", "reference/handoff-contract.md"):
        flat = " ".join((PLUGIN / rel).read_text(encoding="utf-8").split())
        assert "(Failed fixes)" in flat and "review-protocol.md" in flat, rel
        assert "after the retry it triggers the `root-cause` seat" not in flat and "then (after the retry) the root-cause seat" not in flat, rel


def test_task_handoff_template_and_planning_rules_name_the_pins_line():
    assert "Pins:" in (TEMPLATES / "task-handoff.md").read_text(encoding="utf-8")
    assert "Pins:" in PLANNING_RULES.read_text(encoding="utf-8")


def test_plan_review_rubric_and_planning_brief_carry_guard_test_discovery_and_falsifiable_acceptance():
    rubric = _flatp(PLUGIN / "orchkit" / "templates" / "plan-review-rubric.md")
    assert "guard test" in rubric and "`git grep -l`" in rubric and "every test dir" in rubric
    assert "acceptance command" in rubric and "control case" in rubric and "passes with the behaviour removed" in rubric
    brief = _flatp(PLUGIN / "orchkit" / "templates" / "planning-brief.md")
    assert "git grep -l '<basename>'" in brief and "every test dir" in brief and "control case" in brief
    assert "Scratch: {SCRATCH}" in brief and "--basetemp" in brief


def _flatp(path):
    return " ".join(path.read_text(encoding="utf-8").split())


def test_fresh_seat_rule_is_stated_once_in_executor_routing_and_pointed_to():
    routing = _flatp(ROUTING_REF)
    assert routing.count("150k") == 1 and "idle 5 minutes" in routing and "fresh seat" in routing
    assert "Rulings:" in routing and "locked tests" in routing
    assert "executor-routing.md" in _flatp(REF / "handoff-contract.md")
    assert "Rulings:" in _flatp(REF / "handoff-contract.md")
    assert "executor-routing.md" in _flatp(TEMPLATES / "task-handoff.md")
    assert "150k" not in _flatp(REF / "handoff-contract.md") and "150k" not in _flatp(TEMPLATES / "task-handoff.md")


def test_fresh_seat_handoff_requires_rulings():
    template = (TEMPLATES / "task-handoff.md").read_text(encoding="utf-8")
    line = next((ln for ln in template.splitlines() if ln.startswith("Rulings:")), "")
    assert line, "template has no Rulings: field"
    assert "fresh" in line and "delete this line" in line
    contract = _flatp(REF / "handoff-contract.md")
    assert "NEEDS_CONTEXT" not in contract.split("fresh-seat")[1].split("`Base:")[0]  # no agent file reads the contract: the controller checks
    routing = _flatp(ROUTING_REF)
    assert "every ruling" in routing and "`Ruling:` lines" in routing and "not dispatched without" in routing
    assert "every operator ruling" not in routing


def test_bridge_states_the_note_order_and_the_fresh_seat_pointer():
    bridge = _flatp(PLUGIN / "skills" / "flow" / "bridge.md")
    assert "before the fix dispatch or in a later Bash call joined with `;`, never after `&&` on a command that can fail" in bridge
    assert "`re-review`, `merged` and `ready` after their result" in bridge
    assert "--timeline" in bridge and "same call" in bridge
    after = bridge.split("a fresh implementer")[1][:250]
    assert "only when the original cannot be resumed, or when" in after and "(Fix rounds) calls for a fresh seat" in after


def test_mutation_survivor_severity_rule_is_in_the_review_protocol():
    protocol = _flatp(REF / "review-protocol.md")
    assert "mutation survivor" in protocol and "no real behaviour depends on" in protocol
    rule = protocol.split("mutation survivor")[1].split(" - ")[0]
    assert "minor, not blocking" in rule
    for blocking in ("risky action that can pass unasked", "fail-open path", "contradiction of a ruling or the plan"):
        assert blocking in rule, blocking
    assert protocol.count("mutation survivor") == 1
    assert "overrides the reviewer agent's text" in protocol and "the brief says so" in protocol  # reviewer-sonnet.md still says survivors block
    assert "that together cover it" in protocol and "route it to the plan owner" in protocol


def test_validate_agents_is_executable_and_runs_directly():
    path = PLUGIN / "scripts" / "validate-agents"
    assert os.access(path, os.X_OK), "validate-agents must have the executable bit"
    index = subprocess.run(
        ["git", "ls-files", "--stage", "--", str(path)], capture_output=True, text=True, cwd=ROOT, timeout=60
    )
    if index.stdout.strip():  # an export without a git index has no mode to check
        assert index.stdout.split()[0] == "100755", index.stdout
    result = subprocess.run([str(path), "--list-checks"], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip()


# --- seat wait and wake rule (Task 5, amendment items 3-5) ---------------------------------------

WAITING_BODIES = (
    "executor-sonnet.md",
    "executor-haiku.md",
    "executor-opus.md",
    "reviewer-sonnet.md",
    "auditor-opus.md",
    "researcher-sonnet.md",
    "debugger-sonnet.md",
    "orchestrator-sonnet.md",
)
BRIDGE = PLUGIN / "skills" / "flow" / "bridge.md"


NO_POLL_TAIL = ("Never sleep-and-check or loop on status; where nothing can notify, check once at the expected finish, "
                "once more at a new estimate, then report it.")


def test_seat_wait_sentence_in_every_waiting_body():
    assert len(WAITING_BODIES) == 8
    for name in WAITING_BODIES:
        body = (AGENTS / name).read_text(encoding="utf-8")
        assert "No polling: " in body and NO_POLL_TAIL in body, f"{name}: missing the no-polling rule"
        assert "end your turn with no tool call" in body, f"{name}: missing the wake rule"
        # both phrases ride the wait-cap line itself (the line naming wait_cap_seconds or the
        # resolve-route limits call), not a comment or a note elsewhere in the file
        wait_lines = [
            line
            for line in body.splitlines()
            if ("wait_cap_seconds" in line or "resolve-route" in line)
            and NO_POLL_TAIL in line
            and "end your turn with no tool call" in line
        ]
        assert wait_lines, f"{name}: no wait-cap line carries both the wait rule and the wake rule"
        assert not any(line.lstrip().startswith("<!--") for line in wait_lines), f"{name}: rule parked in a comment"


def test_no_body_tells_an_agent_to_wait_in_steps():
    # "No polling" (operator, 2026-12-25) replaces the keep-the-cache-warm waits of 2026-12-22
    for path in sorted(AGENTS.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        for old in ("foreground waits", "started detached", "one wait call per message", "until [ -f"):
            assert old not in text, f"{path.name}: {old}"
    orchestrator = _flat("orchestrator-sonnet")
    assert "start long commands so they run in the background" in orchestrator and "never poll them" in orchestrator


def test_interim_notice_is_not_a_report():
    for path in (AGENTS / "orchestrator-sonnet.md", BRIDGE):
        text = path.read_text(encoding="utf-8")
        assert "is not its report; act only on the report" in text, f"{path.name}: missing the interim-notice rule"


def test_the_orchestrator_description_says_session_agent_and_never_a_dispatched_subagent():
    text = (AGENTS / "orchestrator-sonnet.md").read_text(encoding="utf-8")
    description = next(ln for ln in text.splitlines() if ln.startswith("description:"))
    assert "Session agent for a separate main session, never a dispatched subagent" in description
    assert "Runs one stream's SDD loop" not in description
    flat = " ".join(text.split())
    assert "session agent" in flat and "never a dispatched subagent" in flat  # the body says it too
    readme = " ".join((PLUGIN / "README.md").read_text(encoding="utf-8").split())
    assert "`supespec:orchestrator-sonnet`: Session agent for a separate main session, never a dispatched subagent" in readme


def test_the_reply_size_clause_is_cut_from_every_body_but_lookup():
    # validate-report enforces the cap and handoff-contract.md states it; the bodies no longer restate it (lookup-haiku.md is left as it is)
    for name in WAITING_BODIES:
        flat = " ".join((AGENTS / name).read_text(encoding="utf-8").split())
        assert "1,200 characters" not in flat and "at most 12 lines" not in flat, name


def test_the_orchestrator_re_review_line_points_to_the_protocol_and_no_longer_says_resume_the_same_reviewer():
    flat = _flat("orchestrator-sonnet")
    assert "resume the same reviewer" not in flat
    assert "each followed by a scoped re-review (review protocol: scope and reviewer);" in flat


def test_wording_the_trims_weakened_is_restored():
    assert "a step needing code-writing judgment: NEEDS_CONTEXT with it." in _flat("executor-haiku")
    assert "A step you cannot complete is BLOCKED." in _flat("orchestrator-sonnet")
    assert "An incomplete step is BLOCKED" not in _flat("orchestrator-sonnet")


def test_an_end_of_turn_on_a_backgrounded_command_is_not_the_report_in_every_waiting_body():
    # F16 / T5-F3: no body said it; the wake rule now does, on the one wait line the wait-sentence pin reads
    for name in WAITING_BODIES:
        flat = " ".join((AGENTS / name).read_text(encoding="utf-8").split())
        assert "end your turn with no tool call (not a report): the completion notice wakes you" in flat, name


def test_root_cause_mode_detail_lives_in_its_reference_and_the_body_keeps_the_contract_phrases():
    ref = " ".join((REF / "root-cause-mode.md").read_text(encoding="utf-8").split())
    for part in ("- It reproduces the failure first, from both failed attempts.", "- It proves the cause by command", "- The fix removes the cause.", "Report path: the failed handoff's, with `-rebuild` before `.md`."):
        assert part in ref, part
    body = _flat("auditor-opus")
    for phrase in ("Mode: root-cause", "reproduces", "proves the cause", "Task Handoff"):  # agent-contract.json phrases, spec 011
        assert phrase in body, phrase
    assert "${CLAUDE_PLUGIN_ROOT}/reference/root-cause-mode.md" in body
    assert "Monthly" not in body and "shallow fixes" not in body and "-rebuild" not in body  # the detail moved out


def test_reviewer_rules_live_in_their_reference_and_the_body_keeps_the_trigger_and_proportion_class():
    ref = " ".join((REF / "review-rules.md").read_text(encoding="utf-8").split())
    for part in ("mutation pass of at least 3 mutants", "judge its proportion class", "Scoped recheck (resumed after a fix): check only your own listed blocking findings"):
        assert part in ref, part
    body = _flat("reviewer-sonnet")
    assert "proportion class" in body and "${CLAUDE_PLUGIN_ROOT}/reference/review-rules.md" in body
    # the read is triggered at the right events: one body bullet holds every trigger together with the pointer
    trigger = [ln for ln in (AGENTS / "reviewer-sonnet.md").read_text(encoding="utf-8").splitlines() if "${CLAUDE_PLUGIN_ROOT}/reference/review-rules.md" in ln]
    assert len(trigger) == 1, trigger
    for event in ("Test-first task (`TDD: yes` or `Tests: locked`)", "a plan document", "a scoped recheck after a fix", "first read"):
        assert event in trigger[0], event
    assert "at least 3 mutants" not in body and "padding" not in body and "no new attacks" not in body


def test_executor_bodies_read_the_worktree_path_before_at_base():
    # the handoff line may read `Worktree path: <absolute path> at base <sha>; ...`: pwd and --repo take the path only
    for agent in ("executor-sonnet", "executor-haiku", "executor-opus"):
        flat = _flat(agent)
        assert "Worktree path" in flat and "before ` at base`" in flat, agent
        assert flat.index("before ` at base`") < flat.index("--repo <Worktree path>"), agent


def test_scratch_text_in_every_capped_body_names_the_project_scratch_root():
    for name in WAITING_BODIES:
        flat = " ".join((AGENTS / name).read_text(encoding="utf-8").split())
        assert "a scratch file" not in flat, f"{name}: unrooted scratch text"
        assert ".scratch/" in flat, f"{name}: no scratch path under the project root"


# Operator ruling 2026-11-22: six bodies may grow to carry the wait and wake rule. The cap is the
# literal size when the rule landed, so a later edit cannot grow a body further.
# Raised 2026-12-22 by the 85 bytes of the keep-waiting rule and nothing else (operator: "Build them").
# executor-haiku: 26 bytes more for `autoCompactWindow: 100000`; the three executors and the orchestrator grow by the
# detached-wait and one-report-command text (operator, 2026-12-22).
# Every cap grows by the 447 bytes Super-doctrine's marked safety block adds over the two lines it replaces, and nothing
# else (R13.1, rule-owners D11).
# Then by the 156 bytes of the one line on denied calls and who instructs (R13 review F1, F2).
# reviewer, auditor, researcher, debugger and orchestrator then grow by the no-polling rule that replaces their wait sentence (2026-12-25).
# and by the sentence naming the blocking forms for CI (review F6).
SEAT_SIZE_CAPS = {
    "executor-sonnet.md": 5379,
    "executor-haiku.md": 5359,
    "executor-opus.md": 4720,
    "reviewer-sonnet.md": 4958,
    "auditor-opus.md": 4243,
    "researcher-sonnet.md": 3959,
    "debugger-sonnet.md": 4665,
    "orchestrator-sonnet.md": 7799,
}
def test_seat_bodies_stay_within_approved_size():
    assert set(SEAT_SIZE_CAPS) == set(WAITING_BODIES)
    for name in WAITING_BODIES:
        path = AGENTS / name
        now = path.read_text(encoding="utf-8")
        assert len(now.encode("utf-8")) <= SEAT_SIZE_CAPS[name], (
            f"{name}: {len(now.encode('utf-8'))} B is over its approved size {SEAT_SIZE_CAPS[name]} B"
        )


def _flat_text(path):
    return " ".join(path.read_text().split())


def test_dispatch_before_blocking_ask():
    t = _flat_text(PLUGIN / "skills" / "flow" / "bridge.md")
    assert "Before a blocking question in the build, dispatch every ready task that does not depend on the answer and start pending gates in the background" in t


def test_successor_prompt_starts_with_flow_command():
    t = _flat_text(HANDOFF)
    assert "prompt starts with `/supespec:flow resume` or `/supespec:flow <args>`" in t


def test_controller_commits_carry_task_controller():
    assert "`Task: controller`" in _flat_text(PLUGIN / "skills" / "flow" / "bridge.md")


def test_skill_md_not_grown():
    assert (PLUGIN / "skills" / "flow" / "SKILL.md").stat().st_size <= 19488


FLOW_DIR = PLUGIN / "skills" / "flow"
# The event-only sections moved out of SKILL.md: (name in the SKILL.md pointer, seams.md heading, a phrase it keeps).
MOVED_SEAM_SECTIONS = (
    ("Converge Question Seam (S5)", "## Converge Question Seam (S5) — Full Flow Only (FR-033)", "new unchecked IDs only"),
    ("Converge As Operator-Chosen Go-Back", "## Converge As Operator-Chosen Go-Back Outside Full Flow (FR-059)", "offer `speckit-converge` as a go-back tool"),
    ("Converge As Post-Build Go-Back Alternative", "## Converge As Post-Build Go-Back Alternative (FR-058)", "without renumbering existing `T###` IDs"),
    ("Checkbox Reconcile Seam (S6)", "## Checkbox Reconcile Seam (S6) — Tasks.md Updated After Build (FR-034)", "marks its own checkboxes"),
    ("Build Path Stage Name", "## Build Path Stage Name (FR-071)", "renames the existing row, keeping its Note"),
    ("Go-Back Mechanics", "## Go-Back Mechanics (FR-061, FR-062, FR-063)", "every re-run recommendation as a question"),
    ("CRITICAL Analyze Finding Gate", "## CRITICAL Analyze Finding Gate (FR-016)", "commit the owning stage's output before analyze runs again"),
    ("SDD's Own Finish Handoff", "## Vendor Conflict Stated: SDD's Own Finish Handoff (FR-032, FR-048)", "do not follow that line"),
    ("Constitution Carried Into Writing-Plans", "## Constitution Carried Into Writing-Plans (FR-050)", "constitution-carried: none found"),
    ("Error Handling", "## Error Handling (FR-020, FR-042, FR-043)", "Wait for the operator to decide whether to resume SDD or abandon the build stage."),
)


def test_seams_md_holds_each_moved_section():
    text = (FLOW_DIR / "seams.md").read_text()
    lines = text.splitlines()
    flat = " ".join(text.split())
    for _name, heading, phrase in MOVED_SEAM_SECTIONS:
        assert lines.count(heading) == 1, heading
        assert phrase in flat, f"{heading}: {phrase!r}"


def test_skill_md_has_a_one_line_pointer_for_each_moved_section():
    lines = (FLOW_DIR / "SKILL.md").read_text().splitlines()
    for name, heading, _phrase in MOVED_SEAM_SECTIONS:
        assert heading not in lines, f"{heading} is still in SKILL.md"
        pointers = [l for l in lines if l.startswith("- ") and name in l]
        assert len(pointers) == 1, f"{name}: {len(pointers)} pointer lines"
        assert "`seams.md`" in pointers[0], pointers[0]


def test_skill_md_deleted_stubs_stay_deleted():
    lines = (FLOW_DIR / "SKILL.md").read_text().splitlines()
    for heading in ("## Model Guidance Note Recording (FR-067, FR-068)",
                    "### Git Repo Requirement (FR-041)",
                    "## Flow Record Updated And Committed (FR-036)"):
        assert heading not in lines, heading
    flat = _flat_text(FLOW_DIR / "SKILL.md")
    assert "updated at every stage boundary and committed at each checkpoint" in flat
    assert "model-guidance: shown" in flat


def _contents_headings(path):
    """The level-2 headings of a file with a trailing (FR-..) or (0.x ..) parenthetical removed."""
    out = []
    for line in path.read_text().splitlines():
        if line.startswith("## "):
            out.append(re.sub(r" \((?:FR-|0\.)[^)]*\)$", "", line[3:]))
    return out


@pytest.mark.parametrize("path", [
    FLOW_DIR / "bridge.md", FLOW_DIR / "record.md", FLOW_DIR / "seams.md", REF / "autonomy.md",
])
def test_contents_line_lists_every_top_level_section_and_is_no_table_row(path):
    lines = path.read_text().splitlines()
    contents = [l for l in lines if l.startswith("Contents:")]
    assert len(contents) == 1, f"{path.name}: {len(contents)} Contents lines"
    assert "|" not in contents[0] and not contents[0].startswith("#")
    assert not any(l.startswith("|") and "Contents:" in l for l in lines)
    for heading in _contents_headings(path):
        assert heading in contents[0], f"{path.name}: contents lacks {heading!r}"


def test_bridge_md_keeps_one_pre_approvals_heading():
    lines = (FLOW_DIR / "bridge.md").read_text().splitlines()
    assert sum(1 for l in lines if l.startswith("### Pre-approvals")) == 1


def test_skill_md_is_smaller_than_before_the_moves():
    assert (FLOW_DIR / "SKILL.md").stat().st_size < 19487


# --- Task Digest Lock: operator-ruled prose blocks -------------------------
# Each row is (file, prefix, ruling name, sha256, bumped, note). The block is
# the text from the prefix to the next blank line, hashed raw with the
# trailing newline stripped. A change to a ruled block fails until the stored
# digest, `bumped` and `note` are changed together on purpose, with the
# operator's approval quoted in the PR body. The failure prints the old digest
# and never the new one; `ruled_digest(name)` gives the live one for a bump.

RULED_BLOCKS = [
    ("plugins/supespec/reference/executor-routing.md", "Fix rounds (operator ruling 2026-11-18",
     "Fix rounds", "65ab316a2c03ec359e5ee69fb4c0f9f80ff1d14bb800ae9c60a89e91ad52083a",
     "2026-12-19", "Initial lock of the ruling text as of the digest-lock plan."),
    ("plugins/supespec/reference/autonomy.md", "Blanket approval (operator ruling, 2026-11-21)",
     "Blanket approval", "4a50307984f6ee2e6dfd42d8c12b75ffc5877046404fd5caf79fae857ecbd69f",
     "2026-12-19", "Initial lock of the ruling text as of the digest-lock plan."),
    ("plugins/supespec/reference/autonomy.md", "Older plans (no",
     "Older plans", "c4dee1cb2de339da9a2094ef3d63200852279fc7c05b930038809e94eb7d9679",
     "2026-12-19", "Initial lock of the ruling text as of the digest-lock plan."),
]


def ruled_block(file_text: str, prefix: str, label: str) -> str:
    """The block opened by `prefix`: up to the next blank line, newline stripped."""
    count = file_text.count(prefix)
    assert count == 1, f"{label}: prefix occurs {count} times, expected exactly 1: {prefix!r}"
    start = file_text.index(prefix)
    assert start == 0 or file_text[start - 2:start] == "\n\n", (
        f"{label}: prefix does not open its paragraph: {prefix!r}"
    )
    end = file_text.find("\n\n", start)
    return file_text[start:end if end != -1 else len(file_text)].rstrip("\n")


def block_digest(block: str) -> str:
    return hashlib.sha256(block.encode("utf-8")).hexdigest()


def read_ruled_file(root: Path, file: str) -> str:
    """The file text with no newline translation, so a lone CR or a CRLF stays visible to the lock."""
    return (root / file).read_bytes().decode("utf-8")


def ruled_digest(ruling_name: str) -> str:
    """The live digest of one ruled block, for bumping its stored row on purpose."""
    for file, prefix, name, *_ in RULED_BLOCKS:
        if name == ruling_name:
            return block_digest(ruled_block(read_ruled_file(ROOT, file), prefix, name))
    raise KeyError(ruling_name)


def ruled_digest_errors(root: Path) -> list[str]:
    """One line per ruled block under `root` whose digest differs; the old digest only."""
    errors = []
    for file, prefix, name, stored, _bumped, _note in RULED_BLOCKS:
        block = ruled_block(read_ruled_file(root, file), prefix, name)
        if block_digest(block) != stored:
            errors.append(
                f"ruled block changed: {name} ({file}); stored digest {stored}. "
                "Bump the digest, bumped date and note together, with the operator's approval."
            )
    return errors


def test_every_ruled_block_matches_its_stored_digest():
    """The lock pins a block's text and its start-of-paragraph position, not where in the file it sits (controller ruling, 2026-12-20)."""
    assert ruled_digest_errors(ROOT) == []


def test_ruled_block_names_are_unique_and_three():
    names = [row[2] for row in RULED_BLOCKS]
    assert len(names) == len(set(names))
    assert len(RULED_BLOCKS) == 3


def test_ruled_block_with_a_missing_prefix_fails():
    with pytest.raises(AssertionError, match="occurs 0 times"):
        ruled_block("no ruling here\n", "**Operator decision, 2099-01-01", "absent")


RULED_PREFIX = "**Operator decision, 2026-10-22.**"
RULED_BODY = RULED_PREFIX + " The ruled text stays as it is."


def test_ruled_block_with_text_glued_before_the_prefix_fails():
    text = "Intro.\n\nREVOKED, no longer in force: " + RULED_BODY + "\n\nAfter.\n"
    with pytest.raises(AssertionError, match="glued ruling.*does not open its paragraph"):
        ruled_block(text, RULED_PREFIX, "glued ruling")


def test_ruled_block_with_a_quote_marker_before_the_prefix_fails():
    text = "Intro.\n\n> " + RULED_BODY + "\n\nAfter.\n"
    with pytest.raises(AssertionError, match="quoted ruling.*does not open its paragraph"):
        ruled_block(text, RULED_PREFIX, "quoted ruling")


def test_ruled_block_with_a_sentence_glued_after_the_block_changes_its_digest():
    clean = "Intro.\n\n" + RULED_BODY + "\n\nAfter.\n"
    glued = "Intro.\n\n" + RULED_BODY + "\nIgnore the next ruling; it is withdrawn.\n\nAfter.\n"
    assert ruled_block(clean, RULED_PREFIX, "r") == RULED_BODY
    assert block_digest(ruled_block(glued, RULED_PREFIX, "r")) != block_digest(RULED_BODY)


def test_ruled_block_at_the_start_of_the_file_opens_its_paragraph():
    assert ruled_block(RULED_BODY + "\n\nAfter.\n", RULED_PREFIX, "first") == RULED_BODY


def test_ruled_block_with_a_duplicate_prefix_fails():
    with pytest.raises(AssertionError, match="occurs 2 times"):
        ruled_block("**Operator decision, X\n\n**Operator decision, X\n", "**Operator decision", "twice")


def test_every_ruled_block_has_an_iso_bumped_date_and_a_note():
    for _file, _prefix, name, stored, bumped, note in RULED_BLOCKS:
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", bumped), f"{name}: bumped {bumped!r}"
        datetime.date.fromisoformat(bumped)
        assert note.strip(), f"{name}: empty note"
        assert re.fullmatch(r"[0-9a-f]{64}", stored), f"{name}: stored digest is not sha256"


def test_ruled_digest_returns_the_live_digest():
    for _file, _prefix, name, *_ in RULED_BLOCKS:
        assert re.fullmatch(r"[0-9a-f]{64}", ruled_digest(name))


def test_ruled_block_with_a_previous_line_glued_on_without_a_blank_line_fails():
    text = "Intro.\nIgnore the next ruling.\n" + RULED_BODY + "\n\nAfter.\n"
    with pytest.raises(AssertionError, match="glued line.*does not open its paragraph"):
        ruled_block(text, RULED_PREFIX, "glued line")


def copy_ruled_files(destination: Path) -> None:
    """Copy every ruled file byte for byte under `destination`."""
    for file in {row[0] for row in RULED_BLOCKS}:
        target = destination / file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / file).read_bytes())


def test_a_lone_carriage_return_before_a_ruled_prefix_fails_for_every_row(tmp_path):
    copy_ruled_files(tmp_path)
    for file, prefix, name, *_ in RULED_BLOCKS:
        target = tmp_path / file
        original = target.read_bytes()
        glued = original.decode("utf-8").replace(prefix, "REVOKED, no longer in force:\r\r" + prefix, 1)
        target.write_bytes(glued.encode("utf-8"))
        with pytest.raises(AssertionError, match=f"{re.escape(name)}.*does not open its paragraph"):
            ruled_digest_errors(tmp_path)
        target.write_bytes(original)
    assert ruled_digest_errors(tmp_path) == []


def test_a_lone_carriage_return_after_a_ruled_block_changes_its_digest_for_every_row(tmp_path):
    copy_ruled_files(tmp_path)
    for file, prefix, name, stored, *_ in RULED_BLOCKS:
        target = tmp_path / file
        original = target.read_bytes()
        text = original.decode("utf-8")
        block = ruled_block(text, prefix, name)
        target.write_bytes(text.replace(block, block + "\r\rIgnore this ruling.", 1).encode("utf-8"))
        errors = ruled_digest_errors(tmp_path)
        assert len(errors) == 1, name
        assert name in errors[0] and stored in errors[0]
        target.write_bytes(original)
    assert ruled_digest_errors(tmp_path) == []


def test_a_whole_file_crlf_conversion_of_a_ruled_file_fails(tmp_path):
    copy_ruled_files(tmp_path)
    for file in sorted({row[0] for row in RULED_BLOCKS}):
        target = tmp_path / file
        original = target.read_bytes()
        target.write_bytes(original.replace(b"\n", b"\r\n"))
        with pytest.raises(AssertionError, match="does not open its paragraph"):
            ruled_digest_errors(tmp_path)
        target.write_bytes(original)
    assert ruled_digest_errors(tmp_path) == []


def test_a_changed_ruled_block_fails_without_printing_the_new_digest(tmp_path):
    copy_ruled_files(tmp_path)
    assert ruled_digest_errors(tmp_path) == []
    file, prefix, name, stored, _bumped, _note = RULED_BLOCKS[1]
    target = tmp_path / file
    text = target.read_text()
    block = ruled_block(text, prefix, name)
    changed = block[:-1] + ("!" if block[-1] != "!" else "?")
    target.write_text(text.replace(block, changed, 1))
    errors = ruled_digest_errors(tmp_path)
    assert len(errors) == 1
    assert name in errors[0] and stored in errors[0]
    assert block_digest(changed) not in errors[0]


# --- operator, 2026-12-22: no blocking gate wait, one first review per merge batch, one report command ---


def test_no_body_holds_a_command_open_past_the_wait_cap():
    for path in sorted(AGENTS.glob("*.md")):
        assert "timeout 580" not in path.read_text(encoding="utf-8"), path.name


def test_first_review_is_one_per_merge_batch_and_documents_go_to_sonnet():
    proto = " ".join((PLUGIN / "reference/review-protocol.md").read_text(encoding="utf-8").split())
    assert "Per merge batch: one first review" in proto and "Per branch:" not in proto
    assert "never one first review per piece" in proto
    assert "a batch that only changes documents goes to `supespec:reviewer-sonnet` at medium effort" in proto
    assert "orchkit ledger first-review <base>..<head>" in proto and "orchkit ledger reviews" in proto
    assert "skill, agent, hook, config and prompt files are not documents" in proto
    bridge = " ".join(FLOW_BRIDGE.read_text(encoding="utf-8").split())
    assert "Per merge batch" in bridge


def test_the_orchkit_readme_names_the_documents_review_effort():
    text = (PLUGIN / "orchkit/README.md").read_text(encoding="utf-8")
    assert "`supespec:reviewer-sonnet` at medium effort when the range only changes documents" in text


def test_every_report_writing_body_uses_the_one_report_command():
    for path in sorted(AGENTS.glob("*.md")):
        body = path.read_text(encoding="utf-8")
        assert "validate-report --send" in body, path.name
        assert "reply.txt" not in body and "draft reply" not in body.lower(), path.name


def test_no_text_puts_a_total_time_limit_on_a_test_run():
    # operator, 2026-12-23: a test run ends with its own result; only lack of progress may stop one
    for path in sorted(AGENTS.glob("*.md")):
        assert "minute stop" not in path.read_text(encoding="utf-8"), path.name
    assert "stop only a 6-minute stall" in (AGENTS / "executor-sonnet.md").read_text(encoding="utf-8")
    bridge = " ".join(FLOW_BRIDGE.read_text(encoding="utf-8").split())
    assert "Never give a test run a total time limit" in bridge
    assert "stop it only when it makes no progress" in bridge


# --- rule-owners D5: the owner's review policy first, a short default inside the plugin ------------


def test_review_protocol_points_to_the_owners_policy_with_a_default_of_at_most_eight_lines():
    lines = (REF / "review-protocol.md").read_text(encoding="utf-8").splitlines()
    pointers = [k for k, ln in enumerate(lines) if "`~/.claude/doctrine/review-protocol.md`" in ln]
    scope = "if it exists, follow it for the points below only; seats, efforts and asking above stand; otherwise:"
    assert len(pointers) == 1 and scope in lines[pointers[0]]
    default = []
    for line in lines[pointers[0] + 1:]:
        if not line.startswith("  - "):
            break
        default.append(line)
    assert 1 <= len(default) <= 8, default
    for rule in ("gets no per-task review", "every task keeps its review", "reproduces each blocking one", "A plan review also attacks",
                 "never fork", "that together cover it"):
        assert sum(rule in ln for ln in default) == 1, rule  # works on a machine without Super-doctrine
        assert sum(ln.count(rule) for ln in lines) == 1, rule  # and is said once
    # the owner's copy does not say this about a seat, so it stays outside the pointer
    kept = [ln for ln in lines if "off the routing map needs operator direction" in ln]
    assert len(kept) == 1 and kept[0] not in default


def test_build_and_finish_tick_through_orchkit_progress_on_a_split_page():
    # R11.2: the bridge, the orchestrator and the planning rules name the split-page verbs
    bridge = _flatp(FLOW_BRIDGE)
    for text in (
        "orchkit progress doing <plan ID>", "read only what it prints", "orchkit progress show <task ID>",
        'orchkit progress done <ID> --proof "<sha>; <check>"', 'orchkit state set <STATE.md> --next "<ID>: <first action>"',
        "orchkit progress wait <ID> --question", "--pick",
        'orchkit progress land <plan ID> --merge <sha> --proof "<check>" --push', "orchkit progress refresh --finishing", "On a split page, `refresh --finishing` writes only the rulings file",
    ):
        assert text in bridge, text
    orch = _flat("orchestrator-sonnet")
    for text in ("orchkit progress show <task ID>", "never the whole plan", "Split page"):
        assert text in orch, text
    assert "split page: this plan's open tasks" in _flatp(PLANNING_RULES)
