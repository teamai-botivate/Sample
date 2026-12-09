// Gapless streaming playback of the Gemini Live voice (raw PCM16 little-endian mono, 24 kHz) with the Web Audio API.
// Used only when /api/status says live_engine = "gemini" (see app.js). Chunks are scheduled back to back on one AudioContext;
// flush() stops everything at once (barge-in / orb tap). onChange(playing) fires when audio starts or the queue runs dry.
window.GeminiPlayer = (() => {
  const RATE = 24000, LEAD = 0.08;   // seconds of buffer before the first chunk of a burst starts

  function create(ctx, onChange) {
    let next = 0, sources = [], playing = false, timer = 0, gain = ctx.createGain();
    gain.connect(ctx.destination);

    const set = (v) => { if (v !== playing) { playing = v; try { onChange && onChange(v); } catch {} } };
    // derived from the schedule: "speaking" until the last scheduled sample has played
    function watch() {
      clearTimeout(timer);
      const left = next - ctx.currentTime;
      if (left <= 0.02) { set(false); return; }
      timer = setTimeout(watch, Math.min(250, left * 1000 + 20));
    }

    function push(buf) {
      if (!buf || buf.byteLength < 2) return;
      const n = buf.byteLength >> 1, pcm = new DataView(buf instanceof ArrayBuffer ? buf : buf.buffer, buf.byteOffset || 0, n * 2);
      const ab = ctx.createBuffer(1, n, RATE), ch = ab.getChannelData(0);
      for (let i = 0; i < n; i++) ch[i] = pcm.getInt16(i * 2, true) / 32768;
      const src = ctx.createBufferSource();
      src.buffer = ab; src.connect(gain);
      const now = ctx.currentTime;
      if (next < now + 0.005) next = now + LEAD;   // queue ran dry (or first chunk): small cushion against jitter
      src.start(next);
      next += ab.duration;
      sources.push(src);
      src.onended = () => { const i = sources.indexOf(src); if (i >= 0) sources.splice(i, 1); try { src.disconnect(); } catch {} };
      set(true); watch();
    }

    function flush() {
      clearTimeout(timer);
      sources.forEach((s) => { s.onended = null; try { s.stop(); } catch {} try { s.disconnect(); } catch {} });
      sources = []; next = 0; set(false);
    }

    function close() { flush(); try { gain.disconnect(); } catch {} }

    return { push, flush, close, get playing() { return playing; } };
  }

  return { create };
})();
