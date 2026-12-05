"""Load a pack and check required keys and cross-references."""

import os
import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
PACKS_DIR = Path(os.environ.get("PACKS_DIR", ROOT / "packs"))

REQUIRED = (
    "id",
    "title",
    "entity_types",
    "resource_types",
    "tools",
    "live",
    "board",
    "summary",
    "seed",
)
PRIMITIVES = {
    "list_entities": ["type"],
    "list_resources": ["resource_type"],
    "get_requirements": ["type", "id"],
    "set_status": ["type", "id", "status"],
    "adjust_quantity": ["resource_type", "id", "mode", "amount", "reason"],
    "flag": ["type", "id", "reason"],
    "create_entity": ["type", "fields"],
    "create_resource": ["resource_type", "name", "quantity"],
    "draft_message": ["recipient", "purpose", "body"],
}
ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
ENTITY_COLUMNS = {"id", "status", "flags"}
RESOURCE_COLUMNS = {"id", "name", "aliases", "unit", "quantity", "status", "flags"}


class PackError(Exception):
    pass


def _fail(source: str, field: str) -> None:
    raise PackError(f"{source}: {field}")


def load_dir(path: Path | None = None) -> dict[str, dict[str, Any]]:
    folder = path or PACKS_DIR
    packs: dict[str, dict[str, Any]] = {}
    for file in sorted(folder.glob("*.yaml")):
        raw = yaml.safe_load(file.read_text(encoding="utf-8"))
        pack = validate(raw, source=file.name)
        if pack["id"] != file.stem:
            _fail(file.name, "id")
        packs[pack["id"]] = pack
    return packs


def validate(raw: Any, source: str = "pack") -> dict[str, Any]:
    if not isinstance(raw, dict):
        _fail(source, "id")
    for key in REQUIRED:
        if key not in raw:
            _fail(source, key)
    if not isinstance(raw["id"], str) or not ID_RE.fullmatch(raw["id"]):
        _fail(source, "id")
    entities = _entity_types(raw, source)
    resources = _resource_types(raw, source)
    _tools(raw, source, entities, resources)
    _live(raw, source)
    _board(raw, source, entities, resources)
    _rules(raw, source, entities, resources)
    _summary(raw, source)
    _seed(raw, source, entities, resources)
    return raw


def _entity_types(raw: dict[str, Any], source: str) -> dict[str, dict[str, Any]]:
    types = raw["entity_types"]
    if not isinstance(types, list) or not types:
        _fail(source, "entity_types")
    out: dict[str, dict[str, Any]] = {}
    for spec in types:
        name = spec.get("name") if isinstance(spec, dict) else None
        if not name or name in out:
            _fail(source, "entity_types.name")
        statuses = set(spec.get("statuses") or [])
        if not statuses or spec.get("initial_status") not in statuses:
            _fail(source, f"entity_types.{name}.initial_status")
        transitions = spec.get("transitions") or {}
        if set(transitions) != statuses:
            _fail(source, f"entity_types.{name}.transitions")
        for targets in transitions.values():
            if any(item not in statuses for item in targets):
                _fail(source, f"entity_types.{name}.transitions")
        if any(item not in statuses for item in spec.get("needs_stock") or []):
            _fail(source, f"entity_types.{name}.needs_stock")
        fields = spec.get("fields") or {}
        sort = spec.get("sort")
        if sort and sort not in fields and sort != "id":
            _fail(source, f"entity_types.{name}.sort")
        if spec.get("id_style") not in ("number", "slug"):
            _fail(source, f"entity_types.{name}.id_style")
        out[name] = spec
    return out


def _resource_types(raw: dict[str, Any], source: str) -> dict[str, dict[str, Any]]:
    types = raw["resource_types"]
    if not isinstance(types, list):
        _fail(source, "resource_types")
    out: dict[str, dict[str, Any]] = {}
    for spec in types:
        name = spec.get("name") if isinstance(spec, dict) else None
        if not name or name in out:
            _fail(source, "resource_types.name")
        out[name] = spec
    return out


def _tools(raw: dict[str, Any], source: str, entities: dict, resources: dict) -> None:
    names: set[str] = set()
    for tool in raw["tools"] or []:
        name = tool.get("name") if isinstance(tool, dict) else None
        if not name or name in names or "description" not in tool:
            _fail(source, "tools.name")
        names.add(name)
        primitive = tool.get("primitive")
        if primitive not in PRIMITIVES:
            _fail(source, f"tools.{name}.primitive")
        fixed = tool.get("fixed") or {}
        params = tool.get("params") or {}
        covered = set(fixed)
        for pname, spec in params.items():
            if not isinstance(spec, dict) or "maps_to" not in spec:
                _fail(source, f"tools.{name}.params.{pname}.maps_to")
            if spec.get("required", True):
                covered.add(spec["maps_to"])
            enum_from = spec.get("enum_from")
            if enum_from:
                _enum_from(source, f"tools.{name}.params.{pname}.enum_from", enum_from, entities, resources)
        if any(str(key).startswith("fields.") for key in covered):
            covered.add("fields")
        missing = [arg for arg in PRIMITIVES[primitive] if arg not in covered]
        if missing:
            _fail(source, f"tools.{name}.{missing[0]}")
        _named_status(source, f"tools.{name}.fixed.status", entities, fixed.get("type"), fixed.get("status"))
        for status in fixed.get("status_in") or []:
            _named_status(source, f"tools.{name}.fixed.status_in", entities, fixed.get("type"), status)
        nested = (fixed.get("filter") or {}).get("status_in") or []
        for status in nested:
            _named_status(source, f"tools.{name}.fixed.status_in", entities, fixed.get("type"), status)
        if "type" in fixed and fixed["type"] not in entities:
            _fail(source, f"tools.{name}.fixed.type")
        if "resource_type" in fixed and fixed["resource_type"] not in resources:
            _fail(source, f"tools.{name}.fixed.resource_type")


def _enum_from(source: str, field: str, value: str, entities: dict, resources: dict) -> None:
    kind, _, type_name = str(value).partition(".")
    if kind == "resources" and type_name in resources:
        return
    if kind == "entities" and type_name in entities:
        return
    _fail(source, field)


def _named_status(source: str, field: str, entities: dict, type_name: Any, status: Any) -> None:
    if status is None:
        return
    spec = entities.get(type_name)
    if spec is None or status not in spec.get("statuses", []):
        _fail(source, field)


def _live(raw: dict[str, Any], source: str) -> None:
    live = raw["live"]
    if not isinstance(live, dict):
        _fail(source, "live")
    for key in ("persona", "domain_words", "greeting"):
        if key not in live:
            _fail(source, f"live.{key}")


def _board(raw: dict[str, Any], source: str, entities: dict, resources: dict) -> None:
    board = raw["board"]
    if not isinstance(board, dict) or not isinstance(board.get("lists"), list):
        _fail(source, "board.lists")
    for listing in board["lists"]:
        key = listing.get("key", "?")
        source_spec = listing.get("source") or {}
        kind = source_spec.get("kind")
        type_name = source_spec.get("type")
        field = f"board.lists.{key}.source"
        if kind == "entity":
            spec = entities.get(type_name)
            if spec is None:
                _fail(source, field)
            allowed = set(spec.get("statuses") or [])
            for status in source_spec.get("status_in") or []:
                if status not in allowed:
                    _fail(source, f"{field}.status_in")
            for status in source_spec.get("status_first") or []:
                if status not in allowed:
                    _fail(source, f"{field}.status_first")
            for status in source_spec.get("status_last") or []:
                if status not in allowed:
                    _fail(source, f"{field}.status_last")
            columns = ENTITY_COLUMNS | set(spec.get("fields") or [])
            for color in (listing.get("colors") or {}):
                if color not in allowed:
                    _fail(source, f"board.lists.{key}.colors")
        elif kind == "resource":
            spec = resources.get(type_name)
            if spec is None:
                _fail(source, field)
            columns = RESOURCE_COLUMNS | set(spec.get("fields") or [])
        else:
            _fail(source, field)
            columns = set()
        for column in listing.get("columns") or []:
            if column.get("field") not in columns:
                _fail(source, f"board.lists.{key}.columns.{column.get('field')}")


def _rules(raw: dict[str, Any], source: str, entities: dict, resources: dict) -> None:
    for index, rule in enumerate(raw.get("dependencies") or []):
        field = f"dependencies.{index}"
        spec = entities.get(rule.get("from"))
        if spec is None:
            _fail(source, f"{field}.from")
        if rule.get("resource_type") not in resources:
            _fail(source, f"{field}.resource_type")
        on_zero = rule.get("on_zero") or {}
        if "set_status" in on_zero:
            _named_status(source, f"{field}.on_zero.set_status", entities, rule.get("from"), on_zero["set_status"])
        elif "flag" not in on_zero:
            _fail(source, f"{field}.on_zero")
        also = rule.get("also_flag")
        if also:
            other = entities.get(also.get("type"))
            if other is None:
                _fail(source, f"{field}.also_flag.type")
            ref = (other.get("fields") or {}).get(also.get("ref_field"))
            if not isinstance(ref, dict) or ref.get("type") != "ref":
                _fail(source, f"{field}.also_flag.ref_field")
            for status in also.get("while_status") or []:
                _named_status(source, f"{field}.also_flag.while_status", entities, also.get("type"), status)
    for index, rule in enumerate(raw.get("late_rules") or []):
        field = f"late_rules.{index}"
        spec = entities.get(rule.get("type"))
        if spec is None or rule.get("due_field") not in (spec.get("fields") or {}):
            _fail(source, f"{field}.due_field")
        for status in rule.get("while_status") or []:
            _named_status(source, f"{field}.while_status", entities, rule.get("type"), status)
    feed = raw.get("feed")
    if feed:
        spec = entities.get(feed.get("type"))
        if spec is None:
            _fail(source, "feed.type")
        for fname, value in (feed.get("fields") or {}).items():
            if not isinstance(value, dict) or "pick_entity" not in value:
                continue
            picked = entities.get(value["pick_entity"])
            if picked is None:
                _fail(source, f"feed.fields.{fname}.pick_entity")
            if "with_status" in value and value["with_status"] not in picked.get("statuses", []):
                _fail(source, f"feed.fields.{fname}.with_status")


def _summary(raw: dict[str, Any], source: str) -> None:
    summary = raw["summary"]
    if not isinstance(summary, dict) or "prompt" not in summary:
        _fail(source, "summary.prompt")


def _seed(raw: dict[str, Any], source: str, entities: dict, resources: dict) -> None:
    seed = raw["seed"]
    if not isinstance(seed, dict):
        _fail(source, "seed")
    resource_ids: set[str] = set()
    for index, resource in enumerate(seed.get("resources") or []):
        field = f"seed.resources.{index}"
        if not isinstance(resource, dict) or resource.get("type") not in resources:
            _fail(source, f"{field}.type")
        if "id" not in resource or "name" not in resource or "unit" not in resource or "quantity" not in resource:
            _fail(source, field)
        resource_ids.add(str(resource["id"]))
    ids: dict[str, set[str]] = {name: set() for name in entities}
    rows = []
    for index, entity in enumerate(seed.get("entities") or []):
        field = f"seed.entities.{index}"
        if not isinstance(entity, dict):
            _fail(source, field)
        spec = entities.get(entity.get("type"))
        if spec is None:
            _fail(source, f"{field}.type")
        if "id" not in entity:
            _fail(source, f"{field}.id")
        status = entity.get("status", spec["initial_status"])
        if status not in spec["statuses"]:
            _fail(source, f"{field}.status")
        ident = str(entity["id"])
        if ident in ids[entity["type"]]:
            _fail(source, f"{field}.id")
        ids[entity["type"]].add(ident)
        for fname, fspec in (spec.get("fields") or {}).items():
            if fspec.get("required") and fname not in entity:
                _fail(source, f"{field}.{fname}")
        for needed in entity.get("requires") or []:
            if str(needed) not in resource_ids:
                _fail(source, f"{field}.requires")
        rows.append((field, spec, entity))
    for field, spec, entity in rows:
        for fname, fspec in (spec.get("fields") or {}).items():
            if fspec.get("type") != "ref" or fname not in entity:
                continue
            if str(entity[fname]) not in ids.get(fspec.get("ref_type"), set()):
                _fail(source, f"{field}.{fname}")
