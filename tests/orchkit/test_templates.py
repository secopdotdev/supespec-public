import os
import re
from pathlib import Path

from orchkit import classify, cli, config, roots, statemd

TOOLKIT = Path(__file__).resolve().parents[2] / "plugins" / "supespec"
TEMPLATES = TOOLKIT / "orchkit" / "templates"
EXAMPLE = TOOLKIT / "reference" / "orchkit-config.example.toml"
DOCS = TOOLKIT / "orchkit" / "docs"
README = TOOLKIT / "orchkit" / "README.md"
TEMPLATE_FILES = ["brief.md", "helper-contract.md", "auditor-brief.md", "restart-brief.md", "STATE.md", "resume-prompt.md",
                  "planning-brief.md", "plan-review-rubric.md", "progress.md"]
DOC_FILES = ["risk-rubric.md", "mechanical-tier.md", "supervisor.md"]
INSTALL_PATTERNS = [
    re.compile(r"\bcrontab\b"),
    re.compile(r"\bsystemctl\b[^\n]*\benable(?:-linger)?\b"),
    re.compile(r"\bloginctl\b"),
    re.compile(r"\.timer\b"),
    re.compile(r"\.service\b"),
    re.compile(r"\.git/hooks"),
    re.compile(r"core\.hooksPath"),
]


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def markdown_files() -> list[Path]:
    return [p for p in (*(TEMPLATES / n for n in TEMPLATE_FILES), *(DOCS / n for n in DOC_FILES), README)
            if p.suffix == ".md"]


def test_every_file_exists():
    for name in TEMPLATE_FILES:
        assert (TEMPLATES / name).is_file(), name
    for name in DOC_FILES:
        assert (DOCS / name).is_file(), name
    assert README.is_file()


def test_brief_has_placeholders_budget_and_results_in_files():
    text = read(TEMPLATES / "brief.md")
    for placeholder in ("{CLASSIFY_LINE}", "{STATE_PATH}", "{REPORT_PATH}", "{QUESTIONS_PATH}"):
        assert placeholder in text, placeholder
    assert "160 s" in text
    for status in ("Status: <code>", "DONE_WITH_CONCERNS", "BLOCKED", "NEEDS_CONTEXT", "orch-done.md", "validate-report"):
        assert status in text, status
    assert "MERGE READY" not in text and "WAITING ON" not in text  # the deprecated first lines
    assert "status line first" in text
    assert "SendMessage" in text
    assert "3 lines" in text
    assert "paths" in text and "never paste file contents" in text
    assert "mechanical" in text


def test_brief_and_resume_prompt_run_the_job_to_validated():
    brief = read(TEMPLATES / "brief.md")
    for said in ("validated.md", "Command:", "Output:", "never ask whether to go on"):
        assert said in brief, said
    assert "merged or handed off, and" not in brief
    resume = read(TEMPLATES / "resume-prompt.md")
    assert "validated.md" in resume and "without asking" in resume


def test_the_flow_docs_hold_the_run_to_validated_part():
    ref = TEMPLATES.parents[1] / "reference" / "autonomy.md"
    text = " ".join(read(ref).split())
    section = text[text.index("## Run to validated"):text.index("## Replacement forms")]
    for said in ("Super-doctrine", "validated.md", "second orchestrator", "stays stopped", "denied permission"):
        assert said in section, said
    flow = TEMPLATES.parents[1] / "skills" / "flow"
    assert "Run to validated" in read(flow / "SKILL.md")
    assert "validated.md" in read(flow / "bridge.md")
    assert "converge now, finish, or stop" not in read(flow / "seams.md")


def test_brief_tells_the_orchestrator_to_set_the_questions_line_to_a_workspace_file():
    line = next(ln for ln in read(TEMPLATES / "brief.md").splitlines() if "{QUESTIONS_PATH}" in ln)
    assert "`Questions: QUESTIONS.md`" in line and "workspace" in line
    assert "`Questions: none`" in line and "answered" in line
    assert "Questions: none" in read(TEMPLATES / "STATE.md")


def lifetime_section(text: str) -> str:
    match = re.search(r"^## Lifetime\n.*?(?=^## |\Z)", text, re.S | re.M)
    assert match, "no Lifetime section"
    return match.group(0).strip()


def test_brief_has_a_lifetime_section_and_the_helper_contract_repeats_it():
    section = lifetime_section(read(TEMPLATES / "brief.md"))
    for phrase in ("Finish your cycle", "commit", "report", "Never end a turn while a helper you started",
                   "exits the process", "background helpers", "foreground", "resumed"):
        assert phrase in section, phrase
    assert read(TEMPLATES / "helper-contract.md").strip() == section


def test_no_template_or_doc_proposes_a_stop_hook():
    for path in markdown_files():
        assert not re.search(r"stop[- ]hook", read(path), re.I), path.name


def test_the_brief_status_list_is_exactly_what_validate_report_accepts():
    from orchkit import finished
    text = read(TEMPLATES / "brief.md")
    line = next(l for l in text.splitlines() if "put the status line first" in l)
    listed = set(re.findall(r"`(DONE(?:_WITH_CONCERNS)?|BLOCKED|NEEDS_CONTEXT)`", line))
    script = read(finished.validate_report_path())
    codes = set(re.search(r"STATUS_CODES = \(([^)]*)\)", script).group(1).replace('"', "").replace(" ", "").split(","))
    assert listed == codes
    assert f"`{finished.REPORT_NAME}`" in line


def test_state_template_passes_state_check(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHKIT_NOW", "1100000")
    ledger = tmp_path / "ledger.md"
    ledger.write_text("ledger\n")
    os.utime(ledger, (1_100_000, 1_100_000))
    text = read(TEMPLATES / "STATE.md")
    for name in ("{PLAN}", "{UPDATED}", "{LEDGER}"):
        assert name in text, name
    filled = (text.replace("{PLAN}", "plan-a").replace("{UPDATED}", "1970-01-13T17:33:20+00:00")
              .replace("{LEDGER}", str(ledger)))
    state = tmp_path / "STATE.md"
    state.write_text(filled)
    cfg = config.defaults()
    ctx = {"cfg": cfg, "budget_s": 160, "repo_root": tmp_path, "state_dir": tmp_path / "state"}
    (tmp_path / "state").mkdir()
    assert statemd.main(["check", str(state)], ctx) == 0


def test_example_config_loads_and_covers_every_section_and_key(tmp_path):
    cfg = config.load(EXAMPLE)
    assert cfg["project"]["integration_branch"]
    import tomllib
    raw = tomllib.loads(read(EXAMPLE))
    assert set(raw) == set(config.SCHEMA)
    for section, keys in config.SCHEMA.items():
        # budget_usd is shown commented out only: no dollar total stops or asks (operator, 2026-12-22)
        assert set(raw[section]) == set(keys) - {"budget_usd"}, section
    assert "\n# budget_usd = " in read(EXAMPLE)


def test_resume_prompt_reads_state_first():
    text = read(TEMPLATES / "resume-prompt.md")
    assert "STATE.md" in text
    assert text.index("STATE.md") < text.index("ledger")
    assert "first" in text


def test_auditor_brief_names_index_and_no_other_path():
    text = read(TEMPLATES / "auditor-brief.md")
    assert "INDEX.md" in text
    assert "audit-progress.md" in text
    assert "after each area" in text
    assert "as you go" in text
    assert "first unticked area" in text
    paths = set(re.findall(r"[\w./{}-]+\.(?:md|patch|json|py|toml)\b", text)) - {"INDEX.md", "audit-progress.md"}
    assert not [p for p in paths if "/" in p or p.startswith(("area-", "attacks", "minors"))], paths
    assert "/" not in "".join(re.findall(r"`([^`]+)`", text)).replace("{REPORT_PATH}", "")


def enabling_section(text: str) -> str:
    match = re.search(r"^## Enabling\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    assert match, "README has no Enabling section"
    return match.group(1)


def test_readme_enabling_documents_without_doing():
    section = enabling_section(read(README)).lower()
    assert "installs nothing" in section
    for topic in ("post-merge", "sweep", "supervisor"):
        assert topic in section, topic
    assert "```" in section


def strip_enabling_fences(text: str) -> str:
    section = enabling_section(text)
    fenceless = re.sub(r"```.*?```", "", section, flags=re.S)
    return text.replace(section, fenceless)


def test_no_install_command_outside_the_enabling_examples():
    scanned = 0
    for path in markdown_files():
        text = read(path)
        if path == README:
            text = strip_enabling_fences(text)
        scanned += 1
        for rx in INSTALL_PATTERNS:
            assert not rx.search(text), f"{path.name}: {rx.pattern}"
    assert scanned == len(markdown_files()) > 5


def test_install_scan_catches_an_install_outside_the_section():
    bad = "## Enabling\ninstalls nothing\n```\ncrontab -e\n```\n## Other\nrun crontab -e\n"
    stripped = strip_enabling_fences(bad)
    assert INSTALL_PATTERNS[0].search(stripped)
    assert "```" not in enabling_section(stripped)


def test_rubric_doc_lists_the_classifier_table():
    text = read(DOCS / "risk-rubric.md")
    assert sorted(classify.RUBRIC) == ["K0", "K1", "K2", "K3", "K4", "K5", "K6"]
    for key, description in classify.RUBRIC.items():
        assert f"| {key} | {description} |" in text, key
    assert set(re.findall(r"^\| (K\d) \|", text, re.M)) == set(classify.RUBRIC)
    assert "proposed, not applied" in text or "proposed, not applied" in read(DOCS / "mechanical-tier.md")


def test_mechanical_tier_doc_carries_the_definition_and_the_diff():
    text = read(DOCS / "mechanical-tier.md")
    for key, description in classify.MECHANICAL.items():
        assert f"({key})" in text, key
    assert "proposed, not applied" in text
    assert "```diff" in text
    assert "MR-X1" in text


def test_no_template_exceeds_120_lines():
    for name in TEMPLATE_FILES:
        assert len(read(TEMPLATES / name).splitlines()) <= 120, name


def test_every_named_command_is_in_the_cli_table():
    seen = set()
    for path in markdown_files():
        text = read(path)
        for match in re.finditer(r"\borchkit ([a-z][a-z-]*)(?: ([a-z][a-z-]*))?", text):
            command = match.group(1)
            assert command in cli.COMMANDS, f"{path.name}: orchkit {command}"
            if command == "super" and match.group(2):
                assert match.group(2) in cli.SUPER_VERBS, f"{path.name}: orchkit super {match.group(2)}"
            seen.add(command)
    assert {"sweep", "post-merge", "state", "classify", "auditpkg", "super"} <= seen


def test_no_clock_calls_in_this_file():
    me = read(Path(__file__))
    assert "time." + "time" not in me


def test_example_resume_prompt_resolves_to_an_existing_file():
    import tomllib
    raw = tomllib.loads(read(EXAMPLE))
    value = raw["supervisor"]["resume_prompt"]
    assert value, "resume prompt must be set"
    # The package token resolves inside the package, wherever the plugin is installed.
    assert roots.resolve_package_path(value).is_file()
