/**
 * Scan timing shared by Scan in Progress and Running Scans (web W5).
 *
 * PRD P3: elapsed is the active scanning time, without pauses: the stored active_ms plus the
 * segment a worker is in now. A scan from before active time was recorded (active_ms 0, no
 * segment, but started) falls back to the wall clock.
 * PRD P4: the estimate appears only once 5% of the files are done and 30 seconds of active
 * time have passed; before that it says "Estimating…", never a guess.
 */
import { formatDuration } from "../format";
import type { Scan } from "../api/types";

export const ESTIMATE_AFTER_PCT = 5;
export const ESTIMATE_AFTER_MS = 30_000;

export function activeMs(scan: Scan, now: number): number {
  const active = scan.active_ms ?? 0;
  if (scan.segment_started_ms) return active + Math.max(0, now - scan.segment_started_ms);
  // A scan from before W5 has no active time: the wall clock. Not a queued one: a full rescan
  // waiting to start has active time 0 and its first run's start (review of PR #9).
  if (!active && scan.started_ms && scan.state !== "queued") {
    return (scan.finished_ms ?? now) - scan.started_ms;
  }
  return active;
}

/** An estimate in words: "About 12 min", or "Less than a minute" (never "About Under a minute"). */
export function aboutLeft(ms: number): string {
  return ms < 60_000 ? "Less than a minute" : `About ${formatDuration(ms)}`;
}

/** The estimate in ms for a running scan, once there is one (PRD P4); null otherwise. */
export function leftMs(scan: Scan, finished: number, now: number): number | null {
  if (scan.state !== "running" || !scan.files_total) return null;
  const active = activeMs(scan, now);
  const pct = (finished / scan.files_total) * 100;
  if (finished === 0 || pct < ESTIMATE_AFTER_PCT || active < ESTIMATE_AFTER_MS) return null;
  return (active / finished) * (scan.files_total - finished);
}

/** "About 12 min", "Estimating…", "After you resume", or "—" when there is nothing to estimate. */
export function timeLeft(scan: Scan, finished: number, now: number): string {
  if (scan.state === "paused" || scan.state === "pausing") return "After you resume";
  if (scan.state !== "running" || !scan.files_total) return "—";
  const left = leftMs(scan, finished, now);
  return left === null ? "Estimating…" : aboutLeft(left);
}

/** PRD P8: files per minute of active time, once a minute of it has passed. */
export function filesPerMinute(scan: Scan, finished: number, now: number): number | null {
  const active = activeMs(scan, now);
  return active > 60_000 && finished ? finished / (active / 60_000) : null;
}
