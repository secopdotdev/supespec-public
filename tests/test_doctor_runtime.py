"""Health Check, Runtime (BU-06) checks for the Supespec Agent Bundle (spec 011).

`doctor audit-dispatch`, `doctor listing` and `doctor live-dispatch` are the
runtime half of the health gate. `audit-dispatch` is the external proof that a
child ran on the model and effort it was routed to, so its worst failure is a
pass on a transcript that never recorded one of the two. Most of this file is
therefore wrong input that must fail and say why.

The transcript fixtures copy the shape of a real Claude Code subagent
transcript (JSON Lines): each model turn is a `type: assistant` line with
`message.model` holding the full model id, and the request that carried the
effort is a `type: api-request-blob` line with `message.output_config.effort`.
The assistant lines also carry a top-level `effort`; the audit must not accept
that in place of `output_config.effort`. A sibling `<stem>.meta.json` records the
requested `model` and `effort`. All content here is invented.

`listing` and `live-dispatch` run against a stub `claude` on PATH: no test ever
calls the real one. Every run points HOME (and so the config dir) at a temp
directory and strips the session and config variables from the inherited
environment. Nothing here skips.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "supespec"
DOCTOR = PLUGIN / "scripts" / "doctor"

STRIPPED_ENV = (
    "CLAUDE_CODE_SUBAGENT_MODEL",
    "CLAUDE_CODE_SUBAGENT_MODEL_FORCE",
    "CLAUDE_CODE_EFFORT_LEVEL",
    "CLAUDE_CONFIG_DIR",
    "CLAUDE_CODE_SESSION_ID",
)

# ---------------------------------------------------------------- harness


def run_doctor(args, home, path_dirs=(), env_extra=None, cwd=None):
    """Run `doctor` under `python3 -I` with HOME at `home` and PATH limited to `path_dirs`."""
    # Every CLAUDE* variable of the host session is dropped too, not only STRIPPED_ENV: the doctor deliberately keeps some
    # (KEEP_ENV, e.g. CLAUDE_CODE_PROXY_RESOLVES_HOSTS behind a proxy), so a host that sets one would leak it into the scrub tests.
    env = {k: v for k, v in os.environ.items() if k not in STRIPPED_ENV and not k.upper().startswith("CLAUDE")}
    env["HOME"] = str(home)
    env["PATH"] = os.pathsep.join(str(d) for d in path_dirs) if path_dirs else str(home / "no-such-bin")
    env.update(env_extra or {})
    cmd = [sys.executable, "-I", str(DOCTOR), *[str(a) for a in args]]
    return subprocess.run(cmd, capture_output=True, text=True, cwd=str(cwd or home), env=env, timeout=120)


def out(proc):
    return proc.stdout + proc.stderr


def find(proc, level, check="audit-dispatch"):
    return [ln for ln in out(proc).splitlines() if ln.startswith(f"{level} {check}")]


# ---------------------------------------------------------------- transcript fixtures


def assistant_line(model, effort, n):
    return {
        "type": "assistant",
        "agentId": "a1",
        "isSidechain": True,
        "effort": effort,
        "perTurnEffort": effort,
        "requestedModel": model,
        "requestRef": f"ref-{n}",
        "message": {
            "id": f"msg_{n}",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [{"type": "text", "text": "ok"}],
        },
    }


def write_transcript(path, model="claude-sonnet-5-5", effort="high", turns=3, models=None, efforts=None,
                     top_effort="same", junk_line=False, meta=None):
    """Write a transcript in the real shape. `effort=None` leaves out every `output_config`.

    `models` is a per-turn list overriding `model`; `efforts` is one effort per request blob.
    The assistant lines carry a top-level `effort` unless `top_effort` is None.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {"type": "user", "agentId": "a1", "isSidechain": True, "message": {"role": "user", "content": "do the thing"}},
        {"type": "api-request-blob", "agentId": "a1", "hash": "h0", "message": {"role": "user", "content": [{"type": "text", "text": "x"}]}},
    ]
    blob_efforts = efforts if efforts is not None else ([effort] if effort is not None else [])
    for i, eff in enumerate(blob_efforts):
        rows.append({
            "type": "api-request-blob", "agentId": "a1", "hash": f"h{i + 1}",
            "message": {"role": "user", "content": [{"type": "text", "text": "y"}], "output_config": {"effort": eff}},
        })
    shown = effort if top_effort == "same" else top_effort
    for n in range(turns):
        m = models[n] if models else model
        rows.append(assistant_line(m, shown, n))
    text = "\n".join(json.dumps(r) for r in rows) + "\n"
    if junk_line:
        text += "{this is not json\n"
    path.write_text(text, encoding="utf-8")
    if meta is not None:
        path.with_suffix(".meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return path


def audit(tmp_path, transcripts, *flags, env_extra=None):
    return run_doctor(["audit-dispatch", *flags, *transcripts], tmp_path, env_extra=env_extra)


# ---------------------------------------------------------------- audit-dispatch: right input


@pytest.mark.parametrize(
    "model,route_model",
    [
        ("claude-sonnet-5-5", "sonnet"),
        ("claude-opus-5-5", "opus"),
        ("claude-haiku-4-5-20251001", "haiku"),
        ("claude-sonnet-5-5", "claude-sonnet-5-5"),
        ("claude-sonnet-5-5", "claude-sonnet-4-6"),  # a full id on both sides: the family decides
        ("sonnet", "claude-sonnet-5-5"),
    ],
)
def test_full_model_id_matches_its_alias_family(tmp_path, model, route_model):
    t = write_transcript(tmp_path / "t.jsonl", model=model, effort="high")
    r = audit(tmp_path, [t], "--route", f"supespec:reviewer-sonnet model={route_model} effort=high")
    assert r.returncode == 0, out(r)
    assert find(r, "PASS")
    assert not find(r, "FAIL")


def test_pass_line_reports_the_observed_model_and_effort(tmp_path):
    t = write_transcript(tmp_path / "agent-abc.jsonl", model="claude-sonnet-5-5", effort="medium")
    r = audit(tmp_path, [t], "--route", "supespec:executor-sonnet model=sonnet effort=medium")
    line = find(r, "PASS")[0]
    assert "agent-abc" in line and "claude-sonnet-5-5" in line and "medium" in line


def test_route_line_may_be_the_full_ledger_line(tmp_path):
    t = write_transcript(tmp_path / "t.jsonl", model="claude-opus-5-5", effort="high")
    route = "route: T1 start agent=supespec:auditor-opus model=opus effort=high source=default"
    r = audit(tmp_path, [t], "--route", route)
    assert r.returncode == 0, out(r)


def test_unpinned_effort_route_accepts_any_recorded_effort(tmp_path):
    t = write_transcript(tmp_path / "t.jsonl", effort="high")
    r = audit(tmp_path, [t], "--route", "supespec:executor-sonnet model=sonnet")
    assert r.returncode == 0, out(r)


def test_meta_json_beside_the_transcript_is_the_route_when_none_is_given(tmp_path):
    t = write_transcript(tmp_path / "agent-1.jsonl", model="claude-sonnet-5-5", effort="high",
                         meta={"agentType": "reviewer-sonnet", "model": "sonnet", "effort": "high"})
    r = audit(tmp_path, [t])
    assert r.returncode == 0, out(r)
    assert "route-source=meta (self-reported)" in find(r, "PASS")[0]


def test_other_route_sources_carry_no_self_reported_marker(tmp_path):
    t = write_transcript(tmp_path / "agent-1.jsonl", effort="high", meta={"model": "sonnet", "effort": "high"})
    r = audit(tmp_path, [t], "--route", "x model=sonnet effort=high")
    assert "self-reported" not in out(r) and "route-source=--route" in find(r, "PASS")[0]


def test_the_self_reported_marker_is_on_a_failing_line_too(tmp_path):
    t = write_transcript(tmp_path / "agent-1.jsonl", model="claude-opus-5-5", effort="high", meta={"model": "sonnet", "effort": "high"})
    r = audit(tmp_path, [t])
    assert r.returncode == 1, out(r)
    assert "route-source=meta (self-reported)" in find(r, "FAIL")[0]


def test_ci_without_a_route_or_routes_file_is_a_usage_error(tmp_path):
    t = write_transcript(tmp_path / "agent-1.jsonl", effort="high", meta={"model": "sonnet", "effort": "high"})
    r = audit(tmp_path, [t], "--ci")
    assert r.returncode == 2, out(r)
    assert "--route" in out(r) and "--routes-file" in out(r)


def test_ci_never_falls_back_to_the_meta_file(tmp_path):
    a = write_transcript(tmp_path / "agent-aaa.jsonl", effort="high", meta={"model": "sonnet", "effort": "high"})
    b = write_transcript(tmp_path / "agent-bbb.jsonl", effort="high", meta={"model": "sonnet", "effort": "high"})
    routes = tmp_path / "routes.txt"
    routes.write_text("agent-aaa x model=sonnet effort=high\n")  # nothing for agent-bbb
    r = audit(tmp_path, [a, b], "--ci", "--routes-file", routes)
    assert r.returncode == 1, out(r)
    assert len(find(r, "PASS")) == 1 and "agent-bbb" in find(r, "FAIL")[0]


def test_ci_with_a_route_passes(tmp_path):
    t = write_transcript(tmp_path / "t.jsonl", effort="high")
    r = audit(tmp_path, [t], "--ci", "--route", "x model=sonnet effort=high")
    assert r.returncode == 0, out(r)


def test_routes_file_pairs_each_transcript_with_its_own_route(tmp_path):
    a = write_transcript(tmp_path / "agent-aaa.jsonl", model="claude-sonnet-5-5", effort="high")
    b = write_transcript(tmp_path / "agent-bbb.jsonl", model="claude-opus-5-5", effort="medium")
    routes = tmp_path / "routes.txt"
    routes.write_text(
        "# one transcript per line: its file stem or path, then its resolve-route line\n"
        "agent-aaa supespec:reviewer-sonnet model=sonnet effort=high\n"
        "\n"
        f"{b} supespec:auditor-opus model=opus effort=medium\n"
    )
    r = audit(tmp_path, [a, b], "--routes-file", routes)
    assert r.returncode == 0, out(r)
    assert len(find(r, "PASS")) == 2


def test_a_directory_is_searched_for_transcripts(tmp_path):
    d = tmp_path / "subagents"
    write_transcript(d / "agent-1.jsonl", effort="high")
    write_transcript(d / "agent-2.jsonl", effort="high")
    (d / "agent-1.meta.json").write_text(json.dumps({"agentType": "x"}))  # a meta file is not a transcript
    r = audit(tmp_path, [d], "--route", "supespec:x model=sonnet effort=high")
    assert r.returncode == 0, out(r)
    assert len(find(r, "PASS")) == 2


def test_synthetic_model_turn_is_ignored(tmp_path):
    t = write_transcript(tmp_path / "t.jsonl", models=["claude-sonnet-5-5", "<synthetic>"], turns=2, effort="high")
    r = audit(tmp_path, [t], "--route", "x model=sonnet effort=high")
    assert r.returncode == 0, out(r)


def test_transcripts_are_found_under_the_config_dir_by_session_id(tmp_path):
    home = tmp_path / "home"
    sub = home / ".claude" / "projects" / "-some-project" / "sess-123" / "subagents"
    write_transcript(sub / "agent-1.jsonl", effort="high")
    other = home / ".claude" / "projects" / "-some-project" / "sess-999" / "subagents"
    write_transcript(other / "agent-9.jsonl", model="claude-opus-5-5", effort="low")  # another session: never read
    r = run_doctor(["audit-dispatch", "--route", "x model=sonnet effort=high"], home, env_extra={"CLAUDE_CODE_SESSION_ID": "sess-123"})
    assert r.returncode == 0, out(r)
    assert len(find(r, "PASS")) == 1 and "agent-9" not in out(r)


def test_session_id_flag_and_config_dir_override(tmp_path):
    cfg = tmp_path / "elsewhere"
    write_transcript(cfg / "projects" / "p" / "s1" / "subagents" / "agent-1.jsonl", effort="high")
    r = run_doctor(["audit-dispatch", "--session-id", "s1", "--route", "x model=sonnet effort=high"], tmp_path,
                   env_extra={"CLAUDE_CONFIG_DIR": str(cfg)})
    assert r.returncode == 0, out(r)


# ---------------------------------------------------------------- audit-dispatch: wrong input


def test_missing_output_config_effort_fails(tmp_path):
    t = write_transcript(tmp_path / "t.jsonl", effort=None, top_effort="high")  # a top-level `effort` is not output_config.effort
    r = audit(tmp_path, [t], "--route", "supespec:reviewer-sonnet model=sonnet effort=high")
    assert r.returncode == 1, out(r)
    assert "output_config.effort" in find(r, "FAIL")[0]


def test_missing_effort_fails_even_when_the_route_leaves_effort_unpinned(tmp_path):
    t = write_transcript(tmp_path / "t.jsonl", effort=None, top_effort=None)
    r = audit(tmp_path, [t], "--route", "supespec:executor-sonnet model=sonnet")
    assert r.returncode == 1, out(r)
    assert "output_config.effort" in find(r, "FAIL")[0]


def test_missing_effort_fails_for_meta_route_too(tmp_path):
    t = write_transcript(tmp_path / "agent-1.jsonl", effort=None,
                         meta={"agentType": "reviewer-sonnet", "model": "sonnet", "effort": "high"})
    r = audit(tmp_path, [t])
    assert r.returncode == 1, out(r)


def test_empty_transcript_fails(tmp_path):
    t = tmp_path / "t.jsonl"
    t.write_text("")
    r = audit(tmp_path, [t], "--route", "x model=sonnet effort=high")
    assert r.returncode == 1, out(r)
    assert "message.model" in find(r, "FAIL")[0]


def test_transcript_with_no_assistant_turn_fails(tmp_path):
    t = write_transcript(tmp_path / "t.jsonl", turns=0, effort="high")
    r = audit(tmp_path, [t], "--route", "x model=sonnet effort=high")
    assert r.returncode == 1, out(r)
    assert "message.model" in find(r, "FAIL")[0]


def test_a_turn_with_no_model_fails(tmp_path):
    t = write_transcript(tmp_path / "t.jsonl", models=["claude-sonnet-5-5", ""], turns=2, effort="high")
    r = audit(tmp_path, [t], "--route", "x model=sonnet effort=high")
    assert r.returncode == 1, out(r)


@pytest.mark.parametrize(
    "model,route_model",
    [("claude-opus-5-5", "sonnet"), ("claude-sonnet-5-5", "opus"), ("claude-haiku-4-5", "sonnet"), ("claude-sonnet-5-5", "haiku")],
)
def test_wrong_model_family_fails(tmp_path, model, route_model):
    t = write_transcript(tmp_path / "t.jsonl", model=model, effort="high")
    r = audit(tmp_path, [t], "--route", f"x model={route_model} effort=high")
    assert r.returncode == 1, out(r)
    line = find(r, "FAIL")[0]
    assert model in line and route_model in line


@pytest.mark.parametrize("route_model", ["sonnet", "opus"])
def test_a_model_id_naming_two_families_matches_neither(tmp_path, route_model):
    t = write_transcript(tmp_path / "t.jsonl", model="claude-sonnet-opus-x", effort="high")
    r = audit(tmp_path, [t], "--route", f"x model={route_model} effort=high")
    assert r.returncode == 1, out(r)
    assert "claude-sonnet-opus-x" in find(r, "FAIL")[0]


def test_one_turn_on_another_model_fails(tmp_path):
    t = write_transcript(tmp_path / "t.jsonl", models=["claude-sonnet-5-5", "claude-opus-5-5", "claude-sonnet-5-5"], effort="high")
    r = audit(tmp_path, [t], "--route", "x model=sonnet effort=high")
    assert r.returncode == 1, out(r)
    assert "claude-opus-5-5" in find(r, "FAIL")[0]


def test_wrong_effort_fails(tmp_path):
    t = write_transcript(tmp_path / "t.jsonl", effort="medium")
    r = audit(tmp_path, [t], "--route", "x model=sonnet effort=high")
    assert r.returncode == 1, out(r)
    line = find(r, "FAIL")[0]
    assert "medium" in line and "high" in line


def test_one_request_on_another_effort_fails(tmp_path):
    t = write_transcript(tmp_path / "t.jsonl", efforts=["high", "low"])
    r = audit(tmp_path, [t], "--route", "x model=sonnet effort=high")
    assert r.returncode == 1, out(r)


def test_no_route_to_compare_with_fails(tmp_path):
    t = write_transcript(tmp_path / "agent-1.jsonl", effort="high")  # no --route, no routes file, no meta.json
    r = audit(tmp_path, [t])
    assert r.returncode == 1, out(r)
    assert "route" in find(r, "FAIL")[0]


def test_meta_json_without_a_model_is_no_route(tmp_path):
    t = write_transcript(tmp_path / "agent-1.jsonl", effort="high", meta={"agentType": "x"})
    r = audit(tmp_path, [t])
    assert r.returncode == 1, out(r)


def test_one_bad_transcript_fails_the_run_but_the_good_one_still_passes(tmp_path):
    good = write_transcript(tmp_path / "agent-good.jsonl", effort="high")
    bad = write_transcript(tmp_path / "agent-bad.jsonl", effort=None)
    r = audit(tmp_path, [good, bad], "--route", "x model=sonnet effort=high")
    assert r.returncode == 1, out(r)
    assert len(find(r, "PASS")) == 1 and "agent-good" in find(r, "PASS")[0]
    assert len(find(r, "FAIL")) == 1 and "agent-bad" in find(r, "FAIL")[0]


def test_an_unparseable_line_fails_closed_without_strict(tmp_path):
    t = write_transcript(tmp_path / "t.jsonl", effort="high", junk_line=True)
    r = audit(tmp_path, [t], "--route", "x model=sonnet effort=high")
    assert r.returncode == 1, out(r)
    assert not find(r, "PASS")
    assert "not JSON" in find(r, "FAIL")[0]


def test_a_truncated_line_carrying_the_wrong_model_cannot_pass(tmp_path):
    t = write_transcript(tmp_path / "t.jsonl", model="claude-opus-5-5", effort="high")
    with open(t, "a", encoding="utf-8") as fh:  # the last write was cut off mid-line, and it named another model
        fh.write('{"type":"assistant","message":{"role":"assistant","model":"claude-haiku-4-5","content":[{"type":"te\n')
    r = audit(tmp_path, [t], "--route", "x model=opus effort=high")
    assert r.returncode == 1, out(r)
    assert not find(r, "PASS")
    assert "1 line" in find(r, "FAIL")[0]


def test_routes_file_entry_beats_the_flag_route(tmp_path):
    t = write_transcript(tmp_path / "agent-aaa.jsonl", model="claude-opus-5-5", effort="high")
    routes = tmp_path / "routes.txt"
    routes.write_text("agent-aaa x model=opus effort=high\n")
    r = audit(tmp_path, [t], "--routes-file", routes, "--route", "x model=sonnet effort=high")
    assert r.returncode == 0, out(r)


# ---------------------------------------------------------------- audit-dispatch: usage and environment


def test_no_transcripts_and_no_session_is_a_usage_error(tmp_path):
    r = run_doctor(["audit-dispatch"], tmp_path)
    assert r.returncode == 2, out(r)
    assert "CLAUDE_CODE_SESSION_ID" in out(r)


def test_session_with_no_transcripts_is_an_error_not_a_pass(tmp_path):
    (tmp_path / ".claude" / "projects" / "p").mkdir(parents=True)
    r = run_doctor(["audit-dispatch", "--session-id", "nope", "--route", "x model=sonnet effort=high"], tmp_path)
    assert r.returncode == 2, out(r)
    assert find(r, "ERROR")


def test_missing_transcript_path_is_a_usage_error(tmp_path):
    r = audit(tmp_path, [tmp_path / "nope.jsonl"], "--route", "x model=sonnet effort=high")
    assert r.returncode == 2, out(r)
    assert "nope.jsonl" in out(r)


def test_directory_with_no_transcripts_is_a_usage_error(tmp_path):
    (tmp_path / "empty").mkdir()
    r = audit(tmp_path, [tmp_path / "empty"], "--route", "x model=sonnet effort=high")
    assert r.returncode == 2, out(r)


@pytest.mark.parametrize("route", ["", "supespec:x effort=high", "supespec:x model=", "supespec:x model=gpt-5 effort=high"])
def test_bad_route_is_rejected(tmp_path, route):
    t = write_transcript(tmp_path / "t.jsonl", effort="high")
    r = audit(tmp_path, [t], "--route", route)
    assert r.returncode in (1, 2), out(r)  # never 0
    assert r.returncode != 0


def test_missing_routes_file_is_a_usage_error(tmp_path):
    t = write_transcript(tmp_path / "t.jsonl", effort="high")
    r = audit(tmp_path, [t], "--routes-file", tmp_path / "nope.txt")
    assert r.returncode == 2, out(r)


def test_routes_file_line_without_a_route_is_a_usage_error(tmp_path):
    t = write_transcript(tmp_path / "t.jsonl", effort="high")
    routes = tmp_path / "routes.txt"
    routes.write_text("t only-a-name\n")
    r = audit(tmp_path, [t], "--routes-file", routes)
    assert r.returncode == 2, out(r)


# ---------------------------------------------------------------- stub claude


STUB_SOURCE = '''#!__PY__
"""A stand-in for `claude`. It records its argv and acts out the mode the test picks."""
import json, os, re, sys
from pathlib import Path

argv = sys.argv[1:]
if os.environ.get("STUB_LOG"):
    with open(os.environ["STUB_LOG"], "a") as fh:
        fh.write(json.dumps(argv) + "\\n")
mode = os.environ.get("STUB_MODE", "ok")
prompt = argv[-1] if argv else ""
live = re.search(r"subagent_type: supespec:(\\S+)", prompt)
if os.environ.get("STUB_ENV_LOG"):  # the inherited-session variables this run still sees
    with open(os.environ["STUB_ENV_LOG"], "a") as fh:
        fh.write(json.dumps(sorted(k for k in os.environ if k.upper().startswith("CLAUDE"))) + "\\n")

if argv == ["--version"]:  # the doctor never asks for it; a call here would be recorded in STUB_LOG and fail the test that checks
    print("9.9.9 (Claude Code)")
    sys.exit(0)

if prompt.startswith("Preamble measurement"):  # the measuring parent: one child per call block, first-request usage from STUB_FIRST
    if mode == "exit1":
        print("stub: refusing", file=sys.stderr)
        sys.exit(1)
    sid = argv[argv.index("--session-id") + 1]
    cfg = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path(os.environ["HOME"]) / ".claude")
    first = json.loads(os.environ.get("STUB_FIRST", "{}"))
    child_model = json.loads(os.environ.get("STUB_CHILD_MODEL_OF", "{}"))
    child_shape = json.loads(os.environ.get("STUB_SHAPE_OF", "{}"))
    skip = os.environ.get("STUB_SKIP", "").split(",")
    loaded = json.loads(os.environ.get("STUB_LOADED", "{}"))  # agent type -> [[path, text], ...] the child is given as CLAUDE.md files
    per_copy = int(os.environ.get("STUB_BRIEF_TOKENS", "16"))
    blocks = re.findall(r"subagent_type: (\\S+)\\nmodel: (\\S+)\\neffort: (\\S+)\\nprompt \\(verbatim\\): (.*)", prompt)
    calls = [{"subagent_type": a, "model": m, "effort": e, "prompt": p, "run_in_background": False} for a, m, e, p in blocks]
    parent = cfg / "projects" / "stub-project" / (sid + ".jsonl")
    parent.parent.mkdir(parents=True, exist_ok=True)
    parent.write_text(json.dumps({"type": "assistant", "message": {"role": "assistant", "model": "claude-sonnet-5-5", "content": [
        {"type": "tool_use", "id": "toolu_p%d" % i, "name": "Agent", "input": c} for i, c in enumerate(calls)]}}) + "\\n")
    sub = cfg / "projects" / "stub-project" / sid / "subagents"
    sub.mkdir(parents=True, exist_ok=True)
    for i, c in enumerate(calls):
        kind = c["subagent_type"]
        if kind in skip:
            continue
        copies = c["prompt"].count("Reply with the word ok.")
        tokens = first.get(kind, 5000) + per_copy * (copies - 1) + int(os.environ.get("STUB_MANY_EXTRA", "0")) * (copies > 1)
        usage = {"input_tokens": 3, "cache_creation_input_tokens": tokens - 3 - 100, "cache_read_input_tokens": 100, "output_tokens": 4}
        rows = [{"type": "user", "message": {"role": "user", "content": c["prompt"]}}]
        if loaded.get(kind):
            body = "".join("Contents of %s (project instructions, checked into the codebase):\\n\\n%s\\n\\n" % (pth, txt) for pth, txt in loaded[kind])
            rows.append({"type": "attachment", "attachment": {"type": "nested_memory", "files": []},
                         "rendered": [{"content": "<system-reminder>\\nCodebase and user instructions are shown below.\\n\\n" + body + "</system-reminder>"}]})
        rows += [
            {"type": "api-request-blob", "message": {"role": "user", "content": [], "output_config": {"effort": "low"}}},
            {"type": "assistant", "message": {"role": "assistant", "model": child_model.get(kind, "claude-haiku-5-5"), "usage": usage,
                                              "content": [{"type": "text", "text": "ok"}]}},
        ]
        stem = "agent-%02d-%s" % (i, kind.replace(":", "-"))
        (sub / (stem + ".jsonl")).write_text("\\n".join(json.dumps(r) for r in rows) + "\\n")
        (sub / (stem + ".meta.json")).write_text(json.dumps({"agentType": kind, "model": "haiku", "effort": "low",
                                                           "requestShape": child_shape.get(kind, "foreground"), "finished": True}))
    print("done")
    sys.exit(0)

if "--output-format" in argv:  # a measuring parent: the usage of its one request, with or without the plugin
    if mode == "exit1":
        print("stub: refusing", file=sys.stderr)
        sys.exit(1)
    total = int(os.environ.get("STUB_TOK_WITH", "1745")) if "--plugin-dir" in argv else int(os.environ.get("STUB_TOK_WITHOUT", "1000"))
    counter = os.environ.get("STUB_COUNTER")
    if counter and int(os.environ.get("STUB_COLD_DELTA", "0")):  # the first run in a fresh config dir reads fewer tokens (no memory block yet)
        if not os.path.exists(counter):
            total -= int(os.environ["STUB_COLD_DELTA"])
        open(counter, "a").close()
    usage = {"input_tokens": 3, "cache_creation_input_tokens": total - 3 - 40, "cache_read_input_tokens": 40, "output_tokens": 4,
             "iterations": [{"type": "message"} for _ in range(int(os.environ.get("STUB_ITERATIONS", "1")))]}
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ok", "usage": usage}))
    sys.exit(0)

if not live:  # listing
    if mode == "exit1":
        print("stub: refusing", file=sys.stderr)
        sys.exit(1)
    omit = os.environ.get("STUB_OMIT", "")
    for name in os.environ.get("STUB_AGENTS", "").split(","):
        if name and name != omit:
            print("supespec:" + name)
    sys.exit(0)

name = live.group(1)
report = re.search(r"report path: (\\S+)", prompt).group(1)
sid = argv[argv.index("--session-id") + 1]
only = os.environ.get("STUB_ONLY")
if only and only != name:
    mode = "ok"
if mode == "exit1":
    print("stub: refusing", file=sys.stderr)
    sys.exit(1)

Path(report).parent.mkdir(parents=True, exist_ok=True)
if mode == "no_report":
    pass
elif mode == "bad_report":
    Path(report).write_text("nothing valid here\\n")
else:
    reports = json.loads(os.environ["STUB_REPORTS"])
    text = reports[mode[len("report_as_"):] if mode.startswith("report_as_") else name]  # report_as_<kind> writes that kind in place of its own
    Path(report).write_text(text.replace("__PATH__", report))

cfg = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path(os.environ["HOME"]) / ".claude")
# The parent's own transcript: <config dir>/projects/<project>/<session>.jsonl, holding its one Agent call (real shape: a tool_use block).
call = {"subagent_type": "supespec:" + name, "description": "smoke", "run_in_background": False, "prompt": prompt}
if mode != "parent_no_model":
    call["model"] = "opus" if mode == "parent_wrong_model" else "haiku"
if mode != "parent_no_effort":
    call["effort"] = "low"
parent = cfg / "projects" / "stub-project" / (sid + ".jsonl")
parent.parent.mkdir(parents=True, exist_ok=True)
parent.write_text(json.dumps({"type": "assistant", "message": {"role": "assistant", "model": "claude-sonnet-5-5", "content": [
    {"type": "tool_use", "id": "toolu_p1", "name": "Agent", "input": call}]}}) + "\\n")

if mode != "no_transcript":
    sub = cfg / "projects" / "stub-project" / sid / "subagents"
    sub.mkdir(parents=True, exist_ok=True)
    model = {"wrong_model": "claude-sonnet-5-5"}.get(mode, "claude-haiku-4-5-20251001")
    effort = {"wrong_effort": "high"}.get(mode, "low")
    rows = [{"type": "user", "message": {"role": "user", "content": "brief"}}]
    if mode != "no_effort":
        rows.append({"type": "api-request-blob", "message": {"role": "user", "content": [], "output_config": {"effort": effort}}})
    rows.append({"type": "assistant", "effort": effort, "message": {"role": "assistant", "model": model, "content": []}})
    if mode != "no_validate_call":
        # The child's validate-report call (real shape: a tool_use block in an assistant line, its tool_result in a user line).
        refused = mode == "validate_refused"
        command = "python3 -I /plugin/scripts/validate-report " + report
        result = ("This Bash command contains multiple operations. The following parts require approval: " + command
                  if refused else "OK validate-report: " + report + " is a valid implement")
        rows.append({"type": "assistant", "message": {"role": "assistant", "model": model, "content": [
            {"type": "tool_use", "id": "toolu_v1", "name": "Bash", "input": {"command": command}}]}})
        rows.append({"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "toolu_v1", "content": result, "is_error": refused}]}})
    # The child's own final reply (what it hands back to the parent); the parent's stdout is not the child's word.
    final = "Status: BLOCKED. The report is written but not validated." if mode in ("validate_refused", "child_blocked") else "Status: DONE\\nReport: " + report
    rows.append({"type": "assistant", "message": {"role": "assistant", "model": model, "content": [
        {"type": "thinking", "thinking": ""}, {"type": "text", "text": final}]}})
    (sub / ("agent-" + name + ".jsonl")).write_text("\\n".join(json.dumps(r) for r in rows) + "\\n")
    agent_type = "general-purpose" if mode == "fallback" else "supespec:" + name
    meta = {"agentType": agent_type, "model": "haiku", "effort": "low",
            "requestShape": "background" if mode == "background" else "foreground", "finished": True}
    if mode == "no_agent_type":
        del meta["agentType"]
    if mode != "no_meta":
        (sub / ("agent-" + name + ".meta.json")).write_text(json.dumps(meta))
print(os.environ.get("STUB_PARENT", "all done"))  # the parent's own words; the doctor must not judge by them
'''

GOOD_REPORT = """Status: DONE
Kind: implement
Handoff: live-dispatch smoke test
Source: doctor live-dispatch
Commit: none

## Summary
Smoke test only.

## Files touched
- `none`

## Concerns
None.

## Evidence
```
$ git status --short
(no output)
$ git log --oneline -3
abc1234 smoke
```
```
$ true
(no output)
```
```
$ git status --short
(no output)
$ git log --oneline -3
abc1234 smoke
```

Report: __PATH__
"""

GOOD_REVIEW = """Status: DONE
Kind: review
Verdict: approve
Counts: blocking=0 minor=0 attacks=0
Reviewed: abc1234 against live-dispatch smoke test

## Findings
| # | Severity | Finding | File:line | Reproduce | Fix |
|---|---|---|---|---|---|
None.

## Attacks
Attacks: none enumerated

## Evidence
```
$ git status --short
(no output)
$ git log --oneline -3
abc1234 smoke
```
```
$ git status --short
(no output)
$ git log --oneline -3
abc1234 smoke
```

Report: __PATH__
"""

GOOD_RESEARCH = """Status: DONE
Kind: research
Date: 2026-11-15

## Claims
| Claim | Source | Kind | Status |
|---|---|---|---|
| smoke test only | `true` | local | verified |

## Evidence
```
$ true
(no output)
```

Report: __PATH__
"""

# A well-formed Task Handoff: valid on its own, but not the report any agent owes.
HANDOFF_IN_PLACE = """Handoff: live-dispatch smoke test
Objective: smoke test only
Source: doctor live-dispatch
Worktree path: /tmp/none
Report path: __PATH__

## Task
Tier: T2 standard - smoke test
Check command: `$ true`

**Files:**
- Create: `none`

**Interfaces:**
- Consumes: None.
- Produces: nothing

**Steps:**
- [ ] **Step 1: Do nothing**
"""

REPORT_TEXT_BY_KIND = {"implement": GOOD_REPORT, "review": GOOD_REVIEW, "research": GOOD_RESEARCH}


def contract_kind(name):
    """The report kind an agent owes, from its row in the shipped contract."""
    rows = json.loads((PLUGIN / "reference" / "agent-contract.json").read_text(encoding="utf-8"))["agents"]
    return re.fullmatch(r"report-([a-z]+)\.md", rows[name]["template"]).group(1)


def make_stub_dir(tmp_path):
    d = tmp_path / "stub-bin"
    d.mkdir(exist_ok=True)
    exe = d / "claude"
    exe.write_text(STUB_SOURCE.replace("__PY__", sys.executable))
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    return d


LEDGER = "reference/preamble-ledger.json"
BRIEF = "Reply with the word ok. Do nothing else."


def stub_listing_text(names):
    """The listing text of the fixture agents, written out by hand here (their files carry no `tools` key, so the harness shows `*`)."""
    return "".join(f"- supespec:{n}: Stub agent {n}; routing in the map. (Tools: *)\n" for n in sorted(names))


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


BASELINE = "plugin baseline (neutral project, stock config)"
AUTHOR_KEYS = {"includeGitInstructions": False, "skillListingBudgetFraction": 0.0001, "syncClaudeAiSkills": False,
               "skillOverrides": {"a-skill": "off", "b-skill": "name-only"}}


def matching_context(root):
    """The context `doctor preamble` computes for a run in this fixture (cwd = the test's tmp dir, a neutral project; no config dir named)."""
    return {"cwd_chars": len(str(root.parent.resolve())), "plugin_root_chars": len(str(root.resolve())),
            "config_dir_kind": "home", "claude_md_sha256": []}


def figures_hash(doc):
    """The figures_sha256 the doctor writes: the hash over every recorded token figure, written out here independently of the doctor."""
    figures = {
        "brief_tokens": doc["brief_tokens"], "claude_md_tokens": doc["claude_md_tokens"]["tokens"],
        "listing_tokens": doc["listing"]["tokens"], "listing_bytes": doc["listing"]["bytes"],
        "roles": {n: [r["first_request_tokens"], r["preamble_tokens"]] for n, r in sorted(doc["roles"].items())},
    }
    return hashlib.sha256(json.dumps(figures, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def write_ledger(root, names, listing_tokens=745, brief_tokens=16, claude_md_tokens=0, context=None):
    """A ledger for the fixture plugin, as the doctor's `--measure --write-ledger` would write it (schema 3: no claude version, a context, figures_sha256)."""
    text = stub_listing_text(names)
    doc = {
        "schema": 3, "brief": BRIEF, "brief_tokens": brief_tokens, "context": context or matching_context(root),
        "listing": {"text_sha256": sha(text), "bytes": len(text.encode()), "lines": len(names), "tokens": listing_tokens},
        "claude_md_tokens": {"tokens": claude_md_tokens},
        "roles": {
            n: {"file_sha256": sha((root / "agents" / f"{n}.md").read_bytes()), "omit_claude_md": False,
                "first_request_tokens": 5000 + i, "preamble_tokens": 5000 + i - brief_tokens}
            for i, n in enumerate(sorted(names))
        },
    }
    doc["figures_sha256"] = figures_hash(doc)
    path = root / LEDGER
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return doc


def make_plugin(tmp_path, names, ledger=True):
    """A fixture plugin root holding one agent file per name (the doctor only lists their stems and reads the frontmatter) and its ledger."""
    root = tmp_path / "plugin"
    (root / "agents").mkdir(parents=True, exist_ok=True)
    (root / "permissions.example.json").write_text((PLUGIN / "permissions.example.json").read_text(encoding="utf-8"), encoding="utf-8")
    (root / "reference").mkdir(exist_ok=True)
    (root / "reference" / "agent-contract.json").write_text((PLUGIN / "reference" / "agent-contract.json").read_text(encoding="utf-8"), encoding="utf-8")
    for n in names:
        (root / "agents" / f"{n}.md").write_text(
            f"---\nname: {n}\ndescription: Stub agent {n}; routing in the map.\nmodel: sonnet\neffort: medium\n---\n\n# Role\nStub.\n"
        )
    if ledger:
        write_ledger(root, names)
    return root


def stub_env(tmp_path, names, **extra):
    reports = {n: REPORT_TEXT_BY_KIND[contract_kind(n)] for n in names if n in NAMES}  # each agent writes the kind it owes
    reports.update(REPORT_TEXT_BY_KIND, handoff=HANDOFF_IN_PLACE)
    env = {"STUB_AGENTS": ",".join(names), "STUB_LOG": str(tmp_path / "stub.log"), "STUB_REPORTS": json.dumps(reports)}
    env.update(extra)
    return env


def stub_calls(tmp_path):
    log = tmp_path / "stub.log"
    return [json.loads(ln) for ln in log.read_text().splitlines()] if log.exists() else []


NAMES = ["executor-sonnet", "reviewer-sonnet", "lookup-haiku"]


# ---------------------------------------------------------------- listing


def test_listing_passes_when_every_agent_is_listed_and_shows_the_cost(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    r = run_doctor(["listing", "--plugin-root", root], tmp_path, [make_stub_dir(tmp_path)], stub_env(tmp_path, NAMES))
    assert r.returncode == 0, out(r)
    assert find(r, "PASS", "listing")
    text = out(r)
    ledger = json.loads((root / LEDGER).read_text(encoding="utf-8"))
    chars = len(stub_listing_text(NAMES))
    assert f"always-on listing cost: 3 agents, {chars} chars, {ledger['listing']['tokens']} tokens ({BASELINE})" in text
    assert "(measured)" not in text and "estimate" not in text and "about" not in text
    assert not find(r, "FAIL", "listing")


def list_calls(tmp_path):
    """The stub's recorded runs. The doctor starts claude only to list, measure or dispatch; it never asks for the version."""
    calls = stub_calls(tmp_path)
    assert ["--version"] not in calls
    return calls


def test_listing_runs_a_fresh_claude_with_the_plugin_dir(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    run_doctor(["listing", "--plugin-root", root], tmp_path, [make_stub_dir(tmp_path)], stub_env(tmp_path, NAMES))
    calls = list_calls(tmp_path)
    assert len(calls) == 1
    argv = calls[0]
    assert "-p" in argv
    assert argv[argv.index("--plugin-dir") + 1] == str(root.resolve())
    assert "--no-session-persistence" in argv
    assert "supespec:" in argv[-1]


def test_listing_fails_naming_an_agent_the_listing_lacks(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    env = stub_env(tmp_path, NAMES, STUB_OMIT="reviewer-sonnet")
    r = run_doctor(["listing", "--plugin-root", root], tmp_path, [make_stub_dir(tmp_path)], env)
    assert r.returncode == 1, out(r)
    line = find(r, "FAIL", "listing")[0]
    assert "supespec:reviewer-sonnet" in line and "supespec:executor-sonnet" not in line


def test_listing_fails_when_claude_lists_nothing(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    r = run_doctor(["listing", "--plugin-root", root], tmp_path, [make_stub_dir(tmp_path)], stub_env(tmp_path, []))
    assert r.returncode == 1, out(r)
    assert len(find(r, "FAIL", "listing")) >= 1


def test_listing_warns_about_a_listed_agent_that_is_not_shipped(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    env = stub_env(tmp_path, NAMES + ["ghost-agent"])
    r = run_doctor(["listing", "--plugin-root", root], tmp_path, [make_stub_dir(tmp_path)], env)
    assert r.returncode == 0, out(r)
    assert "supespec:ghost-agent" in find(r, "WARN", "listing")[0]
    r = run_doctor(["listing", "--plugin-root", root, "--strict"], tmp_path, [make_stub_dir(tmp_path)], env)
    assert r.returncode == 1, out(r)


def test_listing_fails_when_claude_exits_non_zero(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    r = run_doctor(["listing", "--plugin-root", root], tmp_path, [make_stub_dir(tmp_path)], stub_env(tmp_path, NAMES, STUB_MODE="exit1"))
    assert r.returncode == 1, out(r)
    assert "stub: refusing" in out(r)


def test_listing_fails_with_no_shipped_agents(tmp_path):
    root = make_plugin(tmp_path, [])
    r = run_doctor(["listing", "--plugin-root", root], tmp_path, [make_stub_dir(tmp_path)], stub_env(tmp_path, NAMES))
    assert r.returncode == 1, out(r)


def test_listing_exits_2_when_claude_is_absent(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    (tmp_path / "empty-bin").mkdir()
    r = run_doctor(["listing", "--plugin-root", root], tmp_path, [tmp_path / "empty-bin"])
    assert r.returncode == 2, out(r)
    assert "claude" in find(r, "ERROR", "listing")[0]


def test_listing_plugin_root_must_be_a_directory(tmp_path):
    r = run_doctor(["listing", "--plugin-root", tmp_path / "nope"], tmp_path, [make_stub_dir(tmp_path)])
    assert r.returncode == 2, out(r)


def test_listing_of_the_shipped_plugin_names_all_nine_agents(tmp_path):
    shipped = sorted(p.stem for p in (PLUGIN / "agents").glob("*.md"))
    assert len(shipped) == 9
    ledger = json.loads((PLUGIN / LEDGER).read_text(encoding="utf-8"))  # the shipped, measured ledger
    env = stub_env(tmp_path, shipped)
    r = run_doctor(["listing", "--plugin-root", PLUGIN], tmp_path, [make_stub_dir(tmp_path)], env)
    assert r.returncode == 0, out(r)
    shipped_label = ("plugin baseline (neutral project, author's preamble-limiting settings: includeGitInstructions=false, "
                     "skillListingBudgetFraction=0.0001, syncClaudeAiSkills=false, skillOverrides=15 entries)")
    assert f"9 agents, {ledger['listing']['bytes']} chars, {ledger['listing']['tokens']} tokens ({shipped_label})" in out(r)


# ---------------------------------------------------------------- listing and preamble: the measured ledger


def run_listing_with(tmp_path, root, *flags, **extra):
    return run_doctor(["listing", "--plugin-root", root, *flags], tmp_path, [make_stub_dir(tmp_path)], stub_env(tmp_path, NAMES, **extra))


def test_listing_fails_when_the_ledger_is_missing(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    r = run_listing_with(tmp_path, root)
    assert r.returncode == 1, out(r)
    fail = find(r, "FAIL", "listing")[0]
    assert "preamble ledger" in fail and "listing --measure --write-ledger" in fail
    assert not any("tokens" in ln for ln in find(r, "PASS", "listing"))  # no cost line, and no chars / 4 stand-in
    assert "estimate" not in out(r) and "about" not in out(r)


@pytest.mark.parametrize("text", ["{not json", "[]", json.dumps({"schema": 1}), json.dumps({"schema": 2}), json.dumps({"schema": 3})])
def test_listing_fails_on_an_unreadable_or_malformed_ledger(tmp_path, text):
    root = make_plugin(tmp_path, NAMES)
    (root / LEDGER).write_text(text, encoding="utf-8")
    r = run_listing_with(tmp_path, root)
    assert r.returncode == 1, out(r)
    assert "listing --measure --write-ledger" in find(r, "FAIL", "listing")[0]
    assert "estimate" not in out(r)


def test_listing_fails_when_an_agent_description_changed(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    path = root / "agents" / "reviewer-sonnet.md"
    path.write_text(path.read_text().replace("Stub agent reviewer-sonnet;", "A different description for the reviewer;"))
    r = run_listing_with(tmp_path, root)
    assert r.returncode == 1, out(r)
    fail = find(r, "FAIL", "listing")[0]
    assert "listing text changed; run python3 -I" in fail and "listing --measure --write-ledger" in fail


def test_a_body_only_change_passes_the_listing_and_fails_the_preamble_naming_the_role(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    path = root / "agents" / "lookup-haiku.md"
    path.write_text(path.read_text() + "One more line in the body.\n")
    listing = run_listing_with(tmp_path, root)
    assert listing.returncode == 0, out(listing)  # the listing hash does not cover the body
    assert any(f"tokens ({BASELINE})" in ln for ln in find(listing, "PASS", "listing"))
    pre = run_doctor(["preamble", "--plugin-root", root], tmp_path, [make_stub_dir(tmp_path)], stub_env(tmp_path, NAMES))
    assert pre.returncode == 1, out(pre)
    fails = find(pre, "FAIL", "preamble")
    assert len(fails) == 1 and "lookup-haiku: agent file changed since it was measured" in fails[0]  # only the changed role
    assert len(find(pre, "PASS", "preamble")) == 1 + 2  # the context line and the two unchanged roles


def test_the_claude_version_is_not_checked_by_listing(tmp_path):
    """Operator ruling (Batch 29): a Claude Code update says nothing about the health of this repo, so no check compares versions."""
    root = make_plugin(tmp_path, NAMES)
    r = run_listing_with(tmp_path, root, STUB_VERSION="2.1.999")
    assert r.returncode == 0, out(r)
    assert "version" not in out(r).lower()
    assert ["--version"] not in stub_calls(tmp_path)


def test_a_listing_fail_names_a_command_that_rewrites_the_ledger_the_check_reads(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    path = root / "agents" / "reviewer-sonnet.md"
    path.write_text(path.read_text().replace("Stub agent reviewer-sonnet;", "Changed;"))
    fail = find(run_listing_with(tmp_path, root), "FAIL", "listing")[0]
    command = re.search(r"run (python3 -I \S+ listing --measure --write-ledger (\S+))$", fail)
    assert command, fail
    assert command.group(2) == str(root.resolve() / LEDGER) and "--write-ledger" in command.group(1)  # the file the check reads, not a no-op


def test_listing_fails_a_ledger_whose_size_figures_are_not_its_own_texts(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    doc = json.loads((root / LEDGER).read_text())
    doc["listing"].update(bytes=99999, lines=0)
    (root / LEDGER).write_text(json.dumps(doc))
    r = run_listing_with(tmp_path, root)
    assert r.returncode == 1, out(r)
    assert "edited by hand" in find(r, "FAIL", "listing")[0] and not any("tokens" in ln for ln in find(r, "PASS", "listing"))


def test_listing_fails_on_an_empty_agents_directory(tmp_path):
    root = make_plugin(tmp_path, [])
    r = run_listing_with(tmp_path, root)
    assert r.returncode == 1, out(r)
    assert "no shipped agent file" in find(r, "FAIL", "listing")[0]
    assert not find(r, "PASS", "listing")


def test_listing_measure_reports_the_difference_of_two_runs(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    r = run_listing_with(tmp_path, root, "--measure", STUB_TOK_WITH="1745", STUB_TOK_WITHOUT="1000")
    assert r.returncode == 0, out(r)
    assert "745 tokens" in find(r, "PASS", "listing")[0] and "1745 with the plugin, 1000 without" in out(r)
    assert not (root / LEDGER).exists()  # nothing is written without --write-ledger
    calls = list_calls(tmp_path)
    assert len(calls) == 3  # a discarded warm-up without the plugin, then with, then without
    assert "--plugin-dir" not in calls[0] and "--plugin-dir" in calls[1] and "--plugin-dir" not in calls[2]
    with_plugin = [c for c in calls if "--plugin-dir" in c]
    assert len(with_plugin) == 1 and with_plugin[0][with_plugin[0].index("--plugin-dir") + 1] == str(root.resolve())
    for argv in calls:  # both runs: the same json mode, cwd and override, so only --plugin-dir differs
        assert argv[argv.index("--output-format") + 1] == "json" and "--no-session-persistence" in argv
        assert json.loads(argv[argv.index("--settings") + 1]) == {"enabledPlugins": {"plugin@supespec": False}}  # the fixture's directory is `plugin`
        assert argv[-1] == BRIEF
    written = tmp_path / "out" / "ledger.json"
    r = run_listing_with(tmp_path, root, "--measure", "--write-ledger", written, STUB_TOK_WITH="1745", STUB_TOK_WITHOUT="1000")
    assert r.returncode == 0, out(r)
    doc = json.loads(written.read_text(encoding="utf-8"))
    text = stub_listing_text(NAMES)
    assert doc["listing"] == {"text_sha256": sha(text), "bytes": len(text.encode()), "lines": 3, "tokens": 745}
    assert "claude_version" not in doc and doc["schema"] == 3
    assert not (root / LEDGER).exists()  # only the named path


def test_a_cold_first_run_in_a_fresh_config_dir_does_not_skew_the_listing_figure(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    cold = dict(STUB_COLD_DELTA="256", STUB_COUNTER=str(tmp_path / "counter"), STUB_TOK_WITH="1745", STUB_TOK_WITHOUT="1000")
    r = run_listing_with(tmp_path, root, "--measure", **cold)
    assert r.returncode == 0, out(r)
    assert "745 tokens" in find(r, "PASS", "listing")[0] and "489" not in out(r)  # without the warm-up the cold run would be the `with` run: 489


def test_the_baseline_override_disables_the_shipped_plugin_by_its_own_id():
    assert load_doctor().plugin_id(PLUGIN) == "supespec@supespec"


def test_listing_measure_rejects_a_multi_iteration_result(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    written = tmp_path / "ledger.json"
    r = run_listing_with(tmp_path, root, "--measure", "--write-ledger", written, STUB_ITERATIONS="2")
    assert r.returncode == 1, out(r)
    assert "iterations" in find(r, "FAIL", "listing")[0] and "not exactly 1" in out(r)
    assert not written.exists()


def test_listing_measure_fails_when_the_plugin_adds_nothing(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    r = run_listing_with(tmp_path, root, "--measure", STUB_TOK_WITH="1000", STUB_TOK_WITHOUT="1000")
    assert r.returncode == 1, out(r)
    assert "added nothing" in find(r, "FAIL", "listing")[0]


def test_listing_measure_fails_when_claude_fails(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    r = run_listing_with(tmp_path, root, "--measure", STUB_MODE="exit1")
    assert r.returncode == 1, out(r)
    assert "stub: refusing" in out(r)


def test_a_second_listing_measure_that_reads_other_tokens_for_the_same_text_fails(tmp_path):
    root = make_plugin(tmp_path, NAMES)  # the ledger says 745 for this text
    same = run_listing_with(tmp_path, root, "--measure", STUB_TOK_WITH="1745", STUB_TOK_WITHOUT="1000")
    assert same.returncode == 0 and "reproduces the ledger" in out(same), out(same)
    other = run_listing_with(tmp_path, root, "--measure", STUB_TOK_WITH="1746", STUB_TOK_WITHOUT="1000")
    assert other.returncode == 1, out(other)
    assert "746 tokens now and 745 in the ledger" in out(other)


def test_write_ledger_and_project_need_measure(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    for flags in (["--write-ledger", tmp_path / "l.json"], ["--project", tmp_path]):
        for sub in ("listing", "preamble"):
            r = run_doctor([sub, "--plugin-root", root, *flags], tmp_path, [make_stub_dir(tmp_path)])
            assert r.returncode == 2, out(r)
            assert "needs --measure" in r.stderr, out(r)


def real_lines():
    return (ROOT / "tests" / "fixtures" / "real-listing-lines.txt").read_text(encoding="utf-8").splitlines(keepends=True)


def test_listing_entry_matches_a_real_listing_fixture(tmp_path):
    """The 9 lines are the real `addedLines` of a Claude Code session's agent listing, copied from the measurement report's Evidence
    section; the two planner lines were then removed by hand in 0.4.0 (the fixture is no longer a pure capture). Each agent file is rebuilt from the description and tools its own line shows; `listing_entry` must give the line back."""
    lines = real_lines()
    assert len(lines) == 9 and all(ln.endswith("\n") for ln in lines)
    root = tmp_path / "plugin"
    (root / "agents").mkdir(parents=True)
    for line in lines:
        name, description, tools = re.fullmatch(r"- supespec:(\S+): (.*) \(Tools: (.*)\)\n", line).groups()
        (root / "agents" / f"{name}.md").write_text(f'---\nname: {name}\ndescription: "{description}"\ntools: {tools}\nmodel: sonnet\n---\n\nBody.\n')
    doctor = load_doctor()
    got = [doctor.listing_entry(p) for p in doctor.shipped_agents(root)]
    assert got == lines
    assert doctor.listing_text(root) == "".join(lines) and len(doctor.listing_text(root).encode()) == 1401


def test_listing_entry_shows_a_star_for_an_agent_with_no_tools_key(tmp_path):
    path = tmp_path / "bare.md"
    path.write_text("---\nname: bare\ndescription: A bare agent.\n---\nBody.\n")
    assert load_doctor().listing_entry(path) == "- supespec:bare: A bare agent. (Tools: *)\n"


def load_doctor():
    import importlib.machinery
    import importlib.util

    loader = importlib.machinery.SourceFileLoader("doctor_under_test", str(DOCTOR))
    spec = importlib.util.spec_from_loader("doctor_under_test", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_the_shipped_agent_files_still_give_the_real_listing_lines():
    """Until an agent's description or tools change, the shipped files reproduce the captured real listing exactly."""
    doctor = load_doctor()
    assert doctor.listing_text(PLUGIN) == "".join(real_lines())


# ---- scrubbing the inherited CLAUDE* session variables

INHERITED = {
    "CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "inherited-session", "CLAUDE_CODE_ENTRYPOINT": "cli", "CLAUDE_CODE_EXECPATH": "/x/claude",
    "CLAUDE_EFFORT": "max", "CLAUDE_PID": "123", "CLAUDE_CODE_MESSAGING_SOCKET": "/s",
}


def logged_env_names(tmp_path):
    log = tmp_path / "env.log"
    return [json.loads(ln) for ln in log.read_text().splitlines()] if log.exists() else []


@pytest.mark.parametrize("flags", [[], ["--measure"]])
def test_listing_scrubs_the_inherited_claude_session_variables(tmp_path, flags):
    root = make_plugin(tmp_path, NAMES)
    cfg = tmp_path / "cfg"
    extra = dict(INHERITED, CLAUDE_CONFIG_DIR=str(cfg), CLAUDE_CODE_OAUTH_TOKEN="tok", STUB_ENV_LOG=str(tmp_path / "env.log"))
    r = run_doctor(["listing", "--plugin-root", root, *flags], tmp_path, [make_stub_dir(tmp_path)], dict(stub_env(tmp_path, NAMES), **extra))
    assert r.returncode == 0, out(r)
    runs = logged_env_names(tmp_path)
    assert runs  # every claude run is covered: each listing run
    for names in runs:
        assert names == ["CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR"], names  # where the config lives and how it logs in survive; nothing else


def test_live_dispatch_scrubs_the_inherited_claude_session_variables(tmp_path):
    extra = dict(INHERITED, CLAUDE_CONFIG_DIR=str(tmp_path / "cfg"), STUB_ENV_LOG=str(tmp_path / "env.log"))
    r = live(tmp_path, NAMES, **extra)
    assert r.returncode == 0, out(r)
    runs = logged_env_names(tmp_path)
    assert len(runs) == len(NAMES)
    assert all(names == ["CLAUDE_CONFIG_DIR"] for names in runs), runs


def test_scrubbed_env_keeps_the_login_and_config_and_drops_the_rest():
    doctor = load_doctor()
    env = {"PATH": "/bin", "HOME": "/h", "CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "s", "claude_lower": "x", "CLAUDE_CONFIG_DIR": "/c",
           "CLAUDE_CODE_OAUTH_TOKEN": "t", "CLAUDE_CODE_USE_BEDROCK": "1", "ANTHROPIC_BASE_URL": "u"}
    assert doctor.scrubbed_env(env) == {"PATH": "/bin", "HOME": "/h", "CLAUDE_CONFIG_DIR": "/c", "CLAUDE_CODE_OAUTH_TOKEN": "t",
                                        "CLAUDE_CODE_USE_BEDROCK": "1", "ANTHROPIC_BASE_URL": "u"}


# ---------------------------------------------------------------- live-dispatch


def live(tmp_path, names=NAMES, *flags, **extra):
    root = make_plugin(tmp_path, names)
    env = stub_env(tmp_path, names, **extra)
    r = run_doctor(["live-dispatch", "--plugin-root", root, "--out", tmp_path / "live-out", *flags], tmp_path, [make_stub_dir(tmp_path)], env)
    return r


def test_live_dispatch_passes_when_every_agent_dispatches_and_reports(tmp_path):
    r = live(tmp_path)
    assert r.returncode == 0, out(r)
    for n in NAMES:
        assert any(n in ln for ln in find(r, "PASS", "live-dispatch")), out(r)
    assert not find(r, "FAIL", "live-dispatch")
    assert len(stub_calls(tmp_path)) == len(NAMES)


def test_live_dispatch_fails_a_child_whose_validate_report_call_was_refused(tmp_path):
    # The report file is valid and the model, effort and agentType are right: only the child's own proof is missing.
    r = live(tmp_path, STUB_MODE="validate_refused", STUB_ONLY="executor-sonnet", STUB_PARENT="Status: DONE")
    assert r.returncode == 1, out(r)
    fails = find(r, "FAIL", "live-dispatch")
    assert len(fails) == 1 and "executor-sonnet" in fails[0], out(r)
    assert "refused" in fails[0] and "Status: BLOCKED" in fails[0], fails[0]
    assert (tmp_path / "live-out" / "executor-sonnet-live.md").is_file()  # the file alone is not the proof
    assert len(find(r, "PASS", "live-dispatch")) == len(NAMES) - 1


def test_live_dispatch_fails_a_child_whose_own_final_reply_is_blocked_even_when_the_parent_says_done(tmp_path):
    # Its validate-report call is clean and its report is valid: only the child's own final message is BLOCKED.
    r = live(tmp_path, STUB_MODE="child_blocked", STUB_ONLY="executor-sonnet", STUB_PARENT="Status: DONE")
    assert r.returncode == 1, out(r)
    fails = find(r, "FAIL", "live-dispatch")
    assert len(fails) == 1 and "executor-sonnet" in fails[0], out(r)
    assert "own final reply" in fails[0] and "Status: BLOCKED" in fails[0] and "refused" not in fails[0], fails[0]
    assert len(find(r, "PASS", "live-dispatch")) == len(NAMES) - 1


def test_live_dispatch_fails_a_child_the_parent_ran_in_the_background(tmp_path):
    # The child finished clean (DONE reply, valid report, clean validate-report call); only its requestShape says the parent did not wait.
    r = live(tmp_path, STUB_MODE="background", STUB_ONLY="executor-sonnet", STUB_PARENT="Status: DONE")
    assert r.returncode == 1, out(r)
    fails = find(r, "FAIL", "live-dispatch")
    assert len(fails) == 1 and "executor-sonnet" in fails[0], out(r)
    assert "requestShape" in fails[0] and "background" in fails[0] and "own final reply" not in fails[0], fails[0]
    assert len(find(r, "PASS", "live-dispatch")) == len(NAMES) - 1


@pytest.mark.parametrize("mode,words", [
    ("parent_no_effort", "omitted `effort`"),
    ("parent_no_model", "omitted `model`"),
    ("parent_wrong_model", "passed model 'opus'"),
])
def test_live_dispatch_names_a_parent_that_dropped_or_changed_the_route_a_probe_defect(tmp_path, mode, words):
    # The child itself is clean in the stub (right model and effort, DONE, valid report): only the parent's Agent call is wrong.
    r = live(tmp_path, STUB_MODE=mode, STUB_ONLY="executor-sonnet")
    assert r.returncode == 1, out(r)
    fails = find(r, "FAIL", "live-dispatch")
    assert len(fails) == 1 and "executor-sonnet" in fails[0], out(r)
    assert "probe-parent defect, not an agent failure" in fails[0] and words in fails[0], fails[0]
    assert "own final reply" not in fails[0] and "validate-report" not in fails[0], fails[0]
    assert len(find(r, "PASS", "live-dispatch")) == len(NAMES) - 1


def test_live_dispatch_runs_the_probe_parent_on_sonnet_low_and_the_child_override_on_haiku_low(tmp_path):
    live(tmp_path)
    for argv in stub_calls(tmp_path):
        assert argv[argv.index("--model") + 1] == "sonnet" and argv[argv.index("--effort") + 1] == "low"
        assert re.search(r"model: haiku\b", argv[-1]) and re.search(r"effort: low\b", argv[-1])


# What each token in a contract row's `probe_inputs` must put in the brief, written here independently of doctor.
BRIEF_NEEDS = {
    "failed_attempt": r"(?m)^Source: .*earlier attempt failed: \S",
    "date": r"(?m)^Date: \d{4}-\d{2}-\d{2}$",
    "question": r"(?m)^Question: \S",
    "reproduction": r"(?m)^Symptom: \S.*Reproduction: .*`[^`]+`",
    "worktree": r"(?m)^Worktree path: /\S+$",
}


def all_agent_prompts(tmp_path):
    shipped = sorted(p.stem for p in (PLUGIN / "agents").glob("*.md"))
    live(tmp_path, names=shipped, STUB_MODE="no_report")  # the stub logs each prompt before it acts; the verdicts are not under test
    return {re.search(r"subagent_type: supespec:(\S+)", argv[-1]).group(1): argv[-1] for argv in stub_calls(tmp_path)}


def test_every_agents_probe_brief_satisfies_its_contract_rows_input_needs(tmp_path):
    rows = json.loads((PLUGIN / "reference" / "agent-contract.json").read_text(encoding="utf-8"))["agents"]
    prompts = all_agent_prompts(tmp_path)
    assert sorted(prompts) == sorted(rows) and len(rows) == 9
    for name, row in rows.items():
        for token in row.get("probe_inputs", []):
            assert token in BRIEF_NEEDS, f"{name}: doctor and this test know no brief line for probe_inputs {token!r}"
            assert re.search(BRIEF_NEEDS[token], prompts[name]), f"{name}: brief lacks what {token!r} asks for:\n{prompts[name]}"
        for token, pattern in BRIEF_NEEDS.items():
            if token not in row.get("probe_inputs", []):
                assert not re.search(pattern, prompts[name]), f"{name}: brief carries {token!r} its row does not name"


def test_executor_opus_brief_carries_a_failed_attempt(tmp_path):
    # Its body: "if the handoff shows no failed attempt in Source or Cause, reply NEEDS_CONTEXT".
    prompts = all_agent_prompts(tmp_path)
    assert re.search(r"(?m)^Source: .*earlier attempt failed: \S", prompts["executor-opus"]), prompts["executor-opus"]
    assert re.search(r"(?m)^Cause: .*failed", prompts["executor-opus"]), prompts["executor-opus"]
    assert f"\nWorktree path: {tmp_path.resolve()}\n" in prompts["executor-opus"]  # its `pwd` check needs the path the run is in
    assert "earlier attempt failed" not in prompts["executor-sonnet"]  # keyed by the contract row, so a sibling agent is not given one


def test_an_unknown_probe_input_in_the_contract_fails_the_run_without_dispatching(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    path = root / "reference" / "agent-contract.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["agents"]["executor-sonnet"]["probe_inputs"] = ["no_such_input"]
    path.write_text(json.dumps(doc), encoding="utf-8")
    r = run_doctor(["live-dispatch", "--plugin-root", root, "--out", tmp_path / "live-out"], tmp_path, [make_stub_dir(tmp_path)], stub_env(tmp_path, NAMES))
    assert r.returncode == 1, out(r)
    assert "no_such_input" in find(r, "FAIL", "live-dispatch")[0] and not stub_calls(tmp_path)


def test_live_dispatch_judges_the_child_not_what_the_parent_printed(tmp_path):
    r = live(tmp_path, names=["executor-sonnet"], STUB_PARENT="all done")  # no `Status:` anywhere in the parent's stdout
    assert r.returncode == 0, out(r)


def test_live_dispatch_passes_a_clean_child_that_validated_its_report(tmp_path):
    r = live(tmp_path, names=["executor-sonnet"])
    assert r.returncode == 0, out(r)
    assert len(find(r, "PASS", "live-dispatch")) == 1 and not find(r, "FAIL", "live-dispatch")


def test_live_dispatch_passes_the_plugins_allow_list_as_allowed_tools(tmp_path):
    live(tmp_path)
    allow = json.loads((PLUGIN / "permissions.example.json").read_text(encoding="utf-8"))["permissions"]["allow"]
    assert "Bash(python3 *)" in allow and "Read(~/.claude/plugins/cache/*/supespec/**)" in allow
    for argv in stub_calls(tmp_path):
        flags = [a for a in argv if a.startswith("--allowedTools")]
        assert flags == ["--allowedTools=" + ",".join(allow)], flags  # the `=` form: the flag is variadic
        assert argv.index(flags[0]) < len(argv) - 1  # and the prompt is still the last argument
        # the plugin folder is passed with --add-dir (also `=` form: it is variadic), since a stock install keeps it outside the project
        assert [a for a in argv if a.startswith("--add-dir")] == ["--add-dir=" + str((tmp_path / "plugin").resolve())]


def test_live_dispatch_dispatches_each_agent_once_with_a_haiku_low_override(tmp_path):
    live(tmp_path)
    calls = stub_calls(tmp_path)
    seen = []
    sessions = set()
    for argv in calls:
        prompt = argv[-1]
        seen.append(re.search(r"subagent_type: supespec:(\S+)", prompt).group(1))
        assert re.search(r"model: haiku\b", prompt) and re.search(r"effort: low\b", prompt)
        assert "run_in_background to false" in prompt and "never run it in the background" in prompt
        assert "-p" in argv and "--plugin-dir" in argv
        sessions.add(argv[argv.index("--session-id") + 1])
    assert sorted(seen) == sorted(NAMES)
    assert len(sessions) == len(NAMES)  # a session of its own per agent


def test_live_dispatch_writes_each_report_under_a_non_report_basename(tmp_path):
    live(tmp_path)
    files = sorted(p.name for p in (tmp_path / "live-out").glob("*.md"))
    assert len(files) == len(NAMES)
    assert not any(re.match(r"^(report|summary|findings|analysis)", f) for f in files)


def test_live_dispatch_fails_a_child_that_wrote_a_handoff_in_place_of_its_report(tmp_path):
    # A well-formed Task Handoff is valid without --kind; the gate must judge it against the kind the agent owes.
    r = live(tmp_path, STUB_MODE="report_as_handoff", STUB_ONLY="reviewer-sonnet")
    assert r.returncode == 1, out(r)
    fails = find(r, "FAIL", "live-dispatch")
    assert len(fails) == 1 and "reviewer-sonnet" in fails[0] and "validate-report exited 1" in fails[0], out(r)
    assert len(find(r, "PASS", "live-dispatch")) == len(NAMES) - 1


def test_live_dispatch_fails_a_report_of_another_kind_than_the_agent_owes(tmp_path):
    # reviewer-sonnet owes report-review.md; a valid implement report is the wrong kind.
    r = live(tmp_path, STUB_MODE="report_as_implement", STUB_ONLY="reviewer-sonnet")
    assert r.returncode == 1, out(r)
    fails = find(r, "FAIL", "live-dispatch")
    assert len(fails) == 1 and "reviewer-sonnet" in fails[0] and "validate-report exited 1" in fails[0], out(r)


def test_live_dispatch_judges_each_report_by_its_contract_rows_template_kind(tmp_path):
    # Three agents, three kinds (implement, review, research): each right kind passes.
    r = live(tmp_path)
    assert r.returncode == 0, out(r)
    assert {contract_kind(n) for n in NAMES} == {"implement", "review", "research"}


def test_live_dispatch_fails_closed_when_the_contract_cannot_be_read(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    (root / "reference" / "agent-contract.json").unlink()
    r = run_doctor(["live-dispatch", "--plugin-root", root, "--out", tmp_path / "live-out"], tmp_path, [make_stub_dir(tmp_path)], stub_env(tmp_path, NAMES))
    assert r.returncode == 1, out(r)
    assert "agent-contract.json" in find(r, "FAIL", "live-dispatch")[0]
    assert stub_calls(tmp_path) == []


def test_live_dispatch_fails_an_agent_with_no_contract_row(tmp_path):
    names = NAMES + ["ghost-agent"]
    root = make_plugin(tmp_path, names)
    r = run_doctor(["live-dispatch", "--plugin-root", root, "--out", tmp_path / "live-out"], tmp_path, [make_stub_dir(tmp_path)], stub_env(tmp_path, names))
    assert r.returncode == 1, out(r)
    fails = find(r, "FAIL", "live-dispatch")
    assert len(fails) == 1 and "ghost-agent" in fails[0] and "agent-contract.json" in fails[0], out(r)
    assert len(stub_calls(tmp_path)) == len(NAMES)  # the unknown agent is not dispatched


def test_live_dispatch_fails_when_a_report_is_missing(tmp_path):
    r = live(tmp_path, STUB_MODE="no_report", STUB_ONLY="reviewer-sonnet")
    assert r.returncode == 1, out(r)
    fails = find(r, "FAIL", "live-dispatch")
    assert len(fails) == 1 and "reviewer-sonnet" in fails[0] and "report" in fails[0]


def test_live_dispatch_fails_when_a_report_does_not_validate(tmp_path):
    r = live(tmp_path, STUB_MODE="bad_report", STUB_ONLY="lookup-haiku")
    assert r.returncode == 1, out(r)
    fails = find(r, "FAIL", "live-dispatch")
    assert len(fails) == 1 and "lookup-haiku" in fails[0] and "validate-report" in fails[0]


def test_live_dispatch_fails_when_a_child_ran_on_the_wrong_model(tmp_path):
    r = live(tmp_path, STUB_MODE="wrong_model", STUB_ONLY="executor-sonnet")
    assert r.returncode == 1, out(r)
    fails = find(r, "FAIL", "live-dispatch")
    assert len(fails) == 1 and "executor-sonnet" in fails[0] and "haiku" in fails[0]


def test_live_dispatch_fails_when_a_child_ran_on_the_wrong_effort(tmp_path):
    r = live(tmp_path, STUB_MODE="wrong_effort", STUB_ONLY="executor-sonnet")
    assert r.returncode == 1, out(r)
    assert "low" in find(r, "FAIL", "live-dispatch")[0]


def test_live_dispatch_fails_when_a_transcript_records_no_effort(tmp_path):
    r = live(tmp_path, STUB_MODE="no_effort", STUB_ONLY="executor-sonnet")
    assert r.returncode == 1, out(r)
    assert "output_config.effort" in find(r, "FAIL", "live-dispatch")[0]


def test_live_dispatch_fails_when_no_child_transcript_exists(tmp_path):
    r = live(tmp_path, STUB_MODE="no_transcript", STUB_ONLY="lookup-haiku")
    assert r.returncode == 1, out(r)
    line = find(r, "FAIL", "live-dispatch")[0]
    assert "lookup-haiku" in line and "transcript" in line


def test_live_dispatch_fails_when_the_agent_did_not_resolve(tmp_path):
    r = live(tmp_path, STUB_MODE="fallback", STUB_ONLY="reviewer-sonnet")
    assert r.returncode == 1, out(r)
    line = find(r, "FAIL", "live-dispatch")[0]
    assert "reviewer-sonnet" in line and "general-purpose" in line


@pytest.mark.parametrize("mode", ["no_meta", "no_agent_type"])
def test_live_dispatch_fails_when_the_childs_identity_was_not_recorded(tmp_path, mode):
    r = live(tmp_path, STUB_MODE=mode, STUB_ONLY="reviewer-sonnet")
    assert r.returncode == 1, out(r)
    fails = find(r, "FAIL", "live-dispatch")
    assert len(fails) == 1 and "reviewer-sonnet" in fails[0] and "agentType" in fails[0]


def test_live_dispatch_states_its_unverified_assumptions_on_stderr(tmp_path):
    r = live(tmp_path)
    assert r.returncode == 0, out(r)
    notes = [ln for ln in r.stderr.splitlines() if ln.startswith("NOTE live-dispatch: unverified")]
    assert len(notes) == 3, r.stderr
    text = " ".join(notes)
    assert "output_config.effort" in text and "acceptEdits" in text and "agentType" in text


def test_live_dispatch_without_claude_prints_no_assumptions(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    (tmp_path / "empty-bin").mkdir()
    r = run_doctor(["live-dispatch", "--plugin-root", root], tmp_path, [tmp_path / "empty-bin"])
    assert "unverified" not in r.stderr


def test_live_dispatch_fails_when_claude_exits_non_zero(tmp_path):
    r = live(tmp_path, STUB_MODE="exit1", STUB_ONLY="lookup-haiku")
    assert r.returncode == 1, out(r)
    assert "lookup-haiku" in find(r, "FAIL", "live-dispatch")[0]


def test_live_dispatch_keeps_going_after_one_failure(tmp_path):
    r = live(tmp_path, STUB_MODE="exit1", STUB_ONLY="executor-sonnet")
    assert len(stub_calls(tmp_path)) == len(NAMES)
    assert len(find(r, "PASS", "live-dispatch")) == len(NAMES) - 1


def test_live_dispatch_with_no_shipped_agents_fails(tmp_path):
    r = live(tmp_path, names=[])
    assert r.returncode == 1, out(r)
    assert stub_calls(tmp_path) == []


def test_live_dispatch_exits_2_when_claude_is_absent(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    (tmp_path / "empty-bin").mkdir()
    r = run_doctor(["live-dispatch", "--plugin-root", root, "--out", tmp_path / "live-out"], tmp_path, [tmp_path / "empty-bin"])
    assert r.returncode == 2, out(r)
    assert "claude" in find(r, "ERROR", "live-dispatch")[0]
    assert not (tmp_path / "live-out").exists() or not list((tmp_path / "live-out").glob("*.md"))


def test_live_dispatch_reads_the_config_dir_from_the_environment(tmp_path):
    cfg = tmp_path / "custom-config"
    r = live(tmp_path, CLAUDE_CONFIG_DIR=str(cfg))
    assert r.returncode == 0, out(r)
    assert list(cfg.glob("projects/*/*/subagents/*.jsonl"))


def test_live_dispatch_report_path_is_relative_to_the_project(tmp_path):
    live(tmp_path)
    prompts = [argv[-1] for argv in stub_calls(tmp_path)]
    assert all(re.search(r"report path: live-out/[a-z-]+-live\.md\n", p) for p in prompts)


RUN_DIR = re.compile(r"\.scratch/live-dispatch/\d{8}T\d{6}Z$")


def run_dirs(base):
    return sorted(p for p in (base / ".scratch" / "live-dispatch").iterdir() if p.is_dir())


def test_live_dispatch_default_out_is_a_timestamped_run_directory_in_the_project_scratch(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    r = run_doctor(["live-dispatch", "--plugin-root", root], tmp_path, [make_stub_dir(tmp_path)], stub_env(tmp_path, NAMES))
    assert r.returncode == 0, out(r)
    (run_dir,) = run_dirs(tmp_path)
    assert RUN_DIR.search(run_dir.as_posix()), run_dir
    assert len(list(run_dir.glob("*-live.md"))) == len(NAMES)


def test_live_dispatch_prints_the_run_directory_path(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    r = run_doctor(["live-dispatch", "--plugin-root", root], tmp_path, [make_stub_dir(tmp_path)], stub_env(tmp_path, NAMES))
    (run_dir,) = run_dirs(tmp_path)
    assert f"live-dispatch: run directory {run_dir.resolve()}" in r.stdout, out(r)


def test_live_dispatch_keeps_its_gate_output_beside_the_reports(tmp_path):
    r = live(tmp_path)
    kept = (tmp_path / "live-out" / "gate-output.txt").read_text(encoding="utf-8")
    assert [ln for ln in kept.splitlines() if ln.startswith("PASS live-dispatch")] == find(r, "PASS", "live-dispatch")
    assert "doctor live-dispatch: 3 pass, 0 warn, 0 fail, 0 skip" in kept
    assert "run directory" in kept


def test_live_dispatch_keeps_a_failing_runs_output_too(tmp_path):
    r = live(tmp_path, STUB_MODE="bad_report", STUB_ONLY="lookup-haiku")
    assert r.returncode == 1, out(r)
    kept = (tmp_path / "live-out" / "gate-output.txt").read_text(encoding="utf-8")
    assert any(ln.startswith("FAIL live-dispatch: supespec:lookup-haiku") for ln in kept.splitlines())
    assert "1 fail" in kept


def test_live_dispatch_runs_claude_in_the_project_directory(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    root = make_plugin(tmp_path, NAMES)
    r = run_doctor(["live-dispatch", "--plugin-root", root, "--project", project], tmp_path, [make_stub_dir(tmp_path)], stub_env(tmp_path, NAMES))
    assert r.returncode == 0, out(r)
    (run_dir,) = run_dirs(project)
    assert len(list(run_dir.glob("*-live.md"))) == len(NAMES)
    assert not (tmp_path / ".scratch").exists()


def test_live_dispatch_out_outside_the_project_is_a_usage_error(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    root = make_plugin(tmp_path, NAMES)
    r = run_doctor(["live-dispatch", "--plugin-root", root, "--project", project, "--out", tmp_path / "elsewhere"], tmp_path, [make_stub_dir(tmp_path)], stub_env(tmp_path, NAMES))
    assert r.returncode == 2, out(r)
    assert stub_calls(tmp_path) == []


def test_live_dispatch_plugin_root_must_be_a_directory(tmp_path):
    r = run_doctor(["live-dispatch", "--plugin-root", tmp_path / "nope"], tmp_path, [make_stub_dir(tmp_path)])
    assert r.returncode == 2, out(r)


# ---------------------------------------------------------------- registry


def test_the_three_runtime_subcommands_are_in_the_registry_and_help(tmp_path):
    r = run_doctor(["--help"], tmp_path)
    assert r.returncode == 0, out(r)
    for name in ("static", "audit-dispatch", "listing", "preamble", "live-dispatch"):
        assert name in r.stdout


def test_static_is_still_the_default_subcommand(tmp_path):
    r = run_doctor(["--help"], tmp_path)
    assert "`static` runs" in r.stdout


# ---------------------------------------------------------------- preamble


def preamble_run(tmp_path, root, *flags, **extra):
    return run_doctor(["preamble", "--plugin-root", root, *flags], tmp_path, [make_stub_dir(tmp_path)], stub_env(tmp_path, NAMES, **extra))


def test_preamble_check_passes_and_prints_each_roles_measured_tokens(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    r = preamble_run(tmp_path, root)
    assert r.returncode == 0, out(r)
    ledger = json.loads((root / LEDGER).read_text(encoding="utf-8"))
    lines = find(r, "PASS", "preamble")
    assert len(lines) == 1 + 3  # the context line and one per role
    assert lines[0].startswith(f"PASS preamble: figures: {BASELINE}, not this project's own")
    for name in NAMES:
        assert f"PASS preamble: {name}: {ledger['roles'][name]['preamble_tokens']} tokens, {BASELINE}" in lines
    assert "estimate" not in out(r) and "(measured)" not in out(r) and not find(r, "FAIL", "preamble")


def test_preamble_check_names_each_stale_row(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    for name in ("executor-sonnet", "reviewer-sonnet"):
        path = root / "agents" / f"{name}.md"
        path.write_text(path.read_text() + "Changed.\n")
    r = preamble_run(tmp_path, root)
    assert r.returncode == 1, out(r)
    fails = find(r, "FAIL", "preamble")
    assert len(fails) == 2 and all("agent file changed since it was measured" in f and "preamble --measure --write-ledger" in f for f in fails)
    assert any("executor-sonnet" in f for f in fails) and any("reviewer-sonnet" in f for f in fails)
    assert len(find(r, "PASS", "preamble")) == 1 + 1  # the context line and the one unchanged role


def test_preamble_check_fails_an_agent_file_with_no_row_and_a_row_with_no_file(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    (root / "agents" / "ghost-agent.md").write_text("---\nname: ghost-agent\ndescription: Ghost.\n---\nBody.\n")
    (root / "agents" / "lookup-haiku.md").unlink()
    r = preamble_run(tmp_path, root)
    assert r.returncode == 1, out(r)
    fails = " ".join(find(r, "FAIL", "preamble"))
    assert "ghost-agent: no ledger row" in fails and "lookup-haiku: ledger row without an agent file" in fails
    assert "listing text changed" in fails  # the listing now differs too


def test_preamble_check_fails_on_an_empty_agents_directory(tmp_path):
    root = make_plugin(tmp_path, [])
    r = preamble_run(tmp_path, root)
    assert r.returncode == 1, out(r)
    assert "no shipped agent file" in find(r, "FAIL", "preamble")[0] and not find(r, "PASS", "preamble")


def test_preamble_check_fails_when_the_ledger_is_missing(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    r = preamble_run(tmp_path, root)
    assert r.returncode == 1, out(r)
    assert "preamble --measure --write-ledger" in find(r, "FAIL", "preamble")[0] and not find(r, "PASS", "preamble")


def test_preamble_check_fails_on_a_ledger_that_holds_only_the_listing(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    doc = json.loads((root / LEDGER).read_text(encoding="utf-8"))
    for key in ("brief_tokens", "claude_md_tokens", "roles"):
        del doc[key]
    (root / LEDGER).write_text(json.dumps(doc), encoding="utf-8")
    r = preamble_run(tmp_path, root)
    assert r.returncode == 1, out(r)
    assert "brief_tokens" in find(r, "FAIL", "preamble")[0]
    assert listing_ok(tmp_path, root)  # the listing check needs nothing more


def listing_ok(tmp_path, root):
    return run_listing_with(tmp_path, root).returncode == 0


def test_the_claude_version_is_not_checked_by_preamble(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    r = preamble_run(tmp_path, root, STUB_VERSION="3.0.0")
    assert r.returncode == 0, out(r)
    assert "version" not in out(r).lower() and ["--version"] not in stub_calls(tmp_path)


def test_preamble_exits_2_when_claude_is_absent(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    (tmp_path / "empty-bin").mkdir()
    r = run_doctor(["preamble", "--plugin-root", root], tmp_path, [tmp_path / "empty-bin"])
    assert r.returncode == 2, out(r)
    assert "claude" in find(r, "ERROR", "preamble")[0]


# ---- preamble --measure

FIRST = {"supespec:executor-sonnet": 4901, "supespec:reviewer-sonnet": 6062, "supespec:lookup-haiku": 5013, "abl:t-r": 1944, "abl:c-md": 3321}


def ancestor_memory_hashes(project):
    """The sha256 of each instruction file a child started in `project` loads from the directories above it (and the managed one).
    A project under the repo root (pytest --basetemp inside it) inherits the repo's own CLAUDE.md files; a project under /tmp inherits none."""
    seen, hashes = set(), []
    files = [Path("/etc/claude-code/CLAUDE.md")]
    for d in Path(project).resolve().parents:
        files += [d / "CLAUDE.md", d / ".claude" / "CLAUDE.md", d / "CLAUDE.local.md"]
        rules = d / ".claude" / "rules"
        files += sorted(rules.rglob("*.md")) if rules.is_dir() else []
    for f in files:
        if f.is_file() and f.resolve() not in seen:
            seen.add(f.resolve())
            hashes.append(sha(f.read_bytes()))
    return hashes


def measure(tmp_path, root, *flags, **extra):
    extra.setdefault("STUB_FIRST", json.dumps(FIRST))
    return preamble_run(tmp_path, root, "--measure", *flags, **extra)


def test_preamble_measure_takes_the_brief_off_each_first_request_and_writes_the_ledger_only_when_asked(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    r = measure(tmp_path, root)
    assert r.returncode == 0, out(r)
    assert not (root / LEDGER).exists()
    text = out(r)
    for line in ("executor-sonnet: 4885 tokens measured", "reviewer-sonnet: 6046 tokens measured", "lookup-haiku: 4997 tokens measured",
                 "brief: 16 tokens per copy", "listing: 745 tokens measured"):
        assert line in text, text
    written = tmp_path / "led" / "ledger.json"
    r = measure(tmp_path, root, "--write-ledger", written)
    assert r.returncode == 0, out(r)
    doc = json.loads(written.read_text(encoding="utf-8"))
    project = str(tmp_path.resolve())
    assert doc["schema"] == 3 and "claude_version" not in doc and doc["brief"] == BRIEF and doc["brief_tokens"] == 16
    assert doc["context"] == {"cwd_chars": len(project), "plugin_root_chars": len(str(root.resolve())),
                              "config_dir_kind": "home", "claude_md_sha256": sorted(ancestor_memory_hashes(tmp_path)), "measuring_config": {}}
    assert project not in json.dumps(doc) and str(root.resolve()) not in json.dumps(doc)  # a fingerprint, no machine path
    assert doc["claude_md_tokens"] == {"tokens": 3321 - 1944}
    assert doc["listing"]["tokens"] == 745 and doc["listing"]["text_sha256"] == sha(stub_listing_text(NAMES))
    for name, first in (("executor-sonnet", 4901), ("reviewer-sonnet", 6062), ("lookup-haiku", 5013)):
        row = doc["roles"][name]
        assert row == {"file_sha256": sha((root / "agents" / f"{name}.md").read_bytes()), "omit_claude_md": False,
                       "first_request_tokens": first, "preamble_tokens": first - 16}
    assert doc["figures_sha256"] == figures_hash(doc)
    assert not (root / LEDGER).exists()


def test_the_ledger_a_measure_writes_passes_listing_and_preamble(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    assert measure(tmp_path, root, "--write-ledger", root / LEDGER).returncode == 0
    listing = run_listing_with(tmp_path, root)
    assert listing.returncode == 0 and f"745 tokens ({BASELINE})" in out(listing), out(listing)
    pre = preamble_run(tmp_path, root)
    assert pre.returncode == 0, out(pre)
    assert f"PASS preamble: reviewer-sonnet: 6046 tokens, {BASELINE}" in out(pre) and "(measured)" not in out(pre)


def set_tools(root, name, tools):
    path = root / "agents" / f"{name}.md"
    path.write_text(path.read_text().replace("effort: medium\n", f"effort: medium\ntools: {tools}\n"))


def test_preamble_measure_prints_one_per_tool_row_per_role_and_writes_none_to_the_ledger(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    set_tools(root, "executor-sonnet", "Read, Grep, Glob, Bash, Edit, Write")
    set_tools(root, "reviewer-sonnet", "Read, Grep, Glob, Bash, Write")
    set_tools(root, "lookup-haiku", "Read")  # the one-tool control's own set: no control of its own
    first = dict(FIRST, **{"abl:t-n1": 1944 + 5 * 41, "abl:t-n2": 1944 + 4 * 30})  # the six-tool set sorts first: 5 added tools at 41 each; the five-tool set: 4 added at 30 each
    written = tmp_path / "led" / "ledger.json"
    r = measure(tmp_path, root, "--write-ledger", written, STUB_FIRST=json.dumps(first))
    assert r.returncode == 0, out(r)
    rows = [ln for ln in out(r).splitlines() if ln.startswith("PASS preamble: per-tool:")]
    assert len(rows) == len(NAMES), out(r)  # one row per role
    by_role = {n: [ln for ln in rows if f"per-tool: {n}:" in ln] for n in NAMES}
    assert all(len(v) == 1 for v in by_role.values())
    assert "6 tools, 205 tokens over the one-tool Read control, 41.0 tokens per added tool" in by_role["executor-sonnet"][0]
    assert "5 tools, 120 tokens over the one-tool Read control, 30.0 tokens per added tool" in by_role["reviewer-sonnet"][0]
    assert "1 tool (Read)" in by_role["lookup-haiku"][0]
    doc = json.loads(written.read_text(encoding="utf-8"))
    assert "per-tool" not in json.dumps(doc) and doc["figures_sha256"] == figures_hash(doc)


def test_preamble_measure_dispatches_one_control_per_distinct_tool_set(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    set_tools(root, "executor-sonnet", "Read, Grep, Glob, Bash, Edit, Write")
    set_tools(root, "reviewer-sonnet", "Read, Grep, Glob, Bash, Edit, Write")  # the same set: one control for both
    out_dir = tmp_path / "ctl-out"
    r = measure(tmp_path, root, "--out", out_dir)  # lookup-haiku has no tools key: every tool, no control
    assert r.returncode == 0, out(r)
    controls = [c for c in list_calls(tmp_path) if "--session-id" in c][1]
    assert controls[-1].count("subagent_type:") == 4 and "subagent_type: abl:t-n1\n" in controls[-1] + "\n"
    assert "tools: Read, Grep, Glob, Bash, Edit, Write\n" in (out_dir / "abl" / "agents" / "t-n1.md").read_text()
    assert "per-tool: lookup-haiku: no tools key" in out(r)
    assert len([ln for ln in out(r).splitlines() if "per-tool:" in ln]) == 3


def test_preamble_measure_runs_one_control_for_the_same_tools_in_another_order(tmp_path):
    # branch review F10: the same tools listed in a different order are one set, so one paid control, and both roles get a row from it
    root = make_plugin(tmp_path, NAMES, ledger=False)
    set_tools(root, "executor-sonnet", "Read, Grep, Glob, Bash, Edit, Write")
    set_tools(root, "reviewer-sonnet", "Write, Edit, Bash, Glob, Grep, Read")
    out_dir = tmp_path / "ctl-out"
    first = dict(FIRST, **{"abl:t-n1": 1944 + 5 * 41})
    r = measure(tmp_path, root, "--out", out_dir, STUB_FIRST=json.dumps(first))
    assert r.returncode == 0, out(r)
    controls = [c for c in list_calls(tmp_path) if "--session-id" in c][1]
    assert controls[-1].count("subagent_type:") == 4, controls[-1]  # bare, with CLAUDE.md, the repeated brief, and ONE tool control
    assert sorted(p.name for p in (out_dir / "abl" / "agents").glob("t-n*.md")) == ["t-n1.md"]
    rows = [ln for ln in out(r).splitlines() if ln.startswith("PASS preamble: per-tool:")]
    assert len(rows) == 3 and sum("6 tools, 205 tokens over the one-tool Read control, 41.0 tokens per added tool" in ln for ln in rows) == 2, out(r)


def test_a_failed_per_tool_control_is_a_warn_on_its_rows_and_the_ledger_is_still_written(tmp_path):
    # branch review F10: the per-tool rows are printed only, so their control failing must not stop the ledger write
    root = make_plugin(tmp_path, NAMES, ledger=False)
    set_tools(root, "executor-sonnet", "Read, Grep, Glob, Bash, Edit, Write")
    set_tools(root, "reviewer-sonnet", "Read, Grep, Glob, Bash, Write")
    written = tmp_path / "led" / "ledger.json"
    first = dict(FIRST, **{"abl:t-n2": 1944 + 4 * 30})  # t-n1 (the six-tool set) is skipped: its child never runs
    r = measure(tmp_path, root, "--write-ledger", written, STUB_FIRST=json.dumps(first), STUB_SKIP="abl:t-n1")
    assert r.returncode == 0, out(r)
    text = out(r)
    warn = [ln for ln in text.splitlines() if ln.startswith("WARN preamble: per-tool: executor-sonnet:")]
    assert len(warn) == 1 and "6 tools, not measured" in warn[0] and "0 child transcripts" in warn[0], text
    assert "PASS preamble: per-tool: reviewer-sonnet: 5 tools, 120 tokens over the one-tool Read control" in text
    assert "FAIL" not in text and "1 warn, 0 fail" in text
    doc = json.loads(written.read_text(encoding="utf-8"))
    assert doc["figures_sha256"] == figures_hash(doc) and "per-tool" not in json.dumps(doc)


def test_a_failed_control_that_feeds_the_ledger_still_fails_the_measure(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    set_tools(root, "executor-sonnet", "Read, Grep, Glob, Bash, Edit, Write")
    written = tmp_path / "led" / "ledger.json"
    r = measure(tmp_path, root, "--write-ledger", written, STUB_SKIP="abl:c-md")
    assert r.returncode == 1 and not written.exists(), out(r)
    assert "FAIL preamble: controls: abl:c-md" in out(r)


def test_listing_write_keeps_the_figures_hash_valid_and_never_re_signs_a_hand_edit(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    r = run_listing_with(tmp_path, root, "--measure", "--write-ledger", root / LEDGER, STUB_TOK_WITH="1745", STUB_TOK_WITHOUT="1000")
    assert r.returncode == 0, out(r)
    doc = json.loads((root / LEDGER).read_text(encoding="utf-8"))
    assert doc["listing"]["tokens"] == 745 and doc["figures_sha256"] == figures_hash(doc)
    doc["brief_tokens"] += 1  # a hand edit, then a listing re-measure
    (root / LEDGER).write_text(json.dumps(doc), encoding="utf-8")
    r = run_listing_with(tmp_path, root, "--measure", "--write-ledger", root / LEDGER, STUB_TOK_WITH="1745", STUB_TOK_WITHOUT="1000")
    assert "figures_sha256" not in json.loads((root / LEDGER).read_text(encoding="utf-8"))


def test_preamble_measure_records_omit_claude_md_from_the_agent_frontmatter(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    path = root / "agents" / "reviewer-sonnet.md"
    path.write_text(path.read_text().replace("effort: medium\n", "effort: medium\nomitClaudeMd: true\n"))
    assert measure(tmp_path, root, "--write-ledger", root / LEDGER).returncode == 0
    roles = json.loads((root / LEDGER).read_text(encoding="utf-8"))["roles"]
    assert roles["reviewer-sonnet"]["omit_claude_md"] is True and roles["executor-sonnet"]["omit_claude_md"] is False


def test_preamble_measure_dispatches_every_agent_from_one_parent_and_the_controls_from_a_second(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    out_dir = tmp_path / "ctl-out"
    r = measure(tmp_path, root, "--out", out_dir)
    assert r.returncode == 0, out(r)
    parents = [c for c in list_calls(tmp_path) if "--session-id" in c]
    assert len(parents) == 2
    main, controls = parents
    assert main[main.index("--plugin-dir") + 1] == str(root.resolve())
    assert controls[controls.index("--plugin-dir") + 1] == str(out_dir.resolve() / "abl")
    for argv in parents:
        assert argv[argv.index("--model") + 1] == "sonnet" and argv[argv.index("--effort") + 1] == "low"
        assert "--no-session-persistence" not in argv  # the children's transcripts are the evidence
    for name in NAMES:
        assert f"subagent_type: supespec:{name}\nmodel: haiku\neffort: low\nprompt (verbatim): {BRIEF}\n" in main[-1] + "\n"
    assert main[-1].count("subagent_type:") == 3
    assert controls[-1].count("subagent_type:") == 3 and controls[-1].count(BRIEF) == 1 + 1 + 10
    t_r = (out_dir / "abl" / "agents" / "t-r.md").read_text()
    c_md = (out_dir / "abl" / "agents" / "c-md.md").read_text()
    assert "tools: Read\n" in t_r and "omitClaudeMd: true\n" in t_r and t_r.rstrip().endswith("Reply ok.")
    assert "omitClaudeMd: false\n" in c_md and c_md.rstrip().endswith("Reply ok.")


def test_preamble_measure_fails_a_role_that_dispatched_on_another_model_than_haiku(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    written = tmp_path / "ledger.json"
    r = measure(tmp_path, root, "--write-ledger", written, STUB_CHILD_MODEL_OF=json.dumps({"supespec:reviewer-sonnet": "claude-sonnet-5-5"}))
    assert r.returncode == 1, out(r)
    fail = find(r, "FAIL", "preamble")[0]
    assert "supespec:reviewer-sonnet" in fail and "claude-sonnet-5-5" in fail and "haiku" in fail
    assert not written.exists()


def test_preamble_measure_fails_a_role_with_no_transcript(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    written = tmp_path / "ledger.json"
    r = measure(tmp_path, root, "--write-ledger", written, STUB_SKIP="supespec:lookup-haiku")
    assert r.returncode == 1, out(r)
    assert "supespec:lookup-haiku" in find(r, "FAIL", "preamble")[0] and "unproven" in out(r)
    assert not written.exists()


def test_preamble_measure_fails_a_role_that_did_not_run_in_the_foreground(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    r = measure(tmp_path, root, STUB_SHAPE_OF=json.dumps({"supespec:executor-sonnet": "background"}))
    assert r.returncode == 1, out(r)
    fail = find(r, "FAIL", "preamble")[0]
    assert "supespec:executor-sonnet" in fail and "requestShape" in fail and "'background'" in fail


def test_preamble_measure_fails_when_the_twenty_copy_brief_is_not_a_whole_number_of_tokens_apart(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    written = tmp_path / "ledger.json"
    r = measure(tmp_path, root, "--write-ledger", written, STUB_MANY_EXTRA="1")
    assert r.returncode == 1, out(r)
    assert "not a whole number" in find(r, "FAIL", "preamble")[0]
    assert not written.exists()


def test_preamble_measure_fails_when_claude_fails(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    r = measure(tmp_path, root, STUB_MODE="exit1")
    assert r.returncode == 1, out(r)
    assert "stub: refusing" in out(r)


def test_a_second_preamble_measure_reproduces_every_figure_and_a_changed_figure_fails(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    assert measure(tmp_path, root, "--write-ledger", root / LEDGER).returncode == 0
    again = measure(tmp_path, root)
    assert again.returncode == 0, out(again)
    notes = [ln for ln in find(again, "PASS", "preamble") if "reproduces the ledger" in ln]
    assert len(notes) == 3 + 3  # three roles, plus listing, brief and CLAUDE.md
    drifted = dict(FIRST, **{"supespec:reviewer-sonnet": 6063})
    bad = measure(tmp_path, root, STUB_FIRST=json.dumps(drifted))
    assert bad.returncode == 1, out(bad)
    assert "reviewer-sonnet: 6047 now and 6046 in the ledger" in out(bad)


def hand_edit_a_role_figure(doc):
    doc["roles"]["reviewer-sonnet"]["first_request_tokens"] += 100


def hand_edit_the_brief_tokens(doc):
    doc["brief_tokens"] += 1


def hand_edit_the_claude_md_tokens(doc):
    doc["claude_md_tokens"]["tokens"] += 1


def remove_the_figures_hash(doc):
    del doc["figures_sha256"]


@pytest.mark.parametrize("tamper", [hand_edit_a_role_figure, hand_edit_the_brief_tokens, hand_edit_the_claude_md_tokens, remove_the_figures_hash])
def test_a_ledger_with_a_stale_or_missing_figures_hash_is_not_the_prior_a_measure_compares_with(tmp_path, tamper):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    assert measure(tmp_path, root, "--write-ledger", root / LEDGER).returncode == 0
    doc = json.loads((root / LEDGER).read_text(encoding="utf-8"))
    tamper(doc)  # the figures_sha256 is left as it was (or removed): the hash no longer covers the figures
    (root / LEDGER).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    again = measure(tmp_path, root)  # the stub reads exactly what the first measure read
    # an edited ledger is no prior for the brief, CLAUDE.md and role figures: no note, and no "now and ... in the ledger" FAIL
    # (the listing figure is compared by its text hash alone, so its own note stays)
    assert again.returncode == 0, out(again)
    notes = [ln for ln in find(again, "PASS", "preamble") if "reproduces the ledger" in ln]
    assert len(notes) == 1 and "listing: 745 tokens measured" in notes[0], out(again)
    assert "in the ledger" not in out(again), out(again)
    assert "reviewer-sonnet: 6046 tokens measured" in out(again), out(again)


def test_a_changed_agent_file_is_not_compared_with_its_old_figure(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    assert measure(tmp_path, root, "--write-ledger", root / LEDGER).returncode == 0
    path = root / "agents" / "reviewer-sonnet.md"
    path.write_text(path.read_text() + "Longer.\n")
    r = measure(tmp_path, root, STUB_FIRST=json.dumps(dict(FIRST, **{"supespec:reviewer-sonnet": 6200})))
    assert r.returncode == 0, out(r)
    assert "reviewer-sonnet: 6184 tokens measured" in out(r)


def test_preamble_measure_scrubs_the_inherited_claude_session_variables(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    extra = dict(INHERITED, CLAUDE_CONFIG_DIR=str(tmp_path / "cfg"), STUB_ENV_LOG=str(tmp_path / "env.log"))
    r = measure(tmp_path, root, **extra)
    assert r.returncode == 0, out(r)
    runs = logged_env_names(tmp_path)
    assert len(runs) == 3 + 2  # the warm-up and the listing pair, the two parents
    assert all(names == ["CLAUDE_CONFIG_DIR"] for names in runs), runs
    assert (tmp_path / "cfg" / "projects").is_dir()  # the transcripts were read from the kept config dir


# ---------------------------------------------------------------- Batch 29: baseline context, hand edits, overrides


def put_ledger_context(root, **changes):
    """Rewrite the fixture ledger's recorded measuring context."""
    doc = json.loads((root / LEDGER).read_text(encoding="utf-8"))
    doc["context"].update(changes)
    (root / LEDGER).write_text(json.dumps(doc), encoding="utf-8")


@pytest.mark.parametrize("what", ["the same context", "another project path", "plugin path", "config dir kind", "a CLAUDE.md file", "a project settings file"])
def test_shipped_figures_print_as_the_plugin_baseline_in_every_context_and_never_as_measured(tmp_path, what):
    """Batch 30: nothing a check can see proves the current project and config would read the same, so the label never changes."""
    root = make_plugin(tmp_path, NAMES)
    extra = {}
    if what == "another project path":
        put_ledger_context(root, cwd_chars=1)
    elif what == "plugin path":
        put_ledger_context(root, plugin_root_chars=3)
    elif what == "config dir kind":
        extra["CLAUDE_CONFIG_DIR"] = str(tmp_path / "cfg")
    elif what == "a CLAUDE.md file":
        (tmp_path / "CLAUDE.md").write_text("project rules\n")
    elif what == "a project settings file":
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "settings.json").write_text(json.dumps(AUTHOR_KEYS))
    r = preamble_run(tmp_path, root, **extra)
    assert r.returncode == 0, out(r)
    rows = [ln for ln in find(r, "PASS", "preamble") if " tokens, " in ln]
    assert len(rows) == 3 and all(ln.endswith(f"tokens, {BASELINE}") for ln in rows), out(r)
    assert "(measured)" not in out(r) and "match the context" not in out(r) and "another project" not in out(r)
    assert f"figures: {BASELINE}, not this project's own" in out(r)


def test_a_ledger_measured_with_claude_md_files_still_prints_as_the_baseline_not_as_measured(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    put_ledger_context(root, claude_md_sha256=[sha("some other project's rules")])
    text = out(preamble_run(tmp_path, root))
    assert BASELINE in text and "(measured)" not in text and "measured in another project" not in text


def test_the_label_names_the_preamble_limiting_settings_the_ledger_was_measured_under(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    put_ledger_context(root, measuring_config=AUTHOR_KEYS)
    r = preamble_run(tmp_path, root)
    label = ("plugin baseline (neutral project, author's preamble-limiting settings: includeGitInstructions=false, "
             "skillListingBudgetFraction=0.0001, syncClaudeAiSkills=false, skillOverrides=2 entries)")
    assert f"tokens, {label}" in out(r) and "stock config" not in out(r), out(r)
    listing = run_listing_with(tmp_path, root)
    assert f"tokens ({label})" in out(listing)


def test_preamble_fails_a_row_whose_arithmetic_was_edited_by_hand(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    doc = json.loads((root / LEDGER).read_text())
    doc["roles"]["reviewer-sonnet"]["preamble_tokens"] = 7
    (root / LEDGER).write_text(json.dumps(doc))
    r = preamble_run(tmp_path, root)
    assert r.returncode == 1, out(r)
    fail = find(r, "FAIL", "preamble")[0]
    assert "reviewer-sonnet" in fail and "edited by hand" in fail
    assert not any("reviewer-sonnet: 7 tokens" in ln for ln in out(r).splitlines())


@pytest.mark.parametrize("edit", ["brief_tokens", "claude_md_tokens", "listing_tokens", "both_row_figures"])
def test_preamble_fails_a_figure_edited_by_hand_that_the_row_arithmetic_cannot_see(tmp_path, edit):
    root = make_plugin(tmp_path, NAMES)
    doc = json.loads((root / LEDGER).read_text())
    if edit == "brief_tokens":
        for row in doc["roles"].values():  # the arithmetic still holds row by row
            row["preamble_tokens"] += 1
        doc["brief_tokens"] -= 1
    elif edit == "both_row_figures":
        doc["roles"]["reviewer-sonnet"].update(first_request_tokens=100, preamble_tokens=100 - doc["brief_tokens"])
    elif edit == "claude_md_tokens":
        doc["claude_md_tokens"]["tokens"] += 5
    else:
        doc["listing"]["tokens"] += 5
    (root / LEDGER).write_text(json.dumps(doc))
    r = preamble_run(tmp_path, root)
    assert r.returncode == 1, out(r)
    assert any("figures_sha256" in ln and "edited by hand" in ln for ln in find(r, "FAIL", "preamble")), out(r)


def test_preamble_check_fails_on_a_ledger_with_no_context(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    doc = json.loads((root / LEDGER).read_text())
    del doc["context"]
    (root / LEDGER).write_text(json.dumps(doc))
    r = preamble_run(tmp_path, root)
    assert r.returncode == 1, out(r)
    assert "context" in find(r, "FAIL", "preamble")[0] and not find(r, "PASS", "preamble")


def test_preamble_fail_names_a_command_that_rewrites_the_ledger_the_check_reads(tmp_path):
    root = make_plugin(tmp_path, NAMES)
    path = root / "agents" / "lookup-haiku.md"
    path.write_text(path.read_text() + "More.\n")
    fail = find(preamble_run(tmp_path, root), "FAIL", "preamble")[0]
    command = re.search(r"run python3 -I \S+ preamble --measure --write-ledger (\S+)( \(from a neutral repo:.*\))?$", fail)
    assert command and command.group(1) == str(root.resolve() / LEDGER), fail
    assert "your normal config" in fail and "omitClaudeMd" in fail and "scratch" not in fail.replace(str(root.resolve()), "")  # the path may hold .scratch


# ---- the CLAUDE.md files a child is given

def two_copies(tmp_path):
    """Two files with identical text, as a global CLAUDE.md is when it also lies above the project as a `.claude/CLAUDE.md`."""
    one, two = tmp_path / "CLAUDE.md", tmp_path / ".claude" / "CLAUDE.md"
    two.parent.mkdir()
    for f in (one, two):
        f.write_text("# Global instructions\nBe brief.\n")
    return one, two


def test_preamble_measure_fails_a_child_given_the_same_claude_md_twice(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    one, two = two_copies(tmp_path)
    loaded = {"abl:c-md": [[str(one), one.read_text()], [str(two), two.read_text()]]}
    written = tmp_path / "ledger.json"
    r = measure(tmp_path, root, "--write-ledger", written, STUB_LOADED=json.dumps(loaded))
    assert r.returncode == 1, out(r)
    fail = find(r, "FAIL", "preamble")[0]
    assert "abl:c-md" in fail and "same instruction text 2 times" in fail and str(one) in fail and str(two) in fail
    assert not written.exists()


def test_preamble_measure_fails_a_role_child_given_the_same_claude_md_twice(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    one, two = two_copies(tmp_path)
    loaded = {"supespec:reviewer-sonnet": [[str(one), one.read_text()], [str(two), two.read_text()]]}
    r = measure(tmp_path, root, STUB_LOADED=json.dumps(loaded))
    assert r.returncode == 1, out(r)
    fail = find(r, "FAIL", "preamble")[0]
    assert "supespec:reviewer-sonnet" in fail and "same instruction text 2 times" in fail


def test_preamble_measure_fails_a_claude_md_the_context_check_cannot_see(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    loaded = {"abl:c-md": [["/nowhere/CLAUDE.md", "instructions the doctor does not look for"]]}
    written = tmp_path / "ledger.json"
    r = measure(tmp_path, root, "--write-ledger", written, STUB_LOADED=json.dumps(loaded))
    assert r.returncode == 1, out(r)
    assert "/nowhere/CLAUDE.md" in find(r, "FAIL", "preamble")[0] and "does not know to look for" in out(r)
    assert not written.exists()


def test_a_measure_in_a_project_with_claude_md_records_its_hash(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    rules = tmp_path / "CLAUDE.md"
    rules.write_text("# Project rules\n")
    loaded = {"abl:c-md": [[str(rules), rules.read_text()]]}
    r = measure(tmp_path, root, "--write-ledger", root / LEDGER, STUB_LOADED=json.dumps(loaded))
    assert r.returncode == 0, out(r)
    context = json.loads((root / LEDGER).read_text())["context"]
    above = ancestor_memory_hashes(tmp_path)
    assert context["claude_md_sha256"] == sorted([sha(rules.read_bytes()), *above]) and "label" not in context
    assert f"{1 + len(above)} CLAUDE.md file(s) loaded when measured" in out(r)


def test_a_measure_records_the_preamble_limiting_settings_of_its_config_dir_by_name_and_value_and_nothing_else(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "settings.json").write_text(json.dumps(dict(AUTHOR_KEYS, model="opus", hooks={"Stop": []}, enabledPlugins={"x@y": True})))
    r = measure(tmp_path, root, "--write-ledger", root / LEDGER, CLAUDE_CONFIG_DIR=str(cfg))
    assert r.returncode == 0, out(r)
    ledger = json.loads((root / LEDGER).read_text())
    assert ledger["context"]["measuring_config"] == AUTHOR_KEYS  # only the four keys, with their values
    assert "preamble-limiting settings in the config dir: includeGitInstructions, skillListingBudgetFraction, syncClaudeAiSkills, skillOverrides" in out(r)
    assert "opus" not in json.dumps(ledger) and "enabledPlugins" not in json.dumps(ledger)


def test_a_measure_in_a_neutral_project_says_so(tmp_path):
    root = make_plugin(tmp_path, NAMES, ledger=False)
    r = measure(tmp_path, root)
    assert "context: measuring" in out(r) and f"{len(ancestor_memory_hashes(tmp_path)) or 'no'} CLAUDE.md file(s)" in out(r) and "settings in the config dir: none" in out(r), out(r)


# ---- Batch 29: an override variable FAILs the runs that would otherwise prove the override

OVERRIDES = ["CLAUDE_CODE_EFFORT_LEVEL", "CLAUDE_CODE_SUBAGENT_MODEL_FORCE"]


def run_override_case(tmp_path, which, extra):
    root = make_plugin(tmp_path, NAMES, ledger=(which != "preamble-measure"))
    env = stub_env(tmp_path, NAMES, STUB_FIRST=json.dumps(FIRST), **extra)
    args = {
        "live": ["live-dispatch", "--plugin-root", root, "--out", tmp_path / "live-out"],
        "listing-measure": ["listing", "--plugin-root", root, "--measure"],
        "preamble-measure": ["preamble", "--plugin-root", root, "--measure"],
    }[which]
    return run_doctor(args, tmp_path, [make_stub_dir(tmp_path)], env)


@pytest.mark.parametrize("which", ["live", "listing-measure", "preamble-measure"])
@pytest.mark.parametrize("var", OVERRIDES)
def test_a_set_override_fails_every_run_that_would_prove_it_and_names_variable_and_reason(tmp_path, which, var):
    r = run_override_case(tmp_path, which, {var: "high"})
    assert r.returncode == 1, out(r)
    fails = [ln for ln in out(r).splitlines() if ln.startswith("FAIL")]
    assert fails and var in fails[0] and "overrides" in fails[0], out(r)
    assert stub_calls(tmp_path) == []  # nothing was run


@pytest.mark.parametrize("var", OVERRIDES)
def test_an_override_in_the_config_dirs_settings_env_fails_too(tmp_path, var):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "settings.json").write_text(json.dumps({"env": {var: "opus"}}))
    r = run_override_case(tmp_path, "live", {"CLAUDE_CONFIG_DIR": str(cfg)})
    assert r.returncode == 1 and var in out(r) and "settings" in out(r), out(r)
    assert stub_calls(tmp_path) == []


@pytest.mark.parametrize("which", ["live", "listing-measure", "preamble-measure"])
def test_the_default_only_subagent_model_variable_is_ignored(tmp_path, which):
    r = run_override_case(tmp_path, which, {"CLAUDE_CODE_SUBAGENT_MODEL": "opus"})
    assert r.returncode == 0, out(r)
    assert "CLAUDE_CODE_SUBAGENT_MODEL" not in out(r)


def test_an_empty_override_variable_is_not_set(tmp_path):
    r = run_override_case(tmp_path, "live", {"CLAUDE_CODE_EFFORT_LEVEL": " "})
    assert r.returncode == 0, out(r)


def test_scrubbed_env_lists_exactly_what_it_keeps():
    doctor = load_doctor()
    dropped = ["CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_EXECPATH", "CLAUDE_EFFORT", "CLAUDE_PID",
               "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_SUBAGENT_MODEL", "CLAUDE_CODE_MAX_CONTEXT_TOKENS", "CLAUDE_CODE_CHILD_SESSION"]
    kept = ["CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_OAUTH_REFRESH_TOKEN", "CLAUDE_CODE_CLIENT_CERT", "CLAUDE_CODE_CLIENT_KEY",
            "CLAUDE_CODE_HTTPS_PROXY", "CLAUDE_CODE_SKIP_BEDROCK_AUTH", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
            "CLAUDE_CODE_EFFORT_LEVEL", "CLAUDE_CODE_SUBAGENT_MODEL_FORCE"]  # the last two FAIL the run first, so they never reach claude
    env = {k: "x" for k in dropped + kept}
    env.update(PATH="/bin", ANTHROPIC_BASE_URL="u")
    assert sorted(doctor.scrubbed_env(env)) == sorted(kept + ["PATH", "ANTHROPIC_BASE_URL"])


# ---- round 3: an override set in the project's own settings files FAILs the same way

PROJECT_SETTINGS = [".claude/settings.json", ".claude/settings.local.json"]


@pytest.mark.parametrize("which", ["live", "listing-measure", "preamble-measure"])
@pytest.mark.parametrize("var", OVERRIDES)
@pytest.mark.parametrize("settings", PROJECT_SETTINGS)
def test_an_override_in_a_project_settings_env_fails_before_any_claude_run(tmp_path, which, var, settings):
    path = tmp_path / settings  # the project is the directory the doctor runs in
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"env": {var: "opus"}}))
    r = run_override_case(tmp_path, which, {})
    assert r.returncode == 1, out(r)
    fails = [ln for ln in out(r).splitlines() if ln.startswith("FAIL")]
    assert fails and var in fails[0] and str(path) in fails[0] and "overrides" in fails[0], out(r)
    assert stub_calls(tmp_path) == []


@pytest.mark.parametrize("settings", PROJECT_SETTINGS)
def test_a_project_settings_env_without_an_override_or_with_only_the_default_only_variable_passes(tmp_path, settings):
    path = tmp_path / settings
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"env": {"CLAUDE_CODE_SUBAGENT_MODEL": "opus", "OTHER": "1"}}))
    assert run_override_case(tmp_path, "live", {}).returncode == 0


@pytest.mark.parametrize("settings", PROJECT_SETTINGS)
def test_an_unreadable_project_settings_file_is_not_an_override(tmp_path, settings):
    path = tmp_path / settings
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json")
    assert run_override_case(tmp_path, "live", {}).returncode == 0


# ---- the auto-memory index of a linked git worktree is the main checkout's

def _git_env(base):
    return {**os.environ, "GIT_CEILING_DIRECTORIES": str(base.parent), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def _git(env, *args, cwd):
    subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True)


def _memory_index(cfg, project):
    index = cfg / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(project)) / "memory" / "MEMORY.md"
    index.parent.mkdir(parents=True)
    index.write_text("- memory\n")
    return index


def test_a_linked_worktree_loads_the_main_checkouts_auto_memory_index(tmp_path, monkeypatch):
    base = tmp_path / "repos"
    main, linked, cfg = base / "main", base / "linked", tmp_path / "cfg"
    main.mkdir(parents=True)
    env = _git_env(base)
    _git(env, "init", "-q", cwd=main)
    _git(env, "commit", "-q", "--allow-empty", "-m", "x", cwd=main)
    _git(env, "worktree", "add", "-q", str(linked), "-b", "side", cwd=main)
    main_index = _memory_index(cfg, main.resolve())
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(base.parent))
    got = load_doctor().memory_files(linked, cfg)
    assert main_index in got
    assert not any(re.sub(r"[^A-Za-z0-9]", "-", str(linked)) in str(p) for p in got)
    assert got.count(main_index) == 1


def test_a_linked_worktree_with_no_main_index_names_no_index(tmp_path, monkeypatch):
    base = tmp_path / "repos"
    main, linked, cfg = base / "main", base / "linked", tmp_path / "cfg"
    main.mkdir(parents=True)
    env = _git_env(base)
    _git(env, "init", "-q", cwd=main)
    _git(env, "commit", "-q", "--allow-empty", "-m", "x", cwd=main)
    _git(env, "worktree", "add", "-q", str(linked), "-b", "side", cwd=main)
    _memory_index(cfg, linked.resolve())  # a worktree-named folder is not where Claude Code keeps it
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(base.parent))
    got = load_doctor().memory_files(linked, cfg)
    assert not any(p.name == "MEMORY.md" for p in got)


def test_the_main_checkout_and_a_non_git_directory_keep_their_own_auto_memory_index(tmp_path, monkeypatch):
    base = tmp_path / "repos"
    main, plain, cfg = base / "main", base / "plain", tmp_path / "cfg"
    main.mkdir(parents=True)
    plain.mkdir()
    _git(_git_env(base), "init", "-q", cwd=main)
    main_index = _memory_index(cfg, main.resolve())
    plain_index = _memory_index(cfg, plain.resolve())
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(base.parent))
    doctor = load_doctor()
    assert main_index in doctor.memory_files(main, cfg)
    assert plain_index in doctor.memory_files(plain, cfg)


# ---- fix round 1: every directory inside one repository shares the main checkout's auto-memory index

def _repo_dirs(tmp_path, monkeypatch):
    base = tmp_path / "repos"
    base.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    return base, _git_env(base), tmp_path / "cfg"


def _commit_repo(env, root):
    root.mkdir(parents=True)
    _git(env, "init", "-q", cwd=root)
    _git(env, "commit", "-q", "--allow-empty", "-m", "x", cwd=root)


def _resolves_to(doctor, project, cfg, index):
    """The one auto-memory index memory_files names for `project`, as a path (None when it names no MEMORY.md)."""
    got = [p for p in doctor.memory_files(project, cfg) if p.name == "MEMORY.md"]
    assert got == ([index] if index else [])


def test_every_directory_of_the_main_checkout_and_of_a_linked_worktree_maps_to_the_main_index(tmp_path, monkeypatch):
    base, env, cfg = _repo_dirs(tmp_path, monkeypatch)
    main, linked = base / "main", base / "linked"
    _commit_repo(env, main)
    _git(env, "worktree", "add", "-q", str(linked), "-b", "side", cwd=main)
    for rel in ("sub/deep",):
        (main / rel).mkdir(parents=True)
        (linked / rel).mkdir(parents=True)
    index = _memory_index(cfg, main.resolve())
    doctor = load_doctor()
    for project in (main, main / "sub", main / "sub" / "deep", linked, linked / "sub", linked / "sub" / "deep"):
        _resolves_to(doctor, project, cfg, index)


def test_a_submodule_is_its_own_repository_so_it_and_its_subdirectories_keep_the_submodules_own_path(tmp_path, monkeypatch):
    base, env, cfg = _repo_dirs(tmp_path, monkeypatch)
    main, lib = base / "main", base / "lib"
    _commit_repo(env, main)
    _commit_repo(env, lib)
    _git(env, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(lib), "vendor", cwd=main)
    sub = main / "vendor"
    (sub / "pkg").mkdir()
    main_index = _memory_index(cfg, main.resolve())
    sub_index = _memory_index(cfg, sub.resolve())
    doctor = load_doctor()
    _resolves_to(doctor, main, cfg, main_index)
    _resolves_to(doctor, sub, cfg, sub_index)
    _resolves_to(doctor, sub / "pkg", cfg, sub_index)


def test_a_repository_whose_git_dir_is_not_named_dot_git_is_its_own_root_for_the_root_and_its_subdirectories(tmp_path, monkeypatch):
    base, env, cfg = _repo_dirs(tmp_path, monkeypatch)
    work = base / "work"
    work.mkdir()
    _git(env, "init", "-q", "--separate-git-dir", str(base / "store"), cwd=work)
    (work / "sub").mkdir()
    index = _memory_index(cfg, work.resolve())
    doctor = load_doctor()
    _resolves_to(doctor, work, cfg, index)
    _resolves_to(doctor, work / "sub", cfg, index)


def test_a_directory_outside_any_repository_or_that_does_not_exist_keeps_its_own_path(tmp_path, monkeypatch):
    base, env, cfg = _repo_dirs(tmp_path, monkeypatch)
    plain = base / "plain"
    (plain / "sub").mkdir(parents=True)
    index = _memory_index(cfg, plain.resolve())
    doctor = load_doctor()
    _resolves_to(doctor, plain, cfg, index)
    _resolves_to(doctor, plain / "sub", cfg, None)
    assert doctor.memory_project(base / "missing") == base / "missing"
