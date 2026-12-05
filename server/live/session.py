"""One Gemini Live session: connect, typed and audio input, tool calls,
transcripts, notices and reconnect.

The relay owns the browsers. This module talks to Gemini and the core and
reports back through `emit(msg)` (a browser message) and `emit_audio(bytes)`.
"""

import asyncio
import logging
import os
from typing import Any, Awaitable, Callable

from google import genai
from google.genai import types

log = logging.getLogger("ally.live")

MODEL = os.environ.get("LIVE_MODEL", "gemini-4-live")

Emit = Callable[[dict[str, Any]], Awaitable[None]]
EmitAudio = Callable[[bytes], Awaitable[None]]

AUDIO_IN_MIME = "audio/pcm;rate=16000"
NOTICE_QUIET_SECONDS = 2.0  # no input transcript for this long before a notice
HEALTHY_SECONDS = 5.0  # a connection that lasted this long counts as working
MAX_FAILURES = 3


def _client() -> genai.Client:
    return genai.Client(
        api_key=os.environ["GEMINI_API_KEY"],
        http_options={"api_version": "v1beta"},
    )


def _declarations(tools: list[dict[str, Any]]) -> list[types.FunctionDeclaration]:
    decls = []
    for tool in tools:
        tool = dict(tool)
        tool["behavior"] = "BLOCKING"  # the default on this model is non-blocking
        decls.append(types.FunctionDeclaration(**tool))
    return decls


class LiveSession:
    def __init__(self, core: Any, emit: Emit, emit_audio: EmitAudio) -> None:
        self.core = core
        self.emit = emit
        self.emit_audio = emit_audio
        self.state = "idle"
        self.handle: str | None = None  # latest resumption handle
        self._session: Any = None
        self._task: asyncio.Task | None = None
        self._notice_task: asyncio.Task | None = None
        self._notices: asyncio.Queue[str] = asyncio.Queue()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._user_text = ""
        self._ally_text = ""
        self._model_busy = False  # between a prompt and turn_complete
        self._last_input = 0.0  # loop time of the last input transcript
        self._got_message = False

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def live(self) -> bool:
        return self._session is not None and self.state == "live"

    async def _set_state(self, state: str, message: str | None = None) -> None:
        self.state = state
        msg: dict[str, Any] = {"type": "session", "state": state}
        if message:
            msg["message"] = message
        await self.emit(msg)

    def _config(self, setup: dict[str, Any], handle: str | None) -> types.LiveConnectConfig:
        tools = []
        if setup.get("tools"):
            tools = [types.Tool(function_declarations=_declarations(setup["tools"]))]
        return types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
            system_instruction=setup["instruction"],
            tools=tools,
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow()
            ),
            session_resumption=types.SessionResumptionConfig(handle=handle),
        )

    def _voice_active(self, active: bool) -> None:
        try:
            self.core.set_voice_active(active)
        except NotImplementedError:
            log.warning("set_voice_active not implemented yet")

    # ---- public --------------------------------------------------------

    def post_notice(self, text: str) -> None:
        """Core callback (any thread): queue a notice to speak."""
        if self._loop:
            self._loop.call_soon_threadsafe(self._notices.put_nowait, text)

    def attach(self) -> None:
        """Call once from the running event loop at startup."""
        self._loop = asyncio.get_running_loop()
        try:
            self.core.on_notice(self.post_notice)
        except NotImplementedError:
            log.warning("on_notice not implemented yet")

    async def start(self) -> None:
        if self.running:
            return
        self.handle = None  # a new Start is a new conversation
        while not self._notices.empty():
            self._notices.get_nowait()
        self._task = asyncio.create_task(self._run())
        self._notice_task = asyncio.create_task(self._notice_loop())

    async def stop(self) -> None:
        for task in (self._task, self._notice_task):
            if task:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        was_running = self._task is not None
        self._task = None
        self._notice_task = None
        self._session = None
        self.handle = None
        if was_running:
            self._voice_active(False)
        await self._set_state("idle")

    async def send_text(self, text: str) -> bool:
        if not self.live:
            return False
        self._last_input = asyncio.get_running_loop().time()
        self._model_busy = True
        try:
            await self._session.send_realtime_input(text=text)
        except Exception as e:
            log.warning("text not sent: %r", e)
            self._model_busy = False
            return False
        return True

    async def send_audio(self, data: bytes) -> None:
        """16 kHz 16-bit mono PCM from the mic holder. Dropped if not live."""
        if not self.live:
            return
        try:
            await self._session.send_realtime_input(
                audio=types.Blob(data=data, mime_type=AUDIO_IN_MIME)
            )
        except Exception as e:  # connection dropping; _run reconnects
            log.debug("audio frame dropped: %r", e)

    async def pause_audio(self) -> None:
        """Mic muted: tell Live the audio stream has paused."""
        if not self.live:
            return
        try:
            await self._session.send_realtime_input(audio_stream_end=True)
        except Exception as e:
            log.debug("audio_stream_end dropped: %r", e)

    # ---- connection and reconnect ----------------------------------------

    async def _run(self) -> None:
        await self._set_state("connecting")
        intro: str | None = None  # text sent right after connecting
        resuming = False
        failures = 0
        ever_live = False
        try:
            pack_id = self.core.get_pack()["id"]
            setup = self.core.get_session_setup(pack_id)
            intro = setup.get("greeting")
        except Exception as e:
            log.exception("session setup failed")
            await self._set_state("error", str(e)[:200])
            return

        while True:
            loop = asyncio.get_running_loop()
            began = loop.time()
            self._got_message = False
            reason = "drop"
            try:
                reason = await self._connect_once(setup, self.handle if resuming else None, intro)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("live connection ended: %r", e)
            self._session = None

            worked = self._got_message or loop.time() - began >= HEALTHY_SECONDS
            if worked:
                if not ever_live:
                    ever_live = True
                failures = 0
            else:
                failures += 1

            if not ever_live and failures >= 1:
                # Never got a working connection: key, model or network problem.
                await self._set_state("error", "Could not connect to Gemini Live.")
                return
            if failures >= MAX_FAILURES:
                self._voice_active(False)
                await self._set_state("error", "Lost the connection to Gemini Live.")
                return

            await self._set_state("reconnecting")
            self._user_text = self._ally_text = ""
            self._model_busy = False
            if resuming and not worked:
                # The handle did not work: fresh session plus a short recap.
                log.warning("resume failed, starting fresh with a recap")
                self.handle = None
            resuming = self.handle is not None
            if resuming:
                intro = None
            else:
                try:
                    recap = self.core.state_recap()
                except NotImplementedError:
                    recap = ""
                intro = (
                    "[RECAP] The connection dropped and is back. Current state: "
                    f"{recap} Say only that you are back, in one short line."
                )
            log.info("reconnecting (%s, %s)", reason, "resume" if resuming else "fresh")
            if failures:
                await asyncio.sleep(1)

    async def _connect_once(
        self, setup: dict[str, Any], handle: str | None, intro: str | None
    ) -> str:
        """Run one connection. Returns "go_away" when the server asks us to
        leave; raises when the connection drops."""
        config = self._config(setup, handle)
        async with _client().aio.live.connect(model=MODEL, config=config) as session:
            self._session = session
            first_time = self.state == "connecting"
            await self._set_state("live")
            if first_time:
                self._voice_active(True)
            if intro:
                self._model_busy = True
                await session.send_realtime_input(text=intro)
            # receive() ends after each turn, so loop around it.
            while True:
                async for msg in session.receive():
                    self._got_message = True
                    if await self._handle(session, msg) == "go_away":
                        return "go_away"

    # ---- notices ---------------------------------------------------------

    async def _notice_loop(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            text = await self._notices.get()
            # Wait for the model's turn to finish and the user to be quiet.
            while not (
                self.live
                and not self._model_busy
                and not self._user_text
                and loop.time() - self._last_input >= NOTICE_QUIET_SECONDS
            ):
                await asyncio.sleep(0.25)
            log.info("notice: %s", text)
            try:
                await self.send_text(f"[NOTICE] {text}")
            except Exception:
                log.exception("notice send failed; requeueing")
                self._notices.put_nowait(text)
                await asyncio.sleep(1)

    # ---- messages from Live ----------------------------------------------

    async def _handle(self, session: Any, msg: types.LiveServerMessage) -> str | None:
        update = msg.session_resumption_update
        if update and update.resumable and update.new_handle:
            self.handle = update.new_handle

        if msg.tool_call and msg.tool_call.function_calls:
            responses = []
            for call in msg.tool_call.function_calls:
                log.info("tool call %s %s %s", call.name, call.args, call.id)
                result = self.core.run_tool(call.name, dict(call.args or {}), call.id)
                log.info("tool result %s", result)
                responses.append(
                    types.FunctionResponse(
                        id=call.id,
                        name=call.name,
                        response={
                            "ok": result.get("ok"),
                            "say": result.get("say"),
                            "data": result.get("data"),
                        },
                    )
                )
            await session.send_tool_response(function_responses=responses)

        if msg.tool_call_cancellation:
            # Our tools already ran; keep the change. Idempotency makes a repeat safe.
            log.info("tool calls cancelled: %s", msg.tool_call_cancellation.ids)

        content = msg.server_content
        if content:
            await self._content(content)

        if msg.go_away:
            log.warning("go_away, time left %s", msg.go_away.time_left)
            return "go_away"
        return None

    async def _content(self, content: types.LiveServerContent) -> None:
        if content.interrupted:
            await self.emit({"type": "interrupted"})
            await self._finish("ally")
        if content.model_turn and content.model_turn.parts:
            self._model_busy = True
            for part in content.model_turn.parts:
                if part.inline_data and part.inline_data.data:
                    await self.emit_audio(part.inline_data.data)  # 24 kHz PCM
        if content.input_transcription and content.input_transcription.text:
            self._last_input = asyncio.get_running_loop().time()
            self._user_text += content.input_transcription.text
            await self.emit(
                {"type": "transcript", "who": "user", "text": self._user_text, "final": False}
            )
        if content.output_transcription and content.output_transcription.text:
            self._model_busy = True
            if self._user_text:  # Ally started answering: the user line is done
                await self._finish("user")
            self._ally_text += content.output_transcription.text
            await self.emit(
                {"type": "transcript", "who": "ally", "text": self._ally_text, "final": False}
            )
        if content.turn_complete:
            self._model_busy = False
            await self._finish("user")
            await self._finish("ally")

    async def _finish(self, who: str) -> None:
        text = self._user_text if who == "user" else self._ally_text
        if not text:
            return
        await self.emit({"type": "transcript", "who": who, "text": text, "final": True})
        if who == "user":
            self._user_text = ""
        else:
            self._ally_text = ""
