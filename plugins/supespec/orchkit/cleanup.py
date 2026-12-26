"""Safe clean-up of one merged branch: its worktree and the plan's scratch directories.

`plan_and_apply(cfg, branch, plan, key, apply)` acts only on the worktree whose checked-out branch
is `branch` and on the `scratch_globs` matches, nothing else. Every candidate passes every check,
in order, or is listed `KEEP <path>: <reason>` and left untouched:

  1. confinement: the real path is inside the repo root (scratch) or the repo root / worktrees dir
     (worktree), with no symlink in the way
  2. no tracked change (worktree), or no tracked file inside (scratch)
  3. backup (worktree only): every commit on the branch is on the backup remote
  4. no live process has its cwd or an open file inside, and every /proc entry of this uid is readable
  5. no unfinished supervisor run uses the path as cwd or workspace
  6. no long-job pid file inside names a live process
  7. archive: every untracked and ignored file inside, except `disposable` matches, is copied under
     `<state_dir>/archive/<branch>/` and verified by sha256, with a MANIFEST of path, size, sha256

Removal, only after the archive is verified: the archived files are deleted, then
`git worktree remove <path>` (never forced), then `git worktree prune`. A scratch directory is then
removed inside the repo root. Branch refs are never deleted.

`apply` is True (`--apply` or `[safety.apply] cleanup` on the command line, not the legacy `auto_apply`; the operator's explicit act: skips the count, keeps every check), False (report
only) or None (the post-merge call: report only for the first `dry_run_merges` merges counted in
`post-merge.json`, then apply only when `[safety.apply] cleanup` is on; the legacy `cleanup.auto_apply` maps to it). An unreadable counter means report only and
code 2. Codes: 0 nothing to do or everything applied, 1 something reported (WOULD or KEEP), 2 broken.

The caller holds the `post-merge.json` lock; only `main` (the command line) takes it itself.
"""

import glob
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

from orchkit import BROKEN, OK, REPORT, USAGE, config, paths, progress_sync, statefile

GIT_TIMEOUT_S = 60
NET_TIMEOUT_S = 60
CHUNK = 1024 * 1024
SHOW_SHAS = 8
FINISHED_RUNS = {"done", "stopped-budget", "blocked", "broken", "stopped"}
MANIFEST = "MANIFEST"
SCRATCH_DIR = "scratch"
USAGE_TEXT = ("usage: orchkit cleanup (--branch BRANCH | --all-merged) [--apply] [--plan PLAN] [--key KEY]\n"
              "  --all-merged cleans every merged worktree whose tip reached its remote; it takes no --branch, --plan or --key")


def clock() -> float:
    return time.monotonic()


class GitError(Exception):
    """A git command could not run or failed where its failure means the plan cannot go on."""


class Lines(list):
    """The printed lines; `out_of_budget` is True when the budget ended the run before it finished."""

    out_of_budget = False


class _Keep(Exception):
    """A candidate failed a check; the message is the reason."""


def _printable(text: str) -> str:
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


def _human(count: int) -> str:
    size = float(count)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)}{unit}" if unit == "B" else f"{size:.1f}{unit}"
        size /= 1024
    return f"{count}B"


def _absolute(value, base: Path) -> Path:
    p = Path(value)
    return p if p.is_absolute() else base / p


def _under(target: str, forms) -> bool:
    if target.endswith(" (deleted)"):
        target = target[: -len(" (deleted)")]
    return any(target == form or target.startswith(form.rstrip("/") + "/") for form in forms)


def _forms(path) -> list[str]:
    return sorted({os.path.abspath(path), os.path.realpath(path)})


def _glob_regex(pattern: str):
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out))


def sha256_file(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(CHUNK)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def copy_file(src, dst) -> None:
    """Copy one file next to its destination, then move it into place; the temp never survives a failure."""
    os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
    tmp = f"{dst}.part{os.getpid()}"
    try:
        with open(src, "rb") as reader, open(tmp, "wb") as writer:
            while True:
                block = reader.read(CHUNK)
                if not block:
                    break
                writer.write(block)
            writer.flush()
            os.fsync(writer.fileno())
        try:
            shutil.copystat(src, tmp)
        except OSError:
            pass
        os.replace(tmp, dst)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _run_git(args, cwd, timeout=GIT_TIMEOUT_S, binary=False):
    """(exit code, stdout, stderr text); exit code None for a run that timed out. GitError if git cannot start."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        proc = subprocess.run(
            ["git", *args], cwd=str(cwd), stdin=subprocess.DEVNULL, capture_output=True,
            timeout=timeout, check=False, env=env,
        )
    except subprocess.TimeoutExpired:
        return None, b"" if binary else "", "timed out"
    except (OSError, ValueError) as exc:
        raise GitError(f"cannot run git: {exc}") from exc
    err = proc.stderr.decode("utf-8", "replace").strip()
    out = proc.stdout if binary else proc.stdout.decode("utf-8", "replace")
    return proc.returncode, out, err


def _tail(text: str) -> str:
    rows = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return " | ".join(rows[-3:]) or "no message"


def _tree_size(path) -> int:
    total = 0
    try:
        if not os.path.isdir(path) or os.path.islink(path):
            return os.lstat(path).st_size
    except OSError:
        return 0
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        for name in filenames + dirnames:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                pass
    return total


class _Job:
    def __init__(self, cfg, branch: str, apply, budget_s=None):
        self.cfg = cfg
        self.branch = branch
        self.apply = apply
        sec = cfg["cleanup"]
        self.remote = sec["remote"]
        self.push_unbacked = sec["push_unbacked"]
        self.max_bytes = sec["archive_max_mb"] * 1024 * 1024
        self.disposable = [_glob_regex(p) for p in sec["disposable"]]
        # The project root (the main checkout), even from a worktree: a worktree cannot remove itself.
        base = getattr(cfg, "config_dir", None)
        self.cwd = Path(base) if base else paths.repo_root()
        self.state_dir = _absolute(cfg["project"]["state_dir"], self.cwd)
        self.worktrees = _absolute(cfg["project"]["worktrees"], self.cwd)
        self.record_file = self.state_dir / "post-merge.json"
        self.lines: list[str] = []
        self.broken = False
        self.do_apply = apply is True
        self.counting = False
        self.reached_merge = False
        self.out_of_budget = False
        self.fetched = False
        self.stale_remote_refs: list[str] = []
        self.root = self.cwd
        self.entries: list[dict] = []
        self.pidfiles: list[str] | None = None
        self.skipped: list[str] = []
        self.deadline = None if budget_s is None else clock() + budget_s

    # --- output -------------------------------------------------------------
    def say(self, text: str) -> None:
        self.lines.append(text)

    def keep(self, path, reason: str) -> None:
        self.say(f"KEEP {path}: {reason}")

    def fail(self, text: str) -> None:
        self.broken = True
        self.say(f"BROKEN {text}")

    # --- git ----------------------------------------------------------------
    def git(self, *args, cwd=None, timeout=GIT_TIMEOUT_S, binary=False):
        if self.deadline is not None:
            left = self.deadline - clock()
            if left <= 0:
                self.out_of_budget = True
                raise _Keep("budget used up before git could be asked again; nothing more was run, rerun to continue")
            timeout = min(timeout, left)
        return _run_git(list(args), cwd or self.cwd, timeout, binary)

    def git_ok(self, *args) -> str:
        code, out, err = self.git(*args)
        if code != 0:
            raise GitError(f"git {args[0]} failed: {_tail(err or out)}")
        return out

    # --- mode ---------------------------------------------------------------
    def decide_mode(self) -> None:
        if self.apply is not None:
            return
        self.do_apply = False
        try:
            data = statefile.load(self.record_file)
            reports = data.get("cleanup_reports", [])
            if not isinstance(reports, list):
                raise statefile.StateCorrupt(f"{self.record_file}: cleanup_reports is not a list")
        except statefile.StateCorrupt as exc:
            self.fail(f"{' '.join(str(exc).split())}: report only, the count is unknown")
            return
        limit = self.cfg["cleanup"]["dry_run_merges"]
        self.counting = len(reports) < limit or self.branch in reports
        self.do_apply = config.apply_enabled(self.cfg, "cleanup") and not self.counting

    def record_report(self) -> None:
        if not self.counting or self.broken or not self.reached_merge:
            return
        data = statefile.load(self.record_file)
        reports = data.get("cleanup_reports", [])
        if self.branch in reports:
            return
        data["cleanup_reports"] = list(reports) + [self.branch]
        statefile.save(self.record_file, data)

    # --- the plan -----------------------------------------------------------
    def run(self) -> None:
        branch = self.branch
        if not branch or branch.startswith("-") or any(ord(c) < 32 for c in branch):
            self.fail(f"invalid branch name {branch!r}")
            return
        if self.remote.startswith("-") or not self.remote:
            self.fail(f"invalid remote name {self.remote!r}")
            return
        self.decide_mode()
        top = self.git_ok("rev-parse", "--show-toplevel").strip()
        self.root = Path(os.path.realpath(top))
        integration = self.cfg["project"]["integration_branch"]
        if branch == integration:
            self.keep(self.root, f"{branch} is the integration branch")
            return
        code, _, _ = self.git("rev-parse", "--verify", "-q", f"refs/heads/{branch}")
        if code != 0:
            self.keep(self.root, f"branch {branch} not found")
            return
        code, _, _ = self.git("rev-parse", "--verify", "-q", f"refs/heads/{integration}")
        if code != 0 and code != 1:  # a timeout (None) or a git failure is not "no such branch"
            raise GitError(f"cannot test whether integration branch {integration} exists: "
                           f"{'timed out' if code is None else f'git exit {code}'}")
        if code == 1:  # no fallback to origin/<b>: cleanup deletes, so it needs the local branch
            raise GitError(f'integration branch "{integration}" has no local branch; run: '
                           f"git branch {integration} origin/{integration} "
                           "(integration_branch cannot name a remote ref for cleanup)")
        self.entries = self.list_worktrees()
        entry = next((e for e in self.entries if e.get("branch") == f"refs/heads/{branch}"), None)
        scratch = self.scratch_matches()
        merged = self.is_merged(integration)
        self.reached_merge = merged
        if entry is not None:
            if not merged:
                self.keep(entry["path"], "not merged")
            elif entry is self.entries[0]:
                self.keep(entry["path"], "main worktree")
            else:
                self.candidate(entry["path"], lambda: self.worktree(entry))
        for path in scratch:
            if not merged:
                self.keep(path, "not merged")
            else:
                self.candidate(path, lambda path=path: self.scratch(path))

    def candidate(self, path, action) -> None:
        try:
            action()
        except _Keep as exc:
            self.keep(path, str(exc))
        except GitError as exc:
            self.fail(f"{path}: {exc}")
        except Exception as exc:
            self.fail(f"{path}: {type(exc).__name__}: {' '.join(str(exc).split())}")

    def is_merged(self, integration: str) -> bool:
        code, _, err = self.git("merge-base", "--is-ancestor", f"refs/heads/{self.branch}",
                                f"refs/heads/{integration}")
        if code == 0 or code == 1 and progress_sync.only_copies(self.root, self.branch, f"refs/heads/{integration}"):
            return True
        if code == 1:
            return False
        raise GitError(f"cannot test whether {self.branch} is merged into {integration}: {_tail(err)}")

    def list_worktrees(self) -> list[dict]:
        entries, cur = [], None
        for raw in self.git_ok("worktree", "list", "--porcelain").splitlines():
            if not raw.strip():
                cur = None
                continue
            word, _, rest = raw.partition(" ")
            if word == "worktree":
                cur = {"path": rest}
                entries.append(cur)
            elif cur is not None:
                cur[word] = rest
        return entries

    def scratch_matches(self) -> list[str]:
        found: list[str] = []
        for pattern in self.cfg["cleanup"]["scratch_globs"]:
            if "{plan}" in pattern or "{key}" in pattern:
                continue
            for hit in glob.glob(pattern, root_dir=str(self.root), recursive=True):
                found.append(os.path.join(str(self.root), hit))
        found = sorted(set(os.path.normpath(p) for p in found))
        kept: list[str] = []
        for p in found:
            if not any(p.startswith(k.rstrip("/") + "/") for k in found if k != p):
                kept.append(p)
        return kept

    # --- check 1 ------------------------------------------------------------
    def confine(self, path, roots) -> str:
        """The real path of `path`, or _Keep when a symlink is in the way or it is outside every root."""
        lexical = os.path.abspath(path)
        real = os.path.realpath(path)
        root_forms = [(r, f) for r in roots for f in _forms(r)]
        for _root, form in root_forms:
            if lexical.startswith(form.rstrip("/") + "/"):
                walk = form
                for part in lexical[len(form):].strip("/").split("/"):
                    walk = os.path.join(walk, part)
                    if os.path.islink(walk):
                        raise _Keep(f"symlink in the path: {walk}")
                break
        else:
            if real != lexical:
                raise _Keep("symlink in the path, which is not under the repo root or the worktrees directory")
        inside = any(
            real != r_real and real.startswith(r_real.rstrip("/") + "/")
            for r_real in (os.path.realpath(r) for r in roots)
        )
        if not inside:
            raise _Keep(f"outside the repo root and the worktrees directory: {real}")
        root_real = os.path.realpath(self.root)
        if real == root_real or root_real.startswith(real.rstrip("/") + "/"):
            raise _Keep("holds the repo root")
        return real

    # --- checks 2 and 3 -----------------------------------------------------
    def tracked_clean(self, path) -> None:
        code, out, err = self.git("-C", str(path), "status", "--porcelain", "--untracked-files=no")
        if code != 0:
            raise _Keep(f"git status failed: {_tail(err)}")
        if out.strip():
            rows = [ln for ln in out.splitlines() if ln.strip()]
            raise _Keep(f"tracked change: {'; '.join(r.strip() for r in rows[:3])}")
        self.hidden_clean(path)

    def hidden_clean(self, path) -> None:
        """`git status` is silent about a skip-worktree (`S`) or assume-unchanged (lower-case) file: compare each
        one that is on disk with its index entry. An absent one, as in a sparse checkout, holds no edit."""
        code, out, err = self.git("-C", str(path), "ls-files", "-z", "-v", "-s", binary=True)
        if code != 0:
            raise _Keep(f"git ls-files failed: {_tail(err)}")
        for row in out.split(b"\0"):
            meta, _, raw = row.partition(b"\t")
            if not (meta[:1] == b"S" or meta[:1].islower()):
                continue
            _tag, mode, oid, _stage = meta.decode().split()
            rel = os.fsdecode(raw)
            full = os.path.join(path, rel)
            if not os.path.lexists(full):
                continue
            if mode == "120000":
                code, blob, err = self.git("-C", str(path), "cat-file", "blob", oid, binary=True)
                same = code == 0 and os.path.islink(full) and os.fsencode(os.readlink(full)) == blob
            else:
                code, now, err = self.git("-C", str(path), "hash-object", "--", rel)
                same = code == 0 and not os.path.islink(full) and now.strip() == oid
            if not same:
                raise _Keep(f"tracked change hidden from git status: {rel}")

    def unbacked(self) -> list[str]:
        if not self.fetched:
            self.fetch()
        skip = [f"--exclude={name}" for name in self.stale_remote_refs]  # refs the remote no longer has
        code, out, err = self.git("rev-list", f"refs/heads/{self.branch}", "--not", *skip, f"--remotes={self.remote}")
        if code != 0:
            raise _Keep(f"cannot verify backup: git rev-list failed: {_tail(err)}")
        # a page sync commit is a copy of the branch of record: nothing is lost with it
        return progress_sync.copied(self.root, out.split(), f"refs/heads/{self.cfg['project']['integration_branch']}")

    def fetch(self) -> None:
        # Report-only mode never deletes a remote-tracking ref: it fetches without --prune and asks the remote
        # which refs `git remote prune` would drop, so those do not count as a backup.
        prune = ["--prune"] if self.do_apply else []
        code, out, err = self.git("fetch", *prune, self.remote, timeout=NET_TIMEOUT_S)
        if code != 0:
            self.fetched = False
            raise _Keep(f"cannot verify backup: git fetch {self.remote} failed: {_tail(err or out)}")
        self.stale_remote_refs = []
        if not self.do_apply:
            code, out, err = self.git("remote", "prune", "--dry-run", self.remote, timeout=NET_TIMEOUT_S)
            if code != 0:
                self.fetched = False
                raise _Keep(f"cannot verify backup: git remote prune --dry-run {self.remote} failed: {_tail(err or out)}")
            self.stale_remote_refs = [ln.split("[would prune]", 1)[1].strip() for ln in out.splitlines() if "[would prune]" in ln]
        self.fetched = True

    def backup(self) -> None:
        shas = self.unbacked()
        if not shas:
            return
        listed = ", ".join(s[:12] for s in shas[:SHOW_SHAS]) + (" ..." if len(shas) > SHOW_SHAS else "")
        what = f"{len(shas)} commit(s) not on {self.remote}: {listed}"
        if not self.push_unbacked:
            raise _Keep(what)
        if not self.do_apply:
            self.say(f"WOULD PUSH {self.remote} {self.branch}: {what}")
            return
        refspec = f"refs/heads/{self.branch}:refs/heads/{self.branch}"  # a name like +x is never a force
        code, out, err = self.git("push", self.remote, refspec, timeout=NET_TIMEOUT_S)
        if code != 0:
            raise _Keep(f"push rejected: git push {self.remote} {self.branch} failed: {_tail(err or out)}")
        self.say(f"PUSHED {self.remote} {self.branch}")
        self.fetched = False
        self.fetch()
        again = self.unbacked()
        if again:
            raise _Keep(f"{len(again)} commit(s) still not on {self.remote} after the push")

    # --- check 4 ------------------------------------------------------------
    def no_live_process(self, path) -> None:
        forms = _forms(path)
        hits: list[str] = []
        unreadable: list[str] = []
        try:
            here = os.getcwd()
        except OSError:
            here = None
        if here and _under(here, forms):
            hits.append(f"live process {os.getpid()} (orchkit): cwd inside")
        root = paths.proc_dir()
        try:
            names = sorted((n for n in os.listdir(root) if n.isdigit()), key=int)
        except OSError as exc:
            raise _Keep(f"cannot verify liveness: {root} unreadable: {exc}") from exc
        me = paths.uid()
        for name in names:
            entry = root / name
            try:
                if entry.stat().st_uid != me:
                    continue
            except OSError:
                continue
            found = self.scan_entry(entry, forms)
            if found == "unreadable":
                unreadable.append(name)
            else:
                hits.extend(found)
        if hits:
            more = f" (+{len(hits) - 1} more)" if len(hits) > 1 else ""
            raise _Keep(hits[0] + more)
        if unreadable:
            raise _Keep(f"cannot verify liveness: /proc entry {unreadable[0]} of this user is unreadable")

    @staticmethod
    def is_zombie(entry: Path) -> bool:
        """A zombie holds no cwd and no files; the kernel refuses to show them, which is not unreadable."""
        try:
            text = (entry / "stat").read_text(errors="replace")
            return text.rsplit(")", 1)[1].split()[0] == "Z"
        except (OSError, IndexError):
            return False

    def scan_entry(self, entry: Path, forms):
        try:
            comm = (entry / "comm").read_text(errors="replace").strip() or "?"
        except OSError:
            comm = "?"
        out: list[str] = []
        pid = entry.name
        try:
            cwd = os.readlink(entry / "cwd")
        except (FileNotFoundError, ProcessLookupError):
            cwd = None
        except OSError:
            return [] if self.is_zombie(entry) else "unreadable"
        if cwd and _under(cwd, forms):
            out.append(f"live process {pid} ({comm}): cwd inside")
        try:
            fds = os.listdir(entry / "fd")
        except (FileNotFoundError, ProcessLookupError, NotADirectoryError):
            fds = []
        except OSError:
            return [] if self.is_zombie(entry) else "unreadable"
        for fd in fds:
            try:
                target = os.readlink(entry / "fd" / fd)
            except OSError:
                continue
            if _under(target, forms):
                out.append(f"live process {pid} ({comm}): open file inside")
                break
        return out

    # --- check 5 ------------------------------------------------------------
    def no_unfinished_run(self, path) -> None:
        forms = _forms(path)
        try:
            data = statefile.load(self.state_dir / "runs.json")
        except statefile.StateCorrupt as exc:
            raise _Keep(f"cannot verify supervisor runs: {' '.join(str(exc).split())}") from exc
        runs = data.get("runs", [])
        if isinstance(runs, dict):
            runs = list(runs.values())
        if not isinstance(runs, list):
            raise _Keep("cannot verify supervisor runs: runs.json has no list of runs")
        for rec in runs:
            if not isinstance(rec, dict):
                continue
            status = rec.get("status")
            if isinstance(status, str) and status in FINISHED_RUNS:
                continue
            for field in ("cwd", "workspace"):
                where = rec.get(field)
                if not isinstance(where, str) or not where:
                    continue
                joined = where if os.path.isabs(where) else os.path.join(str(self.root), where)
                if _under(os.path.abspath(joined), forms) or _under(os.path.realpath(joined), forms):
                    label = f"{rec.get('name', '?')}-{rec.get('n', 0)}"
                    raise _Keep(f"unfinished run {label} (status {status!r}) uses it as {field}")

    # --- check 6 ------------------------------------------------------------
    def no_live_pidfile(self, path) -> None:
        if self.pidfiles is None:
            found: list[str] = []
            for pattern in self.cfg["sweep"]["long_jobs"]:
                for hit in glob.glob(pattern, root_dir=str(self.cwd), recursive=True):
                    found.append(os.path.join(str(self.cwd), hit))
            self.pidfiles = sorted(set(found))
        forms = _forms(path)
        for pidfile in self.pidfiles:
            if (_under(os.path.abspath(pidfile), forms) or _under(os.path.realpath(pidfile), forms)) \
                    and paths.pidfile_alive(pidfile):
                raise _Keep(f"live pid file {pidfile}")

    # --- check 7 ------------------------------------------------------------
    def is_disposable(self, rel: str) -> bool:
        return any(rx.fullmatch(rel) for rx in self.disposable)

    def classify(self, base, rel: str, real_base: str):
        """(kind, size) of one entry to archive, or _Keep when it cannot be archived safely."""
        full = os.path.join(base, rel)
        try:
            st = os.lstat(full)
        except OSError as exc:
            raise _Keep(f"cannot read {rel}: {exc}") from exc
        if stat.S_ISLNK(st.st_mode):
            real = os.path.realpath(full)
            if not (real == real_base or real.startswith(real_base.rstrip("/") + "/")):
                raise _Keep(f"symlink {rel} leaves the path")
            return "link", 0
        if not stat.S_ISREG(st.st_mode):
            raise _Keep(f"special file {rel}")
        try:
            with open(full, "rb"):
                pass
        except OSError as exc:
            raise _Keep(f"cannot read {rel}: {exc}") from exc
        return "file", st.st_size

    def finish_collect(self, base, rels, real_base) -> list[tuple]:
        items, total = [], 0
        self.skipped = []
        for rel in sorted(rels):
            if rel == MANIFEST:
                raise _Keep(f"archive conflict: a file named {MANIFEST}")
            if self.is_disposable(rel):
                self.skipped.append(rel)
                continue
            kind, size = self.classify(base, rel, real_base)
            total += size
            items.append((rel, kind, size))
        if total > self.max_bytes:
            raise _Keep(f"archive too large: {_human(total)} over the {self.cfg['cleanup']['archive_max_mb']} MB limit")
        return items

    def collect_worktree(self, path) -> list[tuple]:
        code, out, err = self.git("-C", str(path), "ls-files", "-z", "--others", binary=True)
        if code != 0:
            raise _Keep(f"git ls-files failed: {_tail(err)}")
        rels = []
        for raw in out.split(b"\0"):
            if not raw:
                continue
            rel = os.fsdecode(raw)
            if rel.endswith("/"):
                raise _Keep(f"nested repository {rel}")
            rels.append(rel)
        return self.finish_collect(str(path), rels, os.path.realpath(path))

    def collect_scratch(self, path) -> list[tuple]:
        if not os.path.isdir(path):
            return self.finish_collect(os.path.dirname(path), [os.path.basename(path)], os.path.realpath(path))
        rels, errors = [], []
        for dirpath, dirnames, filenames in os.walk(path, followlinks=False, onerror=errors.append):
            if ".git" in dirnames or ".git" in filenames:
                raise _Keep(f"nested repository {os.path.relpath(dirpath, path)}")
            for name in filenames + [d for d in dirnames if os.path.islink(os.path.join(dirpath, d))]:
                rels.append(os.path.relpath(os.path.join(dirpath, name), path))
        if errors:
            raise _Keep(f"cannot read {errors[0].filename}: {errors[0]}")
        return self.finish_collect(str(path), rels, os.path.realpath(path))

    def archive(self, arc_root: Path, base, items) -> str | None:
        """Copy and verify every item; returns the reason it failed, or None. Writes the MANIFEST last."""
        rows = []
        for rel, kind, _size in items:
            src = os.path.join(base, rel)
            dst = os.path.join(arc_root, rel)
            try:
                os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
                if kind == "link":
                    target = os.readlink(src)
                    if os.path.lexists(dst):
                        if not (os.path.islink(dst) and os.readlink(dst) == target):
                            return f"archive conflict: {dst} exists with different content"
                    else:
                        os.symlink(target, dst)
                    rows.append((rel, 0, hashlib.sha256(os.fsencode(target)).hexdigest()))
                    continue
                digest = sha256_file(src)
                size = os.stat(src).st_size
                if os.path.lexists(dst):
                    if os.path.islink(dst) or not os.path.isfile(dst) or sha256_file(dst) != digest:
                        return f"archive conflict: {dst} exists with different content"
                else:
                    copy_file(src, dst)
                    if sha256_file(dst) != digest:
                        try:
                            os.unlink(dst)
                        except OSError:
                            pass
                        return f"archive copy of {rel} does not match its sha256"
                rows.append((rel, size, digest))
            except OSError as exc:
                return f"archive failed on {rel}: {exc}"
        try:
            os.makedirs(arc_root, mode=0o700, exist_ok=True)
            tmp = os.path.join(arc_root, f".{MANIFEST}.part{os.getpid()}")
            with open(tmp, "wb") as fh:
                for rel, size, digest in rows:
                    fh.write(os.fsencode(rel) + f"\t{size}\t{digest}\n".encode())
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, os.path.join(arc_root, MANIFEST))
        except OSError as exc:
            return f"archive failed writing the {MANIFEST}: {exc}"
        return None

    def archive_and_clear(self, arc_root: Path, base, items) -> None:
        reason = self.archive(arc_root, base, items)
        if reason:
            raise _Keep(reason)
        if items:
            self.say(f"ARCHIVED {len(items)} files ({_human(sum(i[2] for i in items))}) to {arc_root}")
        for rel, _kind, _size in items:
            try:
                os.unlink(os.path.join(base, rel))
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise _Keep(f"cannot delete archived file {rel}: {exc}") from exc

    def clear_disposable(self, base) -> None:
        """Delete the untracked disposable files, which are not archived; git would refuse to remove the
        worktree while a non-ignored one is left (it is never forced)."""
        for rel in self.skipped:
            try:
                os.unlink(os.path.join(base, rel))
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise _Keep(f"cannot delete disposable file {rel} (the rest is already archived): {exc}") from exc

    # --- the two kinds of candidate ----------------------------------------
    def common_checks(self, path) -> None:
        self.no_live_process(path)
        self.no_unfinished_run(path)
        self.no_live_pidfile(path)

    def worktree(self, entry: dict) -> None:
        path = entry["path"]
        self.confine(path, [self.root, self.worktrees])
        if "locked" in entry:
            raise _Keep("worktree is locked")
        if not os.path.isdir(path):
            raise _Keep("path is missing (prunable)")
        self.tracked_clean(path)
        self.backup()
        self.common_checks(path)
        items = self.collect_worktree(path)
        size = _tree_size(path)
        if not self.do_apply:
            self.say(f"WOULD REMOVE {path} {_human(size)}")
            return
        self.archive_and_clear(self.state_dir / "archive" / self.branch, path, items)
        self.clear_disposable(path)
        code, out, err = self.git("worktree", "remove", str(path))
        if code != 0:
            raise _Keep(f"git refused to remove the worktree (its archived files are already in the archive): "
                        f"{_tail(err or out)}")
        code, out, err = self.git("worktree", "prune")
        if code != 0:
            self.say(f"WARN git worktree prune failed: {_tail(err or out)}")
        self.say(f"REMOVED {path} {_human(size)}")

    def protected(self):
        guard = [(self.root / ".git", "the git directory"), (self.state_dir, "the state directory"),
                 (self.worktrees, "the worktrees directory")]
        guard += [(e["path"], "a worktree") for e in self.entries]
        return guard

    def scratch(self, path) -> None:
        real = self.confine(path, [self.root])
        if os.path.realpath(self.root) == real:
            raise _Keep("is the repo root")
        for other, label in self.protected():
            other_real = os.path.realpath(other)
            if real == other_real:
                raise _Keep(f"is {label}")
            if other_real.startswith(real.rstrip("/") + "/"):
                raise _Keep(f"holds {label}")
            if other_real != os.path.realpath(self.root) and real.startswith(other_real.rstrip("/") + "/"):
                raise _Keep(f"inside {label}")
        code, out, err = self.git("ls-files", "-z", "--", str(path), cwd=self.root)
        if code != 0:
            raise _Keep(f"git ls-files failed: {_tail(err)}")
        if out.strip("\0"):
            raise _Keep("holds tracked files")
        self.common_checks(path)
        items = self.collect_scratch(path)
        size = _tree_size(path)
        if not self.do_apply:
            self.say(f"WOULD REMOVE {path} {_human(size)}")
            return
        rel_root = os.path.relpath(real, os.path.realpath(self.root))
        arc_root = self.state_dir / "archive" / self.branch / SCRATCH_DIR / rel_root
        base = str(path) if os.path.isdir(path) else os.path.dirname(path)
        self.archive_and_clear(arc_root, base, items)
        self.confine(path, [self.root])  # nothing was swapped for a link while archiving
        try:
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            elif os.path.lexists(path):
                os.unlink(path)
        except OSError as exc:
            raise _Keep(f"cannot remove (its files are already in the archive): {exc}") from exc
        self.say(f"REMOVED {path} {_human(size)}")


def plan_and_apply(cfg, branch, plan, key, apply, budget_s=None):
    """(lines, code) for one branch; see the module doc. Never raises for a bad repo, state or path.

    `budget_s` (optional) bounds the whole run: each git call gets at most what is left, and a run
    with nothing left is reported as KEEP.
    """
    cfg = config.fill(cfg, plan=None if plan is None else glob.escape(str(plan)),
                      key=None if key is None else glob.escape(str(key)))
    job = _Job(cfg, branch, apply, budget_s)
    try:
        job.run()
        job.record_report()
    except _Keep as exc:
        job.keep(job.root, str(exc))
    except GitError as exc:
        job.fail(str(exc))
    except (statefile.StateCorrupt, OSError) as exc:
        job.fail(f"{type(exc).__name__}: {' '.join(str(exc).split())}")
    except Exception as exc:
        job.fail(f"{type(exc).__name__}: {' '.join(str(exc).split())}")
    lines = Lines(_printable(ln) for ln in job.lines)
    lines.out_of_budget = job.out_of_budget
    if job.broken:
        return lines, BROKEN
    if any(ln.startswith(("KEEP ", "WOULD ")) for ln in lines):
        return lines, REPORT
    if not lines:
        lines = [f"nothing to clean up for {branch}"]
    return lines, OK


def _candidates(cfg) -> tuple[list[tuple[str, str | None]], list[str]]:
    """((branch, "locked" or None) for every linked worktree on a branch, the paths of the linked worktrees with no
    branch (a detached HEAD)); the main worktree and the integration branch are never listed."""
    base = getattr(cfg, "config_dir", None)
    cwd = Path(base) if base else paths.repo_root()
    code, out, err = _run_git(["worktree", "list", "--porcelain"], cwd)
    if code != 0:
        raise GitError(f"git worktree list failed: {_tail(err or out)}")
    entries, cur = [], None
    for raw in out.splitlines():
        if not raw.strip():
            cur = None
            continue
        word, _, rest = raw.partition(" ")
        if word == "worktree":
            cur = {"path": rest}
            entries.append(cur)
        elif cur is not None:
            cur[word] = rest
    integration = cfg["project"]["integration_branch"]
    found, detached = [], []
    for entry in entries[1:]:
        ref = entry.get("branch", "")
        if not ref:
            detached.append(entry["path"])  # a detached HEAD has no branch to merge: kept, and named
            continue
        if not ref.startswith("refs/heads/") or ref == f"refs/heads/{integration}":
            continue
        found.append((ref[len("refs/heads/"):], "locked" if "locked" in entry else None))
    return found, detached


def _upstream_remote(cfg, branch: str) -> str:
    """The branch's upstream remote when its tip reached it; _Keep with the reason when it cannot be told."""
    cwd = getattr(cfg, "config_dir", None) or paths.repo_root()
    integration = cfg["project"]["integration_branch"]
    code, out, err = _run_git(["remote"], cwd)
    if code != 0:
        raise GitError(f"git remote failed: {_tail(err or out)}")
    remotes = out.split()
    if not remotes:
        raise _Keep("no remote configured")
    code, out, _ = _run_git(["config", "--get", f"branch.{branch}.remote"], cwd)
    remote = out.strip()
    if code != 0 or remote not in remotes:
        raise _Keep("no upstream remote")
    tip = progress_sync.base_tip(cwd, f"refs/heads/{branch}", f"refs/heads/{integration}")
    if not tip:
        raise _Keep(f"branch {branch} not found")
    code, _, _ = _run_git(["merge-base", "--is-ancestor", tip, f"refs/remotes/{remote}/{integration}"], cwd)
    if code == 0:
        return remote
    theirs = _run_git(["rev-parse", "--verify", "-q", f"refs/remotes/{remote}/{branch}"], cwd)[1].strip()
    if theirs and progress_sync.base_tip(cwd, theirs, f"refs/heads/{integration}") == tip:
        return remote
    raise _Keep(f"tip has not reached its remote {remote}")


def _all_merged(cfg, apply, budget_s):
    """(lines, code): each linked worktree run through the per-branch checks of `plan_and_apply`."""
    lines, code = [], OK
    started = clock()
    try:
        found, detached = _candidates(cfg)
    except GitError as exc:
        return [f"BROKEN {exc}"], BROKEN
    for path in detached:
        lines.append(_printable(f"kept {path}: detached HEAD (no branch)"))
        code = max(code, REPORT)
    for branch, locked in found:
        if locked:
            lines.append(f"kept {branch}: {locked}")
            code = max(code, REPORT)
            continue
        try:
            remote = _upstream_remote(cfg, branch)
        except _Keep as exc:
            lines.append(_printable(f"kept {branch}: {exc}"))
            code = max(code, REPORT)
            continue
        except GitError as exc:
            lines.append(_printable(f"BROKEN {branch}: {exc}"))
            code = BROKEN
            continue
        one = config.fill(cfg)
        one["cleanup"]["remote"] = remote
        one["cleanup"]["scratch_globs"] = []  # one line per worktree; scratch belongs to the per-branch command
        left = None if budget_s is None else budget_s - (clock() - started)
        if left is not None and left <= 0:
            lines.append(f"kept {branch}: budget used up before it was reached; rerun to continue")
            code = max(code, REPORT)
            continue
        got, got_code = plan_and_apply(one, branch, None, None, apply, left)
        for ln in got:
            if ln.startswith("KEEP "):
                ln = f"kept {branch}: {ln.partition(': ')[2]}"
            lines.append(ln)
        if got_code == BROKEN:
            code = BROKEN
        elif got_code == REPORT and code != BROKEN:
            code = REPORT
    return lines, code


def _parse(argv: list[str]) -> dict:
    args = {"branch": None, "plan": None, "key": None, "apply": False, "all_merged": False}
    values = {"--branch": "branch", "--plan": "plan", "--key": "key"}
    i = 0
    while i < len(argv):
        arg = argv[i]
        name, eq, inline = arg.partition("=")
        if arg == "--apply":
            args["apply"] = True
        elif arg == "--all-merged":
            args["all_merged"] = True
        elif name in values:
            if eq:
                value = inline
            elif i + 1 < len(argv):
                i += 1
                value = argv[i]
            else:
                raise ValueError(f"{name} needs a value")
            if not value and name in ("--plan", "--key"):
                raise ValueError(f"{name} needs a value")  # empty would widen the scratch globs
            args[values[name]] = value
        else:
            raise ValueError(f"unknown argument {arg!r}")
        i += 1
    if args["all_merged"]:
        if args["branch"] is not None or args["plan"] is not None or args["key"] is not None:
            raise ValueError("--all-merged cannot be combined with --branch, --plan or --key")
    elif not args["branch"]:
        raise ValueError("--branch is required")
    return args


def main(argv, ctx) -> int:
    try:
        args = _parse(list(argv))
    except ValueError as exc:
        print(f"orchkit: cleanup: {exc}\n{USAGE_TEXT}", file=sys.stderr)
        return USAGE
    record_file = Path(ctx["state_dir"]) / "post-merge.json"
    try:
        with statefile.locked(record_file, nonblocking=True):
            do_apply = args["apply"] or config.apply_enabled_on_cli(ctx["cfg"], "cleanup")
            if args["all_merged"]:
                lines, code = _all_merged(ctx["cfg"], do_apply, ctx.get("budget_s"))
            else:
                lines, code = plan_and_apply(ctx["cfg"], args["branch"], args["plan"], args["key"],
                                             do_apply, ctx.get("budget_s"))
    except statefile.Busy:
        print("busy: another post-merge or cleanup run holds the lock")
        return REPORT
    for line in lines:
        print(line)
    return code
