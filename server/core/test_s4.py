"""Step 4: a late entity is flagged once when the clock moves ahead."""

from datetime import datetime, timedelta, timezone

from server.core.api import get_pack, on_notice, reset_demo, set_voice_active
from server.core.engine import STATE, poll_jobs, reload

FIXED = datetime(2026, 12, 5, 11, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))


def test_seventy_seconds_flags_one_entity_once():
    box = {"now": FIXED}

    def clock():
        return box["now"]

    pack_id = get_pack()["id"]
    reload(pack_id, now=clock)
    reset_demo()
    notes = []
    on_notice(notes.append)
    set_voice_active(True)
    box["now"] = FIXED + timedelta(seconds=70)
    poll_jobs()
    flagged = [entity["id"] for entity in STATE[pack_id]["entities"] if "delayed" in entity["flags"]]
    assert flagged == ["2"]
    assert len(notes) == 1
    assert notes[0].startswith("Order 2,")
    assert "1 minutes" in notes[0]
    assert "[NOTICE]" not in notes[0]
    poll_jobs()
    assert len(notes) == 1
    assert flagged == ["2"]
