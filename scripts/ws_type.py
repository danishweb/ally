"""Start a voice session, type one line, print what comes back.

Usage: python scripts/ws_type.py "your line" [ws://localhost:8080/ws]
"""
import asyncio
import json
import sys

import websockets

TEXT = sys.argv[1] if len(sys.argv) > 1 else "hello"
URL = sys.argv[2] if len(sys.argv) > 2 else "ws://localhost:8080/ws"


async def main() -> None:
    async with websockets.connect(URL) as ws:
        await ws.send(json.dumps({"type": "hello", "client_id": "typer"}))
        await ws.send(json.dumps({"type": "start_voice", "mode": "open"}))
        sent = False
        loop = asyncio.get_running_loop()
        end = loop.time() + 40
        while loop.time() < end:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=end - loop.time())
            except asyncio.TimeoutError:
                break
            if isinstance(raw, bytes):
                continue
            msg = json.loads(raw)
            kind = msg["type"]
            if kind == "transcript":
                if msg["final"]:
                    print(f"[{msg['who']}] {msg['text']}")
                    # Send the typed line once the greeting has finished.
                    if msg["who"] == "ally" and not sent:
                        print(f"> {TEXT}")
                        await ws.send(json.dumps({"type": "text_input", "text": TEXT}))
                        sent = True
            elif kind == "board":
                print(f"board rev {msg['rev']}")
            elif kind in ("session", "error", "pack", "drafts"):
                print(kind, {k: v for k, v in msg.items() if k != "type" and k != "available"})


asyncio.run(main())
