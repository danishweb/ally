"""Step 2: a stock change applies dependencies, and the board follows."""

from datetime import datetime, timedelta, timezone

from server.core.api import get_board, get_pack, on_board_changed, run_tool
from server.core.engine import STATE, reload

FIXED = datetime(2026, 12, 5, 11, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))


def _rows(board, key):
    listing = next(item for item in board["lists"] if item["key"] == key)
    return {row["id"]: row for row in listing["rows"]}


def test_zero_stock_pauses_two_and_blocks_two_orders():
    pack_id = get_pack()["id"]
    reload(pack_id, now=FIXED)
    seen = []
    on_board_changed(seen.append)
    result = run_tool("update_stock", {"ingredient": "paneer", "quantity": 0}, "call-1")
    assert result["ok"]
    state = STATE[pack_id]
    paused = [e["id"] for e in state["entities"] if e["type"] == "dish" and e["status"] == "paused"]
    blocked = [e["id"] for e in state["entities"] if e["type"] == "order" and "blocked" in e["flags"]]
    assert paused == ["paneer_tikka", "paneer_butter_masala"]
    assert blocked == ["1", "3"]
    assert "Paneer Tikka" in result["say"] and "1 and 3" in result["say"]
    board = get_board()
    assert _rows(board, "stock")["paneer"]["cells"]["quantity"] == "0 kg"
    assert _rows(board, "menu")["paneer_tikka"]["status"] == "paused"
    assert seen and seen[-1]["rev"] == board["rev"]
    again = run_tool("update_stock", {"ingredient": "paneer", "quantity": 0}, "call-2")
    assert again["say"] == result["say"]
    assert run_tool("nope", {}, "call-3")["ok"] is False
