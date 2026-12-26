"""permissions.example.json lets a flow under acceptEdits read the skill files it runs from, and nothing wider."""
import json
import re
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "supespec"
CACHE = "~/.claude/plugins/cache"


def read_rules() -> list[str]:
    allow = json.loads((PLUGIN / "permissions.example.json").read_text(encoding="utf-8"))["permissions"]["allow"]
    return [rule[len("Read("):-1] for rule in allow if rule.startswith("Read")]


def matches(pattern: str, path: str) -> bool:
    """`**` crosses folders, `*` does not."""
    parts = re.split(r"(\*\*|\*)", pattern)
    return re.fullmatch("".join({"**": ".*", "*": "[^/]*"}.get(p, re.escape(p)) for p in parts), path) is not None


def readable(path: str) -> bool:
    return any(matches(rule, path) for rule in read_rules())


def test_the_superpowers_skill_files_are_readable():
    skills = f"{CACHE}/claude-plugins-official/superpowers/7.0.2/skills"
    for name in ("subagent-driven-development/SKILL.md", "subagent-driven-development/implementer-prompt.md",
                 "subagent-driven-development/scripts/task-brief", "requesting-code-review/code-reviewer.md"):
        assert readable(f"{skills}/{name}"), name


def test_nothing_else_of_the_home_folder_is_opened():
    for path in ("~/.claude/settings.json", "~/.claude/.credentials.json",
                 f"{CACHE}/claude-plugins-official/superpowers/7.0.2/hooks/hooks.json",
                 f"{CACHE}/claude-plugins-official/other/1.0.0/skills/x/SKILL.md"):
        assert not readable(path), path


def bash_rules() -> list[str]:
    allow = json.loads((PLUGIN / "permissions.example.json").read_text(encoding="utf-8"))["permissions"]["allow"]
    return [rule[len("Bash("):-1] for rule in allow if rule.startswith("Bash(")]


def test_the_spec_kit_scripts_run_with_or_without_a_leading_bash():
    script = ".specify/scripts/bash/setup-plan.sh --json"
    for command in (script, f"bash {script}"):
        assert any(matches(rule.replace("*", "**"), command) for rule in bash_rules()), command


def bash_allowed(command: str) -> bool:
    return any(matches(rule.replace("*", "**"), command) for rule in bash_rules())


def test_the_scratch_folder_the_executors_are_told_to_make_is_allowed():
    for agent in ("executor-haiku", "executor-sonnet", "executor-opus"):
        assert "`mktemp -d`" in (PLUGIN / "agents" / f"{agent}.md").read_text(encoding="utf-8"), agent
    for command in ("mktemp -d", "mktemp -d -p .scratch/parser"):
        assert bash_allowed(command), command


def test_no_rule_lets_an_arbitrary_or_destructive_command_through():
    for command in ("rm -f out.txt", "sh -c 'true'", "bash -c 'true'", "nohup make &", "mktemp /etc/x", "mv a b"):
        assert not bash_allowed(command), command


def test_the_bridge_tick_step_needs_no_rule_beyond_the_example():
    bridge = (PLUGIN / "skills" / "flow" / "bridge.md").read_text(encoding="utf-8")
    step = bridge.split("the step text is exactly:", 1)[1].split("```bash\n", 1)[1].split("```", 1)[0]
    allowed = {re.match(r"[\w.-]+", rule).group() for rule in bash_rules() if re.match(r"[\w.-]+", rule)}
    used = {part.split()[0] for line in step.splitlines() for part in line.split(" && ")}
    assert used <= allowed, used - allowed
    assert step.startswith("supespec-tick ")  # POSIX tools only, so no GNU sed
    assert "$(" not in step  # a command substitution prompts whatever the allow list holds
