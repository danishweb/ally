"""Read-only tools: stock and what an item needs. Answers come from state, never guessed."""

from datetime import datetime, timedelta, timezone

from server.core.api import get_pack, run_tool
from server.core.engine import reload

FIXED = datetime(2026, 12, 5, 11, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))


def test_check_one_and_lowest_first():
    reload(get_pack()["id"], now=FIXED)
    one = run_tool("check_stock", {"ingredient": "paneer"}, "r-1")
    assert one["ok"] and one["say"].startswith("paneer 3 kg")
    run_tool("update_stock", {"ingredient": "paneer", "quantity": 0}, "r-2")
    low = run_tool("check_stock", {}, "r-3")
    assert low["ok"] and low["data"]["items"][0]["id"] == "paneer" and low["say"].startswith("paneer 0 kg")
    assert not low["changed"]


def test_unknown_stock_is_refused():
    reload(get_pack()["id"], now=FIXED)
    assert not run_tool("check_stock", {"ingredient": "saffron"}, "r-4")["ok"]


def test_dish_ingredients_with_levels():
    reload(get_pack()["id"], now=FIXED)
    r = run_tool("dish_ingredients", {"dish": "Paneer Tikka"}, "r-5")
    assert r["ok"] and r["say"] == "Paneer Tikka needs paneer (3 kg left), curd (4 kg left)."
    assert [n["id"] for n in r["data"]["needs"]] == ["paneer", "curd"]
    assert not run_tool("dish_ingredients", {"dish": "pizza"}, "r-6")["ok"]
