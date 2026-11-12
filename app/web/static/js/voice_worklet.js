'use strict';

const TAPS = 31;
const FRAME_MS = 100;

function designLowpass(count, cutoff) {
  const taps = new Float32Array(count);
  const middle = (count - 1) / 2;
  let sum = 0;
  for (let k = 0; k < count; k += 1) {
    const x = k - middle;
    const sinc = x === 0 ? 2 * cutoff : Math.sin(2 * Math.PI * cutoff * x) / (Math.PI * x);
    const window = 0.54 - 0.46 * Math.cos((2 * Math.PI * k) / (count - 1));
    taps[k] = sinc * window;
    sum += taps[k];
  }
  for (let k = 0; k < count; k += 1) taps[k] /= sum;
  return taps;
}

class AgnesVoiceCapture extends AudioWorkletProcessor {
  constructor(options) {
    super();
    const opts = (options && options.processorOptions) || {};
    this.outRate = Number(opts.targetRate) || 16000;
    this.step = sampleRate / this.outRate;
    this.taps = designLowpass(TAPS, Math.min(0.45, (0.42 * this.outRate) / sampleRate));
    this.ring = new Float32Array(TAPS);
    this.head = 0;
    this.index = -1;
    this.prev = 0;
    this.pos = 0;
    this.frameSamples = Math.round((this.outRate * FRAME_MS) / 1000);
    this.frame = new Int16Array(this.frameSamples);
    this.fill = 0;
  }

  filtered() {
    let acc = 0;
    let at = this.head;
    for (let k = 0; k < TAPS; k += 1) {
      at = at === 0 ? TAPS - 1 : at - 1;
      acc += this.taps[k] * this.ring[at];
    }
    return acc;
  }

  emit(value) {
    const clamped = value > 1 ? 1 : value < -1 ? -1 : value;
    this.frame[this.fill] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
    this.fill += 1;
    if (this.fill === this.frameSamples) {
      const done = this.frame;
      this.port.postMessage(done.buffer, [done.buffer]);
      this.frame = new Int16Array(this.frameSamples);
      this.fill = 0;
    }
  }

  process(inputs) {
    const input = inputs[0];
    const channel = input && input[0];
    if (!channel) return true;
    for (let i = 0; i < channel.length; i += 1) {
      this.ring[this.head] = channel[i];
      this.head = (this.head + 1) % TAPS;
      this.index += 1;
      const current = this.filtered();
      while (this.pos <= this.index) {
        const frac = this.pos - (this.index - 1);
        this.emit(this.prev + (current - this.prev) * frac);
        this.pos += this.step;
      }
      this.prev = current;
    }
    if (this.index > 1e9) {
      this.index -= 1e9;
      this.pos -= 1e9;
    }
    return true;
  }
}

registerProcessor('agnes-voice-capture', AgnesVoiceCapture);
