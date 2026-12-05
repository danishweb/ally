"""Connect to /ws, send hello, print the type of each reply.

Usage: python scripts/ws_hello.py [ws://localhost:8080/ws]
"""
import asyncio
import json
import sys

import websockets

URL = sys.argv[1] if len(sys.argv) > 1 else "ws://localhost:8080/ws"


async def main() -> None:
    async with websockets.connect(URL) as ws:
        await ws.send(json.dumps({"type": "hello", "client_id": "test"}))
        for _ in range(4):
            msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
            print(msg["type"], {k: v for k, v in msg.items() if k in ("id", "state", "rev")})


asyncio.run(main())
