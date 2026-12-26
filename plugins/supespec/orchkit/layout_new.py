"""`orchkit new <type> <topic words...>`: create one document where `layout.toml` puts it.

Prints the repo-relative path alone on stdout; notes go to stderr. Nothing is overwritten.
"""

import datetime
import os
import re
import subprocess
import sys
from pathlib import Path

from orchkit import BROKEN, OK, REPORT, USAGE, doclinks, layout, paths, progress_index

BLANK_ITEM = "none (<reason to fill in>)"
SPEC_KIT = {"spec": "/speckit-specify", "constitution": "/speckit-constitution"}
VALUED = ("--item", "--folder", "--root")
HELP = "usage: orchkit new <type> <topic words...> [--item ID] [--folder TOPIC] [--root DIR] [--dry-run]"
RESERVED_SUFFIX = ".tsv"  # the `also` entry of a numbered type that holds reserved numbers
_HOLE = re.compile(r"\{\{(TITLE|DATE|ITEM|NUMBER)\}\}")


class _Stop(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def _parse(argv: list[str]) -> tuple[dict, list[str]]:
    opts, words, rest = {}, [], list(argv)
    while rest:
        arg = rest.pop(0)
        if arg == "--":
            words += rest
            break
        if arg == "--dry-run":
            opts[arg] = True
        elif arg in VALUED:
            if not rest or not rest[0].strip():
                raise _Stop(USAGE, f"{arg} needs a value")
            opts[arg] = rest.pop(0)
        elif arg.startswith("-"):
            raise _Stop(USAGE, f"unknown argument {arg!r}")
        else:
            words.append(arg)
    return opts, words


def _git(root: Path, *args) -> tuple[int, str]:
    try:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                              errors="replace", timeout=30, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise _Stop(BROKEN, f"git: {exc}") from exc
    return done.returncode, done.stdout if done.returncode in (0, 1) else done.stderr.strip()


def _integration_refs(root: Path, branch: str) -> list[str]:
    """The full refs of the integration branch that exist: the local one and `origin/`."""
    found = []
    for ref in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}", f"refs/remotes/{branch}"):
        code, out = _git(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}")
        if code == 0:
            found.append(ref)
        elif code != 1:
            raise _Stop(BROKEN, f"git rev-parse: {out}")
    return found


def _reserved(text: str) -> list[int]:
    found = []
    for line in text.splitlines():
        match = layout.NUMBER.fullmatch(line.split("\t")[0].strip())
        if match:
            found.append(int(match[1]))
    return found


def _numbers(names) -> list[int]:
    """The numbers in file names; a name that starts with a date has none."""
    found = []
    for name in names:
        match = None if layout.DATE.match(name) else layout.NUMBER.match(name)
        if match:
            found.append(int(match[1]))
    return found


def _next_number(root: Path, kind, branch: str) -> int:
    """One above the highest in the folder and the places it used to live, here and on the integration refs, reserved
    lists included."""
    places = (kind.place, *kind.old)  # a project not yet migrated still numbers in an old place
    reserved = [name for name in kind.also if name.endswith(RESERVED_SUFFIX)]
    taken = []
    for place in places:
        folder = root / place
        taken += _numbers(p.name for p in folder.iterdir()) if folder.is_dir() else []
        for name in reserved:
            if (folder / name).is_file():
                taken += _reserved((folder / name).read_text(encoding="utf-8", errors="replace"))

    refs = _integration_refs(root, branch)
    if not refs:
        print(f"orchkit: new: no commit on branch {branch}; numbered from {kind.place}/ and its old places alone",
              file=sys.stderr)
    for ref in refs:
        for place in places:
            code, out = _git(root, "ls-tree", "-z", "--name-only", ref, "--", f"{place}/")
            if code != 0:
                raise _Stop(BROKEN, f"git ls-tree: {out}")
            names = [path.rsplit("/", 1)[-1] for path in out.split("\0") if path]
            taken += _numbers(names)
            for name in set(reserved) & set(names):
                code, out = _git(root, "show", f"{ref}:./{place}/{name}")
                if code != 0:
                    raise _Stop(BROKEN, f"git show: {out}")
                taken += _reserved(out)
    return max(taken, default=0) + 1


def _content(table, key: str, values: dict) -> str:
    if table.types[key].template:
        text = table.template_path(key).read_text(encoding="utf-8")
    else:
        text = f"---\ntype: {key}\ndate: {{{{DATE}}}}\nitem: {{{{ITEM}}}}\nstatus: open\n---\n# {{{{TITLE}}}}\n"
    if values["ITEM"] == BLANK_ITEM:  # a task row ID is built on the item: leave the ID itself to fill in
        text = text.replace("{{ITEM}}.", "<ID>.")
    # One pass: a placeholder typed in the topic stays as typed.
    return _HOLE.sub(lambda m: values[m[1]], text)


def _check_parents(root: Path, rel: str) -> None:
    """Refuse a folder on the way that is a link leading outside the root."""
    real = root.resolve()
    step = root
    for part in rel.split("/")[:-1]:
        step = step / part
        if step.is_symlink() and not step.resolve().is_relative_to(real):
            raise _Stop(REPORT, f"{step} is a link that leads outside {root}")


def _create(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o666)
    except FileExistsError:
        raise _Stop(REPORT, f"{path} exists; nothing changed") from None
    try:
        try:
            while data:
                data = data[os.write(fd, data):]
        finally:
            os.close(fd)
    except BaseException:
        path.unlink(missing_ok=True)  # ours: O_EXCL made it
        raise


def _new(argv: list[str], ctx: dict) -> int:
    opts, words = _parse(argv)
    table = layout.load()
    valid = ", ".join(key for key in table.types if key not in SPEC_KIT)
    if not words:
        raise _Stop(USAGE, f"needs a type and a topic; types: {valid}\n{HELP}")
    key, words = words[0], words[1:]
    if key in SPEC_KIT:
        raise _Stop(USAGE, f"Spec Kit creates the {key}: use {SPEC_KIT[key]}")
    kind = table.types.get(key)
    if kind is None or not kind.name:
        raise _Stop(USAGE, f"unknown type {key!r}; types: {valid}")

    title = " ".join(words).strip()
    item = opts.get("--item", BLANK_ITEM).strip()
    if not (title + item).isprintable():
        raise _Stop(USAGE, "the topic and --item must be one line of text")
    try:
        layout.slug(title)
    except layout.LayoutError:
        raise _Stop(USAGE, f"needs a topic with an ASCII letter or digit; got {title!r}") from None

    root = Path(opts.get("--root") or ctx.get("worktree_root") or ctx["repo_root"])
    if not root.is_dir():
        raise _Stop(USAGE, f"--root {root} is not a folder")
    folder = opts.get("--folder")
    if folder is not None:
        if "{topic}" not in kind.place:
            raise _Stop(USAGE, f"{key} has no topic folder")
        try:
            existing = root / kind.place.replace("{topic}", layout.slug(folder))
        except layout.LayoutError as exc:
            raise _Stop(USAGE, f"--folder: {exc}") from None
        if not existing.is_dir():
            raise _Stop(USAGE, f"no topic folder {existing}")

    day = datetime.datetime.fromtimestamp(paths.now()).date().isoformat()
    number = None
    if "{number}" in kind.name:
        number = _next_number(root, kind, ctx["cfg"]["project"]["integration_branch"])
    rel = layout.target(table, key, title, day=day, number=number, folder_topic=folder)
    data = _content(table, key, {"TITLE": title[0].upper() + title[1:], "DATE": day, "ITEM": item,
                                 "NUMBER": "" if number is None else f"{number:04d}"}).encode("utf-8")

    _check_parents(root, rel)
    path = root / rel
    if path.exists() or path.is_symlink():
        raise _Stop(REPORT, f"{path} exists; nothing changed")
    if not opts.get("--dry-run"):
        _create(path, data)
        doclinks.fill_new(root, rel)
    print(rel)

    page = root / ctx["cfg"]["progress"]["page"]
    if key == "plan" and page.is_file() and progress_index.layout(
            page.read_text(encoding="utf-8", errors="replace")) == "split":
        print(f"orchkit: new: add its row with `orchkit progress add --plan {rel}`", file=sys.stderr)
    return OK


def main(argv: list[str], ctx: dict) -> int:
    if argv in (["-h"], ["--help"]):
        print(HELP)
        return OK
    try:
        return _new(argv, ctx)
    except _Stop as stop:
        print(f"orchkit: new: {stop}", file=sys.stderr)
        return stop.code
    except (layout.LayoutError, OSError, UnicodeError, KeyError) as exc:  # KeyError: no zone data
        print(f"orchkit: new: {type(exc).__name__}: {exc}", file=sys.stderr)
        return BROKEN
