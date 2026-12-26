from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "supespec"
SKIP = {"__pycache__", ".pytest_cache"}


def shipped():
    files = [p for p in (PLUGIN / "orchkit").rglob("*") if p.is_file() and not (set(p.parts) & SKIP)]
    example = PLUGIN / "reference" / "orchkit-config.example.toml"
    assert example.is_file()
    return [*files, example]


def test_example_config_has_no_repo_relative_toolkit_path():
    text = (PLUGIN / "reference" / "orchkit-config.example.toml").read_text()
    assert "tools/orchkit" not in text
    assert "@package/" in text


def test_shipped_files_carry_no_personal_home_paths_and_no_unreferenced_hook_copy():
    bad = []
    for f in shipped():
        text = f.read_text(errors="ignore")
        bad += [f"{f.relative_to(PLUGIN)}: {n}" for n in ("/home/", "/Users/") if n in text]
    assert bad == []
    assert not (PLUGIN / "orchkit" / "templates" / "hooks" / "settings.diff").exists()
