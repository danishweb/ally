"""Firestore store: save only, nothing is loaded back.

Same six calls as the memory store (docs/INTERFACES.md, "Store"). Every call
returns at once; one background thread does the writes one by one. A failed
write is logged and dropped, so a Firestore outage never stops the demo.

Layout (docs/ARCHITECTURE.md, "Data in Firestore"):
  packs/{packId}/entities/{type}-{id}
  packs/{packId}/resources/{id}
  packs/{packId}/events/{autoId}
  packs/{packId}/drafts/{id}
  packs/{packId}/summaries/{date}

Environment: GOOGLE_CLOUD_PROJECT (set on Cloud Run), FIRESTORE_DATABASE
(optional, default "(default)"). Credentials come from the environment:
the Cloud Run service account, or `gcloud auth application-default login`.
"""

import json
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

log = logging.getLogger("ally.store.firestore")

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="firestore")
_client: Any = None
_client_lock = threading.Lock()


def _db() -> Any:
    global _client
    with _client_lock:
        if _client is None:
            from google.cloud import firestore

            _client = firestore.Client(
                project=os.environ.get("GOOGLE_CLOUD_PROJECT") or None,
                database=os.environ.get("FIRESTORE_DATABASE") or None,
            )
        return _client


def _plain(value: dict[str, Any]) -> dict[str, Any]:
    """Copy to plain JSON types so the caller can keep mutating its own dict."""
    return json.loads(json.dumps(value, default=str))


def _pack(pack_id: str) -> Any:
    return _db().collection("packs").document(str(pack_id))


def _submit(what: str, fn: Callable[[], None]) -> None:
    def run() -> None:
        try:
            fn()
        except Exception:
            log.exception("firestore %s failed", what)

    _executor.submit(run)


# ---- the store calls -------------------------------------------------------


def save_entity(pack_id: str, entity: dict[str, Any]) -> None:
    data = _plain(entity)
    doc_id = f"{data.get('type')}-{data.get('id')}"
    _submit(
        "save_entity",
        lambda: _pack(pack_id).collection("entities").document(doc_id).set(data),
    )


def save_resource(pack_id: str, resource: dict[str, Any]) -> None:
    data = _plain(resource)
    doc_id = str(data.get("id"))
    _submit(
        "save_resource",
        lambda: _pack(pack_id).collection("resources").document(doc_id).set(data),
    )


def save_draft(pack_id: str, draft: dict[str, Any]) -> None:
    data = _plain(draft)
    doc_id = str(data.get("id"))
    _submit(
        "save_draft",
        lambda: _pack(pack_id).collection("drafts").document(doc_id).set(data),
    )


def append_event(pack_id: str, event: dict[str, Any]) -> None:
    data = _plain(event)
    _submit("append_event", lambda: _pack(pack_id).collection("events").add(data))


def save_summary(pack_id: str, date: str, summary: dict[str, Any]) -> None:
    data = _plain(summary)
    _submit(
        "save_summary",
        lambda: _pack(pack_id).collection("summaries").document(str(date)).set(data),
    )


def clear(pack_id: str) -> None:
    """Delete everything saved for this pack (used by reset)."""
    _submit("clear", lambda: _db().recursive_delete(_pack(pack_id)))


def flush(timeout: float = 10.0) -> None:
    """Wait for queued writes. For tests and shutdown only."""
    _executor.submit(lambda: None).result(timeout=timeout)


class Mirror:
    """Wraps the memory store: every save goes to memory first, then is
    copied to Firestore in the background. Reads (such as `events` for the
    summary) come from memory, so Firestore is never on the hot path."""

    def __init__(self, memory: Any) -> None:
        self._memory = memory

    def __getattr__(self, name: str) -> Any:
        return getattr(self._memory, name)

    def save_entity(self, pack_id: str, entity: dict[str, Any]) -> None:
        self._memory.save_entity(pack_id, entity)
        save_entity(pack_id, entity)

    def save_resource(self, pack_id: str, resource: dict[str, Any]) -> None:
        self._memory.save_resource(pack_id, resource)
        save_resource(pack_id, resource)

    def save_draft(self, pack_id: str, draft: dict[str, Any]) -> None:
        self._memory.save_draft(pack_id, draft)
        save_draft(pack_id, draft)

    def append_event(self, pack_id: str, event: dict[str, Any]) -> None:
        self._memory.append_event(pack_id, event)
        append_event(pack_id, event)

    def save_summary(self, pack_id: str, date: str, summary: dict[str, Any]) -> None:
        self._memory.save_summary(pack_id, date, summary)
        save_summary(pack_id, date, summary)

    def clear(self, pack_id: str) -> None:
        self._memory.clear(pack_id)
        clear(pack_id)
