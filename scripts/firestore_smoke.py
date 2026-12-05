"""Write one of each record to Firestore under packs/smoke-test, then check
it in the Firestore console. Pass --clear to delete it again.

Needs: gcloud auth application-default login, and GOOGLE_CLOUD_PROJECT set.
Usage: python scripts/firestore_smoke.py [--clear]
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from server.store import firestore as store

PACK = "smoke-test"

if "--clear" in sys.argv:
    store.clear(PACK)
    store.flush(30)
    print(f"cleared packs/{PACK}")
    sys.exit(0)

t0 = time.perf_counter()
store.save_entity(PACK, {"type": "item", "id": "1", "status": "new", "fields": {"name": "Test"},
                         "requires": [], "flags": []})
store.save_resource(PACK, {"id": "r1", "type": "stock", "quantity": 3, "unit": "kg"})
store.save_draft(PACK, {"id": "d1", "recipient": "someone", "purpose": "test", "body": "Hi",
                        "state": "pending"})
store.append_event(PACK, {"at": "now", "actor": "screen", "tool": "smoke", "target": "1"})
store.save_summary(PACK, "2026-12-05", {"sections": [{"title": "Test", "kind": "text", "value": "ok"}]})
print(f"6 calls returned in {(time.perf_counter() - t0) * 1000:.1f} ms")
store.flush(30)
print(f"writes done; open Firestore console -> packs/{PACK}")
