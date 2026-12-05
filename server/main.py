"""Ally server: serves the page, /ws and /healthz on one port."""

import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

if os.environ.get("FAKE_CORE") == "1":
    from server.relay import fake_core as core
else:
    from server.core import api as core

from server.relay.hub import Hub

# STORE=firestore: Firestore is the source of truth for the core's state.
# Every core call reloads from it; every change is written to it.
if os.environ.get("STORE") == "firestore" and os.environ.get("FAKE_CORE") != "1":
    from server.core import engine
    from server.store import firestore_state

    firestore_state.install(engine, core)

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

hub = Hub(core)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await hub.start()
    yield


app = FastAPI(lifespan=lifespan)


# Cloud Run's front end reserves paths ending in "z", so /healthz only works
# locally. /health is the same check and works on Cloud Run.
@app.get("/healthz")
@app.get("/health")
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
    await hub.connect(socket)
    try:
        while True:
            frame = await socket.receive()
            if frame["type"] == "websocket.disconnect":
                break
            data = frame.get("bytes")
            if data is not None:
                try:
                    await hub.audio(socket, data)
                except Exception:  # never let one audio frame end the socket (and the session)
                    log.debug("audio frame failed", exc_info=True)
                continue
            text = frame.get("text")
            if text is None:
                continue
            try:
                msg = json.loads(text)
            except json.JSONDecodeError:
                await socket.send_json(
                    {"type": "error", "code": "bad_json", "message": "Not JSON."}
                )
                continue
            try:
                await hub.handle(socket, msg)
            except NotImplementedError:
                await socket.send_json(
                    {"type": "error", "code": "not_ready", "message": "Not built yet."}
                )
            except Exception as e:
                log.exception("message %s failed", msg.get("type"))
                await socket.send_json(
                    {"type": "error", "code": "server_error", "message": str(e)[:200]}
                )
    except WebSocketDisconnect:
        pass
    finally:
        await hub.disconnect(socket)


# Built web assets (JS, CSS). Declared last so the routes above win.
if WEB_DIST.is_dir():
    app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")
