import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { Coverage, ScanState } from "../api/types";
import { CAPABILITY, COVERAGE, DOWNLOAD, INVENTORY, OUTCOME, SCAN_STATES, StatusBadge, TIER } from "./badges";

const DS_VARIANTS = ["accent", "default", "destructive", "ghost", "info", "link", "outline",
                     "secondary", "success", "warning"];

// Every state the backend can report (store.py / api.py). Adding one there
// without a badge here fails this test (ui ET6 badge-map drift test).
const BACKEND_SCAN_STATES: ScanState[] = ["draft", "queued", "running", "pausing", "paused",
                                          "completed", "stopped", "failed"];
const BACKEND_COVERAGE: Coverage[] = ["scanned", "partial", "failed", "not_scanned"];
const BACKEND_OUTCOMES = ["queued", "running", "verified", "not_redacted", "failed"];

describe("state → badge map", () => {
  it("covers every backend state", () => {
    expect(BACKEND_SCAN_STATES.filter((s) => !(s in SCAN_STATES))).toEqual([]);
    expect(BACKEND_COVERAGE.filter((c) => !(c in COVERAGE))).toEqual([]);
    expect(BACKEND_OUTCOMES.filter((o) => !(o in OUTCOME))).toEqual([]);
  });

  it("uses only real design-system variants", () => {
    for (const map of [SCAN_STATES, COVERAGE, OUTCOME, CAPABILITY, DOWNLOAD]) {
      for (const spec of Object.values(map)) expect(DS_VARIANTS).toContain(spec.variant);
    }
  });

  it("never shows coverage in the success colour (ui design 2A)", () => {
    expect(Object.values(COVERAGE).map((s) => s.variant)).not.toContain("success");
  });

  // Regression: a scan with zero findings still showed a green "Completed" badge
  // above the neutral zero-findings card (CLAUDE.md: zero findings never imply
  // safe). Found by /review on 2026-11-14 (PR #1).
  it("never shows a scan state in the success colour", () => {
    expect(Object.values(SCAN_STATES).map((s) => s.variant)).not.toContain("success");
  });

  // web W63 (design DD9): only a found tier is a risk; nothing found has no risk badge and no
  // Inventory state is ever success-coloured
  it("has risk badges for found tiers only, and no success colour in the Inventory", () => {
    expect(Object.keys(TIER)).toEqual(["RESTRICTED", "CONFIDENTIAL"]);
    expect(Object.values(TIER).map((t) => t.label)).not.toContain("Low");
    expect(Object.values(INVENTORY).map((s) => s.variant)).not.toContain("success");
    expect(INVENTORY.column_names_only.variant).toBe("outline");
  });

  it("renders the label as text with a decorative icon", () => {
    const { container } = render(<StatusBadge spec={OUTCOME.verified} />);
    expect(screen.getByText("Re-scanned, verified")).toBeTruthy();
    expect(container.querySelector(".dsg-badge--success")).not.toBeNull();
    expect(container.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
  });
});
