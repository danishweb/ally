"""One Gemini Live session: connect, typed input, tool calls, transcripts.

The relay owns the browsers. This module talks to Gemini and the core and
reports back through `emit(msg)`, an async callable taking a browser message.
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
        self._user_text = ""
        self._ally_text = ""

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def _set_state(self, state: str, message: str | None = None) -> None:
        self.state = state
        msg: dict[str, Any] = {"type": "session", "state": state}
        if message:
            msg["message"] = message
        await self.emit(msg)

    def _config(self, setup: dict[str, Any]) -> types.LiveConnectConfig:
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
            session_resumption=types.SessionResumptionConfig(handle=self.handle),
        )

    # ---- public --------------------------------------------------------

    async def start(self) -> None:
        if self.running:
            return
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self._task = None
        self._session = None
        await self._set_state("idle")

    async def send_text(self, text: str) -> bool:
        if not self._session or self.state != "live":
            return False
        await self._session.send_realtime_input(text=text)
        return True

    async def send_audio(self, data: bytes) -> None:
        """16 kHz 16-bit mono PCM from the mic holder. Dropped if not live."""
        if not self._session or self.state != "live":
            return
        await self._session.send_realtime_input(
            audio=types.Blob(data=data, mime_type=AUDIO_IN_MIME)
        )

    async def pause_audio(self) -> None:
        """Mic muted: tell Live the audio stream has paused."""
        if not self._session or self.state != "live":
            return
        await self._session.send_realtime_input(audio_stream_end=True)

    # ---- internals -----------------------------------------------------

    async def _run(self) -> None:
        await self._set_state("connecting")
        try:
            pack_id = self.core.get_pack()["id"]
            setup = self.core.get_session_setup(pack_id)
            config = self._config(setup)
            async with _client().aio.live.connect(model=MODEL, config=config) as session:
                self._session = session
                await self._set_state("live")
                if setup.get("greeting"):
                    await session.send_realtime_input(text=setup["greeting"])
                # receive() ends after each turn, so loop around it.
                while True:
                    async for msg in session.receive():
                        await self._handle(session, msg)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # connection closed or setup failed
            log.exception("live session ended")
            self._session = None
            await self._set_state("error", str(e)[:200])

    async def _handle(self, session: Any, msg: types.LiveServerMessage) -> None:
        if msg.session_resumption_update and msg.session_resumption_update.new_handle:
            self.handle = msg.session_resumption_update.new_handle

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

        if msg.go_away:
            log.warning("go_away, time left %s", msg.go_away.time_left)

        content = msg.server_content
        if not content:
            return
        if content.interrupted:
            await self.emit({"type": "interrupted"})
        if content.model_turn and content.model_turn.parts:
            for part in content.model_turn.parts:
                if part.inline_data and part.inline_data.data:
                    await self.emit_audio(part.inline_data.data)  # 24 kHz PCM
        if content.input_transcription and content.input_transcription.text:
            self._user_text += content.input_transcription.text
            await self.emit(
                {"type": "transcript", "who": "user", "text": self._user_text, "final": False}
            )
        if content.output_transcription and content.output_transcription.text:
            if self._user_text:  # Ally started answering: the user line is done
                await self._finish("user")
            self._ally_text += content.output_transcription.text
            await self.emit(
                {"type": "transcript", "who": "ally", "text": self._ally_text, "final": False}
            )
        if content.turn_complete:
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
