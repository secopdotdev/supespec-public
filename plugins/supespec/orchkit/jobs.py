"""The watcher's per-job record, shared by the hooks (templates/hooks/orchkit-watch.py) and the supervisor.

One file per job, `<XDG_STATE_HOME or ~/.local/state>/orchkit/jobs/<job>.json`, machine wide, saved under the
`statefile` lock. Keys another module may read (every other key is the hooks' own):

  job, dir          the name, and the worktree the job builds in (its progress.md is the job's page)
  workspace         the run's workspace, when the caller gave one; absent otherwise
  sessions         {session_id: {"usd": last reading, "base": spend from before the reading restarted}}
  cost_usd          the job's cost over every session id; null until there is a reading
  progress          counts commits and closed items; unchanged over a run means that run made no progress
  parked            null, or {"at_usd", "spent_usd"}: no new subagents for this job; its slot may go to the next one

Caller's part: `register` before every start, resume or fresh start; `refresh` to read; `unpark` once the
operator has answered. A session id that no job lists is never blocked or noted.

Cost comes from `~/.local/state/claude-meter/<session_id>.json`, written by Super-doctrine's status line
(shared with `gate`, which reads its plan windows). `cost_usd` is the session's running total in dollars;
`total_cost_usd` and the statusline input's `cost.total_cost_usd` are read too. A missing or broken file
keeps the last reading and stops nothing.
"""

import hashlib
import json
import math
import os
import re
import subprocess
from pathlib import Path

from orchkit import config, layout, limits, paths, progress_index, statefile
from orchkit.progress_page import PageError

NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
COMMIT_RE = re.compile(r"\bgit(\s+-[Cc]\s+\S+|\s+--\S+)*\s+commit\b(?![^;&|\n]*--dry-run)")
TEST_RE = re.compile(r"\b(pytest|scripts/t|orchkit suite|(npm|pnpm|yarn|go|cargo|make) (run )?test|jest|vitest)\b")
CLOSED_RE = re.compile(r"^\s*[-*] \[[xX]\]|✅|\|\s*(done|closed)\b[^|]*\|\s*$", re.M)
DIR_RE = re.compile(r"""(?:\bcd|\bpushd|\s-C)\s+("[^"]+"|'[^']+'|[^\s;&|()]+)""")
UNTRACKED_MAX = 2000  # files and bytes read per fingerprint, so a hook stays quick
UNTRACKED_BYTES = 1 << 20
WAITING_HEADER ="| Question | Plan | Blocks |"

RULES = ("This run is watched as a supespec job. Questions go into progress.md under \"Waiting on you\", each with "
         "your pick, Reason: and Tried:, while work goes on. A merge or a deploy of the work after its gates pass is never asked: "
         "do it, and so are a plain git push of the work's branch and its pull request. A deletion, spending or an access change waits for the operator's yes, "
         "and so does anything else that cannot be undone (a force-push, a migration): ask once, for one item at a time, leave that item undone until then, and never ask again for a yes already given. "
         "Never stop to ask whether to go on: take the next step yourself, with one orchestrator session that sends "
         "the work to subagents. The job is done when it is validated: after the deploy (the merge, when there is "
         "nothing to deploy) run a check on the live result and, once it passes, write validated.md beside "
         "orch-done.md with a Command: line and an Output: line holding what it printed; write orch-done.md last. "
         "When all that is left needs a yes, hits a denied permission or has another real blocker, write "
         "orch-done.md with Status: NEEDS_CONTEXT or BLOCKED.")
NOTE = ("orchkit: ${spent:.0f} has been spent on this job with no commit or closed item. A different approach is "
        "needed: name what is failing, change the method, and commit the smallest working step.")
PARK = ("orchkit: this job is parked: ${spent:.0f} spent with no commit or closed item. New subagents are refused. "
        "Let the running ones finish, commit what works, write the handoff, then stop. The one question for the "
        "operator is already in {where}.")
PAGE_WHERE = "progress.md under \"Waiting on you\""
# The split layout has no "Waiting on you" table: a question is a waiting task.
PAGE_RULE = ("Questions go into progress.md under \"Waiting on you\", each with your pick, Reason: and Tried:, while work "
             "goes on.")
SPLIT_RULE = ("Questions go through `orchkit progress wait <task ID> --question ... --pick ... --reason ... --tried ...`, "
              "never into the page, while work goes on with what `orchkit progress next <plan ID>` names.")
ASK_RULE = (" The user is asked only for a sign-in, a password, a payment, a signature, something physical, or a yes owed "
            "for deleting, spending, publishing or changing access (--reason sign-in|password|payment|signature|physical|"
            "approval, --tried what you tried): any other step you do yourself or hand to a session that can.")
CLI = Path(__file__).resolve().parents[1] / "bin" / "orchkit"


def _split_page(directory) -> str | None:
    """The text of this directory's page when it is split layout; None for a legacy, absent or unreadable page."""
    try:
        file = config.find_config(directory)
        name = config.load(file)["progress"]["page"] if file else layout.load().files["progress"]
        text = (Path(directory) / name).read_bytes().decode("utf-8")
    except (OSError, ValueError, config.ConfigError):
        return None
    return text if progress_index.layout(text) == "split" else None


def rules(directory) -> str:
    said = RULES if _split_page(directory) is None else RULES.replace(PAGE_RULE, SPLIT_RULE)
    return said + ASK_RULE


def question_hint(directory) -> str:
    """Where the operator finds a stopped job's question, for a refusal message."""
    if _split_page(directory) is None:
        return "in progress.md"
    return "on a waiting task (`orchkit progress next --plan` names the open plans) or in QUESTIONS.md"


def jobs_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(paths.home() / ".local" / "state")
    return Path(base) / "orchkit" / "jobs"


def job_path(job: str) -> Path:
    if not NAME_RE.fullmatch(job):
        raise ValueError(f"bad job name: {job!r}")
    return jobs_dir() / f"{job}.json"


def find(session_id: str) -> str | None:
    """The job that lists this session id, or None for a session that belongs to no job."""
    for path in jobs_dir().glob("*.json"):
        try:
            if session_id in statefile.load(path)["sessions"]:
                return path.stem
        except (statefile.StateCorrupt, KeyError, TypeError):
            continue
    return None


def update(job: str, change):
    """Load the record, apply `change(record)`, save; returns what `change` returned."""
    path = job_path(job)
    with statefile.locked(path):
        record = statefile.load(path)
        result = change(record)
        statefile.save(path, record)
    return result


def register(job: str, session_id: str, directory, workspace=None) -> None:
    def change(rec):
        if not rec:
            rec.update(job=job, dir=str(directory), sessions={}, cost_usd=None, progress=0, parked=None,
                       mark_usd=0, noted_usd=None, failures={}, heads={}, closed=0, agents=[], testing=False)
            _see_progress(rec, directory)  # the baseline, so the first commit counts
            rec.update(progress=0)
        rec["dir"] = str(directory)
        if workspace:
            rec["workspace"] = str(workspace)
        rec["sessions"].setdefault(session_id, {"usd": 0, "base": 0})
        rec.update(agents=[], testing=False)  # nothing survives a restart

    update(job, change)


def unpark(job: str) -> None:
    update(job, lambda rec: rec.update(parked=None, noted_usd=None, mark_usd=rec["cost_usd"] or 0))


def refresh(job: str) -> dict:
    """Read the meter and the worktree again and return the record."""

    def change(rec):
        _see_cost(rec)
        _see_progress(rec, rec["dir"])
        return rec

    return update(job, change)


def _reading(session_id: str) -> float | None:
    path = paths.home() / ".local" / "state" / "claude-meter" / f"{session_id}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        value = data.get("cost_usd", data.get("total_cost_usd"))
        if value is None:
            value = data["cost"]["total_cost_usd"]
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        return None
    return value


def _see_cost(rec: dict) -> None:
    seen = False
    for session_id, entry in rec["sessions"].items():
        value = _reading(session_id)
        if value is None:
            continue
        if value < entry["usd"]:  # the reading started over under the same id
            entry["base"] += entry["usd"]
        entry["usd"] = value
        seen = True
    if seen:
        first = rec["cost_usd"] is None
        rec["cost_usd"] = sum(e["base"] + e["usd"] for e in rec["sessions"].values())
        if first and rec["progress"] > 0:  # spend before a late first reading already bought that progress
            rec["mark_usd"] = rec["cost_usd"]


def _git(directory, *args) -> str:
    try:
        out = subprocess.run(["git", "--no-optional-locks", "-C", str(directory), *args],
                             capture_output=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.decode("utf-8", "replace").strip() if out.returncode == 0 else ""


def _untracked(directory) -> str:
    """Size and content digest of each file git does not track or ignore: `status` shows only its name."""
    top = _git(directory, "rev-parse", "--show-toplevel")
    if not top:
        return ""
    out = []
    for name in _git(top, "ls-files", "-z", "-o", "--exclude-standard").split("\0")[:UNTRACKED_MAX]:
        path = Path(top) / name
        try:
            if not name or not path.is_file():
                continue
            with open(path, "rb") as handle:
                digest = hashlib.sha256(handle.read(UNTRACKED_BYTES)).hexdigest()
            out.append(f"{name} {path.stat().st_size} {digest}")
        except OSError:
            continue
    return "\n".join(out)


def named_dirs(command: str, where) -> list[str]:
    """The directories a command says it works in (`cd`, `pushd`, `-C`), resolved against `where`."""
    found = (os.path.join(str(where), os.path.expanduser(m[1].strip("\"'"))) for m in DIR_RE.finditer(command))
    return [d for d in found if os.path.isdir(d)]


def fingerprint(*directories) -> str:
    """Changes when a file in one of the worktrees is edited by any means; constant outside a repository."""
    text = "\n".join(
        "\n".join([*(_git(d, *args) for args in (("rev-parse", "HEAD"), ("status", "--porcelain"),
                                                  ("diff", "HEAD"))), _untracked(d)])
        for d in sorted({str(d) for d in directories}))
    return hashlib.sha256(text.encode()).hexdigest()


def progressed(rec: dict) -> None:
    rec.update(progress=rec["progress"] + 1, mark_usd=rec["cost_usd"] or 0, noted_usd=None)


def _see_progress(rec: dict, directory) -> None:
    """A new HEAD in a directory the job has worked in, or more closed items on its page (split layout: more done
    tasks in the plan files the page lists)."""
    heads = rec["heads"]
    moved = False
    for where in {*heads, str(directory)}:
        head = _git(where, "rev-parse", "HEAD")
        if head:
            moved |= heads.get(where, head) != head
            heads[where] = head
    try:
        closed = _closed(Path(rec["dir"]))
    except (OSError, ValueError, PageError):
        closed = rec["closed"]  # unreadable now: keep the last count
    if moved or closed > rec["closed"]:
        progressed(rec)
    rec["closed"] = closed  # the current count, so items closed after a trim count again


def _closed(directory: Path) -> int:
    page = _split_page(directory)
    if page is None:
        return len(CLOSED_RE.findall((directory / layout.load().files["progress"]).read_text(encoding="utf-8")))
    total = 0
    for row in progress_index.read_index(page):
        path = directory / row.path
        if path.is_file() and row.state.kind != "superseded":
            tasks = progress_index.read_plan(path.read_bytes().decode("utf-8")).tasks
            total += sum(t.state.kind == "done" for t in tasks)
    return total


def _orchkit(directory, args: list[str], env: dict, timeout: float) -> str | None:
    """A verb's output, run in `directory`; None when it did not succeed."""
    try:
        done = subprocess.run([str(CLI), "progress", *args], cwd=str(directory), env={**os.environ, **env},
                              capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def _wait_on_claim(directory, question: str, pick: str, reason: str, tried: str) -> str | None:
    """`progress wait` on the first open task of the plan this directory's branch has claimed; the task's ID, or
    None when there is no claim, no such task, or the verb failed. The timeouts stay inside the hook's 20 s."""
    from orchkit import progress_claims  # only the split layout needs it

    try:
        claims = json.loads(_orchkit(directory, ["claims", "--json"], {}, 4) or "[]")
        branch = progress_claims._branch(Path(directory))
        claim = next((c for c in claims if c["branch"] == branch), None)
        if claim is None:
            return None
        # The verbs refuse a task another session holds, so act as the claim's holder.
        env = {"CLAUDE_CODE_SESSION_ID": claim["session"], "CLAUDE_PID": str(claim["pid"])}
        ident = claim["plan"]
        if "." not in ident:
            ident = (_orchkit(directory, ["next", ident], env, 4) or "").partition(" ")[0]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    why = ["--question", question, "--pick", pick, "--reason", reason, "--tried", tried]
    if not ident or _orchkit(directory, ["wait", ident, *why], env, 8) is None:
        return None
    return ident


def ask(directory, question: str, pick: str, plan: str, blocks: str, workspace=None, *, reason: str,
        tried: str) -> str:
    """Record a question for the operator and return where it went. Legacy page: one row in its "Waiting on you"
    table (a page without the table gets the section). Split page, never written here: the claimed plan's first
    open task waits on it, else it goes to QUESTIONS.md in the workspace."""
    if _split_page(directory) is not None:
        ident = _wait_on_claim(directory, question, pick, reason, tried)
        if ident:
            return f"task {ident} (`orchkit progress show {ident}`)"
        target = Path(workspace or directory) / "QUESTIONS.md"
        said = progress_index.asked(question, pick, reason, tried)
        line = " ".join(f"- {said} (plan: {plan}; blocks: {blocks})".split())
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
        return str(target)
    page = Path(directory) / layout.load().files["progress"]
    cells = [progress_index.asked(question, pick, reason, tried), plan, blocks]
    row = "| " + " | ".join(" ".join(c.split()).replace("|", "\\|") for c in cells) + " |"
    lines = page.read_text(encoding="utf-8").splitlines() if page.exists() else []
    if WAITING_HEADER in lines:
        at = lines.index(WAITING_HEADER) + 2  # past the header and its rule
        while at < len(lines) and lines[at].startswith("|"):
            at += 1
        lines.insert(at, row)
    else:
        lines += ["", "## Waiting on you", "", WAITING_HEADER, "|---|---|---|", row]
    page.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return PAGE_WHERE


def checkpoint(rec: dict, directory) -> str | None:
    """After a batch of the main session's tool calls: the note or the park message, when one is due."""
    _see_cost(rec)
    _see_progress(rec, directory)
    cost = rec["cost_usd"]
    if cost is None or rec["parked"]:
        return None
    values = limits.load()
    spent = cost - rec["mark_usd"]
    if rec["noted_usd"] is None:
        if spent < values["note_usd"] or rec["agents"] or rec["testing"]:
            return None
        rec["noted_usd"] = cost
        return NOTE.format(spent=spent)
    if cost - rec["noted_usd"] < values["park_usd"]:
        return None
    rec["parked"] = {"at_usd": cost, "spent_usd": spent}
    where = PAGE_WHERE
    try:
        where = ask(rec["dir"],
                    f"Job {rec['job']} is parked: ${spent:.0f} spent with no commit or closed item. Restart it?",
                    "read its handoff first, then restart with a narrower first step", rec["job"], "this job only",
                    workspace=rec.get("workspace"), reason="approval",  # a restart spends money
                    tried=f"told the job to change its approach; it then spent ${cost - rec['noted_usd']:.0f} more "
                          "with no commit or closed item")
    except (OSError, ValueError):
        pass  # the park stands without its row
    return PARK.format(spent=spent, where=where)
