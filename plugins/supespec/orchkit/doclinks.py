"""`orchkit links table|stamp|check`: links to project documents, from global and project settings.

Settings, forms and verbs: `reference/doc-links.md`. A file is linked only when its real path is a regular file of the
main checkout or of a registered worktree. File content is data: it is escaped, and it never adds a link. `table` and
`stamp` send nothing over the network; `check` sends GET requests without credentials and follows no redirect.
"""

import datetime
import http.client
import ipaddress
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit

from orchkit import BROKEN, OK, REPORT, USAGE, layout, paths, roots

BEGIN = "[//]: # (orchkit:begin links)"
END = "[//]: # (orchkit:end links)"
HEADER = ("| Document | For | Status | Last change | Links |", "|---|---|---|---|---|")
LINE = ("Share document links with `orchkit links table <files>` when a plan, spec, progress or roadmap is finished, "
        "code merges, or a review is asked for.")
ROADMAP = layout.load().files["overview"]
TEMPLATE_NAMES = ("spec", "plan", "constitution")  # Spec Kit's templates under .specify/templates/; tasks-template.md stays as upstream ships it (ruling 2026-10-25)
PURPOSE_CHARS = 100

_MANAGED = re.compile(r"^\[//\]: # \(orchkit:(begin|end) \S+\)$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_CODE_SPAN = re.compile(r"`[^`]*`")
_FRONT_FIELD = re.compile(r"^([A-Za-z_-]+):\s*(.*)$")
_CHECKBOX = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\[([ xX])\]")
_LIST_MARK = re.compile(r"^(?:[-*+]|\d+[.)])(?:\s+|$)(?:\[[ xX]\]\s*)?")
_REF_DEF = re.compile(r"^\[[^\]]+\]:")
_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?")
_HOST_PORT = re.compile(_HOST.pattern + r"(?::[0-9]{1,5})?")
_PREFIX = re.compile(r"file://[A-Za-z0-9._~/+$:%=@,-]*")  # nothing that could end a Markdown link or a table cell


class LinksError(Exception):
    """The settings or git cannot be read: BROKEN."""


class Refused(Exception):
    """One file cannot be linked or stamped."""


@dataclass(frozen=True)
class Settings:
    docport_dns: str | None
    lan_ip: str | None  # None: no LAN link
    lan_port: int | None
    file_prefix: str | None
    editor: str
    vscode_form: str
    distro: str | None  # the WSL distribution; None outside WSL
    roots: tuple  # docport's (path, label) pairs
    stamp_links: bool = False  # a stamped block is committed: its links name this machine


@dataclass(frozen=True)
class Project:
    main: Path  # the main checkout
    here: Path  # the tree the cwd is in
    settings: Settings


# --- settings ----------------------------------------------------------------

def detect_lan_ip() -> str | None:
    """The source address of the route to a public address, from `ip`, which only asks the routing table."""
    try:
        done = subprocess.run(["ip", "-4", "route", "get", "192.0.2.1"], capture_output=True, text=True, timeout=5,
                              check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"\ssrc\s+(\S+)", done.stdout) if done.returncode == 0 else None
    if not match or not _is_ip(match[1]) or ipaddress.ip_address(match[1]).is_loopback:
        return None
    return match[1]


def windows_root() -> str | None:
    """`/` as Windows names it (`wslpath -w /`); None outside WSL."""
    try:
        done = subprocess.run(["wslpath", "-w", "/"], capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def _distro() -> str | None:
    """A service or agent shell may not carry WSL_DISTRO_NAME, and the links must not depend on the shell."""
    name = os.environ.get("WSL_DISTRO_NAME")
    if name:
        return name
    match = re.fullmatch(r"\\\\wsl(?:\.localhost|\$)\\([^\\]+)\\?", windows_root() or "")
    return match[1] if match else None


def _toml(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise LinksError(f"{path}: {exc}") from exc


def _is_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return "%" not in text


def _port(value) -> bool:
    return type(value) is int and 0 < value < 65536


_VALID = {  # key: (what it must be, test). An empty string turns a link off.
    "docport_dns": ("a host name", lambda v: isinstance(v, str) and (v == "" or bool(_HOST_PORT.fullmatch(v)))),
    "lan_ip": ("an IP address or host name",
               lambda v: isinstance(v, str) and (v == "" or _is_ip(v) or bool(_HOST.fullmatch(v)))),
    "lan_port": ("a port number", _port),
    "file_prefix": ("a file:// prefix", lambda v: isinstance(v, str) and (v == "" or bool(_PREFIX.fullmatch(v)))),
    "editor": ('"vscode" or "none"', lambda v: v in ("vscode", "none", "")),
    "vscode_form": ('"remote" or "unc"', lambda v: v in ("remote", "unc")),
    "stamp_links": ("true or false", lambda v: isinstance(v, bool)),
}


def _given(path: Path) -> dict:
    data = _toml(path)
    for key, value in data.items():
        if key not in _VALID:
            raise LinksError(f"{path}: unknown key {key!r}")
        what, valid = _VALID[key]
        if not valid(value):
            raise LinksError(f"{path}: {key} must be {what}")
    return data


def _table(data: dict, key: str) -> dict:
    value = data.get(key)
    return value if isinstance(value, dict) else {}


def load_settings(main: Path, here: Path) -> Settings:
    """`~/.config/supespec/links.toml`, then the main checkout's `.supespec/links.toml`, then that of the tree the
    cwd is in (`here`), key by key; what none names comes from docport."""
    config = Path(os.environ.get("XDG_CONFIG_HOME") or paths.home() / ".config")
    files = (config / "supespec" / "links.toml", main / ".supespec" / "links.toml", here / ".supespec" / "links.toml")
    own, *others = [_given(path) for path in files]
    given = {key: value for data in (own, *others) for key, value in data.items()}
    docport = _toml(config / "docport" / "config.toml")
    internet, lan = _table(docport, "internet"), _table(docport, "lan")

    found = []
    entries = docport.get("roots")
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("path"), str) and isinstance(entry.get("label"), str):
            found.append((Path(os.path.expanduser(entry["path"])).resolve(), entry["label"]))

    hostname = internet.get("hostname") if internet.get("enabled") is True else None
    dns = given.get("docport_dns", hostname if _VALID["docport_dns"][1](hostname) else None)
    port = given.get("lan_port", lan.get("port") if _port(lan.get("port")) else None)
    bind = lan.get("bind", "127.0.0.1") if docport else None
    bound = ipaddress.ip_address(bind) if isinstance(bind, str) and _is_ip(bind) else None
    if bind == "localhost" or (bound and bound.is_loopback):
        address = None
    elif "lan_ip" in given:
        address = given["lan_ip"]
    elif bound and not bound.is_unspecified:
        address = bind
    else:
        address = detect_lan_ip()

    distro = _distro()
    prefix = given.get("file_prefix", f"file://wsl.localhost/{quote(distro, safe='')}" if distro else "file://")
    return Settings(docport_dns=dns or None, lan_ip=address or None, lan_port=port, file_prefix=prefix or None,
                    editor=given.get("editor", "vscode"), vscode_form=given.get("vscode_form", "remote"),
                    distro=distro, roots=tuple(found),
                    # only the user's own file turns it on: a cloned project cannot stamp this machine's paths
                    stamp_links=own.get("stamp_links") is True and given["stamp_links"])


# --- links -------------------------------------------------------------------

def _encoded(path: str) -> str:
    return "/".join(quote(segment, safe="") for segment in path.split("/"))


def project_id(settings: Settings, main: Path) -> str | None:
    """docport's id of the project, percent-encoded: the label of the deepest root holding it, then the path below."""
    holders = [(root, label) for root, label in settings.roots if main == root or main.is_relative_to(root)]
    if not holders:
        return None
    root, label = max(holders, key=lambda holder: len(holder[0].parts))
    return "/".join("%2D" if part == "-" else quote(part, safe="@") for part in (label, *main.relative_to(root).parts))


def docport_url(project: Project, base: str, rel: str, route: str = "d") -> str | None:
    """`<base>/p/<id>/-/<route>/<rel>`; docport serves documents by these routes for Markdown only."""
    ident = project_id(project.settings, project.main)
    if ident is None or not rel.lower().endswith(".md"):
        return None
    return f"{base}/p/{ident}/-/{route}/{_encoded(rel)}"


def _lan_base(address: str, port: int) -> str:
    return f"http://[{address}]:{port}" if ":" in address else f"http://{address}:{port}"


def links(project: Project, target: Path, rel: str, *, open_file: bool = True,
          docport: bool = True) -> list[tuple[str, str]]:
    """(name, URL) for one document: `target` is the file the local links open, `rel` its path in the project.
    `open_file` off leaves out the `file:` link (docport refuses a page that holds one); `docport` off leaves out
    Web and LAN (a file outside the main checkout has no docport address)."""
    settings, found = project.settings, []
    absolute = _encoded(target.as_posix())
    if settings.file_prefix and open_file:
        prefix = settings.file_prefix.rstrip("/")
        found.append(("Open", ("file://" if prefix == "file:" else prefix) + absolute))
    if settings.editor == "vscode":
        distro = settings.distro
        if not distro:
            base = "vscode://file"
        elif settings.vscode_form == "unc":
            base = f"vscode://file//wsl.localhost/{quote(distro, safe='')}"
        else:
            base = f"vscode://vscode-remote/wsl+{quote(distro, safe='')}"
        # without a line and column VS Code takes a remote path for a folder
        found.append(("VS Code", f"{base}{absolute}:1:1"))
    if docport and settings.docport_dns:
        found.append(("Web", docport_url(project, f"https://{settings.docport_dns}", rel)))
    if docport and settings.lan_ip and settings.lan_port:
        found.append(("LAN", docport_url(project, _lan_base(settings.lan_ip, settings.lan_port), rel)))
    return [(name, url) for name, url in found if url]


# --- reading a document ------------------------------------------------------

def _frontmatter_end(lines: list[str]) -> int:
    """The index of the first line after the frontmatter; 0 when there is none."""
    if lines and lines[0].lstrip("\ufeff").rstrip() == "---":
        for index in range(1, len(lines)):
            if lines[index].rstrip() == "---":
                return index + 1
    return 0


def _prose(lines: list[str]):
    """(index, line) for each line outside the frontmatter, fenced code and HTML comments."""
    fence, comment = None, False
    for index in range(_frontmatter_end(lines), len(lines)):
        line = lines[index].rstrip("\r").lstrip("\ufeff")
        if comment:
            comment = "-->" not in line
            continue
        match = _FENCE.match(line)
        if fence:
            if match and match[1].startswith(fence) and not line[match.end():].strip():
                fence = None
            continue
        if match:
            fence = match[1]
            continue
        bare = _CODE_SPAN.sub("", line)
        if "<!--" in bare:
            comment = "-->" not in bare[bare.rindex("<!--"):]
            if line.lstrip().startswith("<!--"):
                continue
        yield index, line


def _block(lines: list[str]) -> tuple[int, int] | None:
    """The line indexes of the two links markers, None without them; `Refused` for one marker or two blocks."""
    marks = [(index, line) for index, line in _prose(lines) if line in (BEGIN, END)]
    if not marks:
        return None
    if [line for _, line in marks] != [BEGIN, END]:
        raise Refused(f"one links marker, or two blocks: keep one `{BEGIN}` followed by one `{END}`")
    return marks[0][0], marks[1][0]


def _outside_block(data: bytes) -> list[str]:
    """The non-blank lines outside the links block: what `Last change` is about."""
    lines = data.decode("utf-8", "replace").split("\n")
    try:
        block = _block(lines)
    except Refused:
        block = None
    if block:
        del lines[block[0]:block[1] + 1]
    return [line.rstrip("\r") for line in lines if line.strip()]


def _frontmatter(lines: list[str]) -> dict[str, str]:
    fields = {}
    for line in lines[1:max(_frontmatter_end(lines) - 1, 0)]:
        match = _FRONT_FIELD.match(line.rstrip())
        if not match:
            continue
        value = match[2].strip()
        if value[:1] in ("'", '"') and value[-1:] == value[:1] and len(value) > 1:
            value = value[1:-1]
        else:
            value = re.sub(r"\s+#.*$", "", value)
        if value and value[0] not in "|>":
            fields[match[1]] = value
    return fields


def document(text: str, name: str) -> tuple[str, str, str]:
    """(title, what it is for, status) of one Markdown document."""
    lines = text.split("\n")
    fields = _frontmatter(lines)
    title = goal = first = None
    ticked = boxes = 0
    managed = False
    for _, line in _prose(lines):
        marker = _MANAGED.match(line)
        if marker:
            managed = marker[1] == "begin"
            continue
        if managed:
            continue
        box = _CHECKBOX.match(line)
        if box:
            boxes += 1
            ticked += box[1] != " "
        stripped = line.strip()
        if title is None and line.startswith("# "):
            title = re.sub(r"\s+#+$", "", line[2:].strip()) or None
        elif goal is None and stripped.startswith("**Goal:**"):
            goal = stripped[len("**Goal:**"):].strip() or None
        elif first is None and stripped and not stripped.startswith(("#", ">", "|", "<", "[//]:", "---", "***", "===")):
            if not _REF_DEF.match(stripped):
                first = _LIST_MARK.sub("", stripped) or None
    status = fields.get("status") or (f"{ticked}/{boxes} tasks ticked" if boxes else "-")
    return title or name, fields.get("description") or goal or first or "-", status


def _cell(text: str, limit: int | None = None) -> str:
    """File content as table text: one line, no link, no HTML, no column break."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text).replace("**", "").replace("`", "")
    text = " ".join("".join(char if char.isprintable() else " " for char in text).split())
    if limit and len(text) > limit:
        text = text[:limit - 3].rstrip() + "..."
    text = text.replace("\\", "\\\\").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r"([|\[\]*_~])", r"\\\1", text)
    # a zero-width space stops a renderer from making a link of a bare address
    text = text.replace("://", ":\u200b//").replace("@", "@\u200b")
    return re.sub(r"(?i)\b(www)\.", "\\1\u200b.", text)


def row(project: Project, source: str, target: Path, rel: str, shown: str, when: str, *, linked: bool = True,
        **which) -> str:
    """One table row. `source` is the document's text (empty for a file that is not Markdown); `which` goes to
    `links`, and `linked` off leaves every link out."""
    title, purpose, status = document(source, Path(rel).name)
    name = _cell(shown) if "`" in shown else "`" + shown.replace("|", "\\|") + "`"
    found = links(project, target, rel, **which) if linked else []
    cells = (f"{_cell(title)} {name}", _cell(purpose, PURPOSE_CHARS), _cell(status, PURPOSE_CHARS), when,
             " · ".join(f"[{label}]({url})" for label, url in found) or "-")
    return "| " + " | ".join(cells) + " |"


# --- git and the files -------------------------------------------------------

def _git(folder: Path, *args) -> bytes | None:
    """git's stdout, or None when it exits non-zero."""
    try:
        done = subprocess.run(["git", "--literal-pathspecs", "-C", str(folder), *args], capture_output=True,
                              timeout=30, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise LinksError(f"git: {exc}") from exc
    return done.stdout if done.returncode == 0 else None


def _tree_of(main: Path, folder: Path) -> Path | None:
    """The checkout of this project (the main one or a linked worktree) that holds `folder`."""
    out = _git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir", "--show-toplevel")
    if out is None:
        return None
    common, top = os.fsdecode(out).splitlines()
    return Path(top).resolve() if Path(common).resolve().parent == main else None


def _registered(project: Project) -> set[Path]:
    """The checkouts `git worktree list` names, the main one included. A `.git` file alone does not make one."""
    out = _git(project.here, "worktree", "list", "--porcelain", "-z") or b""
    return {Path(os.path.realpath(os.fsdecode(field.removeprefix(b"worktree "))))
            for field in out.split(b"\0") if field.startswith(b"worktree ")}


def _locate(project: Project, name: str) -> tuple[Path, Path]:
    """(real path, the tree that holds it). Refuses anything but a regular file in the main checkout or in a
    registered worktree of the project."""
    try:
        real = Path(name).resolve(strict=True)
        regular = stat.S_ISREG(real.stat().st_mode)
    except (OSError, RuntimeError, ValueError):
        raise Refused("no such file") from None
    if not regular:
        raise Refused("not a regular file")
    tree = _tree_of(project.main, real.parent)
    if tree and tree not in _registered(project):
        tree = None
    if not (real.is_relative_to(project.main) or (tree and real.is_relative_to(tree))):
        raise Refused(f"its real path is outside the project {project.main} and its worktrees")
    tree = tree or project.main
    if ".git" in real.relative_to(tree).parts:
        raise Refused("inside .git")
    if not str(real).isprintable():
        raise Refused("the path holds a control character or is not UTF-8")
    return real, tree


def _changed(tree: Path, rel: str, data: bytes) -> str | None:
    """The local date of the last commit that changed the file outside its links block; None when the working copy
    differs from HEAD there, or HEAD does not have it."""
    now = _outside_block(data)
    head = _git(tree, "cat-file", "blob", f"HEAD:{rel}")
    if head is None or _outside_block(head) != now:
        return None
    log = _git(tree, "log", "--format=%H %ct", "HEAD", "--", rel) or b""
    for entry in log.decode().splitlines():
        sha, when = entry.split()
        after, before = (_git(tree, "cat-file", "blob", f"{rev}:{rel}") for rev in (sha, f"{sha}^"))
        if after is None or before is None or _outside_block(after) != _outside_block(before):
            return _day(int(when))
    return None


def _day(seconds: float) -> str:
    return datetime.datetime.fromtimestamp(seconds).date().isoformat()


def _write(path: Path, data: bytes) -> None:
    """Replace the file in one step, keeping its mode."""
    mode = stat.S_IMODE(path.stat().st_mode)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.chmod(temp, mode)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


# --- table and stamp ---------------------------------------------------------

def _instructions() -> tuple[str, str]:
    """The instruction files: each gets one line, never a table."""
    return layout.load().files["instructions"], "AGENTS.md"


def _never_stamped() -> set[str]:
    """The pages orchkit writes itself."""
    files = layout.load().files
    return {files["progress"], Path(files["done"]).name, "done.md", ROADMAP}

def table_row(project: Project, name: str) -> str:
    """The row for a file as it is now: a worktree's copy links to the worktree. A copy outside the main checkout
    is shown by its path in that worktree and gets no docport link."""
    real, tree = _locate(project, name)
    in_main = real.is_relative_to(project.main)
    rel = real.relative_to(project.main if in_main else tree).as_posix()
    data = real.read_bytes()
    text = data.decode("utf-8-sig", "replace") if real.suffix.lower() == ".md" else ""
    when = _changed(tree, real.relative_to(tree).as_posix(), data) or "uncommitted"
    return row(project, text, real, rel, rel, when, docport=in_main)


def _insert_at(lines: list[str]) -> int:
    """After the title; without one, after the frontmatter and a `Superseded by` line under it."""
    for index, line in _prose(lines):
        if line.startswith("# "):
            return index + 1
    start = _frontmatter_end(lines)
    for index in range(start, len(lines)):
        if lines[index].strip():
            return index + 1 if lines[index].lstrip("\ufeff").startswith("Superseded by ") else start
    return start


def with_block(text: str, body: list[str]) -> str:
    """`text` with `body` between the links markers (added after the title when missing). Every other byte is kept."""
    end_of_line = "\r" if "\r\n" in text else ""
    lines = text.split("\n")
    inner = ["", *body, ""] if body else [""]
    block = _block(lines)
    if block:
        lines[block[0] + 1:block[1]] = [line + end_of_line for line in inner]
        return "\n".join(lines)
    at = _insert_at(lines)
    new = [line + end_of_line for line in (BEGIN, *inner, END)]
    if at:
        new.insert(0, end_of_line)
    elif lines[0].startswith("\ufeff"):  # a byte order mark stays first
        lines[0], new[0] = lines[0][1:], "\ufeff" + new[0]
    if at == len(lines):  # no newline at the end of the file
        lines[at - 1] += end_of_line
        new.append("")
    elif lines[at].rstrip("\r"):
        new.append(end_of_line)
    lines[at:at] = new
    return "\n".join(lines)


def stamp(project: Project, name: str, *, empty: bool = False) -> tuple[str, bool]:
    """Write or refresh the links block of one file: (path in its tree, whether it changed). `empty` only adds a
    missing block, with nothing in it."""
    real, tree = _locate(project, name)
    rel = real.relative_to(tree).as_posix()
    if real.name in _never_stamped():
        raise Refused("orchkit writes this page; share it with `orchkit links table`")
    if real.suffix.lower() != ".md":
        raise Refused("not a Markdown file")
    target = project.main / rel  # the main checkout's path, so the link outlives a worktree
    if not target.resolve().is_relative_to(project.main):
        raise Refused(f"{target} leads outside the project")
    data = real.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused("not UTF-8") from None
    if empty:
        if _block(text.split("\n")):
            return rel, False
        body = []
    elif real.name in _instructions():
        body = [LINE]
    else:
        # A file not yet committed gets today's date, which is what its commit today will give.
        when = _changed(tree, rel, data) or _day(paths.now())
        body = [*HEADER, row(project, text.removeprefix("\ufeff"), target, rel, rel, when, open_file=False,
                             linked=project.settings.stamp_links)]
    new = with_block(text, body).encode("utf-8")
    if new != data:
        _write(real, new)
    return rel, new != data


def build_documents(tree: Path) -> list[str]:
    """What `stamp --all` takes: the tracked files of the tree that describe a build."""
    tracked = _git(tree, "ls-files", "-z")
    if tracked is None:
        raise LinksError(f"{tree} is not a git repository")
    table = layout.load()
    folders = {layout.place(table, kind) for kind in ("plan", "design", "acceptance")}
    handoffs, specs = layout.place(table, "handoff"), layout.place(table, "spec")
    constitution = f"{layout.place(table, 'constitution')}/{table.types['constitution'].name}"
    closed = (*table.skip["dirs"], "research")
    instructions, never = _instructions(), _never_stamped()
    found = []
    for rel in filter(None, os.fsdecode(tracked).split("\0")):
        *parents, name = rel.split("/")
        folder, path = "/".join(parents), tree / rel
        if name in never or not name.endswith(".md") or not path.is_file():
            continue
        if name in instructions:
            wanted = not any(part in closed or part.startswith(tuple(table.skip["prefixes"])) for part in parents)
        elif folder == handoffs:
            lines = path.read_text(encoding="utf-8-sig", errors="replace").split("\n")
            wanted = _frontmatter(lines).get("status") == "open"
        else:
            wanted = (rel == constitution or folder in folders
                      or (len(parents) == 2 and parents[0] == specs and name in table.types["spec"].files))
        if wanted:
            found.append(rel)
    return found


def fill_new(root: Path, rel: str) -> None:
    """`orchkit new`: fill the block of the file it just created. Any failure leaves the block empty."""
    try:
        path = Path(root) / rel
        if _block(path.read_text(encoding="utf-8").split("\n")) is None:
            return
        main, here = roots.project_root(root), Path(root)
        stamp(Project(main=main, here=here, settings=load_settings(main, here)), str(path))
    except Exception as exc:  # the file exists; its links can be stamped later
        print(f"orchkit: new: links block left empty: {type(exc).__name__}: {exc}", file=sys.stderr)


# --- check -------------------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url: str, *, timeout: float, limit: int) -> tuple:
    """GET without credentials and without following a redirect: (status, headers, at most `limit` body bytes)."""
    handlers = [_NoRedirect()]
    if url.startswith("http://"):
        handlers.append(urllib.request.ProxyHandler({}))  # the LAN is never reached through a proxy
    request = urllib.request.Request(url, headers={"User-Agent": "orchkit-links"}, method="GET")
    try:
        with urllib.request.build_opener(*handlers).open(request, timeout=timeout) as response:
            return response.status, response.headers, response.read(limit)
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.headers, b""


def _sign_in_asked(status: int, headers) -> bool:
    if status == 401:
        return True
    if status != 302:
        return False
    host = urlsplit(headers.get("Location") or "").hostname or ""
    return (host == "cloudflareaccess.com" or host.endswith(".cloudflareaccess.com")
            or (headers.get("WWW-Authenticate") or "").startswith("Cloudflare-Access"))


def check_file(project: Project, name: str, deadline: float):
    """(exit code, line) for each fetch of one file from docport: on the LAN its bytes and its page, by DNS name its
    sign-in challenge."""
    real, _ = _locate(project, name)
    if not real.is_relative_to(project.main):
        yield REPORT, f"REPORT - {real.as_posix()}: no docport link (outside the main checkout)"
        return
    rel = real.relative_to(project.main).as_posix()
    settings = project.settings
    served = []  # (kind, what is asked, URL)
    if settings.lan_port:
        base = _lan_base(settings.lan_ip or "127.0.0.1", settings.lan_port)
        kind = "LAN" if settings.lan_ip else "local"
        served.append((kind, "bytes", docport_url(project, base, rel, "raw")))
        served.append((kind, "page", docport_url(project, base, rel)))  # the address the links name
    if settings.docport_dns:
        served.append(("DNS", "sign-in", docport_url(project, f"https://{settings.docport_dns}", rel)))
    served = [(kind, what, url) for kind, what, url in served if url]
    if not served:
        yield REPORT, f"REPORT - {rel}: no docport link (no docport root, port or name, or not Markdown)"
        return
    data = real.read_bytes()
    for kind, what, url in served:
        left = deadline - time.monotonic()
        try:
            if left <= 0:
                raise OSError("out of time (--budget-s); check fewer files")
            status, headers, body = fetch(url, timeout=min(10.0, left), limit=len(data) + 1)
        except (OSError, http.client.HTTPException, ValueError) as exc:
            yield BROKEN, f"BROKEN {kind} {rel}: {type(exc).__name__}: {exc} {url}"
            continue
        if what == "page":
            if status == 200:
                yield OK, f"OK {kind} {rel}: the page opens (HTTP 200) {url}"
            else:
                yield BROKEN, f"BROKEN {kind} {rel}: the page does not open: HTTP {status} {url}"
        elif what == "bytes":
            if status == 200 and body == data:
                yield OK, f"OK {kind} {rel}: the same {len(data)} bytes {url}"
            else:
                why = "the bytes differ" if status == 200 else f"HTTP {status}"
                yield REPORT, f"REPORT {kind} {rel}: {why} {url}"
        elif _sign_in_asked(status, headers):
            yield OK, f"OK {kind} {rel}: sign-in required (HTTP {status}) {url}"
        elif status == 200:
            yield BROKEN, f"BROKEN {kind} {rel}: FAILURE, exposed: HTTP 200 without sign-in {url}"
        else:
            yield REPORT, f"REPORT {kind} {rel}: no sign-in challenge (HTTP {status}) {url}"


# --- command line ------------------------------------------------------------

USAGES = {"table": "usage: orchkit links table [FILE...]",
          "stamp": "usage: orchkit links stamp FILE... | --all | --templates",
          "check": "usage: orchkit links check FILE..."}


def _run(verb: str, argv: list[str], ctx: dict, act, flags=(), needs_argument: bool = True) -> int:
    if argv in (["-h"], ["--help"]):
        print(USAGES[verb])
        return OK
    chosen = {arg for arg in argv if arg in flags}
    names = [arg for arg in argv if arg not in flags]
    if any(name.startswith("-") for name in names) or (needs_argument and not argv):
        print(USAGES[verb], file=sys.stderr)
        return USAGE
    try:
        main, here = ctx["repo_root"].resolve(), ctx["worktree_root"].resolve()
        project = Project(main=main, here=here, settings=load_settings(main, here))
        return act(project, names, chosen)
    except (LinksError, layout.LayoutError, OSError, UnicodeError, KeyError) as exc:  # KeyError: no zone data
        print(f"orchkit: links {verb}: BROKEN: {exc}", file=sys.stderr)
        return BROKEN


def _refuse(verb: str, name: str, why) -> None:
    print(f"orchkit: links {verb}: {name}: {why}", file=sys.stderr)


def _table_act(project: Project, names: list[str], _flags) -> int:
    if not names:
        pages = (layout.load().files["progress"], ROADMAP)
        names = [str(project.here / page) for page in pages if (project.here / page).is_file()]
        if not names:
            _refuse("table", " and ".join(pages), "neither exists here; name a file")
            return REPORT
    rows, code = [], OK
    for name in names:
        try:
            rows.append(table_row(project, name))
        except (Refused, OSError) as exc:
            _refuse("table", name, exc)
            code = REPORT
    if rows:
        print("\n".join((*HEADER, *rows)))
    return code


def _stamp_act(project: Project, names: list[str], flags) -> int:
    jobs = [(name, False) for name in names]
    if "--all" in flags:
        jobs += [(str(project.here / rel), False) for rel in build_documents(project.here)]
    if "--templates" in flags:
        templates = [project.here / ".specify" / "templates" / f"{name}-template.md" for name in TEMPLATE_NAMES]
        jobs += [(str(path), True) for path in templates if path.is_file()]
    code = OK
    for name, empty in jobs:
        try:
            rel, changed = stamp(project, name, empty=empty)
        except (Refused, OSError) as exc:
            _refuse("stamp", name, exc)
            code = REPORT
            continue
        print(f"{'stamped' if changed else 'unchanged'} {rel}")
    return code


def _check(argv: list[str], ctx: dict) -> int:
    deadline = time.monotonic() + ctx["budget_s"]

    def act(project: Project, names: list[str], _flags) -> int:
        code = OK
        for name in names:
            try:
                for result, line in check_file(project, name, deadline):
                    print(line, flush=True)
                    code = max(code, result)
            except (Refused, OSError) as exc:
                _refuse("check", name, exc)
                code = max(code, REPORT)
        return code

    return _run("check", argv, ctx, act)


def main(argv: list[str], ctx: dict) -> int:
    """`ctx["command"]` is `links <verb>`."""
    verb = ctx["command"].split()[-1]
    if verb == "table":
        return _run(verb, argv, ctx, _table_act, needs_argument=False)
    if verb == "stamp":
        return _run(verb, argv, ctx, _stamp_act, flags=("--all", "--templates"))
    return _check(argv, ctx)
