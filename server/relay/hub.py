"""Relay: every connected browser, the mic holder, and message routing."""

import asyncio
import hmac
import logging
import os
from typing import Any

from fastapi import WebSocket

from server.live.session import LiveSession

log = logging.getLogger("ally.relay")


class Hub:
    def __init__(self, core: Any) -> None:
        self.core = core
        self.clients: set[WebSocket] = set()
        self.mic_holder: WebSocket | None = None
        self.presenters: set[WebSocket] = set()
        self.live = LiveSession(core, self._from_live, self._audio_to_holder)
        self._queue: asyncio.Queue | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    # ---- startup: core callbacks may come from any thread ---------------

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue()
        self.live.attach()
        for register in (
            self.core.on_board_changed,
            self.core.on_drafts_changed,
            self.core.on_activity,
        ):
            try:
                register(self._post)
            except NotImplementedError:
                log.warning("%s not implemented yet", register.__name__)
        asyncio.create_task(self._pump())

    def _post(self, msg: dict[str, Any]) -> None:
        if self._loop and self._queue:
            self._loop.call_soon_threadsafe(self._queue.put_nowait, msg)

    async def _pump(self) -> None:
        while True:
            msg = await self._queue.get()
            await self.broadcast(msg)

    # ---- sending --------------------------------------------------------

    async def _send(self, socket: WebSocket, msg: dict[str, Any]) -> None:
        try:
            await socket.send_json(msg)
        except Exception:
            self.clients.discard(socket)

    async def broadcast(self, msg: dict[str, Any]) -> None:
        for socket in list(self.clients):
            await self._send(socket, msg)

    def _session_msg(self, socket: WebSocket) -> dict[str, Any]:
        return {
            "type": "session",
            "state": self.live.state,
            "you_have_mic": socket is self.mic_holder,
        }

    async def broadcast_session(self, message: str | None = None) -> None:
        for socket in list(self.clients):
            msg = self._session_msg(socket)
            if message:
                msg["message"] = message
            await self._send(socket, msg)

    async def _audio_to_holder(self, data: bytes) -> None:
        socket = self.mic_holder
        if socket is None:
            return
        try:
            await socket.send_bytes(data)
        except Exception:
            self.clients.discard(socket)

    async def audio(self, socket: WebSocket, data: bytes) -> None:
        if socket is self.mic_holder:
            await self.live.send_audio(data)

    async def _from_live(self, msg: dict[str, Any]) -> None:
        if msg["type"] == "session":
            if msg["state"] in ("idle", "error"):
                self.mic_holder = None
            await self.broadcast_session(msg.get("message"))
            if msg["state"] == "live":
                await self.broadcast(self.core.get_board())
        else:
            await self.broadcast(msg)

    # ---- one browser ----------------------------------------------------

    async def connect(self, socket: WebSocket) -> None:
        self.clients.add(socket)

    async def disconnect(self, socket: WebSocket) -> None:
        self.clients.discard(socket)
        self.presenters.discard(socket)
        if socket is self.mic_holder:
            self.mic_holder = None
            await self.live.stop()

    def _allowed(self, socket: WebSocket) -> bool:
        """While a session is live, only the mic holder or a presenter."""
        if not self.live.running or self.mic_holder is None:
            return True
        return socket is self.mic_holder or socket in self.presenters

    async def _deny(self, socket: WebSocket) -> None:
        await self._send(
            socket,
            {
                "type": "error",
                "code": "presenter_only",
                "message": "Someone else has the mic. Ask the presenter.",
            },
        )

    async def _summary(self) -> None:
        await self.broadcast({"type": "summary", "state": "working", "sections": []})
        try:
            msg = await self.core.run_summary()
        except Exception as e:
            log.exception("summary failed")
            msg = {"type": "summary", "state": "error", "sections": [], "message": str(e)[:200]}
        await self.broadcast(msg)

    async def handle(self, socket: WebSocket, msg: dict[str, Any]) -> None:
        kind = msg.get("type")
        if kind == "hello":
            key = os.environ.get("PRESENTER_KEY", "")
            given = str(msg.get("presenter_key") or "")
            if key and hmac.compare_digest(given.encode(), key.encode()):
                self.presenters.add(socket)
            else:
                self.presenters.discard(socket)
            await self._send(socket, self.core.get_pack())
            await self._send(socket, self._session_msg(socket))
            await self._send(socket, self.core.get_board())
            await self._send(socket, self.core.get_drafts())
        elif kind == "start_voice":
            if not self._allowed(socket):
                await self._deny(socket)
                return
            self.mic_holder = socket
            if self.live.running:
                await self.broadcast_session()
            else:
                await self.live.start()
        elif kind == "stop_voice":
            if socket is self.mic_holder:
                self.mic_holder = None
                await self.live.stop()
        elif kind == "audio_pause":
            if socket is self.mic_holder:
                await self.live.pause_audio()
        elif kind == "reset_demo":
            # Removed: the state lives in Firestore and is never reseeded.
            await self._send(
                socket,
                {"type": "error", "code": "reset_removed", "message": "Reset is turned off."},
            )
        elif kind == "approve_draft":
            await self.broadcast(self.core.approve_draft(str(msg.get("draft_id", ""))))
        elif kind == "dismiss_draft":
            await self.broadcast(self.core.dismiss_draft(str(msg.get("draft_id", ""))))
        elif kind == "run_summary":
            asyncio.create_task(self._summary())
        elif kind == "text_input":
            text = (msg.get("text") or "").strip()
            if not text:
                return
            if not self.live.running:
                # Typing works without the mic: start a session for it.
                if not self._allowed(socket):
                    await self._deny(socket)
                    return
                if self.mic_holder is None:
                    self.mic_holder = socket  # so Ally's spoken reply reaches this screen
                await self.live.start()
            asyncio.create_task(self._text_when_live(socket, text))

    async def _text_when_live(self, socket: WebSocket, text: str) -> None:
        """Send a typed line once the session is live (it may be connecting or reconnecting)."""
        for _ in range(60):  # up to ~15 s
            if self.live.live:
                if await self.live.send_text(text):
                    return
            elif not self.live.running:
                break
            await asyncio.sleep(0.25)
        await self._send(
            socket,
            {"type": "error", "code": "not_live", "message": "Ally isn't connected. Try again."},
        )
