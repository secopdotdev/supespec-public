"""Links and path mentions that follow a move. Pure: it works on texts and on sets of repo-relative paths.

Markdown links are resolved and re-relativised. A mention is an exact old path, bounded on both sides; anything that
cannot be rewritten safely is handed back with the reason. Started from Super-doctrine's `part_c/move_docs.py`.
"""

import functools
import os
import posixpath
import re
from bisect import bisect_left, insort
from urllib.parse import quote, unquote

LINKS = (
    re.compile(r"\]\(\s*<([^<>\n]+)>"),
    re.compile(r"\]\(\s*([^\s()<>]+(?:\([^\s()]*\)[^\s()<>]*)*)"),
    re.compile(r"^ {0,3}\[[^\]\n^]+\]:[ \t]+<?([^\s<>]+)", re.M),
    re.compile(r"\b(?:href|src)=[\"']([^\"'\n]+)[\"']"),
)
LINKED = (".md", ".markdown", ".mdx", ".html")
SCHEME = re.compile(r"^(?:[a-zA-Z][\w+.-]*:|//)")
TOKEN = re.compile(r"[\w.~/@+-]+")
JOINERS = "[\\w.~@/\\\\-]"
PATHLIKE = re.compile(r"[\w.~@/\\{}$-]*$")
GOES_ON = re.compile(r"[\w*?\[{<$-]|\.[\w./*]")


def folders(files) -> set:
    return {"/".join(f.split("/")[:i]) for f in files for i in range(1, f.count("/") + 1)}


def line_of(text, at) -> int:
    return text.count("\n", 0, at) + 1


def _overlaps(spans, start, end) -> bool:
    """`spans` are sorted and apart, each (start, end, ...)."""
    at = bisect_left(spans, (end,))
    return at > 0 and spans[at - 1][1] > start


@functools.lru_cache(maxsize=None)
def _links(text) -> tuple:
    found = []
    for pattern in LINKS:
        for match in pattern.finditer(text):
            start, end = match.span(1)
            if not _overlaps(found, start, end):
                insort(found, (start, end, match[1]))
    return tuple(found)


def find_links(rel, text) -> tuple:
    """(start, end, raw target) of every link, each place once, in order."""
    return _links(text) if rel.lower().endswith(LINKED) else ()


def split_target(raw):
    """(path as written, decoded path, tail) of a link target; None for a URL or a bare anchor."""
    if SCHEME.match(raw) or raw.startswith("#"):
        return None
    path, tail = re.match(r"([^#?]*)(.*)", raw, re.S).groups()
    plain = unquote(path)
    line = re.search(r":\d+(?:-\d+)?$", plain)
    if line:
        plain, path, tail = plain[:line.start()], path[:-len(line[0])], line[0] + tail
    return (path, plain, tail) if plain else None


def join(base, path):
    out = posixpath.normpath(posixpath.join(base, path))
    return None if out == ".." or out.startswith(("../", "/")) else out


def resolve(rel, plain):
    """The repo-relative path a link in `rel` points at, or None when it leaves the repo."""
    return join("", plain.lstrip("/")) if plain.startswith("/") else join(posixpath.dirname(rel), plain)


def _relative(path, base, like):
    out = posixpath.relpath(path, base or ".")
    if like.startswith("./") and not out.startswith("."):
        out = "./" + out
    if like.endswith("/") and not out.endswith("/"):
        out += "/"
    return out


class Move:
    """What moves: `files` old -> new, `dirs` old folder -> new folder. `tracked` is the tree before."""

    def __init__(self, root, tracked, files, dirs):
        self.root, self.files, self.dirs = root, files, dirs
        self.tracked = set(tracked)
        self.folders = folders(tracked)

    def link(self, raw, old_rel, new_rel):
        """The new text of a link target, or None to leave it."""
        parts = split_target(raw)
        if not parts:
            return None
        path, plain, tail = parts
        old_dir, new_dir = posixpath.dirname(old_rel), posixpath.dirname(new_rel)
        if plain.startswith("/"):
            seen = plain.strip("/")
            if "/" not in seen and seen in self.dirs and old_rel.lower().endswith(".html"):
                return None  # in a page this can be an address of the app, not a folder: listed, not rewritten
            new = self.files.get(seen) or self.dirs.get(seen)
            out = "/" + new + ("/" if plain.endswith("/") else "") if new else None
        else:
            seen = join(old_dir, plain)
            if seen in self.files:
                out = _relative(self.files[seen], new_dir, plain)
            elif seen in self.dirs:
                out = _relative(self.dirs[seen], new_dir, plain)
            elif seen is not None and (seen in self.tracked or seen in self.folders
                                       or os.path.lexists(self.root / seen)):
                out = _relative(seen, new_dir, plain) if old_dir != new_dir else None
            else:
                out = self.files.get(plain)  # written repo-relative
        if out is None or out == plain:
            return None
        if "%" in path or (" " in out and " " not in path):
            out = quote(out, safe="/.-_~@+()")
        return out + tail


def _trie_pattern(words) -> str:
    trie = {}
    for word in words:
        node = trie
        for char in word:
            node = node.setdefault(char, {})
        node[""] = {}

    def build(node):
        if set(node) == {""}:
            return ""
        options, end = [], "" in node
        for char, child in sorted(node.items()):
            if char:
                options.append(re.escape(char) + build(child))
        body = options[0] if len(options) == 1 and not end else f"(?:{'|'.join(options)})"
        return body + ("?" if end else "")  # greedy: the longest path wins

    return build(trie)


class Mentions:
    """Old paths in any text. `keys`: old path -> (new path or None, is a folder)."""

    def __init__(self, move, emptied, whole=frozenset()):
        self.move, self.whole = move, whole  # whole: folders below an old place, safe to rewrite before any name
        names = [posixpath.basename(f) for f in move.tracked]
        # A file at the root is mentioned by its bare name: only a distinctive one that no other file has is rewritten.
        self.generic = {f for f in move.files if "/" not in f and (names.count(f) > 1 or not re.search(r"[\d_-]", f))}
        self.keys = {}
        for folder in emptied:
            self.keys[folder] = (move.dirs.get(folder), True)
        for folder, new in move.dirs.items():
            self.keys[folder] = (new, True)
        for old, new in move.files.items():
            self.keys[old] = (new, False)
        for old, (new, is_dir) in list(self.keys.items()):
            if quote(old) != old:
                self.keys[quote(old)] = (None if new is None else quote(new), is_dir)
        self.pattern = re.compile(_trie_pattern(self.keys)) if self.keys else None
        # A path joined by code: "docs" / "plans", join("docs", "plans").
        self.joined = []
        for old in sorted(set(emptied) | set(move.dirs)):
            quoted = [f"[\"']{re.escape(part)}[\"']" for part in old.split("/")]
            if len(quoted) > 1:
                pattern = r"\s*[/,+]\s*".join(quoted)
            else:
                pattern = rf"(?:[/]\s*{quoted[0]}|{quoted[0]}\s*/\s*[\"'\w])"
            self.joined.append((old, old.split("/")[-1], re.compile(pattern)))

    def _left(self, text, start, key, new):
        """None: the start is free; "": part of another path, not ours; else why a person has to look."""
        if start == 0:
            return None
        before = text[start - 1]
        if before == ":" and start > 1 and re.match(r"[\w~^]", text[start - 2]):
            return "a path at a revision or in another repo"
        if not re.match(JOINERS, before):
            return None
        if before != "/":
            return ""
        run = PATHLIKE.search(text, max(0, start - 200), start)[0]
        if run == "./" or (run == "/" and (start == 1 or text[start - 2] in " \t\n\"'(`")):
            return None
        if new and (run + key).endswith(new):
            return ""  # already the new path
        if "/" in key and run.startswith(("..", "/", "~", "$", "{", "}", "./..")):
            return "part of a longer path"
        return ""

    def scan(self, text, rel, claimed=()):
        """(edits [(start, end, new)], hand [(line, why)]) for the file whose path was `rel`."""
        edits, hand = [], []
        if not self.pattern:
            return edits, hand
        base, at = posixpath.dirname(rel), 0
        while match := self.pattern.search(text, at):
            start, end, key = match.start(), match.end(), match[0]
            at = start + 1
            if key not in self.keys or _overlaps(claimed, start, end):
                continue
            new, is_dir = self.keys[key]
            after = text[end:end + 3]
            if re.match(r"[\w-]|\.\w", after) or (not is_dir and after.startswith("/")):
                continue
            if is_dir and "/" not in key and not after.startswith("/"):
                continue  # a bare word
            why = self._left(text, start, key, new)
            if why == "":
                continue
            at = end
            local = f"{base}/{key}" if base else None
            if why is None and local and (local in self.move.tracked or local in self.move.folders):
                why = "may mean the folder or file beside this one"
            if why is None and is_dir and "/" not in key and not rel.lower().endswith(LINKED[:3]):
                why = "a one-word folder name outside Markdown: change it by hand if it means the folder"
            if why is None and is_dir:
                named = key in self.whole and re.match(r"/(?:[\w-]|\.\w)", after)
                if not named and (after.startswith("*") or (after.startswith("/") and GOES_ON.match(after[1:]))):
                    why = "a glob, a pattern or a name that did not move under an old folder"
                elif new is None:
                    why = "the old folder was emptied into several places"
            if why is None and key in self.generic:
                why = "a bare file name that could mean any file"
            if why:
                hand.append((line_of(text, start), f"{why}: {key}"))
            else:
                edits.append((start, end, new))
        for old, last, pattern in () if rel.lower().endswith(LINKED) else self.joined:
            if last in text:
                for match in pattern.finditer(text):
                    hand.append((line_of(text, match.start()), f"a path joined by code: {old}"))
        return edits, hand


def rewrite(mentions, text, old_rel, new_rel, links_only=False):
    """(new text, number of references rewritten, hand [(line, why)])."""
    spans, claimed = [], []
    for start, end, raw in find_links(old_rel, text):
        if not SCHEME.match(raw):
            claimed.append((start, end))  # a web address is left to the mentions, which list it
        out = mentions.move.link(raw, old_rel, new_rel)
        if out is not None:
            spans.append((start, end, out))
    edits, hand = mentions.scan(text, old_rel, claimed)
    if links_only:
        lines = sorted([line_of(text, start) for start, _, _ in edits] + [line for line, _ in hand])
        hand = [(lines[0], f"old paths in captured output, left as written: {len(lines)}")] if lines else []
    else:
        spans += edits
    for start, end, out in sorted(spans, reverse=True):
        text = text[:start] + out + text[end:]
    return text, len(spans), hand


def broken(root, files, text_of, gone) -> dict:
    """{(file, line): [link targets that point nowhere]}. `gone` are moved files and emptied folders."""
    known = set(files) | folders(files) | {"."}

    def there(rel, plain):
        full = posixpath.normpath(plain.lstrip("/") if plain.startswith("/")
                                  else posixpath.join(posixpath.dirname(rel), plain))
        if full == ".." or full.startswith("../"):
            return os.path.exists(root / full)
        return full in known or (full not in gone and os.path.exists(root / full))

    found = {}
    for rel in files:
        text = text_of(rel)
        if text is None:
            continue
        for start, _, raw in find_links(rel, text):
            parts = split_target(raw)
            if parts and not there(rel, parts[1]):
                found.setdefault((rel, line_of(text, start)), []).append(raw)
    return found
