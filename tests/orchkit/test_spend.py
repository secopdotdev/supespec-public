import json

from orchkit import BROKEN, OK, USAGE, spend


def _rec(model, ts, i, o, cr, cw, mid):
    return {"type": "assistant", "timestamp": ts, "message": {"id": mid, "model": model, "usage": {
        "input_tokens": i, "output_tokens": o, "cache_read_input_tokens": cr, "cache_creation_input_tokens": cw}}}


def _fixture(tmp_path):
    p = tmp_path / "t.jsonl"
    rows = [
        _rec("opus", "2026-01-01T00:00:00Z", 1, 2, 3, 4, "a"),
        _rec("opus", "2026-01-02T00:00:00Z", 10, 20, 30, 40, "b"),
        _rec("sonnet", "2026-01-02T00:00:00Z", 100, 200, 300, 400, "c"),
    ]
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return p


def _ctx(budget=None):
    return {"cfg": {"approvals": {"budget_usd": budget}}}


def test_spend_sums_usage_per_model(tmp_path, capsys):
    assert spend.main([str(_fixture(tmp_path))], _ctx()) == OK
    out = capsys.readouterr().out.splitlines()
    assert "spend: opus in=11 cache_read=33 cache_write=44 out=22" in out
    assert "spend: sonnet in=100 cache_read=300 cache_write=400 out=200" in out
    assert out[-1] == "spend: total in=111 cache_read=333 cache_write=444 out=222"


def test_spend_since_skips_earlier_records(tmp_path, capsys):
    assert spend.main([str(_fixture(tmp_path)), "--since", "2026-01-02T00:00:00Z"], _ctx()) == OK
    out = capsys.readouterr().out.splitlines()
    assert "spend: opus in=10 cache_read=30 cache_write=40 out=20" in out
    assert out[-1] == "spend: total in=110 cache_read=330 cache_write=440 out=220"


def test_spend_mentions_budget_when_set(tmp_path, capsys):
    assert spend.main([str(_fixture(tmp_path))], _ctx(25)) == OK
    assert "spend: budget_usd=25 is set; this report counts tokens, not dollars" in capsys.readouterr().out
    spend.main([str(_fixture(tmp_path))], _ctx())
    assert "budget_usd" not in capsys.readouterr().out


def test_spend_json(tmp_path, capsys):
    assert spend.main([str(_fixture(tmp_path)), "--json"], _ctx()) == OK
    data = json.loads(capsys.readouterr().out)
    assert data["total"]["out"] == 222 and data["models"]["opus"]["in"] == 11


def test_spend_missing_path_is_usage(capsys):
    assert spend.main([], _ctx()) == USAGE
    assert spend.main(["x", "--bogus"], _ctx()) == USAGE


def test_spend_unreadable_is_broken(tmp_path):
    assert spend.main([str(tmp_path / "nope.jsonl")], _ctx()) == BROKEN
