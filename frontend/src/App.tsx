import { useEffect, useState } from "react";
import { CARD_MS, useGame } from "./useGame";
import type { Card, Entry, Problem, Result } from "./api";

const VERDICT_STAMP: Record<Entry["verdict"], { text: string; tone: string }> = {
  matches: { text: "Confirmed", tone: "ok" },
  contradicts: { text: "Doesn't add up", tone: "bad" },
  unclear: { text: "Unclear", tone: "meh" },
  noted: { text: "On record", tone: "meh" },
};

function clock(seconds: number) {
  const s = Math.max(0, seconds);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** What the question on the table is about, in the player's words (never the answer). */
function labelFor(slot: string, card: Card | null) {
  if (slot.startsWith("detail:")) return slot.slice(7);
  if (slot.startsWith("volunteer:")) return "something you said unprompted";
  if (slot === "derived:at_incident") return `where you were at ${card?.incident_time ?? "the time it happened"}`;
  if (slot === "derived:duration") return "how long you stayed";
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
        {problem.noCamera && (
          <button className="btn btn--quiet" onClick={onNoCamera}>
            Continue without camera
          </button>
        )}
      </div>
    </div>
  );
}

function Verdict({ result, note, onAgain }: { result: Result | null; note: string | null; onAgain: () => void }) {
  if (!result || result.score === null || !result.outcome) {
    return (
      <div className="panel">
        <h2 className="panel__title">No verdict</h2>
        <p>{note ?? "The game ended before the detective logged any answers."} Nothing was scored.</p>
        <div className="actions"><button className="btn" onClick={onAgain}>Play again</button></div>
      </div>
    );
  }
  const cleared = result.outcome === "cleared";
  const rows: [string, string][] = [
    ["Memory", "memory"],
    ["Traps dodged", "traps"],
    ["Invented details kept straight", "details"],
    ["Answers started within 4 seconds", "composure"],
  ];
  return (
    <div className="panel panel--verdict">
      <div className={`verdict-stamp verdict-stamp--${cleared ? "ok" : "bad"}`} aria-label={`Verdict: ${result.outcome}`}>
        <span>{cleared ? "Cleared" : "Charged"}</span>
        <b>{result.score}</b>
      </div>
      <p className="verdict-line">{result.say}</p>
      <p className="small">{result.pass_score} or higher clears you. You scored {result.score}.</p>
      {note && <p className="note">{note} This score covers only what was logged.</p>}
      {result.highlights.length > 0 && (
        <ul className="highlights">{result.highlights.map((h, i) => <li key={i}>{h}</li>)}</ul>
      )}
      <ul className="parts">
        {rows.map(([name, key]) => {
          const p = result.parts[key];
          return p && p.of > 0 ? (
            <li key={key}><span>{name}</span><b>{p.right} of {p.of}</b></li>
          ) : null;
        })}
      </ul>
      <h3 className="evidence-title">The evidence</h3>
      <ol className="evidence">
        {result.evidence.map((e, i) => (
          <li key={i}>
            <div><span className="tag__label">{e.label}</span><Stamp verdict={e.verdict} /></div>
            <q>{e.quote}</q>
            {e.latency_ms !== null && e.latency_ms > 4000 && <small className="slow">Took {(e.latency_ms / 1000).toFixed(1)} s to start answering.</small>}
          </li>
        ))}
      </ol>
      <div className="actions"><button className="btn" onClick={onAgain}>Play again</button></div>
    </div>
  );
}

export function App() {
  const g = useGame();
  const [commit, setCommit] = useState<string>("");
  const live = g.phase === "live" || g.phase === "briefing" || g.phase === "verdict";
  const now = useNow(g.phase === "briefing" || g.phase === "live");
  const [briefStart, setBriefStart] = useState<number>(0);
  useEffect(() => {
    if (g.phase === "briefing") setBriefStart(Date.now());
  }, [g.phase]);

  useEffect(() => {
    fetch("/api/version").then((r) => r.json()).then((d) => setCommit(String(d.commit ?? ""))).catch(() => undefined);
  }, []);

  const elapsed = g.startedAt ? Math.floor((now - g.startedAt) / 1000) : 0;
  const cardLeft = Math.max(0, Math.ceil((CARD_MS - (now - briefStart)) / 1000));
  const pending = g.board?.pending ?? null;

  const status =
    g.phase === "briefing" && !g.cardVisible ? "Connecting to Detective Mira…" :
    g.phase === "live" ? (g.speaking === "avatar" ? "Mira is speaking" : g.speaking === "user" ? "You're speaking" : "Your move") : "";

  return (
    <div className="room">
      <div className="lamp" aria-hidden="true" />
      <header className="bar">
        <div className="bar__title">
          <span className="bar__eyebrow">Interview room 3</span>
          <h1>The Perfect Alibi</h1>
        </div>
        <div className="bar__right">
          {g.phase === "live" && <span className="clock" aria-label="Elapsed time">{clock(elapsed)}</span>}
          {(g.phase === "live" || g.phase === "briefing") && (
            <button className="btn btn--quiet" onClick={() => void g.hangUp()}>End game</button>
          )}
        </div>
      </header>

      <main className="stage">
        <section className="window" aria-label="Detective Mira">
          <div className="window__frame">
            <video ref={g.videoRef} autoPlay playsInline muted={false} className={live ? "on" : ""} />
            <audio ref={g.audioRef} autoPlay />
            {!live && (
              <div className="window__empty">
                <span>The window is dark.</span>
                <small>Detective Mira will be on the other side.</small>
              </div>
            )}
            {g.notice && <div className="window__notice" role="status">{g.notice}</div>}
          </div>
          <div className="plate"><span>Det. Mira</span><small>{status || "AI character"}</small></div>
        </section>

        <section className="file" aria-live="polite">
          <div className="file__tab">Case file</div>
          <div className="file__body">
            {g.phase === "idle" && (
              <div className="panel">
                <h2 className="panel__title">You have an alibi to keep.</h2>
                <p>You'll get a made-up evening to memorize for {CARD_MS / 1000} seconds. Then Detective Mira questions you out loud. Answer in your own words, and keep your story straight.</p>
                <ul className="rules">
                  <li>Contradict your card or yourself, and it goes on the record.</li>
                  <li>Take more than 4 seconds to start an answer, and the detective notices.</li>
                  <li>Score 85 or more and you walk. Below that, you're charged.</li>
                </ul>
                <p className="small">Needs your microphone and camera. A game takes about five minutes.</p>
                <div className="actions"><button className="btn" onClick={() => void g.start()}>Start</button></div>
              </div>
            )}

            {g.phase === "briefing" && g.cardVisible && g.card && (
              <div className="panel dossier">
                <div className="dossier__head">
                  <h2 className="panel__title">{g.card.title}</h2>
                  <span className="countdown" aria-label={`${cardLeft} seconds left`}>{cardLeft}s</span>
                </div>
                <p className="small">Memorize your evening. It all happened at {g.card.incident_time}: {g.card.blurb}. This card disappears.</p>
                <ul className="facts">{g.card.facts.map((f) => <li key={f.id}>{f.text}</li>)}</ul>
                <div className="bar-time" aria-hidden="true"><i style={{ animationDuration: `${CARD_MS}ms` }} /></div>
              </div>
            )}

            {g.phase === "briefing" && !g.cardVisible && (
              <div className="panel"><h2 className="panel__title">The card is gone.</h2><p>Waiting for Detective Mira to take her seat.</p></div>
            )}

            {g.phase === "live" && (
              <div className="board">
                <h2 className="panel__title">{g.card?.title}</h2>
                {pending && (
                  <div className="tag tag--pending">
                    <span className="tag__label">{labelFor(pending.slot, g.card)}</span>
                    <span className="tag__wait">on the table…</span>
                  </div>
                )}
                {[...(g.board?.entries ?? [])].reverse().map((e, i) => (
                  <div className="tag" key={`${e.slot}-${i}`}>
                    <div className="tag__row"><span className="tag__label">{e.label}</span><Stamp verdict={e.verdict} /></div>
                    <q>{e.quote}</q>
                  </div>
                ))}
                {!pending && !(g.board?.entries.length) && <p className="small">The detective is about to begin.</p>}
              </div>
            )}

            {(g.phase === "verdict" || g.phase === "ended") && (
              <Verdict result={g.result} note={g.endNote} onAgain={() => void g.start()} />
            )}

            {g.phase === "error" && g.problem && (
              <ProblemPanel problem={g.problem} onRetry={() => void g.start()} onNoCamera={() => void g.start({ camera: false })} />
            )}
          </div>
        </section>
      </main>

      <footer className="foot">
        <span>An AI character plays the detective. Nothing here is real.</span>
        {commit && <span>build {commit}</span>}
      </footer>
    </div>
  );
}
