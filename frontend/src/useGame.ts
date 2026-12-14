import { useCallback, useEffect, useRef, useState } from "react";
import { createNuanceConversation, type ToolCall } from "@nuancelabs/js-sdk";
import { nextLine, retryWhileOffline, type LineEvent } from "./resilience";
import { createFaceTracker, type FaceEvent, type FaceLive } from "./face";
import { audioContext, makeMeter, newFx, TELL_WORDS, type Fx, type Meter } from "./fx";
import { api, explain, type Board, type Card, type Exhibit, type Pin, type Problem, type Result, type Tells } from "./api";

type Conversation = ReturnType<typeof createNuanceConversation>;
export type Phase = "idle" | "briefing" | "interview" | "verdict" | "ended" | "error";

/**
 * How the interview runs (one controller, not two):
 *
 *   she asks -> the guest answers -> SHE calls log_answer first -> the tool result
 *   is her next move plus everything established so far -> she says it.
 *
 * The page does not steer her turns. It keeps the board and the trace, prods a
 * silent guest, and steps in only if she fails to report (nudge, then fall back to
 * the listener) so the game can never stall.
 */

/** How long they get to learn their evening, counted from pressing Start (they can end it sooner). */
export const CARD_MS = 30_000;
const PROD_AFTER_MS = 7_000; // she asked, you said nothing
/** The hard stop, counted from pressing Start: she cuts in so that the goodbye lands before 5:00. */
export const CUTOFF_MS = 280_000;
const SILENCE_MS = 3_500; // how long she lets a silence sit after you slip
const RAPID_PROD_MS = 6_000; // ...and in the rapid-fire round she loses patience a little sooner
const NUDGE_AFTER_MS = 5_000; // you answered but she hasn't reported it
const HEAR_EVERY_MS = 1_000;
const SPEECH_GUARD_MS = 6_000; // an instruction we sent that she never started speaking
const TRACE_EVERY_MS = 2_000;
const GREETING = /^\W*(yeah|yes|yep|yup|hello|hi|hey|okay|ok|sure|alright|right|hm+|uh[- ]?huh|good evening|hi there)\W*$/i;

type Stage = "waiting" | "interview" | "wrapping" | "done";
type TraceEvent = { t: number; k: string; d: Record<string, unknown> };

/** Everything that belongs to one conversation, so a stale one can't touch the UI. */
type Run = {
  conv: Conversation;
  gameId: string;
  prompts: { opening: string; intro: string; question: string; prod: string };
  mood: string;
  cameraOn: boolean;
  stage: Stage;
  presented: boolean;
  started: boolean;
  cardDone: boolean;
  finished: boolean;
  avatarSpeaking: boolean;
  avatarStoppedAt: number | null;
  userStartedAt: number | null;
  userSegStart: number | null;
  userSpoke: boolean; // has the guest said anything since her last question?
  speechMs: number;
  talkovers: number;
  allText: string;
  turnWords: number[]; // words in each of the guest's answers, for the detail rating
  heardText: string;
  pendingKind: string | null;
  pendingSlot: string | null;
  nudges: number;
  prods: number;
  logged: number; // answers the engine has taken so far
  pendingRapid: boolean; // the open question is in the rapid-fire round
  verdictHeard: boolean; // she has started speaking the verdict
  closing: boolean; // we are hanging up after the goodbye
  verdictAt: number | null;
  verdictText: string;
  verdictResends: number;
  reacted: Record<string, number>; // when she last reacted to each kind of event
  hiddenAt: number | null;
  walkedOut: boolean;
  silences: number; // dramatic pauses used so far
  labels: Record<string, string>; // slot -> what it is about, for her remarks about your face
  face: ReturnType<typeof createFaceTracker> | null;
  faceComments: number;
  offline: boolean; // the line to Nuance (or the internet) is down right now
  openSay: string; // the question she is waiting on, so it can be asked again after a drop
  needsReask: boolean;
  facePresent: boolean | null; // what our own face reader says right now (null = it cannot tell), so she never guesses about framing
  faceBySlot: Record<string, string[]>; // expression events measured while each question was being answered
  introDone: boolean; // she has said who she is (the flag the rest of the interview waits on)
  introTries: number;
  // one instruction at a time: she must finish one before we send the next
  speechPending: boolean;
  queued: string | null;
  beatBusy: boolean;
  // trace
  t0: number;
  events: TraceEvent[];
  outText: string;
  inText: string;
  timers: Record<string, number | undefined>;
};

const END_COPY: Record<string, string> = {
  "time-limit": "The call hit its time limit. Here is what was scored up to that point.",
  "policy-violation": "The call was ended by a safety check.",
  "age-check": "The call was ended by an age check.",
  refused: "Nuance couldn't start the call.",
  "connection-lost": "The connection dropped, so the call ended. Here is what was scored up to that point. Press Play again to start a fresh game.",
  ended: "The call ended early. Here is what was scored up to that point. Press Play again to start a fresh game.",
};

export function useGame() {
  const videoRef = useRef<HTMLVideoElement>(null);
  const audioRef = useRef<HTMLAudioElement>(null);
  const run = useRef<Run | null>(null);
  const selfRef = useRef<HTMLVideoElement>(null);
  const fx = useRef<Fx>(newFx());
  const audio = useRef<{ ctx: AudioContext | null; avatar: Meter | null; user: Meter | null }>({ ctx: null, avatar: null, user: null });
  const [cameraOn, setCameraOn] = useState(false);
  const [callEnded, setCallEnded] = useState(false);
  const [holding, setHolding] = useState(false);
  const [introDone, setIntroDone] = useState(false);
  const [noticed, setNoticed] = useState<string[]>([]);
  const [faceLive, setFaceLive] = useState<FaceLive | null>(null);
  const [faceEvents, setFaceEvents] = useState<FaceEvent[]>([]);
  const [pressedAt, setPressedAt] = useState<number | null>(null);

  const [phase, setPhase] = useState<Phase>("idle");
  const [card, setCard] = useState<Card | null>(null);
  const [cardVisible, setCardVisible] = useState(false);
  const [board, setBoard] = useState<Board | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [speaking, setSpeaking] = useState<"user" | "avatar" | null>(null);
  const [endNote, setEndNote] = useState<string | null>(null);
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [exhibit, setExhibit] = useState<Exhibit | null>(null);
  const [tells, setTells] = useState<Tells | null>(null);
  const [hedgeTerms, setHedgeTerms] = useState<string[]>([]);
  const [heard, setHeard] = useState<Pin[]>([]);
  const [liveText, setLiveText] = useState("");

  /** Hook the live visuals to the call: your own camera on the monitor, and a meter on each voice. */
  const wireMedia = useCallback((r: Run) => {
    const user = r.conv.user;
    setCameraOn(Boolean(user.isVideoEnabled));
    if (selfRef.current && user.videoTrack) user.videoTrack.attach(selfRef.current);
    const a = audio.current;
    a.ctx ??= audioContext();
    if (!a.ctx) return;
    if (a.ctx.state === "suspended") void a.ctx.resume().catch(() => undefined);
    if (!a.avatar) {
      a.avatar = makeMeter(a.ctx, r.conv.avatar.audioTrack?.mediaStreamTrack);
      if (a.avatar) fx.current.avatar = a.avatar.level;
    }
    if (!a.user) {
      a.user = makeMeter(a.ctx, user.audioTrack?.mediaStreamTrack);
      if (a.user) fx.current.user = a.user.level;
    }
  }, []);
  const attachSelf = useCallback(() => {
    const r = run.current;
    if (r && selfRef.current && r.conv.user.videoTrack) r.conv.user.videoTrack.attach(selfRef.current);
  }, []);

  const isCurrent = (r: Run) => run.current === r;
  const clearTimer = (r: Run, name: string) => {
    if (r.timers[name] !== undefined) window.clearTimeout(r.timers[name]);
    r.timers[name] = undefined;
  };
  const setTimer = (r: Run, name: string, ms: number, fn: () => void) => {
    clearTimer(r, name);
    r.timers[name] = window.setTimeout(() => isCurrent(r) && fn(), ms);
  };
  const clearAll = (r: Run) => Object.keys(r.timers).forEach((k) => clearTimer(r, k));

  // ---- the trace: everything, in order, written to logs/ on the server --------------
  const flushTrace = useCallback((r: Run) => {
    if (!r.events.length) return;
    const events = r.events.splice(0, 300);
    const body = JSON.stringify({ events });
    // sendBeacon survives the tab closing; fetch is the fallback.
    const ok = typeof navigator.sendBeacon === "function" && navigator.sendBeacon(`/api/game/${r.gameId}/log`, new Blob([body], { type: "application/json" }));
    if (!ok) void fetch(`/api/game/${r.gameId}/log`, { method: "POST", headers: { "Content-Type": "application/json" }, body, keepalive: true }).catch(() => undefined);
  }, []);
  const trace = useCallback(
    (r: Run, k: string, d: Record<string, unknown> = {}) => {
      r.events.push({ t: Math.round(performance.now() - r.t0), k, d });
      if (r.events.length >= 40) flushTrace(r);
    },
    [flushTrace],
  );

  // ---- one instruction at a time (opening, prods, nudges, the verdict) ----------------
  const send = useCallback(
    (r: Run, instructions: string) => {
      if (r.offline) {
        r.needsReask = true; // nothing can be sent while the line is down: ask again when it is back
        return;
      }
      r.speechPending = true;
      setTimer(r, "speechGuard", SPEECH_GUARD_MS, () => {
        r.speechPending = false;
        flushQueue(r);
      });
      void r.conv.sendInterfaceEvent({ type: "response.create", response: { instructions: instructions.slice(0, 1990) } }).catch((e) => trace(r, "send-failed", { error: String(e) }));
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [trace],
  );
  function flushQueue(r: Run) {
    if (!r.queued || r.avatarSpeaking || r.speechPending || !isCurrent(r)) return;
    const next = r.queued;
    r.queued = null;
    trace(r, "send-queued", { text: next.slice(0, 200) });
    send(r, next);
  }
  /** Ask the persona to speak. If she is mid-sentence (or about to speak), wait: the latest instruction wins. */
  const say = useCallback(
    (r: Run, instructions: string) => {
      const wait = r.avatarSpeaking || r.speechPending;
      trace(r, "say", { text: instructions.slice(0, 500), queued: wait });
      if (wait) {
        r.queued = instructions;
        return;
      }
      send(r, instructions);
    },
    [send, trace],
  );

  const teardown = useCallback(async () => {
    const r = run.current;
    run.current = null;
    r?.face?.stop();
    const a = audio.current;
    a.avatar?.close();
    a.user?.close();
    void a.ctx?.close().catch(() => undefined);
    audio.current = { ctx: null, avatar: null, user: null };
    fx.current = newFx();
    if (!r) return;
    trace(r, "teardown");
    flushTrace(r);
    clearAll(r);
    try {
      await r.conv.disconnect();
    } catch {
      /* already gone */
    }
  }, [flushTrace, trace]);

  /** Partial score if the call ended before the game finished. */
  const settle = useCallback(
    async (r: Run, note: string | null) => {
      if (!isCurrent(r)) return;
      trace(r, "settle", { note });
      if (!r.finished) {
        r.finished = true;
        r.stage = "done";
        clearAll(r);
        try {
          const done = await api.finish(r.gameId);
          if (isCurrent(r)) {
            setResult(done.result);
            setTells(done.result.tells);
            setBoard(done.board);
          }
        } catch {
          /* the verdict is simply unavailable */
        }
        if (note) setEndNote(note);
      }
      if (isCurrent(r)) {
        setPhase("ended");
        setExhibit(null);
      }
      flushTrace(r);
    },
    [flushTrace, trace],
  );

  /** The verdict: measure tells from everything said, score, and let her pass sentence. */
  /** She comments on something the guest DID (not said): told to her as commentary, said at her next chance. */
  const react = useCallback(
    (r: Run, key: string, line: string) => {
      if (!isCurrent(r) || r.stage !== "interview") return;
      const now = performance.now();
      if (now - (r.reacted[key] ?? -1e9) < 25_000) return;
      r.reacted[key] = now;
      trace(r, "react", { key });
      void r.conv.append("commentary", line).catch((e) => trace(r, "append-failed", { error: String(e) }));
    },
    [trace],
  );

  /** Hang up after the goodbye. The verdict stays on screen; the persona stops running. */
  const closeCall = useCallback(
    async (r: Run) => {
      if (!isCurrent(r) || r.closing) return;
      r.closing = true;
      trace(r, "close-call");
      flushTrace(r);
      try {
        await r.conv.disconnect();
      } catch {
        /* already gone */
      }
      if (isCurrent(r)) setCallEnded(true);
    },
    [flushTrace, trace],
  );

  /** The verdict is the one line that must never be lost: it cuts in, it is retried, and it ends the call. */
  const speakVerdict = useCallback(
    (r: Run, text: string) => {
      r.queued = null;
      r.speechPending = false;
      clearTimer(r, "speechGuard");
      r.verdictAt = null; // set when the verdict is really sent, so a reaction that is still playing is not mistaken for it
      r.verdictHeard = false;
      r.verdictText = text;
      const wasSpeaking = r.avatarSpeaking;
      if (wasSpeaking) void r.conv.sendInterfaceEvent({ type: "session.output_audio.interrupt" }).catch(() => undefined);
      trace(r, "say", { text: text.slice(0, 500), queued: false, verdict: true, interrupted: wasSpeaking });
      // After an interrupt the new reply must come after it, or it is thrown away with the old one (a real game lost 8 seconds to this).
      const go = () => {
        if (!isCurrent(r)) return;
        r.verdictAt = performance.now();
        send(r, text);
      };
      if (wasSpeaking) window.setTimeout(go, 700);
      else go();
      // Not heard in 5 seconds: say it again; give up on the voice (the page shows it) and hang up after 45.
      setTimer(r, "verdictRetry", 5000, () => {
        if (r.verdictHeard) return;
        trace(r, "verdict-retry");
        send(r, text);
      });
      setTimer(r, "closeCall", 45000, () => void closeCall(r));
      // wrapUp cleared the trace timer, so keep the trace flowing until the end.
      setTimer(r, "trace", TRACE_EVERY_MS, function tick() {
        flushTrace(r);
        setTimer(r, "trace", TRACE_EVERY_MS, tick);
      });
    },
    [closeCall, flushTrace, send, trace],
  );

  const wrapUp = useCallback(
    async (r: Run, mode: "normal" | "walkout" | "cutoff" = "normal") => {
      if (r.stage !== "interview") return;
      r.stage = "wrapping";
      trace(r, "stage", { to: "wrapping" });
      clearAll(r);
      r.pendingKind = null;
      setExhibit(null);
      if (r.userSegStart !== null) {
        r.speechMs += performance.now() - r.userSegStart;
        r.userSegStart = null;
      }
      try {
        const faceSummary = r.face?.summary();
        r.face?.stop();
        await api.tells(r.gameId, { transcript: r.allText, speech_ms: Math.round(r.speechMs), pauses_ms: [], talkovers: r.talkovers, turn_words: r.turnWords, ...(faceSummary ? { face: faceSummary } : {}) });
        const res = await api.finish(r.gameId, mode === "cutoff");
        if (!isCurrent(r)) return;
        r.finished = true;
        r.stage = "done";
        setResult(res.result);
        setTells(res.result.tells);
        setBoard(res.board);
        setPhase("verdict");
        speakVerdict(r, mode === "walkout" ? `First say, in one cold sentence: "Leaving already? That tells me something." Then ${res.prompt}` : res.prompt);
      } catch (e) {
        if (isCurrent(r)) await settle(r, explain(e).detail);
      }
    },
    [settle, speakVerdict, trace],
  );

  /** Fallback only: she failed to report, so the page asks the server for the next move itself. */
  const nextBeat = useCallback(
    async (r: Run) => {
      if (!isCurrent(r) || r.stage !== "interview" || r.beatBusy) return;
      r.beatBusy = true;
      try {
        const res = await api.beat(r.gameId, []);
        if (!isCurrent(r)) return;
        setBoard(res.board);
        trace(r, "beat-fallback", { kind: res.beat.kind, slot: res.beat.slot ?? null });
        if (res.beat.kind === "wrap" || !res.prompt) {
          await wrapUp(r);
          return;
        }
        setExhibit(res.beat.exhibit ?? null);
        // When you slip, she doesn't rush in: she lets the silence sit (at most twice, never in the rapid round or near the end).
        const last = res.board.entries[res.board.entries.length - 1];
        const slipped = last && (last.kind === "confront" || last.kind === "revision" || (last.kind === "trap" && last.verdict === "contradicts"));
        if (slipped && !r.pendingRapid && r.silences < 2 && performance.now() - r.t0 < 200_000) {
          r.silences += 1;
          trace(r, "silence", { ms: SILENCE_MS });
          fx.current.hold = true;
          setHolding(true);
          await new Promise((resolve) => window.setTimeout(resolve, SILENCE_MS));
          fx.current.hold = false;
          setHolding(false);
          if (!isCurrent(r) || r.stage !== "interview") return { output: { ok: true, note: "The game is over." }, reply: false };
        }
        r.openSay = (res.beat as { say?: string }).say ?? r.openSay;
        r.pendingRapid = Boolean((res.beat as { rapid?: boolean }).rapid);
        r.pendingKind = res.beat.kind;
        r.pendingSlot = res.beat.slot ?? null;
        r.nudges = 0;
        r.prods = 0;
        r.userSpoke = false;
        r.userStartedAt = null;
        say(r, res.prompt);
      } catch (e) {
        if (isCurrent(r)) await settle(r, explain(e).detail);
      } finally {
        r.beatBusy = false;
      }
    },
    [say, settle, trace, wrapUp],
  );

  /** The guest answered and she hasn't reported: nudge her twice, then read the answer ourselves. */
  const chase = useCallback(
    async (r: Run) => {
      if (!isCurrent(r) || r.stage !== "interview" || !r.pendingKind || !r.userSpoke) return;
      if (r.avatarSpeaking || r.speechPending) {
        setTimer(r, "nudge", 2_000, () => void chase(r));
        return;
      }
      if (r.nudges < 2) {
        r.nudges += 1;
        trace(r, "nudge", { slot: r.pendingSlot, n: r.nudges });
        say(r, "The guest has just answered. Do not speak yet. Your first action is to call log_answer.");
        setTimer(r, "nudge", NUDGE_AFTER_MS, () => void chase(r));
        return;
      }
      // She is not reporting. Read the answer with the listener so the game keeps moving.
      trace(r, "fallback-listener", { slot: r.pendingSlot });
      try {
        const out = await api.turn(r.gameId, r.allText);
        if (!isCurrent(r)) return;
        setHeard(out.heard);
        setBoard(out.board);
      } catch {
        /* carry on */
      }
      await nextBeat(r);
    },
    [nextBeat, say, trace],
  );

  /** Live pins on the timeline while they talk. */
  const startHearing = useCallback((r: Run) => {
    const poll = async () => {
      if (!isCurrent(r) || r.stage !== "interview") return;
      if (r.allText !== r.heardText) {
        r.heardText = r.allText;
        try {
          const h = await api.hear(r.gameId, r.heardText);
          if (isCurrent(r)) setHeard(h.heard);
        } catch {
          /* try again next tick */
        }
      }
      setTimer(r, "hear", HEAR_EVERY_MS, () => void poll());
    };
    setTimer(r, "hear", HEAR_EVERY_MS, () => void poll());
  }, []);

  /** Everything is ready: she opens the case and asks her first question in the same breath. */
  /**
   * She has said who she is. Now, and only now, comes her first question, led by a remark about the camera when
   * there is something to remark on (off, or her face not in frame). Her standing rules about what she sees follow.
   */
  const afterIntro = useCallback(
    (r: Run, forced = false) => {
      if (r.introDone || !isCurrent(r)) return;
      r.introDone = true;
      clearTimer(r, "introGuard");
      setIntroDone(true);
      trace(r, "intro-done", { tries: r.introTries, forced });
      void r.conv.append("thinking", "intro_done = true. You have introduced yourself and the case; do not introduce yourself again. Now interrogate.").catch(() => undefined);
      // Only what we have measured goes in the lead: her own eyes were saying "I can only see your forehead" to people
      // sitting in frame. If our reader sees a face, she says nothing about framing; if it sees none, she says so.
      const lead = !r.cameraOn
        ? "First, in one or two sharp sentences, say that the guest has their camera off and that you take that as a massive red flag, that an innocent person would show their face. Then "
        : r.facePresent === false
          ? "First, in one sharp sentence, tell the guest that you cannot see their face and that they need to get into the frame. Then "
          : "";
      if (r.cameraOn && r.face) {
        void r.conv.append("thinking", "From now on the page sends you measured face readings as notes (smiles, raised eyebrows, a tight face, a turned head, a face leaving the frame). Combine them with what you see yourself. Use them like a detective who suspects a lie, and only when the guest's answer was wrong, unclear or hedged; never bring them up when the guest is plainly telling the truth. If your eyes and the measurement disagree about framing, trust the measurement.").catch(() => undefined);
      }
      if (r.cameraOn && r.facePresent === true) {
        void r.conv.append("thinking", "The page's own face check says the guest's face IS in frame. Do not say you cannot see their face or only part of it. If you ever think otherwise, trust this check.").catch(() => undefined);
      }
      if (!r.cameraOn) void r.conv.append("thinking", "The guest's camera is off, so you cannot see them. Never describe how they look.").catch(() => undefined);
      const q = r.prompts.question;
      if (forced) send(r, r.prompts.opening); // the intro never landed cleanly: say it all again, intro and question together
      else send(r, lead ? lead + q.charAt(0).toLowerCase() + q.slice(1) : q);
    },
    [send, trace],
  );

  /** The line to Nuance dropped and came back: she may have missed an answer, so she asks the open question again. */
  const recover = useCallback(
    (r: Run) => {
      r.offline = false;
      if (!isCurrent(r)) return;
      setNotice(null);
      trace(r, "reconnected", { reask: r.needsReask });
      if (r.stage !== "interview" || !r.introDone || !r.openSay) return;
      r.needsReask = false;
      r.speechPending = false;
      clearTimer(r, "prod");
      window.setTimeout(() => {
        if (isCurrent(r) && r.stage === "interview") say(r, `The line dropped for a moment and is back. Say so in a few words, then say once more, word for word: "${r.openSay}" Then stop and wait.`);
      }, 800);
    },
    [say, trace],
  );

  /** One place for what a lost or returning connection does (the rules live in resilience.ts and are tested there). */
  const applyLine = useCallback(
    (r: Run, event: LineEvent) => {
      if (!isCurrent(r)) return;
      const { state, actions } = nextLine({ offline: r.offline, needsReask: r.needsReask }, event, { interviewing: r.stage === "interview" && r.introDone, hasOpenQuestion: Boolean(r.openSay) });
      r.offline = state.offline;
      r.needsReask = state.needsReask;
      for (const action of actions) {
        if (action === "pause-timers") {
          trace(r, "line-lost");
          clearTimer(r, "prod");
          clearTimer(r, "nudge"); // nothing to chase while the line is down
        } else if (action === "show-lost-notice") {
          setNotice(event === "browser-offline" ? "You're offline. The game picks up where it was as soon as your connection is back." : "The line has gone dead. Trying to get her back.");
        } else if (action === "clear-notice") {
          setNotice(null);
        } else if (action === "reask") {
          recover(r);
        }
      }
    },
    [recover, trace],
  );

  const maybeOpen = useCallback(
    (r: Run) => {
      if (!isCurrent(r) || r.stage !== "waiting" || !(r.presented && r.started && r.cardDone)) return;
      r.stage = "interview";
      trace(r, "stage", { to: "interview" });
      setPhase("interview");
      setStartedAt(Date.now());
      // Her own short reactions come from her, so tell her the manner for this game.
      void r.conv.append("thinking", `Your manner in this interview is ${r.mood}. Never cheerful. Act like a real cop in an interrogation: you are deciding whether this person is guilty, you suspect them, you are not impressed, and you do not let anything slide. Your own reactions are eight words at most and never a question, such as: Is that so. Careful now. Sure you did. I've heard better. Go on, I'm listening.`).catch(() => undefined);
      // The introduction comes first, on its own. The guest is free to talk (nobody likes being muted): if they
      // talk over her she says it again, and answers given before the intro is done are not scored. The flag flips
      // only when the API says the reply finished (`session.output_audio.done`, completed) and she named herself.
      // Measure the guest's expressions on their own device (calibrating during her introduction). Events become
      // things she says (measured facts, behaviour only), part of the score, and lines on the end screen.
      if (r.cameraOn) {
        r.face = createFaceTracker({
          getVideo: () => selfRef.current,
          getSlot: () => (r.stage === "interview" && r.introDone && r.pendingSlot && !r.pendingSlot.startsWith("derived:") ? r.pendingSlot : null),
          onLive: (l) => {
            if (!isCurrent(r)) return;
            setFaceLive(l);
            const before = r.facePresent;
            r.facePresent = l.ready ? l.present : null;
            if (r.introDone && r.stage === "interview" && before !== null && r.facePresent !== null && before !== r.facePresent) {
              // A measured fact for her to combine with what she sees herself (background: it does not make her speak).
              void r.conv.append("thinking", r.facePresent ? "Measured by the page: the guest's face is back in frame." : "Measured by the page: the guest's face just left the frame.").catch(() => undefined);
            }
            const t = performance.now();
            if (!l.ready && !r.reacted.faceModel) {
              r.reacted.faceModel = t;
              trace(r, "face-model-failed");
            }
            if (t - (r.reacted.faceLive ?? 0) > 2000) {
              r.reacted.faceLive = t; // for the session trace: what the face reader sees, every two seconds
              trace(r, "face-live", { present: l.present, smile: +l.smile.toFixed(2), brows: +l.brows.toFixed(2), tense: +l.tense.toFixed(2), away: +l.away.toFixed(2), ...(r.face?.stats() ?? {}) });
            }
          },
          onEvent: (ev) => {
            if (!isCurrent(r)) return;
            setFaceEvents((prev) => [...prev.slice(-5), ev]);
            trace(r, "face", { kind: ev.kind, slot: ev.slot });
            // Not commented on live: a detective brings a tell up against a liar. The events are kept per question and
            // handed to her with the answer, and she uses them only if the answer was wrong or unclear.
            if (ev.kind !== "lost" && ev.slot) (r.faceBySlot[ev.slot] ??= []).push(ev.kind);
          },
        });
        r.face.start();
      }
      r.introDone = false;
      // She enters the room now: listen again, and she may speak.
      void r.conv.sendInterfaceEvent({ type: "session.input_audio.unmute" }).catch(() => undefined);
      void r.conv.sendInterfaceEvent({ type: "session.floor.release" }).catch(() => undefined);
      void r.conv.append("thinking", "intro_done = false. Your first words must introduce yourself: you are Detective Mira, an AI character, you are investigating a case tonight, and the guest is your prime suspect. Say that before anything else. Do not ask a question until you have done that.").catch(() => undefined);
      say(r, r.prompts.intro);
      setTimer(r, "introGuard", 30_000, () => {
        trace(r, "intro-forced");
        afterIntro(r, true); // never stall: after 30 seconds, say it all in one go
      });
      startHearing(r);
    },
    [afterIntro, react, say, startHearing, trace],
  );

  /** Her one tool: she reports an answer, and the result is her next move with the full context. */
  const runTool = useCallback(
    async (r: Run, call: ToolCall): Promise<{ output: Record<string, unknown>; reply: boolean }> => {
      trace(r, "tool-call", { name: call.name, args: call.arguments ?? null });
      if (call.name !== "log_answer") return { output: { error: { message: `Unknown tool ${call.name}.` } }, reply: true };
      const { verdict, quote } = call.arguments ?? {};
      if (typeof verdict !== "string" || typeof quote !== "string") {
        return { output: { error: { message: "log_answer needs a verdict and the guest's words as the quote." } }, reply: true };
      }
      if (r.stage !== "interview") return { output: { ok: true, note: "The game is over." }, reply: false };
      if (!r.introDone) return { output: { ok: true, note: "You are still introducing yourself. Ignore that: it is not an answer." }, reply: false };
      if (!r.userSpoke) return { output: { error: { message: "The guest has not answered yet. Stay silent and wait." } }, reply: false };
      // "Hello" / "Yeah" said over her opening is a greeting, not the answer to her first question.
      if (r.logged === 0 && GREETING.test(quote)) {
        clearTimer(r, "nudge");
        r.userSpoke = false;
        r.userStartedAt = null;
        setTimer(r, "prod", PROD_AFTER_MS, () => {
          if (r.prods < 2 && !r.avatarSpeaking && !r.speechPending && !r.userSpoke) {
            r.prods += 1;
            say(r, r.prompts.prod);
          }
        });
        return { output: { ok: true, note: "That was only a greeting, not an answer. Say nothing and wait for the guest to answer." }, reply: false };
      }
      try {
        let latency: number | undefined;
        if (r.avatarStoppedAt !== null && r.userStartedAt !== null && r.userStartedAt >= r.avatarStoppedAt) {
          latency = Math.round(r.userStartedAt - r.avatarStoppedAt);
        }
        // Give the listener the guest's latest words first, so the timeline can place what they claimed.
        await api.hear(r.gameId, r.allText).then((h) => isCurrent(r) && setHeard(h.heard)).catch(() => undefined);
        // `seq` is this answer's number: if the connection drops after the game logged it but before the reply came
        // back, the retry is recognised by the server and answered with the same reply, never logged twice.
        const answerBody = { verdict, quote, latency_ms: latency, seq: r.logged, face: [...new Set(r.faceBySlot[r.pendingSlot ?? ""] ?? [])].slice(0, 4) };
        const res = await retryWhileOffline(() => api.answer(r.gameId, answerBody));
        if (!isCurrent(r)) return { output: { ok: true }, reply: false };
        clearTimer(r, "nudge");
        setBoard(res.board);
        setHeard(res.heard);
        r.logged += 1;
        r.nudges = 0;
        r.prods = 0;
        r.userSpoke = false;
        r.userStartedAt = null;
        if (res.beat.kind === "wrap" || !res.next) {
          window.setTimeout(() => void wrapUp(r), 300);
          return { output: { ok: true, reply: "The questioning is over. Say nothing." }, reply: false };
        }
        setExhibit(res.beat.exhibit ?? null);
        r.pendingKind = res.beat.kind;
        r.pendingSlot = res.beat.slot ?? null;
        // What our face reader measured while they answered, for her to combine with her own view of them.
        const lastVerdict = res.board.entries[res.board.entries.length - 1]?.verdict;
        if (r.face && r.introDone && lastVerdict !== undefined && lastVerdict !== "matches") {
          const kinds = [...new Set(r.faceBySlot[r.pendingSlot ?? ""] ?? [])];
          const words: Record<string, string> = { smile: "smiled", brows: "raised their eyebrows", tense: "tightened their face", away: "turned their head away" };
          const reading = kinds.length ? kinds.map((k) => words[k] ?? k).join(", ") : "nothing unusual";
          void r.conv.append("thinking", `Face reading, measured by the page, during the guest's last answer: ${reading}.`).catch(() => undefined);
        }
        // Nuance's advice for what the page learns mid-call: pass it along as a thinking line, so the voice persona
        // (not only the backend) always knows what the guest said and what she has already said.
        // (An append holds at most 2,000 characters, so the server sends a compact version built to fit, newest first.)
        const memory = typeof res.next.memory_note === "string" ? res.next.memory_note : "";
        if (memory) void r.conv.append("thinking", memory.slice(0, 1990)).catch((e) => trace(r, "append-failed", { error: String(e) }));
        // reply: true -> she continues in this same turn and says the next move, in these exact words.
        return { output: { ok: true, ...res.next }, reply: true };
      } catch (e) {
        const code = (e as { code?: string }).code;
        if (code === "game_over") return { output: { ok: true, note: "The game is over." }, reply: false };
        // The message names the slot she should have used, so she can correct herself.
        return { output: { error: { message: (e as Error).message || explain(e).detail } }, reply: true };
      }
    },
    [say, trace, wrapUp],
  );

  const start = useCallback(
    async (opts: { camera?: boolean } = {}) => {
      await teardown();
      audio.current.ctx = audioContext(); // made inside the click, so the browser lets it run
      setProblem(null);
      setNotice(null);
      setEndNote(null);
      setResult(null);
      setBoard(null);
      setSpeaking(null);
      setStartedAt(null);
      setExhibit(null);
      setTells(null);
      setHeard([]);
      setLiveText("");
      setPhase("briefing");
      setCallEnded(false);
      setIntroDone(false);
      setNoticed([]);
      setFaceLive(null);
      setFaceEvents([]);
      setPressedAt(Date.now());

      let game;
      try {
        game = await api.newGame();
      } catch (e) {
        setProblem(explain(e));
        setPhase("error");
        return;
      }
      setCard(game.card);
      setHedgeTerms(game.hedge_terms);
      setCardVisible(true);

      const cameraOn = opts.camera ?? true;
      const conv = createNuanceConversation({ token: api.token, mediaDevices: { cameraEnabled: cameraOn } });
      const r: Run = {
        conv,
        gameId: game.game_id,
        prompts: game.prompts,
        mood: game.mood,
        cameraOn,
        stage: "waiting",
        presented: false,
        started: false,
        cardDone: false,
        finished: false,
        avatarSpeaking: false,
        avatarStoppedAt: null,
        userStartedAt: null,
        userSegStart: null,
        userSpoke: false,
        speechMs: 0,
        talkovers: 0,
        allText: "",
        turnWords: [],
        heardText: "",
        pendingKind: game.first.kind,
        pendingSlot: game.first.slot ?? null,
        nudges: 0,
        prods: 0,
        logged: 0,
        pendingRapid: false,
        verdictHeard: false,
        closing: false,
        verdictAt: null,
        verdictText: "",
        verdictResends: 0,
        reacted: {},
        hiddenAt: null,
        walkedOut: false,
        silences: 0,
        labels: Object.fromEntries(game.card.facts.map((f) => [f.id, f.label])),
        face: null,
        faceComments: 0,
        offline: false,
        openSay: game.first.say ?? "",
        needsReask: false,
        facePresent: null,
        faceBySlot: {},
        introDone: false,
        introTries: 0,
        speechPending: false,
        queued: null,
        beatBusy: false,
        t0: performance.now(),
        events: [],
        outText: "",
        inText: "",
        timers: {},
      };
      run.current = r;
      trace(r, "start", { camera: cameraOn, ua: navigator.userAgent.slice(0, 120), first: game.first.slot ?? null });
      setTimer(r, "trace", TRACE_EVERY_MS, function tick() {
        flushTrace(r);
        setTimer(r, "trace", TRACE_EVERY_MS, tick);
      });

      conv.onChange((event) => {
        if (!isCurrent(r)) return;
        if (event.type !== "tracks-changed") trace(r, "sdk", { type: event.type, ...(("isSpeaking" in event) ? { who: event.participant, on: event.isSpeaking } : {}) });
        switch (event.type) {
          case "camera-changed":
          case "microphone-changed": {
            wireMedia(r);
            const camNow = Boolean(r.conv.user.isVideoEnabled);
            if (event.type === "camera-changed" && r.cameraOn && !camNow) {
              react(r, "camera", "The guest just switched their camera off in the middle of the interview. Treat it as a massive red flag: say once, sharply, in one or two short sentences, that an innocent person would not hide their face, and that you are noting it down.");
            }
            if (event.type === "camera-changed") r.cameraOn = camNow;
            break;
          }
          case "tracks-changed":
            wireMedia(r);
            if (videoRef.current) conv.avatar.videoTrack?.attach(videoRef.current);
            if (audioRef.current) conv.avatar.audioTrack?.attach(audioRef.current);
            break;
          case "avatar-presented":
            r.presented = true;
            maybeOpen(r);
            break;
          case "speaking-changed": {
            const now = performance.now();
            setSpeaking(event.isSpeaking ? event.participant : null);
            if (event.participant === "avatar") {
              r.avatarSpeaking = event.isSpeaking;
              if (event.isSpeaking) {
                fx.current.waitSince = null;
                if (r.stage === "done" && r.verdictAt) {
                  r.verdictHeard = true;
                  clearTimer(r, "verdictRetry");
                  clearTimer(r, "closeCall");
                }
                r.speechPending = false;
                clearTimer(r, "speechGuard");
                clearTimer(r, "prod");
              } else {
                r.avatarStoppedAt = now;
                r.userStartedAt = null;
                if (r.stage === "interview") fx.current.waitSince = performance.now();
                // She asked and the player is silent: prod them, impatiently.
                if (r.stage === "interview" && r.pendingKind && !r.userSpoke && !r.queued) {
                  setTimer(r, "prod", r.pendingRapid ? RAPID_PROD_MS : PROD_AFTER_MS, () => {
                    if (r.prods < 2 && !r.avatarSpeaking && !r.speechPending && !r.userSpoke) {
                      r.prods += 1;
                      say(r, r.prompts.prod);
                    }
                  });
                }
                window.setTimeout(() => flushQueue(r), 250);
              }
              break;
            }
            if (r.stage === "interview" && !r.introDone) break; // not an answer: she is still introducing herself
            if (event.isSpeaking) {
              fx.current.waitSince = null;
              if (r.avatarSpeaking) r.talkovers += 1;
              if (r.avatarStoppedAt !== null && r.userStartedAt === null) r.userStartedAt = now;
              r.userSegStart = now;
              r.userSpoke = true;
              clearTimer(r, "prod");
              clearTimer(r, "nudge");
              if (r.allText && !r.allText.endsWith(" ")) r.allText += " ";
            } else {
              if (r.userSegStart !== null) r.speechMs += now - r.userSegStart;
              r.userSegStart = null;
              // The guest finished. She should now report; if she doesn't, chase her.
              if (r.stage === "interview" && r.pendingKind) setTimer(r, "nudge", NUDGE_AFTER_MS, () => void chase(r));
            }
            break;
          }
          case "join-slow":
            setNotice("Mira is taking a while to come in. A VPN or privacy extension can block the call. Try turning it off.");
            break;
          case "network-changed":
            if (event.quality === "lost") applyLine(r, "lost");
            else if (event.quality === "good") applyLine(r, "back");
            setNotice(event.quality === "good" ? null : event.quality === "lost" ? "The line has gone dead. Trying to get her back." : "The tape is cutting out. Your connection is weak, so she may lag.");
            break;
          case "mic-silent-changed":
            if (event.silent) react(r, "mic", "The guest's microphone has gone silent. Tell them once, impatiently, that you cannot hear them.");
            setNotice(event.silent ? "She can't hear you. Your microphone is on but silent, so check that the right one is selected." : null);
            break;
          case "session-ended":
            if (r.closing) return;
            void settle(r, END_COPY[event.reason] ?? (event.message || null));
            break;
          default:
            break;
        }
      });

      conv.onInterfaceEvent((event) => {
        if (!isCurrent(r)) return;
        const type = String(event.type);
        // What she said, as one line per utterance (with how it ended).
        if (type === "session.output_transcript.delta") {
          r.outText += String(event.delta ?? "");
          return;
        }
        if (type === "session.output_audio.done") {
          // The verdict and goodbye are finished: hang up so the call stops using the persona's time.
          // Hang up only after the goodbye itself (every verdict and cutoff line ends with "Goodbye"), never after a short reaction.
          if (r.stage === "done" && r.verdictHeard && event.reason === "completed" && /goodbye/i.test(r.outText)) setTimer(r, "closeCall", 1500, () => void closeCall(r));
          // The verdict was cut off before the goodbye (the guest spoke over it): say it once more.
          if (r.stage === "done" && r.verdictHeard && event.reason === "interrupted" && !/goodbye/i.test(r.outText) && r.verdictResends < 1) {
            r.verdictResends += 1;
            trace(r, "verdict-resend");
            r.verdictHeard = false;
            r.outText = "";
            window.setTimeout(() => {
              if (!isCurrent(r)) return;
              r.verdictAt = performance.now();
              send(r, r.verdictText);
            }, 500);
            return;
          }
          if (r.outText.trim()) trace(r, "persona", { text: r.outText.trim(), reason: event.reason ?? null });
          // What she said she saw on the guest's face, in her own words, for the end screen.
          for (const m of r.outText.match(/I notice[^.?!]*[.?!]?|I can only see[^.?!]*[.?!]?|I can see you now[^.?!]*[.?!]?/gi) ?? []) {
            const line = m.trim().slice(0, 140);
            setNoticed((prev) => (prev.includes(line) || prev.length >= 6 ? prev : [...prev, line]));
          }
          if (r.stage === "interview" && !r.introDone && r.outText.trim()) {
            if (event.reason === "completed" && /mira/i.test(r.outText) && /suspect/i.test(r.outText)) {
              afterIntro(r);
            } else if (r.introTries < 2) {
              // She was cut off (the guest spoke) or skipped it: say it again, from the top.
              r.introTries += 1;
              trace(r, "intro-retry", { reason: event.reason ?? null });
              r.outText = "";
              r.speechPending = false;
              send(r, r.prompts.intro);
              return;
            } else {
              r.outText = "";
              afterIntro(r, true); // two tries are enough: intro and question together
              return;
            }
          }
          r.outText = "";
          return;
        }
        if (type === "session.input_transcript.delta" && r.stage === "interview") {
          const piece = String(event.delta ?? "");
          r.allText += piece;
          r.inText += piece;
          setLiveText(r.allText.slice(-180));
          fx.current.spikes += piece.match(TELL_WORDS)?.length ?? 0;
          return;
        }
        if (type === "session.input_transcript.delta") return;
        if (type === "session.delegation.created") {
          // She took the answer and is working on it: waiting on her is right, so the nudge waits for the API's
          // own signal (a tool call, or "delegation_cancelled") and only falls back to a long timer.
          clearTimer(r, "nudge");
          if (r.stage === "interview" && r.pendingKind) setTimer(r, "nudge", 12_000, () => void chase(r));
        }
        if (type === "info" && event.code === "delegation_cancelled" && r.stage === "interview" && r.pendingKind) {
          clearTimer(r, "nudge");
          void chase(r); // she dropped the answer before reporting it: ask her to report now
        }
        if (type === "session.delegation.created") {
          // The persona otherwise improvises a "wait line" while the backend works, then speaks the real
          // reply 3-5 seconds later, often over the guest. An empty thinking line turns it off (per the docs).
          void r.conv.append("thinking", "").catch((e) => trace(r, "append-failed", { error: String(e) }));
        }
        if (type === "session.input_transcript.done") {
          const said = r.inText.trim();
          if (said) {
            trace(r, "user", { text: said });
            if (r.stage === "interview") r.turnWords.push(said.split(/\s+/).length);
          }
          r.inText = "";
        }
        trace(r, "iface", { type, ...JSON.parse(JSON.stringify(event, (_k, v) => (typeof v === "string" ? v.slice(0, 200) : v))) });
        if (type === "session.started") {
          r.started = true;
          // She is connected but not "in the room" yet (the guest is memorising the card): she must neither speak nor
          // listen until the interview starts. (Nuance: send nothing before session.started; a floor hold keeps her quiet,
          // and a muted microphone is heard as silence.)
          if (r.stage === "waiting") {
            void r.conv.sendInterfaceEvent({ type: "session.floor.hold", ends_on_speech: false, reason: "The guest is still learning their alibi. Stay silent until told to begin." }).catch(() => undefined);
            void r.conv.sendInterfaceEvent({ type: "session.input_audio.mute" }).catch(() => undefined);
          }
          maybeOpen(r);
        }
      });

      conv.onToolCall(async (call) => {
        const { output, reply } = await runTool(r, call);
        trace(r, "tool-result", { name: call.name, output: JSON.stringify(output).slice(0, 600), reply });
        if (!isCurrent(r)) return;
        let delivered = true;
        await conv.sendToolResult(call.callId, output, { reply }).catch(async () => {
          delivered = false;
          await new Promise((resolve) => window.setTimeout(resolve, 1500));
          await conv.sendToolResult(call.callId, output, { reply }).then(() => { delivered = true; }).catch(() => undefined);
        });
        if (!delivered) {
          trace(r, "tool-result-lost");
          r.needsReask = true; // she never got her next line: ask the open question again once the line allows it
          if (!r.offline) recover(r);
        }
      });

      // The hard stop: whoever is talking, she cuts in, says she has another meeting, and goes.
      setTimer(r, "cutoff", CUTOFF_MS, () => {
        if (r.stage !== "interview") return;
        trace(r, "cutoff");
        void r.conv.sendInterfaceEvent({ type: "session.input_audio.mute" }).catch(() => undefined); // so she can't be talked over
        void wrapUp(r, "cutoff");
      });
      setTimer(r, "card", CARD_MS, () => {
        r.cardDone = true;
        setCardVisible(false);
        maybeOpen(r);
      });

      try {
        await conv.connect();
      } catch (e) {
        if (!isCurrent(r)) return;
        trace(r, "connect-failed", { error: String(e), name: (e as Error).name });
        setProblem(explain(e));
        setPhase("error");
        setCardVisible(false);
        await teardown();
      }
    },
    [applyLine, chase, flushTrace, maybeOpen, react, recover, runTool, say, settle, teardown, trace, wireMedia, wrapUp],
  );

  const cardReady = useCallback(() => {
    const r = run.current;
    if (!r || r.cardDone) return;
    clearTimer(r, "card");
    r.cardDone = true;
    setCardVisible(false);
    trace(r, "card-ready");
    maybeOpen(r);
  }, [maybeOpen, trace]);

  const hangUp = useCallback(async () => {
    const r = run.current;
    if (!r) return;
    if (r.stage === "interview" && r.logged >= 1) {
      // Walking out mid-interview: she reacts, passes judgement on what there is, says goodbye, and hangs up.
      r.walkedOut = true;
      trace(r, "walk-out");
      await wrapUp(r, "walkout");
      return;
    }
    await settle(r, "You hung up.");
    await teardown();
    setSpeaking(null);
  }, [settle, teardown, trace, wrapUp]);

  const reset = useCallback(async () => {
    await teardown();
    setPhase("idle");
    setProblem(null);
    setCard(null);
    setBoard(null);
    setResult(null);
    setNotice(null);
    setEndNote(null);
    setCardVisible(false);
  }, [teardown]);

  useEffect(() => {
    const onVisibility = () => {
      const r = run.current;
      if (!r || r.stage !== "interview") return;
      if (document.hidden) r.hiddenAt = performance.now();
      else if (r.hiddenAt !== null && performance.now() - r.hiddenAt > 4000) {
        const secs = Math.round((performance.now() - r.hiddenAt) / 1000);
        r.hiddenAt = null;
        react(r, "away", `The guest looked away from the screen for about ${secs} seconds. Remark on it once, sharply, in one short sentence: eyes on you.`);
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    const onOffline = () => {
      const r = run.current;
      if (r) applyLine(r, "browser-offline");
    };
    const onOnline = () => {
      const r = run.current;
      if (r) applyLine(r, "browser-online");
    };
    window.addEventListener("offline", onOffline);
    window.addEventListener("online", onOnline);
    const onHide = () => run.current && flushTrace(run.current);
    window.addEventListener("pagehide", onHide);
    return () => {
      window.removeEventListener("pagehide", onHide);
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("offline", onOffline);
      window.removeEventListener("online", onOnline);
      void teardown();
    };
  }, [applyLine, flushTrace, react, teardown]);

  return {
    videoRef, audioRef, phase, card, cardVisible, board, result, problem, notice, speaking, endNote, startedAt,
    exhibit, tells, hedgeTerms, heard, liveText, selfRef, fx, cameraOn, callEnded, pressedAt, holding, introDone, noticed, faceLive, faceEvents, attachSelf, start, hangUp, reset, cardReady,
  };
}
