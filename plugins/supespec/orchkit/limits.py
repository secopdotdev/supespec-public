"""The watcher's limits: the shipped `templates/limits.toml`, with `~/.config/supespec/limits.toml` over it."""

import tomllib

from orchkit import paths, roots


def load() -> dict:
    """Every key of the shipped file. An unreadable or wrong user value keeps the shipped one: a limits mistake
    never stops a build."""
    values = tomllib.loads((roots.package_root() / "templates" / "limits.toml").read_text(encoding="utf-8"))
    try:
        user = tomllib.loads((paths.home() / ".config" / "supespec" / "limits.toml").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return values
    for key, value in user.items():
        if key in values and type(value) in (int, float) and value > 0:
            values[key] = value
    return values
