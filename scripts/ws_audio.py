"""Speak a 16 kHz mono WAV into /ws and save Ally's audio reply.

Make input on a Mac:
  say -o /tmp/in.wav --data-format=LEI16@16000 "out of paneer"
Usage: python scripts/ws_audio.py in.wav [out.wav] [ws://localhost:8080/ws]
"""
import asyncio
import json
import sys
import wave

import websockets

IN = sys.argv[1]
OUT = sys.argv[2] if len(sys.argv) > 2 else "reply.wav"
URL = sys.argv[3] if len(sys.argv) > 3 else "ws://localhost:8080/ws"
CHUNK = 3200  # 100 ms of 16 kHz 16-bit mono


def read_pcm(path: str) -> bytes:
    with wave.open(path, "rb") as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1 and w.getsampwidth() == 2, \
            "need 16 kHz, mono, 16-bit WAV"
        return w.readframes(w.getnframes())


async def main() -> None:
    pcm = read_pcm(IN)
    reply = bytearray()
    async with websockets.connect(URL, max_size=None) as ws:
        await ws.send(json.dumps({"type": "hello", "client_id": "audio-test"}))
        await ws.send(json.dumps({"type": "start_voice", "mode": "open"}))
        greeted = asyncio.Event()

        async def reader() -> None:
            async for raw in ws:
                if isinstance(raw, bytes):
                    if greeted.is_set():
                        reply.extend(raw)
                    continue
                msg = json.loads(raw)
                if msg["type"] == "transcript" and msg["final"]:
                    print(f"[{msg['who']}] {msg['text']}", flush=True)
                    if msg["who"] == "ally":
                        greeted.set()
                elif msg["type"] in ("session", "error", "interrupted"):
                    print(msg, flush=True)
                elif msg["type"] == "board":
                    print(f"board rev {msg['rev']}", flush=True)

        task = asyncio.create_task(reader())
        await asyncio.wait_for(greeted.wait(), timeout=30)
        print("> speaking", IN, flush=True)
        silence = bytes(CHUNK)
        for i in range(0, len(pcm), CHUNK):
            await ws.send(pcm[i:i + CHUNK])
            await asyncio.sleep(0.1)
        for _ in range(15):  # 1.5 s of silence so the model hears the end
            await ws.send(silence)
            await asyncio.sleep(0.1)
        await asyncio.sleep(10)
        task.cancel()

    with wave.open(OUT, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(bytes(reply))
    print(f"saved {len(reply)} bytes of reply audio to {OUT}", flush=True)


asyncio.run(main())
