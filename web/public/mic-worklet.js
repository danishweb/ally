// Downsamples the mic to 16 kHz mono PCM16 and posts ~100 ms chunks (1600 samples).
// Box-filter average over each output period: cheap and limits aliasing.
class MicProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.acc = 0; this.sum = 0; this.cnt = 0;
    this.out = new Int16Array(1600); this.n = 0;
  }
  process(inputs) {
    const x = inputs[0] && inputs[0][0];
    if (!x) return true;
    for (let k = 0; k < x.length; k++) {
      this.sum += x[k]; this.cnt++; this.acc++;
      if (this.acc >= this.ratio) {
        this.acc -= this.ratio;
        const v = Math.max(-1, Math.min(1, this.sum / this.cnt));
        this.out[this.n++] = v < 0 ? v * 32768 : v * 32767;
        this.sum = 0; this.cnt = 0;
        if (this.n === this.out.length) {
          this.port.postMessage(this.out.buffer, [this.out.buffer]);
          this.out = new Int16Array(1600); this.n = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor('mic', MicProcessor);
