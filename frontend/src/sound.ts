/** Room sound, synthesised in the browser (no files). Quiet on purpose: her voice must stay on top. */
let ctx: AudioContext | null = null;
let master: GainNode | null = null;
let hum: { osc: OscillatorNode; gain: GainNode } | null = null;
let muted = false;

export function initSound() {
  if (ctx) return;
  try {
    const Ctor = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctor) return;
    ctx = new Ctor();
    master = ctx.createGain();
    master.gain.value = muted ? 0 : 1;
    master.connect(ctx.destination);
  } catch {
    ctx = null;
  }
}

export function setMuted(m: boolean) {
  muted = m;
  if (master) master.gain.value = m ? 0 : 1;
}

function tone(freq: number, dur: number, type: OscillatorType, vol: number, slideTo?: number, delay = 0) {
  if (!ctx || !master || muted) return;
  if (ctx.state === "suspended") void ctx.resume().catch(() => undefined);
  const t = ctx.currentTime + delay;
  const o = ctx.createOscillator();
  const g = ctx.createGain();
  o.type = type;
  o.frequency.setValueAtTime(freq, t);
  if (slideTo) o.frequency.exponentialRampToValueAtTime(slideTo, t + dur);
  g.gain.setValueAtTime(vol, t);
  g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
  o.connect(g).connect(master);
  o.start(t);
  o.stop(t + dur + 0.02);
}

function noise(dur: number, vol: number, delay = 0) {
  if (!ctx || !master || muted) return;
  const t = ctx.currentTime + delay;
  const buf = ctx.createBuffer(1, Math.max(1, Math.floor(ctx.sampleRate * dur)), ctx.sampleRate);
  const d = buf.getChannelData(0);
  for (let i = 0; i < d.length; i++) d[i] = (Math.random() * 2 - 1) * (1 - i / d.length);
  const src = ctx.createBufferSource();
  const g = ctx.createGain();
  g.gain.value = vol;
  src.buffer = buf;
  src.connect(g).connect(master);
  src.start(t);
}

export const sfx = {
  /** The recorder starts. */
  record() {
    noise(0.05, 0.12);
    tone(900, 0.06, "square", 0.04, undefined, 0.07);
  },
  /** A stamp on the record. */
  stamp(kind: "ok" | "bad" | "meh") {
    tone(kind === "bad" ? 90 : kind === "ok" ? 130 : 110, 0.22, "sine", 0.35, 45);
    noise(0.08, 0.18);
    if (kind === "bad") tone(180, 0.35, "sawtooth", 0.05, 120, 0.05);
    if (kind === "ok") tone(660, 0.3, "triangle", 0.05, undefined, 0.12);
  },
  /** The custody clock, last minute. */
  tick(fast: boolean) {
    tone(fast ? 1400 : 1000, 0.025, "square", 0.025);
  },
  /** The verdict lands. */
  verdict(cleared: boolean) {
    tone(70, 0.6, "sine", 0.45, 35);
    noise(0.15, 0.25);
    if (cleared) [523, 659, 784].forEach((f, i) => tone(f, 0.5, "triangle", 0.07, undefined, 0.25 + i * 0.14));
    else [196, 185, 165].forEach((f, i) => tone(f, 0.55, "sawtooth", 0.05, undefined, 0.25 + i * 0.2));
  },
  /** A low room hum that rises with suspicion (0..1). */
  tension(level: number | null) {
    if (!ctx || !master) return;
    if (level === null) {
      if (hum) {
        hum.gain.gain.setTargetAtTime(0, ctx.currentTime, 0.3);
        const h = hum;
        window.setTimeout(() => h.osc.stop(), 800);
        hum = null;
      }
      return;
    }
    if (!hum) {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sawtooth";
      osc.frequency.value = 55;
      const filter = ctx.createBiquadFilter();
      filter.type = "lowpass";
      filter.frequency.value = 140;
      gain.gain.value = 0;
      osc.connect(filter).connect(gain).connect(master);
      osc.start();
      hum = { osc, gain };
    }
    hum.gain.gain.setTargetAtTime(0.012 + 0.03 * level, ctx.currentTime, 0.5);
    hum.osc.frequency.setTargetAtTime(55 + 20 * level, ctx.currentTime, 0.8);
  },
};
