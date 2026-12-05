"""Working state, read primitives, and the Live session setup."""

import copy
from datetime import datetime, timedelta
from typing import Any, Callable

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
    return {"pack": pack, "resources": resources, "entities": entities, "clock": clock}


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
            if spec.get("enum_from"):
                schema["enum"] = _enum_values(state, spec["enum_from"])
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
            "tool": None,
            "primitive": "set_status",
            "target": f"{type_name}-{entity['id']}",
            "before": {"status": before},
            "after": {"status": status},
            "reason": None,
            "call_id": None,
        },
    )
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
        spoken = [str(entity["fields"].get("name", ""))]
        if any(name.casefold() == want for name in spoken if name):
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


for _pack_id in list(PACKS):
    reload(_pack_id)
