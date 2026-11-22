// Regression: usePoll used setInterval with no in-flight guard, so on a large
// scan a /results request slower than the interval let requests pile up.
// Found by /review on 2026-11-14 (PR #1).
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { usePoll } from "./usePoll";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("usePoll", () => {
  // Review of PR #9: a slow answer to an older request (the original text, asked for before
  // Hide Original) must never replace the newer one
  it("keeps only the latest request's answer", async () => {
    const answers: Record<string, (value: string) => void> = {};
    const { result, rerender } = renderHook(({ mode }) => usePoll(
      () => new Promise<string>((resolve) => { answers[mode] = resolve; }), null, [mode]),
      { initialProps: { mode: "original" } });
    rerender({ mode: "shapes" });
    await act(async () => { answers.shapes("shapes"); });
    await act(async () => { answers.original("original"); });  // late
    expect(result.current.data).toBe("shapes");
  });

  it("skips a tick while the previous request is still running", async () => {
    let finish: (value: number) => void = () => {};
    const load = vi.fn(() => new Promise<number>((resolve) => { finish = resolve; }));
    renderHook(() => usePoll(load, 1000));
    expect(load).toHaveBeenCalledTimes(1);
    await act(async () => { vi.advanceTimersByTime(3500); });  // three ticks, still waiting
    expect(load).toHaveBeenCalledTimes(1);
    await act(async () => { finish(1); });
    await act(async () => { vi.advanceTimersByTime(1000); });  // next tick polls again
    expect(load).toHaveBeenCalledTimes(2);
  });

  // PRD P7
  it("keeps polling on schedule when requests are fast", async () => {
    const load = vi.fn(() => Promise.resolve(1));
    renderHook(() => usePoll(load, 1000));
    await act(async () => {});  // the request made on mount has answered
    for (let i = 0; i < 3; i++) {
      await act(async () => { vi.advanceTimersByTime(1000); });
    }
    expect(load).toHaveBeenCalledTimes(4);
  });

  it("still runs an explicit refresh while a poll is running", async () => {
    const load = vi.fn(() => new Promise<number>(() => {}));
    const { result } = renderHook(() => usePoll(load, 1000));
    await act(async () => { void result.current.refresh(); });  // after a user action
    expect(load).toHaveBeenCalledTimes(2);
  });
});
