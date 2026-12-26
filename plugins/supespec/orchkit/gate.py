"""The one start gate over every starter, its queue, and the holds that stop new starts.

  orchkit super pause-all    nothing new starts (launches, resumes, the supervision seat); running sessions go on
  orchkit super resume-all   undo pause-all and start what is queued
  orchkit super admit --name N --pid P
                             count a session something else starts, or say why it may not start (exit 1)
  orchkit super timer        print the systemd user service and timer for this project; installs nothing
  orchkit super timer --foreman
                             print the foreman's units (all listed projects) and the launcher they run; writes nothing
  orchkit super timer --remote-control
                             print the service that keeps `claude remote-control` running; writes and starts nothing

One file per user, `~/.local/state/supespec/gate.json`, under its `statefile` lock, holds the live sessions of every
project, the queue and the pause flag. A queued job is a `queued` record in its own project's registry; the queue
holds only where it is. Lock order is always registry, then gate.

Plan use is read from `~/.local/state/claude-meter/<session_id>.json` (shared with `jobs`, which reads its cost).
Super-doctrine's status line writes `five_hour` and `seven_day` at the top level, each
`{"used_percentage": 0-100, "resets_at": epoch seconds}` or null; the statusline input's own shape, with both under
`rate_limits`, is read too. Nothing in this plugin writes that file and no hook is given these numbers. A missing or
unreadable reading never blocks a start.

Every redraw of the status line rewrites a file with whatever that session last received, so neither `updated_at` nor
the file time dates a reading. The gate keeps each file's cost and windows in `gate.json` (`meter`), dates a reading
only when a look finds its cost higher (a percentage that moves without it is another terminal's older figure and is
not stored), and judges each window by the newest dated one.
"""

import argparse
import contextlib
import copy
import hashlib
import json
import math
import shutil
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from orchkit import BROKEN, OK, USAGE, foreman_records, jobs, limits, paths, roots, statefile, supervisor

LOCK_WAIT_S = 20.0
PLAN_WINDOWS = ("five_hour", "seven_day")
MAX_RESET_AHEAD_S = 8 * 86400  # the longest window is seven days: a later reset is not a real one


def state_file() -> Path:
    return paths.home() / ".local" / "state" / "supespec" / "gate.json"


def meter_dir() -> Path:
    return paths.home() / ".local" / "state" / "claude-meter"


def free_gb() -> float | None:
    """MemAvailable in GiB, or None when it cannot be read."""
    try:
        for line in (paths.proc_dir() / "meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1048576
    except (OSError, ValueError, IndexError):
        pass
    return None


def _number(value) -> float | None:
    """`value` as a finite float, or None (a NaN would never equal its stored self)."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _cost(data: dict) -> float | None:
    value = data.get("cost_usd", data.get("total_cost_usd"))
    if value is None and isinstance(data.get("cost"), dict):
        value = data["cost"].get("total_cost_usd")
    return _number(value)


def _pair(window) -> list[float] | None:
    """[used, resets] of one window, or None."""
    try:
        pair = [_number(window["used_percentage"]), _number(window["resets_at"])]
    except (KeyError, TypeError):
        return None
    return None if None in pair else pair


def _stored(entry) -> dict | None:
    """A file's record from `gate.json`, or None when it is not one `_look` wrote."""
    try:
        numbers = [entry["cost"], entry["at"]]
        for key in PLAN_WINDOWS:
            if entry[key] is not None:
                used, resets = entry[key]
                numbers += [_number(used), _number(resets)]
                if None in numbers[-2:]:
                    return None
    except (KeyError, TypeError, ValueError):
        return None
    return entry if all(n is None or _number(n) is not None for n in numbers[:2]) else None


def _look(meter) -> dict:
    """The meter files now, against what the last look stored. `at` is when a file's cost last rose; None until then.
    Without a rise the stored windows stay: a redraw, or a second terminal's older figure, neither dates nor replaces."""
    meter = meter if isinstance(meter, dict) else {}
    seen = {}
    for path in meter_dir().glob("*.json"):
        old = _stored(meter.get(path.name))
        try:
            data = json.loads(path.read_bytes())
            windows = data.get("rate_limits", data)
            pairs = {key: _pair(windows.get(key)) for key in PLAN_WINDOWS}
            cost = _cost(data)
        except (OSError, ValueError, AttributeError, RecursionError):
            if old:  # caught mid-write: the file is still there
                seen[path.name] = old
            continue
        if old is None or old["cost"] is None:  # first sight, or the first cost: nothing to compare with
            seen[path.name] = {"cost": cost, **pairs, "at": None}
        elif cost is not None and cost > old["cost"]:
            seen[path.name] = {"cost": cost, **pairs, "at": paths.now()}
        else:
            seen[path.name] = old
    return seen


def _record(data: dict) -> None:
    meter = _look(data.get("meter", {}))
    if meter:
        data["meter"] = meter
    else:
        data.pop("meter", None)


def plan_hold(meter: dict, percent: float) -> float | None:
    """The reset time to wait for, or None. Each window is judged by one reading only: the newest dated one whose
    reset is ahead (a tie takes the lowest). No older or undated reading stands in for it."""
    until = None
    now = paths.now()
    for key in PLAN_WINDOWS:
        dated = [(entry["at"], -entry[key][0], entry[key][1]) for entry in meter.values()
                 if entry["at"] is not None and entry[key] and now < entry[key][1] <= now + MAX_RESET_AHEAD_S]
        if dated:
            _, lowest, resets = max(dated)
            if -lowest >= percent:
                until = max(until or resets, resets)
    return until


def _holds_slot(session: dict) -> bool:
    """A live session counts, unless its job is parked: a parked job frees its slot."""
    if not paths.pid_alive(session["pid"], session["ticks"]):
        return False
    job = session.get("job")
    try:
        return not (job and statefile.load(jobs.job_path(job)).get("parked"))
    except (OSError, ValueError, statefile.StateCorrupt):
        return True


def _below(pid: int, pids: set) -> bool:
    """Whether `pid` or one of its parents is one of `pids`."""
    for _ in range(32):
        if pid <= 1:
            break
        if pid in pids:
            return True
        try:  # "pid (name) state ppid ...": the name may hold spaces and brackets
            pid = int((paths.proc_dir() / str(pid) / "stat").read_text(errors="replace").rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
    return False


def launched(pid: int) -> bool:
    """Whether a starter seated this process, or a shell above it, at the gate."""
    try:
        sessions = statefile.load(state_file()).get("sessions", [])
    except statefile.StateCorrupt:
        return True  # unknown: not to be taken for the user's own
    return _below(pid, {s["pid"] for s in sessions if _holds_slot(s)})


def opened(sessions: list[dict]) -> list[dict]:
    """The live session records of processes the gate does not hold, themselves or a parent: sessions the user or
    something else opened. A parked job's session is left out: it holds no slot. They only hold back automatic starts."""
    pids = {s["pid"] for s in sessions}
    found = {}
    for record in foreman_records.read().values():
        if not foreman_records.alive(record) or _below(record["pid"], pids):
            continue
        job = jobs.find(record["id"])
        try:
            if job and statefile.load(jobs.job_path(job)).get("parked"):
                continue
        except (OSError, ValueError, statefile.StateCorrupt):
            pass
        found[record["pid"]] = record
    return list(found.values())


@contextmanager
def _locked():
    """The gate's data under its lock; saved on a normal exit, and only when it changed."""
    path = state_file()
    with supervisor._registry_lock(path, LOCK_WAIT_S):
        data = statefile.load(path)
        data.setdefault("queue", [])
        data.setdefault("sessions", [])
        before = copy.deepcopy(data)
        data["sessions"] = [s for s in data["sessions"] if _holds_slot(s)]
        yield data
        if data != before:  # a tick with nothing to record writes nothing
            statefile.save(path, data)


def _refusal(data: dict) -> str | None:
    """Why nothing new may start now, or None. Records what the meter files say."""
    limit = limits.load()
    _record(data)
    if data.get("paused"):
        return "paused (orchkit super resume-all)"
    until = plan_hold(data.get("meter", {}), limit["plan_percent_stop"])
    if until is not None:
        return f"plan limit reached, held until {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(until))}"
    running = len(data["sessions"]) + len(opened(data["sessions"]))
    if running >= limit["max_sessions"]:
        return f"{running} of {limit['max_sessions']} sessions running"
    free = free_gb()
    if free is not None and free < limit["min_free_gb"]:
        return f"{free:.1f} GB free, {limit['min_free_gb']} GB needed"
    return None


def _session(data: dict, pid: int, ticks: int, name: str, job: str | None = None) -> None:
    data["sessions"].append({"pid": pid, "ticks": ticks, "name": name, "job": job})


def admit(registry, run: dict) -> str | None:
    """Start the record now, or queue it and return why. The caller holds the registry lock and saves the record.
    A record that comes back `held` was not started; the reason is returned."""
    run["registry"] = str(registry)
    with _locked() as data:
        ahead = any(not (isinstance(q, dict) and q.get("waits")) for q in data["queue"])
        why = _refusal(data) or ("other jobs are queued ahead" if ahead else None)
        entry = {"registry": str(registry), "name": run["name"], "n": run["n"]}
        if why:
            run["status"] = "queued"
            data["queue"].append(entry)
            return why
        try:
            supervisor.start(run)
        except supervisor.ClaimLost as lost:
            return str(lost)
        except supervisor.NotYet as later:  # it waits in the queue and holds no other job back
            run.update(status="queued", reason=str(later))
            data["queue"].append({**entry, "waits": True})
            return str(later)
        _session(data, run["pid"], run["start_ticks"], run["name"], run["job"])
    return None


def seat(name: str, start, job: str | None = None) -> str | None:
    """Admit a session that is never queued: `start()` returns (pid, ticks). Returns why it was refused.
    With a `job`, the session frees its slot while that job is parked."""
    with _locked() as data:
        why = _refusal(data)
        if why is None:
            _session(data, *start(), name, job)
    return why


def drain() -> list[str]:
    """Start queued jobs, oldest first, while the gate lets them; returns the started `name-n` labels. One that may not
    start yet stays queued."""
    started: list[str] = []
    skipped: list = []  # entries left queued: their registry cannot be read, or they may not start yet
    while True:
        with _locked() as data:
            _record(data)  # with an empty queue too: a reading is dated by the look that sees it change
            head = next((q for q in data["queue"] if q not in skipped), None)
        if head is None:
            return started
        try:
            registry, name, n = Path(head["registry"]), head["name"], head["n"]
        except (KeyError, TypeError):
            print(f"orchkit: BROKEN queue entry dropped: {head!r}", file=sys.stderr)
            with _locked() as data:
                data["queue"] = [q for q in data["queue"] if q != head]
            continue
        held = contextlib.ExitStack()
        try:
            held.enter_context(supervisor._registry_lock(registry, LOCK_WAIT_S))
        except (OSError, statefile.Busy) as exc:
            print(f"orchkit: BROKEN {registry}: {name}-{n} stays queued: {exc}", file=sys.stderr)
            skipped.append(head)
            continue
        with held, _locked() as data:
            if head not in data["queue"]:
                continue
            try:
                stored = statefile.load(registry)
                records = supervisor._records(stored)
            except (statefile.StateCorrupt, OSError) as exc:
                print(f"orchkit: BROKEN {registry}: {name}-{n} stays queued: {exc}", file=sys.stderr)
                skipped.append(head)
                continue
            run = next((r for r in records if r.get("name") == name and r.get("n") == n
                        and r.get("status") == "queued"), None)
            if run is not None:
                if _refusal(data):
                    return started
                stored["runs"] = records
                # On disk before the start: a save that fails, or a tick killed here, never leaves a startable record.
                run.update(status="broken", reason="the start was interrupted; launch it again")
                statefile.save(registry, stored)
                run["registry"] = str(registry)
                try:
                    supervisor.start(run)
                except supervisor.ClaimLost as lost:
                    statefile.save(registry, stored)  # `start` marked it held
                    print(f"orchkit: {name}-{n} not started, held: {lost}", file=sys.stderr)
                except supervisor.NotYet as later:
                    run.update(status="queued", reason=str(later))
                    statefile.save(registry, stored)
                    waiting = {**head, "waits": True}
                    data["queue"][data["queue"].index(head)] = waiting
                    skipped.append(waiting)
                    continue
                except (OSError, ValueError, KeyError, TypeError, statefile.StateCorrupt) as exc:
                    run.update(status="broken", reason=f"could not start: {exc!r}")
                    statefile.save(registry, stored)
                else:
                    run.pop("reason", None)
                    try:
                        statefile.save(registry, stored)
                    except BaseException:
                        supervisor._kill_group(run["pid"])
                        raise
                    _session(data, run["pid"], run["start_ticks"], run["name"], run["job"])
                    started.append(f"{name}-{n}")
            data["queue"].remove(head)


def drop(registry, name: str, n: int) -> None:
    with _locked() as data:
        data["queue"] = [q for q in data["queue"]
                         if (q.get("registry"), q.get("name"), q.get("n")) != (str(registry), name, n)]


def view() -> dict:
    """What `super status` shows of the gate; nothing is written."""
    try:
        data = statefile.load(state_file())
    except statefile.StateCorrupt:
        data = {}
    limit = limits.load()
    live = [s for s in data.get("sessions", []) if _holds_slot(s)]
    return {"sessions": len(live) + len(opened(live)), "max_sessions": limit["max_sessions"], "queued": len(data.get("queue", [])),
            "paused": bool(data.get("paused")),
            "plan_hold_until": plan_hold(_look(data.get("meter", {})), limit["plan_percent_stop"])}


def unit_name(project: Path, suffix: str) -> str:
    """One service and timer per project: a second project's install never replaces the first."""
    return f"supespec-watcher-{hashlib.sha256(str(project).encode()).hexdigest()[:8]}{suffix}"


def queued_note(project: Path) -> str:
    """Printed after `queued`: with no saved unit for this project, only a tick someone runs starts the job."""
    if any((paths.home() / ".config" / "systemd" / "user").glob(unit_name(project, ".*"))):
        return ""
    return (" (no timer installed: it starts only when `orchkit super tick` or `super watch` runs; "
            "`orchkit super timer` prints the units)")


def _unit_path(*tools: str) -> str:
    found = (shutil.which(tool) for tool in ("claude", "tmux", "git", "python3", *tools))
    return ":".join(dict.fromkeys(str(Path(path).parent) for path in found if path)) + ":/usr/bin:/bin"


REMOTE_NAME = "claude-remote-control"  # this template is printed on its own, not with the foreman's units


def _filled(folder: str, values: dict, name) -> list[str]:
    """Each unit template of `templates/<folder>` under its target path; `name(suffix)` is the file name."""
    out = []
    values = {**values, "@MINUTES@": str(limits.load()["timer_minutes"])}
    for template in sorted((roots.package_root() / "templates" / folder).iterdir()):
        if template.stem == REMOTE_NAME:
            continue
        text = template.read_text(encoding="utf-8")
        for key, value in values.items():
            text = text.replace(key, value)
        out.append(f"# ~/.config/systemd/user/{name(template.suffix)}\n{text}")
    return out


def units(project: Path) -> str:
    """The service and timer text, filled in for one project; printed for the operator to save."""
    values = {
        "@PROJECT@": str(project),
        "@ORCHKIT@": str(roots.package_root().parent / "bin" / "orchkit"),
        "@PATH@": _unit_path(),
    }
    return "\n".join(_filled("systemd", values, lambda suffix: unit_name(project, suffix)))


def foreman_units() -> str:
    """The foreman's service, timer and launcher. No unit names a plugin version: the launcher finds the installed
    one, and `bin/orchkit` needs a Python on PATH."""
    launcher = (roots.package_root() / "templates" / "run-installed.py").read_text(encoding="utf-8")
    out = _filled("systemd-foreman", {"@PATH@": _unit_path("python3.15", "python3.14")},
                  lambda suffix: f"supespec-foreman{suffix}")
    return "\n".join([*out, f"# ~/.local/share/orchkit/run-installed.py\n{launcher}"])


def remote_unit() -> str:
    folder = roots.package_root() / "templates" / "systemd-foreman"
    template = next(folder.glob(f"{REMOTE_NAME}.*"))
    return f"# ~/.config/systemd/user/{template.name}\n{template.read_text(encoding='utf-8')}"


def _admit(argv: list[str]) -> int:
    """`super admit`: record the live process `--pid` as a session, or print why it may not start."""
    parser = argparse.ArgumentParser(prog="orchkit super admit", add_help=False, exit_on_error=False)
    parser.add_argument("--name")
    parser.add_argument("--pid")
    try:
        args, extra = parser.parse_known_args(argv)
        if extra or args.name is None or args.pid is None:
            raise ValueError("needs --name N --pid P")
        if not supervisor.NAME_RE.fullmatch(args.name):
            raise ValueError(f"--name must be letters, digits, dot, dash or underscore, got {args.name!r}")
        if not (args.pid.isascii() and args.pid.isdigit() and int(args.pid) > 0):
            raise ValueError(f"--pid must be a process id, got {args.pid!r}")
        pid = int(args.pid)
        try:
            ticks = paths.start_ticks(pid)
        except (OSError, ValueError, IndexError):
            raise ValueError(f"no live process {pid}") from None
    except (argparse.ArgumentError, ValueError) as exc:
        print(f"orchkit: super admit: {exc}", file=sys.stderr)
        return USAGE
    try:
        why = seat(args.name, lambda: (pid, ticks))
    except (statefile.StateCorrupt, statefile.Busy, OSError) as exc:
        print(f"orchkit: BROKEN super admit: {exc}", file=sys.stderr)
        return BROKEN
    if why:
        print(f"refused {args.name}: {why}")
        return 1
    print(f"admitted {args.name} pid {pid}")
    return OK


def main(argv: list[str], ctx: dict) -> int:
    """Entry for `super admit`, `super pause-all`, `super resume-all` and `super timer`; argv starts at the verb."""
    if argv and argv[0] == "admit":
        return _admit(argv[1:])
    if argv == ["timer", "--foreman"]:
        print(foreman_units(), end="")
        return OK
    if argv == ["timer", "--remote-control"]:
        print(remote_unit(), end="")
        return OK
    if len(argv) != 1 or argv[0] not in ("pause-all", "resume-all", "timer"):
        print(f"orchkit: super {argv[0] if argv else '?'}: takes no argument", file=sys.stderr)
        return USAGE
    if argv[0] == "timer":
        print(units(ctx["repo_root"]), end="")
        return OK
    try:
        with _locked() as data:
            data["paused"] = argv[0] == "pause-all"
        started = drain() if argv[0] == "resume-all" else []
    except (statefile.StateCorrupt, statefile.Busy, OSError) as exc:
        print(f"orchkit: BROKEN super {argv[0]}: {exc}", file=sys.stderr)
        return BROKEN
    if argv[0] == "pause-all":
        print("paused: nothing new starts; running sessions go on")
    else:
        print("resumed" + (f"; started {', '.join(started)}" if started else ""))
    return OK
