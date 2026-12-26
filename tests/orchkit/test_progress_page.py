import re

import pytest

from orchkit import config, progress_page as pp

PAY = "docs/superpowers/plans/pay-flow.md"


def zone(name, body):
    return f"[//]: # (orchkit:begin {name})\n\n{body}\n[//]: # (orchkit:end {name})\n"


HEADER = "- Plans merged: 1/2\n- Refreshed: 2026-11-21 10:00, tip a1b2c3d\n"
OBJ = ("| Requirement | Plans | Status | Done |\n|---|---|---|---|\n"
       f"| Customer can pay by card | [Card payment end to end]({PAY}) | planned | ▰▰▰▰▰▱▱▱▱▱ 1/2 |\n"
       "| Admin can refund | none | none, unplanned since 2026-11-21 | ⬜ |\n")
MISSING = "- Admin can refund: no plan yet\n"
PLANS = ("| Plan | Delivers | Status | Tasks | Note |\n|---|---|---|---|---|\n"
         f"| [Card payment end to end]({PAY}) | Pay by card | 🔶 | 1/2 | waits on key |\n"
         "| [Early pipeline]() | Seed data | ✅ a1b2c3d | 3/3 | |\n"
         "\n- docs/superpowers/plans/2026-09-*.md: Early pipeline plans\n")
LANDED = f"- {PAY}: a1b2c3d\n"
RESUME = "| Plan | Next |\n|---|---|\n| Card payment end to end | task 2 |\n"
CARRY = "| Open task | From plan | Why |\n|---|---|---|\n| Retry refunds | Card payment end to end | slow |\n"


def build(header=HEADER, obj=OBJ, missing=MISSING, plans=PLANS, landed=LANDED, resume=RESUME):
    return (
        "# Progress\n\n**Goal:** Customers pay and admins refund.\n\n"
        + zone("header", header)
        + "\n## Objectives\n\nHand note about objectives.\n\n" + zone("objective-marks", obj)
        + "\n## Missing\n\n" + zone("missing", missing)
        + "\n## Plans\n\n" + zone("plans", plans) + "\n" + zone("landed", landed)
        + "\n## Resume point\n\n" + zone("resume", resume)
        + "\n## Waiting on you\n\nNothing.\n"
        + "\n## Carry-over\n\n" + CARRY
        + "\n## Deferred\n\nHand-written, kept as is.   \n"
    )


PAGE = build()


def test_parse_reads_all_zones_and_sections():
    page = pp.parse(PAGE)
    assert page.sections == list(pp.SECTIONS)
    assert set(page.zones) == set(pp.ZONES) and len(page.zones) == 6


def test_round_trip_keeps_hand_bytes():
    page = pp.parse(PAGE)
    assert pp.render(page, page.zones) == PAGE
    new = dict(page.zones, resume="| Plan | Next |\n|---|---|\n| Card payment end to end | task 3 |\n")
    out = pp.render(page, new)
    start = PAGE.index("[//]: # (orchkit:begin resume)")
    end = PAGE.index("[//]: # (orchkit:end resume)")
    assert out[:start] == PAGE[:start]
    assert out.endswith(PAGE[end:])
    assert out[start:].startswith("[//]: # (orchkit:begin resume)\n\n| Plan | Next |")
    assert "task 3 |\n\n[//]: # (orchkit:end resume)" in out
    assert pp.parse(out).zones["resume"].strip().endswith("task 3 |")


def test_round_trip_keeps_odd_hand_bytes():
    odd = PAGE.replace("Hand note about objectives.", "Hand note\t \r\n\n\n  more   ").replace("\n## Missing", "\n\n\n## Missing")
    page = pp.parse(odd)
    assert pp.render(page, page.zones) == odd


@pytest.mark.parametrize("text", ["", "\n\n", "  \n\t\n"])
def test_empty_and_whitespace_raise_ledger_readable(text):
    with pytest.raises(pp.PageError) as e:
        pp.parse(text)
    assert e.value.rule == "ledger-readable"


def test_missing_section_or_marker_raises_required_sections():
    with pytest.raises(pp.PageError) as e:
        pp.parse(PAGE.replace("## Deferred", "Deferred"))
    assert e.value.rule == "required-sections-present"
    with pytest.raises(pp.PageError) as e:
        pp.parse(PAGE.replace("[//]: # (orchkit:end plans)\n", ""))
    assert e.value.rule == "required-sections-present"
    with pytest.raises(pp.PageError) as e:
        pp.parse(PAGE.replace("[//]: # (orchkit:begin landed)\n", ""))
    assert e.value.rule == "required-sections-present"


def test_notes_parsed_by_plan_path():
    assert pp.parse(PAGE).notes == {PAY: "waits on key"}


def test_objectives_parse_plans_and_unplanned():
    objs = pp.parse(PAGE).objectives
    assert [o.row for o in objs] == [0, 1]
    assert objs[0].plans == [PAY] and objs[0].unplanned_since is None
    assert objs[0].requirement == "Customer can pay by card"
    assert objs[0].done_cell == "▰▰▰▰▰▱▱▱▱▱ 1/2"
    assert objs[1].unplanned_since == "2026-11-21" and objs[1].plans == []
    assert objs[1].done_cell == "⬜"


def test_groups_and_carry_over_parsed():
    page = pp.parse(PAGE)
    assert page.groups == [("docs/superpowers/plans/2026-09-*.md", "Early pipeline plans")]
    assert page.carry_over == [("Retry refunds", "Card payment end to end")]


def test_mask_blanks_lag_fields():
    a = PLANS
    b = PLANS.replace("🔶", "merging (tip a1b2c3d)").replace("| 1/2 |", "| 2/2 |")
    assert a != b and pp.mask("plans", a) == pp.mask("plans", b)
    c = PLANS.replace("| 1/2 |", "| 0/9 |").replace("✅ a1b2c3d", "✅ f00dfee")
    assert pp.mask("plans", a) == pp.mask("plans", c)
    h2 = HEADER.replace("1/2", "2/2").replace("10:00, tip a1b2c3d", "11:30, tip beef123")
    assert pp.mask("header", HEADER) == pp.mask("header", h2)
    assert pp.mask("header", HEADER) != pp.mask("header", HEADER + "- Branch: main\n")
    for z in ("landed", "resume", "missing"):
        assert pp.mask(z, "- x: aaaaaaa\n") == pp.mask(z, "something else\n\n")
    assert pp.mask("plans", a) != pp.mask("plans", PLANS.replace("Pay by card", "Pay by cash"))
    assert pp.mask("plans", a) != pp.mask("plans", PLANS.replace("Card payment end to end", "Card checkout"))
    assert pp.mask("plans", a) != pp.mask("plans", PLANS.replace("pay-flow.md", "pay-flows.md"))
    assert pp.mask("plans", a) != pp.mask("plans", PLANS.replace("waits on key", "key arrived"))
    assert pp.mask("plans", a) != pp.mask("plans", PLANS + "| [New](docs/superpowers/plans/n.md) | x | ⬜ | 0/1 | |\n")
    ob = OBJ.replace("1/2", "2/2").replace("⬜", "✅")
    assert pp.mask("objective-marks", OBJ) == pp.mask("objective-marks", ob)
    assert pp.mask("objective-marks", OBJ) != pp.mask("objective-marks", OBJ.replace("Admin can refund", "Admin refunds"))


def test_no_html_in_render():
    page = pp.parse(PAGE)
    assert not re.search(r"<[A-Za-z!]", pp.render(page, page.zones))
    new = dict(page.zones, header=HEADER.replace("1/2", "2/2"), plans=PLANS)
    assert not re.search(r"<[A-Za-z!]", pp.render(page, new))


def test_marker_without_blank_lines_raises():
    bad = PAGE.replace("task 2 |\n\n[//]: # (orchkit:end resume)", "task 2 |\n[//]: # (orchkit:end resume)")
    assert bad != PAGE
    with pytest.raises(pp.PageError) as e:
        pp.parse(bad)
    assert e.value.rule == "required-sections-present"
    bad = PAGE.replace("(orchkit:begin resume)\n\n", "(orchkit:begin resume)\n")
    with pytest.raises(pp.PageError) as e:
        pp.parse(bad)
    assert e.value.rule == "required-sections-present"
    bad = PAGE.replace("\n\n[//]: # (orchkit:begin plans)", "\n[//]: # (orchkit:begin plans)")
    assert bad != PAGE
    with pytest.raises(pp.PageError):
        pp.parse(bad)
    bad = PAGE.replace("(orchkit:end plans)\n\n", "(orchkit:end plans)\n")
    assert bad != PAGE
    with pytest.raises(pp.PageError):
        pp.parse(bad)


def test_sections_out_of_order_raise():
    swapped = PAGE.replace("## Plans", "## @@").replace("## Missing", "## Plans").replace("## @@", "## Missing")
    with pytest.raises(pp.PageError) as e:
        pp.parse(swapped)
    assert e.value.rule == "required-sections-present"


def test_objective_marks_rewrites_only_done_cells():
    page = pp.parse(PAGE)
    body = pp.with_done(page.zones["objective-marks"], {1: "▰▰▰▰▰▰▰▰▰▰ 2/2"})
    assert body == page.zones["objective-marks"].replace("| ⬜ |", "| ▰▰▰▰▰▰▰▰▰▰ 2/2 |")
    out = pp.render(page, dict(page.zones, **{"objective-marks": body}))
    assert out == PAGE.replace("| ⬜ |", "| ▰▰▰▰▰▰▰▰▰▰ 2/2 |")
    again = pp.parse(out)
    assert again.objectives[1].done_cell == "▰▰▰▰▰▰▰▰▰▰ 2/2" and again.objectives[0].done_cell == "▰▰▰▰▰▱▱▱▱▱ 1/2"
    assert pp.with_done(page.zones["objective-marks"], {}) == page.zones["objective-marks"]


def test_landed_lines_parsed():
    assert pp.parse(PAGE).landed == {PAY: "a1b2c3d"}


def test_trim_caps_at_80_on_word_boundary():
    goal = "word " * 100
    out = pp.trim(goal)
    assert len(out) <= 81 and out.endswith("…") and not out.endswith(" …")
    assert out[:-1].split(" ")[-1] == "word"
    one = pp.trim("x" * 500)
    assert len(one) == 81 and one.endswith("…")
    forty = "a" * 19 + " " + "b" * 20
    assert pp.trim(forty) == forty
    assert pp.trim("x" * 80) == "x" * 80


def test_config_progress_defaults():
    d = config.defaults()["progress"]
    assert d["page"] == "progress.md"
    assert d["plans"] == ["docs/superpowers/plans/*.md", "specs/*/*-sdd-plan.md"]
    assert d["plans_exclude"] == ["*review*"]
    assert d["specs"] == ["specs/*/"]
    assert d["ignore_branches"] == []


# ---- fix round 1: overlapping zones, marker-like lines, and the cases the first mutation pass found uncovered

def _move_block(text, name, before_marker):
    """`text` with the whole `name` zone block moved to sit just before the line `before_marker`."""
    begin = f"[//]: # (orchkit:begin {name})\n\n"
    end = f"[//]: # (orchkit:end {name})\n"
    s = text.index(begin)
    e = text.index(end) + len(end)
    block = text[s:e]
    rest = text[:s] + text[e:]
    at = rest.index(before_marker)
    return rest[:at] + block + "\n" + rest[at:]


def test_nested_zone_raises_required_sections():
    nested = _move_block(PAGE, "missing", "[//]: # (orchkit:end header)")
    assert nested != PAGE
    with pytest.raises(pp.PageError) as e:
        pp.parse(nested)
    assert e.value.rule == "required-sections-present"
    with pytest.raises(ValueError):
        pp.parse(nested)


def test_interleaved_zones_raise_required_sections():
    begin = "[//]: # (orchkit:begin landed)\n\n"
    moved = PAGE.replace(begin, "", 1)
    at = moved.index("[//]: # (orchkit:end header)")
    interleaved = moved[:at] + begin + moved[at:]
    with pytest.raises(pp.PageError) as e:
        pp.parse(interleaved)
    assert e.value.rule == "required-sections-present"


@pytest.mark.parametrize("name", ["Extra2", "plans2", "PLANS", "a_b", "x.y"])
def test_marker_like_line_with_odd_zone_name_raises(name):
    bad = PAGE.replace("## Deferred", f"[//]: # (orchkit:begin {name})\n\n## Deferred")
    assert bad != PAGE
    with pytest.raises(pp.PageError) as e:
        pp.parse(bad)
    assert e.value.rule == "required-sections-present"
    bad = PAGE.replace("## Deferred", f"[//]: # (orchkit:end {name})\n\n## Deferred")
    with pytest.raises(pp.PageError):
        pp.parse(bad)


def test_unknown_but_well_formed_zone_raises():
    extra = "[//]: # (orchkit:begin extra)\n\n- x\n\n[//]: # (orchkit:end extra)\n"
    with pytest.raises(pp.PageError) as e:
        pp.parse(PAGE.replace("## Deferred", extra + "\n## Deferred"))
    assert e.value.rule == "required-sections-present"


def test_render_refuses_unknown_zone_and_marker_line_in_body():
    page = pp.parse(PAGE)
    with pytest.raises(ValueError, match="unknown zone"):
        pp.render(page, {"nope": "x\n"})
    for body in ("x\n[//]: # (orchkit:end plans)\ny\n", "[//]: # (orchkit:begin resume)\n", "ok\r\n[//]: # (orchkit:end header)\r\n"):
        with pytest.raises(ValueError, match="marker"):
            pp.render(page, {"plans": body})
    assert pp.render(page, {"plans": "a [//]: # (orchkit:end plans) b\n"}) != PAGE  # only a whole line counts


def test_trim_falls_back_to_last_space_mid_word():
    assert pp.trim("a" * 79 + " " + "b" * 30) == "a" * 79 + "…"
    assert pp.trim("aaa bbb " + "c" * 100) == "aaa bbb…"
    assert pp.trim("a" * 80 + " tail") == "a" * 80 + "…"


def test_escaped_pipes_stay_inside_their_cells():
    obj = ("| Requirement | Plans | Status | Done |\n|---|---|---|---|\n"
           f"| Pay a\\|b | [Card]({PAY}) | st\\|atus | x\\|y |\n"
           "|Tight|[T](t.md)|none|⬜|\n")
    zones = PAGE.replace(OBJ, obj)
    page = pp.parse(zones)
    first, second = page.objectives
    assert first.requirement == "Pay a\\|b" and first.plans == [PAY] and first.done_cell == "x\\|y"
    assert second.requirement == "Tight" and second.plans == ["t.md"] and second.done_cell == "⬜"
    body = pp.with_done(page.zones["objective-marks"], {0: "NEW"})
    assert body == page.zones["objective-marks"].replace("| x\\|y |", "| NEW |")
    tight = pp.with_done(page.zones["objective-marks"], {1: "✅"})
    assert tight == page.zones["objective-marks"].replace("|none|⬜|", "|none| ✅ |")
    note_row = PLANS.replace("waits on key", "waits on a\\|b")
    assert pp.parse(PAGE.replace(PLANS, note_row)).notes == {PAY: "waits on a|b"}
