"""A typed line with no session running starts one and is sent once it is live."""

import asyncio

from server.relay.hub import Hub


class FakeLive:
    def __init__(self):
        self.running = False
        self.live = False
        self.sent = []

    async def start(self):
        self.running = True

        async def go_live():
            await asyncio.sleep(0.3)  # connecting
            self.live = True
        asyncio.create_task(go_live())

    async def send_text(self, text):
        self.sent.append(text)
        return True


def test_typed_line_starts_session_and_is_sent_when_live():
    async def run():
        hub = Hub(core=None)
        hub.live = FakeLive()
        sock = object()
        await hub.handle(sock, {"type": "text_input", "text": "what's next?"})
        assert hub.live.running and hub.mic_holder is sock
        await asyncio.sleep(1)
        assert hub.live.sent == ["what's next?"]
    asyncio.run(run())
