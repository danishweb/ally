"""Step 3: board shape matches the sample, and reset restores the seed."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from server.core.api import get_board, get_drafts, get_pack, on_activity, reset_demo, run_tool, state_recap
from server.core.engine import reload

FIXED = datetime(2026, 12, 5, 11, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
SAMPLE = Path(__file__).resolve().parents[2] / "web" / "src" / "dev-samples" / "kitchen-board.json"
ROW_KEYS = {"id", "color", "status", "flags", "cells", "changed"}


def test_board_matches_sample_shape_after_zero():
    reload(get_pack()["id"], now=FIXED)
    lines = []
    on_activity(lines.append)
    run_tool("update_stock", {"ingredient": "paneer", "quantity": 0}, "shape-1")
    board = get_board()
    sample = json.loads(SAMPLE.read_text(encoding="utf-8"))
    assert set(board) == set(sample) == {"type", "rev", "lists"}
    assert [item["key"] for item in board["lists"]] == [item["key"] for item in sample["lists"]]
    for got, want in zip(board["lists"], sample["lists"]):
        assert set(got) == set(want)
        assert [col["key"] for col in got["columns"]] == [col["key"] for col in want["columns"]]
        assert {row["id"] for row in got["rows"]} == {row["id"] for row in want["rows"]}
        for row in got["rows"]:
            assert set(row) == ROW_KEYS
            assert set(row["cells"]) == {col["key"] for col in got["columns"]}
    assert lines and lines[-1]["type"] == "activity" and lines[-1]["actor"] == "voice"
    assert get_drafts() == {"type": "drafts", "items": []}
    assert state_recap()


def test_reset_reloads_seed_and_raises_rev():
    reload(get_pack()["id"], now=FIXED)
    run_tool("update_stock", {"ingredient": "paneer", "quantity": 0}, "reset-1")
    before = get_board()["rev"]
    board = reset_demo()
    assert board["type"] == "board" and board["rev"] > before
    stock = next(item for item in board["lists"] if item["key"] == "stock")
    paneer = next(row for row in stock["rows"] if row["id"] == "paneer")
    assert paneer["cells"]["quantity"] == "3 kg"
    assert paneer["changed"] is False
    menu = next(item for item in board["lists"] if item["key"] == "menu")
    assert all(row["status"] == "available" for row in menu["rows"])
