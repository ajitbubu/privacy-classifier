import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import "../ds";
import type { Health } from "../api/types";
import { SystemBanner, systemProblem } from "./SystemBanner";

const health = (worker: Health["worker"]): Health =>
  ({ api: "ok", worker, worker_last_seen_ms: null, now_ms: 0 });

describe("system banner", () => {
  it("picks the most important problem", () => {
    expect(systemProblem(null, true, true)).toBe("api_unreachable");
    expect(systemProblem(health("stale"), false, true)).toBe("worker_offline");
    expect(systemProblem(health("never_seen"), false, false)).toBeNull();  // nothing is waiting
    expect(systemProblem(health("ok"), false, true)).toBeNull();
    expect(systemProblem(health("not_configured"), false, false)).toBe("not_configured");
  });

  it("uses the approved copy and offers Retry Now", () => {
    const onRetry = vi.fn();
    const { rerender } = render(<SystemBanner problem="api_unreachable" onRetry={onRetry} />);
    expect(screen.getByRole("status").textContent).toContain(
      "Can't reach the scanning service. Your scans are safe; we'll reconnect automatically.");
    screen.getByRole("button", { name: "Retry Now" }).click();
    expect(onRetry).toHaveBeenCalled();
    rerender(<SystemBanner problem="worker_offline" onRetry={onRetry} />);
    expect(screen.getByRole("status").textContent).toContain("python -m pii_app.worker");
  });
});
