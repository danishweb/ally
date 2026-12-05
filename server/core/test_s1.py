"""Step 1: pack load, seed times, session setup, list, and status changes."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from google.genai import types

from server.core.api import get_session_setup, list_packs
from server.core.engine import PACKS, STATE, STORE, drop_pack, list_entities, reload, set_status, use_pack
from server.packs.load import PackError, load_dir, validate

FIXED = datetime(2026, 12, 5, 11, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))


def _pack() -> dict:
    return {
        "id": "demo",
        "title": "Demo",
        "entity_types": [
            {
                "name": "widget",
                "label": "Widget",
                "id_style": "number",
                "fields": {
                    "part": {"type": "ref", "label": "Part", "required": True, "ref_type": "part"},
                    "due_at": {"type": "datetime", "label": "Due", "required": True},
                },
                "statuses": ["open", "done"],
                "initial_status": "open",
                "transitions": {"open": ["done"], "done": []},
                "needs_stock": [],
                "sort": "due_at",
            },
            {
                "name": "part",
                "label": "Part",
                "id_style": "slug",
                "fields": {"name": {"type": "string", "label": "Name", "required": True}},
                "statuses": ["on", "off"],
                "initial_status": "on",
                "transitions": {"on": ["off"], "off": ["on"]},
                "needs_stock": ["on"],
                "sort": "name",
            },
        ],
        "resource_types": [{"name": "bin", "label": "Bin", "fields": {}}],
        "tools": [
            {
                "name": "finish",
                "description": "Mark a widget done.",
                "primitive": "set_status",
                "fixed": {"type": "widget", "status": "done"},
                "params": {"n": {"maps_to": "id", "type": "integer", "required": True, "description": "Id"}},
            }
        ],
        "live": {"persona": "A calm helper.", "domain_words": ["done"], "greeting": "Ready."},
        "board": {"lists": []},
        "summary": {"prompt": "Summarise.", "output": {"type": "object"}, "sections": []},
        "seed": {
            "resources": [
                {"type": "bin", "id": "sand", "name": "sand", "aliases": ["grit"], "unit": "kg", "quantity": 0}
            ],
            "entities": [
                {"type": "part", "id": "bolt", "name": "Bolt", "status": "off", "requires": ["sand"]},
                {
                    "type": "widget",
                    "id": 1,
                    "part": "bolt",
                    "status": "open",
                    "due_at": {"minutes_from_now": 5},
                    "flags": ["delayed"],
                },
                {"type": "widget", "id": 2, "part": "bolt", "status": "open", "due_at": {"minutes_from_now": 3}},
                {
                    "type": "widget",
                    "id": 3,
                    "part": "bolt",
                    "status": "open",
                    "due_at": {"minutes_from_now": 0},
                    "flags": ["blocked"],
                },
            ],
        },
    }


@pytest.fixture
def demo():
    use_pack(_pack(), now=FIXED)
    yield "demo"
    drop_pack("demo")


def test_session_setup_returns_every_tool_blocking():
    assert list_packs()
    pack = next(iter(PACKS.values()))
    setup = get_session_setup(pack["id"])
    assert len(setup["tools"]) == len(pack["tools"])
    assert {tool["name"] for tool in setup["tools"]} == {tool["name"] for tool in pack["tools"]}
    assert all(tool["behavior"] == "BLOCKING" for tool in setup["tools"])
    assert setup["greeting"] == pack["live"]["greeting"]
    assert setup["instruction"].startswith("You are Ally")
    assert setup["instruction"].index("Role:") > 0
    assert pack["live"]["persona"] in setup["instruction"]
    for word in pack["live"]["domain_words"]:
        assert word in setup["instruction"]
    for resource in pack["seed"]["resources"]:
        for alias in resource.get("aliases") or []:
            assert alias in setup["instruction"]
    for tool in setup["tools"]:
        types.FunctionDeclaration(**tool)


def test_known_ids_come_from_seed_not_a_fixed_enum():
    for pack in PACKS.values():
        _enum_ids(pack)


def _enum_ids(pack):
    setup = get_session_setup(pack["id"])
    by_name = {tool["name"]: tool for tool in setup["tools"]}
    for tool in pack["tools"]:
        for pname, spec in (tool.get("params") or {}).items():
            if "enum_from" not in spec:
                continue
            # Items can be added mid-session, so the schema has no frozen enum;
            # the ids are listed in the instruction instead.
            assert "enum" not in by_name[tool["name"]]["parameters"]["properties"][pname]
            kind, type_name = spec["enum_from"].split(".", 1)
            if kind == "resources":
                expected = [str(item["id"]) for item in pack["seed"]["resources"] if item["type"] == type_name]
            else:
                expected = [str(item["id"]) for item in pack["seed"]["entities"] if item["type"] == type_name]
            for ident in expected:
                assert ident in setup["instruction"]


def test_seed_minutes_become_datetimes():
    for pack in list(PACKS.values()):
        _seed_times(pack)


def _seed_times(pack):
    reload(pack["id"], now=FIXED)
    try:
        for raw in pack["seed"]["entities"]:
            for key, value in raw.items():
                if not isinstance(value, dict) or set(value) != {"minutes_from_now"}:
                    continue
                found = next(
                    entity
                    for entity in STATE[pack["id"]]["entities"]
                    if entity["type"] == raw["type"] and entity["id"] == str(raw["id"])
                )
                expected = (FIXED + timedelta(minutes=value["minutes_from_now"])).isoformat(timespec="seconds")
                assert found["fields"][key] == expected
    finally:
        reload(pack["id"])


def test_broken_pack_names_the_field(tmp_path: Path):
    (tmp_path / "demo.yaml").write_text("id: demo\ntitle: Demo\n", encoding="utf-8")
    with pytest.raises(PackError) as exc:
        load_dir(tmp_path)
    assert "entity_types" in str(exc.value)

    pack = _pack()
    pack["seed"]["entities"][1]["part"] = "missing"
    with pytest.raises(PackError) as exc:
        validate(pack, source="demo")
    assert "part" in str(exc.value)

    mismatch = tmp_path / "mismatch"
    mismatch.mkdir()
    (mismatch / "other.yaml").write_text(yaml.dump(_pack()), encoding="utf-8")
    with pytest.raises(PackError) as exc:
        load_dir(mismatch)
    assert "id" in str(exc.value)


def test_list_delayed_first_and_limits(demo: str):
    listed = list_entities(demo, "widget")
    assert listed["ok"]
    assert listed["data"]["total"] == 3
    assert [item["id"] for item in listed["data"]["items"]] == ["1", "2", "3"]
    assert list_entities(demo, "widget", limit=1)["data"]["items"][0]["id"] == "1"
    assert list_entities(demo, "missing")["code"] == "unknown_type"
    empty = list_entities(demo, "widget", {"status_in": ["done"]})
    assert empty["say"] == "Nothing pending."
    assert STORE.events.get(demo) is None


def test_set_status_rules_and_store(demo: str):
    same = set_status(demo, "widget", 2, "open")
    assert same["code"] == "no_change"
    assert STORE.events.get(demo) is None

    changed = set_status(demo, "widget", "1", "done")
    assert changed["ok"] and changed["code"] == "done"
    assert changed["changed"] == ["widget-1"]
    assert STORE.entities[demo]["widget-1"]["status"] == "done"
    assert STORE.events[demo][0]["primitive"] == "set_status"

    refused = set_status(demo, "widget", "1", "open")
    assert refused["code"] == "bad_transition"

    missing = set_status(demo, "widget", 9, "done")
    assert missing["code"] == "unknown_id"
    assert "1" not in missing["say"] or "2" in missing["say"]

    blocked = set_status(demo, "part", "Bolt", "on")
    assert blocked["code"] == "out_of_stock"
    assert "sand" in blocked["say"]
