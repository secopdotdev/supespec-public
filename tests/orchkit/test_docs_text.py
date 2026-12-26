"""The README and the --help text must match the code they describe."""
from pathlib import Path

from orchkit import cli

README = (Path(__file__).resolve().parents[2] / "plugins" / "supespec" / "README.md").read_text()


def test_readme_state_live_names_its_file():
    assert "`orchkit state live FILE`" in README
    assert "`orchkit state live`" not in README


def test_readme_names_the_safety_apply_table_and_its_verbs():
    assert "`[safety.apply] <verb>`" in README
    assert "`[safety] apply`" not in README


def test_help_names_the_real_default_config_path():
    assert ".supespec/orchkit.toml" in cli.HELP
    assert "ORCHKIT_CONFIG" in cli.HELP
    assert ".orchkit.toml found upward" not in cli.HELP


def test_no_doc_says_relative_paths_resolve_against_the_config_files_directory_without_the_project_root_case():
    plugin = Path(__file__).resolve().parents[2] / "plugins" / "supespec"
    for rel in ("reference/orchkit-config.example.toml", "orchkit/docs/supervisor.md", "orchkit/config.py"):
        text = " ".join((plugin / rel).read_text().split())
        for phrase in ("config file's directory", "configuration file's directory", "this file's directory"):
            at = text.find(phrase)
            while at != -1:
                around = text[max(0, at - 160): at + 260]
                assert "project root" in around, (rel, around)
                at = text.find(phrase, at + 1)
