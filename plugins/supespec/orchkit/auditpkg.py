"""Branch auditor package: the diff split into areas, with the attack list and the minors gathered.

`orchkit auditpkg --base REF --head REF --out DIR [--plan P] [--key K] [--force]` writes into DIR:

    INDEX.md           the areas (files, +/- lines, patch bytes), the reading order, the counts
    area-<name>.patch  `git diff BASE HEAD -- <the area's files>`
    area-<name>.md     the area's files, diffstat and the risk terms hit per file
    attacks.md         attack-list entries (`## Attack list` sections, CLASSES.md rows), deduplicated
    minors.md          lines under `## Minors` headings, deduplicated
    audit-progress.md  one unticked box per area

Areas come from `[audit].areas` (first match wins); a file no area matches goes to `other`. Areas
holding a risk path are read first. Exit 0 written, 2 the output directory is not empty (without
`--force`) or git failed, 64 usage.
"""

import re
import subprocess
import sys
from pathlib import Path

from orchkit import BROKEN, OK, USAGE, classify, config

USAGE_TEXT = "usage: orchkit auditpkg --base REF --head REF --out DIR [--plan P] [--key K] [--force]"
OTHER = "other"
GIT_TIMEOUT_S = 120
DIFF_FLAGS = ("--no-color", "--no-ext-diff", "--no-textconv")
GENERATED = ("INDEX.md", "attacks.md", "minors.md", "audit-progress.md")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
SEPARATOR_ROW = re.compile(r"^\|[\s:|-]*\|?$")
LIST_MARK = re.compile(r"^(?:[-*+]\s+(?:\[[ xX]\]\s+)?|\d+[.)]\s+)")


class GitFailed(Exception):
    pass


def _git(root: Path, *args: str) -> bytes:
    argv = ["git", "-c", "color.ui=never", "--literal-pathspecs", *args]
    try:
        proc = subprocess.run(
            argv, cwd=root, stdin=subprocess.DEVNULL, capture_output=True, timeout=GIT_TIMEOUT_S, check=False
        )
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise GitFailed(f"could not run git: {exc}") from exc
    if proc.returncode != 0:
        detail = " ".join(proc.stderr.decode("utf-8", "replace").split())
        raise GitFailed(f"git {args[0]} failed: {detail or proc.returncode}")
    return proc.stdout


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", "replace")


def _write(path: Path, text: str) -> None:
    path.write_bytes(text.encode("utf-8", "replace"))


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", name) or "area"


def _parse_args(argv: list[str]) -> dict:
    opts = {"force": False}
    names = {"--base": "base", "--head": "head", "--out": "out", "--plan": "plan", "--key": "key"}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--force":
            opts["force"] = True
            i += 1
            continue
        name, eq, inline = a.partition("=")
        if name not in names:
            raise ValueError(f"unknown argument {a!r}")
        if eq:
            value = inline
            i += 1
        else:
            if i + 1 >= len(argv):
                raise ValueError(f"{name} needs a value")
            value = argv[i + 1]
            i += 2
        opts[names[name]] = value
    for need in ("base", "head", "out"):
        if not opts.get(need):
            raise ValueError(f"--{need} is required")
    for ref in ("base", "head"):
        if opts[ref].startswith("-"):
            raise ValueError(f"--{ref} must be a git ref, got {opts[ref]!r}")
    return opts


# ---------------------------------------------------------------- the diff

def _changed(root: Path, base: str, head: str) -> list[tuple[str, int, int]]:
    """(path, added, removed) per changed file, sorted by path; binary files count 0/0."""
    raw = _git(root, "diff", "--no-color", "--numstat", "--no-renames", "-z", base, head, "--")
    rows = []
    for rec in raw.split(b"\0"):
        if not rec:
            continue
        parts = rec.split(b"\t", 2)
        if len(parts) != 3:
            continue
        add, rem, path = parts
        rows.append((
            path.decode("utf-8", "surrogateescape"),
            int(add) if add.isdigit() else 0,
            int(rem) if rem.isdigit() else 0,
        ))
    rows.sort(key=lambda r: r[0])
    return rows


def _assign(rows, areas: dict) -> dict:
    """area name -> rows, first matching area wins, the rest under `other`."""
    out: dict[str, list] = {}
    for row in rows:
        name = OTHER
        for area, globs in areas.items():
            if classify.path_matches(row[0], globs):
                name = area
                break
        out.setdefault(name, []).append(row)
    return out


def _added_text(patch: bytes) -> str:
    lines = _text(patch).splitlines()
    return "\n".join(ln[1:] for ln in lines if ln.startswith("+") and not ln.startswith("+++"))


# ---------------------------------------------------------------- attacks and minors

def _expand(root: Path, patterns) -> list[Path]:
    """Files under root matching the globs, sorted; unfilled `{..}` patterns and escapes are skipped."""
    found: dict[Path, None] = {}
    try:
        base = root.resolve()
    except OSError:
        return []
    for pattern in patterns:
        if not pattern or "{" in pattern or Path(pattern).is_absolute():
            continue
        try:
            hits = sorted(root.glob(pattern))
        except (ValueError, OSError, NotImplementedError):
            continue
        for hit in hits:
            try:
                if hit.is_file() and hit.resolve().is_relative_to(base):
                    found[hit] = None
            except OSError:
                continue
    return sorted(found)


def _unfilled(patterns) -> list[str]:
    """Globs still holding a `{plan}` or `{key}` placeholder: `_expand` skips them."""
    return [p for p in patterns if p and "{" in p]


def _read(path: Path) -> str | None:
    try:
        return _text(path.read_bytes())
    except OSError:
        return None


def _sections(text: str, title: str) -> list[str]:
    """Non-blank lines under each heading named `title`, up to the next heading of the same or higher level."""
    out: list[str] = []
    level = None
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = HEADING.match(line)
        if m:
            depth = len(m.group(1))
            if level is not None and depth <= level:
                level = None
            if level is None and m.group(2).strip().lower() == title.lower():
                level = depth
            continue
        if level is not None and line.strip():
            out.append(line.strip())
    return out


def _table_rows(text: str) -> list[str]:
    """Data rows of every table: the first row of a table is its header, separator rows are dropped."""
    body, prev_table = [], False
    for line in text.splitlines():
        s = line.strip()
        is_row = s.startswith("|")
        if is_row and not prev_table:
            prev_table = True
            continue
        if is_row:
            if not SEPARATOR_ROW.match(s):
                body.append(s)
        else:
            prev_table = False
    return body


def _key(line: str) -> str:
    return " ".join(LIST_MARK.sub("", line).split()).lower()


def _gather(root: Path, files: list[Path], pick) -> list[tuple[str, str]]:
    seen: dict[str, None] = {}
    out = []
    for f in files:
        text = _read(f)
        if text is None:
            continue
        rel = f.relative_to(root).as_posix()
        for line in pick(f, text):
            k = _key(line)
            if k and k not in seen:
                seen[k] = None
                out.append((line, rel))
    return out


def _pick_attacks(path: Path, text: str) -> list[str]:
    lines = _sections(text, "Attack list")
    if path.name.upper() == "CLASSES.MD":
        lines += _table_rows(text)
    return lines


def _pick_minors(path: Path, text: str) -> list[str]:
    return _sections(text, "Minors")


def _bullets(items: list[tuple[str, str]]) -> str:
    return "".join(f"- {LIST_MARK.sub('', line)} (source: {src})\n" for line, src in items)


# ---------------------------------------------------------------- building

def build(root: Path, cfg, base: str, head: str, out: Path) -> list[str]:
    """Write the package into `out`; returns the area names in reading order."""
    rows = _changed(root, base, head)
    by_area = _assign(rows, cfg["audit"]["areas"])
    infos = []
    for name, area_rows in by_area.items():
        paths = [r[0] for r in area_rows]
        patch = _git(root, "diff", *DIFF_FLAGS, base, head, "--", *paths)
        per_file = []
        for path, add, rem in area_rows:
            file_patch = _git(root, "diff", *DIFF_FLAGS, base, head, "--", path)
            per_file.append((path, add, rem, classify.risk_path_hit(path, cfg),
                             classify.risk_terms_in(_added_text(file_patch), cfg)))
        infos.append({
            "name": name, "rows": per_file, "patch": patch,
            "add": sum(r[1] for r in area_rows), "rem": sum(r[2] for r in area_rows),
            "risk_paths": sum(1 for f in per_file if f[3]),
        })
    infos.sort(key=lambda a: (a["risk_paths"] == 0, -len(a["patch"]), a["name"]))

    out.mkdir(parents=True, exist_ok=True)
    for old in [*(out / n for n in GENERATED), *out.glob("area-*.patch"), *out.glob("area-*.md")]:
        if old.is_file():
            old.unlink()

    used: set[str] = set()
    for info in infos:
        stem = _safe(info["name"])
        while stem in used:
            stem += "_"
        used.add(stem)
        info["stem"] = stem
        (out / f"area-{stem}.patch").write_bytes(info["patch"])
        lines = [f"# Area {info['name']}", "", f"Patch: area-{stem}.patch", "", "## Files", ""]
        for path, add, rem, path_hit, terms in info["rows"]:
            note = []
            if path_hit:
                note.append("risk path")
            if terms:
                note.append("terms: " + ", ".join(terms))
            lines.append(f"- {path} (+{add}/-{rem})" + (f" [{'; '.join(note)}]" if note else ""))
        lines += ["", "## Diffstat", "", f"{len(info['rows'])} files, +{info['add']}/-{info['rem']}", ""]
        _write(out / f"area-{stem}.md", "\n".join(lines))

    attacks = _gather(root, _expand(root, cfg["audit"]["attack_globs"]), _pick_attacks)
    minors = _gather(root, _expand(root, cfg["audit"]["minors_globs"]), _pick_minors)
    skipped = [("attacks", g) for g in _unfilled(cfg["audit"]["attack_globs"])]
    skipped += [("minors", g) for g in _unfilled(cfg["audit"]["minors_globs"])]
    note = "".join(f"- skipped glob (no --plan or --key given): {g}\n" for kind, g in skipped if kind == "attacks")
    minor_note = "".join(f"- skipped glob (no --plan or --key given): {g}\n" for kind, g in skipped if kind == "minors")
    for _kind, g in skipped:
        print(f"orchkit: auditpkg: skipped glob {g!r}: pass --plan and --key to fill it", file=sys.stderr)
    _write(out / "attacks.md", "# Attacks\n\n" + note + (_bullets(attacks) or "none found\n"))
    _write(out / "minors.md", "# Minors\n\n" + minor_note + (_bullets(minors) or "none found\n"))
    _write(out / "audit-progress.md",
           "# Audit progress\n\nTick each box when its area is done.\n\n"
           + "".join(f"- [ ] {a['name']} (area-{a['stem']}.md)\n" for a in infos))

    index = ["# Audit index", "", f"Base {base}, head {head}.", "",
             "| area | files | +/- | bytes |", "| --- | --- | --- | --- |"]
    for a in infos:
        index.append(f"| {a['name']} | {len(a['rows'])} | +{a['add']}/-{a['rem']} | {len(a['patch'])} |")
    index += ["", "## Reading order", "", "Areas holding a risk path first, then the largest patch.", ""]
    index += [f"{n}. {a['name']}: area-{a['stem']}.md, area-{a['stem']}.patch" for n, a in enumerate(infos, 1)]
    index += ["", "## Other files", "", f"- attacks.md: {len(attacks)} entries",
              f"- minors.md: {len(minors)} entries", "- audit-progress.md: tick each area when done", ""]
    if skipped:
        index += ["## Skipped globs", ""]
        index += [f"- {g} ({kind}): skipped, needs --plan and --key" for kind, g in skipped]
        index.append("")
    _write(out / "INDEX.md", "\n".join(index))
    return [a["name"] for a in infos]


def main(argv: list[str], ctx: dict) -> int:
    try:
        opts = _parse_args(argv)
    except ValueError as exc:
        print(f"orchkit: auditpkg: {exc}\n{USAGE_TEXT}", file=sys.stderr)
        return USAGE
    root = Path(ctx.get("worktree_root") or ctx.get("repo_root") or ".")  # diffs the tree it runs in
    out = Path(opts["out"])
    if not out.is_absolute():
        out = Path.cwd() / out
    try:
        if out.exists() and (not out.is_dir() or any(out.iterdir())) and not opts["force"]:
            print(f"orchkit: BROKEN auditpkg: {out} is not empty; use --force to overwrite", file=sys.stderr)
            return BROKEN
        cfg = ctx["cfg"]
        filled = config.fill(cfg, plan=opts.get("plan"), key=opts.get("key"))
        names = build(root, filled, opts["base"], opts["head"], out)
    except GitFailed as exc:
        print(f"orchkit: BROKEN auditpkg: {exc}", file=sys.stderr)
        return BROKEN
    except OSError as exc:
        print(f"orchkit: BROKEN auditpkg: {type(exc).__name__}: {exc}", file=sys.stderr)
        return BROKEN
    print(f"auditpkg: {len(names)} areas written to {out}")
    return OK

