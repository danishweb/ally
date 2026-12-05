"""A dropping Gemini connection must not raise into the browser socket (that stopped the session)."""

import asyncio

from server.live.session import LiveSession


class Broken:
    async def send_realtime_input(self, **_):
        raise ConnectionError("live socket closed")


def test_sends_swallow_a_dropped_connection():
    async def run():
        async def emit(_):
            pass
        s = LiveSession(core=None, emit=emit, emit_audio=emit)
        s._session, s.state = Broken(), "live"
        await s.send_audio(b"\0\0" * 1600)  # must not raise
        await s.pause_audio()
        assert await s.send_text("hi") is False
    asyncio.run(run())
