import { useCallback, useEffect, useRef, useState } from "react";
import { createNuanceConversation, type ToolCall } from "@nuancelabs/js-sdk";
import { api, explain, type Board, type Card, type Problem, type Result } from "./api";

type Conversation = ReturnType<typeof createNuanceConversation>;
export type Phase = "idle" | "briefing" | "live" | "verdict" | "ended" | "error";

/** How long the evening card stays up. Design timer, not an API wait. */
export const CARD_MS = 30_000;

/** Everything that belongs to one conversation, so a stale one can't touch the UI. */
type Run = {
  conv: Conversation;
  gameId: string;
  opening: string;
  presented: boolean;
  started: boolean;
  cardDone: boolean;
  opened: boolean;
  finished: boolean;
  avatarStoppedAt: number | null;
  userStartedAt: number | null;
  timer: number | null;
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

  const isCurrent = (r: Run) => run.current === r;

  const teardown = useCallback(async () => {
    const r = run.current;
    run.current = null;
    if (!r) return;
    if (r.timer) window.clearTimeout(r.timer);
    try {
      await r.conv.disconnect();
    } catch {
      /* already gone */
    }
  }, []);

  const maybeOpen = useCallback((r: Run) => {
    if (!isCurrent(r) || r.opened || !(r.presented && r.started && r.cardDone)) return;
    r.opened = true;
    setPhase("live");
    setStartedAt(Date.now());
    void r.conv.append("thinking", "The guest's evening card is now hidden. They are working from memory.");
    void r.conv.sendInterfaceEvent({ type: "response.create", response: { instructions: r.opening } });
  }, []);

  /** Partial score if the call ended before the persona finished the game. */
  const settle = useCallback(async (r: Run, note: string | null) => {
    if (!isCurrent(r)) return;
    if (!r.finished) {
      r.finished = true;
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
    if (isCurrent(r)) setPhase("ended");
  }, []);

  const runTool = useCallback(async (r: Run, call: ToolCall): Promise<Record<string, unknown>> => {
    const args = call.arguments ?? {};
    try {
      if (call.name === "next_beat") {
        const res = await api.beat(r.gameId);
        setBoard(res.board);
        return res.beat;
      }
      if (call.name === "log_answer") {
        const { slot, verdict, quote } = args;
        if (typeof slot !== "string" || typeof verdict !== "string" || typeof quote !== "string") {
          return { error: { message: "log_answer needs slot, verdict and quote as text." } };
        }
        let latency: number | undefined;
        if (r.avatarStoppedAt !== null && r.userStartedAt !== null && r.userStartedAt >= r.avatarStoppedAt) {
          latency = Math.round(r.userStartedAt - r.avatarStoppedAt);
        }
        const res = await api.answer(r.gameId, { slot, verdict, quote, latency_ms: latency });
        setBoard(res.board);
        r.userStartedAt = null;
        return { ok: true, ...(res.retry ? { retry: res.retry } : {}), ...(res.hesitation ? { hesitation: res.hesitation } : {}) };
      }
      if (call.name === "finish") {
        const res = await api.finish(r.gameId);
        r.finished = true;
        setResult(res.result);
        setBoard(res.board);
        setPhase("verdict");
        const { evidence: _evidence, ...compact } = res.result;
        return compact;
      }
      return { error: { message: `Unknown tool ${call.name}.` } };
    } catch (e) {
      const p = explain(e);
      const message = (e as { message?: string }).message;
      // A game error carries a sentence the persona can speak; anything else is generic.
      return { error: { message: (e as { code?: string }).code === "no_game" ? p.detail : message || p.detail } };
    }
  }, []);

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
      setCardVisible(true);

      const conv = createNuanceConversation({
        token: api.token,
        mediaDevices: { cameraEnabled: opts.camera ?? true },
      });
      const r: Run = {
        conv,
        gameId: game.game_id,
        opening: game.opening,
        presented: false,
        started: false,
        cardDone: false,
        opened: false,
        finished: false,
        avatarStoppedAt: null,
        userStartedAt: null,
        timer: null,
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
            if (event.participant === "avatar" && !event.isSpeaking) {
              r.avatarStoppedAt = now;
              r.userStartedAt = null;
            }
            if (event.participant === "user" && event.isSpeaking && r.avatarStoppedAt !== null && r.userStartedAt === null) {
              r.userStartedAt = now;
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
      });

      conv.onToolCall(async (call) => {
        const output = await runTool(r, call);
        if (!isCurrent(r)) return;
        await conv.sendToolResult(call.callId, output).catch(() => undefined);
      });

      r.timer = window.setTimeout(() => {
        r.cardDone = true;
        if (isCurrent(r)) setCardVisible(false);
        maybeOpen(r);
      }, CARD_MS);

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
    [maybeOpen, runTool, settle, teardown],
  );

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

  useEffect(() => () => void teardown(), [teardown]);

  return { videoRef, audioRef, phase, card, cardVisible, board, result, problem, notice, speaking, endNote, startedAt, start, hangUp, reset };
}
