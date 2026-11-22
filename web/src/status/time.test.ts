import { describe, expect, it } from "vitest";
import type { Scan } from "../api/types";
import { activeMs, filesPerMinute, timeLeft } from "./time";

const NOW = 10_000_000;
const scan = (extra: Partial<Scan>): Scan => ({
  id: "s1", name: "Q3", state: "running", control: null, created_by: "priya", created_ms: 0,
  started_ms: 1_000, finished_ms: null, expires_ms: NOW * 2, files_total: 100, files_state: "present",
  error_code: null, config: { pack: "GDPR" } as Scan["config"], active_ms: 0, segment_started_ms: null,
  ...extra,
});

describe("scan timing (web W5)", () => {
  // PRD P3: a pause is not counted
  it("counts the stored active time plus the running segment, not the wall clock", () => {
    expect(activeMs(scan({ active_ms: 60_000, segment_started_ms: NOW - 30_000 }), NOW)).toBe(90_000);
    expect(activeMs(scan({ state: "paused", active_ms: 60_000 }), NOW)).toBe(60_000);
    // A scan from before active time was recorded: the wall clock, as before.
    expect(activeMs(scan({ state: "completed", finished_ms: 61_000 }), NOW)).toBe(60_000);
    // Review of PR #9: a full rescan waiting in the queue has not scanned yet.
    expect(activeMs(scan({ state: "queued", active_ms: 0, started_ms: 1_000 }), NOW)).toBe(0);
  });

  // PRD P4: "Estimating…" until 5% of the files and 30 s of active time
  it("estimates only after 5% of the files and 30 seconds", () => {
    const running = (finished: number, active: number) =>
      timeLeft(scan({ active_ms: active, segment_started_ms: NOW }), finished, NOW);
    expect(running(0, 120_000)).toBe("Estimating…");
    expect(running(4, 120_000)).toBe("Estimating…");   // 4% of 100
    expect(running(10, 20_000)).toBe("Estimating…");   // under 30 s
    expect(running(10, 60_000)).toBe("About 9 min");   // 6 s a file, 90 left
    expect(timeLeft(scan({ state: "paused" }), 10, NOW)).toBe("After you resume");
    expect(timeLeft(scan({ state: "completed" }), 100, NOW)).toBe("—");
  });

  // PRD P8
  it("gives files per minute of active time once a minute has passed", () => {
    expect(filesPerMinute(scan({ active_ms: 120_000 }), 30, NOW)).toBe(15);
    expect(filesPerMinute(scan({ active_ms: 30_000 }), 30, NOW)).toBeNull();
  });
});
