/**
 * Facial expressions, measured on the guest's own device. The video never leaves the browser: a small face model
 * (self-hosted in /models) reads each frame, and only a few numbers and events come out of it.
 *
 * It reports what it can honestly measure: a smile, raised eyebrows, a tight or frowning face, a turned-away head,
 * and a face that left the frame. It is a game rule, not a lie detector.
 */
export type FaceKind = "smile" | "brows" | "tense" | "away" | "lost";
export type FaceEvent = { kind: FaceKind; at: number; slot: string | null; ms: number };
export type FaceLive = { ready: boolean; present: boolean; smile: number; brows: number; tense: number; away: number };

type Options = {
  getVideo: () => HTMLVideoElement | null;
  getSlot: () => string | null; // the question being answered right now
  onLive: (live: FaceLive) => void;
  onEvent: (event: FaceEvent) => void;
};

const FRAME_MS = 180;
const CALIBRATE_FRAMES = 20;
const clamp = (x: number) => Math.max(0, Math.min(1, x));

export function createFaceTracker(opts: Options) {
  let running = false;
  let timer: number | undefined;
  const events: FaceEvent[] = [];
  let frames = 0;
  let present = 0;
  const peak = { smile: 0, brows: 0, tense: 0, away: 0 };

  async function run() {
    let faceapi: typeof import("@vladmandic/face-api");
    try {
      faceapi = await import("@vladmandic/face-api");
      await (faceapi.tf as unknown as { ready: () => Promise<void> }).ready();
      await Promise.all([
        faceapi.nets.tinyFaceDetector.loadFromUri("/models"),
        faceapi.nets.faceLandmark68TinyNet.loadFromUri("/models"),
        faceapi.nets.faceExpressionNet.loadFromUri("/models"),
      ]);
    } catch (e) {
      console.warn("Face model did not load; the game goes on without the face gauge.", e);
      opts.onLive({ ready: false, present: false, smile: 0, brows: 0, tense: 0, away: 0 });
      return;
    }
    const detector = new faceapi.TinyFaceDetectorOptions({ inputSize: 416, scoreThreshold: 0.3 });
    const base = { smile: 0, brows: 0, tense: 0, n: 0 };
    const ema = { smile: 0, brows: 0, tense: 0, away: 0 };
    // Each signal needs a few frames in a row above its bar before it counts, and re-arms once it falls back.
    const state: Record<FaceKind, { run: number; fired: boolean; ref: FaceEvent | null }> = {
      smile: { run: 0, fired: false, ref: null }, brows: { run: 0, fired: false, ref: null }, tense: { run: 0, fired: false, ref: null },
      away: { run: 0, fired: false, ref: null }, lost: { run: 0, fired: false, ref: null },
    };
    const step = (kind: FaceKind, active: boolean, needed: number, now: number) => {
      const s = state[kind];
      if (active) {
        s.run += 1;
        if (!s.fired && s.run >= needed) {
          s.fired = true;
          const ev: FaceEvent = { kind, at: now, slot: opts.getSlot(), ms: 0 };
          s.ref = ev;
          events.push(ev);
          opts.onEvent(ev);
        }
        if (s.ref) s.ref.ms = now - s.ref.at;
      } else {
        s.run = 0;
        s.fired = false;
        s.ref = null;
      }
    };

    const loop = async () => {
      if (!running) return;
      const video = opts.getVideo();
      if (video && video.readyState >= 2 && video.videoWidth > 0) {
        const now = performance.now();
        try {
          const det = await faceapi.detectSingleFace(video, detector).withFaceLandmarks(true).withFaceExpressions();
          frames += 1;
          if (det) {
            present += 1;
            const ex = det.expressions;
            const pts = det.landmarks.positions;
            const width = pts[16].x - pts[0].x || 1;
            const turned = clamp((Math.abs((pts[30].x - pts[0].x) / width - 0.5) - 0.12) / 0.14); // 0 facing the camera, 1 clearly turned
            const raw = { smile: ex.happy, brows: ex.surprised, tense: ex.angry + ex.disgusted, away: turned };
            for (const k of ["smile", "brows", "tense", "away"] as const) {
              ema[k] = 0.5 * ema[k] + 0.5 * raw[k];
              peak[k] = Math.max(peak[k], ema[k]);
            }
            if (base.n < CALIBRATE_FRAMES) {
              // The first few seconds set what this face looks like at rest.
              base.smile += ema.smile; base.brows += ema.brows; base.tense += ema.tense; base.n += 1;
            }
            const rest = base.n >= CALIBRATE_FRAMES ? { smile: base.smile / base.n, brows: base.brows / base.n, tense: base.tense / base.n } : null;
            if (rest) {
              step("smile", ema.smile > Math.max(0.35, rest.smile + 0.22), 2, now);
              step("brows", ema.brows > Math.max(0.3, rest.brows + 0.22), 2, now);
              step("tense", ema.tense > Math.max(0.4, rest.tense + 0.25), 3, now);
              step("away", ema.away >= 0.9, 4, now);
            }
            step("lost", false, 1, now);
            opts.onLive({ ready: true, present: true, smile: ema.smile, brows: ema.brows, tense: ema.tense, away: ema.away });
          } else {
            step("lost", true, 10, now);
            opts.onLive({ ready: true, present: false, smile: 0, brows: 0, tense: 0, away: 0 });
          }
        } catch {
          /* a dropped frame is fine */
        }
      }
      if (running) timer = window.setTimeout(() => void loop(), FRAME_MS);
    };
    void loop();
  }

  return {
    start() {
      if (running) return;
      running = true;
      void run();
    },
    stop() {
      running = false;
      if (timer !== undefined) window.clearTimeout(timer);
    },
    /** What the server needs: small events and counts, never video. */
    summary() {
      return { events: events.map((e) => ({ kind: e.kind, slot: e.slot, ms: Math.round(e.ms) })), frames, present };
    },
    events: () => events.slice(),
    /** For the session trace: how much it has seen, and the highest each signal has reached. */
    stats: () => ({ frames, present, peak: { smile: +peak.smile.toFixed(2), brows: +peak.brows.toFixed(2), tense: +peak.tense.toFixed(2), away: +peak.away.toFixed(2) } }),
  };
}
