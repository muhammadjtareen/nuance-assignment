/** Live signals for the visuals: how loud each side is right now, and when the guest tensed up. */
export type Fx = {
  avatar: () => number; // 0..1, Mira's voice
  user: () => number; // 0..1, the guest's microphone
  spikes: number; // count of hedges / ums heard live (only ever grows)
  waitSince: number | null; // performance.now() when she stopped and the guest has not started
  hold: boolean; // she is deliberately letting the silence sit
};

export const newFx = (): Fx => ({ avatar: () => 0, user: () => 0, spikes: 0, waitSince: null, hold: false });

export type Meter = { level: () => number; close: () => void };

/** A level meter on a media track. Returns null if the browser can't do it; the visuals then just stay flat. */
export function makeMeter(ctx: AudioContext, track?: MediaStreamTrack | null): Meter | null {
  if (!track) return null;
  try {
    const src = ctx.createMediaStreamSource(new MediaStream([track]));
    const an = ctx.createAnalyser();
    an.fftSize = 512;
    src.connect(an);
    const buf = new Uint8Array(an.fftSize);
    return {
      level: () => {
        an.getByteTimeDomainData(buf);
        let sum = 0;
        for (let i = 0; i < buf.length; i++) {
          const d = (buf[i] - 128) / 128;
          sum += d * d;
        }
        return Math.min(1, Math.sqrt(sum / buf.length) * 4);
      },
      close: () => {
        try {
          src.disconnect();
        } catch {
          /* already gone */
        }
      },
    };
  } catch {
    return null;
  }
}

export function audioContext(): AudioContext | null {
  try {
    const Ctor = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    return Ctor ? new Ctor() : null;
  } catch {
    return null;
  }
}

/** Words that count as a tell when heard live (the server counts the real tally for the scorecard). */
export const TELL_WORDS = /\b(um+|uh+|er+m?|hmm+|maybe|i think|i guess|i suppose|sort of|kind of|not sure|i don't remember|probably)\b/gi;

/** How suspicious the record looks so far (0..100). A prop for the room: the verdict comes from the engine. */
export function suspicion(entries: { kind: string; verdict: string }[], hedges: number): number {
  let s = 12;
  for (const e of entries) {
    const hard = e.kind === "trap" ? 24 : e.kind === "confront" ? 16 : e.kind === "revision" ? 14 : 12;
    if (e.verdict === "contradicts") s += hard;
    else if (e.verdict === "unclear") s += 5;
    else if (e.kind !== "ask") s -= 5;
  }
  s += Math.min(12, hedges * 2);
  return Math.max(0, Math.min(100, Math.round(s)));
}
