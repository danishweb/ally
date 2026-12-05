"""Fake core: the same functions as server/core/api.py, returning the
messages in docs/samples. Selected with FAKE_CORE=1.

Pack ids and file names are discovered from the samples folder, so no
domain words live here.
"""

import copy
import json
import os
from pathlib import Path
from typing import Any, Callable

_ROOT = Path(__file__).resolve().parents[2]
SAMPLES_DIR = Path(os.environ.get("SAMPLES_DIR", _ROOT / "docs" / "samples"))


def _load(name: str) -> dict[str, Any]:
    with open(SAMPLES_DIR / name, encoding="utf-8") as f:
        return json.load(f)


def _packs() -> dict[str, dict[str, Any]]:
    packs = {}
    for path in sorted(SAMPLES_DIR.glob("*-pack.json")):
        msg = _load(path.name)
        packs[msg["id"]] = msg
    return packs


_PACKS = _packs()
# Active pack: the first one listed in `available`, else the first file found.
_first = next(iter(_PACKS.values()))
_active = (_first.get("available") or [{"id": _first["id"]}])[0]["id"]
if _active not in _PACKS:
    _active = _first["id"]

_callbacks: dict[str, list[Callable]] = {
    "notice": [],
    "board": [],
    "drafts": [],
    "activity": [],
}


# ---- Live session <-> core -------------------------------------------------


def get_session_setup(pack_id: str) -> dict[str, Any]:
    return {
        "instruction": "You are Ally, a hands-free helper. Keep replies short.",
        "tools": [
            {
                "name": "set_value",
                "description": "Set the value of a named item on the board. "
                "Call this whenever the user says an item changed or ran out.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "Item name"},
                        "value": {"type": "number", "description": "New value"},
                    },
                    "required": ["name", "value"],
                },
                "behavior": "BLOCKING",
            }
        ],
        "greeting": "Greet the user in one short line.",
    }


_rev_bump = 0


def run_tool(name: str, args: dict[str, Any], call_id: str) -> dict[str, Any]:
    # Pretend the board changed so the relay path can be seen end to end.
    global _rev_bump
    _rev_bump += 1
    board = get_board()
    board["rev"] += _rev_bump
    for callback in _callbacks["board"]:
        callback(board)
    return {
        "ok": True,
        "code": "ok",
        "say": f"Done: {name} {dict(args)}.",
        "data": dict(args),
        "changed": True,
    }


def state_recap() -> str:
    return "Fake core: nothing to recap."


def on_notice(callback: Callable[[str], None]) -> None:
    _callbacks["notice"].append(callback)


def set_voice_active(active: bool) -> None:
    pass


# ---- Relay <-> core --------------------------------------------------------


def list_packs() -> list[dict[str, Any]]:
    return copy.deepcopy(_PACKS[_active].get("available", []))


def switch_pack(pack_id: str) -> dict[str, Any]:
    global _active
    if pack_id in _PACKS:
        _active = pack_id
    return get_pack()


def get_pack() -> dict[str, Any]:
    return copy.deepcopy(_PACKS[_active])


def get_board() -> dict[str, Any]:
    return _load(f"{_active}-board.json")


def get_drafts() -> dict[str, Any]:
    return _load("drafts-pending.json")


def approve_draft(draft_id: str) -> dict[str, Any]:
    return _load("drafts-approved.json")


def dismiss_draft(draft_id: str) -> dict[str, Any]:
    msg = _load("drafts-pending.json")
    for item in msg["items"]:
        if item["id"] == draft_id:
            item["state"] = "dismissed"
    return msg


async def run_summary() -> dict[str, Any]:
    return _load("summary.json")


def reset_demo() -> dict[str, Any]:
    return get_board()


def on_board_changed(callback: Callable[[dict[str, Any]], None]) -> None:
    _callbacks["board"].append(callback)


def on_drafts_changed(callback: Callable[[dict[str, Any]], None]) -> None:
    _callbacks["drafts"].append(callback)


def on_activity(callback: Callable[[dict[str, Any]], None]) -> None:
    _callbacks["activity"].append(callback)
