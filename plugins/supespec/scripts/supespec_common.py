"""Shared helper for the Supespec enforcement scripts (spec 011, Script Tier Only).

Scripts run as `python3 -I <path>`, which leaves their own directory off
`sys.path`, so they load this file by explicit path (see validate-report).

Three things live here, each failing closed with `SupespecError`:

- `plugin_root()`: the plugin directory, found from this file's own location.
- `parse_frontmatter()`: the flat `key: value` frontmatter of an agent file.
- `load_merged_map()`: the routing map after the project override is merged.
  It runs `routing/resolve-route map` and parses what that prints. There is no
  second merge implementation here, so the resolver stays the only one.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

RESOLVER_TIMEOUT_SECONDS = 30

_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")


class SupespecError(Exception):
    """A usage or environment problem, or input the helper refuses to guess about."""


def plugin_root() -> Path:
    """The plugin directory: the parent of the `scripts/` directory holding this file."""
    return Path(__file__).resolve().parent.parent


def read_bytes(path) -> bytes:
    """Read a file's bytes; a missing file, a directory or a permission error is a `SupespecError`."""
    p = Path(path)
    try:
        return p.read_bytes()
    except OSError as exc:
        raise SupespecError(f"cannot read {p}: {exc.strerror or exc}") from exc


def read_text(path) -> str:
    """Read a file as strict UTF-8 text; any failure is a `SupespecError`."""
    try:
        return read_bytes(path).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SupespecError(f"{path} is not valid UTF-8") from exc


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Split an agent file into (frontmatter, body).

    The frontmatter is the block between a first line `---` and the next line
    `---`. Each line inside is `key: value` with a flat string value (matching
    outer quotes are removed). Blank lines and `#` comment lines are skipped.
    Anything else, a repeated key, a missing opening or closing fence, or an
    empty block is a `SupespecError`: a parser that guessed would let a
    malformed agent file pass the checks built on it.
    """
    lines = text.split("\n")
    if not lines or lines[0].rstrip("\r") != "---":
        raise SupespecError("frontmatter must open with a first line of ---")
    fm: dict[str, str] = {}
    end = None
    for i in range(1, len(lines)):
        line = lines[i].rstrip("\r")
        if line == "---":
            end = i
            break
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep or not _KEY.match(key):
            raise SupespecError(f"frontmatter line {i + 1} is not 'key: value': {line!r}")
        if key in fm:
            raise SupespecError(f"frontmatter key {key!r} appears twice")
        fm[key] = _unquote(value.strip())
    if end is None:
        raise SupespecError("frontmatter is never closed by a --- line")
    if not fm:
        raise SupespecError("frontmatter is empty")
    return fm, "\n".join(lines[end + 1 :])


def split_list(value: str) -> list[str]:
    """Split a comma-separated frontmatter value such as `tools`."""
    return [part.strip() for part in value.split(",") if part.strip()]


def load_merged_map(resolver=None, cwd=None) -> dict:
    """The merged routing map, read by running `resolve-route map`.

    `resolver` defaults to the plugin's own resolve-route; `cwd` is the
    directory the project override is looked up from (the resolver uses its git
    root). A non-zero exit, empty output, output that is not a JSON object, or
    a map that is not schema 2 raises `SupespecError`.
    """
    path = Path(resolver) if resolver is not None else plugin_root() / "routing" / "resolve-route"
    try:
        proc = subprocess.run(
            ["bash", str(path), "map"],
            capture_output=True,
            text=True,
            cwd=None if cwd is None else str(cwd),
            timeout=RESOLVER_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SupespecError(f"cannot run {path} map: {exc}") from exc
    if proc.returncode != 0:
        detail = proc.stderr.strip() or f"exit {proc.returncode}"
        raise SupespecError(f"{path} map failed: {detail}")
    if not proc.stdout.strip():
        raise SupespecError(f"{path} map printed nothing")
    try:
        merged = json.loads(proc.stdout)
    except ValueError as exc:
        raise SupespecError(f"{path} map did not print JSON: {exc}") from exc
    if not isinstance(merged, dict):
        raise SupespecError(f"{path} map did not print a JSON object")
    if merged.get("schema") != 2:
        raise SupespecError(f"{path} map is not schema 2")
    return merged
