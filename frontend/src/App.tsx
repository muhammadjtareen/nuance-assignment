import { Component, Suspense, lazy, useEffect, useRef, useState, type ReactNode } from "react";
import { CARD_MS, CUTOFF_MS, useGame } from "./useGame";
import type { Card, Entry, Exhibit, Problem, Result, Scorecard, Tells } from "./api";
import { Timeline } from "./Timeline";
import { Sketch } from "./Sketch";
import { FaceGauge, Gauge, Polygraph, Slam, SuspectFeed, Waveform } from "./Visuals";
import { suspicion } from "./fx";
import { CAMERA_REQUIRED, DeviceCheck } from "./Gate";
import { initSound, setMuted, sfx } from "./sound";

// tldraw is large, so it loads only when the interview starts, and any failure falls back to the SVG map.
const Whiteboard = lazy(() => import("./Whiteboard"));

class Fallback extends Component<{ fallback: ReactNode; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidCatch(error: unknown) {
    console.warn("Whiteboard failed, using the SVG map instead:", error);
  }
  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}

const VERDICT_STAMP: Record<Entry["verdict"], { text: string; tone: string }> = {
  matches: { text: "Confirmed", tone: "ok" },
  contradicts: { text: "Doesn't add up", tone: "bad" },
  unclear: { text: "Unclear", tone: "meh" },
  missing: { text: "Left out", tone: "meh" },
};

function clock(seconds: number) {
  const s = Math.max(0, seconds);
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

/** What a slot is about, in the player's words (never the answer). */
function labelFor(slot: string, card: Card | null) {
  if (slot === "derived:at_incident") return `where you were at ${card?.incident_time ?? "the time it happened"}`;
  if (slot === "derived:duration") return "how long you stayed";
  if (slot === "probe") return "how you are speaking";
  return card?.facts.find((f) => f.id === slot)?.label ?? slot;
}

function useNow(active: boolean) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(() => setNow(Date.now()), 500);
    return () => window.clearInterval(id);
  }, [active]);
  return now;
}

function Stamp({ verdict }: { verdict: Entry["verdict"] }) {
  const s = VERDICT_STAMP[verdict];
  return <span className={`stamp stamp--${s.tone}`}>{s.text}</span>;
}

function TellsPanel({ tells }: { tells: Tells }) {
  return (
    <div className="tells" aria-label="Tells measured from what you said">
      <div className="tells__row">
        <span className={`chip ${tells.hedges ? "chip--warn" : ""}`}><b>{tells.hedges}</b> hedges</span>
        <span className={`chip ${tells.fillers ? "chip--warn" : ""}`}><b>{tells.fillers}</b> ums and uhs</span>
        <span className={`chip ${tells.restarts ? "chip--warn" : ""}`}><b>{tells.restarts}</b> restarts</span>
        {tells.wpm !== null && <span className="chip"><b>{tells.wpm}</b> words a minute</span>}
        <span className={`chip ${tells.talkovers ? "chip--warn" : ""}`}><b>{tells.talkovers}</b> times you talked over her</span>
      </div>
      <small>Counted from your words, not guessed.</small>
    </div>
  );
}

function ExhibitCard({ exhibit }: { exhibit: Exhibit }) {
  return (
    <figure className="exhibit" aria-live="polite" key={exhibit.text}>
      <figcaption>{exhibit.kind}</figcaption>
      <p>{exhibit.text}</p>
    </figure>
  );
}

function ProblemPanel({ problem, onRetry, onNoCamera }: { problem: Problem; onRetry: () => void; onNoCamera: () => void }) {
  const [left, setLeft] = useState(problem.waitSeconds ?? 0);
  useEffect(() => {
    setLeft(problem.waitSeconds ?? 0);
    if (!problem.waitSeconds) return;
    const id = window.setInterval(() => setLeft((n) => Math.max(0, n - 1)), 1000);
    return () => window.clearInterval(id);
  }, [problem]);
  return (
    <div className="panel" role="alert">
      <h2 className="panel__title">{problem.title}</h2>
      <p>{problem.detail}</p>
      <div className="actions">
        {problem.retryable && (
          <button className="btn" onClick={onRetry} disabled={left > 0}>
            {left > 0 ? `Try again in ${left}s` : "Try again"}
          </button>
        )}
        {problem.noCamera && !CAMERA_REQUIRED && <button className="btn btn--quiet" onClick={onNoCamera}>Continue without camera</button>}
      </div>
    </div>
  );
}

function Rating({ label, note, rating, big = false }: { label: string; note?: string; rating: { score: number; word: string } | null; big?: boolean }) {
  if (!rating) return null;
  return (
    <div className={`rating ${big ? "rating--big" : ""} rating--${rating.score >= 7 ? "ok" : rating.score >= 4 ? "meh" : "bad"}`}>
      <div className="rating__top"><span>{label}</span><b>{rating.score.toFixed(1)}<small>/10</small></b></div>
      <div className="rating__bar" aria-hidden="true"><i style={{ width: `${rating.score * 10}%` }} /></div>
      <div className="rating__word">{rating.word}{note ? ` · ${note}` : ""}</div>
    </div>
  );
}

function ScorecardPanel({ card }: { card: Scorecard }) {
  const f = card.fillers;
  return (
    <section className="scorecard" aria-label="How you did">
      <Rating big label="How well you answered" rating={card.answers} />
      <div className="scorecard__grid">
        <Rating label="How compelling your story was" rating={card.story ?? null} note={card.story ? `${card.story.connectors ?? 0} sequence words, ${card.story.reasons ?? 0} reasons, ${card.story.vivid ?? 0} vivid details` : undefined} />
        <Rating label="Detail" rating={card.detail} note={card.detail ? `${card.detail.words_per_answer ?? "?"} words an answer, ${card.detail.volunteered} offered unasked` : undefined} />
        <Rating label="Ums, uhs and restarts" rating={f} note={f ? `${f.fillers ?? 0} fillers, ${f.restarts ?? 0} restarts` : undefined} />
        <Rating label="How convincing" rating={card.convincing} />
        <Rating label="Poker face" rating={card.face ?? null} note={card.face ? `${card.face.smiles ?? 0} smiles, ${card.face.brows ?? 0} raised brows, ${card.face.away ?? 0} turned away` : undefined} />
      </div>
      <p className="small">These count words and answers. They're a game rule, not a judgement of how anyone speaks.</p>
    </section>
  );
}

/** Your story against the record, one fact at a time. */
function Reveal({ card, evidence }: { card: Card; evidence: Entry[] }) {
  return (
    <section className="reveal" aria-label="Your story against the record">
      <h3 className="evidence-title">Your story against the record</h3>
      <ol>
        {card.facts.map((f, i) => {
          const e = evidence.find((x) => x.slot === f.id && x.kind === "ask");
          const tone = !e ? "none" : e.verdict === "matches" ? "ok" : e.verdict === "contradicts" ? "bad" : "meh";
          return (
            <li key={f.id} className={`reveal__row reveal__row--${tone}`} style={{ animationDelay: `${0.25 + i * 0.28}s` }}>
              <span className="reveal__record"><small>The record</small>{f.text}</span>
              <span className="reveal__said"><small>You</small>{e ? `“${e.quote}”` : "She never asked"}</span>
              <b aria-label={tone === "ok" ? "Matches" : tone === "bad" ? "Wrong" : tone === "meh" ? "Unclear" : "Not asked"}>{tone === "ok" ? "✓" : tone === "bad" ? "✗" : tone === "meh" ? "?" : "–"}</b>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

/** What gave you away: the tells we measured, and what she said she saw on your face. */
function GaveAway({ result, noticed }: { result: Result; noticed: string[] }) {
  const t = result.tells;
  const rows: string[] = [];
  for (const r of result.revisions) rows.push(`You changed ${r.label}: ${r.versions.join(" → ")}.`);
  for (const e of result.evidence) if (e.kind === "ask" && e.verdict === "contradicts") rows.push(`What you said about ${e.label} did not match the record.`);
  for (const e of result.evidence) if (e.kind === "trap" && e.verdict === "contradicts") rows.push(e.claim_true ? `You denied something true about ${e.label}.` : `You agreed with a bluff about ${e.label}.`);
  const f = result.face;
  if (f) {
    if (f.smiles >= 1) rows.push(`You smiled ${f.smiles} time${f.smiles === 1 ? "" : "s"} while giving wrong or off-story answers${f.tainted.length ? ` (${f.tainted.slice(0, 3).join(", ")})` : ""}, which gave you away.`);
    if (f.brows >= 1) rows.push(`You raised your eyebrows ${f.brows} time${f.brows === 1 ? "" : "s"} while giving wrong or off-story answers.`);
    if (f.tense >= 1) rows.push(`Your face tightened ${f.tense} time${f.tense === 1 ? "" : "s"} while giving wrong or off-story answers.`);
    if (f.away >= 1) rows.push(`You turned away from the camera ${f.away} time${f.away === 1 ? "" : "s"} (${f.away_s} seconds) while giving wrong or off-story answers.`);
  }
  if (result.hesitations && result.hesitations.count > 0) rows.push(`You took more than four seconds to start answering ${result.hesitations.count} time${result.hesitations.count === 1 ? "" : "s"}.`);
  if (t && t.hedges >= 2) rows.push(`You hedged ${t.hedges} times${Object.keys(t.hedge_terms).length ? ` (${Object.keys(t.hedge_terms).slice(0, 2).join(", ")})` : ""}.`);
  if (t && t.fillers + t.restarts >= 4) rows.push(`${t.fillers} ums and uhs and ${t.restarts} restarts.`);
  if (!rows.length && !noticed.length) return null;
  return (
    <section className="gave" aria-label="What gave you away">
      <h3 className="evidence-title">What gave you away</h3>
      {noticed.length > 0 && (
        <>
          <p className="small">What she said she saw on your face:</p>
          <ul>{noticed.map((n, i) => <li key={i} className="gave__face">“{n}”</li>)}</ul>
        </>
      )}
      {rows.length > 0 && <ul>{rows.map((r, i) => <li key={i}>{r}</li>)}</ul>}
    </section>
  );
}

function Verdict({ result, note, card, noticed, onAgain }: { result: Result | null; note: string | null; card: Card | null; noticed: string[]; onAgain: () => void }) {
  if (!result || result.score === null || !result.outcome) {
    return (
      <div className="panel">
        <h2 className="panel__title">No verdict</h2>
        <p>{note ?? "The game ended before there was anything to score."} Nothing was scored.</p>
        <div className="actions"><button className="btn" onClick={onAgain}>Play again</button></div>
      </div>
    );
  }
  const cleared = result.outcome === "cleared";
  const rows: [string, string][] = [
    ["Your evening, from memory", "recall"],
    ["Held up against exhibits and false claims", "pressure"],
    ["Kept your story the same", "consistency"],
    ["Reasoning questions", "followups"],
    ["Answers started within 4 seconds", "composure"],
  ];
  const shown = result.evidence.filter((e) => !(e.kind === "ask" && e.verdict === "matches"));
  return (
    <div className="panel panel--verdict">
      <div className={`verdict-stamp verdict-stamp--${cleared ? "ok" : "bad"}`} aria-label={`Verdict: ${result.outcome}`}>
        <span>{cleared ? "Cleared" : "Charged"}</span>
        <b>{result.score}</b>
      </div>
      {result.charge && <p className="charge">{cleared ? "Case dropped: " : "Charged with "}{result.charge}</p>}
      {result.rank && <p className="rank">Your title: <b>{result.rank}</b></p>}
      <p className="verdict-line">{result.statement}</p>
      {result.summary && <p className="verdict-summary">{result.summary}</p>}
      {card && <Reveal card={card} evidence={result.evidence} />}
      <GaveAway result={result} noticed={noticed} />
      <ScorecardPanel card={result.scorecard} />
      {(result.moments?.best || result.moments?.worst) && (
        <div className="moments">
          {result.moments.best && <p><b>Your best moment</b> · {result.moments.best.label}: <q>{result.moments.best.quote}</q></p>}
          {result.moments.worst && <p><b>Your worst moment</b> · {result.moments.worst.label}: <q>{result.moments.worst.quote}</q></p>}
        </div>
      )}
      {result.revisions.length > 0 && (
        <ul className="changes">
          {result.revisions.map((r) => <li key={r.label}><b>{r.label}:</b> {r.versions.join(" → ")}</li>)}
        </ul>
      )}
      <p className="small">{result.pass_score} or higher clears you. You scored {result.score}.</p>
      {note && <p className="note">{note} This score covers only what was logged.</p>}
      {result.highlights.length > 0 && <ul className="highlights">{result.highlights.map((h, i) => <li key={i}>{h}</li>)}</ul>}
      <ul className="parts">
        {rows.map(([name, key]) => {
          const p = result.parts[key];
          return p && p.of > 0 ? <li key={key}><span>{name}</span><b>{Math.round(p.right)} of {p.of}</b></li> : null;
        })}
      </ul>
      {result.tells && <TellsPanel tells={result.tells} />}
      {shown.length > 0 && <h3 className="evidence-title">What went on the record against you</h3>}
      <ol className="evidence">
        {shown.map((e, i) => (
          <li key={i}>
            <div><span className="tag__label">{e.label}</span><Stamp verdict={e.verdict} /></div>
            {e.shown && <small className="shown">Shown: {e.shown}</small>}
            <q>{e.quote}</q>
            {e.latency_ms !== null && e.latency_ms > 4000 && <small className="slow">Took {(e.latency_ms / 1000).toFixed(1)} s to start answering.</small>}
          </li>
        ))}
      </ol>
      <div className="actions"><button className="btn" onClick={onAgain}>Play again</button></div>
    </div>
  );
}

/** The table in front of the glass: recorder, case folder, a cup gone cold. */
function Table({ recording }: { recording: boolean }) {
  return (
    <div className="table" aria-hidden="true">
      <svg viewBox="0 0 640 70" preserveAspectRatio="xMidYMax meet">
        <g className="recorder">
          <rect x="40" y="26" width="92" height="34" rx="4" />
          <circle cx="68" cy="43" r="9" className="reel" /><circle cx="104" cy="43" r="9" className="reel" />
          <circle cx="118" cy="33" r="3" className={recording ? "rec rec--on" : "rec"} />
        </g>
        <g className="folder"><rect x="270" y="30" width="110" height="30" rx="2" /><rect x="270" y="24" width="44" height="8" rx="2" /></g>
        <g className="cup"><path d="M520 34h34l-4 24h-26z" /><path d="M554 40h8a6 6 0 0 1 0 12h-9" fill="none" /></g>
      </svg>
    </div>
  );
}

export function App() {
  const g = useGame();
  const [commit, setCommit] = useState<string>("");
  const seated = g.phase === "interview" || g.phase === "verdict";
  const inRoom = g.phase === "briefing" || g.phase === "interview" || g.phase === "verdict";
  const now = useNow(g.phase === "interview");
  useEffect(() => {
    if (g.phase === "briefing") void import("./Whiteboard"); // fetch the whiteboard while they memorize the card
  }, [g.phase]);
  useEffect(() => {
    fetch("/api/version").then((r) => r.json()).then((d) => setCommit(String(d.commit ?? ""))).catch(() => undefined);
  }, []);

  const roomRef = useRef<HTMLDivElement>(null);
  const [slam, setSlam] = useState<{ id: number; tone: "ok" | "bad" | "meh"; text: string }>({ id: 0, tone: "meh", text: "" });
  const seen = useRef(0);
  const nEntries = g.board?.entries.length ?? 0;
  useEffect(() => {
    if (g.phase === "idle") seen.current = 0;
    if (nEntries > seen.current && g.board) {
      const e = g.board.entries[nEntries - 1];
      if (e.kind !== "ask" || e.verdict !== "matches") {
        const s = VERDICT_STAMP[e.verdict];
        const own = e.shown?.startsWith("Earlier you said");
        const text = own ? (e.verdict === "matches" ? "You stood by it" : "You backed down") : e.kind === "trap" ? (e.claim_true ? "She was telling the truth" : "She was bluffing") : s.text;
        sfx.stamp(s.tone as "ok" | "bad" | "meh");
        setSlam((p) => ({ id: p.id + 1, tone: s.tone as "ok" | "bad" | "meh", text }));
      }
    }
    seen.current = nEntries;
  }, [nEntries, g.board, g.phase]);
  useEffect(() => {
    if (g.phase !== "interview" && g.phase !== "verdict") return;
    g.attachSelf();
  }, [g.phase, g.attachSelf]);
  // The lamp breathes with her voice and sinks when she is waiting on you.
  useEffect(() => {
    let raf = 0;
    const loop = () => {
      raf = requestAnimationFrame(loop);
      const el = roomRef.current;
      if (!el) return;
      const w = g.fx.current.waitSince;
      const hush = g.fx.current.hold || (w !== null && g.phase === "interview" && performance.now() - w > 3000) ? 1 : 0;
      el.style.setProperty("--voice", g.fx.current.avatar().toFixed(2));
      el.style.setProperty("--hush", String(hush));
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [g.fx, g.phase]);

  // The rapid-fire panel stays on screen for the whole round (so it never flashes in and out). Inside it, the countdown
  // starts a moment after she finishes asking and stops as soon as you start to answer.
  const [rapid, setRapid] = useState<{ slot: string; key: number } | null>(null);
  const pendingSlot = g.board?.pending?.rapid ? g.board.pending.slot : null;
  const askedRapid = useRef<string | null>(null);
  const rapidSeen = useRef<string[]>([]);
  if (pendingSlot && !rapidSeen.current.includes(pendingSlot)) rapidSeen.current = [...rapidSeen.current, pendingSlot];
  if (g.phase !== "interview" && rapidSeen.current.length) rapidSeen.current = [];
  useEffect(() => {
    if (!pendingSlot) {
      setRapid(null);
      askedRapid.current = null;
      return;
    }
    if (g.speaking === "avatar") {
      askedRapid.current = pendingSlot;
      setRapid(null);
      return;
    }
    if (g.speaking === "user") {
      askedRapid.current = null;
      setRapid(null);
      return;
    }
    if (askedRapid.current !== pendingSlot) return;
    const id = window.setTimeout(() => {
      askedRapid.current = null;
      setRapid({ slot: pendingSlot, key: Date.now() });
    }, 700);
    return () => window.clearTimeout(id);
  }, [pendingSlot, g.speaking]);

  const elapsed = g.pressedAt ? Math.floor((now - g.pressedAt) / 1000) : 0; // from pressing Start, like the brief's clock
  const left = Math.max(0, Math.round(CUTOFF_MS / 1000) - elapsed);
  const pending = g.board?.pending ?? null;
  const entries = g.board?.entries ?? [];
  const asked = entries.filter((e) => e.kind === "ask");
  const hard = entries.filter((e) => e.kind !== "ask");
  const [sound, setSound] = useState(true);
  const [step, setStep] = useState<"welcome" | "brief">("welcome");
  const [showRules, setShowRules] = useState(false);
  useEffect(() => setMuted(!sound), [sound]);
  useEffect(() => {
    if (g.phase === "briefing") initSound();
    if (g.phase === "interview") sfx.record();
    if (g.phase !== "interview") sfx.tension(null);
    if (g.phase === "verdict" && g.result?.outcome) sfx.verdict(g.result.outcome === "cleared");
  }, [g.phase, g.result?.outcome]);
  const level = suspicion(entries, 0) / 100;
  useEffect(() => {
    if (g.phase === "interview") sfx.tension(level);
  }, [level, g.phase]);

  useEffect(() => {
    if (g.phase === "interview" && left <= 60 && left > 0) sfx.tick(left <= 15);
  }, [left, g.phase]);

  const status =
    g.phase === "briefing" && !g.cardVisible ? "Taking her seat…" :
    g.phase === "interview" ? (!g.introDone ? "Introducing herself…" : g.holding ? "Letting it sit…" : g.speaking === "avatar" ? "Speaking" : g.speaking === "user" ? "Listening" : "Waiting on you") :
    g.phase === "verdict" ? "Passing sentence" : "";

  return (
    <div ref={roomRef} className={`room ${g.exhibit ? "room--tense" : ""} ${g.result?.outcome ? `room--${g.result.outcome}` : ""}`}>
      <div className="ceiling" aria-hidden="true">
        <div className="fixture" />
        <div className="cone" />
      </div>
      {g.exhibit && <div className="flash" key={g.exhibit.text} aria-hidden="true" />}

      <header className="plaque">
        <div>
          <span className="plaque__eyebrow">Interview room 3</span>
          <h1>The Perfect Alibi</h1>
        </div>
        <div className="plaque__right">
          <button className="btn btn--quiet" aria-pressed={!sound} onClick={() => { initSound(); setSound((v) => !v); }}>{sound ? "Sound on" : "Sound off"}</button>
          {inRoom && <span className="rec"><i className={g.phase === "interview" ? "on" : ""} />REC</span>}
          {g.phase === "interview" && (
            <span className={`clock ${left <= 60 ? "clock--low" : ""}`} aria-label="Time left before she has to leave">
              <small>She leaves in</small> {clock(left)}
            </span>
          )}
          {(g.phase === "interview" || g.phase === "briefing") && <button className="btn btn--quiet" onClick={() => void g.hangUp()}>Walk out</button>}
        </div>
      </header>

      <main className="scene">
        <section className="mirror" aria-label="Detective Mira behind the glass">
          <div className="mirror__frame">
            <video ref={g.videoRef} autoPlay playsInline className={seated && !g.callEnded ? "on" : ""} />
            <audio ref={g.audioRef} autoPlay />
            <div className="mirror__glare" aria-hidden="true" />
            {seated && <div className="mirror__voice"><Waveform read={() => g.fx.current.avatar()} color="#f3d58b" label="Detective Mira's voice" /></div>}
            <Slam id={slam.id} tone={slam.tone} text={slam.text} />
            {(g.callEnded || g.phase === "ended") && <div className="mirror__empty"><span>Mira has left the room.</span><small>The interview is over.</small></div>}
            {!seated && !g.callEnded && g.phase !== "ended" && (
              <div className="mirror__empty"><span>The glass is dark.</span><small>{g.phase === "briefing" ? "Detective Mira is on her way in. Learn your evening." : "Someone is on the other side."}</small></div>
            )}
            {g.notice && <div className="mirror__notice" role="status">{g.notice}</div>}
          </div>
          <div className="plate"><span>Det. Mira</span><small>{status || "AI character"}</small></div>
          {inRoom && (
            <div className="monitors">
              <div className="monitors__left">
                <SuspectFeed videoRef={g.selfRef} cameraOn={g.cameraOn} />
                {g.phase === "interview" && <FaceGauge live={g.faceLive} events={g.faceEvents} cameraOn={g.cameraOn} labelFor={(slot) => g.card?.facts.find((f) => f.id === slot)?.label ?? slot} />}
              </div>
              <div className="monitors__right">
                <Polygraph fxRef={g.fx} active={g.phase === "interview"} />
                <div className="yourvoice"><span>Your voice</span><Waveform read={() => g.fx.current.user()} color="#9ad7ff" label="Your microphone level" /></div>
              </div>
            </div>
          )}
          {g.phase === "interview" && g.liveText && <p className="wire" aria-label="What the microphone is picking up">▸ {g.liveText}</p>}
        </section>

        <section className="cork" aria-live="polite">
          {g.phase === "idle" && step === "welcome" && (
            <div className="panel cover cover--welcome">
              <p className="stampline">Welcome · Interview room 3</p>
              <h2 className="hero">The Perfect Alibi</h2>
              <p className="hero__tag">Become the perfect criminal.</p>
              <p className="hero__line">Five minutes. One detective. A story you have to sell.</p>
              <div className="actions"><button className="btn" onClick={() => setStep("brief")}>Begin</button></div>
            </div>
          )}

          {g.phase === "idle" && step === "brief" && (
            <div className="panel cover">
              <p className="stampline">The case</p>
              <h2 className="panel__title">You are the prime suspect.</h2>
              <p>Something small and silly has gone missing. You get {CARD_MS / 1000} seconds to learn your alibi, then Detective Mira, an AI character with a face, a voice and a very low opinion of you, questions you out loud. Keep your story straight and walk out a free person. About five minutes.</p>
              <p className="small">
                <button className="linklike" aria-expanded={showRules} onClick={() => setShowRules((v) => !v)}>{showRules ? "Hide the rules" : "Read the rules"}</button>
              </p>
              {showRules && (
                <ul className="rules">
                  <li>Answer fast, in your own words: about 20 seconds is plenty. She has another meeting at the five-minute mark.</li>
                  <li>Get something wrong and she puts the record in front of you. Some of her claims are true, some are bluffs.</li>
                  <li>Change your story and she quotes you back to yourself.</li>
                  <li>Ums, long pauses and hedging are counted.</li>
                  <li>You're scored on how well you answered, your detail, how compelling your story was, and how convincing you were. 85 or more and you walk.</li>
                </ul>
              )}
              <p className="small">Needs your microphone. Your camera is optional, but she may comment on what she sees, or on what she can't.</p>
              <DeviceCheck onStart={(camera) => void g.start({ camera })} />
              <p className="small"><button className="linklike" onClick={() => setStep("welcome")}>Back</button></p>
            </div>
          )}

          {g.phase === "briefing" && g.cardVisible && g.card && (
            <div className="panel dossier">
              <h2 className="panel__title">{g.card.title}</h2>
              <p className="small">Learn your evening. It all happened around {g.card.incident_time}: {g.card.blurb}. You have {CARD_MS / 1000} seconds. The card disappears, and then she starts asking.</p>
              <ul className="facts">{g.card.facts.map((f) => <li key={f.id}>{f.text}</li>)}</ul>
              <div className="bar-time" aria-hidden="true"><i style={{ animationDuration: `${CARD_MS}ms` }} /></div>
              <div className="actions"><button className="btn" onClick={g.cardReady}>I've got it</button></div>
            </div>
          )}

          {g.phase === "briefing" && !g.cardVisible && (
            <div className="panel"><h2 className="panel__title">The card is gone.</h2><p>Waiting for Detective Mira to take her seat.</p></div>
          )}

          {g.phase === "interview" && g.card && (
            <div className="board">
              <Gauge value={suspicion(entries, 0)} />
              {pendingSlot && (
                <div className="rapid" role="timer" aria-label="Rapid fire: answer in a word or two">
                  <div className="rapid__top"><b>One-word answers</b><span>{Math.min(3, rapidSeen.current.length)} of 3</span></div>
                  <div className="rapid__bar">{rapid && rapid.slot === pendingSlot ? <i key={rapid.key} /> : <i className="rapid__idle" />}</div>
                  <small>{g.speaking === "avatar" ? "Listen…" : g.speaking === "user" ? "Go on…" : rapid && rapid.slot === pendingSlot ? "Answer now" : "Get ready"}</small>
                </div>
              )}
              <Fallback fallback={<Sketch card={g.card} pins={g.heard} statement={asked} />}>
                <Suspense fallback={<Sketch card={g.card} pins={g.heard} statement={asked} />}>
                  <Whiteboard card={g.card} pins={g.heard} statement={asked} answered={hard} exhibit={g.exhibit} exhibitSlot={pending?.slot ?? null} />
                </Suspense>
              </Fallback>
              <Timeline card={g.card} pins={g.heard} statement={asked} exhibit={g.exhibit} exhibitSlot={pending?.slot ?? null} answered={hard} />
              {g.exhibit ? (
                <ExhibitCard exhibit={g.exhibit} />
              ) : pending ? (
                <div className="tag tag--pending">
                  <span className="tag__label">{labelFor(pending.slot, g.card)}</span>
                  <span className="tag__wait">she's asking…</span>
                </div>
              ) : <p className="small">She's weighing what you said.</p>}
              <div className="cards">
                {[...entries].reverse().map((e, i) => (
                  <div className="tag" key={`${e.slot}-${i}`}>
                    <div className="tag__row"><span className="tag__label">{e.label}</span><Stamp verdict={e.verdict} />{e.kind === "trap" && <span className="chip">{e.shown?.startsWith("Earlier you said") ? "your words" : e.claim_true ? "true claim" : "bluff"}</span>}</div>
                    {e.shown && <small className="shown">Shown: {e.shown}</small>}
                    <q>{e.quote}</q>
                  </div>
                ))}
              </div>
            </div>
          )}

          {(g.phase === "verdict" || g.phase === "ended") && <Verdict result={g.result} note={g.endNote} card={g.card} noticed={g.noticed} onAgain={() => void g.start()} />}

          {g.phase === "error" && g.problem && (
            <ProblemPanel problem={g.problem} onRetry={() => void g.start()} onNoCamera={() => void g.start({ camera: false })} />
          )}
        </section>
      </main>

      <Table recording={g.phase === "interview"} />
      <footer className="foot">
        <span>An AI character plays the detective. Nothing here is real.</span>
        {commit && <span>build {commit}</span>}
      </footer>
    </div>
  );
}
