from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

from app.agent import (
    check_missing_before_search,
    execute_mcp_tool,
    extract_constraints,
    fetch_mcp_tools_for_llm,
    format_checking_line,
    is_explicit_affirmative,
)


def test_place_order_is_stripped_from_llm_tools():
    fake_tools = [
        {"name": "search_restaurants"},
        {"name": "get_menu"},
        {"name": "add_to_cart"},
        {"name": "view_cart"},
        {"name": "preview_order"},
        {"name": "place_order"},
        {"name": "track_order"},
        {"name": "cancel_order"},
    ]
    with patch("app.agent.call_mcp_rpc", new=AsyncMock(return_value={"tools": fake_tools})):
        visible = asyncio.run(fetch_mcp_tools_for_llm("tg_test"))
    names = {t["name"] for t in visible}
    assert "place_order" not in names
    assert "preview_order" in names
    assert len(names) == 7


def test_execute_mcp_tool_hard_blocks_place_order():
    res = asyncio.run(execute_mcp_tool("tg_test", "place_order", {"confirmation_id": "cfm_123"}))
    assert res["ok"] is False
    assert res["error"]["code"] == "MODEL_PLACE_ORDER_BLOCKED"


def test_missing_fields_asked_in_one_message_and_never_assumes_no_allergies():
    profile = {"diet": None, "allergens": None, "default_budget": None, "spice_pref": None}
    extracted = extract_constraints("something nice")
    missing, _ = check_missing_before_search("something nice", profile, extracted, {"items": []}, {})
    joined = " ".join(missing).lower()
    assert "diet" in joined
    assert "allergies" in joined
    assert "feel like eating" in joined
    assert "budget" in joined


def test_extracts_constraints_from_message():
    ext = extract_constraints("order something spicy under 300 in 30 minutes, no peanuts, I am vegetarian")
    assert ext["diet"] == "veg"
    assert ext["allergens"] == ["peanut"]
    assert ext["budget"] == 300
    assert ext["max_eta"] == 30
    assert ext["spice"] == "spicy"


def test_checking_banner_exact_format():
    line = format_checking_line("veg", ["peanut"], 300, 30, "spicy")
    assert line == "Checking for: veg | peanut | ₹300 | ≤30 min | spicy. Correct me if anything's wrong."

    line_none = format_checking_line("jain", [], 400, None, None)
    assert line_none == "Checking for: jain | none | ₹400 | any time | any spice. Correct me if anything's wrong."


def test_explicit_affirmative_only_accepts_clear_yes():
    for phrase in ("yes", "Yes!", "confirm", "confirm order", "go ahead", "place the order"):
        assert is_explicit_affirmative(phrase) is True
    for phrase in ("no", "maybe", "looks good but wait", "make it two", "remove that", "yes but change spice"):
        assert is_explicit_affirmative(phrase) is False


def test_make_it_two_with_empty_cart_asks_clarifying_question():
    profile = {"diet": "veg", "allergens": [], "default_budget": 400, "spice_pref": None}
    missing, _ = check_missing_before_search("make it two", profile, {}, {"items": []}, {})
    assert any("which dish" in m.lower() for m in missing)
