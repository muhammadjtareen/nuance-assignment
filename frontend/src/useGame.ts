import { useCallback, useEffect, useRef, useState } from "react";
import { createNuanceConversation, type ToolCall } from "@nuancelabs/js-sdk";
import { api, explain, type Board, type Card, type Claim, type Exhibit, type Pin, type Problem, type Result, type Tells } from "./api";

type Conversation = ReturnType<typeof createNuanceConversation>;
export type Phase = "idle" | "briefing" | "statement" | "confront" | "verdict" | "ended" | "error";

/** How long the evening card stays up. A design choice, not an API wait. */
export const CARD_MS = 30_000;
export const STATEMENT_CAP_MS = 90_000;
export const MIN_SPEECH_MS = 8_000;
const END_SILENCE_MS = 6_000; // quiet this long after a real statement means "I'm done"
const NEXT_BEAT_DELAY_MS = 2_500; // the detective lets your answer sit before moving on
const NUDGE_AFTER_MS = 7_000; // you've answered but the detective hasn't logged it
const READ_NUDGE_MS = 15_000;
const READ_FAIL_MS = 40_000;
const HEAR_EVERY_MS = 1_200;

type Stage = "waiting" | "opening" | "statement" | "reading" | "confront" | "wrapping" | "done";

/** Everything that belongs to one conversation, so a stale one can't touch the UI. */
type Run = {
  conv: Conversation;
  gameId: string;
  prompts: { opening: string; record: string };
  cameraOn: boolean;
  stage: Stage;
  presented: boolean;
  started: boolean;
  cardDone: boolean;
  openingStarted: boolean;
  finished: boolean;
  avatarSpeaking: boolean;
  userSpeaking: boolean;
  avatarStoppedAt: number | null;
  userStartedAt: number | null;
  talkovers: number;
  stmt: { text: string; speechMs: number; segStart: number | null; lastEnd: number | null; pauses: number[]; startedAt: number | null };
  pendingSlot: string | null;
  nudges: number;
  heardText: string;
  tellNote: string | null;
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
  const [listening, setListening] = useState(false);
  const [reading, setReading] = useState(false);
  const [liveText, setLiveText] = useState("");
  const [speechSecs, setSpeechSecs] = useState(0);
  const [exhibit, setExhibit] = useState<Exhibit | null>(null);
  const [tells, setTells] = useState<Tells | null>(null);
  const [hedgeTerms, setHedgeTerms] = useState<string[]>([]);
  const [statementStart, setStatementStart] = useState<number | null>(null);
  const [heard, setHeard] = useState<Pin[]>([]);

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

  /** Ask the persona to speak, with an instruction (not reviewed text: safe to tune). */
  const say = useCallback((r: Run, instructions: string) => {
    void r.conv.sendInterfaceEvent({ type: "response.create", response: { instructions: instructions.slice(0, 1990) } }).catch(() => undefined);
  }, []);

  const teardown = useCallback(async () => {
    const r = run.current;
    run.current = null;
    if (!r) return;
    clearAll(r);
    try {
      await r.conv.disconnect();
    } catch {
      /* already gone */
    }
  }, []);

  /** Partial score if the call ended before the game finished. */
  const settle = useCallback(async (r: Run, note: string | null) => {
    if (!isCurrent(r)) return;
    if (!r.finished) {
      r.finished = true;
      r.stage = "done";
      clearAll(r);
      try {
        const done = await api.finish(r.gameId);
        if (isCurrent(r)) {
          setResult(done.result);
          setBoard(done.board);
        }
      } catch {
        /* the verdict is simply unavailable */
      }
      if (note) setEndNote(note);
    }
    if (isCurrent(r)) {
      setPhase("ended");
      setListening(false);
      setReading(false);
      setExhibit(null);
    }
  }, []);

  // ---- act 3 ------------------------------------------------------------------
  const wrapUp = useCallback(
    async (r: Run) => {
      r.stage = "wrapping";
      clearAll(r);
      setExhibit(null);
      try {
        const res = await api.finish(r.gameId);
        if (!isCurrent(r)) return;
        r.finished = true;
        r.stage = "done";
        setResult(res.result);
        setBoard(res.board);
        setPhase("verdict");
        say(r, res.prompt);
      } catch (e) {
        if (isCurrent(r)) await settle(r, explain(e).detail);
      }
    },
    [say, settle],
  );

  // ---- act 2 ------------------------------------------------------------------
  const nextBeat = useCallback(
    async (r: Run, notes: string[]) => {
      try {
        const res = await api.beat(r.gameId, notes);
        if (!isCurrent(r)) return;
        setBoard(res.board);
        if (res.beat.kind === "wrap" || !res.prompt) {
          await wrapUp(r);
          return;
        }
        setExhibit(res.beat.exhibit ?? null);
        r.pendingSlot = res.beat.slot ?? null;
        r.nudges = 0;
        r.userStartedAt = null;
        say(r, res.prompt);
      } catch (e) {
        if (isCurrent(r)) await settle(r, explain(e).detail);
      }
    },
    [say, settle, wrapUp],
  );

  const enterConfront = useCallback(
    (r: Run, board: Board) => {
      clearTimer(r, "readNudge");
      clearTimer(r, "readFail");
      r.stage = "confront";
      setReading(false);
      setPhase("confront");
      setBoard(board);
      const notes = r.tellNote ? [`${r.tellNote}. Put it as a detective noticing, not as proof.`] : [];
      window.setTimeout(() => isCurrent(r) && void nextBeat(r, notes), 900);
    },
    [nextBeat],
  );

  // ---- act 1 ------------------------------------------------------------------
  const endStatement = useCallback(
    async (r: Run) => {
      if (!isCurrent(r) || r.stage !== "statement") return;
      r.stage = "reading";
      clearTimer(r, "cap");
      clearTimer(r, "silence");
      clearTimer(r, "hear");
      setListening(false);
      setReading(true);
      void r.conv.sendInterfaceEvent({ type: "session.floor.release" }).catch(() => undefined);
      if (r.stmt.segStart !== null) {
        r.stmt.speechMs += performance.now() - r.stmt.segStart;
        r.stmt.segStart = null;
      }
      try {
        const h = await api.hear(r.gameId, r.stmt.text);
        if (isCurrent(r)) setHeard(h.heard);
      } catch {
        /* the live pins are a bonus */
      }
      try {
        const t = await api.tells(r.gameId, {
          transcript: r.stmt.text,
          speech_ms: Math.round(r.stmt.speechMs),
          pauses_ms: r.stmt.pauses.map(Math.round),
          talkovers: r.talkovers,
        });
        if (isCurrent(r)) {
          setTells(t.tells);
          r.tellNote = t.note;
        }
      } catch {
        /* tells are a bonus: the game continues without them */
      }
      if (!isCurrent(r)) return;
      say(r, r.prompts.record);
      setTimer(r, "readNudge", READ_NUDGE_MS, () => say(r, "Call record_statement now with what you heard. Do not speak."));
      setTimer(r, "readFail", READ_FAIL_MS, async () => {
        // She never reported. Score what the board heard instead of voiding the game.
        try {
          const res = await api.statement(r.gameId, [], true);
          if (!isCurrent(r)) return;
          setNotice("Detective Mira didn't report your statement, so it was scored from what the board heard.");
          enterConfront(r, res.board);
        } catch (e) {
          if (isCurrent(r)) await settle(r, explain(e).detail);
        }
      });
    },
    [enterConfront, say, settle],
  );

  const beginStatement = useCallback(
    (r: Run) => {
      if (!isCurrent(r) || r.stage !== "opening") return;
      r.stage = "statement";
      r.stmt.startedAt = Date.now();
      setStatementStart(Date.now());
      setListening(true);
      void r.conv
        .sendInterfaceEvent({ type: "session.floor.hold", seconds: 150, ends_on_speech: false, reason: "The guest is giving their statement. Stay silent and listen." })
        .catch(() => undefined);
      setTimer(r, "cap", STATEMENT_CAP_MS, () => void endStatement(r));
      const poll = async () => {
        if (!isCurrent(r) || r.stage !== "statement") return;
        if (r.stmt.text !== r.heardText) {
          r.heardText = r.stmt.text;
          try {
            const h = await api.hear(r.gameId, r.heardText);
            if (isCurrent(r) && r.stage === "statement") setHeard(h.heard);
          } catch {
            /* try again next tick */
          }
        }
        setTimer(r, "hear", HEAR_EVERY_MS, () => void poll());
      };
      setTimer(r, "hear", HEAR_EVERY_MS, () => void poll());
    },
    [endStatement],
  );

  const maybeOpen = useCallback(
    (r: Run) => {
      if (!isCurrent(r) || r.stage !== "waiting" || !(r.presented && r.started && r.cardDone)) return;
      r.stage = "opening";
      setPhase("statement");
      setStartedAt(Date.now());
      if (!r.cameraOn) void r.conv.append("thinking", "The guest's camera is off. You cannot see them, so do not remark on how they look.").catch(() => undefined);
      say(r, r.prompts.opening);
    },
    [say],
  );

  // ---- the persona's two tools ------------------------------------------------------
  const runTool = useCallback(
    async (r: Run, call: ToolCall): Promise<{ output: Record<string, unknown>; reply: boolean }> => {
      const args = call.arguments ?? {};
      try {
        if (call.name === "record_statement") {
          if (r.stage !== "reading" && r.stage !== "statement") return { output: { ok: true, note: "Already recorded." }, reply: false };
          const raw = args.claims;
          if (!Array.isArray(raw)) return { output: { error: { message: "record_statement needs a claims list." } }, reply: true };
          const claims: Claim[] = raw
            .filter((c): c is Record<string, unknown> => typeof c === "object" && c !== null)
            .map((c) => ({ slot: String(c.slot), verdict: String(c.verdict), quote: String(c.quote ?? "") }));
          const res = await api.statement(r.gameId, claims);
          if (!isCurrent(r)) return { output: { ok: true }, reply: false };
          enterConfront(r, res.board);
          return { output: { ok: true }, reply: false };
        }
        if (call.name === "log_answer") {
          const { slot, verdict, quote } = args;
          if (typeof slot !== "string" || typeof verdict !== "string" || typeof quote !== "string") {
            return { output: { error: { message: "log_answer needs slot, verdict and quote as text." } }, reply: true };
          }
          let latency: number | undefined;
          if (r.avatarStoppedAt !== null && r.userStartedAt !== null && r.userStartedAt >= r.avatarStoppedAt) {
            latency = Math.round(r.userStartedAt - r.avatarStoppedAt);
          }
          const res = await api.answer(r.gameId, { slot, verdict, quote, latency_ms: latency });
          if (!isCurrent(r)) return { output: { ok: true }, reply: false };
          clearTimer(r, "nudge");
          setBoard(res.board);
          if (res.retry_prompt) {
            window.setTimeout(() => isCurrent(r) && say(r, res.retry_prompt!), 400);
            return { output: { ok: true }, reply: false };
          }
          r.pendingSlot = null;
          const notes = res.hesitation_note ? [res.hesitation_note] : [];
          setTimer(r, "next", NEXT_BEAT_DELAY_MS, () => void nextBeat(r, notes));
          return { output: { ok: true }, reply: false };
        }
        return { output: { error: { message: `Unknown tool ${call.name}.` } }, reply: true };
      } catch (e) {
        const code = (e as { code?: string }).code;
        // The detective logged something the game already has: not worth speaking about.
        if (code === "no_such_question" || code === "statement_done") return { output: { ok: true, note: "Already recorded." }, reply: false };
        const p = explain(e);
        return { output: { error: { message: (e as Error).message || p.detail } }, reply: true };
      }
    },
    [enterConfront, nextBeat, say],
  );

  const start = useCallback(
    async (opts: { camera?: boolean } = {}) => {
      await teardown();
      setProblem(null);
      setNotice(null);
      setEndNote(null);
      setResult(null);
      setBoard(null);
      setSpeaking(null);
      setStartedAt(null);
      setListening(false);
      setReading(false);
      setLiveText("");
      setSpeechSecs(0);
      setExhibit(null);
      setTells(null);
      setStatementStart(null);
      setHeard([]);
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
        cameraOn,
        stage: "waiting",
        presented: false,
        started: false,
        cardDone: false,
        openingStarted: false,
        finished: false,
        avatarSpeaking: false,
        userSpeaking: false,
        avatarStoppedAt: null,
        userStartedAt: null,
        talkovers: 0,
        stmt: { text: "", speechMs: 0, segStart: null, lastEnd: null, pauses: [], startedAt: null },
        pendingSlot: null,
        nudges: 0,
        heardText: "",
        tellNote: null,
        timers: {},
      };
      run.current = r;

      conv.onChange((event) => {
        if (!isCurrent(r)) return;
        switch (event.type) {
          case "tracks-changed":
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
              if (event.isSpeaking && r.stage === "opening") r.openingStarted = true;
              if (!event.isSpeaking) {
                r.avatarStoppedAt = now;
                r.userStartedAt = null;
                if (r.stage === "opening" && r.openingStarted) beginStatement(r);
              }
              break;
            }
            r.userSpeaking = event.isSpeaking;
            if (event.isSpeaking) {
              if (r.avatarSpeaking) r.talkovers += 1;
              if (r.avatarStoppedAt !== null && r.userStartedAt === null) r.userStartedAt = now;
              clearTimer(r, "silence");
              clearTimer(r, "nudge");
              if (r.stage === "statement") {
                if (r.stmt.lastEnd !== null) r.stmt.pauses.push(now - r.stmt.lastEnd);
                r.stmt.segStart = now;
              }
            } else if (r.stage === "statement" && r.stmt.segStart !== null) {
              r.stmt.speechMs += now - r.stmt.segStart;
              r.stmt.segStart = null;
              r.stmt.lastEnd = now;
              setSpeechSecs(Math.floor(r.stmt.speechMs / 1000));
              if (r.stmt.speechMs >= MIN_SPEECH_MS * 2) setTimer(r, "silence", END_SILENCE_MS, () => void endStatement(r));
            } else if (r.stage === "confront" && r.pendingSlot) {
              // They've answered; if the detective doesn't log it, nudge her.
              setTimer(r, "nudge", NUDGE_AFTER_MS, () => {
                if (r.pendingSlot && r.nudges < 2) {
                  r.nudges += 1;
                  say(r, `The guest has answered. Do not speak. Call log_answer now for slot "${r.pendingSlot}".`);
                }
              });
            }
            break;
          }
          case "join-slow":
            setNotice("Still connecting. A VPN or privacy extension can block the call. Try turning it off.");
            break;
          case "network-changed":
            setNotice(event.quality === "good" ? null : event.quality === "lost" ? "Connection lost. Trying to reconnect." : "Your connection is weak, so the detective may lag.");
            break;
          case "mic-silent-changed":
            setNotice(event.silent ? "Your microphone is on but silent. Check that the right one is selected." : null);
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
        if (event.type === "session.started") {
          r.started = true;
          maybeOpen(r);
        }
        if (event.type === "session.input_transcript.delta" && r.stage === "statement") {
          r.stmt.text += String(event.delta ?? "");
          setLiveText(r.stmt.text);
        }
      });

      conv.onToolCall(async (call) => {
        const { output, reply } = await runTool(r, call);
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
        setProblem(explain(e));
        setPhase("error");
        setCardVisible(false);
        await teardown();
      }
    },
    [beginStatement, endStatement, maybeOpen, runTool, say, settle, teardown],
  );

  const finishStatement = useCallback(() => {
    const r = run.current;
    if (r) void endStatement(r);
  }, [endStatement]);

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
    setListening(false);
    setReading(false);
  }, [teardown]);

  useEffect(() => () => void teardown(), [teardown]);

  return {
    videoRef, audioRef, phase, card, cardVisible, board, result, problem, notice, speaking, endNote, startedAt,
    listening, reading, liveText, speechSecs, exhibit, tells, hedgeTerms, statementStart, heard,
    start, hangUp, reset, finishStatement,
  };
}
