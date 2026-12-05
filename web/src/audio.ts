/** Plays 24 kHz mono PCM16 frames back to back; clear() drops everything queued. */
export class Player {
  private ctx?: AudioContext;
  private next = 0;
  private sources = new Set<AudioBufferSourceNode>();

  /** Call from a user tap so the browser allows sound. */
  unlock() {
    this.ctx ??= new AudioContext({ sampleRate: 24000 });
    void this.ctx.resume();
  }

  play(buf: ArrayBuffer) {
    const ctx = this.ctx;
    if (!ctx || buf.byteLength < 2) return;
    const pcm = new Int16Array(buf, 0, buf.byteLength >> 1);
    const ab = ctx.createBuffer(1, pcm.length, 24000);
    const ch = ab.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 32768;
    const src = ctx.createBufferSource();
    src.buffer = ab;
    src.connect(ctx.destination);
    const t = Math.max(this.next, ctx.currentTime);
    src.start(t);
    this.next = t + ab.duration;
    this.sources.add(src);
    src.onended = () => this.sources.delete(src);
  }

  clear() {
    for (const s of this.sources) { try { s.stop(); } catch { /* already stopped */ } }
    this.sources.clear();
    this.next = 0;
  }
}

/** Starts the mic; onChunk gets ~100 ms of 16 kHz mono PCM16. Returns a stop function. */
export async function startMic(onChunk: (b: ArrayBuffer) => void): Promise<() => void> {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
  });
  const ctx = new AudioContext();
  try {
    await ctx.audioWorklet.addModule(`${import.meta.env.BASE_URL}mic-worklet.js`);
    await ctx.resume();
    const node = new AudioWorkletNode(ctx, 'mic', { numberOfOutputs: 0 });
    node.port.onmessage = e => onChunk(e.data as ArrayBuffer);
    ctx.createMediaStreamSource(stream).connect(node);
  } catch (e) {
    stream.getTracks().forEach(t => t.stop());
    void ctx.close();
    throw e;
  }
  return () => { stream.getTracks().forEach(t => t.stop()); void ctx.close(); };
}
