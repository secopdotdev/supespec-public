import tomllib
from pathlib import Path

from orchkit import limits, roots


def test_shipped_values_and_user_override(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert limits.load()["note_usd"] == 15 and limits.load()["max_sessions"] == 8
    conf = tmp_path / ".config" / "supespec"
    conf.mkdir(parents=True)
    (conf / "limits.toml").write_text('note_usd = 20\nmax_sessions = "many"\nunknown = 1\n')
    got = limits.load()
    assert got["note_usd"] == 20 and got["max_sessions"] == 8 and "unknown" not in got
    (conf / "limits.toml").write_text("not toml [")
    assert limits.load()["note_usd"] == 15


# Operator rule, 2026-12-22: every number is kept in the one limits file.
DEFAULTS = {"max_sessions": 8, "min_free_gb": 8, "same_failure_limit": 4, "note_usd": 15, "park_usd": 15,
            "resumes": 1, "fresh_starts": 1, "runs_without_progress": 2, "plan_percent_stop": 95, "timer_minutes": 5,
            "resume_reload_usd": 0.50, "own_session_tasks": 3, "shared_session_tasks": 6}


def test_every_default_is_read_from_the_one_limits_file(tmp_path, monkeypatch):
    package = roots.package_root()
    assert tomllib.loads((package / "templates" / "limits.toml").read_text(encoding="utf-8")) == DEFAULTS
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "templates").mkdir()
    changed = {key: value + 100 for key, value in DEFAULTS.items()}
    (tmp_path / "templates" / "limits.toml").write_text("".join(f"{k} = {v}\n" for k, v in changed.items()))
    monkeypatch.setattr(roots, "package_root", lambda: tmp_path)
    assert limits.load() == changed  # no value comes from anywhere else
    readers = "".join(p.read_text(encoding="utf-8") for p in Path(limits.__file__).parent.rglob("*.py"))
    assert [key for key in DEFAULTS if f'["{key}"]' not in readers] == []
