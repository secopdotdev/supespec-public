"""`orchkit progress doing`, `claims` and `used`: which session holds a plan, and the command's own record.

A claim is machine state, never committed: `<state_dir>/claims/<ID>.json`, shared by the project's worktrees. It holds
while its process lives; the next reader removes a dead one. Every read and write of claims is under one flock.
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
from pathlib import Path

from orchkit import BROKEN, OK, REPORT, USAGE, layout, parallel, paths, progress_index as pi, progress_read as pr, progress_scope, progress_sources
from orchkit import progress_write, roots

FIELDS = ("plan", "branch", "worktree", "pid", "ticks", "session", "ts")
HANDOFFS = layout.place(layout.load(), "handoff")
ORIGIN_TIMEOUT_S = 3


def _session() -> str:
    return os.environ.get("CLAUDE_CODE_SESSION_ID", "")


def _pid() -> int:
    raw = os.environ.get("CLAUDE_PID", "")
    return int(raw) if raw.isdigit() and int(raw) > 0 else os.getppid()


def _ticks(pid: int) -> int:
    try:
        return paths.start_ticks(pid)
    except (OSError, ValueError, IndexError):
        return 0


def _mine(claim: dict) -> bool:
    """The same session; without a session ID on either side, the same process."""
    session = _session()
    if session and claim["session"]:
        return claim["session"] == session
    pid = _pid()
    return claim["pid"] == pid and claim["ticks"] == _ticks(pid)


def _folder(ctx: dict) -> Path:
    return Path(ctx["state_dir"]) / "claims"


def _guard(ctx: dict):
    return parallel._guard(Path(ctx["state_dir"]) / "claims.lock")


def _fields(data: dict) -> dict:
    """A claim's fields; `took` (the branches of the dead claims it took over) only when it has them, `remote` and
    `starter` (what the session was when it claimed) only when they were seen."""
    claim = {key: data[key] for key in FIELDS}
    if took := data.get("took"):
        claim["took"] = [str(name) for name in took]
    claim.update((key, data[key] is True) for key in ("remote", "starter") if key in data)
    return claim


def _kind(session: str, pid: int) -> dict:
    """What `super tick` needs to know of this session once it is dead and its record is gone."""
    from orchkit import foreman_records, gate  # gate imports modules that import this one

    record = foreman_records.read().get(session)
    kind = {"remote": foreman_records.by_phone(record)} if record else {}
    if gate.launched(pid):
        kind["starter"] = True
    return kind


def _read(ctx: dict) -> dict[str, dict]:
    """Live claims by ID. A dead one is moved to `<ID>.dead` for whoever takes the plan over; an unreadable one is
    removed. The caller holds the guard."""
    out = {}
    for path in sorted(_folder(ctx).glob("*.json")):
        try:
            claim = json.loads(path.read_text(encoding="utf-8"))
            claim = _fields(claim)
            live = parallel.Claim(claim["session"], int(claim["pid"]), int(claim["ticks"])).live()
        except (OSError, ValueError, KeyError, TypeError):
            path.unlink(missing_ok=True)
            continue
        if live:
            out[path.stem] = claim
        else:
            os.replace(path, path.with_suffix(".dead"))
    return out


def _dead(ctx: dict, ident: str) -> dict | None:
    """The dead claim on this ID that nobody has taken over. The caller holds the guard."""
    try:
        claim = json.loads((_folder(ctx) / f"{ident}.dead").read_text(encoding="utf-8"))
        return _fields(claim)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def dead(ctx: dict) -> dict[str, dict]:
    """{ID: claim} of the dead claims nobody has taken over, an ID claimed again left out. A dead claim stays readable
    here until a session takes it over."""
    if not _folder(ctx).is_dir():
        return {}
    with _guard(ctx):
        live = _read(ctx)  # moves a claim that has just died aside first
        found = {path.stem: _dead(ctx, path.stem) for path in _folder(ctx).glob("*.dead")}
    return {ident: claim for ident, claim in found.items() if claim is not None and ident not in live}


def retire(ctx: dict, ident: str, session: str) -> None:
    """Keep a copy of `session`'s live claim as the dead one, before another session is given its ID: a takeover that
    then fails still finds whose work it is."""
    with _guard(ctx):
        held = _read(ctx).get(ident)
        if held is not None and held["session"] == session:
            tmp = _folder(ctx) / f"{ident}.tmp"
            tmp.write_text(json.dumps(held), encoding="utf-8")
            os.replace(tmp, _folder(ctx) / f"{ident}.dead")


def _left(dead: dict | None) -> list[str]:
    """The branches a dead local claim leaves behind: its own, the one its worktree is on now, and those it had taken
    over. Pushed, they are that claim's work, which the next session takes over."""
    if dead is None:
        return []
    names = [dead["branch"], *dead.get("took", [])]
    if Path(dead["worktree"]).is_dir():
        names.append(_branch(Path(dead["worktree"])))
    return list(dict.fromkeys(names))


def _handoffs(folders: list[str], ident: str) -> list[Path]:
    """Open handoffs for this ID or a task of it, by the header alone."""
    out = []
    for folder in dict.fromkeys(folders):
        for path in sorted(Path(folder, HANDOFFS).glob("*.md")):
            try:
                meta = pi._front_matter(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                continue
            item = meta.get("item", "")
            if meta.get("status") == "open" and ident in (item, item.partition(".")[0]):
                out.append(path)
    return out


def _ask_origin(root: Path) -> dict[str, str] | None:
    """{branch: sha} as `origin` has them now, {} without an `origin`, None when it does not answer."""
    if pr._git(root, "config", "--get", "remote.origin.url")[0] != 0:
        return {}
    try:  # its own session: no terminal to prompt on, and a timeout ends git's transport helpers too
        proc = subprocess.Popen(["git", *pr._GIT_SAFE, "ls-remote", "--heads", "origin"], cwd=str(root),
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env=progress_sources.git_env(), start_new_session=True)
    except OSError:
        return None
    try:
        out = proc.communicate(timeout=ORIGIN_TIMEOUT_S)[0]
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        return None
    if proc.returncode != 0:
        return None
    pairs = (line.partition("\t") for line in out.decode("utf-8", "replace").splitlines())
    return {ref.removeprefix("refs/heads/"): sha for sha, _, ref in pairs}


def _fetched(root: Path) -> dict[str, str]:
    """{branch: sha} of `origin` as last fetched: no network."""
    code, out = pr._git(root, "for-each-ref", "--format=%(objectname) %(refname)", "refs/remotes/origin/")
    pairs = (line.partition(" ") for line in out.splitlines()) if code == 0 else ()
    return {ref.removeprefix("refs/remotes/origin/"): sha for sha, _, ref in pairs if ref != "refs/remotes/origin/HEAD"}


def _pushed(ctx: dict, root: Path, heads: dict[str, str], plan_id: str) -> str | None:
    """The first branch of `origin` that claims the plan: it holds the ID as a whole token, is not merged, and is not
    what a dead local claim left. Returned as it may be printed."""
    if plan_id == "S":
        return None
    main = ctx["cfg"]["project"]["integration_branch"]
    token = re.compile(rf"(?<![A-Za-z0-9]){re.escape(plan_id)}(?![A-Za-z0-9]|\.\d)", re.IGNORECASE)
    skipped = {main, _branch(root), *_left(_dead(ctx, plan_id))}
    names = [name for name in sorted(heads) if name not in skipped and token.search(name)]
    if not names:
        return None
    tips = {heads[main]} if main in heads else set()
    for ref in (f"refs/heads/{main}", f"refs/remotes/origin/{main}"):
        code, out = pr._git(root, "rev-parse", "--verify", "-q", ref)
        if code == 0:
            tips.add(out.strip())

    def within(sha: str, tip: str) -> bool:
        return pr._git(root, "merge-base", "--is-ancestor", sha, tip)[0] == 0

    tips = {tip for tip in tips if not any(within(tip, other) for other in tips - {tip})}  # a stale local tip is out
    for name in names:
        sha = heads[name]  # at a tip: just claimed. A sha not fetched is never an ancestor, so it counts
        if sha in tips or not any(within(sha, tip) for tip in tips):
            # a ref may hold terminal controls and text-direction marks
            return "".join(ch if ch.isprintable() else "?" for ch in name)[:100]
    return None


class Claims:
    """The live claims as one command sees them, read once and only when asked. Nothing is created to read.

    With `root`, `claimed` also counts the fetched branches of `origin`."""

    def __init__(self, ctx: dict, root: Path | None = None):
        self.ctx, self.root, self._seen, self._heads = ctx, root, None, None

    def all(self) -> dict[str, dict]:
        if self._seen is None:
            self._seen = {}
            if _folder(self.ctx).is_dir():
                with _guard(self.ctx):
                    self._seen = _read(self.ctx)
        return self._seen

    def doing(self, ident: str) -> str | None:
        """The branch working on this ID, this session's own included."""
        claim = self.all().get(ident)
        return claim["branch"] if claim else None

    def claimed(self, ident: str) -> bool:
        """Held by another session: the ID itself, or the whole plan a task belongs to."""
        plan_id = ident.partition(".")[0]
        held = [self.all().get(i) for i in (ident, plan_id)]
        if any(claim is not None and not _mine(claim) for claim in held):
            return True
        if self.root is None or any(held):  # this session's own claim: its pushed branch is its own too
            return False
        if self._heads is None:
            self._heads = _fetched(self.root)
        return _pushed(self.ctx, self.root, self._heads, plan_id) is not None


def _busy(ident: str, claim: dict) -> pr._Stop:
    return pr._Stop(REPORT, f"BUSY {ident} claimed by {claim['branch']} (pid {claim['pid']})")


def _branch(root: Path) -> str:
    # Not `--short`, which prints `heads/main` when a tag has the branch's name.
    for args in (("symbolic-ref", "-q", "HEAD"), ("rev-parse", "--short", "HEAD")):
        code, out = progress_sources._git(root, *pr._GIT_SAFE, *args)
        if code == 0 and out.strip():
            return out.strip().removeprefix("refs/heads/")
    return "detached"


def _claim(ctx: dict, root: Path, ident: str) -> dict | None:
    """Claims the ID, or stops. Returns the dead claim it takes over, if there is one."""
    pid = _pid()
    if not os.environ.get("CLAUDE_PID", "").isdigit():
        print(f"orchkit: progress: doing: CLAUDE_PID is not set; the claim on {ident} ends with the process that called "
              "this command, so another session can then take it", file=sys.stderr)
    claim = {"plan": ident, "branch": _branch(root), "worktree": str(root), "pid": pid, "ticks": _ticks(pid),
             "session": _session(), "ts": paths.now()}
    claim.update(_kind(claim["session"], pid))
    folder = _folder(ctx)
    progress_write.make_state(Path(ctx["state_dir"]))
    folder.mkdir(exist_ok=True)
    plan_id = ident.partition(".")[0]
    heads = {} if plan_id == "S" else _ask_origin(root)  # asked before the lock: it may take seconds
    if heads is None:
        print(f"orchkit: progress: doing: no answer from origin; only local claims on {ident} were checked",
              file=sys.stderr)
    with _guard(ctx):
        held = _read(ctx).get(ident)
        if held is not None and not _mine(held):
            raise _busy(ident, held)
        if held is None and (name := _pushed(ctx, root, heads or {}, plan_id)):
            raise pr._Stop(REPORT, f"BUSY {ident} claimed by origin/{name} (pushed branch); "
                                   "delete it if its work is merged")
        dead = _dead(ctx, ident)
        took = [n for n in dict.fromkeys(_left(dead) + (held or {}).get("took", []))
                if n not in (ctx["cfg"]["project"]["integration_branch"], claim["branch"])]
        if took:
            claim["took"] = took
        tmp = folder / f"{ident}.tmp"  # one writer at a time: the guard is held
        tmp.write_text(json.dumps(claim), encoding="utf-8")
        os.replace(tmp, folder / f"{ident}.json")
        return dead


def claim_for(ctx: dict, worktree: Path, ident: str, pid: int, ticks: int, session: str, ours=()) -> bool:
    """Claim `ident` for a session its starter has just started or is about to. False when another live session holds it:
    one that is not `session`, not one of `ours` (earlier sessions of the same job) and not the process `pid`."""
    claim = {"plan": ident, "branch": _branch(worktree), "worktree": str(worktree), "pid": pid, "ticks": ticks,
             "session": session, "ts": paths.now()}
    folder = _folder(ctx)
    progress_write.make_state(Path(ctx["state_dir"]))
    folder.mkdir(exist_ok=True)
    with _guard(ctx):
        held = _read(ctx).get(ident)
        if held is not None:
            if held["session"] != session and held["session"] not in ours and held["pid"] != pid:
                return False
            if held["pid"] == pid:
                return True  # the session's own claim stands as it wrote it
        tmp = folder / f"{ident}.tmp"
        tmp.write_text(json.dumps(claim), encoding="utf-8")
        os.replace(tmp, folder / f"{ident}.json")
    return True


def unclaim(ctx: dict, ident: str, pid: int) -> None:
    """Remove the claim on `ident` when the process `pid` holds it."""
    if _folder(ctx).is_dir():
        with _guard(ctx):
            held = _read(ctx).get(ident)
            if held is not None and held["pid"] == pid:
                (_folder(ctx) / f"{ident}.json").unlink(missing_ok=True)


def _release(ctx: dict, ident: str) -> int:
    held = None
    if _folder(ctx).is_dir():
        with _guard(ctx):
            held = _read(ctx).get(ident)
            if held is not None:
                if not _mine(held):
                    raise _busy(ident, held)
                (_folder(ctx) / f"{ident}.json").unlink(missing_ok=True)
    print(f"progress: released {ident}" if held else f"progress: {ident} is not claimed")
    return OK


def _known_id(ident: str) -> None:
    """Only a well-formed ID may name a claim file."""
    if not (pi._PLAN_ID.fullmatch(ident) or pi._TASK_ID.fullmatch(ident)):
        raise pr._Stop(REPORT, f"progress: no plan or task {ident!r}")


def started(ctx: dict, ident: str) -> bool:
    """Whether this session, or one that ended, holds a claim on the task: a Core task added since does not take it
    back."""
    held = Claims(ctx).all().get(ident)
    return _mine(held) if held else ident in dead(ctx)


def _doing(ctx: dict, root: Path, ident: str) -> int:
    _known_id(ident)
    plan_id, dot, _n = ident.partition(".")
    if (plan_id == "S") != bool(dot):
        if dot:  # a Later task is refused for that first
            source = pr.Source(ctx, root)
            pr._core_first(source, pr._plan_of(source, ident)[1], ident)
        raise pr._Stop(REPORT, "progress: claim S one task at a time (S.<n>)" if plan_id == "S"
                       else f"progress: claim the whole plan ({plan_id}), not one task")
    source = pr.Source(ctx, root)
    for row in source.index():
        if row.id == plan_id and row.state.kind not in ("open", "waiting", "land"):
            raise pr._Stop(REPORT, f"progress: {plan_id} is {pi.format_state(row.state)}")
    row, plan = pr._plan_of(source, ident)  # no claim is left behind for a plan or task that is not there
    if (by := pi.replaced_by(plan.meta)) is not None:
        raise pr._Stop(REPORT, f"progress: {plan_id} is superseded {by}".rstrip())
    if dot:
        task = next((t for t in plan.tasks if t.id == ident), None)
        if task is None:
            raise pr._Stop(REPORT, f"progress: no task {ident} in {row.path}")
        if task.state.kind not in ("open", "waiting", "land"):
            raise pr._Stop(REPORT, f"progress: {ident} is {pi.format_state(task.state)}")
        if not started(ctx, ident):
            pr._core_first(source, plan, ident)
    if said := progress_scope.refusal(plan, plan_id):
        Claims(ctx).all()  # moves a dead claim aside
        if left := _dead(ctx, ident):  # its copy of the plan may have the answer already
            said += (f"\nor go on from {left['branch']} at {left['worktree']}, where a session that ended held {ident}: "
                     f"merge that branch or work there, then `orchkit progress doing {ident}`")
        raise pr._Stop(REPORT, said)
    dead = _claim(ctx, root, ident)
    waiting = dot and task.state.kind == "waiting"
    # a `blocked` row of the current layout names nothing: it is derived from Needs, and no answer is awaited
    if row.state.kind == "waiting" and (row.state.arg or not row.state.new) or waiting:  # the answer has come: it opens again
        from orchkit import progress_tick  # progress_tick imports this module

        try:
            progress_tick.reopen(ctx, root, row, ident if waiting else None)
        except progress_write.Refused as exc:
            _release(ctx, ident)
            raise pr._Stop(exc.code, f"progress: {exc.message}") from exc
        source = pr.Source(ctx, root)
    code = pr._show(source, ident, Claims(ctx).doing, lambda _ident: True)  # checked above, and now claimed
    if dead:
        print(f"taken over from {dead['branch']} at {dead['worktree']}: "
              "check that worktree for uncommitted work and ticks")
        for path in _handoffs([dead["worktree"], str(root)], ident):
            print(f"handoff: {path}")
        (_folder(ctx) / f"{ident}.dead").unlink(missing_ok=True)  # only now: a refused takeover keeps it
    return code


def _usage(message: str) -> int:
    print(f"orchkit: progress: {message}", file=sys.stderr)
    return USAGE


def doing_cmd(argv: list[str], ctx: dict, root: Path) -> int:
    """`doing <ID>` or `doing --release <ID>`."""
    release = argv[:1] == ["--release"]
    ids = argv[1:] if release else argv
    if len(ids) != 1 or ids[0].startswith("-"):
        return _usage("doing needs [--release] and one plan or task ID")

    def work() -> int:
        if not release:
            return _doing(ctx, root, ids[0])
        _known_id(ids[0])
        return _release(ctx, ids[0])

    return pr._run("doing", work)


def claims_cmd(argv: list[str], ctx: dict) -> int:
    """`claims [--json]`: the live claims."""
    if argv not in ([], ["--json"]):
        return _usage("claims takes only --json")
    found = [{**claim, "plan": ident} for ident, claim in Claims(ctx).all().items()]
    if argv:
        print(json.dumps(found))
    elif found:
        for c in found:
            print(f"{c['plan']}  doing {c['branch']}  (pid {c['pid']}, {c['worktree']})")
    else:
        print("progress: no claims")
    return OK


def _log(ctx: dict) -> Path:
    return Path(ctx["state_dir"]) / "progress-log.jsonl"


def record(ctx: dict, root: Path, verb: str, argv: list[str]) -> None:
    """One line for a verb that succeeded. Outside a repository there is no project to keep it for."""
    if not roots.in_project(root):
        return
    ident = next((a for a in argv if pi._PLAN_ID.fullmatch(a) or pi._TASK_ID.fullmatch(a)), "")
    line = json.dumps({"ts": paths.now(), "session": _session(), "verb": verb, "id": ident}) + "\n"
    try:
        progress_write.make_state(Path(ctx["state_dir"]))
        with open(_log(ctx), "a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError as exc:
        print(f"orchkit: progress: {verb}: not recorded in {_log(ctx)}: {exc.strerror or exc}", file=sys.stderr)


def used_cmd(argv: list[str], ctx: dict) -> int:
    """`used --session <id> [--since <epoch>]`: 0 when that session ran a progress verb, 1 when not."""
    opts = dict(zip(argv[::2], argv[1::2]))
    try:
        if len(argv) != 2 * len(opts) or set(opts) - {"--session", "--since"}:
            raise ValueError
        session, since = opts["--session"], float(opts.get("--since", 0))
    except (KeyError, ValueError):
        return _usage("used needs --session <id> [--since <epoch>]")
    try:
        lines = _log(ctx).read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return REPORT
    except OSError as exc:
        print(f"orchkit: progress: used: cannot read {_log(ctx)}: {exc.strerror or exc}", file=sys.stderr)
        return BROKEN
    for line in lines:
        try:
            entry = json.loads(line)
            if entry["session"] == session and entry["ts"] >= since:
                return OK
        except (ValueError, KeyError, TypeError):
            continue  # a torn line proves nothing
    return REPORT
