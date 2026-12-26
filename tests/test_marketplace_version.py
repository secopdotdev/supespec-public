"""The marketplace metadata version must not drift from the plugin's (ruling: Release And Packaging Gaps)."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_marketplace_version_matches_plugin():
    version = lambda path: json.loads((ROOT / path).read_text(encoding="utf-8"))
    assert version(".claude-plugin/marketplace.json")["metadata"]["version"] == version("plugins/supespec/.claude-plugin/plugin.json")["version"]
