"""Stop a run only when it makes no progress: no new output and no CPU use for a whole window. Its total time is
never a limit, so a slow run that is still working ends with its own result.

Also a command: `python3 stall.py --stall-s SECONDS [--limit-s SECONDS] [--exit-file PATH] -- CMD...` runs CMD,
passes its output through and exits with CMD's own code, 124 when it was stopped, 127 when it cannot start, 64 for
usage. `--limit-s` is a total limit, only for one that a project set itself on its own step. `--exit-file` is for a
detached run: the exit code is also written there and what CMD leaves running is kept; where stdout is a file, CMD
writes to it itself, so a process it leaves behind never loses its output."""

import os
import selectors
import signal
import stat
import subprocess
import sys
import time

# A window counts as working when the run used this share of one core in it. A hung run that only polls
# (`while ...; do sleep 1; done`) stays below it; a test that computes, or starts processes, is far above it.
CPU_SHARE = 0.02
GRACE_S = 5
EXIT_DRAIN_S = 5  # after the command ended: how long a leftover process may still hold its output pipes open
POLL_S = 0.2
SAMPLE_S = 1.0
STALL_EXIT = 124
LIMIT = "limit"  # what follow() returns for a run stopped at limit_s
USAGE_TEXT = "usage: stall.py --stall-s SECONDS [--limit-s SECONDS] [--exit-file PATH] -- CMD..."


def _processes():
    """(pid, ppid, session, state, CPU ticks of it and of the children it reaped, start tick) for each process."""
    try:
        names = os.listdir("/proc")
    except OSError:
        return
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as fh:
                fields = fh.read().rsplit(b")", 1)[1].split()
            yield (int(name), int(fields[1]), int(fields[3]), fields[0],
                   sum(int(value) for value in fields[11:15]), int(fields[19]))
        except (OSError, ValueError, IndexError):
            continue  # ended while being read


def tree(pid):
    """{pid: (state, ticks, start tick)} of pid, the members of the session it leads and everything below them."""
    rows = {row[0]: row for row in _processes()}
    children = {}
    for row in rows.values():
        children.setdefault(row[1], []).append(row[0])
    found = [p for p, row in rows.items() if p == pid or row[2] == pid]
    seen = set(found)
    for parent in found:
        for child in children.get(parent, ()):
            if child not in seen:
                seen.add(child)
                found.append(child)
    seen.discard(os.getpid())
    return {p: (rows[p][3], rows[p][4], rows[p][5]) for p in seen}


def tree_cpu_s(pid):
    """CPU seconds used so far by tree(pid); None where /proc cannot be read."""
    if not os.path.exists("/proc/self/stat"):
        return None
    return sum(ticks for _, ticks, _ in tree(pid).values()) / os.sysconf("SC_CLK_TCK")


class Watch:
    """Has the run under `pid` gone a whole window with no progress? Call output() for every new chunk of output."""

    def __init__(self, pid, window_s):
        self.pid = pid
        self.window = window_s
        self.since = time.monotonic()
        self.mark = self.used = 0.0  # CPU seconds at the last progress, and at the last reading
        self.sampled = 0.0

    def output(self):
        self.since = time.monotonic()
        self.mark = self.used

    def stalled(self):
        now = time.monotonic()
        if now - self.sampled >= min(SAMPLE_S, self.window / 4):
            self.sampled = now
            used = tree_cpu_s(self.pid)
            if used is not None:
                self.used = used
                if used - self.mark >= self.window * CPU_SHARE:
                    self.since, self.mark = now, used
                elif used < self.mark:  # a process left the tree, taking its count with it
                    self.mark = used
        return now - self.since >= self.window


def _send(pid, pids, signum):
    try:
        os.killpg(pid, signum)  # only reaches something when pid leads its own group
    except OSError:
        pass
    # The command before what it started: a shell that sees its child die first ends its `wait` with 0.
    for found in sorted(pids, key=lambda found: found != pid):
        try:
            os.kill(found, signum)
        except OSError:
            pass


def _born(pid):
    """The start tick of a process that is still running; None when it has ended."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            fields = fh.read().rsplit(b")", 1)[1].split()
        return None if fields[0] == b"Z" else int(fields[19])
    except (OSError, ValueError, IndexError):
        return None


def stop(proc, grace_s=GRACE_S):
    """TERM the command and everything it started, KILL what is left after the grace."""
    seen = {}  # pid -> start tick: a child whose parent has ended leaves the tree and is still ours to stop

    def running():
        seen.update((pid, born) for pid, (_, _, born) in tree(proc.pid).items())
        return {pid for pid, born in seen.items() if _born(pid) == born}  # not a reused pid

    def send(signum):
        pids = running()
        if proc.poll() is None:
            pids.add(proc.pid)
        _send(proc.pid, pids, signum)

    send(signal.SIGTERM)
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline and (running() or proc.poll() is None):
        time.sleep(POLL_S / 4)
    send(signal.SIGKILL)
    try:
        proc.wait(timeout=grace_s)
    except subprocess.TimeoutExpired:  # stuck in the kernel: nothing more can be done from here
        pass


def _read(selector, wait_s, sink):
    """Hand what the pipes hold to sink(name, data); True when something arrived."""
    arrived = False
    for key, _ in selector.select(wait_s):
        data = os.read(key.fd, 65536)
        if data:
            arrived = True
            sink(key.data, data)
        else:
            selector.unregister(key.fd)
    return arrived


def follow(proc, window_s, sink, grace_s=GRACE_S, kill_leftovers=True, limit_s=None, written=None):
    """Feed the piped stdout ("out") and stderr ("err") of proc to sink until the command has ended. True when it
    was stopped for making no progress in window_s seconds, LIMIT when stopped after limit_s seconds; False when it
    ended by itself. A command that writes to a file itself has its output seen as a change of written()."""
    with selectors.DefaultSelector() as selector:
        for name, pipe in (("out", proc.stdout), ("err", proc.stderr)):
            if pipe:
                selector.register(pipe.fileno(), selectors.EVENT_READ, name)
        watch = Watch(proc.pid, window_s)
        deadline = None if limit_s is None else time.monotonic() + limit_s
        size = written() if written else None
        exited_at = None
        stalled = False
        while True:
            if selector.get_map():
                if _read(selector, min(POLL_S, window_s / 4), sink):
                    watch.output()
            else:
                try:
                    proc.wait(timeout=min(POLL_S, window_s / 4))
                except subprocess.TimeoutExpired:
                    pass
            if written and written() != size:
                size = written()
                watch.output()
            if proc.poll() is not None:
                if not selector.get_map():
                    return False
                exited_at = exited_at or time.monotonic()
                if time.monotonic() - exited_at >= min(EXIT_DRAIN_S, window_s):
                    break  # the command has its result; a leftover holding the pipe does not take it away
            elif watch.stalled():
                stalled = True
                break
            elif deadline is not None and time.monotonic() >= deadline:
                stalled = LIMIT
                break
        if stalled or kill_leftovers:
            stop(proc, grace_s)
        last = time.monotonic() + 1
        while selector.get_map() and time.monotonic() < last and _read(selector, 0.05, sink):
            pass
        return stalled


def main(argv):
    cut = argv.index("--") if "--" in argv else len(argv)
    flags, command = argv[:cut], argv[cut + 1:]
    given = dict(zip(flags[::2], flags[1::2]))
    window, limit = given.get("--stall-s", ""), given.get("--limit-s")
    if (not command or len(flags) % 2 or set(given) - {"--stall-s", "--limit-s", "--exit-file"}
            or not window.isdigit() or int(window) == 0 or not (limit is None or limit.isdigit())):
        print(USAGE_TEXT, file=sys.stderr)
        return 64
    signal.signal(signal.SIGTERM, lambda signum, _frame: sys.exit(128 + signum))  # stop the command with us
    exit_file = given.get("--exit-file")
    code = _command(int(window), command, exit_file is not None, None if limit is None else int(limit))
    if exit_file:  # a detached run: whoever comes back reads the result here
        with open(exit_file + ".tmp", "w", encoding="ascii") as out:
            out.write(f"{code}\n")
        os.replace(exit_file + ".tmp", exit_file)
    return code


def _command(window, argv, detached, limit_s):
    direct = detached and stat.S_ISREG(os.fstat(1).st_mode)  # pipes would die with us, and what CMD leaves with them
    pipe = None if direct else subprocess.PIPE
    try:
        proc = subprocess.Popen(argv, stdout=pipe, stderr=pipe)
    except OSError as exc:
        print(f"stall: cannot start {argv[0]}: {exc}", file=sys.stderr)
        return 127
    streams = {"out": sys.stdout, "err": sys.stderr}

    def sink(name, data):
        streams[name].buffer.write(data)
        streams[name].buffer.flush()

    def written():
        return os.fstat(1).st_size + os.fstat(2).st_size

    try:
        stopped = follow(proc, window, sink, kill_leftovers=not detached, limit_s=limit_s,
                         written=written if direct else None)
    except BaseException:
        stop(proc)
        raise
    if stopped:
        why = (f"reached its limit of {limit_s}s" if stopped == LIMIT
               else f"made no progress for {window}s (no new output, no CPU use)")
        print(f"stall: the command {why} and was stopped", file=sys.stderr)
        return STALL_EXIT
    code = proc.returncode
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
