"""The foreman's project list, `~/.config/supespec/projects.toml`: one `[[project]]` table each.

The file is data: unknown keys, a duplicate folder or a bad value is an error naming the file and the key.
A table gives `name = "<category>/<project>"`, resolved through `~/.claude/doctrine/dev-layout.tsv`, or `path`.
"""
import os
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

from orchkit import paths

LAND_MODES = ("each", "batch")
KEYS = ("name", "path", "priority", "max_plans", "land")


class ProjectsError(ValueError):
    pass


@dataclass(frozen=True)
class Project:
    path: Path
    priority: int = 100  # lower first
    max_plans: int = 2
    land: str = "each"


def _mapped_names(file: Path) -> set:
    """The `<category>/<project>` of each row of the map; `#` lines are comments, `@` lines settings."""
    rows = (line.split("\t") for line in file.read_text(encoding="utf-8").splitlines() if not line.startswith(("#", "@")))
    return {f"{row[0]}/{row[1]}" for row in rows if len(row) >= 2 and row[0] and row[1]}


def load() -> list:
    """The listed projects by priority, then list order. No file means none; a gone folder is skipped with a line."""
    file = paths.home() / ".config" / "supespec" / "projects.toml"
    try:
        raw = tomllib.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:  # TOMLDecodeError and UnicodeDecodeError are ValueErrors
        raise ProjectsError(f"{file}: {type(exc).__name__}: {exc}") from exc

    def bad(key, why):
        return ProjectsError(f"{file}: {key}: {why}")

    for key in raw:
        if key != "project":
            raise bad(repr(key), "unknown key")
    tables = raw.get("project", [])
    if not isinstance(tables, list) or not all(isinstance(t, dict) for t in tables):
        raise bad("project", "must be [[project]] tables")

    seen, projects = set(), []
    for table in tables:
        for key in table:
            if key not in KEYS:
                raise bad(repr(key), "unknown key")
        if "name" in table and "path" in table:
            raise bad("name", "give exactly one of name or path, got both")
        if "name" in table:
            key, text = "name", table["name"]
            layout = paths.home() / ".claude" / "doctrine" / "dev-layout.tsv"
            try:
                names = _mapped_names(layout)
            except (OSError, ValueError) as exc:  # UnicodeDecodeError is a ValueError
                raise bad(key, f"cannot read the map {layout}: {type(exc).__name__}: {exc}") from exc
            if not isinstance(text, str) or text not in names:
                raise bad(key, f"{text!r} is not in {layout}")
            folder = paths.home() / "dev" / text
        else:
            key, text = "path", table.get("path")
            if text is None:
                raise bad(key, "give exactly one of name or path, got neither")
            if not isinstance(text, str) or not os.path.isabs(text) or not text.isprintable():
                raise bad(key, f"must be an absolute path, got {text!r}")
            folder = Path(text)
        priority = table.get("priority", Project.priority)
        if type(priority) is not int:  # not isinstance: true is an int there
            raise bad("priority", f"must be an integer, got {priority!r}")
        max_plans = table.get("max_plans", Project.max_plans)
        if type(max_plans) is not int or not 1 <= max_plans <= 3:
            raise bad("max_plans", f"must be 1, 2 or 3, got {max_plans!r}")
        land = table.get("land", Project.land)
        if land not in LAND_MODES:
            raise bad("land", f'must be "each" or "batch", got {land!r}')

        try:
            real = os.path.realpath(folder)
            if real in seen:
                raise bad(key, f"listed twice: {text}")
            seen.add(real)
            if not folder.exists():
                print(f"{file}: {folder} is gone, skipped", file=sys.stderr)
                continue
            if not (folder / ".git").exists():
                raise bad(key, f"not a git repo: {text}")
        except OSError as exc:
            raise bad(key, f"cannot read {text}: {exc}") from exc
        projects.append(Project(folder, priority, max_plans, land))
    return sorted(projects, key=lambda p: p.priority)
