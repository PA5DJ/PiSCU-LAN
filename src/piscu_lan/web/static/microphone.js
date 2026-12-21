// The microphone for transmitting: the browser's rate (mostly 48 kHz) down to 16 kHz, averaging the
// samples in between (the radio's own filter does the rest), in blocks of 20 ms of S16LE mono.
class Microphone extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / 16000;
    this.pos = 0;
    this.sum = 0;
    this.count = 0;
    this.block = new Int16Array(320);
    this.fill = 0;
  }

  process(inputs) {
    const input = inputs[0] && inputs[0][0];
    if (!input) return true;
    for (const v of input) {
      this.sum += v;
      this.count += 1;
      this.pos += 1;
      if (this.pos < this.step) continue;
      this.pos -= this.step;
      this.block[this.fill++] = Math.max(-1, Math.min(1, this.sum / this.count)) * 32767;
      this.sum = this.count = 0;
      if (this.fill === this.block.length) {
        this.port.postMessage(this.block.buffer, [this.block.buffer]);
        this.block = new Int16Array(320);
        this.fill = 0;
      }
    }
    return true;
  }
}

registerProcessor("microphone", Microphone);
