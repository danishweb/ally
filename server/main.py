"""Ally server: serves the page, /ws and /healthz on one port."""

import json
import logging
import os
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

if os.environ.get("FAKE_CORE") == "1":
    from server.relay import fake_core as core
else:
    from server.core import api as core

log = logging.getLogger("ally")
logging.basicConfig(level=logging.INFO)

ROOT = Path(__file__).resolve().parents[1]
WEB_DIST = Path(os.environ.get("WEB_DIST", ROOT / "web" / "dist"))

PLACEHOLDER = """<!doctype html>
<html><head><meta charset="utf-8"><title>Ally</title></head>
<body style="font-family:system-ui;padding:2rem">
<h1>Ally</h1><p>Server is up. The web app is not built yet.</p>
<p>WebSocket: <code>/ws</code> &middot; Health: <a href="/healthz">/healthz</a></p>
</body></html>"""

app = FastAPI()


@app.get("/healthz")
def healthz() -> PlainTextResponse:
    return PlainTextResponse("ok")


@app.get("/")
def index():
    page = WEB_DIST / "index.html"
    if page.is_file():
        return FileResponse(page)
    return HTMLResponse(PLACEHOLDER)


@app.websocket("/ws")
async def ws(socket: WebSocket) -> None:
    await socket.accept()
    try:
        while True:
            frame = await socket.receive()
            if frame["type"] == "websocket.disconnect":
                break
            text = frame.get("text")
            if text is None:
                continue  # binary audio: handled in a later step
            try:
                msg = json.loads(text)
            except json.JSONDecodeError:
                await socket.send_json(
                    {"type": "error", "code": "bad_json", "message": "Not JSON."}
                )
                continue
            if msg.get("type") == "hello":
                await socket.send_json(core.get_pack())
                await socket.send_json(
                    {"type": "session", "state": "idle", "you_have_mic": False}
                )
                await socket.send_json(core.get_board())
                await socket.send_json(core.get_drafts())
    except WebSocketDisconnect:
        pass


# Built web assets (JS, CSS). Declared last so the routes above win.
if WEB_DIST.is_dir():
    app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")
