"""Text-presence pins for the build and finish rules."""
import re
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "supespec"
PROTOCOL = PLUGIN / "reference" / "review-protocol.md"
PLANNING = PLUGIN / "reference" / "planning-rules.md"
BRIDGE = PLUGIN / "skills" / "flow" / "bridge.md"

CAPS = {PLANNING: 5020}  # standing planning text may not grow


def flat(path):
    return " ".join(path.read_text(encoding="utf-8").split())


def test_each_file_carries_its_new_phrase_once():
    cases = [
        (PROTOCOL, ".scratch/<plan>/probes/<task>/"),
        (PROTOCOL, "T<n>: note: deferred <finding>: <why>"),
        (PLANNING, "Carry-over"),
        (BRIDGE, "orchkit merge-lock acquire --owner landing"),
        (BRIDGE, "timeout N"),
        (BRIDGE, "-rulings.md"),
        (BRIDGE, "Waiting on you"),
    ]
    for path, phrase in cases:
        assert flat(path).count(phrase) == 1, (path.name, phrase)


def test_probes_rule_names_listing_and_check_command():
    text = flat(PROTOCOL)
    assert "gitignored" in text and "clean-up" in text and "Check command runs them" in text


def test_landing_suite_rule():
    text = flat(BRIDGE)
    assert "never the main checkout" in text and "does not move until the suite ends" in text


def test_size_caps_hold():
    for path, cap in CAPS.items():
        assert len(path.read_bytes()) <= cap, path.name


def test_bridge_contents_line_names_every_h2():
    lines = BRIDGE.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("Contents:")
    for h in re.findall(r"^## (.+)$", "\n".join(lines), re.M):
        assert h.strip() in lines[0], h
