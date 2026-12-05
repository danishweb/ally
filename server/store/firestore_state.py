"""Firestore as the source of truth for the core's working state.

STORE=firestore turns this on (see server/main.py). The core engine is not
changed. Instead:

- Every save the engine makes (entity, resource, draft, event, summary) goes
  to Firestore through one ordered writer thread.
- Before every core call the relay or the Live session makes, pending writes
  are flushed and the state is read back from Firestore: entities,
  resources, drafts and the board revision. So Firestore always wins: a
  restart, a redeploy or an edit in the console shows on the next call.
- The seed is written once, only when Firestore has no state for the pack.
  There is no Reset: to start over, delete packs/{packId} in the console.
- The summary reads its events from Firestore.

The engine still needs a working copy during one call; it is replaced from
Firestore before the next. If Firestore cannot be read, the call goes ahead on
the last copy and the error is logged, so the demo keeps running.

Layout under packs/{packId}: entities/{type}-{id}, resources/{id},
drafts/{id}, events/{autoId}, summaries/{date}, and the pack document itself
holds {rev}.
"""

import functools
import inspect
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from server.store import firestore as fs

log = logging.getLogger("ally.store.state")
_readers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="firestore-read")

SEQ = "_seq"  # entity position, so the board keeps its row sequence
AT_NS = "_at_ns"  # event write time, so events keep their sequence


def _plain(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _strip(doc: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in doc.items() if not k.startswith("_")}


class _Events:
    """`STORE.events.get(pack_id, [])`, read from Firestore."""

    def get(self, pack_id: str, default: Any = None) -> list[dict[str, Any]]:
        fs.flush(30)
        docs = [d.to_dict() for d in fs._pack(pack_id).collection("events").stream()]
        docs.sort(key=lambda d: d.get(AT_NS, 0))
        return [_strip(d) for d in docs] if docs else (default if default is not None else [])


class FirestoreStore:
    """Drop-in for the engine's MemoryStore: writes go to Firestore only."""

    events = _Events()

    def __init__(self) -> None:
        self._next_seq: dict[str, int] = {}

    def _seq(self, pack_id: str) -> int:
        n = self._next_seq.get(pack_id, 0)
        self._next_seq[pack_id] = n + 1
        return n

    def save_entity(self, pack_id: str, entity: dict[str, Any]) -> None:
        data = _plain(entity)
        data.pop(SEQ, None)
        doc_id = f"{data['type']}-{data['id']}"
        seq = self._seq(pack_id)

        def write() -> None:
            # merge keeps the stored _seq; a new entity goes to the end.
            doc = fs._pack(pack_id).collection("entities").document(doc_id)
            if not doc.get().exists:
                data[SEQ] = seq
            doc.set(data, merge=True)

        fs._submit("save_entity", write)

    def save_resource(self, pack_id: str, resource: dict[str, Any]) -> None:
        fs.save_resource(pack_id, resource)

    def save_draft(self, pack_id: str, draft: dict[str, Any]) -> None:
        fs.save_draft(pack_id, draft)

    def append_event(self, pack_id: str, event: dict[str, Any]) -> None:
        fs.append_event(pack_id, {**event, AT_NS: time.time_ns()})

    def save_summary(self, pack_id: str, date: str, summary: dict[str, Any]) -> None:
        fs.save_summary(pack_id, date, summary)

    def clear(self, pack_id: str) -> None:
        self._next_seq[pack_id] = 0
        fs.clear(pack_id)

    # ---- whole-state load and save ----------------------------------------

    def write_all(self, pack_id: str, state: dict[str, Any]) -> None:
        """Write the whole working state (the seed), then wait."""
        db = fs._db()
        pack = fs._pack(pack_id)
        entities = [{**_plain(e), SEQ: i} for i, e in enumerate(state["entities"])]
        resources = [_plain(r) for r in state["resources"].values()]
        drafts = [_plain(d) for d in state["drafts"]]
        self._next_seq[pack_id] = len(entities)
        rev = state["rev"]

        def write() -> None:
            batch = db.batch()
            for e in entities:
                batch.set(pack.collection("entities").document(f"{e['type']}-{e['id']}"), e)
            for r in resources:
                batch.set(pack.collection("resources").document(str(r["id"])), r)
            for d in drafts:
                batch.set(pack.collection("drafts").document(str(d["id"])), d)
            batch.set(pack, {"rev": rev}, merge=True)
            batch.commit()

        fs._submit("write_all", write)
        fs.flush(60)

    def save_rev(self, pack_id: str, rev: int) -> None:
        fs._submit("save_rev", lambda: fs._pack(pack_id).set({"rev": rev}, merge=True))

    def load(self, pack_id: str, state: dict[str, Any]) -> bool:
        """Replace the working state with what Firestore holds. Returns False
        when Firestore has nothing for this pack yet."""
        fs.flush(30)
        pack = fs._pack(pack_id)
        # Four reads in parallel: one round trip instead of four.
        meta_f = _readers.submit(pack.get)
        ents_f, res_f, drafts_f = (
            _readers.submit(lambda c=c: list(pack.collection(c).stream()))
            for c in ("entities", "resources", "drafts")
        )
        meta = meta_f.result(timeout=30)
        if not meta.exists:
            return False
        ents = [d.to_dict() for d in ents_f.result(timeout=30)]
        ents.sort(key=lambda d: d.get(SEQ, 0))
        self._next_seq[pack_id] = max([d.get(SEQ, 0) for d in ents] + [-1]) + 1
        res = {d.id: d.to_dict() for d in res_f.result(timeout=30)}
        drafts = [d.to_dict() for d in drafts_f.result(timeout=30)]
        drafts.sort(key=lambda d: (len(str(d.get("id"))), str(d.get("id"))))

        state["entities"] = [_strip(e) for e in ents]
        state["resources"] = res
        state["drafts"] = drafts
        # Never let the board revision go backwards in the browser.
        state["rev"] = max(int(state.get("rev") or 0), int((meta.to_dict() or {}).get("rev") or 0))
        return True


# ---- wiring ----------------------------------------------------------------

# Core calls that read state: reload from Firestore first.
_READS = (
    "get_session_setup", "run_tool", "state_recap", "get_board", "get_drafts",
    "approve_draft", "dismiss_draft", "run_summary",
)


def install(engine: Any, api: Any) -> FirestoreStore:
    store = FirestoreStore()
    engine.STORE = store

    def pack_and_state() -> tuple[str, dict[str, Any]]:
        pack_id = engine._active()
        return pack_id, engine.STATE[pack_id]

    def sync_in() -> tuple[str, int]:
        pack_id, state = pack_and_state()
        try:
            if not store.load(pack_id, state):
                log.info("firestore empty for %s: writing the seed", pack_id)
                store.clear(pack_id)  # drop partial leftovers first
                store.write_all(pack_id, state)
        except Exception:
            log.exception("firestore load failed; using the last copy")
        return pack_id, state["rev"]

    def sync_out(pack_id: str, rev_before: int) -> None:
        rev = engine.STATE[pack_id]["rev"]
        if rev != rev_before:
            store.save_rev(pack_id, rev)

    def wrap(name: str) -> None:
        fn = getattr(api, name)
        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def wrapped(*args: Any, **kwargs: Any) -> Any:
                pack_id, rev = sync_in()
                result = await fn(*args, **kwargs)
                sync_out(pack_id, rev)
                return result

        else:

            @functools.wraps(fn)
            def wrapped(*args: Any, **kwargs: Any) -> Any:
                pack_id, rev = sync_in()
                result = fn(*args, **kwargs)
                sync_out(pack_id, rev)
                return result

        setattr(api, name, wrapped)

    for name in _READS:
        wrap(name)

    # First start: Firestore wins if it has state, else it gets the seed.
    sync_in()
    return store
