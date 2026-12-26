"""Doc pins for the Sonnet orchestrator trial protocol and the wave-boundary ledger rule (the wave /compact step was dropped, 2026-11-21)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TRIAL = ROOT / "plugins/supespec/reference/orchestrator-trial.md"
BRIDGE = ROOT / "plugins/supespec/skills/flow/bridge.md"
RULE = "the ledger is current at every wave boundary, so an automatic compaction loses nothing"  # compared in lower case


def _flat(path):
    return " ".join(path.read_text().split()).lower()


def test_trial_states_the_ledger_rule_and_no_compact_step():
    t = _flat(TRIAL)
    assert RULE in t and "wave boundary" in t
    assert "/compact" not in t and "runs `/compact`" not in t
    assert "claude --agent supespec:orchestrator-sonnet" in t
    assert "5-minute" in t and "1h" in t
    assert "claude_code_subagent_prompt_cache_ttl" in t
    assert "https://code.claude.com/docs/en/sub-agents" in t


def test_bridge_points_to_trial_once_and_states_the_rule_once():
    b = _flat(BRIDGE)
    assert b.count("orchestrator-trial.md") == 1
    assert b.count(RULE) == 1
    assert "/compact" not in b and "cache ttl requirement" not in b and "main-agent-only" in b


def test_nothing_ships_a_wave_compact_step():
    for rel in ("CHANGELOG.md", "reference/orchestrator-trial.md", "skills/flow/bridge.md"):
        text = _flat(ROOT / "plugins/supespec" / rel)
        assert "run `/compact`" not in text and "runs `/compact`" not in text and "a compact at each wave" not in text, rel


def test_streams_run_as_main_sessions():
    t = _flat(TRIAL)
    assert "plain `claude` sessions with a prompt that starts `/supespec:flow <args>`" in t
    assert 'claude --agent supespec:orchestrator-sonnet "/supespec:flow' not in t
    assert "never `--agent`" in t and "and never a subagent" in t
    assert "(no askuserquestion), so use it only for a run that asks the operator nothing" in t


def test_orchestrator_body_uses_ledger_note():
    body = " ".join((ROOT / "plugins/supespec/agents/orchestrator-sonnet.md").read_text().split())
    assert "orchkit ledger note" in body and "--task T<n> --event" in body
    assert "`fix-round` before its dispatch" in body
