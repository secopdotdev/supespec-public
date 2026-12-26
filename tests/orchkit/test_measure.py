import json
import re
from pathlib import Path

from orchkit import BROKEN, OK, USAGE, config, measure

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "transcript.jsonl"


def run(**kw):
    with open(FIXTURE, encoding="utf-8") as handle:
        return measure.measure(handle, **kw)


def test_turns_split_by_prompt_kind():
    kinds = run()["kinds"]
    assert kinds["sweep"]["turns"] == 2
    assert kinds["orchestrator"]["turns"] == 2
    assert kinds["other"]["turns"] == 2
    assert run()["total"]["turns"] == 6


def test_meta_prompt_without_prefix_does_not_start_a_turn():
    # the isMeta reminder at 11:30 belongs to the turn in progress
    other = run()["kinds"]["other"]
    assert other["turns"] == 2
    assert other["calls"] == 4


def test_each_message_id_counted_once():
    sweep = run()["kinds"]["sweep"]
    assert sweep["calls"] == 4
    assert sweep["output_tokens"] == 20 + 10 + 100 + 110


def test_input_is_sum_of_three_fields():
    sweep = run()["kinds"]["sweep"]
    assert sweep["input_tokens"] == (10 + 100 + 5) + 201 + 409 + 419
    assert sweep["context_per_call"] == round(sweep["input_tokens"] / 4, 1)
    assert run()["total"]["input_tokens"] == 1144 + 1284 + 1502


def test_tool_counts_by_distinct_tool_use_id():
    kinds = run()["kinds"]
    assert kinds["sweep"]["tools"] == {"Bash": 3}
    assert kinds["orchestrator"]["tools"] == {"Agent": 1, "Bash": 2, "SendMessage": 1}
    assert run()["total"]["tools"] == {"Agent": 1, "Bash": 6, "SendMessage": 1}


def test_bash_classes_and_result_bytes():
    # project-specific classes come from config; the package default holds only generic ones
    assert run()["total"]["bash_classes"] == {"curl": 2, "worktree_remove": 1}
    project = {"build_site": re.compile(r"build_site"),
               "restart": re.compile(r"restart.*(server|service)|systemctl --user restart"),
               "worker": re.compile(r"worker"),
               "worktree_remove": re.compile(r"worktree remove"), "curl": re.compile(r"curl")}
    total = run(bash_classes=project)["total"]["bash_classes"]
    assert total == {"build_site": 1, "curl": 2, "restart": 1, "worker": 1, "worktree_remove": 1}


def test_config_supplies_turn_prefixes_and_bash_classes(capsys):
    cfg = config.defaults()
    cfg["measure"]["bash_classes"] = {"w": "worker"}
    assert measure.main([str(FIXTURE), "--json"], {"cfg": cfg}) == OK
    assert json.loads(capsys.readouterr().out)["total"]["bash_classes"] == {"w": 1}
    cfg["measure"]["turn_prefixes"] = {"sweep": "please merge", "message": "Controller sweep"}
    assert measure.main([str(FIXTURE), "--json"], {"cfg": cfg}) == OK
    kinds = json.loads(capsys.readouterr().out)["kinds"]
    assert (kinds["sweep"]["turns"], kinds["orchestrator"]["turns"]) == (1, 2)
    sweep = run()["kinds"]["sweep"]
    assert sweep["result_bytes_median"] == 24
    assert sweep["result_bytes_mean"] == 24.0


def test_since_filters_on_timestamp():
    result = run(since=measure._parse_time("2026-11-13"))
    assert result["kinds"]["sweep"]["turns"] == 1
    assert result["kinds"]["orchestrator"]["turns"] == 0
    assert result["kinds"]["other"]["turns"] == 1


def test_until_filters_on_timestamp_and_is_exclusive():
    result = run(until=measure._parse_time("2026-11-12T10:00:00Z"))
    assert result["kinds"]["sweep"]["turns"] == 1
    assert result["kinds"]["orchestrator"]["turns"] == 1
    assert result["kinds"]["other"]["turns"] == 0
    assert result["last"] == "2026-11-12T09:00:05Z"


def test_prefixes_are_configurable():
    result = run(sweep_prefix="please merge", message_prefix="Controller sweep")
    assert result["kinds"]["sweep"]["turns"] == 1
    assert result["kinds"]["orchestrator"]["turns"] == 2
    assert result["kinds"]["other"]["turns"] == 2


def test_defaults_are_the_documented_prefixes():
    assert measure.DEFAULT_SWEEP_PREFIX == "Controller sweep"
    assert measure.DEFAULT_MESSAGE_PREFIX == "Another Claude session"


def test_malformed_lines_are_skipped_not_fatal():
    assert run()["skipped"] == 2
    assert measure.measure(["{", "", "oops"])["skipped"] == 2


def test_table_text(capsys):
    assert measure.main([str(FIXTURE)], {}) == OK
    out = capsys.readouterr().out
    assert "| turn kind | turns | API calls |" in out
    assert "| scheduled controller sweep | 2 | 4 |" in out
    assert "| total | 6 | 12 |" in out
    assert "skipped=2" in out


def test_json_output(capsys):
    assert measure.main([str(FIXTURE), "--json", "--since", "2026-11-13"], {}) == OK
    data = json.loads(capsys.readouterr().out)
    assert data["kinds"]["sweep"]["turns"] == 1
    assert data["skipped"] == 2


def test_usage_errors(capsys):
    assert measure.main([], {}) == USAGE
    assert measure.main([str(FIXTURE), "--since", "yesterday"], {}) == USAGE
    assert measure.main([str(FIXTURE), "--bogus"], {}) == USAGE

def test_unreadable_file_is_broken_not_usage(capsys):
    assert measure.main(["/nonexistent/transcript.jsonl"], {}) == BROKEN


def test_wrong_shape_records_are_skipped_not_fatal():
    good = json.dumps({"type": "user", "timestamp": "2026-11-12T08:00:00Z",
                       "message": {"content": "hello"}})
    bad = [
        {"type": "assistant", "message": {"id": [1]}},
        {"type": "assistant", "message": {"id": "x", "content": [{"type": "tool_use", "id": {"a": 1}, "name": "Bash"}]}},
        {"type": "assistant", "message": {"id": "y", "content": [{"type": "tool_use", "id": "z", "name": "Bash", "input": "ls"}]}},
        {"type": "assistant", "message": {"id": "w", "content": [{"type": "tool_use", "id": "q", "name": "Bash", "input": [1]}]}},
        {"type": "user", "message": "text"},
        {"type": "assistant", "message": {"id": "v", "usage": {"input_tokens": "9"}, "content": "no list"}},
    ]
    lines = [good] + [json.dumps(r) for r in bad] + ["[" * 100000]
    result = measure.measure(lines)
    assert result["skipped"] == 5
    assert result["kinds"]["other"]["turns"] == 1
    assert result["kinds"]["other"]["tools"] == {}
    assert measure.measure(lines, since=measure._parse_time("2026-11-01"))["skipped"] == 7


def _summary_file(tmp_path, name, data):
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def _rows(out):
    return [[cell.strip() for cell in line.strip().strip("|").split("|")]
            for line in out.splitlines() if line.startswith("|")]


def test_compare_prints_deltas(tmp_path, capsys):
    before = run()
    after = json.loads(json.dumps(before))
    after["kinds"]["sweep"]["input_tokens"] += 500
    after["kinds"]["sweep"]["output_tokens"] -= 7
    after["kinds"]["orchestrator"]["input_tokens"] += 3
    b = _summary_file(tmp_path, "before.json", before)
    a = _summary_file(tmp_path, "after.json", after)
    assert measure.main(["compare", b, a, "--min-n", "2"], {}) == OK
    rows = _rows(capsys.readouterr().out)
    assert ["scheduled controller sweep", "1,144", "1,644", "+500", "240", "233", "-7"] in rows
    assert ["message from an orchestrator", "1,284", "1,287", "+3", "180", "180", "+0"] in rows


def test_summary_reports_cache_tokens_apart_from_input():
    sweep = run()["kinds"]["sweep"]
    assert sweep["cache_tokens"] == (100 + 5) + 200 + 400 + 410
    assert sweep["cache_tokens"] < sweep["input_tokens"]
    assert run()["total"]["cache_tokens"] == sum(run()["kinds"][k]["cache_tokens"] for k in measure.KINDS)


def test_compare_prints_cache_delta(tmp_path, capsys):
    before = run()
    after = json.loads(json.dumps(before))
    after["kinds"]["sweep"]["cache_tokens"] += 321
    b = _summary_file(tmp_path, "before.json", before)
    a = _summary_file(tmp_path, "after.json", after)
    assert measure.main(["compare", b, a, "--min-n", "2"], {}) == OK
    out = capsys.readouterr().out
    rows = _rows(out)
    cache = before["kinds"]["sweep"]["cache_tokens"]
    assert ["scheduled controller sweep", f"{cache:,}", f"{cache + 321:,}", "+321"] in rows
    assert "no separate cache field" not in out


def test_compare_says_so_when_a_summary_has_no_cache_field(tmp_path, capsys):
    old = run()
    for row in old["kinds"].values():
        del row["cache_tokens"]
    b = _summary_file(tmp_path, "old.json", old)
    a = _summary_file(tmp_path, "new.json", run())
    assert measure.main(["compare", b, a, "--min-n", "2"], {}) == OK
    assert "cache tokens: not compared, a summary has no cache_tokens field" in capsys.readouterr().out


def test_compare_refuses_small_sample_exit_3(tmp_path, capsys):
    # the fixture has 2 controller sweep turns, below the default floor of 5
    b = _summary_file(tmp_path, "before.json", run())
    a = _summary_file(tmp_path, "after.json", run())
    assert measure.main(["compare", b, a], {}) == 3
    out = capsys.readouterr().out
    assert "insufficient sample (n=2)" in out
    assert "| turn kind" not in out
    assert measure.main(["compare", b, a, "--min-n=3"], {}) == 3
    assert "insufficient sample (n=2)" in capsys.readouterr().out


def test_compare_missing_or_invalid_file_exits_2(tmp_path, capsys):
    good = _summary_file(tmp_path, "good.json", run())
    assert measure.main(["compare", str(tmp_path / "nope.json"), good, "--min-n", "2"], {}) == BROKEN
    assert "cannot read" in capsys.readouterr().err
    not_json = tmp_path / "not_json.json"
    not_json.write_text("{not json", encoding="utf-8")
    assert measure.main(["compare", good, str(not_json), "--min-n", "2"], {}) == BROKEN
    assert "cannot read" in capsys.readouterr().err
    shape = _summary_file(tmp_path, "shape.json", {"kinds": []})
    assert measure.main(["compare", good, shape, "--min-n", "2"], {}) == BROKEN
    assert "measure --json summary" in capsys.readouterr().err


def test_compare_usage_errors(tmp_path, capsys):
    good = _summary_file(tmp_path, "good.json", run())
    assert measure.main(["compare", good], {}) == USAGE
    assert measure.main(["compare", good, good, "--min-n", "x"], {}) == USAGE
    assert measure.main(["compare", good, good, "--min-n", "-1"], {}) == USAGE
    capsys.readouterr()


def test_since_equal_to_a_record_timestamp_is_inclusive():
    result = run(since=measure._parse_time("2026-11-13T08:00:00Z"))
    assert result["kinds"]["sweep"]["turns"] == 1
    assert result["first"] == "2026-11-13T08:00:00Z"


def test_since_with_offset_is_converted():
    # 10:00+02:00 is 08:00Z: includes the 11-13 sweep
    assert run(since=measure._parse_time("2026-11-13T10:00:00+02:00"))["kinds"]["sweep"]["turns"] == 1
    # 09:00+02:00 is 07:00Z: same; 11:00+02:00 is 09:00Z: excludes it
    assert run(since=measure._parse_time("2026-11-13T11:00:00+02:00"))["kinds"]["sweep"]["turns"] == 0


def test_naive_time_is_utc():
    assert run(since=measure._parse_time("2026-11-13T08:00:00"))["kinds"]["sweep"]["turns"] == 1
    assert run(since=measure._parse_time("2026-11-13T08:00:01"))["kinds"]["sweep"]["turns"] == 0
