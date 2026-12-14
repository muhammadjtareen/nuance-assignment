import { useEffect, useRef } from "react";
import type { RefObject } from "react";
import type { Fx } from "./fx";

const DPR = () => Math.min(2, window.devicePixelRatio || 1);

function useCanvasLoop(draw: (ctx: CanvasRenderingContext2D, w: number, h: number, t: number) => void, fps = 30) {
  const ref = useRef<HTMLCanvasElement>(null);
  const drawRef = useRef(draw);
  drawRef.current = draw;
  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    let raf = 0;
    let last = 0;
    const loop = (t: number) => {
      raf = requestAnimationFrame(loop);
      if (t - last < 1000 / fps || document.hidden) return;
      last = t;
      const k = DPR();
      const w = canvas.clientWidth;
      const h = canvas.clientHeight;
      if (canvas.width !== Math.round(w * k) || canvas.height !== Math.round(h * k)) {
        canvas.width = Math.round(w * k);
        canvas.height = Math.round(h * k);
      }
      ctx.setTransform(k, 0, 0, k, 0, 0);
      drawRef.current(ctx, w, h, t);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [fps]);
  return ref;
}

/** A live bar waveform of one voice. */
export function Waveform({ read, color, label }: { read: () => number; color: string; label: string }) {
  const hist = useRef<number[]>([]);
  const ref = useCanvasLoop((ctx, w, h) => {
    const bars = Math.floor(w / 5);
    const level = read();
    hist.current.push(level);
    if (hist.current.length > bars) hist.current.splice(0, hist.current.length - bars);
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = color;
    hist.current.forEach((v, i) => {
      const bh = Math.max(2, v * h * 0.95);
      ctx.globalAlpha = 0.35 + 0.65 * (i / hist.current.length);
      ctx.fillRect(w - (hist.current.length - i) * 5, (h - bh) / 2, 3, bh);
    });
    ctx.globalAlpha = 1;
  });
  return <canvas ref={ref} className="wave" role="img" aria-label={label} />;
}

/** A strip-chart prop: it swings with your voice, climbs while you hesitate, and jumps at ums and hedges. */
export function Polygraph({ fxRef, active }: { fxRef: RefObject<Fx>; active: boolean }) {
  const hist = useRef<number[]>([]);
  const state = useRef({ tension: 0, spike: 0, seen: 0, phase: 0 });
  const ref = useCanvasLoop((ctx, w, h) => {
    const fx = fxRef.current;
    const s = state.current;
    const now = performance.now();
    const waiting = active && fx.waitSince !== null ? Math.min(1, Math.max(0, (now - fx.waitSince - 1500) / 7000)) : 0;
    s.tension += (waiting - s.tension) * 0.08;
    if (fx.spikes > s.seen) {
      s.spike = 1;
      s.seen = fx.spikes;
    }
    s.spike *= 0.93;
    s.phase += 0.9;
    const amp = 0.06 + 0.22 * s.tension + 0.55 * s.spike + 0.25 * fx.user();
    const y = 0.5 + amp * (Math.sin(s.phase) * 0.6 + (Math.random() - 0.5) * 0.8);
    hist.current.push(Math.max(0.03, Math.min(0.97, y)));
    const n = Math.floor(w / 2);
    if (hist.current.length > n) hist.current.splice(0, hist.current.length - n);
    ctx.clearRect(0, 0, w, h);
    ctx.strokeStyle = "rgba(120,255,160,0.12)";
    ctx.lineWidth = 1;
    for (let gy = 1; gy < 4; gy++) {
      ctx.beginPath();
      ctx.moveTo(0, (gy * h) / 4);
      ctx.lineTo(w, (gy * h) / 4);
      ctx.stroke();
    }
    ctx.strokeStyle = s.spike > 0.2 || s.tension > 0.6 ? "#ff7a66" : "#7dffa8";
    ctx.lineWidth = 1.8;
    ctx.beginPath();
    hist.current.forEach((v, i) => {
      const x = w - (hist.current.length - i) * 2;
      if (i === 0) ctx.moveTo(x, v * h);
      else ctx.lineTo(x, v * h);
    });
    ctx.stroke();
  });
  return (
    <figure className="poly">
      <figcaption>Composure trace <small>a prop drawn from your pauses, ums and hedges, not a lie detector</small></figcaption>
      <canvas ref={ref} role="img" aria-label="Composure trace" />
    </figure>
  );
}

/** You, on the security monitor. Local only: nothing is uploaded from here. */
export function SuspectFeed({ videoRef, cameraOn }: { videoRef: React.RefObject<HTMLVideoElement | null>; cameraOn: boolean }) {
  return (
    <figure className="cctv">
      <video ref={videoRef} autoPlay playsInline muted className={cameraOn ? "on" : ""} />
      <div className="cctv__scan" aria-hidden="true" />
      {!cameraOn && <div className="cctv__off">NO SIGNAL<small>camera is off: a red flag</small></div>}
      <figcaption><span className="cctv__rec">● REC</span> CAM 2 · SUSPECT</figcaption>
    </figure>
  );
}

/** The suspicion thermometer: it rises as the record stacks up against you. */
export function Gauge({ value }: { value: number }) {
  const tone = value >= 60 ? "hot" : value >= 35 ? "warm" : "cool";
  return (
    <div className={`gauge gauge--${tone}`} role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={value} aria-label="Suspicion against you so far">
      <div className="gauge__top"><span>Suspicion</span><b>{value}</b></div>
      <div className="gauge__track"><i style={{ width: `${value}%` }} /><u style={{ left: "15%" }} /></div>
      <small>{value >= 60 ? "The record is stacking up." : value >= 35 ? "She is not convinced." : "So far, so good."}</small>
    </div>
  );
}

/** A big stamp that slams onto the glass for each answer she weighs. */
export function Slam({ id, tone, text }: { id: number; tone: "ok" | "bad" | "meh"; text: string }) {
  if (!id) return null;
  return <div className={`slam slam--${tone}`} key={id} aria-hidden="true"><span>{text}</span></div>;
}

const FACE_LABEL: Record<string, string> = { smile: "smiled", brows: "raised your eyebrows", tense: "tightened your face", away: "turned away", lost: "left the frame" };

/** The face gauge: what the camera is reading on your face right now, and the tells it has caught. */
export function FaceGauge({ live, events, cameraOn, labelFor }: { live: import("./face").FaceLive | null; events: import("./face").FaceEvent[]; cameraOn: boolean; labelFor: (slot: string) => string }) {
  if (!cameraOn) return <div className="facegauge facegauge--off"><b>Face gauge</b><small>Camera off: nothing to read.</small></div>;
  const rows: [string, number][] = [["Smile", live?.smile ?? 0], ["Brows", live?.brows ?? 0], ["Tense", live?.tense ?? 0], ["Turned", live?.away ?? 0]];
  const last = events[events.length - 1];
  return (
    <div className="facegauge" aria-label="Facial expression gauge">
      <div className="facegauge__top"><b>Face gauge</b><small>{!live ? "starting…" : !live.ready ? "unavailable" : live.present ? "reading you" : "no face in frame"}</small></div>
      {rows.map(([name, v]) => (
        <div className="facegauge__row" key={name}><span>{name}</span><div><i className={v > 0.6 ? "hot" : ""} style={{ width: `${Math.round(Math.min(1, v) * 100)}%` }} /></div></div>
      ))}
      {last && <p className="facegauge__last" key={last.at}>Caught: you {FACE_LABEL[last.kind]}{last.slot ? ` answering about ${labelFor(last.slot)}` : ""}.</p>}
      <small className="facegauge__note">Measured on your device. Nothing is uploaded.</small>
    </div>
  );
}
