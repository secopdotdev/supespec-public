"""Agent Validator (BU-04) checks for the Supespec Agent Bundle (spec 011).

`validate-agents` is the gate every rebuilt agent file must pass, so a pass on a
bad agent is the worst failure and a fail on a correct one blocks eight
drafters. This file therefore holds, for each named check of the spec's Named
Checks table, a wrong input that must fail naming that check and a right input
that must pass. A "right" agent here is built from the Agent Contract data
(`good_agent`), not read from `plugins/supespec/agents/`, which still holds the
un-rebuilt originals.

Empty input: every check that requires something fails on an empty agent file.
The prohibitive checks (`no-home-paths`, `report-basename-guard`,
`no-operator-identity`, `no-emphatic-caps`, `no-bare-routing-ids`,
`plugin-root-paths-exist`, `word-budget`) have nothing to flag in an empty
file, so for them the empty file is shown to fail the validator overall
(through the requiring checks) and not to trip them vacuously.

Each test runs the validator against a private copy of the plugin
(`--plugin-root`), so contract, blocks, templates, rubric and map can be broken
on purpose without touching the shipped ones. Nothing here skips.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "supespec"
VALIDATOR = PLUGIN / "scripts" / "validate-agents"
SPEC = ROOT / "specs" / "011-supespec-agent-bundle" / "spec.md"
RUBRIC = PLUGIN / "reference" / "agent-rubric.md"

CONTRACT = json.loads((PLUGIN / "reference" / "agent-contract.json").read_text(encoding="utf-8"))["agents"]
DEFAULT_MAP = json.loads((PLUGIN / "routing" / "default-map.json").read_text(encoding="utf-8"))
SAFETY = (PLUGIN / "reference" / "blocks" / "safety-core.md").read_text(encoding="utf-8").rstrip("\n")
CTX7 = (PLUGIN / "reference" / "blocks" / "ctx7-chain.md").read_text(encoding="utf-8").rstrip("\n")
CTX7_HEAD = CTX7.split(". ", 1)[0] + "."  # the part a body keeps; the failure chain is read on demand
CTX7_POINTER = "${CLAUDE_PLUGIN_ROOT}/reference/blocks/ctx7-chain.md"
CTX7_KEPT = f"{CTX7_HEAD} On a `ctx7` failure, read `{CTX7_POINTER}` first."
NAMES = list(CONTRACT)
COPY_DIRS = (".claude-plugin", "reference", "routing", "scripts", "templates")

# Synthetic identities: the validator derives its deny list at run time, so the
# tests give it a made-up plugin.json author and git identity.
AUTHOR_NAME, AUTHOR_EMAIL = "Pat Examplar", "pat.examplar@example.test"
GIT_NAME, GIT_EMAIL = "Quinn Testwright", "quinn.testwright@example.test"

PER_AGENT_CHECKS = [
    "frontmatter-key-allowlist", "plugin-banned-fields", "name-matches-file", "model-effort-valid",
    "frontmatter-map-drift", "description-pointer", "no-home-paths", "report-basename-guard",
    "no-operator-identity", "tool-allowlist-per-role", "omit-claudemd-set", "safety-core-identical",
    "shared-block-identical", "required-sections", "no-emphatic-caps", "plugin-root-paths-exist",
    "report-template-named", "no-bare-routing-ids", "role-required-phrases", "model-guidance-lines",
    "word-budget",
]
DIRECTORY_CHECKS = ["rubric-grep-rows", "plugin-validate"]
# Prohibitive checks: an empty file gives them nothing to flag.
VACUOUS_ON_EMPTY = {
    "no-home-paths", "report-basename-guard", "no-operator-identity", "no-emphatic-caps",
    "no-bare-routing-ids", "plugin-root-paths-exist", "word-budget", "shared-block-identical",
}


# --- running the validator ---------------------------------------------------


def make_plugin(dest: Path) -> Path:
    """A private plugin copy with an empty agents directory and a synthetic author."""
    dest.mkdir(parents=True)
    for name in COPY_DIRS:
        shutil.copytree(PLUGIN / name, dest / name, ignore=shutil.ignore_patterns("__pycache__"))
    (dest / "agents").mkdir()
    manifest = dest / ".claude-plugin" / "plugin.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["author"] = {"name": AUTHOR_NAME, "email": AUTHOR_EMAIL}
    manifest.write_text(json.dumps(data), encoding="utf-8")
    (dest.parent / "gitconfig").write_text(f"[user]\n\tname = {GIT_NAME}\n\temail = {GIT_EMAIL}\n", encoding="utf-8")
    return dest


@pytest.fixture
def plugin(tmp_path) -> Path:
    return make_plugin(tmp_path / "plugin")


def run(plugin_dir: Path | None, *args: str, path: str | None = None, cwd=None, extra_env=None):
    env = dict(os.environ)
    config = plugin_dir.parent / "gitconfig" if plugin_dir is not None else None
    env["GIT_CONFIG_GLOBAL"] = str(config) if config is not None and config.exists() else "/dev/null"
    env["GIT_CONFIG_SYSTEM"] = "/dev/null"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["HOME"] = str(plugin_dir.parent) if plugin_dir is not None else env.get("HOME", "/")
    if path is not None:
        env["PATH"] = path
    env.update(extra_env or {})
    cmd = [sys.executable, "-I", str(VALIDATOR)]
    if plugin_dir is not None:
        cmd += ["--plugin-root", str(plugin_dir)]
    if cwd is None and plugin_dir is not None:
        cwd = plugin_dir.parent  # not a git repository: the validator's identity list then comes from config only
    return subprocess.run(cmd + list(args), capture_output=True, text=True, env=env, cwd=cwd, timeout=180)


def failed(result, check: str) -> bool:
    return any(line.startswith(f"FAIL {check}:") for line in result.stderr.splitlines())


def warned(result, check: str) -> bool:
    return any(line.startswith(f"WARN {check}:") for line in result.stderr.splitlines())


def fail_lines(result) -> list[str]:
    return [ln for ln in result.stderr.splitlines() if ln.startswith("FAIL ")]


def put(plugin_dir: Path, name: str, text: str) -> Path:
    path = plugin_dir / "agents" / f"{name}.md"
    path.write_text(text, encoding="utf-8")
    return path


# --- a right agent, built from the contract and the default map ---------------


def model_of(name: str) -> str:
    return DEFAULT_MAP["agents"][f"supespec:{name}"]["model"]


def effort_of(name: str) -> str:
    return DEFAULT_MAP["agents"][f"supespec:{name}"]["effort"]


def phrases_of(name: str) -> list[str]:
    spec = CONTRACT[name]
    inherited = phrases_of(spec["inherits"]) if "inherits" in spec else []
    return inherited + spec["phrases"]


# A lean Sonnet scope line. It does not carry executor-sonnet's contract phrase; that one reaches executor-sonnet
# through its own contract phrases, which `good_agent` lists in the Approach rules.
SONNET_GUIDE = "Stay inside the brief; name any extra you add. Run the real check. Keep going until the check passes."


def good_agent(name: str) -> str:
    spec = CONTRACT[name]
    model = model_of(name)
    front = [
        "---",
        f"name: {name}",
        "description: Model and effort per the supespec routing map",
        f"tools: {', '.join(spec['tools'])}",
        f"model: {model}",
        f"effort: {effort_of(name)}",
        f"omitClaudeMd: {'true' if spec['omitClaudeMd'] else 'false'}",
    ]
    if spec["maxTurns"] is not None:
        front.append(f"maxTurns: {spec['maxTurns']}")
    if "autoCompactWindow" in spec:
        front.append(f"autoCompactWindow: {spec['autoCompactWindow']}")
    front.append("---")
    guide = {
        "haiku": "Run the real check and paste its output before DONE. Keep going until it passes.",
        "sonnet": SONNET_GUIDE,
        "opus": "End with the status line; a text-only end is not completion.",
    }[model]
    templates = [spec["template"]] + ([spec["root_cause_template"]] if "root_cause_template" in spec else [])
    named = " and ".join(f"`${{CLAUDE_PLUGIN_ROOT}}/templates/{t}`" for t in templates)
    report = (
        f"Copy {named}, fill every field, run `python3 -I ${{CLAUDE_PLUGIN_ROOT}}/scripts/validate-report <file>` "
        "until exit 0, then reply with the status line and the report path."
    )
    phrases = phrases_of(name)
    if "approach_bullets_max" in spec:
        approach = "\n".join(f"- {p}" for p in phrases) + "\n- Resume a child with SendMessage."
    else:
        approach = "1. Read the brief.\n2. Do the work.\n3. Report.\n\nRules: " + "; ".join(phrases) + "."
    if name in ("lookup-haiku", "researcher-sonnet"):
        approach += "\n\n" + CTX7_KEPT
    body = (
        f"\n# Role\n\nYou are {name}.\n\n# Scope\n\n{guide}\n\n# Safety core\n\n{SAFETY}\n\n"
        f"# Approach\n\n{approach}\n\n# Constraints\n\nTouch only what the brief names.\n\n# Report\n\n{report}\n"
    )
    return "\n".join(front) + "\n" + body


def body_words(text: str) -> int:
    return len(text.split("\n---\n", 1)[1].split())


def sub(old: str, new: str):
    def mutate(text: str) -> str:
        assert old in text, f"mutant target {old!r} is not in the agent"
        return text.replace(old, new, 1)

    return mutate


def append_body(extra: str):
    return lambda text: text.rstrip("\n") + "\n\n" + extra + "\n"


def empty_scope(text: str) -> str:
    """The same agent with an empty `# Scope` section (its keep-going line moved to Constraints)."""
    scope = text.split("\n# Scope\n", 1)[1].split("\n# Safety core\n", 1)[0]
    out = text.replace(scope, "\n", 1)
    return out.replace("# Constraints\n\n", "# Constraints\n\nKeep going until the check passes. ", 1)


def drop_phrase(phrase: str):
    def mutate(text: str) -> str:
        out, n = re.subn(re.escape(phrase), "", text, flags=re.I)
        assert n, f"phrase {phrase!r} is not in the agent"
        return out

    return mutate


# --- right input -------------------------------------------------------------


@pytest.mark.parametrize("name", NAMES)
def test_right_agent_passes_alone(plugin, name):
    put(plugin, name, good_agent(name))
    result = run(plugin, "--agent", name)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert "0 failure(s)" in result.stdout


def test_right_full_directory_passes_every_check(plugin):
    for name in NAMES:
        put(plugin, name, good_agent(name))
    stub = plugin.parent / "bin"
    stub.mkdir()
    claude = stub / "claude"
    claude.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    claude.chmod(claude.stat().st_mode | stat.S_IXUSR)
    result = run(plugin, path=f"{stub}:{os.environ['PATH']}")
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert f"{len(NAMES)} agent(s) checked, 0 failure(s)" in result.stdout


def test_stray_file_in_the_agents_directory_fails_the_rubric_row(plugin):
    populate(plugin)
    (plugin / "agents" / "notes.txt").write_text("not an agent", encoding="utf-8")
    result = run(plugin, "--skip-plugin-validate")
    assert result.returncode == 1
    assert failed(result, "rubric-grep-rows") and "notes.txt" in result.stderr


def test_one_agent_passes_alone_while_the_rest_are_absent(plugin):
    put(plugin, "lookup-haiku", good_agent("lookup-haiku"))
    result = run(plugin, "--agent", "lookup-haiku")
    assert result.returncode == 0, result.stderr


def test_right_variants_still_pass(plugin):
    # tools in another order, Stop conditions heading,
    # phrases in other case, wrapped, in backticks; descriptions that name the map in the other accepted forms.
    reviewer = good_agent("reviewer-sonnet")
    tools = ", ".join(reversed(CONTRACT["reviewer-sonnet"]["tools"]))
    reviewer = sub(f"tools: {', '.join(CONTRACT['reviewer-sonnet']['tools'])}", f"tools: {tools}")(reviewer)
    reviewer = sub("# Constraints", "# Stop conditions")(reviewer)
    reviewer = sub("zero findings", "ZERO\n  `findings`")(reviewer)
    put(plugin, "reviewer-sonnet", reviewer)
    assert run(plugin, "--agent", "reviewer-sonnet").returncode == 0
    other = sub("Model and effort per the supespec routing map", "see default-map.json for model and effort")(
        good_agent("executor-sonnet")
    )
    put(plugin, "executor-sonnet", other)
    result = run(plugin, "--agent", "executor-sonnet")
    assert result.returncode == 0, result.stderr


# --- wrong input, one case per way a check can fail ---------------------------

BANNED = ["permissionMode", "hooks", "mcpServers", "initialPrompt", "skills", "memory", "isolation"]
HEADINGS = ["Role", "Scope", "Safety core", "Approach", "Report"]

WRONG = [
    # frontmatter-key-allowlist
    ("frontmatter-key-allowlist", "executor-sonnet", sub("effort: medium\n", "effort: medium\nbogus: 1\n")),
    ("frontmatter-key-allowlist", "lookup-haiku", sub("maxTurns: 40", "maxturns: 40")),
    ("frontmatter-key-allowlist", "executor-sonnet", sub("name: executor-sonnet\n", "")),
    ("frontmatter-key-allowlist", "executor-sonnet", sub("description: Model and effort per the supespec routing map\n", "")),
    ("frontmatter-key-allowlist", "executor-sonnet", lambda t: t.replace("---\n", "", 1)),
    ("frontmatter-key-allowlist", "executor-sonnet", lambda t: t.replace("\n---\n", "\n", 1)),
    ("frontmatter-key-allowlist", "executor-sonnet", sub("model: sonnet\n", "model: sonnet\nmodel: sonnet\n")),
    # plugin-banned-fields
    *[
        ("plugin-banned-fields", "executor-sonnet", sub("effort: medium\n", f"effort: medium\n{key}: x\n"))
        for key in BANNED
    ],
    ("plugin-banned-fields", "executor-sonnet", sub("effort: medium\n", "effort: medium\nHooks: x\n")),
    # name-matches-file
    ("name-matches-file", "executor-sonnet", sub("name: executor-sonnet", "name: executor-other")),
    ("name-matches-file", "executor-sonnet", sub("name: executor-sonnet", "name: supespec:executor-sonnet")),
    ("name-matches-file", "executor-sonnet", sub("name: executor-sonnet", "name: Executor-Sonnet")),
    # model-effort-valid
    ("model-effort-valid", "executor-sonnet", sub("model: sonnet", "model: gpt")),
    ("model-effort-valid", "executor-sonnet", sub("model: sonnet", "model: ${MODEL}")),
    ("model-effort-valid", "executor-sonnet", sub("effort: medium", "effort: ${EFFORT}")),
    ("model-effort-valid", "executor-sonnet", sub("effort: medium", "effort: unpinned")),
    ("model-effort-valid", "executor-haiku", sub("effort: medium", "effort: high")),
    ("model-effort-valid", "executor-sonnet", sub("model: sonnet\n", "")),
    ("model-effort-valid", "executor-sonnet", sub("effort: medium\n", "")),
    # omit-claudemd-set: the Haiku seats' compaction window is pinned too
    ("omit-claudemd-set", "executor-haiku", sub("autoCompactWindow: 100000\n", "")),
    ("omit-claudemd-set", "lookup-haiku", sub("autoCompactWindow: 100000", "autoCompactWindow: 200000")),
    ("omit-claudemd-set", "executor-sonnet", sub("effort: medium\n", "effort: medium\nautoCompactWindow: 100000\n")),
    # frontmatter-map-drift
    ("frontmatter-map-drift", "executor-sonnet", sub("effort: medium", "effort: high")),
    ("frontmatter-map-drift", "reviewer-sonnet", sub("model: sonnet", "model: opus")),
    ("frontmatter-map-drift", "executor-opus", sub("effort: low", "effort: medium")),
    # description-pointer
    ("description-pointer", "executor-sonnet", sub("Model and effort per the supespec routing map",
                                                   "Model and effort per the supespec routing map and then some more words")),
    ("description-pointer", "executor-sonnet", sub("Model and effort per the supespec routing map",
                                                   "Model and effort per the routing map in ~/x")),
    ("description-pointer", "executor-sonnet", sub("Model and effort per the supespec routing map", "See the model table")),
    ("description-pointer", "executor-sonnet", sub("description: Model and effort per the supespec routing map", 'description: ""')),
    ("description-pointer", "executor-sonnet", sub("description: Model and effort per the supespec routing map",
                                                   'description: "See ~/.claude/model-routing.md"')),
    # no-home-paths
    ("no-home-paths", "executor-sonnet", append_body("Keep notes in ~/" + "notes.")),
    ("no-home-paths", "executor-sonnet", append_body("Read $" + "HOME config.")),
    ("no-home-paths", "executor-sonnet", append_body("Read $" + "{HOME} config.")),
    ("no-home-paths", "executor-sonnet", append_body("Open /" + "home/someone/x.")),
    ("no-home-paths", "executor-sonnet", append_body("Notes in `~" + "/x`.")),
    # only the exact safety block may name home paths: a second or an edited copy of one of its lines still fails
    ("no-home-paths", "executor-sonnet", append_body(SAFETY.split("\n")[1])),
    # report-basename-guard
    *[
        ("report-basename-guard", "executor-sonnet", append_body(f"Write the output to `{p}`."))
        for p in (
            "reviews/report-x.md", "Summary.md", "findings.md", "out/ANALYSIS-1.md", "**report.md**",
            "path=summary.md", "${CLAUDE_PLUGIN_ROOT}/reference/report-x.md", "docs/templates/report-x.md",
            "templates/report-x.md", "reports.md", "x/analysis.MD",
            "docs/templates/report-implement.md", "report-x.md", "out/report-implement.md", "Report-Implement.md",
        )
    ],
    # no-operator-identity
    ("no-operator-identity", "executor-sonnet", append_body(f"Written by {AUTHOR_NAME}.")),
    ("no-operator-identity", "executor-sonnet", append_body(f"Written by {AUTHOR_NAME.upper()}.")),
    ("no-operator-identity", "executor-sonnet", append_body(f"Mail {AUTHOR_EMAIL}.")),
    ("no-operator-identity", "executor-sonnet", append_body(f"Commit as {GIT_NAME}.")),
    ("no-operator-identity", "executor-sonnet", append_body(f"Commit as <{GIT_EMAIL}>.")),
    ("no-operator-identity", "executor-sonnet", append_body("Ask someone@corp.example.")),
    # tool-allowlist-per-role
    ("tool-allowlist-per-role", "executor-sonnet", sub("Bash, Edit", "Bash, Edit, Agent")),
    ("tool-allowlist-per-role", "reviewer-sonnet", sub("Bash, Write", "Bash, Edit, Write")),
    ("tool-allowlist-per-role", "reviewer-sonnet", sub("Bash, Write\n", "Bash\n")),
    ("tool-allowlist-per-role", "executor-sonnet", lambda t: re.sub(r"^tools: .*\n", "", t, flags=re.M)),
    ("tool-allowlist-per-role", "executor-sonnet", sub("tools: Read,", "tools: Read, Read,")),
    ("tool-allowlist-per-role", "orchestrator-sonnet", sub("tools: Agent, ", "tools: ")),
    ("tool-allowlist-per-role", "debugger-sonnet", sub("Bash, Write\n", "Bash, Write, Skill\n")),
    # omit-claudemd-set
    ("omit-claudemd-set", "executor-haiku", sub("omitClaudeMd: true", "omitClaudeMd: false")),
    ("omit-claudemd-set", "executor-haiku", lambda t: t.replace("omitClaudeMd: true\n", "")),
    ("omit-claudemd-set", "reviewer-sonnet", sub("omitClaudeMd: true", "omitClaudeMd: false")),
    ("omit-claudemd-set", "reviewer-sonnet", lambda t: t.replace("omitClaudeMd: true\n", "")),
    ("omit-claudemd-set", "debugger-sonnet", sub("omitClaudeMd: true", "omitClaudeMd: false")),
    ("omit-claudemd-set", "debugger-sonnet", lambda t: t.replace("omitClaudeMd: true\n", "")),
    ("omit-claudemd-set", "auditor-opus", sub("omitClaudeMd: true", "omitClaudeMd: false")),
    ("omit-claudemd-set", "orchestrator-sonnet", lambda t: t.replace("omitClaudeMd: true\n", "")),
    ("omit-claudemd-set", "reviewer-sonnet", sub("omitClaudeMd: true", "omitClaudeMd: yes")),
    ("omit-claudemd-set", "lookup-haiku", sub("maxTurns: 40", "maxTurns: 41")),
    ("omit-claudemd-set", "researcher-sonnet", lambda t: t.replace("maxTurns: 250\n", "")),
    ("omit-claudemd-set", "reviewer-sonnet", sub("omitClaudeMd: true\n", "omitClaudeMd: true\nmaxTurns: 10\n")),
    # safety-core-identical
    ("safety-core-identical", "executor-sonnet", sub("Never route around.", "Never route round.")),
    ("safety-core-identical", "executor-sonnet", sub(SAFETY + "\n", "")),
    ("safety-core-identical", "executor-sonnet", lambda t: t.replace(SAFETY + "\n", "", 1).replace("# Role\n", "# Role\n" + SAFETY + "\n", 1)),
    ("safety-core-identical", "executor-sonnet", lambda t: t.replace(SAFETY, "\n".join("> " + ln for ln in SAFETY.split("\n")), 1)),
    ("safety-core-identical", "executor-sonnet", sub(SAFETY, SAFETY.replace("\n", "\r\n"))),
    # shared-block-identical
    ("shared-block-identical", "lookup-haiku", sub("`ctx7 library <name>", "`ctx7 lookup <name>")),
    ("shared-block-identical", "researcher-sonnet", sub(CTX7_KEPT, "Use ctx7.")),
    ("shared-block-identical", "researcher-sonnet", sub(CTX7_POINTER, "reference/blocks/ctx7-chain.md")),
    ("shared-block-identical", "lookup-haiku", sub(f" On a `ctx7` failure, read `{CTX7_POINTER}` first.", "")),
    # required-sections
    *[
        ("required-sections", "executor-sonnet", sub(f"\n# {h}\n", f"\n## {h}\n"))
        for h in HEADINGS
    ],
    ("required-sections", "executor-sonnet", lambda t: t.replace("\n# Constraints\n", "\n## Constraints\n", 1)),
    ("required-sections", "executor-sonnet", sub("\n# Report\n", "\n```\n# Report\n```\n")),
    ("required-sections", "executor-sonnet", sub("\n# Role\n", "\n# role\n")),
    # no-emphatic-caps
    *[
        ("no-emphatic-caps", "executor-sonnet", append_body(f"This is {word} here."))
        for word in ("NEVER", "MUST", "ALWAYS", "IMPORTANT", "CRITICAL")
    ],
    ("no-emphatic-caps", "executor-sonnet", append_body("Use `ok` but NEVER skip.")),
    # plugin-root-paths-exist
    ("plugin-root-paths-exist", "executor-sonnet", append_body("Read `${CLAUDE_PLUGIN_ROOT}/nope/x.md`.")),
    ("plugin-root-paths-exist", "executor-sonnet", append_body("Read `${CLAUDE_PLUGIN_ROOT}/reference/missing.md`.")),
    ("plugin-root-paths-exist", "executor-sonnet", append_body("Read `${CLAUDE_PLUGIN_ROOT}/../outside`.")),
    ("plugin-root-paths-exist", "executor-sonnet", append_body("Read `${CLAUDE_PLUGIN_ROOT}/nodir/<file>`.")),
    ("plugin-root-paths-exist", "executor-sonnet", append_body("Read $CLAUDE_PLUGIN_ROOT/reference/handoff-contract.md now.")),
    # report-template-named
    ("report-template-named", "executor-sonnet", sub("report-implement.md", "report-other.md")),
    ("report-template-named", "executor-sonnet", sub("validate-report", "validate-rpt")),
    ("report-template-named", "auditor-opus", lambda t: t.replace("`${CLAUDE_PLUGIN_ROOT}/templates/task-handoff.md`", "the handoff")),
    ("report-template-named", "reviewer-sonnet", lambda t: t.replace("`${CLAUDE_PLUGIN_ROOT}/templates/report-review.md`", "the template")),
    # no-bare-routing-ids
    ("no-bare-routing-ids", "executor-sonnet", append_body("Seat MR-12 applies.")),
    ("no-bare-routing-ids", "executor-sonnet", append_body("Use the T2 seat.")),
    ("no-bare-routing-ids", "executor-sonnet", append_body("Use the T<n> seat.")),
    ("no-bare-routing-ids", "executor-sonnet", append_body("Tiers T1 and T4.")),
    # model-guidance-lines
    ("model-guidance-lines", "lookup-haiku", sub("Run the real check and paste its output before DONE. ", "")),
    ("model-guidance-lines", "lookup-haiku", sub(" Keep going until it passes.", "")),
    ("model-guidance-lines", "researcher-sonnet", lambda t: empty_scope(t)),
    ("model-guidance-lines", "researcher-sonnet", sub(" Keep going until the check passes.", "")),
    ("model-guidance-lines", "debugger-sonnet", lambda t: empty_scope(t)),
    ("model-guidance-lines", "auditor-opus", append_body("Think carefully before each cut.")),
    ("model-guidance-lines", "auditor-opus", append_body("Please `think carefully`.")),
    ("model-guidance-lines", "executor-opus", lambda t: t.replace("status line", "status")),
]


def wrong_id(case):
    check, agent, _ = case
    return f"{check}-{agent}"


@pytest.mark.parametrize("case", WRONG, ids=[f"{c}-{a}-{i}" for i, (c, a, _) in enumerate(WRONG)])
def test_wrong_agent_fails_its_check(plugin, case):
    check, agent, mutate = case
    put(plugin, agent, mutate(good_agent(agent)))
    result = run(plugin, "--agent", agent)
    assert result.returncode == 1, (result.returncode, result.stderr)
    assert failed(result, check), result.stderr


def test_a_home_path_in_supespecs_own_safety_lines_fails_even_when_the_block_file_holds_it(plugin):
    path = "Keep notes in ~/" + "notes."
    block = plugin / "reference" / "blocks" / "safety-core.md"
    block.write_text(SAFETY + "\n- " + path + "\n", encoding="utf-8")
    put(plugin, "executor-sonnet", good_agent("executor-sonnet").replace(SAFETY, SAFETY + "\n- " + path, 1))
    result = run(plugin, "--agent", "executor-sonnet")
    assert result.returncode == 1 and failed(result, "no-home-paths"), result.stderr


def test_every_per_agent_check_has_wrong_input_cases():
    covered = {check for check, _, _ in WRONG}
    covered |= {"role-required-phrases", "word-budget", "name-matches-file", "tool-allowlist-per-role"}
    assert set(PER_AGENT_CHECKS) <= covered


@pytest.mark.parametrize("name", NAMES)
def test_dropping_a_contract_phrase_fails_role_required_phrases(plugin, name):
    phrase = CONTRACT[name]["phrases"][-1]
    put(plugin, name, drop_phrase(phrase)(good_agent(name)))
    result = run(plugin, "--agent", name)
    assert result.returncode == 1
    assert failed(result, "role-required-phrases"), result.stderr
    assert phrase in result.stderr


def test_haiku_executor_needs_numbered_steps(plugin):
    text = good_agent("executor-haiku")
    text = sub("1. Read the brief.\n2. Do the work.\n3. Report.\n", "Read the brief, do the work, report.\n")(text)
    put(plugin, "executor-haiku", text)
    result = run(plugin, "--agent", "executor-haiku")
    assert failed(result, "role-required-phrases"), result.stderr
    assert "numbered" in result.stderr


def test_orchestrator_approach_has_at_most_twelve_bullets(plugin):
    text = good_agent("orchestrator-sonnet")
    put(plugin, "orchestrator-sonnet", text)
    assert run(plugin, "--agent", "orchestrator-sonnet").returncode == 0
    extra = "\n".join(f"- extra bullet {i}" for i in range(12 - len(CONTRACT["orchestrator-sonnet"]["phrases"]) - 1))
    twelve = sub("- Resume a child with SendMessage.", "- Resume a child with SendMessage.\n" + extra)(text)
    put(plugin, "orchestrator-sonnet", twelve)
    assert run(plugin, "--agent", "orchestrator-sonnet").returncode == 0
    thirteen = sub("- Resume a child with SendMessage.", "- Resume a child with SendMessage.\n" + extra + "\n- one more")(text)
    put(plugin, "orchestrator-sonnet", thirteen)
    result = run(plugin, "--agent", "orchestrator-sonnet")
    assert failed(result, "role-required-phrases"), result.stderr
    assert "Approach" in result.stderr


def test_a_phrase_with_its_space_removed_is_not_found(plugin):
    text = sub("own tests", "owntests")(good_agent("executor-sonnet"))
    put(plugin, "executor-sonnet", text)
    assert failed(run(plugin, "--agent", "executor-sonnet"), "role-required-phrases")


# --- empty input -----------------------------------------------------------------


@pytest.fixture(scope="module")
def empty_run(tmp_path_factory):
    plugin_dir = make_plugin(tmp_path_factory.mktemp("empty") / "plugin")
    put(plugin_dir, "executor-sonnet", "")
    return run(plugin_dir, "--agent", "executor-sonnet")


def test_empty_agent_file_exits_1(empty_run):
    assert empty_run.returncode == 1, empty_run.stderr


@pytest.mark.parametrize("check", [c for c in PER_AGENT_CHECKS if c not in VACUOUS_ON_EMPTY])
def test_empty_agent_file_fails_each_requiring_check(empty_run, check):
    assert failed(empty_run, check), empty_run.stderr


@pytest.mark.parametrize("check", sorted(VACUOUS_ON_EMPTY - {"shared-block-identical"}))
def test_empty_agent_file_does_not_trip_prohibitive_checks(empty_run, check):
    assert not failed(empty_run, check), empty_run.stderr
    assert fail_lines(empty_run)  # it still fails overall


def test_empty_file_for_a_shared_block_agent_fails_shared_block(plugin):
    put(plugin, "lookup-haiku", "")
    result = run(plugin, "--agent", "lookup-haiku")
    assert failed(result, "shared-block-identical"), result.stderr


def test_whitespace_only_and_binary_agent_files_exit_1(plugin):
    put(plugin, "executor-sonnet", "\n\n  \n")
    assert run(plugin, "--agent", "executor-sonnet").returncode == 1
    (plugin / "agents" / "executor-sonnet.md").write_bytes(b"---\nname: \xff\xfe\n---\n")
    result = run(plugin, "--agent", "executor-sonnet")
    assert result.returncode == 1
    assert fail_lines(result)


def test_empty_agents_directory_exits_1(plugin):
    result = run(plugin, "--skip-plugin-validate")
    assert result.returncode == 1, result.stderr
    for name in NAMES:
        assert f"FAIL name-matches-file: {name}:" in result.stderr


def test_missing_agent_among_the_nine_exits_1(plugin):
    for name in NAMES:
        if name != "lookup-haiku":
            put(plugin, name, good_agent(name))
    result = run(plugin, "--skip-plugin-validate")
    assert result.returncode == 1
    assert "FAIL name-matches-file: lookup-haiku:" in result.stderr


def test_extra_agent_file_outside_the_contract_fails(plugin):
    for name in NAMES:
        put(plugin, name, good_agent(name))
    put(plugin, "extra-sonnet", good_agent("executor-sonnet").replace("name: executor-sonnet", "name: extra-sonnet"))
    result = run(plugin, "--skip-plugin-validate")
    assert result.returncode == 1
    assert failed(result, "tool-allowlist-per-role")
    assert "extra-sonnet" in result.stderr


# --- name-matches-file: built-ins and duplicates ---------------------------------------


def test_builtin_collision_fails(plugin):
    text = good_agent("executor-sonnet").replace("name: executor-sonnet", "name: general-purpose")
    put(plugin, "general-purpose", text)
    result = run(plugin, "--agent", "general-purpose")
    assert result.returncode == 1
    assert failed(result, "name-matches-file")
    assert "built-in" in result.stderr


def test_duplicate_names_fail(plugin):
    put(plugin, "executor-sonnet", good_agent("executor-sonnet"))
    put(plugin, "copy", good_agent("executor-sonnet"))
    result = run(plugin, "--agent", "executor-sonnet")
    assert result.returncode == 1
    assert "duplicate" in result.stderr
    assert failed(result, "name-matches-file")


# --- frontmatter drift is against the default map, not the merged map -----------------------


def test_drift_reads_the_default_map_not_a_project_override(plugin, tmp_path):
    repo = tmp_path / "project"
    (repo / ".supespec").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env={**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null"})
    override = {"schema": 2, "agents": {"supespec:executor-sonnet": {"effort": "high"}}}
    (repo / ".supespec" / "routing-map.json").write_text(json.dumps(override), encoding="utf-8")
    put(plugin, "executor-sonnet", good_agent("executor-sonnet"))
    result = run(plugin, "--agent", "executor-sonnet", cwd=repo)
    assert result.returncode == 0, result.stderr
    merged = subprocess.run(["bash", str(plugin / "routing" / "resolve-route"), "map"], capture_output=True, text=True, cwd=repo)
    assert json.loads(merged.stdout)["agents"]["supespec:executor-sonnet"]["effort"] == "high"
    put(plugin, "executor-sonnet", sub("effort: medium", "effort: high")(good_agent("executor-sonnet")))
    assert failed(run(plugin, "--agent", "executor-sonnet", cwd=repo), "frontmatter-map-drift")


def test_drift_follows_the_default_map_when_it_changes(plugin):
    map_path = plugin / "routing" / "default-map.json"
    data = json.loads(map_path.read_text(encoding="utf-8"))
    data["agents"]["supespec:executor-sonnet"]["effort"] = "high"
    map_path.write_text(json.dumps(data), encoding="utf-8")
    put(plugin, "executor-sonnet", good_agent("executor-sonnet"))
    assert failed(run(plugin, "--agent", "executor-sonnet"), "frontmatter-map-drift")
    put(plugin, "executor-sonnet", sub("effort: medium", "effort: high")(good_agent("executor-sonnet")))
    assert not failed(run(plugin, "--agent", "executor-sonnet"), "frontmatter-map-drift")


# --- basename guard: right inputs -----------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "bu02-executor-report.md", "<unit>-review.md", "reviews/bu04-review.md", "my_report.md",
        "plans/final-summary-of-plan.md", "${CLAUDE_PLUGIN_ROOT}/templates/report-review.md",
        "${CLAUDE_PLUGIN_ROOT}/templates/report-*.md", "${CLAUDE_PLUGIN_ROOT}/templates/report-<kind>.md",
        "plugins/supespec/templates/report-plan.md", "reports/", "report.mdx",
        # F2: a bare or relative template name is a read, and a dotted name does not start with `report`
        "report-implement.md", "report-diagnose.md", "templates/report-implement.md", "report-<kind>.md",
        "report-*.md", "templates/report-<kind>.md", "notes.report.md", "x/.report.md",
    ],
)
def test_basename_guard_passes_safe_and_template_read_paths(plugin, path):
    put(plugin, "executor-sonnet", append_body(f"Read or write `{path}` as named.")(good_agent("executor-sonnet")))
    result = run(plugin, "--agent", "executor-sonnet")
    assert not failed(result, "report-basename-guard"), result.stderr


# --- identity: right inputs and no hard-coded identity -----------------------------------


def test_identity_check_allows_package_versions_and_other_names(plugin):
    text = append_body("Install `pkg@1.2.3`, then ask Pat or Quinn about Examplar.")(good_agent("executor-sonnet"))
    put(plugin, "executor-sonnet", text)
    result = run(plugin, "--agent", "executor-sonnet")
    assert not failed(result, "no-operator-identity"), result.stderr


def test_identity_check_works_when_git_has_no_identity(plugin):
    (plugin.parent / "gitconfig").unlink()
    put(plugin, "executor-sonnet", good_agent("executor-sonnet"))
    result = run(plugin, "--agent", "executor-sonnet")
    assert result.returncode == 0, result.stderr


def test_basename_guard_message_states_the_exemption(plugin):
    put(plugin, "executor-sonnet", append_body("Write to `out/summary.md`.")(good_agent("executor-sonnet")))
    result = run(plugin, "--agent", "executor-sonnet")
    assert failed(result, "report-basename-guard")
    assert "exempt" in result.stderr and "${CLAUDE_PLUGIN_ROOT}/templates/" in result.stderr


# F3: the deny list also holds the repo's commit authors and matches a name wrapped over a line break.
LOG_NAME, LOG_HANDLE, LOG_EMAIL = "Rowan Logwright", "logwrightdev", "rowan@logwright.example"


def commit_in(plugin_dir: Path, author: str, email: str) -> None:
    env = {
        **os.environ, "GIT_AUTHOR_NAME": author, "GIT_AUTHOR_EMAIL": email, "GIT_COMMITTER_NAME": author,
        "GIT_COMMITTER_EMAIL": email, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
    }
    subprocess.run(["git", "init", "-q"], cwd=plugin_dir, check=True, env=env)
    subprocess.run(["git", "add", "-A"], cwd=plugin_dir, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "x"], cwd=plugin_dir, check=True, env=env)


@pytest.mark.parametrize(
    "mention",
    [
        f"Written by {AUTHOR_NAME.split()[0]}\n{AUTHOR_NAME.split()[1]}.",
        f"Written by {GIT_NAME.split()[0]}\n  {GIT_NAME.split()[1]}.",
        f"Written by {AUTHOR_NAME.split()[0]}   {AUTHOR_NAME.split()[1]}.",
    ],
    ids=["plugin-author-wrapped", "git-name-wrapped-indented", "plugin-author-extra-spaces"],
)
def test_identity_name_split_over_whitespace_fails(plugin, mention):
    put(plugin, "executor-sonnet", append_body(mention)(good_agent("executor-sonnet")))
    result = run(plugin, "--agent", "executor-sonnet")
    assert failed(result, "no-operator-identity"), result.stderr


@pytest.mark.parametrize("mention", [f"By {LOG_NAME}.", f"By {LOG_NAME.upper()}.", f"By {LOG_HANDLE}.", f"Mail {LOG_EMAIL}.",
                                     f"By {LOG_NAME.split()[0]}\n{LOG_NAME.split()[1]}."])
def test_identity_commit_authors_of_the_repo_are_denied(plugin, mention):
    commit_in(plugin, LOG_NAME, LOG_EMAIL)
    commit_in(plugin, LOG_HANDLE, LOG_EMAIL)
    put(plugin, "executor-sonnet", append_body(mention)(good_agent("executor-sonnet")))
    result = run(plugin, "--agent", "executor-sonnet", cwd=plugin)
    assert failed(result, "no-operator-identity"), result.stderr


def test_identity_commit_authors_of_the_repo_are_not_denied_when_clean_or_generic(plugin):
    commit_in(plugin, "Claude", "noreply@example.test")
    put(plugin, "executor-sonnet", append_body("Claude Code runs this; ask the repo owner.")(good_agent("executor-sonnet")))
    result = run(plugin, "--agent", "executor-sonnet", cwd=plugin)
    assert not failed(result, "no-operator-identity"), result.stderr
    assert result.returncode == 0, result.stderr


def test_description_may_say_default_map(plugin):
    text = sub("Model and effort per the supespec routing map", "Model and effort: see the default map")(good_agent("executor-sonnet"))
    put(plugin, "executor-sonnet", text)
    assert run(plugin, "--agent", "executor-sonnet").returncode == 0


# F1: the scope and keep-going lines are derived per agent from the contract, not forced on every Sonnet body.
LEAN_SONNET_SCOPE = {
    "reviewer-sonnet": "Read-only on the tree; write only the one report path the brief names. Run the real check. Keep going until the review is complete.",
    "researcher-sonnet": "Answer the brief's question only. Do not stop until every claim has a source.",
    "debugger-sonnet": "Diagnose and propose; do not edit the tree. Keep working until the cause is proven or unproven.",
    "orchestrator-sonnet": "Dispatch and record only; never edit a child's files. Keep going until every child has reported.",
}


@pytest.mark.parametrize("name", list(LEAN_SONNET_SCOPE))
def test_lean_paraphrased_sonnet_body_passes_the_guidance_check(plugin, name):
    text = sub(SONNET_GUIDE, LEAN_SONNET_SCOPE[name])(good_agent(name))
    assert "no extras" not in text.lower()
    put(plugin, name, text)
    result = run(plugin, "--agent", name)
    assert not failed(result, "model-guidance-lines"), result.stderr
    assert result.returncode == 0, result.stderr


def test_executor_sonnet_still_needs_its_own_contract_scope_phrase(plugin):
    put(plugin, "executor-sonnet", drop_phrase("declared under scope extension")(good_agent("executor-sonnet")))
    result = run(plugin, "--agent", "executor-sonnet")
    assert failed(result, "role-required-phrases") and "declared under scope extension" in result.stderr


# F6: misleading messages name the real problem.
def test_crlf_line_endings_are_named(plugin):
    put(plugin, "lookup-haiku", good_agent("lookup-haiku").replace("\n", "\r\n"))
    result = run(plugin, "--agent", "lookup-haiku")
    assert result.returncode == 1
    assert "CRLF" in result.stderr
    assert any("safety-core-identical" in ln and "CRLF" in ln for ln in result.stderr.splitlines())


def test_yaml_list_tools_are_named_once(plugin):
    text = good_agent("executor-sonnet")
    tools = ", ".join(CONTRACT["executor-sonnet"]["tools"])
    listed = "tools:\n" + "".join(f"  - {t}\n" for t in CONTRACT["executor-sonnet"]["tools"])
    put(plugin, "executor-sonnet", sub(f"tools: {tools}\n", listed)(text))
    result = run(plugin, "--agent", "executor-sonnet")
    assert result.returncode == 1
    assert sum("YAML list" in ln for ln in result.stderr.splitlines()) == 1, result.stderr
    assert "one line" in result.stderr


def test_bracketed_tools_are_named(plugin):
    tools = ", ".join(CONTRACT["executor-sonnet"]["tools"])
    text = sub(f"tools: {tools}\n", f"tools: [{tools}]\n")(good_agent("executor-sonnet"))
    put(plugin, "executor-sonnet", text)
    result = run(plugin, "--agent", "executor-sonnet")
    assert failed(result, "tool-allowlist-per-role")
    assert "brackets" in result.stderr


def test_no_script_or_test_hard_codes_the_operator_identity():
    author = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["author"]
    for path in (VALIDATOR, Path(__file__)):
        text = path.read_text(encoding="utf-8").lower()
        for value in filter(None, (author["name"], author.get("email"))):
            assert value.lower() not in text, f"{path.name} holds the operator identity"


# --- emphatic caps and bare ids: right inputs ---------------------------------------------


def test_emphatic_words_pass_inside_backticks_and_inside_longer_words(plugin):
    text = append_body("Do `NEVER` here, ``MUST``, NEVERTHELESS, MUSTARD, ALWAYS_ON; never, must and always are fine.\n\n```\nCRITICAL\n```")(
        good_agent("executor-sonnet")
    )
    put(plugin, "executor-sonnet", text)
    result = run(plugin, "--agent", "executor-sonnet")
    assert not failed(result, "no-emphatic-caps"), result.stderr


def test_tier_line_form_passes_bare_routing_ids_check(plugin):
    text = append_body("Plans carry the literal `Tier: T<n>` line, for example Tier: T2.")(good_agent("orchestrator-sonnet"))
    put(plugin, "orchestrator-sonnet", text)
    result = run(plugin, "--agent", "orchestrator-sonnet")
    assert not failed(result, "no-bare-routing-ids"), result.stderr


def test_plugin_root_paths_that_exist_or_have_a_real_parent_pass(plugin):
    extra = (
        "Read `${CLAUDE_PLUGIN_ROOT}/reference/<file>`, the directory `${CLAUDE_PLUGIN_ROOT}/templates/`, "
        "`${CLAUDE_PLUGIN_ROOT}/templates/report-*.md`, and `${CLAUDE_PLUGIN_ROOT}/reference/handoff-contract.md`."
    )
    put(plugin, "executor-sonnet", append_body(extra)(good_agent("executor-sonnet")))
    result = run(plugin, "--agent", "executor-sonnet")
    assert not failed(result, "plugin-root-paths-exist"), result.stderr


def test_template_file_missing_from_the_plugin_fails(plugin):
    (plugin / "templates" / "report-implement.md").unlink()
    put(plugin, "executor-sonnet", good_agent("executor-sonnet"))
    result = run(plugin, "--agent", "executor-sonnet")
    assert failed(result, "report-template-named"), result.stderr
    assert failed(result, "plugin-root-paths-exist"), result.stderr


# --- word budget -------------------------------------------------------------------------


def padded(name: str, total_words: int) -> str:
    text = good_agent(name)
    pad = total_words - body_words(text)
    assert pad >= 0, "fixture is already over the target"
    return append_body("pad " * pad)(text)


def test_good_agents_are_under_their_word_targets():
    for name in NAMES:
        assert body_words(good_agent(name)) < CONTRACT[name]["words"], name


def test_word_budget_warns_over_target_gates_over_1_25x(plugin):
    name = "executor-opus"
    target = CONTRACT[name]["words"]
    limit = int(target * 1.25)  # words above this fail
    put(plugin, name, padded(name, target))
    result = run(plugin, "--agent", name)
    assert result.returncode == 0 and not warned(result, "word-budget"), result.stderr
    put(plugin, name, padded(name, target + 1))
    result = run(plugin, "--agent", name)
    assert result.returncode == 0, result.stderr
    assert warned(result, "word-budget") and not failed(result, "word-budget")
    put(plugin, name, padded(name, limit))
    result = run(plugin, "--agent", name)
    assert result.returncode == 0 and warned(result, "word-budget"), result.stderr
    put(plugin, name, padded(name, limit + 1))
    result = run(plugin, "--agent", name)
    assert result.returncode == 1
    assert failed(result, "word-budget"), result.stderr


def test_strict_turns_a_warning_into_exit_1(plugin):
    name = "executor-opus"
    put(plugin, name, padded(name, CONTRACT[name]["words"] + 1))
    assert run(plugin, "--agent", name).returncode == 0
    strict = run(plugin, "--agent", name, "--strict")
    assert strict.returncode == 1
    assert warned(strict, "word-budget")


def set_total_words(plugin, value):
    path = plugin / "reference" / "agent-contract.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if value is None:
        data.pop("total_words", None)
    else:
        data["total_words"] = value
    path.write_text(json.dumps(data), encoding="utf-8")


def sum_of_good_bodies():
    return sum(body_words(good_agent(name)) for name in NAMES)


def test_total_word_cap_is_read_the_bodies_at_the_cap_pass(plugin):
    populate(plugin)
    set_total_words(plugin, sum_of_good_bodies())
    result = run(plugin, "--skip-plugin-validate")
    assert result.returncode == 0 and not warned(result, "word-budget"), result.stderr


def test_total_word_cap_warns_when_the_bodies_together_exceed_it(plugin):
    # Every agent is within its own target; only the total is over, so only the total check can warn.
    populate(plugin)
    set_total_words(plugin, sum_of_good_bodies() - 1)
    result = run(plugin, "--skip-plugin-validate")
    assert result.returncode == 0, result.stderr
    totals = [ln for ln in result.stderr.splitlines() if ln.startswith("WARN word-budget: all agents:")]
    assert len(totals) == 1 and "total_words" in totals[0], result.stderr
    assert not failed(result, "word-budget")
    strict = run(plugin, "--skip-plugin-validate", "--strict")
    assert strict.returncode == 1 and warned(strict, "word-budget")


def test_total_word_cap_is_not_checked_for_a_single_agent(plugin):
    populate(plugin)
    set_total_words(plugin, 1)
    result = run(plugin, "--agent", "executor-opus")
    assert result.returncode == 0 and not warned(result, "word-budget"), result.stderr


@pytest.mark.parametrize("value", [None, 0, -5, "5000", 5.5, True], ids=["missing", "zero", "negative", "string", "float", "bool"])
def test_a_missing_or_malformed_total_word_cap_exits_2(plugin, value):
    populate(plugin)
    set_total_words(plugin, value)
    result = run(plugin, "--skip-plugin-validate")
    assert result.returncode == 2, (result.returncode, result.stderr)
    assert "total_words" in result.stderr


def test_the_shipped_total_word_cap_is_the_sum_of_the_shipped_targets():
    contract = json.loads((PLUGIN / "reference" / "agent-contract.json").read_text(encoding="utf-8"))
    assert contract["total_words"] == sum(row["words"] for row in contract["agents"].values())


# --- rubric grep rows ----------------------------------------------------------------------

RUBRIC_HEADER = "| # | Name | Citation | Concept | Applies to | Kind | Tier | Check |\n|---|---|---|---|---|---|---|---|\n"


def write_rubric(plugin_dir: Path, *rows: str) -> None:
    lines = [f"| {n} | Row {n} | best-practices-agents.md#fields | c | all | {kind} | gate | c |" for n, kind in enumerate(rows, 1)]
    (plugin_dir / "reference" / "agent-rubric.md").write_text("# Rubric\n\n" + RUBRIC_HEADER + "\n".join(lines) + "\n", encoding="utf-8")


RUBRIC_WRONG = [
    ("memory-row", "executor-sonnet", sub("effort: medium\n", "effort: medium\nmemory: x\n")),
    ("tools-row", "executor-sonnet", lambda t: re.sub(r"^tools: .*\n", "", t, flags=re.M)),
    ("wait-cap-row", "executor-sonnet", append_body("Wait 170 seconds at most.")),
    ("wait-cap-270", "executor-sonnet", append_body("Wait 270 seconds at most.")),
    ("script-row", "executor-sonnet", append_body("Run ${CLAUDE_PLUGIN_ROOT}/scripts/validate-report now.")),
    ("sendmessage-row", "orchestrator-sonnet", sub("- Resume a child with SendMessage.", "- Resume a child.")),
    ("agent-tool-row", "executor-sonnet", sub("Bash, Edit", "Bash, Edit, Agent")),
]


@pytest.mark.parametrize("case", RUBRIC_WRONG, ids=[c[0] for c in RUBRIC_WRONG])
def test_shipped_rubric_grep_rows_catch_wrong_agents(plugin, case):
    _, agent, mutate = case
    put(plugin, agent, mutate(good_agent(agent)))
    result = run(plugin, "--agent", agent)
    assert result.returncode == 1
    assert failed(result, "rubric-grep-rows"), result.stderr


def test_rubric_grep_rows_run_over_the_agents_directory_in_full_mode(plugin):
    for name in NAMES:
        put(plugin, name, good_agent(name))
    put(plugin, "lookup-haiku", append_body("Wait 170 seconds.")(good_agent("lookup-haiku")))
    result = run(plugin, "--skip-plugin-validate")
    assert result.returncode == 1
    assert failed(result, "rubric-grep-rows")
    assert "lookup-haiku.md" in result.stderr


def test_empty_rubric_fails_closed(plugin):
    (plugin / "reference" / "agent-rubric.md").write_text("", encoding="utf-8")
    put(plugin, "executor-sonnet", good_agent("executor-sonnet"))
    result = run(plugin, "--agent", "executor-sonnet")
    assert result.returncode == 1
    assert failed(result, "rubric-grep-rows"), result.stderr


def test_rubric_without_grep_rows_fails_closed(plugin):
    write_rubric(plugin, "judgment", "auto:no-home-paths")
    put(plugin, "executor-sonnet", good_agent("executor-sonnet"))
    result = run(plugin, "--agent", "executor-sonnet")
    assert failed(result, "rubric-grep-rows"), result.stderr


def test_rubric_row_with_an_unknown_kind_fails_closed(plugin):
    write_rubric(plugin, "grep:`grep -rn memory: {agents}` emtpy")
    put(plugin, "executor-sonnet", good_agent("executor-sonnet"))
    assert failed(run(plugin, "--agent", "executor-sonnet"), "rubric-grep-rows")


def test_rubric_grep_row_pass_conditions_empty_and_nonempty(plugin):
    put(plugin, "executor-sonnet", good_agent("executor-sonnet"))
    write_rubric(plugin, "grep:`grep -rn zzzabsentzzz {agents}` empty", "grep:`grep -rln 'name: executor' {agents}` nonempty")
    assert run(plugin, "--agent", "executor-sonnet").returncode == 0
    write_rubric(plugin, "grep:`grep -rln 'name: executor' {agents}` empty")
    result = run(plugin, "--agent", "executor-sonnet")
    assert failed(result, "rubric-grep-rows") and "expected empty" in result.stderr
    write_rubric(plugin, "grep:`grep -rln zzzabsentzzz {agents}` nonempty")
    result = run(plugin, "--agent", "executor-sonnet")
    assert failed(result, "rubric-grep-rows") and "expected nonempty" in result.stderr


def test_rubric_grep_row_that_errors_fails(plugin):
    put(plugin, "executor-sonnet", good_agent("executor-sonnet"))
    write_rubric(plugin, "grep:`grep -E '(' {agents}/executor-sonnet.md` empty")
    assert failed(run(plugin, "--agent", "executor-sonnet"), "rubric-grep-rows")


def test_agent_mode_skips_rows_naming_another_agent_file(plugin):
    put(plugin, "executor-sonnet", good_agent("executor-sonnet"))
    result = run(plugin, "--agent", "executor-sonnet")
    assert result.returncode == 0, result.stderr
    assert "skipped" in result.stdout and "orchestrator-sonnet.md" in result.stdout
    put(plugin, "orchestrator-sonnet", good_agent("orchestrator-sonnet"))
    result = run(plugin, "--agent", "orchestrator-sonnet")
    assert result.returncode == 0, result.stderr
    assert "skipped" not in result.stdout


# --- plugin-validate -----------------------------------------------------------------------


def stub_claude(directory: Path, exit_code: int, note: str = "") -> str:
    directory.mkdir(exist_ok=True)
    stub = directory / "claude"
    stub.write_text(f"#!/bin/sh\necho \"$@\" > \"{directory}/args\"\necho '{note}'\nexit {exit_code}\n", encoding="utf-8")
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    return f"{directory}:{os.environ['PATH']}"


def populate(plugin_dir: Path) -> None:
    for name in NAMES:
        put(plugin_dir, name, good_agent(name))


def test_plugin_validate_failure_fails_in_full_mode(plugin):
    populate(plugin)
    result = run(plugin, path=stub_claude(plugin.parent / "bin", 1, "manifest invalid"))
    assert result.returncode == 1
    assert failed(result, "plugin-validate"), result.stderr
    assert "manifest invalid" in result.stderr


def test_plugin_validate_runs_claude_on_the_plugin_directory(plugin):
    populate(plugin)
    bindir = plugin.parent / "bin"
    result = run(plugin, path=stub_claude(bindir, 0))
    assert result.returncode == 0, result.stderr
    assert (bindir / "args").read_text().split() == ["plugin", "validate", str(plugin.resolve())]


def test_plugin_validate_is_skippable_and_absent_in_agent_mode(plugin):
    populate(plugin)
    path = stub_claude(plugin.parent / "bin", 1)
    assert run(plugin, "--skip-plugin-validate", path=path).returncode == 0
    assert run(plugin, "--agent", "executor-sonnet", path=path).returncode == 0


def tool_path_without_claude(directory: Path) -> str:
    directory.mkdir()
    for tool in ("bash", "sh", "grep", "awk", "find", "git", "env"):
        found = shutil.which(tool)
        assert found, tool
        (directory / tool).symlink_to(found)
    return str(directory)


def test_claude_absent_exits_2_in_full_mode_only(plugin):
    populate(plugin)
    path = tool_path_without_claude(plugin.parent / "nobin")
    result = run(plugin, path=path)
    assert result.returncode == 2, result.stderr
    assert "claude" in result.stderr
    assert run(plugin, "--skip-plugin-validate", path=path).returncode == 0
    assert run(plugin, "--agent", "executor-sonnet", path=path).returncode == 0


# --- usage and environment: exit 2, never conflated with a gate failure ------------------------


def test_unknown_agent_exits_2_naming_it(plugin):
    result = run(plugin, "--agent", "does-not-exist")
    assert result.returncode == 2
    assert "does-not-exist" in result.stderr


def test_unknown_agent_exits_2_with_the_shipped_plugin():
    result = subprocess.run(
        [sys.executable, "-I", str(VALIDATOR), "--agent", "does-not-exist"], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 2
    assert "does-not-exist" in result.stdout + result.stderr


@pytest.mark.parametrize("bad", ["../x", "a/b", "", "Has Space", "-x"])
def test_unsafe_agent_name_exits_2(plugin, bad):
    assert run(plugin, "--agent", bad).returncode == 2


def test_contract_agent_without_a_file_is_a_failure_not_a_usage_error(plugin):
    result = run(plugin, "--agent", "executor-sonnet")
    assert result.returncode == 1
    assert "FAIL name-matches-file: executor-sonnet:" in result.stderr


def test_unknown_option_exits_2(plugin):
    assert run(plugin, "--no-such-flag").returncode == 2


def test_missing_agents_directory_exits_2(plugin):
    shutil.rmtree(plugin / "agents")
    assert run(plugin, "--skip-plugin-validate").returncode == 2


@pytest.mark.parametrize(
    "target, content",
    [
        ("reference/agent-contract.json", None),
        ("reference/agent-contract.json", "not json"),
        ("reference/agent-contract.json", "{}"),
        ("reference/agent-contract.json", '{"agents": {"x": {}}}'),
        ("reference/blocks/safety-core.md", None),
        ("reference/blocks/safety-core.md", "\n"),
        ("reference/blocks/ctx7-chain.md", None),
        ("routing/default-map.json", None),
        ("routing/default-map.json", "[]"),
        ("routing/default-map.json", '{"schema": 2}'),
        (".claude-plugin/plugin.json", None),
        (".claude-plugin/plugin.json", "{"),
        ("reference/agent-rubric.md", None),
    ],
)
def test_missing_or_broken_reference_data_exits_2(plugin, target, content):
    populate(plugin)
    path = plugin / target
    if content is None:
        path.unlink()
    else:
        path.write_text(content, encoding="utf-8")
    result = run(plugin, "--skip-plugin-validate")
    assert result.returncode == 2, (result.returncode, result.stderr)


def test_inheritance_cycle_in_the_contract_exits_2(plugin):
    path = plugin / "reference" / "agent-contract.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["agents"]["executor-sonnet"]["inherits"] = "executor-opus"
    data["agents"]["executor-opus"]["inherits"] = "executor-sonnet"
    path.write_text(json.dumps(data), encoding="utf-8")
    put(plugin, "executor-opus", good_agent("executor-opus"))
    assert run(plugin, "--agent", "executor-opus").returncode == 2


def test_contract_inherits_merges_parent_phrases(plugin):
    path = plugin / "reference" / "agent-contract.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["agents"]["executor-opus"]["inherits"] = "executor-sonnet"
    path.write_text(json.dumps(data), encoding="utf-8")
    inherited = CONTRACT["executor-sonnet"]["phrases"]
    put(plugin, "executor-opus", good_agent("executor-opus"))
    result = run(plugin, "--agent", "executor-opus")
    assert failed(result, "role-required-phrases"), result.stderr
    assert all(p in result.stderr for p in inherited), result.stderr
    put(plugin, "executor-opus", append_body("\n".join(inherited))(good_agent("executor-opus")))
    assert not failed(run(plugin, "--agent", "executor-opus"), "role-required-phrases")


# --- check list and rubric cross-reference, both ways ---------------------------------------


def spec_checks() -> dict[str, dict[str, str]]:
    text = SPEC.read_text(encoding="utf-8")
    block = text.split("### Named Checks", 1)[1].split("### Key Entities", 1)[0]
    script, found = "", {}
    for line in block.splitlines():
        if not line.startswith("|") or set(line) <= set("|- "):
            continue
        cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]
        if cells[0] == "Script":
            continue
        script = cells[0] or script
        for name in re.findall(r"`([a-z0-9-]+)`", cells[1]):
            found.setdefault(script, {})[name] = cells[2]
    return found


def rubric_auto_names() -> set[str]:
    names = set()
    for line in RUBRIC.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]
        if len(cells) == 8:
            match = re.match(r"^auto:([a-z0-9-]+(?:,[a-z0-9-]+)*)$", cells[5])
            if match:
                names.update(match.group(1).split(","))
    return names


def listed_checks() -> dict[str, str]:
    result = subprocess.run([sys.executable, "-I", str(VALIDATOR), "--list-checks"], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return dict(line.split("\t", 1) for line in result.stdout.splitlines() if line)


def test_validator_checks_equal_the_spec_named_checks_with_tiers():
    assert listed_checks() == spec_checks()["validate-agents"]


def test_every_validator_check_is_a_tested_check():
    assert set(listed_checks()) == set(PER_AGENT_CHECKS) | set(DIRECTORY_CHECKS)


def test_rubric_auto_names_exist_and_validator_checks_are_all_cited():
    spec = spec_checks()
    mine = set(listed_checks())
    auto = rubric_auto_names()
    everywhere = {name for names in spec.values() for name in names}
    assert auto <= everywhere, f"rubric auto: names no Named Check holds: {sorted(auto - everywhere)}"
    owned_here = {name for name in auto if name in spec["validate-agents"]}
    assert owned_here <= mine, f"rubric auto: names missing from validate-agents: {sorted(owned_here - mine)}"
    assert mine <= auto, f"validate-agents checks no rubric row cites: {sorted(mine - auto)}"
    # The rubric also cites checks the spec assigns to the doctor script; they are not this validator's.
    assert (auto - mine) <= set(spec["doctor"]) | set(spec["validate-report"])


def test_the_shipped_agents_still_run_and_exit_1_or_0_never_2():
    # The originals predate the rebuild and fail many checks; the validator must still run over them cleanly.
    result = subprocess.run(
        [sys.executable, "-I", str(VALIDATOR), "--skip-plugin-validate"], capture_output=True, text=True, timeout=120
    )
    assert result.returncode in (0, 1), result.stderr
    assert "Traceback" not in result.stderr


def test_no_planner_agents_shipped():
    names = sorted(p.stem for p in (PLUGIN / "agents").glob("*.md"))
    assert names == [
        "auditor-opus", "debugger-sonnet", "executor-haiku", "executor-opus", "executor-sonnet",
        "lookup-haiku", "orchestrator-sonnet", "researcher-sonnet", "reviewer-sonnet",
    ]


def test_inline_hooks_key_in_plugin_json_fails_the_hook_row(plugin):
    manifest = plugin / ".claude-plugin" / "plugin.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["hooks"] = {"PreToolUse": []}
    manifest.write_text(json.dumps(data), encoding="utf-8")
    put(plugin, "executor-sonnet", good_agent("executor-sonnet"))
    result = run(plugin, "--agent", "executor-sonnet")
    assert result.returncode == 1
    assert failed(result, "rubric-grep-rows") and "Only The Opt-In Hook" in result.stderr, result.stderr


def test_task_flag_form_passes_bare_routing_ids_check(plugin):
    text = append_body("Write lines with `orchkit ledger note <ledger> --task T<n> --event note`.")(good_agent("orchestrator-sonnet"))
    put(plugin, "orchestrator-sonnet", text)
    result = run(plugin, "--agent", "orchestrator-sonnet")
    assert not failed(result, "no-bare-routing-ids"), result.stderr
