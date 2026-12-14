/**
 * What the page does when the connection drops, as small pure functions so they can be tested without a browser.
 */

/** A request that never left the browser (the page went offline) carries the code "offline". */
export function isOffline(error: unknown): boolean {
  return (error as { code?: string } | null)?.code === "offline";
}

const realSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/**
 * Runs `fn`, and runs it again (up to `retries` more times) only while it fails because the line is down.
 * Any other failure, such as the game refusing the request, is rethrown at once: retrying it would not help.
 * (The server recognises a repeated answer by its number, so a retry is never logged twice.)
 */
export async function retryWhileOffline<T>(fn: () => Promise<T>, opts: { retries?: number; waitMs?: number; sleep?: (ms: number) => Promise<void> } = {}): Promise<T> {
  const { retries = 3, waitMs = 1500, sleep = realSleep } = opts;
  for (let attempt = 0; ; attempt++) {
    try {
      return await fn();
    } catch (error) {
      if (!isOffline(error) || attempt >= retries) throw error;
      await sleep(waitMs);
    }
  }
}

export type LineEvent = "lost" | "back" | "browser-offline" | "browser-online";
export type LineState = { offline: boolean; needsReask: boolean };
export type LineAction = "pause-timers" | "show-lost-notice" | "clear-notice" | "reask";

/**
 * The life of the connection. Losing the line pauses everything that chases the guest and holds back what she would say;
 * getting it back clears the notice and, if there is an open question, has her ask it again (she may have missed the answer).
 * Repeated "back" events, or "back" when the line never dropped, do nothing.
 */
export function nextLine(state: LineState, event: LineEvent, ctx: { interviewing: boolean; hasOpenQuestion: boolean }): { state: LineState; actions: LineAction[] } {
  if (event === "lost" || event === "browser-offline") {
    if (state.offline) return { state, actions: [] };
    return { state: { ...state, offline: true }, actions: ["pause-timers", "show-lost-notice"] };
  }
  if (!state.offline) return { state, actions: [] };
  const reask = ctx.interviewing && ctx.hasOpenQuestion;
  return { state: { offline: false, needsReask: false }, actions: reask ? ["clear-notice", "reask"] : ["clear-notice"] };
}
