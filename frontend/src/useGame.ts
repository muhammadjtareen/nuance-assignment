import { useCallback, useEffect, useRef, useState } from "react";
import { createNuanceConversation, type ToolCall } from "@nuancelabs/js-sdk";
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
  prompts: { opening: string; prod: string };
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
  "time-limit": "The call hit its time limit.",
  "policy-violation": "The call was ended by a safety check.",
  "age-check": "The call was ended by an age check.",
  refused: "Nuance couldn't start the call.",
};

export function useGame() {
  const videoRef = useRef<HTMLVideoElement>(null);
  const audioRef = useRef<HTMLAudioElement>(null);
  const run = useRef<Run | null>(null);
  const selfRef = useRef<HTMLVideoElement>(null);
  const fx = useRef<Fx>(newFx());
  const audio = useRef<{ ctx: AudioContext | null; avatar: Meter | null; user: Meter | null }>({ ctx: null, avatar: null, user: null });
  const [cameraOn, setCameraOn] = useState(false);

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
  const wrapUp = useCallback(
    async (r: Run) => {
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
        await api.tells(r.gameId, { transcript: r.allText, speech_ms: Math.round(r.speechMs), pauses_ms: [], talkovers: r.talkovers, turn_words: r.turnWords });
        const res = await api.finish(r.gameId);
        if (!isCurrent(r)) return;
        r.finished = true;
        r.stage = "done";
        setResult(res.result);
        setTells(res.result.tells);
        setBoard(res.board);
        setPhase("verdict");
        r.queued = null; // the verdict replaces anything waiting
        say(r, res.prompt);
      } catch (e) {
        if (isCurrent(r)) await settle(r, explain(e).detail);
      }
    },
    [say, settle, trace],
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
  const maybeOpen = useCallback(
    (r: Run) => {
      if (!isCurrent(r) || r.stage !== "waiting" || !(r.presented && r.started && r.cardDone)) return;
      r.stage = "interview";
      trace(r, "stage", { to: "interview" });
      setPhase("interview");
      setStartedAt(Date.now());
      if (!r.cameraOn) void r.conv.append("thinking", "The guest's camera is off. You cannot see them, so do not remark on how they look.").catch(() => undefined);
      // Her own short reactions come from her, so tell her the manner for this game.
      void r.conv.append("thinking", `Your manner in this interview is ${r.mood}. Never cheerful. Act like a real cop in an interrogation: you are deciding whether this person is guilty, you suspect them, you are not impressed, and you do not let anything slide. Your own reactions are eight words at most and never a question, such as: Is that so. Careful now. Sure you did. I've heard better. Go on, I'm listening.`).catch(() => undefined);
      say(r, r.prompts.opening);
      startHearing(r);
    },
    [say, startHearing, trace],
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
        const res = await api.answer(r.gameId, { verdict, quote, latency_ms: latency });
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
          case "microphone-changed":
            wireMedia(r);
            break;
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
                r.speechPending = false;
                clearTimer(r, "speechGuard");
                clearTimer(r, "prod");
              } else {
                r.avatarStoppedAt = now;
                r.userStartedAt = null;
                if (r.stage === "interview") fx.current.waitSince = performance.now();
                // She asked and the player is silent: prod them, impatiently.
                if (r.stage === "interview" && r.pendingKind && !r.userSpoke && !r.queued) {
                  setTimer(r, "prod", PROD_AFTER_MS, () => {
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
            setNotice(event.quality === "good" ? null : event.quality === "lost" ? "The line has gone dead. Trying to get her back." : "The tape is cutting out. Your connection is weak, so she may lag.");
            break;
          case "mic-silent-changed":
            setNotice(event.silent ? "She can't hear you. Your microphone is on but silent, so check that the right one is selected." : null);
            break;
          case "session-ended":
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
          if (r.outText.trim()) trace(r, "persona", { text: r.outText.trim(), reason: event.reason ?? null });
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
          maybeOpen(r);
        }
      });

      conv.onToolCall(async (call) => {
        const { output, reply } = await runTool(r, call);
        trace(r, "tool-result", { name: call.name, output: JSON.stringify(output).slice(0, 600), reply });
        if (!isCurrent(r)) return;
        await conv.sendToolResult(call.callId, output, { reply }).catch(() => undefined);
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
    [chase, flushTrace, maybeOpen, runTool, say, settle, teardown, trace, wireMedia],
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
    await settle(r, "You hung up.");
    await teardown();
    setSpeaking(null);
  }, [settle, teardown]);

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
    const onHide = () => run.current && flushTrace(run.current);
    window.addEventListener("pagehide", onHide);
    return () => {
      window.removeEventListener("pagehide", onHide);
      void teardown();
    };
  }, [flushTrace, teardown]);

  return {
    videoRef, audioRef, phase, card, cardVisible, board, result, problem, notice, speaking, endNote, startedAt,
    exhibit, tells, hedgeTerms, heard, liveText, selfRef, fx, cameraOn, attachSelf, start, hangUp, reset, cardReady,
  };
}
