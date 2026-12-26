"""`orchkit layout check`: the files outside their place or misnamed. It reads git and the files, never writes.

Judged: files added or renamed since the merge base with the integration branch, plus staged and untracked
ones; every tracked file with `--all` or `[layout] migrated = true`. Ignored files are never judged. Paths and
names come from `orchkit.layout`.
"""

import ast
import contextlib
import contextvars
import os
import re
import stat
import subprocess
import sys
import warnings
from collections import Counter
from pathlib import Path

from orchkit import BROKEN, OK, REPORT, USAGE, config, layout

USAGE_LINE = "usage: orchkit layout check [--all] [--root DIR]"
GIT_TIMEOUT_S = 60
HEAD_CHARS = 65536  # frontmatter and a `#!` line are at the start
WORKTREES = ".worktrees/"  # Superpowers' own default, which the standard turns off
CODE_FOLDER = "contracts/"  # judged only when it holds nothing but Markdown: it can be code
HYPHENATED = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


class CheckError(RuntimeError):
    """git cannot answer, so nothing is known about the files."""


# The seconds the caller has left (the sweep's budget); None on the command line.
_LEFT = contextvars.ContextVar("layout_check_left", default=None)


@contextlib.contextmanager
def within(remaining):
    """Give every git call no more than `remaining()` seconds."""
    token = _LEFT.set(remaining)
    try:
        yield
    finally:
        _LEFT.reset(token)


def _timeout(label) -> float:
    remaining = _LEFT.get()
    if remaining is None:
        return GIT_TIMEOUT_S
    left = remaining()
    if left <= 0:
        raise CheckError(f"{label} skipped: budget used up")
    return min(GIT_TIMEOUT_S, left)


def has_repository(root) -> bool:
    """False only for a folder that truly has none: git says so and no `.git` is there or above it."""
    root = Path(root).resolve()
    try:
        proc = subprocess.run(["git", "rev-parse", "--git-dir"], cwd=root, capture_output=True,
                              timeout=_timeout("git rev-parse"), check=False, env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError) as error:
        raise CheckError(f"git rev-parse: {error}") from error
    return not (proc.returncode != 0 and b"not a git repository" in proc.stderr
                and not any((folder / ".git").is_symlink() or (folder / ".git").exists() for folder in (root, *root.parents)))


def _ask(root, *args, absent=None) -> str | None:
    """stdout of `git <args>`; None when it exits with `absent`, a CheckError on any other failure."""
    label = f"git {args[0]}"
    try:
        proc = subprocess.run(["git", *args], cwd=root, capture_output=True, timeout=_timeout(label), check=False)
    except (OSError, subprocess.SubprocessError) as error:
        raise CheckError(f"{label}: {error}") from error
    if proc.returncode == absent:
        return None
    if proc.returncode != 0:
        first = proc.stderr.decode(errors="replace").strip().split("\n")[0]
        raise CheckError(f"{label} exit {proc.returncode}: {first}")
    return proc.stdout.decode("utf-8", errors="surrogateescape")


def _git(root, *args) -> str:
    """stdout of a `git <args>` that has to succeed."""
    out = _ask(root, *args)
    if out is None:  # only with an `absent` code, which is not given here
        raise CheckError(f"git {args[0]}: no output")
    return out


def _names(out) -> list:
    return [name for name in out.split("\0") if name]


def _commit(root, ref):
    out = _ask(root, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}", absent=1)
    return None if out is None else out.strip()


def _base(root, branch, everything=False):
    """The commit the judged range starts at; None before the first commit."""
    head = _commit(root, "HEAD")
    current = _ask(root, "symbolic-ref", "-q", "--short", "HEAD", absent=1)
    if current is not None and current.strip() == branch:
        return head
    ref = _commit(root, f"refs/remotes/origin/{branch}") or _commit(root, f"refs/heads/{branch}")
    if ref is None:
        if head is not None and not everything:  # nothing would be judged: that is no pass
            raise CheckError(f"no integration branch {branch}: fetch it or set [project] integration_branch")
        judged = "every file is" if everything else "only uncommitted files are"
        print(f"NOTE: no integration branch {branch}; {judged} judged", file=sys.stderr)
        return head
    if head is None:
        return None
    merge_base = _ask(root, "merge-base", head, ref, absent=1)
    if merge_base is None:
        raise CheckError(f"git merge-base: HEAD and {branch} share no commit")
    return merge_base.strip()


def _added(root, base, index, untracked) -> set:
    """Paths new since `base`: added, copied or renamed (the new name), staged or not, and untracked."""
    if base is None:
        return set(index) | set(untracked)
    found = set(untracked)
    for staged in ((), ("--cached",)):  # the tree shows intent-to-add; the index a file since gone from disk
        fields = iter(_git(root, "diff", *staged, "--name-status", "-z", "-M", "--no-relative", "--no-ext-diff",
                           base, "--").split("\0"))
        for status in fields:
            if not status:
                continue
            name = next(fields)
            if status[0] in "RC":
                name = next(fields)
            if status[0] in "ARC":
                found.add(name)
    return found


def _head_of(path: Path) -> str | None:
    """The start of a regular file; None for a link, a pipe or a file gone from disk."""
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read(HEAD_CHARS)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as error:
        raise CheckError(f"cannot read {path}: {error}") from error


def _shown(text) -> str:
    """One printable line whatever the file is called."""
    if text.isprintable():
        return text
    return "".join(c if c.isprintable() else c.encode("unicode_escape", "backslashreplace").decode("ascii")
                   for c in text)


def _line(rel, problem, problems) -> str:
    why = "wrong name" if problem.kind == "name" and problem.right else problem.why
    line = f"{_shown(rel)}: {why}"
    if problem.right:
        line += f"; should be {_shown(problem.right)}"
    elif problem.kind == "place":
        missing = [p.why for p in problems if p.right is None and p.kind != "place"]
        line += f"; no full path: {', '.join(missing) or 'a person has to choose the name'}"
    return line


def _unit_folder(table, rel) -> str | None:
    """The folder that moves whole with this file in it (a research topic), or None."""
    parts = rel.split("/")
    spot = layout._spot(table, parts)  # the table's own reading of which folder is the unit
    if not spot or not spot[1].unit or spot[0] == "loose":
        return None
    how, _, depth = spot
    at = depth - 1 if how == "current" else depth
    return "/".join(parts[:at + 1]) if len(parts) > at + 1 else None


def _folder_line(folder, problem, count) -> str:
    """One line for a unit folder: `problem` is a probe's, a file deep enough that only the folder is judged."""
    why = "wrong name" if problem.kind == "name" and problem.right else problem.why
    line = f"{_shown(folder)}/: {why} ({count} files)"
    if problem.right:
        line += f"; should be {_shown(problem.right.removesuffix('probe/probe'))}"
    return line


def _imported(root, module, own, tracked) -> bool:
    """A tracked Python file other than `own` imports `module`."""
    for rel in tracked:
        if rel == own or not rel.endswith(".py"):
            continue
        path = root / rel
        try:
            if not stat.S_ISREG(path.lstat().st_mode):
                continue
            source = path.read_bytes()
            if module.encode() not in source:
                continue
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                tree = ast.parse(source)
        except (OSError, SyntaxError, ValueError, RecursionError):
            continue  # a file that cannot be parsed imports nothing
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or "", *(alias.name for alias in node.names)]
            else:
                continue
            if any(module in name.split(".") for name in names):
                return True
    return False


def _command_line(table, root, rel, index) -> str | None:
    """The problem with a new file as a command, or None."""
    commands = table.commands
    folder, _, name = rel.rpartition("/")
    if folder != commands["place"] or name.startswith("."):
        return None
    path = root / rel
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        return None
    # A tracked file's bit is the index's: some filesystems show every file as executable.
    executable = index[rel] == "100755" if rel in index else bool(mode & 0o111)
    if not executable and not (_head_of(path) or "").startswith("#!"):
        return None

    stem, dot, extension = name.rpartition(".")
    if not dot:
        stem, extension = name, ""

    def allowed(word):
        return word in commands["standard"] or (
            "-" in word and bool(HYPHENATED.fullmatch(word)) and word.split("-")[0] in commands["verbs"])

    if allowed(stem):
        return None
    if extension == "py" and "_" in stem and _imported(root, stem, rel, index):
        return None
    line = (f"{_shown(rel)}: a command is named {commands['name']} with a verb from the table, "
            f"or {', '.join(commands['standard'])}")
    better = stem.lower().replace("_", "-")
    if allowed(better):
        line += f"; should be {folder}/{better}{dot}{extension}"
    return line


def find(root, cfg, everything=False) -> list[str]:
    """One line per problem. Raises `CheckError` (git) or `layout.LayoutError` (table) when it cannot tell."""
    return _find(root, cfg, everything)[0]


def _find(root, cfg, everything) -> tuple:
    """(the problem lines, how many files the project's keep list holds back)."""
    table = layout.load()
    root = Path(_git(root, "rev-parse", "--show-toplevel").rstrip("\n"))
    everything = everything or bool(cfg.get("layout", {}).get("migrated", False))
    keep = cfg.get("layout", {}).get("keep", [])
    if not isinstance(keep, list) or not all(isinstance(entry, str) for entry in keep):
        raise CheckError("[layout] keep must be a list of paths")

    index = {}  # tracked path -> mode
    for entry in _names(_git(root, "ls-files", "-s", "-z")):
        meta, name = entry.split("\t", 1)
        index[name] = meta.split(" ", 1)[0]
    untracked = _names(_git(root, "ls-files", "--others", "--exclude-standard", "-z"))

    base = _base(root, cfg["project"]["integration_branch"], everything)
    added = _added(root, base, index, untracked)
    judged = added | set(index) | set(untracked) if everything else added

    code = any(name.startswith(CODE_FOLDER) and not name.lower().endswith(".md") for name in index)
    lines = []
    if any(name.startswith(WORKTREES) for name in (*index, *untracked)):
        lines.append(f"{WORKTREES}: {table.instructions['worktrees']}")
    # A trailing slash is git's entry for a repository nested in this one, not a file.
    there = [rel for rel in {*index, *untracked} if (root / rel).exists() or (root / rel).is_symlink()]
    lines += [f"{_shown(entry)}: in [layout] keep, but there is no such file"
              for entry in keep if not any(layout.kept([entry], rel) for rel in there)]
    count = sum(layout.kept(keep, rel) for rel in there)
    files = [rel for rel in sorted(judged) if not (
        layout.kept(keep, rel) or rel.endswith("/") or rel.startswith(WORKTREES) or (code and rel.startswith(CODE_FOLDER)))]
    folders = {rel: _unit_folder(table, rel) for rel in files}
    counts = Counter(folder for folder in folders.values() if folder)
    # A folder with several judged files is reported once; a single file is named.
    grouped = {folder: layout.problems(table, f"{folder}/probe/probe")
               for folder, count in counts.items() if count > 1}
    said = set()
    for rel in files:
        folder = folders[rel]
        whole = grouped.get(folder, [])
        if whole and folder not in said:
            said.add(folder)
            lines.append(_folder_line(folder, whole[0], counts[folder]))
        text = _head_of(root / rel) if rel.lower().endswith(".md") else None
        problems = layout.problems(table, rel, text)
        covered = {problem.why for problem in whole}
        lines += [_line(rel, problem, problems) for problem in problems if problem.why not in covered]
        if rel in added:  # an old script is called by path from elsewhere: only new ones are held to the name
            line = _command_line(table, root, rel, index)
            if line:
                lines.append(line)
    return lines, count


def _config_of(root) -> dict:
    """The settings of the tree at `root`, never those of the project the command was run from."""
    top = Path(_git(root, "rev-parse", "--show-toplevel").rstrip("\n"))
    for name in (config.CONFIG_NAME, config.LEGACY_CONFIG_NAME):
        if (top / name).is_file():
            return config.load(top / name)
    return config.defaults()


def main(argv: list[str], ctx: dict) -> int:
    argv = list(argv)
    if argv[:1] == ["check"]:
        del argv[0]
    everything, root = False, None
    while argv:
        arg = argv.pop(0)
        if arg == "--all":
            everything = True
        elif arg == "--root" and argv:
            root = argv.pop(0)
        elif arg in ("-h", "--help"):
            print(USAGE_LINE)
            return OK
        else:
            print(USAGE_LINE, file=sys.stderr)
            return USAGE
    try:
        # The tree the command runs in, so a worktree is judged and not the main checkout.
        cfg = _config_of(root) if root else ctx["cfg"]
        lines, count = _find(root or ctx.get("worktree_root") or ctx["repo_root"], cfg, everything)
    except (CheckError, layout.LayoutError, config.ConfigError, OSError) as error:
        print(f"layout check: BROKEN: {_shown(str(error))}", file=sys.stderr)
        return BROKEN
    for line in lines:
        print(line)
    if cfg.get("layout", {}).get("keep"):
        print(f"{count} files kept by [layout] keep")
    return REPORT if lines else OK
