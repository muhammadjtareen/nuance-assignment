import { describe, expect, it, vi } from "vitest";
import { isOffline, nextLine, retryWhileOffline, type LineState } from "./resilience";

const offlineError = () => Object.assign(new Error("offline"), { code: "offline" });
const noWait = () => Promise.resolve();

describe("retryWhileOffline", () => {
  it("returns at once when the first try works", async () => {
    const fn = vi.fn().mockResolvedValue("ok");
    expect(await retryWhileOffline(fn, { sleep: noWait })).toBe("ok");
    expect(fn).toHaveBeenCalledTimes(1);
  });

  it("tries again while the line is down, and succeeds when it comes back", async () => {
    const fn = vi.fn().mockRejectedValueOnce(offlineError()).mockRejectedValueOnce(offlineError()).mockResolvedValue("ok");
    const sleep = vi.fn(noWait);
    expect(await retryWhileOffline(fn, { retries: 3, waitMs: 1500, sleep })).toBe("ok");
    expect(fn).toHaveBeenCalledTimes(3);
    expect(sleep).toHaveBeenCalledTimes(2);
    expect(sleep).toHaveBeenCalledWith(1500);
  });

  it("gives up after the allowed retries and hands the error on", async () => {
    const fn = vi.fn().mockRejectedValue(offlineError());
    await expect(retryWhileOffline(fn, { retries: 3, sleep: noWait })).rejects.toMatchObject({ code: "offline" });
    expect(fn).toHaveBeenCalledTimes(4); // the first try plus three retries
  });

  it("never retries an error that is not about the line (the game refusing the answer, a 404)", async () => {
    for (const code of ["no_such_question", "no_game", "bad_verdict", undefined]) {
      const fn = vi.fn().mockRejectedValue(Object.assign(new Error("refused"), { code }));
      await expect(retryWhileOffline(fn, { sleep: noWait })).rejects.toThrow("refused");
      expect(fn).toHaveBeenCalledTimes(1);
    }
  });

  it("does not wait before the first try", async () => {
    const sleep = vi.fn(noWait);
    await retryWhileOffline(() => Promise.resolve(1), { sleep });
    expect(sleep).not.toHaveBeenCalled();
  });

  it("recognises only the offline code", () => {
    expect(isOffline(offlineError())).toBe(true);
    expect(isOffline(Object.assign(new Error("x"), { code: "no_game" }))).toBe(false);
    expect(isOffline(null)).toBe(false);
    expect(isOffline("offline")).toBe(false);
  });
});

describe("nextLine", () => {
  const up: LineState = { offline: false, needsReask: false };
  const live = { interviewing: true, hasOpenQuestion: true };

  it("pauses the chasing and tells the guest when the line is lost", () => {
    const r = nextLine(up, "lost", live);
    expect(r.state.offline).toBe(true);
    expect(r.actions).toEqual(["pause-timers", "show-lost-notice"]);
  });

  it("treats the browser going offline the same as the line being lost", () => {
    expect(nextLine(up, "browser-offline", live)).toEqual(nextLine(up, "lost", live));
  });

  it("asks the open question again when the line comes back during the interview", () => {
    const down = nextLine(up, "lost", live).state;
    const r = nextLine(down, "back", live);
    expect(r.state).toEqual({ offline: false, needsReask: false });
    expect(r.actions).toEqual(["clear-notice", "reask"]);
  });

  it("only clears the notice when there is nothing to ask again (before the interview, or between questions)", () => {
    const down = nextLine(up, "lost", live).state;
    expect(nextLine(down, "back", { interviewing: false, hasOpenQuestion: true }).actions).toEqual(["clear-notice"]);
    expect(nextLine(down, "back", { interviewing: true, hasOpenQuestion: false }).actions).toEqual(["clear-notice"]);
  });

  it("acts once when both the SDK and the browser report the same drop and recovery", () => {
    let state = up;
    const first = nextLine(state, "lost", live);
    state = first.state;
    expect(nextLine(state, "browser-offline", live).actions).toEqual([]); // already offline
    const back = nextLine(state, "back", live);
    state = back.state;
    expect(back.actions).toContain("reask");
    expect(nextLine(state, "browser-online", live).actions).toEqual([]); // already back: no second question
  });

  it("does nothing when 'back' arrives but the line never dropped", () => {
    expect(nextLine(up, "back", live)).toEqual({ state: up, actions: [] });
    expect(nextLine(up, "browser-online", live)).toEqual({ state: up, actions: [] });
  });

  it("survives a flapping line: every drop is followed by exactly one re-ask", () => {
    let state = up;
    let reasks = 0;
    for (let i = 0; i < 5; i++) {
      state = nextLine(state, "lost", live).state;
      const back = nextLine(state, "back", live);
      state = back.state;
      reasks += back.actions.filter((a) => a === "reask").length;
    }
    expect(reasks).toBe(5);
    expect(state.offline).toBe(false);
  });
});
