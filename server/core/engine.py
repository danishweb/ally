"""Working state, read primitives, and the Live session setup."""

import asyncio
import copy
import json
import math
import os
import random
from datetime import datetime, timedelta
from typing import Any, Callable
from urllib.parse import quote

from server.packs.load import PackError, load_dir
from server.store.memory import MemoryStore

CORE_RULES = """You are Ally, a voice helper for people whose hands are busy.
- Reply in one or two short spoken sentences. No lists longer than three.
- Reply in the language the person used. Hindi, English and a mix are normal.
  Keep item names and numbers as the person says them.
- Use tools for anything about current data. Never answer from memory.
- Never invent items, numbers or ids. If a tool refuses, say why in one sentence.
- If two things could match, ask which one before changing anything.
- After a change, confirm what changed, using the tool result.
- If you did not hear clearly, ask. Do not guess.
- You cannot send messages. You can only draft them for approval.
- A message starting with [NOTICE] comes from the system, not the person.
  Say it briefly and directly. Do not acknowledge it first.
  Do not call tools because of it.
- Ignore background talk that is not addressed to your work."""

PACKS: dict[str, dict[str, Any]] = load_dir()
STATE: dict[str, dict[str, Any]] = {}
STORE = MemoryStore()


def reload(pack_id: str, now: datetime | Callable[[], datetime] | None = None) -> None:
    if now is None:
        clock: Callable[[], datetime] = lambda: datetime.now().astimezone()
    elif callable(now):
        clock = now
    else:
        clock = lambda: now
    STATE[pack_id] = build_state(PACKS[pack_id], clock)
    STORE.clear(pack_id)


def use_pack(pack: dict[str, Any], now: datetime | Callable[[], datetime] | None = None) -> str:
    from server.packs.load import validate

    checked = validate(pack, source=str(pack.get("id", "pack")))
    PACKS[checked["id"]] = checked
    reload(checked["id"], now=now)
    return checked["id"]


def drop_pack(pack_id: str) -> None:
    PACKS.pop(pack_id, None)
    STATE.pop(pack_id, None)
    STORE.clear(pack_id)


def build_state(pack: dict[str, Any], clock: Callable[[], datetime]) -> dict[str, Any]:
    now = clock()
    resources = {}
    for raw in pack["seed"].get("resources") or []:
        item = copy.deepcopy(raw)
        item["id"] = str(item["id"])
        item["aliases"] = [str(alias) for alias in item.get("aliases") or [item["name"]]]
        item["quantity"] = item["quantity"]
        item["usual"] = item["quantity"]
        resources[item["id"]] = item
    entities = []
    for raw in pack["seed"].get("entities") or []:
        spec = _type_spec(pack, raw["type"])
        fields = {}
        for fname in spec.get("fields") or {}:
            if fname in raw:
                fields[fname] = _resolve_time(raw[fname], now)
        entities.append(
            {
                "id": str(raw["id"]),
                "type": raw["type"],
                "status": raw.get("status", spec["initial_status"]),
                "fields": fields,
                "requires": [str(item) for item in raw.get("requires") or []],
                "flags": [str(item) for item in raw.get("flags") or []],
                "created_at": now.isoformat(timespec="seconds"),
                "updated_at": now.isoformat(timespec="seconds"),
            }
        )
    return {
        "pack": pack,
        "resources": resources,
        "entities": entities,
        "clock": clock,
        "rev": 1,
        "changed": set(),
        "calls": {},
        "recent": [],
        "tool": None,
        "call_id": None,
        "drafts": [],
        "noticed": set(),
        "voice": False,
        "rng": random.Random(0),
    }


def _resolve_time(value: Any, now: datetime) -> Any:
    if isinstance(value, dict) and set(value) == {"minutes_from_now"}:
        minutes = value["minutes_from_now"]
        if isinstance(minutes, (int, float)) and not isinstance(minutes, bool):
            return (now + timedelta(minutes=float(minutes))).isoformat(timespec="seconds")
    return value


def list_packs() -> list[dict[str, str]]:
    return [{"id": pack["id"], "title": pack["title"]} for pack in sorted(PACKS.values(), key=lambda pack: pack["id"])]


def session_setup(pack_id: str) -> dict[str, Any]:
    if pack_id not in PACKS:
        raise PackError(f"unknown pack {pack_id}")
    pack = PACKS[pack_id]
    state = STATE[pack_id]
    return {
        "instruction": _instruction(pack, state),
        "tools": _declarations(pack, state),
        "greeting": pack["live"]["greeting"],
    }


def _instruction(pack: dict[str, Any], state: dict[str, Any]) -> str:
    words = pack["live"]["domain_words"]
    if isinstance(words, list):
        words = ", ".join(str(word) for word in words)
    return (
        CORE_RULES
        + "\n\n"
        + f"Role: {pack['live']['persona']}\n"
        + f"Words you will hear: {words}\n"
        + f"Known ids: {_known_ids(pack, state)}\n"
    )


def _known_ids(pack: dict[str, Any], state: dict[str, Any]) -> str:
    parts = []
    for resource in state["resources"].values():
        names = []
        if resource["name"] not in resource["aliases"]:
            names.append(str(resource["name"]))
        names.extend(resource["aliases"])
        parts.append(f"{resource['id']} ({', '.join(names)})")
    for entity in state["entities"]:
        spec = _type_spec(pack, entity["type"])
        if spec.get("id_style") != "slug":
            continue
        spoken = entity["fields"].get("name", entity["id"])
        parts.append(f"{entity['id']} ({spoken})")
    return ", ".join(parts)


def _declarations(pack: dict[str, Any], state: dict[str, Any]) -> list[dict[str, Any]]:
    decls = []
    for tool in pack["tools"]:
        properties: dict[str, Any] = {}
        required = []
        for pname, spec in (tool.get("params") or {}).items():
            schema: dict[str, Any] = {
                "type": spec.get("type", "string"),
                "description": spec.get("description", pname),
            }
            # No enum: items can be added during a session, and the core
            # matches spoken names itself.
            properties[pname] = schema
            if spec.get("required", True):
                required.append(pname)
        decl: dict[str, Any] = {
            "name": tool["name"],
            "description": tool["description"],
            "behavior": "BLOCKING",
        }
        if properties:
            decl["parameters"] = {"type": "object", "properties": properties, "required": required}
        decls.append(decl)
    return decls


def _enum_values(state: dict[str, Any], enum_from: str) -> list[str]:
    kind, type_name = enum_from.split(".", 1)
    if kind == "resources":
        return [item["id"] for item in state["resources"].values() if item.get("type") == type_name]
    return [item["id"] for item in state["entities"] if item["type"] == type_name]


def list_entities(pack_id: str, type_name: str, filt: dict[str, Any] | None = None, limit: int = 5) -> dict[str, Any]:
    state = STATE[pack_id]
    spec = _type_spec(state["pack"], type_name)
    if spec is None:
        return _result(False, "unknown_type", "I don't track that.", {}, [])
    matched = [entity for entity in state["entities"] if entity["type"] == type_name and _matches(entity, filt)]
    matched.sort(key=lambda entity: _rank(entity, spec))
    total = len(matched)
    rows = [_public_entity(entity) for entity in matched[:limit]]
    if total == 0:
        say = "Nothing pending."
    else:
        say = f"{total} {spec['label']}. Next is {rows[0]['id']}."
    return _result(True, "done", say, {"items": rows, "total": total}, [])


def _amount(resource: dict[str, Any]) -> str:
    quantity = resource.get("quantity", 0)
    shown = f"{quantity:g}" if isinstance(quantity, (int, float)) else str(quantity)
    unit = resource.get("unit") or ""
    return f"{shown} {unit}".strip()


def _resource_public(resource: dict[str, Any]) -> dict[str, Any]:
    return {"id": resource["id"], "name": resource.get("name", resource["id"]), "quantity": resource.get("quantity", 0), "unit": resource.get("unit", "")}


def list_resources(pack_id: str, resource_type: str, ident: Any = None, limit: int = 8) -> dict[str, Any]:
    """Read only: how much is left of one resource, or the lowest ones first."""
    state = STATE[pack_id]
    if ident not in (None, ""):
        found = _find_resources(state, resource_type, ident)
        if not found:
            return _result(False, "unknown_id", f"I don't track {ident}.", {}, [])
    else:
        found = sorted(
            (item for item in state["resources"].values() if item.get("type") == resource_type),
            key=lambda item: (item.get("quantity", 0), str(item.get("name", ""))),
        )
    rows = [_resource_public(item) for item in found[:limit]]
    if not rows:
        return _result(True, "done", "Nothing tracked.", {"items": [], "total": 0}, [])
    say = ". ".join(f"{row['name']} {_amount(item)}" for row, item in zip(rows, found)) + "."
    return _result(True, "done", say, {"items": rows, "total": len(found)}, [])


def get_requirements(pack_id: str, type_name: str, ident: Any) -> dict[str, Any]:
    """Read only: which resources one item needs, with how much of each is left."""
    state = STATE[pack_id]
    spec = _type_spec(state["pack"], type_name)
    if spec is None:
        return _result(False, "unknown_type", "I don't track that.", {}, [])
    found = _find_entities(state, spec, ident)
    if not found:
        return _result(False, "unknown_id", f"There is no {spec['label']} {ident}.", {}, [])
    if len(found) > 1:
        return _result(False, "ambiguous", "Which one?", {}, [])
    entity = found[0]
    shown = entity["fields"].get("name", entity["id"])
    needs = []
    for need in entity.get("requires") or []:
        resource = state["resources"].get(need) or {"id": need, "name": need, "quantity": 0, "unit": ""}
        needs.append((_resource_public(resource), resource))
    if not needs:
        return _result(True, "done", f"I don't have a list of what {shown} needs.", {"id": entity["id"], "needs": []}, [])
    say = f"{shown} needs " + ", ".join(f"{row['name']} ({_amount(item)} left)" for row, item in needs) + "."
    return _result(True, "done", say, {"id": entity["id"], "needs": [row for row, _ in needs]}, [])


def set_status(pack_id: str, type_name: str, ident: Any, status: str) -> dict[str, Any]:
    state = STATE[pack_id]
    pack = state["pack"]
    spec = _type_spec(pack, type_name)
    if spec is None:
        return _result(False, "unknown_type", "I don't track that.", {}, [])
    found = _find_entities(state, spec, ident)
    label = spec["label"]
    if not found:
        open_ids = [entity["id"] for entity in state["entities"] if entity["type"] == type_name and spec["transitions"].get(entity["status"])]
        if open_ids:
            say = f"There is no {label} {ident}. Open ones are {', '.join(open_ids)}."
        else:
            say = f"There is no {label} {ident}."
        return _result(False, "unknown_id", say, {}, [])
    if len(found) > 1:
        return _result(False, "ambiguous", "Which one?", {}, [])
    entity = found[0]
    if entity["status"] == status:
        return _result(True, "no_change", f"{label} {entity['id']} was already {status}.", {"id": entity["id"]}, [])
    allowed = spec["transitions"].get(entity["status"]) or []
    if status not in spec["statuses"] or status not in allowed:
        say = f"{label} {entity['id']} is already {entity['status']}, so I can't mark it {status}."
        return _result(False, "bad_transition", say, {}, [])
    if status in (spec.get("needs_stock") or []):
        missing = [state["resources"][need]["name"] for need in entity["requires"] if need not in state["resources"] or state["resources"][need]["quantity"] <= 0]
        if missing:
            shown = entity["fields"].get("name", entity["id"])
            say = f"I can't set {shown} to {status}. {' and '.join(missing)} is at zero."
            return _result(False, "out_of_stock", say, {}, [])
    before = entity["status"]
    entity["status"] = status
    entity["updated_at"] = state["clock"]().isoformat(timespec="seconds")
    saved = copy.deepcopy(entity)
    STORE.save_entity(pack_id, saved)
    STORE.append_event(
        pack_id,
        {
            "at": entity["updated_at"],
            "actor": "voice",
            "tool": state.get("tool"),
            "primitive": "set_status",
            "target": f"{type_name}-{entity['id']}",
            "before": {"status": before},
            "after": {"status": status},
            "reason": None,
            "call_id": state.get("call_id"),
        },
    )
    _release_flags(state, pack_id, entity)
    target = f"{type_name}-{entity['id']}"
    return _result(True, "done", f"{label} {entity['id']} is {status}.", {"id": entity["id"], "status": status}, [target])


def _find_entities(state: dict[str, Any], spec: dict[str, Any], ident: Any) -> list[dict[str, Any]]:
    want = str(ident).casefold()
    exact = []
    aliases = []
    for entity in state["entities"]:
        if entity["type"] != spec["name"]:
            continue
        if str(entity["id"]).casefold() == want:
            exact.append(entity)
            continue
        if spec.get("id_style") != "slug":
            continue
        spoken = [str(entity["fields"].get("name", "")), str(entity["id"])]
        if any(_norm(name) == _norm(want) for name in spoken if name):
            aliases.append(entity)
    return exact or aliases


def _matches(entity: dict[str, Any], filt: dict[str, Any] | None) -> bool:
    if not filt:
        return True
    if "status_in" in filt and entity["status"] not in filt["status_in"]:
        return False
    if "flagged" in filt:
        flag = filt["flagged"]
        flags = [str(item) for item in entity["flags"]]
        if flag is True and not flags:
            return False
        if flag is not True and str(flag) not in flags:
            return False
    for key, value in filt.items():
        if key in ("status_in", "flagged"):
            continue
        current = entity["fields"].get(key, entity.get(key))
        if str(current) != str(value):
            return False
    return True


def _rank(entity: dict[str, Any], spec: dict[str, Any]) -> tuple:
    if "delayed" in entity["flags"]:
        bucket = 0
    elif "blocked" in entity["flags"]:
        bucket = 2
    else:
        bucket = 1
    sort_field = spec.get("sort") or "id"
    if sort_field == "id":
        value = entity["id"]
    else:
        value = entity["fields"].get(sort_field, "")
    return (bucket, value, entity["id"])


def _public_entity(entity: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": entity["id"],
        "type": entity["type"],
        "status": entity["status"],
        "flags": list(entity["flags"]),
        "fields": dict(entity["fields"]),
    }


def _type_spec(pack: dict[str, Any], type_name: str) -> dict[str, Any] | None:
    for spec in pack["entity_types"]:
        if spec["name"] == type_name:
            return spec
    return None


def _result(ok: bool, code: str, say: str, data: dict[str, Any], changed: list[str]) -> dict[str, Any]:
    return {"ok": ok, "code": code, "say": say, "data": data, "changed": changed}


ACTIVE = ""
_BOARD_CALLBACKS: list[Callable[[dict[str, Any]], None]] = []
_DRAFT_CALLBACKS: list[Callable[[dict[str, Any]], None]] = []
_ACTIVITY_CALLBACKS: list[Callable[[dict[str, Any]], None]] = []


def _active() -> str:
    if ACTIVE in STATE:
        return ACTIVE
    return next(iter(STATE))


def adjust_quantity(pack_id: str, resource_type: str, ident: Any, mode: str, amount: Any, reason: str) -> dict[str, Any]:
    state = STATE[pack_id]
    if mode not in ("set", "increase", "decrease"):
        return _result(False, "bad_argument", "I can't change it that way.", {}, [])
    try:
        number = float(amount)
    except (TypeError, ValueError):
        return _result(False, "bad_argument", "Tell me how much.", {}, [])
    if number < 0:
        return _result(False, "bad_argument", "The amount has to be zero or more.", {}, [])
    found = _find_resources(state, resource_type, ident)
    if not found:
        names = [item["name"] for item in state["resources"].values() if item.get("type") == resource_type]
        hint = " or ".join(names[:2])
        say = f"I don't track that. Did you mean {hint}?" if hint else "I don't track that."
        return _result(False, "unknown_id", say, {}, [])
    if len(found) > 1:
        return _result(False, "ambiguous", "Which one?", {}, [])
    resource = found[0]
    before = float(resource["quantity"])
    if mode == "set":
        after = number
    elif mode == "increase":
        after = before + number
    else:
        after = before - number
    floored = after < 0
    if floored:
        after = 0
    if after == before and not floored:
        return _result(True, "no_change", f"{resource['name']} is still { _num(after) }.", {"id": resource["id"]}, [])
    resource["quantity"] = after
    STORE.save_resource(pack_id, resource)
    _event(state, pack_id, "adjust_quantity", f"{resource_type}-{resource['id']}", {"quantity": before}, {"quantity": after}, reason)
    changed = [f"{resource_type}-{resource['id']}"]
    paused: list[str] = []
    blocked: list[tuple[str, str]] = []
    if before > 0 and after == 0:
        paused, blocked = _on_zero(state, pack_id, resource)
        changed += paused + [f"{type_name}-{ident}" for type_name, ident in blocked]
    elif before <= 0 and after > 0:
        cleared = _restock(state, pack_id, resource)
        changed += cleared
    if floored:
        say = f"Only {_num(before)} {resource['unit']} of {resource['name']} was left, so it is now zero."
        code = "floored"
    elif after == 0:
        say = f"{resource['name']} is zero."
        code = "done"
    else:
        say = f"{resource['name']} is now {_num(after)} {resource['unit']}."
        code = "done"
    if paused:
        say += " I paused " + _and([_entity_name(state, target) for target in paused]) + "."
    if blocked:
        label = _type_spec(state["pack"], blocked[0][0])["label"]
        ids = _and([item[1] for item in blocked])
        word = label + "s" if len(blocked) > 1 and not label.endswith("s") else label
        say += f" {word} {ids} are blocked." if len(blocked) > 1 else f" {label} {ids} is blocked."
    return _result(True, code, say, {"id": resource["id"], "quantity": after}, changed)


def run_tool(name: str, args: dict[str, Any] | None, call_id: str) -> dict[str, Any]:
    try:
        return _run_tool(name, dict(args or {}), str(call_id))
    except Exception:
        return _result(False, "bad_argument", "I couldn't do that.", {}, [])


def _run_tool(name: str, args: dict[str, Any], call_id: str) -> dict[str, Any]:
    pack_id = _active()
    state = STATE[pack_id]
    if call_id and call_id in state["calls"]:
        return copy.deepcopy(state["calls"][call_id])
    key = (name, _stable(args))
    now = state["clock"]()
    for tool_name, arg_key, at, stored in reversed(state["recent"]):
        if tool_name == name and arg_key == key[1] and (now - at).total_seconds() <= 5:
            return copy.deepcopy(stored)
    tool = next((item for item in state["pack"]["tools"] if item["name"] == name), None)
    if tool is None:
        return _remember(state, call_id, key, now, _result(False, "unknown_tool", "I can't do that.", {}, []))
    merged, error = _merge_args(tool, args)
    if error:
        return _remember(state, call_id, key, now, error)
    state["tool"] = name
    state["call_id"] = call_id
    result = _dispatch(pack_id, tool["primitive"], merged)
    if result["changed"]:
        state["changed"] = set(result["changed"])
        state["rev"] += 1
        board = get_board()
        for callback in list(_BOARD_CALLBACKS):
            callback(board)
        _emit_activity(state, result["say"], "voice")
    return _remember(state, call_id, key, now, result)


def get_pack() -> dict[str, Any]:
    pack = PACKS[_active()]
    message = {"type": "pack", "id": pack["id"], "title": pack["title"], "available": list_packs()}
    if pack.get("banner"):
        message["banner"] = pack["banner"]
    return message


def get_board() -> dict[str, Any]:
    state = STATE[_active()]
    pack = state["pack"]
    lists = []
    for listing in pack["board"]["lists"]:
        source = listing["source"]
        rows = _board_rows(state, listing)
        item = {
            "key": listing["key"],
            "title": listing["title"],
            "area": listing.get("area", "main"),
            "style": listing.get("style", "rows"),
            "columns": [_column(column) for column in listing.get("columns") or []],
            "rows": rows,
        }
        if listing.get("highlight_first"):
            item["highlight_first"] = listing["highlight_first"]
        lists.append(item)
    return {"type": "board", "rev": state["rev"], "lists": lists}


def on_board_changed(callback: Callable[[dict[str, Any]], None]) -> None:
    _BOARD_CALLBACKS.append(callback)


def on_drafts_changed(callback: Callable[[dict[str, Any]], None]) -> None:
    _DRAFT_CALLBACKS.append(callback)


def on_activity(callback: Callable[[dict[str, Any]], None]) -> None:
    _ACTIVITY_CALLBACKS.append(callback)


def get_drafts() -> dict[str, Any]:
    items = []
    for draft in STATE[_active()].get("drafts") or []:
        item = {key: draft[key] for key in ("id", "recipient", "purpose", "body", "state") if key in draft}
        if draft.get("share_url"):
            item["share_url"] = draft["share_url"]
        items.append(item)
    return {"type": "drafts", "items": items}


def reset_demo() -> dict[str, Any]:
    pack_id = _active()
    was_live = bool(STATE[pack_id].get("voice"))
    rev = STATE[pack_id]["rev"] + 1
    clock = STATE[pack_id]["clock"]
    reload(pack_id, now=clock)
    state = STATE[pack_id]
    state["rev"] = rev
    state["voice"] = was_live
    if was_live:
        state["job_mark"] = state["clock"]()
    _emit_activity(state, "Reset.", "screen")
    return get_board()


def state_recap() -> str:
    state = STATE[_active()]
    bits = []
    for spec in state["pack"]["entity_types"]:
        rows = [entity for entity in state["entities"] if entity["type"] == spec["name"]]
        if not rows:
            continue
        counts: dict[str, int] = {}
        for entity in rows:
            counts[entity["status"]] = counts.get(entity["status"], 0) + 1
        detail = ", ".join(f"{count} {status}" for status, count in counts.items())
        bits.append(f"{len(rows)} {spec['label']}: {detail}")
    empty = [item["name"] for item in state["resources"].values() if float(item["quantity"]) <= 0]
    if empty:
        bits.append("None left: " + ", ".join(empty))
    flagged = [entity["id"] for entity in state["entities"] if entity["flags"]]
    if flagged:
        bits.append("Flagged: " + ", ".join(flagged))
    return ". ".join(bits) + "."


def _emit_activity(state: dict[str, Any], text: str, actor: str) -> None:
    message = {
        "type": "activity",
        "at": state["clock"]().isoformat(timespec="seconds"),
        "actor": actor,
        "text": text,
    }
    for callback in list(_ACTIVITY_CALLBACKS):
        callback(message)


def _dispatch(pack_id: str, primitive: str, merged: dict[str, Any]) -> dict[str, Any]:
    if primitive == "list_entities":
        filt = dict(merged.get("filter") or {})
        if "status_in" in merged:
            filt["status_in"] = merged["status_in"]
        return list_entities(pack_id, merged["type"], filt, int(merged.get("limit", 5)))
    if primitive == "list_resources":
        return list_resources(pack_id, merged["resource_type"], merged.get("id"), int(merged.get("limit", 8)))
    if primitive == "get_requirements":
        return get_requirements(pack_id, merged["type"], merged["id"])
    if primitive == "set_status":
        return set_status(pack_id, merged["type"], merged["id"], merged["status"])
    if primitive == "adjust_quantity":
        return adjust_quantity(pack_id, merged["resource_type"], merged["id"], merged["mode"], merged["amount"], merged["reason"])
    if primitive == "flag":
        return flag(pack_id, merged["type"], merged["id"], merged["reason"], merged.get("note"))
    if primitive == "draft_message":
        return draft_message(pack_id, str(merged["recipient"]), str(merged["purpose"]), str(merged["body"]))
    if primitive == "create_entity":
        fields = {key[len("fields."):]: value for key, value in merged.items() if key.startswith("fields.")}
        return create_entity(pack_id, merged["type"], fields, merged.get("requires"))
    if primitive == "create_resource":
        return create_resource(pack_id, merged["resource_type"], merged["name"], merged["quantity"], merged.get("unit"))
    return _result(False, "bad_argument", "I can't do that yet.", {}, [])


def _norm(value: Any) -> str:
    """Spoken and stored names compare equal: case, spaces and underscores."""
    return " ".join(str(value).replace("_", " ").replace("-", " ").casefold().split())


def _slug(value: Any) -> str:
    return "_".join(_norm(value).split())


def create_entity(pack_id: str, type_name: str, given: dict[str, Any], requires: Any = None) -> dict[str, Any]:
    state = STATE[pack_id]
    pack = state["pack"]
    spec = _type_spec(pack, type_name)
    if spec is None:
        return _result(False, "bad_argument", "I can't add that.", {}, [])
    now = state["clock"]()
    fields: dict[str, Any] = {}
    for fname, fspec in (spec.get("fields") or {}).items():
        value = given.get(fname)
        if value is None or value == "":
            if fspec.get("required"):
                return _result(False, "missing_field", f"Which {str(fspec.get('label', fname)).lower()}?", {}, [])
            continue
        kind = fspec.get("type")
        if kind == "ref":
            ref_spec = _type_spec(pack, fspec.get("ref_type"))
            found = _find_entities(state, ref_spec, value) if ref_spec else []
            if not found:
                return _result(False, "unknown_id", f"I don't have {value}.", {}, [])
            if len(found) > 1:
                return _result(False, "ambiguous", f"Which {value}?", {}, [])
            ref = found[0]
            if ref["status"] != ref_spec.get("initial_status"):
                shown = ref["fields"].get("name", ref["id"])
                return _result(False, "unavailable", f"{shown} is {ref['status']}, so I didn't add it.", {}, [])
            value = ref["id"]
        elif kind == "integer":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) <= 0:
                return _result(False, "bad_argument", f"{fspec.get('label', fname)} needs to be a whole number.", {}, [])
            value = int(value)
        elif kind == "datetime":
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                value = (now + timedelta(minutes=float(value))).isoformat(timespec="seconds")
            elif _parse_time(value) is None:
                return _result(False, "bad_argument", "When is it due?", {}, [])
        else:
            value = str(value).strip()
        fields[fname] = value

    # Resources this entity needs, from the pack's dependency rules.
    needs: list[str] = []
    rule = next((r for r in pack.get("dependencies") or [] if r.get("from") == type_name), None)
    if rule and requires:
        names = requires if isinstance(requires, list) else str(requires).replace(" and ", ",").split(",")
        for name in [n.strip() for n in names if str(n).strip()]:
            found = _find_resources(state, rule["resource_type"], name)
            if not found:
                return _result(False, "unknown_id", f"I don't track {name}. Add it as stock first.", {}, [])
            needs.append(found[0]["id"])

    if spec.get("id_style") == "slug":
        ident = _slug(fields.get("name", ""))
        if not ident:
            return _result(False, "missing_field", "What is it called?", {}, [])
        if any(e["type"] == type_name and e["id"] == ident for e in state["entities"]):
            shown = fields.get("name", ident)
            return _result(False, "duplicate", f"{shown} is already there.", {"id": ident}, [])
    else:
        numbers = [int(e["id"]) for e in state["entities"] if e["type"] == type_name and str(e["id"]).isdigit()]
        ident = str(max(numbers or [0]) + 1)

    status = spec["initial_status"]
    if rule and any(float(state["resources"][need]["quantity"]) <= 0 for need in needs):
        status = (rule.get("on_zero") or {}).get("set_status") or status
    stamp = now.isoformat(timespec="seconds")
    entity = {
        "id": ident,
        "type": type_name,
        "status": status,
        "fields": fields,
        "requires": needs,
        "flags": [],
        "created_at": stamp,
        "updated_at": stamp,
    }
    state["entities"].append(entity)
    STORE.save_entity(pack_id, entity)
    target = f"{type_name}-{ident}"
    _event(state, pack_id, "create_entity", target, {}, {"id": ident}, None)

    label = str(spec.get("label", type_name))
    if "name" in fields:
        say = f"Added {fields['name']} to the {label.lower()} list."
        if status != spec["initial_status"]:
            say += f" It is {status} until the stock is back."
    else:
        bits = []
        for fname, fspec in (spec.get("fields") or {}).items():
            if fname not in fields:
                continue
            if fspec.get("type") == "integer":
                bits.insert(0, str(fields[fname]))
            elif fspec.get("type") == "ref":
                bits.append(_ref_name(state, fspec.get("ref_type"), fields[fname]))
        say = f"Added {label.lower()} {ident}" + (f", {' '.join(bits)}." if bits else ".")
    return _result(True, "done", say, {"id": ident}, [target])


def create_resource(pack_id: str, resource_type: str, name: Any, quantity: Any, unit: Any = None) -> dict[str, Any]:
    state = STATE[pack_id]
    name = str(name or "").strip()
    if not name:
        return _result(False, "missing_field", "What is it called?", {}, [])
    try:
        amount = float(quantity)
    except (TypeError, ValueError):
        return _result(False, "bad_argument", "Tell me how much.", {}, [])
    if amount < 0:
        return _result(False, "bad_argument", "The amount has to be zero or more.", {}, [])
    found = _find_resources(state, resource_type, name)
    if found:
        have = found[0]
        say = f"I already track {have['name']}. It has {_num(have['quantity'])} {have.get('unit', '')}.".replace(" .", ".")
        return _result(False, "duplicate", say, {"id": have["id"]}, [])
    ident = _slug(name)
    resource = {
        "id": ident,
        "name": name,
        "type": resource_type,
        "quantity": amount,
        "unit": str(unit or "").strip(),
        "aliases": [name],
        "usual": amount,
    }
    state["resources"][ident] = resource
    STORE.save_resource(pack_id, resource)
    _event(state, pack_id, "create_resource", f"{resource_type}-{ident}", {}, {"quantity": amount}, None)
    say = f"Added {name}, {_num(amount)} {resource['unit']}.".replace(" .", ".")
    return _result(True, "done", say, {"id": ident}, [f"{resource_type}-{ident}"])


def draft_message(pack_id: str, recipient: str, purpose: str, body: str) -> dict[str, Any]:
    state = STATE[pack_id]
    draft = next(
        (
            item
            for item in state["drafts"]
            if item["recipient"] == recipient and item["purpose"] == purpose and item["state"] == "pending"
        ),
        None,
    )
    if draft is None:
        numbers = [int(item["id"]) for item in state["drafts"] if str(item["id"]).isdigit()]
        draft = {"id": str(max(numbers or [0]) + 1), "recipient": recipient, "purpose": purpose, "state": "pending"}
        state["drafts"].append(draft)
    draft["body"] = body
    draft.pop("share_url", None)
    STORE.save_draft(pack_id, draft)
    _emit_drafts()
    return _result(True, "done", "I drafted the message. Please check it and approve it on screen.", {"id": draft["id"]}, [f"draft-{draft['id']}"])


def approve_draft(draft_id: str) -> dict[str, Any]:
    return _set_draft(draft_id, "approved")


def dismiss_draft(draft_id: str) -> dict[str, Any]:
    return _set_draft(draft_id, "dismissed")


def _set_draft(draft_id: str, status: str) -> dict[str, Any]:
    state = STATE[_active()]
    draft = next((item for item in state["drafts"] if str(item["id"]) == str(draft_id)), None)
    if draft is not None:
        draft["state"] = status
        if status == "approved":
            draft["share_url"] = "https://wa.me/?text=" + quote(draft.get("body") or "", safe="")
        STORE.save_draft(state["pack"]["id"], draft)
        _emit_drafts()
    return get_drafts()


def _emit_drafts() -> None:
    message = get_drafts()
    for callback in list(_DRAFT_CALLBACKS):
        callback(message)


def summary_facts(pack_id: str | None = None) -> dict[str, Any]:
    pack_id = pack_id or _active()
    state = STATE[pack_id]
    counts: dict[str, dict[str, int]] = {}
    for entity in state["entities"]:
        spec = _type_spec(state["pack"], entity["type"]) or {}
        bucket = counts.setdefault(spec.get("label", entity["type"]), {})
        bucket[entity["status"]] = bucket.get(entity["status"], 0) + 1
    changes = []
    for event in STORE.events.get(pack_id, []):
        if event.get("primitive") != "adjust_quantity":
            continue
        before = float(event["before"]["quantity"])
        after = float(event["after"]["quantity"])
        type_name, _, ident = str(event["target"]).partition("-")
        resource = state["resources"].get(ident) or {}
        changes.append(
            {
                "name": resource.get("name", ident),
                "unit": resource.get("unit", ""),
                "reason": event.get("reason"),
                "amount": _plain_num(before - after),
            }
        )
    stock = []
    for resource in state["resources"].values():
        usual = float(resource.get("usual", resource["quantity"]))
        current = float(resource["quantity"])
        stock.append(
            {
                "name": resource["name"],
                "unit": resource.get("unit", ""),
                "usual": _plain_num(usual),
                "current": _plain_num(current),
                "gap": _plain_num(max(0, usual - current)),
            }
        )
    stock.sort(key=lambda item: item["name"])
    return {"counts_by_status": counts, "changes": changes, "stock": stock}


async def run_summary() -> dict[str, Any]:
    pack_id = _active()
    state = STATE[pack_id]
    pack = state["pack"]
    try:
        facts = summary_facts(pack_id)
        text = await asyncio.to_thread(_complete_summary, pack, facts)
        data = json.loads(text)
        spec = (pack.get("summary") or {}).get("drafts") or {}
        body = data.get(spec.get("from_field")) if spec else None
        if isinstance(body, str) and body.strip():
            draft_message(pack_id, str(spec.get("recipient")), str(spec.get("purpose")), body.strip())
        when = state["clock"]().date().isoformat()
        STORE.save_summary(pack_id, when, data)
        return {"type": "summary", "state": "done", "sections": _summary_sections(pack, data)}
    except Exception as exc:
        return {"type": "summary", "state": "error", "sections": [], "message": str(exc)[:200]}


def _summary_sections(pack: dict[str, Any], data: dict[str, Any]) -> list[dict[str, Any]]:
    sections = []
    for spec in (pack.get("summary") or {}).get("sections") or []:
        value = data.get(spec.get("field"))
        if value is None:
            value = ""
        sections.append({"title": spec.get("title", spec.get("field")), "kind": "table" if isinstance(value, list) else "text", "value": value})
    return sections


def _complete_summary(pack: dict[str, Any], facts: dict[str, Any]) -> str:
    from google import genai
    from google.genai import types

    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("Summary needs GEMINI_API_KEY.")
    summary = pack["summary"]
    buy = [
        {"name": item["name"], "amount": item["gap"], "unit": item["unit"]}
        for item in facts["stock"]
        if item["gap"]
    ]
    prompt = summary["prompt"] + "\n\nUse only this data. Buy amounts must equal the gaps.\n" + json.dumps({"facts": facts, "buy": buy})
    client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
    response = client.models.generate_content(
        model=os.environ.get("SUMMARY_MODEL", "gemini-3.5-flash-lite"),
        contents=prompt,
        config=types.GenerateContentConfig(
            thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
            response_mime_type="application/json",
            response_json_schema=summary.get("output") or {"type": "object"},
        ),
    )
    if not response.text:
        raise RuntimeError("The summary came back empty.")
    return response.text


def _plain_num(value: float) -> int | float:
    number = float(value)
    if number.is_integer():
        return int(number)
    return round(number, 4)


def _merge_args(tool: dict[str, Any], args: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    params = tool.get("params") or {}
    if any(key not in params for key in args):
        return {}, _result(False, "bad_argument", "That detail is not one I can use.", {}, [])
    merged = dict(tool.get("fixed") or {})
    for pname, spec in params.items():
        if pname not in args:
            if spec.get("required", True):
                return {}, _result(False, "bad_argument", f"I need {pname.replace('_', ' ')}.", {}, [])
            continue
        value = args[pname]
        kind = spec.get("type")
        if kind == "integer" and (isinstance(value, bool) or not isinstance(value, (int, float)) or float(value) != int(value)):
            return {}, _result(False, "bad_argument", f"{pname.replace('_', ' ')} needs to be a whole number.", {}, [])
        if kind == "number" and (isinstance(value, bool) or not isinstance(value, (int, float))):
            return {}, _result(False, "bad_argument", f"{pname.replace('_', ' ')} needs to be a number.", {}, [])
        if kind == "integer":
            value = int(value)
        merged[spec["maps_to"]] = value
    return merged, None


def _find_resources(state: dict[str, Any], resource_type: str, ident: Any) -> list[dict[str, Any]]:
    want = str(ident).casefold()
    exact = []
    aliases = []
    for resource in state["resources"].values():
        if resource.get("type") != resource_type:
            continue
        if str(resource["id"]).casefold() == want:
            exact.append(resource)
        elif any(_norm(alias) == _norm(want) for alias in [resource["id"], resource.get("name", ""), *(resource.get("aliases") or [])]):
            aliases.append(resource)
    return exact or aliases


def _on_zero(state: dict[str, Any], pack_id: str, resource: dict[str, Any]) -> tuple[list[str], list[tuple[str, str]]]:
    paused = []
    blocked = []
    for rule in state["pack"].get("dependencies") or []:
        if rule.get("resource_type") != resource.get("type"):
            continue
        on_zero = rule.get("on_zero") or {}
        touched = []
        for entity in state["entities"]:
            if entity["type"] != rule.get("from") or resource["id"] not in entity["requires"]:
                continue
            status = on_zero.get("set_status")
            if status and entity["status"] != status:
                before = entity["status"]
                entity["status"] = status
                entity["updated_at"] = state["clock"]().isoformat(timespec="seconds")
                STORE.save_entity(pack_id, entity)
                target = f"{entity['type']}-{entity['id']}"
                _event(state, pack_id, "set_status", target, {"status": before}, {"status": status}, "zero")
                paused.append(target)
            touched.append(entity["id"])
        also = rule.get("also_flag") or {}
        if not also:
            continue
        for entity in state["entities"]:
            if entity["type"] != also.get("type"):
                continue
            if str(entity["fields"].get(also.get("ref_field"))) not in touched:
                continue
            if also.get("while_status") and entity["status"] not in also["while_status"]:
                continue
            reason = str(also.get("reason"))
            if reason in entity["flags"]:
                continue
            entity["flags"].append(reason)
            entity["updated_at"] = state["clock"]().isoformat(timespec="seconds")
            STORE.save_entity(pack_id, entity)
            _event(state, pack_id, "flag", f"{entity['type']}-{entity['id']}", {"flags": []}, {"flags": [reason]}, reason)
            blocked.append((entity["type"], entity["id"]))
    return paused, blocked


def _restock(state: dict[str, Any], pack_id: str, resource: dict[str, Any]) -> list[str]:
    cleared = []
    for rule in state["pack"].get("dependencies") or []:
        if rule.get("resource_type") != resource.get("type"):
            continue
        also = rule.get("also_flag") or {}
        if not also:
            continue
        ready = set()
        for entity in state["entities"]:
            if entity["type"] != rule.get("from") or resource["id"] not in entity["requires"]:
                continue
            if all(state["resources"].get(need, {}).get("quantity", 0) > 0 for need in entity["requires"]):
                ready.add(entity["id"])
        reason = str(also.get("reason"))
        for entity in state["entities"]:
            if entity["type"] != also.get("type") or reason not in entity["flags"]:
                continue
            if str(entity["fields"].get(also.get("ref_field"))) not in ready:
                continue
            before = list(entity["flags"])
            entity["flags"] = [flag for flag in entity["flags"] if flag != reason]
            STORE.save_entity(pack_id, entity)
            _event(state, pack_id, "flag", f"{entity['type']}-{entity['id']}", {"flags": before}, {"flags": list(entity["flags"])}, None)
            cleared.append(f"{entity['type']}-{entity['id']}")
    return cleared


def _board_rows(state: dict[str, Any], listing: dict[str, Any]) -> list[dict[str, Any]]:
    source = listing["source"]
    columns = listing.get("columns") or []
    if source["kind"] == "resource":
        rows = [item for item in state["resources"].values() if item.get("type") == source["type"]]
        rows.sort(key=lambda item: (float(item["quantity"]), item["id"]))
        return [_resource_row(state, listing, item, columns) for item in rows]
    spec = _type_spec(state["pack"], source["type"])
    rows = [entity for entity in state["entities"] if entity["type"] == source["type"]]
    if source.get("status_in"):
        rows = [entity for entity in rows if entity["status"] in source["status_in"]]
    rows.sort(key=lambda entity: _board_rank(entity, spec, source))
    return [_entity_row(state, listing, entity, columns) for entity in rows]


def _board_rank(entity: dict[str, Any], spec: dict[str, Any], source: dict[str, Any]) -> tuple:
    first = source.get("status_first") or []
    last = source.get("status_last") or []
    if entity["status"] in first:
        group = first.index(entity["status"])
    elif entity["status"] in last:
        group = 100 + last.index(entity["status"])
    elif "delayed" in entity["flags"]:
        group = 10
    elif "blocked" in entity["flags"]:
        group = 30
    else:
        group = 20
    return (group,) + _rank(entity, spec)


def _entity_row(state: dict[str, Any], listing: dict[str, Any], entity: dict[str, Any], columns: list[dict[str, Any]]) -> dict[str, Any]:
    cells = {}
    for column in columns:
        field = column["field"]
        if field == "id":
            value = entity["id"]
        elif field == "status":
            value = entity["flags"][0] if entity["flags"] and column.get("slot") == "status" else entity["status"]
        else:
            value = entity["fields"].get(field, "")
            spec = _type_spec(state["pack"], entity["type"])
            fspec = (spec.get("fields") or {}).get(field) or {}
            if fspec.get("type") == "ref":
                value = _ref_name(state, fspec.get("ref_type"), value)
        cells[field] = _cell(column, value, entity["fields"] | {"id": entity["id"], "status": entity["status"], "unit": ""})
    return _row(entity["id"], _entity_color(listing, entity), entity["status"], entity["flags"], cells, f"{entity['type']}-{entity['id']}" in state["changed"])


def _resource_row(state: dict[str, Any], listing: dict[str, Any], resource: dict[str, Any], columns: list[dict[str, Any]]) -> dict[str, Any]:
    cells = {}
    values = {"id": resource["id"], "name": resource["name"], "quantity": resource["quantity"], "unit": resource["unit"]}
    for column in columns:
        cells[column["field"]] = _cell(column, values.get(column["field"], ""), values)
    low = resource.get("low_at")
    quantity = float(resource["quantity"])
    if quantity <= 0:
        color = "red"
    elif low is not None and quantity <= float(low):
        color = "amber"
    else:
        color = "blue"
    target = f"{resource.get('type')}-{resource['id']}"
    return _row(resource["id"], color, "", [], cells, target in state["changed"])


def _cell(column: dict[str, Any], value: Any, values: dict[str, Any]) -> str:
    shown = _num(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else str(value)
    template = column.get("text")
    if not template:
        return shown
    data = {key: (_num(item) if isinstance(item, (int, float)) and not isinstance(item, bool) else item) for key, item in values.items()}
    data[column["field"]] = shown
    try:
        return template.format(**data)
    except (KeyError, IndexError, ValueError):
        return shown


def _row(ident: str, color: str, status: str, flags: list[str], cells: dict[str, str], changed: bool) -> dict[str, Any]:
    return {"id": ident, "color": color, "status": status, "flags": list(flags), "cells": cells, "changed": changed}


def _column(column: dict[str, Any]) -> dict[str, Any]:
    item = {"key": column["field"], "label": column.get("label", column["field"]), "slot": column.get("slot", "value")}
    if column.get("format"):
        item["format"] = column["format"]
    return item


def _entity_color(listing: dict[str, Any], entity: dict[str, Any]) -> str:
    flag_colors = listing.get("flag_colors") or {}
    for flag in ("delayed", "blocked", "needs_approval"):
        if flag in entity["flags"] and flag in flag_colors:
            return flag_colors[flag]
    return (listing.get("colors") or {}).get(entity["status"], "blue")


def _ref_name(state: dict[str, Any], type_name: str, ident: Any) -> str:
    for entity in state["entities"]:
        if entity["type"] == type_name and entity["id"] == str(ident):
            return str(entity["fields"].get("name", entity["id"]))
    return str(ident)


def _entity_name(state: dict[str, Any], target: str) -> str:
    type_name, _, ident = target.partition("-")
    for entity in state["entities"]:
        if entity["type"] == type_name and entity["id"] == ident:
            return str(entity["fields"].get("name", entity["id"]))
    return ident


def _event(state: dict[str, Any], pack_id: str, primitive: str, target: str, before: dict, after: dict, reason: Any) -> None:
    STORE.append_event(
        pack_id,
        {
            "at": state["clock"]().isoformat(timespec="seconds"),
            "actor": "voice",
            "tool": state.get("tool"),
            "primitive": primitive,
            "target": target,
            "before": before,
            "after": after,
            "reason": reason,
            "call_id": state.get("call_id"),
        },
    )


def _remember(state: dict[str, Any], call_id: str, key: tuple, now: datetime, result: dict[str, Any]) -> dict[str, Any]:
    stored = copy.deepcopy(result)
    if call_id:
        state["calls"][call_id] = stored
    state["recent"].append((key[0], key[1], now, stored))
    return copy.deepcopy(stored)


def _stable(args: dict[str, Any]) -> str:
    return str(sorted((key, str(value)) for key, value in args.items()))


def _and(parts: list[str]) -> str:
    if len(parts) <= 1:
        return parts[0] if parts else ""
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def _num(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    if float(value).is_integer():
        return str(int(value))
    return str(value)


def flag(pack_id: str, type_name: str, ident: Any, reason: str, note: str | None = None) -> dict[str, Any]:
    state = STATE[pack_id]
    spec = _type_spec(state["pack"], type_name)
    if spec is None or reason not in ("delayed", "blocked", "needs_approval"):
        return _result(False, "bad_argument", "I can't mark it that way.", {}, [])
    found = _find_entities(state, spec, ident)
    label = spec["label"]
    if not found:
        return _result(False, "unknown_id", f"There is no {label} {ident}.", {}, [])
    if len(found) > 1:
        return _result(False, "ambiguous", "Which one?", {}, [])
    entity = found[0]
    if reason in entity["flags"]:
        return _result(True, "no_change", f"{label} {entity['id']} is already marked {reason}.", {"id": entity["id"]}, [])
    before = list(entity["flags"])
    entity["flags"].append(reason)
    entity["updated_at"] = state["clock"]().isoformat(timespec="seconds")
    if note:
        entity["fields"]["note"] = str(note)
    STORE.save_entity(pack_id, entity)
    target = f"{type_name}-{entity['id']}"
    _event(state, pack_id, "flag", target, {"flags": before}, {"flags": list(entity["flags"])}, reason)
    return _result(True, "done", f"{label} {entity['id']} is marked {reason}.", {"id": entity["id"]}, [target])


def _release_flags(state: dict[str, Any], pack_id: str, entity: dict[str, Any]) -> None:
    kept = [reason for reason in entity["flags"] if _flag_applies(state, entity, reason)]
    if kept == entity["flags"]:
        return
    before = list(entity["flags"])
    entity["flags"] = kept
    STORE.save_entity(pack_id, entity)
    _event(state, pack_id, "flag", f"{entity['type']}-{entity['id']}", {"flags": before}, {"flags": kept}, None)


def _flag_applies(state: dict[str, Any], entity: dict[str, Any], reason: str) -> bool:
    for rule in state["pack"].get("late_rules") or []:
        if rule.get("type") == entity["type"] and rule.get("reason") == reason:
            return entity["status"] in (rule.get("while_status") or [])
    for rule in state["pack"].get("dependencies") or []:
        also = rule.get("also_flag") or {}
        if also.get("type") == entity["type"] and str(also.get("reason")) == reason:
            return entity["status"] in (also.get("while_status") or [])
    return True


_NOTICE_CALLBACKS: list[Callable[[str], None]] = []
_JOBS: list[asyncio.Task] = []


def on_notice(callback: Callable[[str], None]) -> None:
    _NOTICE_CALLBACKS.append(callback)


def set_voice_active(active: bool) -> None:
    state = STATE[_active()]
    for task in _JOBS:
        task.cancel()
    _JOBS.clear()
    state["voice"] = bool(active)
    if not active:
        return
    state["job_mark"] = state["clock"]()
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    _JOBS.append(loop.create_task(_job_loop(15)))
    _JOBS.append(loop.create_task(_job_loop(60)))


async def _job_loop(seconds: int) -> None:
    while True:
        await asyncio.sleep(seconds)
        poll_jobs()


def poll_jobs() -> None:
    state = STATE[_active()]
    if not state.get("voice"):
        return
    now = state["clock"]()
    mark = state.get("job_mark") or now
    elapsed = (now - mark).total_seconds()
    if elapsed < 15:
        return
    _check_late(state)
    if elapsed >= 60 and state["pack"].get("feed"):
        _check_feed(state)
    state["job_mark"] = now


def _check_late(state: dict[str, Any]) -> None:
    now = state["clock"]()
    pack_id = state["pack"]["id"]
    changed = []
    for rule in state["pack"].get("late_rules") or []:
        for entity in list(state["entities"]):
            if entity["type"] != rule.get("type") or entity["status"] not in (rule.get("while_status") or []):
                continue
            due = _parse_time(entity["fields"].get(rule.get("due_field")))
            if due is None or now <= due:
                continue
            key = f"{entity['type']}-{entity['id']}"
            if rule.get("reason") not in entity["flags"]:
                result = flag(pack_id, entity["type"], entity["id"], str(rule.get("reason")))
                if result["changed"]:
                    changed.extend(result["changed"])
            if key in state["noticed"]:
                continue
            state["noticed"].add(key)
            late = max(1, math.ceil((now - due).total_seconds() / 60))
            text = _fill_notice(state, str(rule.get("notice") or ""), entity, late)
            for callback in list(_NOTICE_CALLBACKS):
                callback(text)
    _publish(state, changed)


def _check_feed(state: dict[str, Any]) -> None:
    feed = state["pack"].get("feed") or {}
    spec = _type_spec(state["pack"], feed.get("type"))
    if spec is None:
        return
    open_status = {name for name, moves in spec["transitions"].items() if moves}
    open_count = sum(1 for entity in state["entities"] if entity["type"] == spec["name"] and entity["status"] in open_status)
    if open_count >= int(feed.get("max_open", 8)):
        return
    fields = {}
    rng = state["rng"]
    for fname, rule in (feed.get("fields") or {}).items():
        if "pick_entity" in rule:
            choices = [
                entity["id"]
                for entity in state["entities"]
                if entity["type"] == rule["pick_entity"] and entity["status"] == rule.get("with_status", entity["status"])
            ]
            if not choices:
                return
            fields[fname] = rng.choice(choices)
        elif "int_range" in rule:
            fields[fname] = rng.randint(int(rule["int_range"][0]), int(rule["int_range"][1]))
        elif "one_of" in rule:
            fields[fname] = rng.choice(list(rule["one_of"]))
        elif "minutes_from_now" in rule:
            span = rule["minutes_from_now"]
            minutes = rng.randint(int(span[0]), int(span[1])) if isinstance(span, list) else int(span)
            fields[fname] = (state["clock"]() + timedelta(minutes=minutes)).isoformat(timespec="seconds")
    numbers = [int(entity["id"]) for entity in state["entities"] if entity["type"] == spec["name"] and str(entity["id"]).isdigit()]
    now = state["clock"]().isoformat(timespec="seconds")
    entity = {
        "id": str(max(numbers or [0]) + 1),
        "type": spec["name"],
        "status": spec["initial_status"],
        "fields": fields,
        "requires": [],
        "flags": [],
        "created_at": now,
        "updated_at": now,
    }
    state["entities"].append(entity)
    pack_id = state["pack"]["id"]
    STORE.save_entity(pack_id, entity)
    target = f"{entity['type']}-{entity['id']}"
    _event(state, pack_id, "create_entity", target, {}, {"id": entity["id"]}, None)
    _publish(state, [target])


def _publish(state: dict[str, Any], changed: list[str]) -> None:
    if not changed:
        return
    state["changed"] = set(changed)
    state["rev"] += 1
    board = get_board()
    for callback in list(_BOARD_CALLBACKS):
        callback(board)


def _fill_notice(state: dict[str, Any], template: str, entity: dict[str, Any], minutes_late: int) -> str:
    spec = _type_spec(state["pack"], entity["type"]) or {}
    values: dict[str, Any] = {"id": entity["id"], "minutes_late": minutes_late, "status": entity["status"]}
    for field, value in entity["fields"].items():
        fspec = (spec.get("fields") or {}).get(field) or {}
        if fspec.get("type") == "ref":
            value = _ref_name(state, fspec.get("ref_type"), value)
        values[field] = _num(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else value
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError):
        return template


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


for _pack_id in list(PACKS):
    reload(_pack_id)
ACTIVE = next((pack_id for pack_id, pack in PACKS.items() if pack.get("feed")), next(iter(PACKS), ""))
