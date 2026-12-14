import {
  ActiveSessionError,
  ApiError,
  JoinTimeoutError,
  LegalRequiredError,
  MaintenanceError,
  MediaAccessError,
  PolicyCurfewError,
  WebRTCUnavailableError,
} from "@nuancelabs/js-sdk";

export type Fact = { id: string; label: string; text: string };
export type Card = { title: string; blurb: string; incident_time: string; facts: Fact[] };
export type Exhibit = { kind: string; text: string };
export type Entry = {
  slot: string;
  kind: "ask" | "confront" | "revision" | "trap" | "derive";
  verdict: "matches" | "contradicts" | "unclear" | "missing";
  quote: string;
  label: string;
  latency_ms: number | null;
  shown: string | null;
  value: string | null; // what the player claimed (e.g. "9:15 PM"), for the timeline
  claim_true?: boolean; // a trap whose claim was true
};
export type Pin = { slot: string; label: string; value: string; verdict: "matches" | "contradicts"; quote: string; previous?: string[] };
export type Moment = { label: string; quote: string; kind: string };
export type Board = {
  phase: "interview" | "done";
  elapsed: number;
  finished: boolean;
  pending: { slot: string; kind: string; exhibit: Exhibit | null; rapid?: boolean } | null;
  entries: Entry[];
};
export type Tells = {
  words: number;
  hedges: number;
  hedge_terms: Record<string, number>;
  restarts: number;
  fillers: number;
  avg_turn_words: number | null;
  wpm: number | null;
  long_pauses: number;
  longest_pause_ms: number | null;
  talkovers: number;
  connectors?: number;
  reasons?: number;
  sensory?: number;
  specifics?: number;
  answers?: number;
};
export type Rating = { score: number; word: string };
export type Scorecard = {
  face?: (Rating & { smiles: number | null; brows: number | null; away: number | null }) | null;
  story?: (Rating & { connectors: number | null; reasons: number | null; vivid: number | null; specifics: number | null }) | null;
  answers: Rating | null;
  detail: (Rating & { words_per_answer: number | null; volunteered: number }) | null;
  fillers: (Rating & { fillers: number | null; restarts: number | null }) | null;
  convincing: Rating | null;
};
export type Result = {
  score: number | null;
  outcome: "cleared" | "charged" | null;
  pass_score: number;
  rank?: string | null;
  face?: { smiles: number; brows: number; tense: number; away: number; lost: number; away_s: number; tainted: string[]; answers: number; clean: number } | null;
  charge?: string | null;
  moments?: { best: Moment | null; worst: Moment | null };
  say: string;
  statement: string;
  summary: string;
  scorecard: Scorecard;
  revisions: { label: string; versions: string[] }[];
  highlights: string[];
  parts: Record<string, { right: number; of: number }>;
  hesitations: { count: number; of: number; slowest_ms: number | null };
  tells: Tells | null;
  evidence: Entry[];
};

/** A failure from our own server, keeping what Nuance told us. */
export class ServerError extends Error {
  constructor(
    public status: number,
    public code: string | null,
    message: string,
    public retryAfter: number | null = null,
  ) {
    super(message);
  }
}

async function call<T>(path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      method: "POST",
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ServerError(0, "offline", "Can't reach the server");
  }
  if (!response.ok) {
    let data: Record<string, unknown> = {};
    try {
      data = await response.json();
    } catch {
      /* not JSON */
    }
    const detail = (data.detail ?? {}) as Record<string, unknown>;
    const code = (data.code ?? detail.code ?? data.error ?? null) as string | null;
    const message = String(data.message ?? detail.message ?? "Request failed");
    const retry = (data.retry_after_seconds ?? null) as number | null;
    throw new ServerError(response.status, code, message, retry);
  }
  return (await response.json()) as T;
}

export const api = {
  newGame: () =>
    call<{ game_id: string; card: Card; prompts: { opening: string; intro: string; question: string; prod: string }; first: { kind: string; slot?: string; exhibit?: Exhibit; say?: string }; mood: string; hedge_terms: string[] }>("/api/game/new"),
  turn: (id: string, text: string, latencyMs?: number) =>
    call<{ resolved: boolean; final: boolean; heard: Pin[]; board: Board }>(`/api/game/${id}/turn`, { text, latency_ms: latencyMs ?? null }),
  hear: (id: string, text: string) => call<{ heard: Pin[] }>(`/api/game/${id}/hear`, { text }),
  tells: (id: string, body: { transcript: string; speech_ms: number; pauses_ms: number[]; talkovers: number; turn_words: number[]; face?: { events: { kind: string; slot: string | null; ms: number }[]; frames: number; present: number } }) =>
    call<{ tells: Tells; note: string | null }>(`/api/game/${id}/tells`, body),
  beat: (id: string, notes: string[]) =>
    call<{ beat: { kind: string; slot?: string; exhibit?: Exhibit }; prompt: string | null; board: Board }>(`/api/game/${id}/beat`, { notes }),
  answer: (id: string, body: { slot?: string; verdict: string; quote: string; latency_ms?: number; seq?: number; face?: string[] }) =>
    call<{ ok: boolean; board: Board; beat: { kind: string; slot?: string; exhibit?: Exhibit }; next: Record<string, unknown> | null; heard: Pin[] }>(`/api/game/${id}/answer`, body),
  finish: (id: string, cutoff = false) => call<{ result: Result; prompt: string; board: Board }>(`/api/game/${id}/finish${cutoff ? "?cutoff=true" : ""}`),
  token: async (): Promise<string> => {
    const data = await call<{ token: string }>("/api/nuance-token");
    return data.token;
  },
};

export type Problem = {
  title: string;
  detail: string;
  retryable: boolean;
  noCamera?: boolean; // offer "continue without camera"
  waitSeconds?: number | null;
};

/** Plain words for whatever went wrong. Branches on type and code, never on message text. */
export function explain(error: unknown): Problem {
  if (error instanceof MediaAccessError) {
    const what = error.device === "camera" ? "camera" : "microphone";
    if (error.reason === "permission-denied") {
      return {
        title: `The ${what} is blocked`,
        detail: `Allow the ${what} for this site (the icon next to the address bar), then press Start again.${
          what === "camera" ? " Or continue without the camera." : " The game is played out loud, so it needs the microphone."
        }`,
        retryable: true,
        noCamera: what === "camera",
      };
    }
    if (error.reason === "device-not-found") {
      return { title: `No ${what} found`, detail: `Plug one in or enable it, then press Start again.`, retryable: true, noCamera: what === "camera" };
    }
    if (error.reason === "device-in-use") {
      return { title: `The ${what} is in use`, detail: `Another app or tab is using it. Close that, then press Start again.`, retryable: true, noCamera: what === "camera" };
    }
    return { title: `The ${what} didn't open`, detail: "Check your browser's permissions, then press Start again.", retryable: true, noCamera: what === "camera" };
  }
  if (error instanceof WebRTCUnavailableError) {
    return { title: "This browser can't make the call", detail: "WebRTC is turned off. Turn it on, or open this page in Chrome.", retryable: false };
  }
  if (error instanceof JoinTimeoutError) {
    return { title: "The call didn't connect", detail: "A VPN or a privacy extension is the usual cause. Turn it off for this page and press Start again.", retryable: true };
  }
  if (error instanceof PolicyCurfewError) {
    return { title: "New games are paused for you", detail: "Too many games were stopped by the safety checks. Try again later.", retryable: false, waitSeconds: error.retryAfterSeconds };
  }
  if (error instanceof LegalRequiredError) {
    return { title: "The game is unavailable", detail: "The account behind this app hasn't finished setup with Nuance. This is the owner's to fix, not yours.", retryable: false };
  }
  if (error instanceof MaintenanceError) {
    return { title: "Down for maintenance", detail: error.message, retryable: true };
  }
  if (error instanceof ActiveSessionError) {
    return { title: "The game is full right now", detail: "Too many games are running at once. Try again in a minute.", retryable: true };
  }
  const known = error instanceof ApiError ? { status: error.status, code: error.code, retry: error.retryAfterSeconds } : error instanceof ServerError ? { status: error.status, code: error.code, retry: error.retryAfter } : null;
  if (known) return explainCode(known.status, known.code, known.retry);
  return { title: "Something went wrong", detail: "Press Start to try again. If it keeps happening, reload the page.", retryable: true };
}

function explainCode(status: number, code: string | null, retry: number | null): Problem {
  switch (code) {
    case "capacity_unavailable":
    case "busy":
    case "unavailable":
      return { title: "Detective Mira is busy", detail: "Nuance has no free seat right now. Nothing was used.", retryable: true, waitSeconds: retry ?? 3 };
    case "rate_limited":
      return { title: "Slow down a moment", detail: "You pressed Start a lot in a short time. Wait a few seconds, then try again.", retryable: true, waitSeconds: retry ?? 10 };
    case "concurrency_limit":
    case "start_limit":
      return { title: "Too many games right now", detail: "The hourly or simultaneous limit is reached. Try again shortly.", retryable: true, waitSeconds: retry };
    case "credits_spent":
      return { title: "The game is out of credits", detail: "Today's credits are used up. They renew daily (UTC).", retryable: false };
    case "legal_blocked":
      return { title: "Not available in your region", detail: "Nuance Live isn't offered where you are.", retryable: false };
    case "not_authenticated":
      return { title: "That game expired", detail: "Press Start for a fresh one.", retryable: true };
    case "maintenance":
      return { title: "Down for maintenance", detail: "Try again in a little while.", retryable: true };
    case "offline":
      return { title: "Can't reach the server", detail: "Check your connection, then press Start again.", retryable: true };
    case "no_game":
      return { title: "That game expired", detail: "Press Start for a new one.", retryable: true };
    case "nuance_unreachable":
      return { title: "Can't reach Nuance", detail: "Their service didn't answer. Try again in a moment.", retryable: true, waitSeconds: 5 };
    default:
      if (status === 401 || status === 403) return { title: "The game can't start", detail: "The server's credentials were refused. This is the owner's to fix.", retryable: false };
      return { title: "Couldn't start the game", detail: "Press Start to try again.", retryable: true };
  }
}
