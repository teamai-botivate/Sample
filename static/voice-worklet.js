// AudioWorklet for voice input (see voice.js). Runs on the audio thread: takes the microphone (mono Float32 at the context's
// sample rate), resamples it to 16 kHz when the context runs at another rate, and posts raw 16-bit little-endian PCM frames of
// 100 ms (1600 samples) to the page. Nothing else happens here.
const TARGET_RATE = 16000;
const FRAME_SAMPLES = 1600;

class VoicePcmProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / TARGET_RATE;   // input samples per output sample (1 when the context is already at 16 kHz)
    this.pos = 0;                           // position of the next output sample, in input samples (may be -1..0 across blocks)
    this.prev = 0;                          // last input sample of the previous block (for the interpolation across blocks)
    this.frame = new Int16Array(FRAME_SAMPLES);
    this.filled = 0;
  }

  push(value) {
    const clamped = Math.max(-1, Math.min(1, value));
    this.frame[this.filled++] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
    if (this.filled === FRAME_SAMPLES) {
      const out = this.frame;
      this.frame = new Int16Array(FRAME_SAMPLES);
      this.filled = 0;
      this.port.postMessage(out.buffer, [out.buffer]);
    }
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;
    const len = channel.length;
    if (this.step === 1) {
      for (let i = 0; i < len; i++) this.push(channel[i]);
      return true;
    }
    // linear interpolation between the two nearest input samples
    while (this.pos < len - 1) {
      const i = Math.floor(this.pos);
      const frac = this.pos - i;
      const a = i < 0 ? this.prev : channel[i];
      this.push(a + (channel[i + 1] - a) * frac);
      this.pos += this.step;
    }
    this.pos -= len;
    this.prev = channel[len - 1];
    return true;
  }
}

registerProcessor("voice-pcm", VoicePcmProcessor);
