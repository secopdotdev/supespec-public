"""Folders that a program reads as data. Pure: one file's text against the tracked tree.

Only a real read of the repository's own folder counts: a path joined from parts, a glob, a listing, a shell command on
the path, or a config value naming it with a slash. A bare word (an argument kind, a dict key, a label) is one only
when the code then uses it as a path. An exact path that the rewrite updates is no read. When live code leaves real
doubt, it is a read: a program that silently finds nothing is the one outcome that must not happen.
`not_live` says which files never hold a folder: what they name is listed for a person instead.
"""

import functools
import io
import posixpath
import re
import tokenize
from bisect import bisect_left

from orchkit import layout_links

# Text that is not code: documents (links follow them) and captured output (listed, never a program).
DOCUMENTS = (".md", ".markdown", ".mdx", ".html", ".lock")
CAPTURED = (".txt", ".log", ".out", ".diff", ".patch", ".jsonl", ".csv", ".tsv")
PROGRAMS = ("CMakeLists.txt",)
# Languages where a bare word is an identifier, not a path; elsewhere (shell, make, Docker, YAML) it can be a folder.
QUOTING = (".py", ".spec", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs", ".rb", ".java", ".cs", ".json")
LITERAL = re.compile(r"\"([^\"\n]*)\"|'([^'\n]*)'")
CHAINED = re.compile(r"\s*[/,+]\s*[rfbu]{0,2}")
TOKEN = re.compile(r"[\w.~@$%{}<>*?\[\]-]*(?:/[\w.~@$%{}<>*?\[\]-]*)+")
VARIABLE = re.compile(r"[*?\[\]{}$<>%]")
COMMENT = re.compile(r"^[ \t]*(?:#|//|\*[ \t])[^\n]*", re.M)
OPERATOR = re.compile(r"[/+]\s*[rfbu]{0,2}$")
LISTS_BEFORE = re.compile(r"(?:listdir|scandir|walk|iterdir|chdir|readdir|readdirSync|opendir|glob|globSync|rglob|"
                          r"Get-ChildItem)\s*\(\s*[rfbu]{0,2}[\"']?$|\bfor\s+\w+\s+in\s+[\"']?$|"
                          r"\b(?:ls|find|cd|du|tree|pushd|Get-ChildItem)\s+(?:-\S+\s+)*[\"']?$|"
                          r"\bJoin-Path\s[^\n|;]*\s[\"']?$")
LISTS_AFTER = re.compile(r"/?[\"']?\s*\)*\s*(?:\.\s*(?:glob|rglob|iterdir|walk)\b|[/+](?!\s*\d))")
CONCATENATED = re.compile(r"/?[\"']?\s*\)*\s*[/+](?!\s*\d)")
COMPARED = re.compile(r"(?:==|!=|===|!==)\s*[rfbu]{0,2}$")
# `Path("plugins") / x`: the base is written out.
BASE = re.compile(r"[\"']([\w.-]+(?:/[\w.-]+)*)[\"']\s*\)\s*/\s*[rfbu]{0,2}$")
SUBSCRIPT = re.compile(r"(?:[\w\)\]]\[|\.(?:get|pop|setdefault)\(\s*)\s*[rfbu]{0,2}$")
COMMANDS = (r"(?:^|[\s;&|(`])(?:ls|find|cd|du|tree|pushd|cp|mv|rsync|tar|zip|grep|COPY|ADD|Get-ChildItem|gci|"
            r"for[ \t]+\w+[ \t]+in)[ \t][^\n#;|&]*?(?<![\w./-]){name}(?![\w./-])")
COMMAND_WORDS = {"ls", "find", "cp", "mv", "rsync", "tar", "du", "tree", "grep", "rg", "git", "cat"}
VALUE = r"(?:[:=]|^[ \t]*-)[ \t]*[\"']?{name}[\"']?[ \t]*$"
RUNNERS = {"python", "python3", "bash", "sh", "node", "make", "pytest", "pwsh", "source"}
# A name that says it holds a place on disk, and a callee that reads one.
PATH_NAME = re.compile(r"(?:^|[_.-])(?:dirs?|folders?|paths?|roots?|globs?|src|dest|datas|place|location|workspaces?)"
                       r"(?:$|[_.-])|[a-z](?:Dirs?|Folders?|Paths?|Roots?)(?![a-z])", re.I)
PATH_CALL = re.compile(r"path|dir|glob|walk|scan|load|read|open|copy|move|mount|include|join|data", re.I)
WRAPPERS = {"set", "list", "tuple", "frozenset", "sorted", "str", "get", "getenv"}
# A variable that starts an address on a network, not a folder.
ADDRESS = re.compile(r"[$]?\{[\w.]*(?:url|uri|host|endpoint|http|graph|api)[\w.]*\}|\$\w*(?:url|uri|host|api)\w*", re.I)
PERMISSION = re.compile(r"\s*(?:[A-Z]\w*|mcp__\w+)\(.*\)\s*")
QUOTED = re.compile(r"\"([^\"\n]*)\"|'([^'\n]*)'|`([^`\n]*)`")
# A bare word as a value: `key: name`, `[name, x]`, `- name`, `--dir name`, a Bash array.
VALUED = (r"(?:[:=\[({{,]|^[ \t]*-[ \t])[ \t]*[\"']?{name}[\"']?[ \t]*(?=$|[,\]}})#;])"
          r"|(?<![\w-])--?[A-Za-z][\w-]*[ \t]+{name}(?![\w./-])|=\([^)\n]*(?<![\w./-]){name}(?![\w./-])")
PREREQUISITE = r"^[^\s:#=][^:=\n]*:(?!=)[^=\n]*(?<![\w./-]){name}(?![\w./-])"
# A shell word the path rules lose: after a variable or `**` (`$X/name`, `$(X)/name`, `**/name`), or in a list that
# is assigned or looped over.
AFTER_VARIABLE = r"(?:\$\{{\{{?[^{{}}\n]*\}}\}}?|\$\([^()\n]*\)|\$\w+|\*\*)[\"']?/[\"']?{name}(?![\w.-])"
ASSIGNED = (r"(?<![\w$-])[A-Za-z_]\w*\+?=(?:\"(?:[^\"\n]*[ \t])?{name}/?(?=[ \t\"])"
            r"|'(?:[^'\n]*[ \t])?{name}/?(?=[ \t']))")
LOOPED = r"\bfor[ \t]+\w+[ \t]+in[ \t][^\n#;|&]*?(?<![\w./-]){name}(?![\w.-])"
# `**` or `rglob` takes all of a folder only when no folder name follows: `**/*.md` does, `**/adr/` picks an old place.
WHOLE = re.compile(r"/?\*\*(?!(?:/[^/\s\"'`]*)*?/(?:[^/\s\"'`*?]+/|[\w-]+(?![^\s\"'`,;:)\]}])))"
                   r"|/?[\"']?\s*\)*\s*\.\s*rglob\b(?!\s*\(\s*[rfbu]{0,2}[\"'][^\"'\n]*\w/)")
FIXTURES = {"tests", "test", "__tests__", "fixtures", "__fixtures__", "testdata"}
USES = (
    r"/\s*{n}\b(?!\s*[(\[]|\.(?!glob|rglob|iterdir))",
    # `+` joins any text, so only beside a separator or a folder's name does it make a path.
    r"(?:/[\"']|(?i:dir|folder|path|root|base)\w*)\s*\+\s*{n}\b",
    r"\b{n}\s*\+\s*[\"']/",
    r"\b{n}\s*/(?![/*=])",
    r"(?<![\"']\.)\b(?:join|joinpath|Path|PurePosixPath|resolve|listdir|scandir|walk|glob|rglob|iterdir|chdir|opendir|readdir|"
    r"readdirSync|readFileSync|open|rmtree|copytree)\s*\((?:[^()\n]|\([^()\n]*\))*\b{n}\b",
    r"\$\{{?{n}\}}?[\"']?/|\{{{n}\}}/|/\{{{n}\}}|/\$\{{?{n}\b",
    r"\b(?:ls|find|cd|cp|mv|rsync|tar|Get-ChildItem|Join-Path)\b[^\n|;]*\$\{{?{n}\b",
    r"\b{n}\.(?:glob|rglob|iterdir|walk)\b",
)


def is_code(rel) -> bool:
    name = posixpath.basename(rel)
    return name in PROGRAMS or not (rel.lower().endswith(DOCUMENTS + CAPTURED) or name == ".gitignore")


def is_captured(rel) -> bool:
    return posixpath.basename(rel) not in PROGRAMS and rel.lower().endswith(CAPTURED)


def excluded(text, line, path) -> bool:
    """Every place `line` names `path` is a `!` pattern: it leaves the folder out, so it reads nothing there."""
    row = text.split("\n")[line - 1]
    named = [m.start() for m in re.finditer(re.escape(path + "/"), row)]
    return bool(named) and all(row[at - 1:at] == "!" for at in named)


def not_live(rel, places):
    """Why what `rel` names holds no folder, or None for live program code. `places`: the document places."""
    parts = rel.split("/")
    if is_captured(rel):
        return "captured output, not a program"
    if "archive" in parts[:-1]:
        return "code in an archive"
    if any(part.endswith("-evidence") for part in parts[:-1]):
        return "code kept as evidence"
    if (FIXTURES & set(parts[:-1]) or parts[-1] == "conftest.py"
            or re.match(r"test_|.*(?:_test\.\w+|\.(?:test|spec)\.[jt]sx?)$", parts[-1])):
        return "a test or fixture, which fails loudly"
    if any(rel.startswith(f"{place}/") for place in places):
        return "code inside a document folder"
    return None


def whole(text, line, path) -> bool:
    """Every place `line` names `path` takes all of it, `docs/**` or `rglob`, so a move below it changes nothing."""
    row = text.split("\n")[line - 1]
    last = re.escape(path.rsplit("/", 1)[-1])
    named = [m.end() for m in re.finditer(rf"(?<![\w-]){last}(?![\w-])", row)]
    return bool(named) and all(WHOLE.match(row, at) for at in named)


def worded(rel, text, tree, name):
    """The lines with the folder word `name` as a quoted string, a value or a shell word. It proves no read, so it
    holds nothing: a person looks. A positional argument (`load.py name`) is a known gap."""
    if name not in text:
        return []
    code = _code(rel, text)
    found = []
    for match in QUOTED.finditer(code):
        parts = _segments(match[match.lastindex])[0]
        # An exact path of the tree is the rewrite's business, and `docs/name` is not the folder `name`.
        if (name in parts and "/".join(parts[:parts.index(name)]) not in tree.folders
                and not (len(parts) > 1 and tree.walk(parts)[1] == len(parts))):
            found.append(match.start())
    if not rel.lower().endswith(QUOTING):
        makefile = re.search(r"(?:^|/)(?:GNU)?[Mm]akefile$|\.mk$", rel)
        for pattern in (VALUED, AFTER_VARIABLE, ASSIGNED, LOOPED, *((PREREQUISITE,) if makefile else ())):
            found += [m.end() for m in re.finditer(pattern.format(name=re.escape(name)), code, re.M)]
    return sorted({text.count("\n", 0, at) + 1 for at in found})


def permission(rel, text, line, path) -> bool:
    """Every place `line` names `path` is inside a permission pattern of a settings file."""
    if not rel.lower().endswith(".json"):
        return False
    row = text.split("\n")[line - 1]
    named = [m[1] if m[1] is not None else m[2] for m in LITERAL.finditer(row)]
    named = [value for value in named if path.split("/")[-1] in value]
    return bool(named) and all(PERMISSION.fullmatch(value) for value in named)


def _segments(text) -> tuple:
    """(path parts, it began with `/`, a variable stood in front): `{root}/a` and `../a` are both `a`."""
    parts = [p for p in text.split("/") if p not in ("", ".", "..", "~")]
    variable = False
    while parts and VARIABLE.search(parts[0]) and len(parts) > 1:
        parts, variable = parts[1:], True
    return parts, text.startswith("/") and not variable, variable


class Tree:
    """The tracked files and folders, and which of the folders a move would take something out of."""

    def __init__(self, files, folders, candidates):
        self.files, self.folders, self.candidates = files, folders, candidates
        self.roots = {c.split("/")[0] for c in candidates}
        self.named = {}
        for folder in candidates:
            if "/" in folder:
                self.named.setdefault(folder.rsplit("/", 1)[1], []).append(folder)

    def walk(self, parts, base="") -> tuple:
        """(the deepest path of the tree that `parts` name below `base`, how many parts it used)."""
        path, used = base, 0
        for part in parts:
            longer = f"{path}/{part}" if path else part
            if longer not in self.folders and longer not in self.files:
                break
            path, used = longer, used + 1
        return path, used


def _blank(text) -> str:
    return re.sub(r"[^\n]", " ", text)


@functools.lru_cache(maxsize=4)
def _code(rel, text) -> str:
    """`text` with comments blanked, and in Python the docstrings: the same length, so places still match."""
    if rel.endswith((".py", ".spec")) or re.match(r"#![^\n]*python", text):
        try:
            return _python(text)
        except (tokenize.TokenError, SyntaxError, ValueError):
            pass
    return COMMENT.sub(lambda m: " " * len(m[0]), text)


def _python(text) -> str:
    starts = [0]
    for line in text.split("\n"):
        starts.append(starts[-1] + len(line) + 1)
    skip = (tokenize.NL, tokenize.COMMENT)
    tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    spans = [(t.start, t.end) for t in tokens if t.type == tokenize.COMMENT]
    real = [t for t in tokens if t.type not in skip]
    for at, token in enumerate(real):
        opens = not at or real[at - 1].type in (tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT)
        if token.type == tokenize.STRING and opens and real[at + 1].type == tokenize.NEWLINE:
            spans.append((token.start, token.end))
    for (row, col), (end_row, end_col) in spans:
        start, end = starts[row - 1] + col, starts[end_row - 1] + end_col
        text = text[:start] + _blank(text[start:end]) + text[end:]
    return text


def _opener(bare, at):
    """The index of the bracket that is still open at `at`, or None."""
    depth = 0
    for index in range(at - 1, max(-1, at - 600), -1):
        if bare[index] in ")]}":
            depth += 1
        elif bare[index] in "([{":
            if not depth:
                return index
            depth -= 1
    return None


@functools.lru_cache(maxsize=16)
def _plain(code) -> str:
    """`code` with the words of plain strings blanked: `"docs/x"` uses no variable `x`, `f"{x}/a"` and `"$x"` do."""
    return LITERAL.sub(lambda m: m[0] if "{" in m[0] or "$" in m[0] or m[0][-2] == "/" else m[0][0] + " " * (len(m[0]) - 2) + m[0][0], code)


def _used(text, name) -> bool:
    n = re.escape(name)
    return any(re.search(pattern.format(n=n), text) for pattern in USES)


@functools.lru_cache(maxsize=8192)
def _uses(code, name) -> bool:
    """The code puts the variable `name`, or what a loop over it takes out, where a path goes."""
    if name not in code:
        return False
    plain = _plain(code)
    if _used(plain, name):
        return True
    loops = rf"\bfor\s+(\w+)\s+(?:in|of)\s+(?:[\w.]*\()?[\"$]*\{{?{re.escape(name)}\b"
    # A loop's variable is often one letter, so only the loop's own lines say what it is used for.
    return any(PATH_NAME.search(m[1]) or _used(plain[m.start():m.end() + 300], m[1])
               for m in re.finditer(loops, plain) if m[1] != name)


def _takes_a_path(code, callee, position) -> bool:
    """A function of this file that uses the parameter at `position` as a path, in its own body."""
    found = re.search(rf"^([ \t]*)(?:(?:export|async)\s+)*(?:def|function)\s+{re.escape(callee)}\s*\(([^)]*)\)", code, re.M)
    params = re.findall(r"(?:^|,)\s*\**(\w+)", found[2]) if found else []
    params = [p for p in params if p not in ("self", "cls")]
    if position >= len(params):
        return False
    after = re.compile(rf"^{found[1]}(?![ \t)}}\]])\S", re.M).search(code, found.end())
    return _used(_plain(code[found.end():after.start() if after else len(code)]), params[position])


def _names_path(code, name, data=False, collected=False) -> bool:
    """`data`: a file of values has no variables, so only the name itself can say it. `collected`: the word is one of
    a set or list, which is no folder when the code only asks whether something is in it."""
    if not data and _uses(code, name):
        return True
    n = re.escape(name)
    member = (rf"(?:(?<!\bfor\s\w)\bin|[&|]|\b(?:set|frozenset)\(|\.(?:intersection|union|difference)\()\s*"
              rf"(?:self\.)?{n}\b|\b{n}\s*(?:[&|]|\.(?:intersection|union|isdisjoint|issubset|issuperset)\()")
    loop = rf"\bfor\s+\w+\s+(?:in|of)\s+{re.escape(name)}\b"
    if collected and re.search(member, code) and not re.search(loop, code):
        return False
    return bool(PATH_NAME.search(name))


def _used_as_path(code, bare, start, end, data) -> bool:
    """A bare word in quotes, at code[start:end]: does the program then treat it as a folder?"""
    before = code[max(0, start - 200):start]
    if LISTS_BEFORE.search(before) or LISTS_AFTER.match(code, end):
        return True
    if re.match(r"\s*(?:===?|!==?|(?:not\s+)?in\b)", code[end:end + 12]) or COMPARED.search(before):
        return False  # a test of a name, not a place
    at, collected = start, False
    for _ in range(4):
        keyed = re.search(r"([\w$.-]+)([\"']?)\s*(?::|(?<![=!<>])=)\s*[rfbu]{0,2}$", code[max(0, at - 80):at])
        if keyed and _names_path(code, keyed[1].lstrip("$"), data or bool(keyed[2]), collected):
            return True
        opener = _opener(bare, at)
        if opener is None:
            break
        inside = code[opener:start]
        head = LITERAL.match(inside[1:].lstrip())
        if head and (head[1] or head[2]) in COMMAND_WORDS:
            return True
        callee = re.search(r"([\w$]+)\s*$", code[max(0, opener - 80):opener]) if code[opener] == "(" else None
        if callee and callee[1] not in ("in", "if", "return", "and", "or", "not", "for"):
            position = LITERAL.sub("", bare[opener + 1:start]).count(",")
            if PATH_CALL.search(callee[1]) or _takes_a_path(code, callee[1], position):
                return True
            if callee[1] not in WRAPPERS:
                return False  # a value handed to something that reads no folder
        else:
            collected = True
        if COMPARED.search(code[max(0, opener - 40):opener]):
            return False
        at = opener
    line = code[code.rfind("\n", 0, at) + 1:at + 1 if at < start else start]
    bound = re.findall(r"\bfor\s+(\w+)\s+(?:in|of)\b|(?:^\s*|;\s*)(?:(?:export|local|const|let|var|final)\s+)?"
                       r"[$]?(?:\w+\.)*(\w+)\s*(?::[^=\n]+)?(?::=|\+=|=(?!=))", line)
    return any(_names_path(code, name, data, collected) for pair in bound for name in pair if name)


def _config_value(code, at, name) -> bool:
    """`key: name`, `key=name` or a `- name` below `key:`, where the key says it is a folder."""
    head = code.rfind("\n", 0, at) + 1
    line = code[head:at]
    key = re.search(r"([\w.-]+)[\"']?\s*(?::?=|:)\s*[\"']?$", line)
    item = re.match(r"([ \t]*)-\s*[\"']?$", line)
    if item:
        above = [m for m in re.finditer(r"^([ \t]*)(?:-[ \t]+)?([\w.-]+):[ \t]*$", code[:head], re.M)
                 if len(m[1]) <= len(item[1])]
        key = above[-1] if above else None
        return bool(key) and bool(PATH_NAME.search(key[2]))
    return bool(key) and _names_path(code, key[1])


def _data_path(code, match, values, starts) -> bool:
    """In a data file: the whole value, a command (a hook), a permission pattern, or a `\\` line of a SQL script.
    `values`: every quoted string of the file; `starts`: where each begins."""
    head = code.rfind("\n", 0, match.start()) + 1
    if code[head:match.start()].startswith("\\"):
        return True
    at = bisect_left(starts, match.start()) - 1
    if at < 0 or values[at].end() <= match.end():
        return False
    content = values[at][0][1:-1]
    words = content.split(None, 1)
    return (content == match[0] or bool(PERMISSION.fullmatch(content))
            or bool(words) and words[0] in COMMAND_WORDS | RUNNERS
            or bool(re.search(r"(?:command|cmd|run|script|exec)[\"']\s*:\s*$",
                              code[max(head, values[at].start() - 40):values[at].start()])))


def reads(rel, text, tree, safe, rewritten=True) -> list:
    """[(folder or file read as data, line)] of one code file. `safe`: folders that move whole. `rewritten`: the
    migration edits this file, so an exact path in it follows the move."""
    if not any(root in text for root in (*tree.roots, *tree.named)):
        return []
    code = _code(rel, text)
    bare = LITERAL.sub(lambda m: m[0][0] + "x" * (len(m[0]) - 2) + m[0][0], code)
    found = []

    def add(path, at):
        found.append((path, text.count("\n", 0, at) + 1))

    def follows(path, at):
        """The rewrite updates this mention of `path`."""
        start = code.find(path, at)
        return rewritten and start >= 0 and layout_links.Mentions._left(None, code, start, path, None) is None

    data = rel.lower().endswith((".json", ".sql"))
    # Quoted strings, alone or chained into one path: "research" / "mappings", join(a, "b", "c").
    chains, words = [], {*tree.roots, *tree.named}

    def names_one(content):
        return not words.isdisjoint(content.split("/"))

    values = list(LITERAL.finditer(code))
    for match in values:
        item = (match.start(), match.end(), match[1] if match[1] is not None else match[2])
        gap = chains and CHAINED.fullmatch(code, chains[-1][-1][1], item[0])
        if gap and "," in gap[0] and not (names_one(item[2]) or names_one(chains[-1][-1][2])):
            gap = None
        elif gap and "," in gap[0]:
            opener = _opener(bare, item[0])
            gap = opener is not None and re.search(r"(?:\bjoin|joinpath|\bPath|PurePosixPath|\bresolve)\s*$",
                                                   code[max(0, opener - 80):opener])
        if gap:
            chains[-1].append(item)
        else:
            chains.append([item])
    for chain in chains:
        if any(names_one(content) for _, _, content in chain):
            _chain(chain, code, bare, tree, add, data)

    # Anything with a slash, quoted or not. In a data file only a whole value is a path, not a word in its prose.
    starts = [value.start() for value in values]
    for match in TOKEN.finditer(code):
        if data and not _data_path(code, match, values, starts):
            continue
        raw = match[0].rstrip(".")
        if ADDRESS.match(raw):
            continue
        parts, rooted, _ = _segments(raw)
        if rooted and not (match.start() and (code[match.start() - 1] in ")}"
                                              or re.search(r"(?:\+\s*|\$\w+)[\"']$", code[:match.start()][-40:]))):
            continue  # a route, a URL or an absolute path
        path, used = tree.walk(parts)
        if not used:
            continue
        if used < len(parts):
            if path not in tree.files:
                add(path, match.start())  # a glob, a variable or a name that is not there
        elif path in tree.files:
            if "/" in path and not follows(path, match.start()):
                add(path, match.start())
        elif (used == 1 or path not in safe or not follows(path, match.start())
              or CONCATENATED.match(code, match.start() + len(raw))):
            add(path, match.start())

    if not rel.lower().endswith(QUOTING):
        for name in (c for c in tree.candidates if "/" not in c and c in code):
            for match in re.finditer(COMMANDS.format(name=re.escape(name)), code, re.M):
                add(name, match.end() - 1)
            for match in re.finditer(VALUE.format(name=re.escape(name)), code, re.M):
                at = match.start() + match[0].rfind(name)
                if _config_value(code, at, name):
                    add(name, at)
    else:
        for name in (c for c in tree.candidates if "/" not in c):
            for chain in chains:
                for start, _, content in chain:
                    if " " in content and re.search(COMMANDS.format(name=re.escape(name)), content):
                        add(name, start)
    return found


def _chain(chain, code, bare, tree, add, data):
    seq = []  # (part, index of its literal)
    heads = []
    for index, (_, _, content) in enumerate(chain):
        parts, rooted, variable = _segments(content)
        heads.append((len(seq), rooted, variable, content))
        seq += [(part, index) for part in parts]
    at = 0
    for index, (start, rooted, variable, content) in enumerate(heads):
        if start < at or start >= len(seq) or seq[start][1] != index:
            continue
        first = chain[index][0]
        before = code[max(0, first - 200):first]
        opener = _opener(bare, first)
        called = opener is not None and re.search(
            r"(?:\bjoin|joinpath|\bPath|PurePosixPath|\bresolve)\s*$", code[max(0, opener - 80):opener])
        joined = variable or bool(OPERATOR.search(before) or called)
        if rooted and index == 0 and not re.search(r"\+\s*$", before):
            continue  # a route, a URL or an absolute path
        parts = [part for part, _ in seq[start:]]
        path, used = tree.walk(parts)
        written = BASE.search(before)
        if written and written[1] in tree.folders:
            deeper, under = tree.walk(parts, written[1])
            if under:
                add(deeper, first)
            continue  # below a folder the code names, not the root
        if not used:
            # The base is a variable: `base / "mappings"` can be any folder of that name.
            if index == 0 and joined and not ADDRESS.match(content):
                for folder in tree.named.get(parts[0], ()):
                    deeper, _ = tree.walk(parts[1:], folder)
                    add(deeper, first)
            continue
        at = start + used
        last = seq[at - 1][1]
        several = last > index
        _, end, final = chain[last]
        joined = joined or several or bool(CONCATENATED.match(code, end))
        if path in tree.files:
            if several or (joined and "/" not in content):
                add(path, first)
        elif not several and "/" in final:
            continue  # one string with a slash: judged as it is written, below
        elif at < len(seq):
            add(path, first)  # more follows that is not a tracked name
        elif "/" not in path:
            alone = not several and content.strip("/") == path
            key = alone and content == path and (re.match(r"\s*:", code[end:end + 10]) or SUBSCRIPT.search(before))
            if not key and (joined or not alone or _used_as_path(code, bare, first, end, data)):
                add(path, first)
        elif joined or LISTS_AFTER.match(code, end) or LISTS_BEFORE.search(before):
            add(path, first)
