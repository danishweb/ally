"""Step 5: drafts stay unsent until approval, and stock gaps are computed here."""

import os

import pytest

from server.core.api import approve_draft, get_drafts, get_pack, run_summary, run_tool
from server.core.engine import draft_message, reload, summary_facts

FIXED_PACK = None


def setup_function():
    global FIXED_PACK
    FIXED_PACK = get_pack()["id"]
    reload(FIXED_PACK)


def test_draft_is_replaced_and_approve_returns_a_link():
    first = draft_message(FIXED_PACK, "supplier", "reorder", "Buy paneer.")
    second = draft_message(FIXED_PACK, "supplier", "reorder", "Buy 3 kg paneer.")
    assert first["data"]["id"] == second["data"]["id"]
    assert len(get_drafts()["items"]) == 1
    approved = approve_draft(second["data"]["id"])
    item = approved["items"][0]
    assert item["state"] == "approved"
    assert item["share_url"].startswith("https://wa.me/?text=")
    assert "paneer" in item["share_url"]


def test_gaps_come_from_usual_minus_current():
    run_tool("update_stock", {"ingredient": "paneer", "quantity": 0}, "gap-1")
    run_tool("log_waste", {"ingredient": "urad_dal", "amount": 0.5}, "gap-2")
    gaps = {item["name"]: item["gap"] for item in summary_facts()["stock"] if item["gap"]}
    assert gaps == {"paneer": 3, "urad dal": 0.5}


@pytest.mark.skipif(not os.environ.get("GEMINI_API_KEY"), reason="GEMINI_API_KEY is not set")
def test_summary_buy_amounts_match_gaps():
    import asyncio

    run_tool("update_stock", {"ingredient": "paneer", "quantity": 0}, "sum-1")
    run_tool("log_waste", {"ingredient": "urad_dal", "amount": 0.5}, "sum-2")
    expected = {item["name"]: item["gap"] for item in summary_facts()["stock"] if item["gap"]}
    result = asyncio.run(run_summary())
    assert result["state"] == "done", result.get("message")
    bought = {}
    for section in result["sections"]:
        if section["title"] != "Buy tomorrow":
            continue
        for row in section["value"]:
            bought[str(row["ingredient"]).casefold()] = row["amount"]
    assert {name: bought[name.casefold()] for name in expected} == expected
    assert get_drafts()["items"][0]["state"] == "pending"
