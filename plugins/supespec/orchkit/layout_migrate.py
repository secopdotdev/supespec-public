"""`orchkit layout migrate`: move a project's documents to where `layout.toml` says, with history and links.

  orchkit layout migrate [--apply [--commit]] [--map FILE] [--json] [--root DIR]

The default is a dry run. `--apply` needs a clean tree and a branch other than the integration branch; it moves with
`git mv` and checks the result. It commits nothing, or with `--commit` it makes two commits, the moves alone and then
the rewrites, so git follows every file. A failure restores the tree and the branch. When unsure, a file is listed, not
moved; `--apply` records what stays in `[layout] keep`. No `.gitignore` is edited.
`--map` rows are `old<TAB>new` or `old<TAB>keep` (never moved and never edited; a folder ends in `/`).
"""

import argparse
import contextlib
import fcntl
import fnmatch
import json
import os
import posixpath
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
import tomllib
from bisect import bisect_left
from collections import Counter
from pathlib import Path

from orchkit import BROKEN, OK, REPORT, USAGE, layout, layout_links, layout_reads
from orchkit.config import LEGACY_CONFIG_NAME

# Never rewritten: other people's code and frozen records. Captured output: only its links follow.
FOREIGN = {"archive", "vendor", "vendored", "third_party", "node_modules", "dist", "build"}
CAPTURE_DIRS = {"evidence", "sources", "fixtures", "__fixtures__", "testdata"}
CAPTURE_EXTS = (".out", ".log", ".diff", ".patch", ".txt")
TEMPORARY = ".orchkit-renaming"
WRITING = ".orchkit-writing"  # a file being written, beside its target
RUN_LOCK = "orchkit-layout-migrate.lock"  # in the git folder: one migration of a tree at a time
LOCK_WAIT_S = 30  # how long a restore waits for another git's index.lock
SHARED = ("main", "master", "trunk")  # never applied on when the project names no integration branch
# A script that finds a folder by counting up from its own place.
COUNTS = re.compile(r"parents\[\d+\]|\.parent\.parent|dirname\([^\n]*dirname|\.\./|['\"]\.\.['\"]|dirname[^\n]*\.\.")
SCRIPTS = (".py", ".sh", ".bash", ".js", ".mjs", ".cjs", ".ts", ".ps1", ".rb")
CHECKBOX = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\[([ xX])\]")


class Git(RuntimeError):
    """git or the table cannot be used (exit 2)."""


class Usage(ValueError):
    """The request cannot be carried out as given (exit 64)."""


class Check(RuntimeError):
    """The applied result is not what was planned."""


class Failed(RuntimeError):
    """The apply stopped. `differs`: what the restore could not put back; `foreign`: another session's files."""

    def __init__(self, error, differs, foreign, advice):
        super().__init__(str(error))
        self.error, self.differs, self.foreign, self.advice = error, differs, foreign, advice


def _environment():
    return {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}


def _run(command, root, env):
    """Like `subprocess.run`, but an interrupted git is asked to end, so it removes its own lock files."""
    with subprocess.Popen(command, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            out, err = proc.communicate(timeout=600)
        except BaseException:
            proc.terminate()
            try:
                proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            raise
    return subprocess.CompletedProcess(command, proc.returncode, out, err)


def _git(root, *args, check=True, literal=True):
    env = _environment()
    env.update(GIT_LITERAL_PATHSPECS="1" if literal else "0")
    command = ["git", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false", "-c", "log.showRoot=true", *args]
    try:
        out = _run(command, root, env)
    except (OSError, subprocess.SubprocessError) as error:
        raise Git(f"git {args[0]}: {error}") from error
    if check and out.returncode:
        raise Git(f"git {args[0]} failed: {out.stderr.decode('utf-8', 'replace').strip()}")
    return out.returncode, out.stdout.decode("utf-8", "surrogateescape")


def _git_paths(root, args, paths):
    paths = list(paths)
    for at in range(0, len(paths), 200):
        _git(root, *args, "--", *paths[at:at + 200])


def _tracked(root) -> dict:
    """path -> mode."""
    rows = _git(root, "ls-files", "-s", "-z")[1].split("\0")
    return {path: meta.split()[0] for meta, _, path in (row.partition("\t") for row in rows) if path}


def _replace(path, data):
    """Whole or not at all: a write that stops partway leaves `path` as it was, so no restore takes it for an edit."""
    temporary = path.with_name(WRITING)
    temporary.write_bytes(data)
    if path.exists():
        temporary.chmod(path.stat().st_mode)
    os.replace(temporary, path)


def _write(path, data):
    _replace(path, data)


def _inside(rel) -> bool:
    parts = rel.split("/")
    return not rel.startswith("/") and not any(p in ("", ".", "..", ".git") for p in parts)


class Repo:
    def __init__(self, root, table):
        self.root, self.table = root, table
        self.files = _tracked(root)
        self._texts = {}
        self._dates = None

    def first_dates(self):
        """path -> the local date of the commit that first added the file, followed through renames.

        One pass over the history: `git log --follow` for each file takes minutes on a large repository.
        """
        if self._dates is None:
            out = _git(self.root, "log", "--topo-order", "-M", "--name-status", "-z", "--date=format-local:%Y-%m-%d",
                       "--format=%x01%ad")[1]
            self._dates, then = {}, {rel: rel for rel in self.files}  # then: the name in older commits -> now
            cells, day, at = out.split("\0"), None, 0
            while at < len(cells):
                cell = cells[at].lstrip("\n")
                at += 1
                if cell.startswith("\x01"):
                    day, _, cell = cell[1:].partition("\n")
                    cell = cell.lstrip("\n")
                if not cell:
                    continue
                paths = cells[at:at + (2 if cell[0] in "RC" else 1)]
                at += len(paths)
                now = then.get(paths[-1])
                if now is None:
                    continue
                self._dates[now] = day
                if cell[0] in "ARC":
                    del then[paths[-1]]  # nothing older is this file
                if cell[0] in "RC":
                    then[paths[0]] = now
        return self._dates

    def regular(self, rel):
        return self.files.get(rel, "").startswith("100")

    def text(self, rel):
        """A tracked regular file's text, or None for anything binary."""
        if rel not in self._texts:
            text = None
            if self.regular(rel):
                try:
                    raw = (self.root / rel).read_bytes()
                except FileNotFoundError:
                    raw = None
                if raw is not None and b"\0" not in raw:
                    text = raw.decode("utf-8", "surrogateescape")
            self._texts[rel] = text
        return self._texts[rel]


# --- planning -------------------------------------------------------------

def _frontmatter_date(text):
    lines = (text or "").lstrip("\ufeff").splitlines()
    if not lines or lines[0].rstrip() != "---":
        return None
    for line in lines[1:]:
        if line.rstrip() == "---":
            break
        match = re.match(r"date:\s*[\"']?(\d{4}-\d{2}-\d{2})", line)
        if match and layout._real_date(match[1]):
            return match[1]
    return None


def _date(repo, rel):
    found = _frontmatter_date(repo.text(rel))
    return found or repo.first_dates().get(rel)


def _dated(repo, rel):
    """`rel` with a date in front of its name, or None."""
    day = _date(repo, rel)
    folder, name = posixpath.split(rel)
    return posixpath.join(folder, f"{day}-{name}") if day else None


def _right(repo, rel):
    """(new path or None, why not) from the table's judgement, supplying a missing date."""
    table, text = repo.table, repo.text(rel)
    found = layout.problems(table, rel, text)
    if all(p.right for p in found):
        return (found[-1].right if found else rel), None
    why = "; ".join(p.why for p in found if not p.right)
    kind = table.types[layout.classify(table, rel, text)]
    name = posixpath.basename(rel)
    if "{date}" not in kind.name or any(layout._real_date(d) for d in layout.DATE.findall(name)):
        return None, why
    dated = _dated(repo, rel)
    if not dated or layout.classify(table, dated, text) != kind.key:
        return None, why
    again = layout.problems(table, dated, text)
    if not all(p.right for p in again):
        return None, why
    return (again[-1].right if again else dated), None


def _eligible(table, folder) -> bool:
    """An old place, or a folder below one."""
    spot = layout._spot(table, [*folder.split("/"), "x.md"])
    return bool(spot) and spot[0] == "old"


class Plan:
    def __init__(self, repo):
        self.repo = repo
        self.rows = {}  # old -> (new, type, group)
        self.left = {}  # path -> why
        self.held = set()  # folders that stay because a program reads them
        self.holds = {}  # the same, as shown -> {"files": how many stay, "read_by": file:line}

    def add(self, old, new, kind, group=None):
        if new != old:
            self.rows[old] = (new, kind, group)

    def drop(self, old, why):
        """Leave a file where it is; a folder that moves whole stays whole."""
        if old not in self.rows:
            self.left.setdefault(old, why)
            return
        group = self.rows[old][2]
        members = [o for o, row in self.rows.items() if group and row[2] == group] or [old]
        for member in members:
            del self.rows[member]
            self.left.setdefault(member, why if member == old else f"its folder stays whole: {old}: {why}")


def _plan_units(plan, notes) -> set:
    """Topic folders move whole. Returns every file dealt with here."""
    repo, table, taken = plan.repo, plan.repo.table, set()
    for kind in table.types.values():
        if not (kind.unit and kind.name and kind.place.endswith("/{topic}")):
            continue
        parent = kind.place.rsplit("/", 1)[0]
        for base in (parent, *kind.old):
            depth = len(base.split("/"))
            units = {}
            for rel in repo.files:
                if rel.startswith(f"{base}/") and rel.count("/") > depth:
                    units.setdefault("/".join(rel.split("/")[:depth + 1]), []).append(rel)
            for folder, members in units.items():
                taken.update(members)
                if layout.skipped(table, f"{folder}/x.md"):
                    if base != parent and not layout.supporting(table, folder.split("/")[-1]):
                        plan.left.update((m, "in a folder the table skips") for m in members)
                    continue
                try:
                    topic = layout.slug(folder.split("/")[-1])
                except layout.LayoutError:
                    plan.left.update((m, "the folder name has no ASCII letter or digit") for m in members)
                    continue
                odd = [m for m in members if not repo.regular(m)]
                if odd:
                    if base != parent or f"{parent}/{topic}" != folder:
                        plan.left.update((m, f"its folder holds a symlink or submodule: {odd[0]}") for m in members)
                    continue
                for rel in members:
                    rest = rel[len(folder) + 1:]
                    name = rest
                    if "/" not in rest and rest.lower().endswith(".md") and layout.problems(table, rel, repo.text(rel)):
                        new, why = _right(repo, rel)
                        if new:
                            name = posixpath.basename(new)
                        elif why:
                            notes.append(f"{rel}: the name is still wrong: {why}")
                    plan.add(rel, f"{parent}/{topic}/{name}", kind.key, group=folder)
    return taken


def _plan_supporting(plan) -> set:
    """A supporting folder directly under an old place moves whole and keeps its names."""
    repo, table, taken = plan.repo, plan.repo.table, set()
    for rel, mode in repo.files.items():
        parts = rel.split("/")
        spot = layout._spot(table, parts)
        if not spot or spot[0] != "old":
            continue
        _, kind, depth = spot
        if len(parts) <= depth + 1 or not layout.supporting(table, parts[depth]):
            continue
        taken.add(rel)
        place = kind.place.rsplit("/", 1)[0] if kind.unit else kind.place
        folder = "/".join(parts[:depth + 1])
        if "{" in place:
            plan.left[rel] = "a supporting folder with no single place to go"
        else:
            plan.add(rel, "/".join([place, *parts[depth:]]), kind.key, group=folder)
    for rel in taken:
        group = plan.rows.get(rel, (None, None, None))[2]
        odd = [m for m in taken if not repo.regular(m) and m.startswith(f"{group}/")]
        if group and odd:
            plan.drop(rel, f"its folder holds a symlink or submodule: {odd[0]}")
    return taken


def _family_word(repo, rel, kind):
    """An unsuffixed review that its name or first heading calls something else: (type key or None, why not)."""
    table = repo.table
    family = [k for k in table.types.values() if k.place == kind.place]
    stem = posixpath.basename(rel).rsplit(".", 1)[0].lower()
    if any(re.search(rf"[-_]{word}$", stem) for k in family for word in (k.key, *k.words)):
        return None, None
    heading = re.search(r"^#{1,6}[ \t]+(.+)$", repo.text(rel) or "", re.M)
    words = set(re.findall(r"[a-z]+", f"{stem} {heading[1].lower() if heading else ''}"))
    named = [k for k in family if words & {k.key, *k.words}]
    if not named or named == [kind]:
        return None, None
    if len(named) > 1:
        return None, f"its name or heading says both {' and '.join(k.key for k in named)}"
    return named[0].key, None


def _ignore_rules(repo) -> list:
    """(source, its folder, pattern) of every tracked `.gitignore` line."""
    rules = []
    for rel in repo.files:
        if posixpath.basename(rel) == ".gitignore":
            for line in (repo.text(rel) or "").splitlines():
                pattern = line.strip().lstrip("\ufeff")
                if pattern and not pattern.startswith("#"):
                    rules.append((rel, posixpath.dirname(rel), pattern.removeprefix("!").rstrip("/")))
    return rules


def _names_folder(pattern, inside) -> bool:
    """A `.gitignore` pattern speaks of the folder `inside` (relative to the file) or of something in it."""
    parts = inside.split("/")
    segments = [s for s in pattern.split("/") if s]
    if parts[-1] in segments:
        return True
    if "/" not in pattern or segments[0] == "**":
        return False  # matches by name wherever the folder is
    for part, segment in zip(parts, segments):
        if segment == "**":
            return True
        if not fnmatch.fnmatchcase(part, segment):
            return False
    return True


def _gitignore_holds(repo, rules, folder, to):
    """Why a folder that would move to `to` has to stay, or None. A fresh worktree shows no ignored file, so the
    rules themselves are read."""
    own = [f for f in repo.files if f.startswith(folder + "/") and posixpath.basename(f) == ".gitignore"]
    if own or os.path.lexists(repo.root / folder / ".gitignore"):
        return f"it holds its own .gitignore: {folder}/.gitignore"
    for source, base, pattern in rules:
        if base and not folder.startswith(base + "/"):
            continue
        if base and not f"{to}/".startswith(base + "/"):
            return f"the rules of {source} would stop applying to it"
        if _names_folder(pattern, folder[len(base) + 1:] if base else folder):
            return f"{source} has a rule for it: {pattern}"
    return None


def _plan_gitignored(plan):
    groups = {}
    for old, (new, _, group) in plan.rows.items():
        if group:
            groups.setdefault(group, (old, new))
    rules = _ignore_rules(plan.repo)
    for folder, (old, new) in groups.items():
        rest = old[len(folder) + 1:]
        to = new[:-len(rest) - 1] if new.endswith("/" + rest) else posixpath.dirname(new)
        why = _gitignore_holds(plan.repo, rules, folder, to)
        if why:
            plan.drop(old, why)


def _plan_ignored(plan, notes):
    """Ignored files stay where they are. A folder stays whole when moving it would stop one being ignored."""
    repo = plan.repo
    groups = {}
    for old, (_, _, group) in plan.rows.items():
        if group:
            groups.setdefault(group, old)
    for folder, member in groups.items():
        entries = _git(repo.root, "ls-files", "-z", "-o", "-i", "--exclude-standard", "--directory", "--", folder)[1]
        entries = [e for e in entries.split("\0") if e]
        for entry in entries:
            out = _git(repo.root, "check-ignore", "-v", "--", entry, check=False, literal=False)[1]
            rule = out.split("\t")[0].split(":", 2)  # source:line:pattern
            if len(rule) != 3:
                continue
            source, pattern = rule[0], rule[2]
            if (source.startswith(folder + "/") and not source.startswith(entry)) or f"{folder}/" in pattern:
                plan.drop(member, f"{entry} is ignored by {source}: moving the folder would expose it")
                break
        else:
            if entries:
                notes.append(f"{folder}: {len(entries)} ignored entries stay behind at the old path, e.g. {entries[0]}")


def _case_folder(repo, folder):
    """Why a subfolder of a place is a set that flattening would break apart, or None."""
    depth = folder.count("/") + 1
    named = {posixpath.basename(path) for path in repo.table.files.values()}
    for rel in repo.files:
        if rel.startswith(folder + "/") and (rel.count("/") > depth or posixpath.basename(rel) in named):
            return f"{folder}/ is a case folder (it has subfolders or a project page): flattening breaks it apart"
    return None


def _judge(plan, rel):
    repo, table = plan.repo, plan.repo.table
    text = repo.text(rel)
    key = layout.classify(table, rel, text)
    if key not in table.types:
        return
    kind = table.types[key]
    if kind.name is None or not layout.problems(table, rel, text):
        return
    parts = rel.split("/")
    name = parts[-1]
    spot = layout._spot(table, parts)
    if name in kind.old_files and len(parts) > 1:
        return plan.drop(rel, "a handoff page inside another folder: its topic is that folder's to say")
    if spot and len(parts) > spot[2] + 1:
        why = _case_folder(repo, "/".join(parts[:spot[2] + 1]))
        if why:
            return plan.drop(rel, why)
    if not spot and name not in kind.old_files:
        roots = {k.place.split("/")[0] for k in table.types.values() if k.movable and "/" in k.place}
        dated = bool(layout.DATE.search(name))
        if len(parts) == 1 and not dated:
            return plan.drop(rel, f"looks like a {key}, but an undated file at the root may be a living page")
        if len(parts) > 1 and parts[0] not in roots:
            return plan.drop(rel, f"looks like a {key}, but it sits in a tree of its own")
        if not dated and layout._frontmatter_type(text) is None:
            return plan.drop(rel, f"only the last word of its name says it is a {key}")

    other, why = None, None
    if name not in kind.also:
        other, why = _family_word(repo, rel, kind)
    if why:
        return plan.drop(rel, why)
    if other:
        day_path = rel if layout.DATE.search(name) else _dated(repo, rel)
        day = layout.DATE.search(posixpath.basename(day_path or ""))
        stem = layout.DATE.sub(" ", name.rsplit(".", 1)[0])
        meaning = {other, *table.types[other].words}
        topic = " ".join(w for w in re.split(r"[^A-Za-z0-9]+", stem) if w.lower() not in meaning)
        kind, key = table.types[other], other
        try:
            new = layout.target(table, other, topic, day=day[0] if day else "")
        except layout.LayoutError as error:
            return plan.drop(rel, f"a {other} with no usable date or topic: {error}")
    else:
        new, why = _right(repo, rel)
        if not new:
            return plan.drop(rel, why)

    words = "|".join(map(re.escape, (key, *kind.words)))
    if name not in kind.old_files and re.fullmatch(rf"(?:[\d-]+-)?(?:{words})(?:-(?:{words}))?\.md",
                                                   posixpath.basename(new)):
        return plan.drop(rel, "the topic is missing from the name")
    if spot and len(parts) > spot[2] + 1:
        folders = parts[spot[2]:-1]
        try:
            kept = all(layout.slug(f) in posixpath.basename(new) for f in folders)
        except layout.LayoutError:
            kept = False
        if any(layout.DATE.search(f) for f in folders):
            return plan.drop(rel, f"in the subfolder {'/'.join(folders)}: its date would double in the new name")
        if not kept:
            return plan.drop(rel, f"in the subfolder {'/'.join(folders)}: moving it out loses that")
    if new != rel and layout.problems(table, new, text):
        return plan.drop(rel, f"{new} would still be wrong")
    plan.add(rel, new, key)


def _links_and_mentions(repo):
    """Who uses what: target -> the files that link to it."""
    users = {}
    for rel in repo.files:
        text = repo.text(rel)
        if text is None:
            continue
        for _, _, raw in layout_links.find_links(rel, text):
            parts = layout_links.split_target(raw)
            if parts:
                users.setdefault(layout_links.resolve(rel, parts[1]), set()).add(rel)
    return users


def _plan_companions(plan):
    repo, table = plan.repo, plan.repo.table
    users = _links_and_mentions(repo)
    companions = {}
    for target, linkers in users.items():
        if (not target or not repo.regular(target) or target.lower().endswith(".md") or target in plan.rows
                or target in plan.left or layout.skipped(table, target)
                or layout.classify(table, target) is not None):
            continue
        folder = posixpath.dirname(target)
        for rel in linkers:
            old_dir = posixpath.dirname(rel)
            if rel in plan.rows and plan.rows[rel][2] is None and (folder == old_dir or folder.startswith(old_dir + "/")):
                companions.setdefault(target, old_dir)
    for target, old_dir in companions.items():
        linkers = users[target]
        if not all(rel in plan.rows and posixpath.dirname(rel) == old_dir for rel in linkers):
            continue
        if any(target in (repo.text(rel) or "") for rel in repo.files
               if rel not in linkers and not rel.startswith(old_dir + "/")):
            continue
        new_dirs = {posixpath.dirname(plan.rows[rel][0]) for rel in linkers}
        if len(new_dirs) == 1 and old_dir:
            plan.add(target, posixpath.join(new_dirs.pop(), posixpath.relpath(target, old_dir)), "companion")


def _plan_collisions(plan):
    repo, table = plan.repo, plan.repo.table
    lower = {}
    for rel in repo.files:
        lower.setdefault(rel.lower(), []).append(rel)
    wanted = Counter(new.lower() for new, _, _ in plan.rows.values())
    bad = {}
    for old, (new, kind, _) in plan.rows.items():
        parts = new.split("/")
        above = ["/".join(parts[:i]) for i in range(1, len(parts))]
        if wanted[new.lower()] > 1:
            bad[old] = f"two files want {new}"
        elif [f for f in lower.get(new.lower(), []) if f != old] or (
                new.lower() != old.lower() and os.path.lexists(repo.root / new)):
            bad[old] = f"the target exists: {new}"
        elif any(p.lower() in lower or (repo.root / p).is_symlink() for p in above):
            bad[old] = f"a folder of {new} is a file or a symlink"
    for key, kind in table.types.items():
        if not kind.name or "{number}" not in kind.name:
            continue
        numbers = Counter()
        final = [plan.rows.get(rel, (rel,))[0] for rel in repo.files]
        for rel in final:
            match = layout.NUMBER.match(posixpath.basename(rel))
            if posixpath.dirname(rel) == kind.place and match:
                numbers[int(match[1])] += 1
        for old, (new, planned, _) in plan.rows.items():
            match = layout.NUMBER.match(posixpath.basename(new))
            if planned == key and match and numbers[int(match[1])] > 1:
                bad.setdefault(old, f"the number of {new} is taken")
    for rel, mode in repo.files.items():
        if mode == "120000":
            to = layout_links.resolve(rel, os.readlink(repo.root / rel))
            for old in plan.rows:
                if to and (old == to or old.startswith(to + "/")):
                    bad.setdefault(old, f"a symlink points at it: {rel}")
    for old, why in bad.items():
        if old in plan.rows:
            plan.drop(old, why)


def _read_map(path, repo):
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        raise Usage(f"--map: {error}") from error
    moves, keep = {}, []
    for number, line in enumerate(lines, 1):
        if not line.strip() or line.startswith("#"):
            continue
        cells = [c.strip() for c in line.split("\t")]
        if len(cells) != 2 or not all(cells):
            raise Usage(f"--map line {number}: want old<TAB>new or old<TAB>keep")
        old, new = cells
        if new == "keep":
            held = [f for f in repo.files if f == old or (old.endswith("/") and f.startswith(old))]
            if not held:
                raise Usage(f"--map line {number}: not tracked: {old}")
            keep += held
        elif not repo.regular(old) or not _inside(new):
            raise Usage(f"--map line {number}: unusable row: {old} -> {new}")
        else:
            moves[old] = new
    return moves, set(keep)


def _config_keep(repo) -> list:
    path = repo.root / repo.table.files["config"]
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        keep = data.get("layout", {}).get("keep", [])
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, AttributeError) as error:
        raise Git(f"{path}: {error}") from error
    if not isinstance(keep, list) or not all(isinstance(entry, str) for entry in keep):
        raise Git(f"{path}: [layout] keep must be a list of paths")
    return keep


def _emptying(rows) -> set:
    """The folders a move takes files out of."""
    found = set()
    for old, (new, *_) in rows.items():
        parts = old.split("/")
        found |= {a for a in ("/".join(parts[:i]) for i in range(1, len(parts))) if not new.startswith(a + "/")}
    return found


DATA = (".json", ".sql", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".xml")


def _telling(place) -> tuple:
    """Programs first, then files that hold data: the first one named is the one to change."""
    rel, line = place
    return rel.endswith(DATA), rel, line


def _document_places(table) -> set:
    """Where documents live, old and new. `contracts/` at the root can be code, so it is not one."""
    places = {"docs"} | {k.place.split("/{")[0] for k in table.types.values()}
    return places | {old for k in table.types.values() for old in k.old if old != "contracts"}


def _named(places) -> str:
    ordered = sorted(places, key=_telling)
    also = ", ".join(f"{f}:{n}" for f, n in ordered[1:4])
    return f" (also {also}{f' and {len(ordered) - 4} more places' if len(ordered) > 4 else ''})" if also else ""


def _more(lines) -> str:
    return f" (and {len(lines) - 1} more lines)" if len(lines) > 1 else ""


def _readers(repo):
    """(rel, why it never holds or None) of every file that can name a folder."""
    table = repo.table
    own = {table.files["config"], LEGACY_CONFIG_NAME}
    places = _document_places(table)
    for rel in repo.files:
        if rel in own or not (layout_reads.is_code(rel) or layout_reads.is_captured(rel)):
            continue
        why = layout_reads.not_live(rel, places)
        if _treatment(table, rel, set()) != "none" or FOREIGN.intersection(rel.split("/")[:-1]) == {"archive"}:
            yield rel, why


def _plan_reads(plan, notes):
    """A folder that live code reads as data stays put, whole, with the file and line that read it. What any other
    file names is listed for a person."""
    repo, table = plan.repo, plan.repo.table
    folders = layout_links.folders(repo.files)
    code = list(_readers(repo))
    before = dict(plan.rows)
    listed = {}  # (read path, file) -> (lines, why it holds nothing)
    found = {}  # read path -> [(file, line)]
    while True:
        rows = {old: row for old, row in plan.rows.items() if row[1] != "map"}
        whole = _folder_map(repo, plan.rows)[0]
        tree = layout_reads.Tree(repo.files, folders, _emptying(rows))
        if not tree.candidates:
            break
        found = {}
        for rel, why in code:
            text = repo.text(rel)
            # An exact path in a file that holds nothing is the rewrite's own business to report.
            edited = why is not None or _treatment(table, rel, set()) == "edit"
            for path, line in layout_reads.reads(rel, text, tree, whole, edited) if text else ():
                if rel.startswith(path + "/") or rel == path:
                    continue
                reason = why or ("a permission pattern, not a program"
                                 if layout_reads.permission(rel, text, line, path) else
                                 "an exclusion, which reads nothing"  # in an ignore file `!` brings a folder back
                                 if not rel.endswith("ignore") and layout_reads.excluded(text, line, path) else None)
                if reason:
                    listed.setdefault((path, rel), (set(), reason))[0].add(line)
                else:
                    found.setdefault(path, set()).add((rel, line))
        dropped = False
        for path, places in sorted(found.items()):
            # `docs/`, which things only move within, is read just as well afterwards.
            if path not in repo.files and not any(path == c or path.startswith(c + "/") for c in tree.candidates):
                continue
            members = sorted(o for o in rows if o in plan.rows and (o == path or o.startswith(path + "/")))
            if not members:
                continue
            dropped = True
            rel, line = sorted(places, key=_telling)[0]
            group = rows[members[0]][2]
            folder = group if group and path.startswith(group + "/") else path
            if path not in repo.files:
                plan.held.add(folder)
            shown = folder if path in repo.files else f"{folder}/"
            to = whole.get(folder)
            moving = len(plan.rows)
            for old in members:
                plan.drop(old, f"a program reads {shown} as data: {rel}:{line}")
            count = moving - len(plan.rows)
            plan.holds[shown] = {"files": count, "read_by": f"{rel}:{line}"}
            notes.append(f"{rel}:{line}: reads {shown} as data, so it stays, {count} files{_named(places)}; make this "
                         f"code name {to + '/' if to else 'the new path'}, then migrate it")
        if not dropped:
            break
    for (path, rel), (lines, reason) in sorted(listed.items(), key=lambda item: (item[0][0], item[0][1])):
        if not any(old == path or old.startswith(path + "/") for old in before):
            continue
        shown = path if path in repo.files else f"{path}/"
        notes.append(f"{rel}:{min(lines)}: names {shown}, which holds nothing: {reason}{_more(lines)}")
    _list_unsure(repo, code, tree, found, notes)


def _list_unsure(repo, code, tree, found, notes):
    """What live code may read but no rule can prove, so nothing is held: a person looks, and no move is silent."""
    # A folder above one that empties, read by live code: a variable or a pattern below it can pick the old name.
    for path, places in sorted(found.items()):
        leaving = sorted(c for c in tree.candidates if c.startswith(path + "/"))
        if not leaving or path in repo.files or path in tree.candidates:
            continue
        lines = {}
        for rel, line in places:
            if not layout_reads.whole(repo.text(rel), line, path):
                lines.setdefault(rel, set()).add(line)
        gone = ", ".join(f"{c}/" for c in leaving if posixpath.dirname(c) not in leaving)
        notes += [f"{rel}:{min(at)}: reads below {path}/, and files leave {gone}: check what it picks there{_more(at)}"
                  for rel, at in sorted(lines.items())]
    # A folder's bare word that no rule follows to a path.
    words = {}
    for folder in sorted(tree.candidates):
        words.setdefault(folder.rsplit("/", 1)[-1], []).append(folder)
    for rel, why in code:
        text = repo.text(rel)
        if why or not text:
            continue
        for word, folders in words.items():
            gone = [f for f in folders if not rel.startswith(f"{f}/")]
            lines = gone and layout_reads.worded(rel, text, tree, word)
            if lines:
                notes.append(f"{rel}:{lines[0]}: has the word {word} as a value, and files leave "
                             f"{', '.join(f'{f}/' for f in gone)}: check whether it reads that folder{_more(lines)}")


def _plan(repo, map_file, notes):
    table = repo.table
    mapped, keep = _read_map(map_file, repo) if map_file else ({}, set())
    plan = Plan(repo)
    taken = _plan_supporting(plan)
    taken |= _plan_units(plan, notes)
    fixed = set(table.files.values()) | set(table.generated)
    contract = table.types.get("contract")
    mixed = {old for old in (contract.old if contract else ())
             if any(f.startswith(old + "/") and not f.lower().endswith(".md") for f in repo.files)}
    for rel in repo.files:
        if rel in taken or rel in fixed or layout.skipped(table, rel):
            continue
        folder = next((old for old in mixed if rel.startswith(old + "/")), None)
        if folder:
            plan.drop(rel, f"{folder}/ holds more than Markdown: it may be code")
        elif repo.regular(rel):
            _judge(plan, rel)
    _plan_companions(plan)
    for old in [*mapped, *keep]:
        plan.rows.pop(old, None)
        plan.left.pop(old, None)
    for old, new in mapped.items():
        plan.add(old, new, "map")
    for old in keep:
        plan.left[old] = "kept by --map"
    held = _config_keep(repo)
    for old in [o for o in plan.rows if layout.kept(held, o)]:
        if old in plan.rows:
            plan.drop(old, "kept by [layout] keep")
    _plan_collisions(plan)
    _plan_gitignored(plan)
    _plan_ignored(plan, notes)
    _plan_reads(plan, notes)
    _list_left(plan, fixed)
    return plan, keep


def _list_left(plan, fixed):
    """What still sits in an old place, odd entries, and commands whose names break the rule."""
    repo, table = plan.repo, plan.repo.table
    standard, verbs = table.commands["standard"], table.commands["verbs"]
    for rel, mode in repo.files.items():
        if rel in plan.rows or rel in plan.left or rel in fixed:
            continue
        spot = layout._spot(table, rel.split("/"))
        old = bool(spot) and spot[0] == "old"
        if mode in ("120000", "160000"):
            if old or layout.problems(table, rel):
                plan.left[rel] = "a symlink or submodule is never moved"
        elif old:
            plan.left[rel] = ("in a folder the table skips" if layout.skipped(table, rel)
                              else "in an old place, but not a document that moves")
        elif mode == "100755" and posixpath.dirname(rel) == table.commands["place"]:
            stem = posixpath.basename(rel).split(".")[0]
            if stem not in standard and not any(stem.startswith(f"{v}-") for v in verbs):
                plan.left[rel] = "a command not named verb-object: rename it by hand, with its callers"


def _folder_map(repo, rows):
    """(old folder -> new folder for folders that moved whole, every folder the move empties)."""
    table = repo.table
    after = [rows[f][0] if f in rows else f for f in repo.files]
    emptied = layout_links.folders(repo.files) - layout_links.folders(after)
    mapped, ordered = {}, sorted(repo.files)
    for folder in sorted(emptied):
        if not _eligible(table, folder):
            unit_parents = {k.place.rsplit("/", 1)[0] for k in table.types.values() if k.unit and k.name}
            if posixpath.dirname(folder) not in unit_parents:
                continue
        inside = ordered[bisect_left(ordered, folder + "/"):bisect_left(ordered, folder + "0")]  # "0" follows "/"
        moved = [(f[len(folder) + 1:].split("/"), rows[f][0].split("/")) for f in inside]
        places = {k.place.split("/{")[0] for k in table.types.values() if folder in k.old}
        if not places:
            mirrored = [(rest, new) for rest, new in moved if len(new) > len(rest) and new[-len(rest):-1] == rest[:-1]]
            if len(mirrored) != len(moved):
                continue
            places = {"/".join(new[:-len(rest)]) for rest, new in moved}
        if len(places) != 1:
            continue
        place = places.pop()
        if place != folder and all(
                "/".join(new).startswith(place + "/")
                and (len(rest) == 1 or "/".join(new[:-1]) == "/".join([place, *rest[:-1]])) for rest, new in moved):
            mapped[folder] = place
    return mapped, emptied  # every emptied folder: a mention of one is listed


# --- texts ----------------------------------------------------------------

def _treatment(table, rel, keep) -> str:
    """"edit", "links" (captured output) or "none"."""
    parts = rel.split("/")
    dirs = parts[:-1]
    if (rel in keep or parts[-1] == ".gitignore" or rel in table.generated or FOREIGN.intersection(dirs) or any(d.startswith("vendor-") for d in dirs)
            or parts[-1] == layout.TABLE.name):
        return "none"
    if CAPTURE_DIRS.intersection(dirs) or any(d.endswith("-evidence") for d in dirs) or rel.endswith(CAPTURE_EXTS):
        return "links"
    return "edit"


def _counts(files, text_of) -> dict:
    out = {"tracked files": len(files), "open checkboxes": 0, "done checkboxes": 0}
    for rel in files:
        if rel.lower().endswith(".md"):
            for line in (text_of(rel) or "").split("\n"):
                match = CHECKBOX.match(line)
                if match:
                    out["open checkboxes" if match[1] == " " else "done checkboxes"] += 1
    return out


def _grouped(rel, hand) -> list:
    """One line for each file and reason: the first line number, then how many more."""
    lines = {}
    for line, why in sorted(set(hand)):
        lines.setdefault(why, []).append(line)
    return [f"{rel}:{at[0]}: {why}" + (f" (and {len(at) - 1} more lines)" if len(at) > 1 else "")
            for why, at in sorted(lines.items(), key=lambda item: item[1][0])]


class Result:
    def __init__(self, repo, plan, keep, notes):
        table = repo.table
        self.repo = repo
        self.held, self.holds = plan.held, plan.holds
        self.moves = {old: row[0] for old, row in plan.rows.items()}
        self.kinds = {old: row[1] for old, row in plan.rows.items()}
        self.left = plan.left
        dirs, emptied = _folder_map(repo, plan.rows)
        move = layout_links.Move(repo.root, repo.files, self.moves, dirs)
        places = {old for kind in table.types.values() for old in kind.old}
        mentions = layout_links.Mentions(move, emptied, {f for f in dirs if f not in places and "/" in f})
        self.back = {new: old for old, new in self.moves.items()}
        self.new_files = [self.moves.get(f, f) for f in repo.files]
        self.texts, self.edits, self.hand, locked = {}, {}, list(notes), set()

        names = Counter(posixpath.basename(f) for f in repo.files)
        renamed = {posixpath.basename(o) for o, n in self.moves.items()
                   if posixpath.basename(o) != posixpath.basename(n) and names[posixpath.basename(o)] == 1
                   and "-" in posixpath.basename(o)}
        final = set(self.new_files)
        for rel in repo.files:
            text = repo.text(rel)
            if text is None:
                continue
            new_rel = self.moves.get(rel, rel)
            how = _treatment(table, rel, keep)
            out, count, hand = layout_links.rewrite(mentions, text, rel, new_rel, links_only=how == "links")
            if how == "none":
                locked.add(new_rel)
                frozen = FOREIGN.intersection(rel.split("/")[:-1])
                foreign = frozen - {"archive", "build", "dist"} or rel.split("/")[-1] == layout.TABLE.name
                if count and not foreign:
                    reason = ("kept" if rel in keep else "generated" if rel in table.generated
                              else "a frozen folder" if frozen else "no .gitignore is rewritten")
                    hand += [(1, f"left unedited ({reason}): {count} references")]
                if foreign or rel in table.generated:
                    hand = []
                out, count = text, 0
            if count:
                self.edits[new_rel], self.texts[new_rel] = count, out
            self.hand += _grouped(new_rel, hand)
            if rel.count("/") != new_rel.count("/") and (rel.endswith(SCRIPTS) or "." not in posixpath.basename(rel)):
                counted = COUNTS.search(text)
                if counted:
                    self.hand.append(f"{new_rel}:{layout_links.line_of(text, counted.start())}: finds folders by "
                                     "counting from its own place, and it moved to another depth")
            if how == "edit" and renamed and any(name in out for name in renamed):
                base, old_names = posixpath.dirname(new_rel), []
                for number, line in enumerate(out.split("\n"), 1):
                    for token in layout_links.TOKEN.findall(line):
                        token = token.rstrip(".")
                        if (posixpath.basename(token) in renamed and token not in final
                                and layout_links.join(base, token) not in final):
                            old_names.append((number, f"an old file name: {token}"))
                self.hand += _grouped(new_rel, old_names)

        gone = set(self.moves) | emptied
        self.broken_before = layout_links.broken(repo.root, list(repo.files), repo.text, set())
        self.gone, self.locked, self.emptied = gone, locked, emptied
        self.broken, hand = self.new_broken(self.text_after)
        self.hand += hand
        self.before = _counts(repo.files, repo.text)
        self.after = _counts(self.new_files, self.text_after)
        self.keep_list = _keep_list(self)

    def text_after(self, rel):
        return self.texts[rel] if rel in self.texts else self.repo.text(self.back.get(rel, rel))

    def new_broken(self, text_of):
        """(links this move breaks in files it may edit, the ones a person has to look at)."""
        found = layout_links.broken(self.repo.root, self.new_files, text_of, self.gone)
        broken, hand = [], []
        for (rel, line), what in sorted(found.items()):
            if len(what) <= len(self.broken_before.get((self.back.get(rel, rel), line), [])):
                continue
            for raw in what:
                parts = layout_links.split_target(raw)
                seen = layout_links.resolve(self.back.get(rel, rel), parts[1])
                if rel in self.locked:
                    hand.append(f"{rel}:{line}: a link that now points nowhere, in a file left unedited: {raw}")
                elif seen in self.emptied:
                    hand.append(f"{rel}:{line}: a link to a folder that was emptied: {raw}")
                else:
                    broken.append(f"{rel}:{line}: {raw}")
        return broken, hand


# --- what stays -----------------------------------------------------------

def _protected(table) -> set:
    """Folders that new files land in, rightly or wrongly (current and old places): a keep entry for one would hide
    every later file from the check."""
    fixed = [k.place.split("/{")[0] for k in table.types.values()] + [table.commands["place"]]
    fixed += [posixpath.dirname(path) for path in table.files.values()]
    fixed += [old for k in table.types.values() for old in k.old]
    return {"/".join(place.split("/")[:i]) for place in fixed for i in range(1, len(place.split("/")) + 1)}


def _current(table, folder) -> bool:
    """A current place, a folder above one or below one: not an old place."""
    places = [k.place.split("/{")[0] for k in table.types.values()]
    return not _eligible(table, folder) and any(
        f"{folder}/".startswith(f"{place}/") or f"{place}/".startswith(f"{folder}/") for place in places)


def _keep_list(result) -> list:
    """The keep list after this run: what was there, and what stays where it is now."""
    repo, table = result.repo, result.repo.table
    have = _config_keep(repo)
    config = table.files["config"]
    files = [f for f in result.new_files if f != config]
    left = {path for path in result.left if path != config}
    left |= {f for f in files if f.lower().endswith(".md")
             and layout.problems(table, f, result.text_after(f))}  # e.g. moved with its folder, name still wrong
    # A held folder of an old place is one entry: the program needs new files there. In a current place the files are
    # listed, so that the check still judges what is added later.
    current = {f"{folder}/" for folder in result.held if _current(table, folder)}
    held = {f"{folder}/" for folder in result.held} - current
    left = held | {path for path in left if not layout.kept(held, path)}
    new = {path for path in left if not layout.kept(have, path)}
    if not new:
        return have
    protected, inside = _protected(table), {}
    for path in files:
        parts = path.split("/")
        for i in range(1, len(parts)):
            inside.setdefault("/".join(parts[:i]), []).append(path)
    whole = []
    for folder in sorted(inside):  # a folder sorts before what is in it
        members = inside[folder]
        if (folder not in protected and len(members) > 1 and not layout.kept(whole, folder + "/")
                and not layout.kept(current, folder + "/") and all(m in left for m in members)):
            whole.append(folder + "/")
    return sorted({*have, *whole, *(p for p in new if not layout.kept(whole, p))})


def _keep_text(keep, newline) -> str:
    rows = "".join(f"  {json.dumps(entry, ensure_ascii=False)},{newline}" for entry in keep)
    return f"keep = [{newline}{rows}]"


def _replace_keep(body, keep, newline) -> str:
    """`body`, the lines of [layout], with its keep array replaced or added."""
    found = re.search(r"^[ \t]*keep[ \t]*=[ \t]*(?=\[)", body, re.M)
    if not found:
        return f"{newline}{_keep_text(keep, newline)}{body}"
    for close in re.finditer(r"\]", body[found.end():]):
        end = found.end() + close.end()
        try:
            tomllib.loads(f"keep = {body[found.end():end]}")
        except tomllib.TOMLDecodeError:
            continue
        return body[:found.start()] + _keep_text(keep, newline) + body[end:]
    return body


# --- applying -------------------------------------------------------------

def _config(result):
    """(path, new bytes or None when nothing changes, old bytes or None)."""
    repo = result.repo
    rel = repo.table.files["config"]
    path = repo.root / rel
    parts = rel.split("/")
    if any((repo.root / "/".join(parts[:i])).is_symlink() for i in range(1, len(parts) + 1)):
        raise Usage(f"{rel} goes through a symlink")
    old = path.read_bytes() if path.is_file() else None
    keep = result.keep_list
    try:
        # A rewritten path in the config is kept: the edit starts from the rewritten text.
        text = result.texts[rel] if rel in result.texts else (old or b"").decode("utf-8")
        have = tomllib.loads(text).get("layout", {})
        if have.get("migrated") is True and have.get("keep", []) == keep:
            return rel, None, old
        newline = "\r\n" if "\r\n" in text else "\n"
        section = re.search(r"^[ \t]*\[layout\][ \t]*(?:#[^\n]*)?$", text, re.M)
        if not section:
            gap = "" if not text else newline if text.endswith("\n") else newline * 2
            listed = f"{_keep_text(keep, newline)}{newline}" if keep else ""
            new = f"{text}{gap}[layout]{newline}migrated = true{newline}{listed}"
        else:
            rest = text[section.end():]
            stop = re.search(r"^[ \t]*\[[\w\"'.-]+\]", rest, re.M)
            body, tail = (rest[:stop.start()], rest[stop.start():]) if stop else (rest, "")
            if have.get("keep", []) != keep:
                body = _replace_keep(body, keep, newline)
            body, count = re.subn(r"^([ \t]*migrated[ \t]*=[ \t]*)\w+", r"\g<1>true", body, flags=re.M)
            if not count:
                body = f"{newline}migrated = true{body}"
            new = text[:section.end()] + body + tail
        got = tomllib.loads(new).get("layout", {})
        if got.get("migrated") is not True or got.get("keep", []) != keep:
            raise Usage(f"{rel}: set migrated and keep under [layout] by hand")
    except (UnicodeDecodeError, UnicodeEncodeError, tomllib.TOMLDecodeError, AttributeError) as error:
        raise Usage(f"{rel}: cannot be edited: {error}") from error
    return rel, new.encode("utf-8"), old


def _guard(repo, cfg):
    root, config = repo.root, repo.table.files["config"]
    path = root / config
    if not path.is_file() and (root / LEGACY_CONFIG_NAME).is_file():
        raise Usage(f"{LEGACY_CONFIG_NAME} holds this project's settings: move it to {config} first")
    if _git(root, "rev-parse", "--is-shallow-repository")[1].strip() == "true":
        raise Usage("a shallow clone gives files the wrong date: fetch the whole history first")
    if _git(root, "status", "--porcelain", "--untracked-files=normal")[1].strip():
        raise Usage("the tree is not clean: commit or remove the changes first")
    branch = _git(root, "symbolic-ref", "-q", "--short", "HEAD", check=False)[1].strip()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        own = data.get("project", {}).get("integration_branch")
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, AttributeError) as error:
        raise Git(f"{path}: {error}") from error
    given = ((cfg or {}).get("project") or {}).get("integration_branch")
    configured = own or (given if given != "main" else None)  # "main" is also the default
    remote = _git(root, "symbolic-ref", "-q", "refs/remotes/origin/HEAD", check=False)[1].strip()
    shared = {configured or "main", given, remote.removeprefix("refs/remotes/origin/")}
    if not configured:
        shared.update(SHARED)
    if not branch or branch in shared:
        hint = "" if configured else "; set [project] integration_branch if the shared branch is another one"
        raise Usage(f"--apply needs a branch of its own, not {branch or 'a detached HEAD'}{hint}")


@contextlib.contextmanager
def _alone(root):
    """Refuses a second migration of the same tree; the lock goes with the process."""
    folder = Path(_git(root, "rev-parse", "--absolute-git-dir")[1].rstrip("\n"))
    with open(folder / RUN_LOCK, "ab") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise Usage("another layout migrate is running in this tree") from error
        yield


def _hidden(result):
    """git does not show what happens to a skip-worktree or assume-unchanged file, so neither can a restore."""
    repo = result.repo
    touched = {*result.moves, *(result.back.get(f, f) for f in result.texts), repo.table.files["config"]}
    rows = _git(repo.root, "ls-files", "-v", "-z")[1].split("\0")
    hidden = sorted(row[2:] for row in rows if row and (row[0] == "S" or row[0].islower()) and row[2:] in touched)
    if hidden:
        raise Usage("marked skip-worktree or assume-unchanged, and would be edited; clear the mark first: "
                    + ", ".join(hidden))


def _batches(moves):
    """([(source, target)], the argument of one `git mv`): files that keep their name go a folder at a time."""
    together, alone = {}, []
    for old, new in moves.items():
        if old.lower() == new.lower():  # a case-insensitive disk needs two steps
            alone += [(old, old + TEMPORARY), (old + TEMPORARY, new)]
        elif posixpath.basename(old) == posixpath.basename(new) and "/" in new:
            together.setdefault(posixpath.dirname(new), []).append((old, new))
        else:
            alone.append((old, new))
    for folder, steps in together.items():
        for at in range(0, len(steps), 100):
            yield steps[at:at + 100], folder + "/"
    for step in alone:
        yield [step], step[1]


def _commit(root, message):
    """An ordinary commit: the repository's own hooks run, and may refuse it."""
    try:
        out = _run(["git", "commit", "-q", "-m", message], root, _environment())
    except (OSError, subprocess.SubprocessError) as error:
        raise Check(f"git commit: {error}") from error
    if out.returncode:
        raise Check(f"git commit refused: {(out.stderr or out.stdout).decode('utf-8', 'replace').strip()}")
    return _git(root, "rev-parse", "HEAD")[1].strip()


def _staged(root) -> bool:
    return _git(root, "diff", "--cached", "--quiet", check=False)[0] != 0


def _bytes(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


@contextlib.contextmanager
def _signals(handler, *names):
    """`handler` for the signals `names`, on the main thread; the old ones come back."""
    previous = {}
    if threading.current_thread() is threading.main_thread():
        for name in names:
            number = getattr(signal, name, None)
            if number is not None:
                previous[number] = signal.signal(number, handler)
    try:
        yield
    finally:
        for number, old in previous.items():
            signal.signal(number, old)


class _Run:
    """What this run changed, and what every file held before it: enough to put it all back."""

    def __init__(self, result):
        self.result, self.root = result, result.repo.root
        self.config, self.config_new, self.config_old = _config(result)
        self.head = _git(self.root, "rev-parse", "HEAD")[1].strip()
        self.branch = _git(self.root, "symbolic-ref", "-q", "--short", "HEAD", check=False)[1].strip()
        self.moved, self.made, self.config_written = [], [], False
        self.after = {f: text.encode("utf-8", "surrogateescape") for f, text in result.texts.items()}
        self.before = {}  # old path -> the bytes the plan was made from
        for rel in {*result.moves, *(result.back.get(f, f) for f in result.texts)}:
            text = result.repo.text(rel)
            self.before[rel] = _bytes(self.root / rel) if text is None else text.encode("utf-8", "surrogateescape")

    def unchanged(self, rel, expected):
        """Stop before touching a file another session saved since it was read."""
        if _bytes(self.root / rel) != expected:
            raise Check(f"{self.result.back.get(rel, rel)}: changed by another session during the run")

    def ours(self, old, data) -> bool:
        return data in (self.before.get(old), self.after.get(self.result.moves.get(old, old)))


def _apply(result, commit):
    """(what happened to the config, the commits made)."""
    repo = result.repo
    root = repo.root
    run = _Run(result)
    config, config_new, commits, add = run.config, run.config_new, [], []

    def parents(rel):
        folder = (root / rel).parent
        missing = []
        while not folder.exists():
            missing.append(folder)
            folder = folder.parent
        for new in reversed(missing):
            new.mkdir()
            run.made.append(new)

    def stop(*_):  # a killed run, or a closed terminal, restores the tree too
        raise KeyboardInterrupt

    with _signals(stop, "SIGTERM", "SIGHUP"):
        try:
            for steps, target in _batches(result.moves):
                for _, new in steps:
                    parents(new)
                run.moved.extend(steps)  # recorded first: an interrupted git may have moved them
                _git(root, "mv", "--", *(source for source, _ in steps), target)
            if commit and result.moves:
                commits.append(_commit(root, "docs: move documents to the project standard layout"))
            for rel, text in run.after.items():
                if config_new is None or rel != config:
                    run.unchanged(rel, run.before[result.back.get(rel, rel)])
                    _write(root / rel, text)
                    add.append(rel)
            if config_new is not None:
                parents(config)
                run.unchanged(config, run.config_old)
                run.config_written = True
                _write(root / config, config_new)
                if config in repo.files or not _git(root, "ls-files", "-o", "-i", "--exclude-standard", "--", config)[1]:
                    add.append(config)
            for rel in add:
                run.unchanged(rel, config_new if rel == config and config_new is not None else run.after[rel])
            _git_paths(root, ("add",), add)
            if commit and _staged(root):
                commits.append(_commit(root, "docs: update links, mentions and the layout record after the move"))
            for old in result.moves:
                folder = (root / old).parent
                while folder != root and folder.is_dir() and not any(folder.iterdir()):
                    folder.rmdir()
                    folder = folder.parent
            _verify(result, config, run.head)
            if not commit:
                _name_lost_history(result)
        except BaseException as error:
            with _signals(signal.SIG_IGN, "SIGTERM", "SIGHUP", "SIGINT"):
                differs, foreign, advice = _restore(run)
            if differs or foreign or not isinstance(error, KeyboardInterrupt):
                raise Failed(error, differs, foreign, advice) from error
            raise
    return "not tracked (ignored by git)" if config_new is not None and config not in add else "set", commits


def _name_lost_history(result):
    """git follows a move only when at least half of the file is unchanged."""
    root = result.repo.root
    rows = _git(root, "diff", "--cached", "-M", "--name-status", "-z")[1].split("\0")
    renamed = {rows[i + 2] for i, row in enumerate(rows) if row.startswith("R")}
    for old, new in sorted(result.moves.items()):
        if new not in renamed and old.lower() != new.lower():
            result.hand.append(f"{new}:1: more than half of it was rewritten, so git will not follow it past {old}; "
                               "--commit keeps its history")


def _verify(result, config, before_head):
    repo = result.repo
    now = Repo(repo.root, repo.table)
    untracked = _git(repo.root, "ls-files", "-z", "-o", "--exclude-standard")[1].split("\0")
    exposed = [f for f in untracked if f and f != config]
    if exposed:
        raise Check("ignored files would no longer be ignored:\n  " + "\n  ".join(exposed[:20]))
    if sorted(f for f in now.files if f != config) != sorted(f for f in result.new_files if f != config):
        raise Check("the tracked files are not the planned ones")
    index = {path: blob for meta, _, path in (row.partition("\t") for row in
             _git(repo.root, "ls-files", "-s", "-z")[1].split("\0")) if path for blob in [meta.split()[1]]}
    head = {path: meta.split()[2] for meta, _, path in (row.partition("\t") for row in
            _git(repo.root, "ls-tree", "-r", "-z", before_head)[1].split("\0")) if path}
    for old, new in result.moves.items():
        expected = result.texts.get(new)
        if expected is not None:
            expected = expected.encode("utf-8", "surrogateescape")
            if (repo.root / new).read_bytes() != expected:
                raise Check(f"{new}: not the planned content")
        elif index[new] != head[old]:
            raise Check(f"{new}: its content changed")
    broken, _ = result.new_broken(now.text)
    if broken:
        raise Check("links broken by the move:\n  " + "\n  ".join(broken))
    after = _counts(result.new_files, now.text)
    if after != result.before:
        raise Check(f"counts changed: {result.before} -> {after}")


def _restore(run):
    """Back to `head`, which the clean tree was. Every step runs even when one fails; only files this run made are
    removed, and a file another session changed is left as it is.

    Returns (what still differs, the other session's files, the command that finishes the job)."""
    result, root, head = run.result, run.root, run.head
    repo, config = result.repo, run.config
    errors, foreign = [], set()
    deadline = time.monotonic() + LOCK_WAIT_S
    try:
        lock = root / _git(root, "rev-parse", "--git-path", "index.lock")[1].rstrip("\n")
    except Git as error:
        lock, errors = root / ".git/index.lock", [str(error)]

    def step(action, *args):
        while lock.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        try:
            return action(*args)
        except (Git, OSError) as error:
            errors.append(str(error))

    def undo_commits():
        now = _git(root, "rev-parse", "HEAD")[1].strip()
        if now != head and _git(root, "merge-base", "--is-ancestor", head, now, check=False)[0] == 0:
            _git(root, "reset", "-q", "--soft", head)  # the branch only; the paths are put back below

    def take_back(old, new):
        for rel in (new, old + TEMPORARY):
            data = _bytes(root / rel)
            if data is None or rel == old:
                continue
            if run.ours(old, data):
                (root / rel).unlink()
            elif not os.path.lexists(root / old):
                (root / old).parent.mkdir(parents=True, exist_ok=True)
                os.replace(root / rel, root / old)
            else:
                foreign.add(rel)

    step(undo_commits)
    for rel in (*run.after, config):
        step((root / rel).with_name(WRITING).unlink, True)  # a write that was cut off
    started = {source for source, _ in run.moved}
    for old, new in result.moves.items():
        if old in started:
            step(take_back, old, new)
    for old in run.before:
        data = step(_bytes, root / old)
        if (data is None and old not in started) or (data is not None and not run.ours(old, data)):
            foreign.add(old)
    created = [target for _, target in run.moved]
    step(_git_paths, root, ("rm", "-q", "-f", "--cached", "--ignore-unmatch"), created)
    originals = [f for f in repo.files if f in run.before or f == config]
    if config in originals and run.config_written and _bytes(root / config) not in (run.config_new, run.config_old):
        foreign.add(config)
    for at in range(0, len(originals), 50):
        batch = originals[at:at + 50]
        step(_git_paths, root, ("reset", "-q", head), batch)
        step(_git_paths, root, ("checkout", "-q", head), [f for f in batch if f not in foreign])
    if run.config_written and config not in repo.files:
        step(_git, root, "rm", "-q", "-f", "--cached", "--ignore-unmatch", "--", config)
        if _bytes(root / config) not in (run.config_new, run.config_old, None):
            foreign.add(config)
        elif run.config_old is None:
            step(lambda: (root / config).unlink(missing_ok=True))
        else:
            step(_replace, root / config, run.config_old)
    for folder in reversed(run.made):
        step(lambda: folder.rmdir() if folder.is_dir() and not any(folder.iterdir()) else None)
    return (_differs(run, step, foreign, errors), sorted(foreign),
            (f"once no git runs, remove {lock}; then " if lock.exists() else "")
            + f"git -C {shlex.quote(str(root))} reset --hard {head}")


def _differs(run, step, foreign, errors) -> list:
    """The tree against the start: HEAD, the branch and `git status`. Empty means it is as it was."""
    root, found = run.root, []
    head = step(_git, root, "rev-parse", "HEAD")
    branch = step(_git, root, "symbolic-ref", "-q", "--short", "HEAD")
    status = step(_git, root, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all")
    if head is None or status is None:
        return [*errors, "git cannot say what the tree holds"]
    if head[1].strip() != run.head:
        found.append(f"HEAD is {head[1].strip()}, not {run.head}")
    if run.branch and (branch is None or branch[1].strip() != run.branch):
        found.append(f"the branch is no longer {run.branch}")
    found += [row for row in status[1].split("\0") if row and row[3:] not in foreign]
    if run.config not in foreign and _bytes(root / run.config) != run.config_old:
        found.append(f"{run.config} is not what it was")
    return [*found, *errors] if found else []


# --- output ---------------------------------------------------------------

def _data(result, applied, config, commits):
    return {
        "keep": result.keep_list,
        "commits": commits,
        "applied": applied,
        "moves": [[old, new, result.kinds[old]] for old, new in sorted(result.moves.items())],
        "edits": dict(sorted(result.edits.items())),
        "unplaced": sorted([path, why] for path, why in result.left.items()),
        "check_by_hand": result.hand,
        "held": [{"folder": folder, **row} for folder, row in sorted(result.holds.items())],
        "broken": result.broken,
        "counts": {"before": result.before, "after": result.after},
        "config": config,
    }


def _show(data):
    lines = ["moved:" if data["applied"] else "would move (dry run):"]
    lines += [f"  {old} -> {new}  [{kind}]" for old, new, kind in data["moves"]]
    lines.append(f"links and mentions rewritten: {sum(data['edits'].values())} in {len(data['edits'])} files")
    lines += [f"  {path}: {count}" for path, count in data["edits"].items()]
    lines.append(f"could not place: {len(data['unplaced'])}")
    lines += [f"  {row['folder']}: holds back {row['files']} files, read as data by {row['read_by']}"
              for row in data["held"]]
    lines += [f"  {path}: {why}" for path, why in data["unplaced"] if "a program reads " not in why]
    lines.append(f"kept in place ([layout] keep): {len(data['keep'])} entries")
    lines.append(f"check by hand: {len(data['check_by_hand'])}")
    lines += [f"  {line}" for line in data["check_by_hand"]]
    lines.append(f"links this would break: {len(data['broken'])}")
    lines += [f"  {line}" for line in data["broken"]]
    for key, value in data["counts"]["before"].items():
        lines.append(f"{key}: {value} -> {data['counts']['after'][key]}")
    if data["applied"]:
        lines.append(f"config migrated = true: {data['config']}")
        lines.append(f"committed: {', '.join(data['commits'])} (the moves, then the rewrites)" if data["commits"] else
                     "Nothing is committed. History follows each moved file once this is committed.")
    print("\n".join(lines))


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Usage(message)


def _say(line):
    with contextlib.suppress(OSError):  # the terminal may be gone
        print(f"orchkit layout migrate: {line}", file=sys.stderr, flush=True)


def _report(failed) -> int:
    error = str(failed.error) or type(failed.error).__name__
    left = f"changed by another session during the run and left as they are: {', '.join(failed.foreign)}"
    if failed.differs:
        _say(f"BROKEN: failed and NOT restored: {error}\n  still different:\n    " + "\n    ".join(failed.differs[:20])
             + (f"\n  {left}; copy them before the next command, which discards them" if failed.foreign else "")
             + f"\n  to put the tree back: {failed.advice}")
        return BROKEN
    if failed.foreign:
        _say(f"failed: {error}\n  the move was undone; {left}")
    else:
        _say(f"failed, the tree is as it was: {error}")
    return REPORT


def main(argv: list, ctx: dict) -> int:
    parser = _Parser(prog="orchkit layout migrate", add_help=False, allow_abbrev=False)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--commit", action="store_true")
    parser.add_argument("--map")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--root")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    try:
        args = parser.parse_args(argv)
        if args.commit and not args.apply:
            raise Usage("--commit goes with --apply")
        start = Path(args.root or ctx.get("worktree_root") or Path.cwd()).resolve()
        root = Path(_git(start, "rev-parse", "--show-toplevel")[1].rstrip("\n")).resolve()
        if root != start and args.root:
            raise Git(f"not the top of a git repository: {start}")
        with _alone(root) if args.apply else contextlib.nullcontext():
            repo = Repo(root, layout.load())
            if args.apply:
                _guard(repo, None if args.root else ctx.get("cfg"))
            notes = []
            plan, keep = _plan(repo, args.map, notes)
            result = Result(repo, plan, keep, notes)
            config, commits = None, []
            if args.apply:
                if result.broken:
                    raise Check("the move would break links:\n  " + "\n  ".join(result.broken))
                _hidden(result)
                config, commits = _apply(result, args.commit)
    except Usage as error:
        _say(error)
        return USAGE
    except (Git, layout.LayoutError) as error:
        _say(f"BROKEN: {error}")
        return BROKEN
    except Failed as failed:
        return _report(failed)
    except (Check, OSError) as error:
        _say(f"failed, nothing was changed: {error}")
        return REPORT
    # The work is done: a reader that stops early, as `head` does, is not a failure.
    try:
        data = _data(result, args.apply, config, commits)
        print(json.dumps(data, indent=1)) if args.json else _show(data)
        if sys.stdout is not None:  # closed with `>&-`
            sys.stdout.flush()
    except OSError:
        with contextlib.suppress(OSError, ValueError):
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return OK


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], {}))
