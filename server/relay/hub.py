"""Relay: every connected browser, the mic holder, and message routing."""

import asyncio
import logging
from typing import Any

from fastapi import WebSocket

from server.live.session import LiveSession

log = logging.getLogger("ally.relay")


class Hub:
    def __init__(self, core: Any) -> None:
        self.core = core
        self.clients: set[WebSocket] = set()
        self.mic_holder: WebSocket | None = None
        self.live = LiveSession(core, self._from_live, self._audio_to_holder)
        self._queue: asyncio.Queue | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    # ---- startup: core callbacks may come from any thread ---------------

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue()
        try:
            self.core.on_board_changed(self._post)
            self.core.on_drafts_changed(self._post)
            self.core.on_activity(self._post)
        except NotImplementedError:
            log.warning("core callbacks not implemented yet")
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
        else:
            await self.broadcast(msg)

    # ---- one browser ----------------------------------------------------

    async def connect(self, socket: WebSocket) -> None:
        self.clients.add(socket)

    async def disconnect(self, socket: WebSocket) -> None:
        self.clients.discard(socket)
        if socket is self.mic_holder:
            self.mic_holder = None
            await self.live.stop()

    async def handle(self, socket: WebSocket, msg: dict[str, Any]) -> None:
        kind = msg.get("type")
        if kind == "hello":
            await self._send(socket, self.core.get_pack())
            await self._send(socket, self._session_msg(socket))
            await self._send(socket, self.core.get_board())
            await self._send(socket, self.core.get_drafts())
        elif kind == "start_voice":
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
        elif kind == "text_input":
            text = (msg.get("text") or "").strip()
            if text and not await self.live.send_text(text):
                await self._send(
                    socket,
                    {"type": "error", "code": "not_live", "message": "Press Start first."},
                )
