"""Save-only store. Working state stays in memory; nothing is loaded back."""

import copy
from typing import Any


class MemoryStore:
    def __init__(self) -> None:
        self.entities: dict[str, dict[str, Any]] = {}
        self.resources: dict[str, dict[str, Any]] = {}
        self.drafts: dict[str, dict[str, Any]] = {}
        self.events: dict[str, list[dict[str, Any]]] = {}
        self.summaries: dict[str, dict[str, Any]] = {}

    def save_entity(self, pack_id: str, entity: dict[str, Any]) -> None:
        key = f"{entity['type']}-{entity['id']}"
        self.entities.setdefault(pack_id, {})[key] = copy.deepcopy(entity)

    def save_resource(self, pack_id: str, resource: dict[str, Any]) -> None:
        self.resources.setdefault(pack_id, {})[str(resource["id"])] = copy.deepcopy(resource)

    def save_draft(self, pack_id: str, draft: dict[str, Any]) -> None:
        self.drafts.setdefault(pack_id, {})[str(draft["id"])] = copy.deepcopy(draft)

    def append_event(self, pack_id: str, event: dict[str, Any]) -> None:
        self.events.setdefault(pack_id, []).append(copy.deepcopy(event))

    def save_summary(self, pack_id: str, date: str, summary: dict[str, Any]) -> None:
        self.summaries.setdefault(pack_id, {})[str(date)] = copy.deepcopy(summary)

    def clear(self, pack_id: str) -> None:
        for bucket in (self.entities, self.resources, self.drafts, self.events, self.summaries):
            bucket.pop(pack_id, None)
