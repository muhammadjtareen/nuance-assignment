import { useCallback, useEffect, useRef, useState } from "react";

/** The microphone is always required. The camera is optional, but she treats a missing one as a red flag. */
export const CAMERA_REQUIRED = false;

type State = "idle" | "checking" | "ready" | "blocked";

function why(e: unknown): string {
  const name = (e as { name?: string })?.name ?? "";
  if (name === "NotAllowedError" || name === "SecurityError") {
    return "Your browser blocked the camera or microphone. Click the camera icon or lock in the address bar, allow both, then press the button again.";
  }
  if (name === "NotFoundError" || name === "OverconstrainedError") return "No camera or no microphone was found. Plug one in (or turn it on), then press the button again.";
  if (name === "NotReadableError" || name === "AbortError") return "Another app or browser tab is using your camera or microphone. Close it, then press the button again.";
  return "The camera or microphone didn't start. Check that both work in your browser settings, then press the button again.";
}

/** Asks for the microphone and camera, shows you both working, and only then lets the game start. */
export function DeviceCheck({ onStart }: { onStart: (camera: boolean) => void }) {
  const [state, setState] = useState<State>("idle");
  const [msg, setMsg] = useState("");
  const [cam, setCam] = useState(false);
  const [camMsg, setCamMsg] = useState("");
  const [heard, setHeard] = useState(false);
  const [level, setLevel] = useState(0);
  const videoRef = useRef<HTMLVideoElement>(null);
  const stream = useRef<MediaStream | null>(null);
  const raf = useRef(0);
  const ctx = useRef<AudioContext | null>(null);

  const stop = useCallback(() => {
    cancelAnimationFrame(raf.current);
    stream.current?.getTracks().forEach((t) => t.stop());
    stream.current = null;
    void ctx.current?.close().catch(() => undefined);
    ctx.current = null;
  }, []);
  useEffect(() => stop, [stop]);

  const check = useCallback(async () => {
    stop();
    setState("checking");
    setMsg("");
    setCam(false);
    setCamMsg("");
    setHeard(false);
    setLevel(0);
    if (!navigator.mediaDevices?.getUserMedia) {
      setState("blocked");
      setMsg("This browser can't reach a camera or microphone here. Use a recent Chrome, Edge or Safari on a secure (https) page.");
      return;
    }
    let s: MediaStream;
    try {
      s = await navigator.mediaDevices.getUserMedia({ audio: true, video: true });
    } catch (e) {
      // The camera may be the only problem: try the microphone alone, which is all the game strictly needs.
      try {
        s = await navigator.mediaDevices.getUserMedia({ audio: true });
        setCamMsg(why(e));
      } catch (e2) {
        setState("blocked");
        setMsg(`A working microphone is required. ${why(e2)}`);
        return;
      }
    }
    stream.current = s;
    const lost = () => {
      stop();
      setState("blocked");
      setMsg("Your camera or microphone stopped working. Reconnect it, then press the button again.");
    };
    s.getAudioTracks().forEach((t) => t.addEventListener("ended", lost));
    if (videoRef.current) {
      videoRef.current.srcObject = s;
      void videoRef.current.play().catch(() => undefined);
    }
    setCam(s.getVideoTracks().some((t) => t.readyState === "live"));
    try {
      const Ctor = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      const c = new Ctor();
      ctx.current = c;
      const an = c.createAnalyser();
      an.fftSize = 512;
      c.createMediaStreamSource(s).connect(an);
      const buf = new Uint8Array(an.fftSize);
      let loud = 0;
      const loop = () => {
        an.getByteTimeDomainData(buf);
        let sum = 0;
        for (const v of buf) sum += ((v - 128) / 128) ** 2;
        const lv = Math.min(1, Math.sqrt(sum / buf.length) * 5);
        setLevel(lv);
        loud = lv > 0.06 ? loud + 1 : loud;
        if (loud > 6) setHeard(true);
        raf.current = requestAnimationFrame(loop);
      };
      loop();
    } catch {
      setState("blocked");
      setMsg("The microphone opened but we couldn't listen to it. Try another browser.");
      return;
    }
    setState("ready");
  }, [stop]);

  const go = () => {
    stop();
    onStart(cam);
  };
  const ok = state === "ready" && heard && (cam || !CAMERA_REQUIRED);

  return (
    <div className="gate">
      {state === "idle" && (
        <>
          <p className="small">
            <b>A working microphone is required</b>: the game is a spoken interview, so it can't start without it. Your camera is optional, but a detective notices a suspect who hides their face, and she will say so.
            Your browser will ask for permission: please say yes. This app doesn't record or store any video.
          </p>
          <div className="actions"><button className="btn" onClick={() => void check()}>Check my microphone and camera</button></div>
        </>
      )}
      {state === "checking" && <p role="status">Waiting for your browser's permission…</p>}
      {(state === "ready" || state === "blocked") && (
        <>
          {state === "ready" && (
            <div className="gate__check">
              <video ref={videoRef} muted playsInline className="gate__video" style={cam ? undefined : { visibility: "hidden" }} />
              <ul className="gate__list">
                <li className={cam ? "yes" : "no"}>{cam ? "✓ Camera is working" : "⚠ No camera. Mira will treat that as a big red flag (it won't change your score)"}</li>
                <li className={heard ? "yes" : "no"}>{heard ? "✓ Microphone is working" : "… Say something out loud, like \"I have an alibi\""}</li>
              </ul>
              <div className="gate__meter" aria-hidden="true"><i style={{ width: `${Math.round(level * 100)}%` }} /></div>
              {!cam && camMsg && <p className="small">{camMsg} Fix it and press "Check again" if you'd like her to see you.</p>}
              {!heard && <p className="small">If the bar doesn't move, your browser may be using the wrong microphone. Pick the right one in its settings, then press the button below.</p>}
            </div>
          )}
          {state === "blocked" && <p className="gate__error" role="alert">{msg}</p>}
          <div className="actions">
            {ok && <button className="btn" onClick={go}>Take a seat</button>}
            {(!ok || (state === "ready" && !cam)) && <button className="btn btn--quiet" onClick={() => void check()}>Check again</button>}
          </div>
        </>
      )}
    </div>
  );
}
