import { Component, Suspense, lazy, useEffect, useRef, useState, type ReactNode } from "react";
import { CARD_MS, useGame } from "./useGame";
import type { Card, Entry, Exhibit, Problem, Result, Scorecard, Tells } from "./api";
import { Timeline } from "./Timeline";
import { Sketch } from "./Sketch";
import { Gauge, Polygraph, Slam, SuspectFeed, Waveform } from "./Visuals";
import { suspicion } from "./fx";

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
        {problem.noCamera && <button className="btn btn--quiet" onClick={onNoCamera}>Continue without camera</button>}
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
        <Rating label="Detail" rating={card.detail} note={card.detail ? `${card.detail.words_per_answer ?? "?"} words an answer, ${card.detail.volunteered} offered unasked` : undefined} />
        <Rating label="Ums, uhs and restarts" rating={f} note={f ? `${f.fillers ?? 0} fillers, ${f.restarts ?? 0} restarts` : undefined} />
        <Rating label="How convincing" rating={card.convincing} />
      </div>
      <p className="small">These count words and answers. They're a game rule, not a judgement of how anyone speaks.</p>
    </section>
  );
}

function Verdict({ result, note, onAgain }: { result: Result | null; note: string | null; onAgain: () => void }) {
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
        const text = e.kind === "trap" ? (e.claim_true ? "She was telling the truth" : "She was bluffing") : s.text;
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
      const hush = w !== null && g.phase === "interview" && performance.now() - w > 3000 ? 1 : 0;
      el.style.setProperty("--voice", g.fx.current.avatar().toFixed(2));
      el.style.setProperty("--hush", String(hush));
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [g.fx, g.phase]);

  const [rapid, setRapid] = useState<{ slot: string; key: number } | null>(null);
  const spoke = useRef<string | null>(null);
  const pendingSlot = g.board?.pending?.rapid ? g.board.pending.slot : null;
  useEffect(() => {
    if (!pendingSlot) {
      setRapid(null);
      spoke.current = null;
      return;
    }
    if (g.speaking === "avatar") spoke.current = pendingSlot;
    else if (spoke.current === pendingSlot && g.speaking === null) {
      spoke.current = null;
      setRapid({ slot: pendingSlot, key: Date.now() });
    }
  }, [pendingSlot, g.speaking]);

  const elapsed = g.startedAt ? Math.floor((now - g.startedAt) / 1000) : 0;
  const pending = g.board?.pending ?? null;
  const entries = g.board?.entries ?? [];
  const asked = entries.filter((e) => e.kind === "ask");
  const hard = entries.filter((e) => e.kind !== "ask");

  const status =
    g.phase === "briefing" && !g.cardVisible ? "Taking her seat…" :
    g.phase === "interview" ? (g.speaking === "avatar" ? "Speaking" : g.speaking === "user" ? "Listening" : "Waiting on you") :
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
          {inRoom && <span className="rec"><i className={g.phase === "interview" ? "on" : ""} />REC</span>}
          {g.phase === "interview" && (
            <span className={`clock ${elapsed >= 240 ? "clock--low" : ""}`} aria-label={elapsed <= 300 ? "Time left in custody" : "Overtime"}>
              <small>{elapsed <= 300 ? "Custody clock" : "Overtime"}</small> {elapsed <= 300 ? clock(300 - elapsed) : `+${clock(elapsed - 300)}`}
            </span>
          )}
          {(g.phase === "interview" || g.phase === "briefing") && <button className="btn btn--quiet" onClick={() => void g.hangUp()}>Walk out</button>}
        </div>
      </header>

      <main className="scene">
        <section className="mirror" aria-label="Detective Mira behind the glass">
          <div className="mirror__frame">
            <video ref={g.videoRef} autoPlay playsInline className={seated ? "on" : ""} />
            <audio ref={g.audioRef} autoPlay />
            <div className="mirror__glare" aria-hidden="true" />
            {seated && <div className="mirror__voice"><Waveform read={() => g.fx.current.avatar()} color="#f3d58b" label="Detective Mira's voice" /></div>}
            <Slam id={slam.id} tone={slam.tone} text={slam.text} />
            {!seated && (
              <div className="mirror__empty"><span>The glass is dark.</span><small>{g.phase === "briefing" ? "Detective Mira is on her way in. Learn your evening." : "Someone is on the other side."}</small></div>
            )}
            {g.notice && <div className="mirror__notice" role="status">{g.notice}</div>}
          </div>
          <div className="plate"><span>Det. Mira</span><small>{status || "AI character"}</small></div>
          {inRoom && (
            <div className="monitors">
              <SuspectFeed videoRef={g.selfRef} cameraOn={g.cameraOn} />
              <div className="monitors__right">
                <Polygraph fxRef={g.fx} active={g.phase === "interview"} />
                <div className="yourvoice"><span>Your voice</span><Waveform read={() => g.fx.current.user()} color="#9ad7ff" label="Your microphone level" /></div>
              </div>
            </div>
          )}
          {g.phase === "interview" && g.liveText && <p className="wire" aria-label="What the microphone is picking up">▸ {g.liveText}</p>}
        </section>

        <section className="cork" aria-live="polite">
          {g.phase === "idle" && (
            <div className="panel cover">
              <p className="stampline">Confidential · Interview room 3</p>
              <h2 className="panel__title">Something small has gone missing, and you were the last one seen nearby.</h2>
              <p>You have an alibi. You'll get {CARD_MS / 1000} seconds to learn it, and then Detective Mira will question you out loud. She leads, she doesn't let up, and she has the record in front of her.</p>
              <ul className="rules">
                <li>Answer fast, in your own words.</li>
                <li>Get something wrong and she puts the record in front of you.</li>
                <li>Change your story and she quotes you back to yourself.</li>
                <li>Ums, long pauses and hedging are counted.</li>
                <li>At the end you're scored on how well you answered, your detail, and how convincing you were. 85 or more and you walk.</li>
              </ul>
              <p className="small">Needs your microphone. Your camera is optional, and she may comment on what she sees. About five minutes.</p>
              <div className="actions"><button className="btn" onClick={() => void g.start()}>Take a seat</button></div>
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
              {rapid && pendingSlot === rapid.slot && g.speaking !== "user" && (
                <div className="rapid" key={rapid.key} role="timer" aria-label="Rapid fire: answer within four seconds"><b>Rapid fire</b><div><i /></div></div>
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
                    <div className="tag__row"><span className="tag__label">{e.label}</span><Stamp verdict={e.verdict} />{e.kind === "trap" && <span className="chip">{e.claim_true ? "true claim" : "bluff"}</span>}</div>
                    {e.shown && <small className="shown">Shown: {e.shown}</small>}
                    <q>{e.quote}</q>
                  </div>
                ))}
              </div>
            </div>
          )}

          {(g.phase === "verdict" || g.phase === "ended") && <Verdict result={g.result} note={g.endNote} onAgain={() => void g.start()} />}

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
