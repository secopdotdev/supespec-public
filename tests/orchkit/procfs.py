"""A fake /proc tree for tests: processes with stat, cmdline, environ, status, fd/, cwd and wchan."""

import os
from pathlib import Path

CLK_TCK = os.sysconf("SC_CLK_TCK")
STAT_TAIL_FIELDS = 49  # fields 3..51 of /proc/<pid>/stat


class FakeProc:
    def __init__(self, root, boot=1_000_000, now=2_000_000):
        self.root = Path(root)
        self.boot = boot
        self.now = now
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "stat").write_text(f"cpu  1 2 3\nbtime {boot}\nprocesses 9\n")
        self._stat = {}

    def add(self, pid, *, ppid=1, argv=("bash",), age_s=0, state="S", environ=None, fds=None,
            cwd=None, wchan="0", cpu_ticks=0, rss_kb=0):
        d = self.root / str(pid)
        d.mkdir(exist_ok=True)
        self._stat[pid] = {
            "comm": os.path.basename(argv[0]), "state": state, "ppid": ppid,
            "start": int((self.now - age_s - self.boot) * CLK_TCK), "cpu": cpu_ticks,
        }
        self._write_stat(pid)
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
        (d / "environ").write_bytes(
            b"".join(f"{k}={v}".encode() + b"\0" for k, v in (environ or {}).items()))
        (d / "status").write_text(f"Name:\t{self._stat[pid]['comm']}\nVmRSS:\t{rss_kb} kB\n")
        (d / "wchan").write_text(str(wchan))
        fd_dir = d / "fd"
        fd_dir.mkdir(exist_ok=True)
        items = fds.items() if isinstance(fds, dict) else enumerate(fds or (), start=3)
        for fd, target in items:
            link = fd_dir / str(fd)
            if link.is_symlink():
                link.unlink()
            os.symlink(str(target), link)
        if cwd is not None:
            link = d / "cwd"
            if link.is_symlink():
                link.unlink()
            os.symlink(str(cwd), link)
        return pid

    def set_cpu(self, pid, ticks):
        self._stat[pid]["cpu"] = ticks
        self._write_stat(pid)

    def start_ticks(self, pid) -> int:
        return self._stat[pid]["start"]

    def _write_stat(self, pid):
        s = self._stat[pid]
        rest = ["0"] * STAT_TAIL_FIELDS  # rest[i] is field i + 3
        rest[0] = s["state"]
        rest[1] = str(s["ppid"])
        rest[11] = str(s["cpu"])  # utime, field 14
        rest[19] = str(s["start"])  # starttime, field 22
        (self.root / str(pid) / "stat").write_text(f"{pid} ({s['comm']}) " + " ".join(rest) + "\n")
