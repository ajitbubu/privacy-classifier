import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { Overview as OverviewData } from "../api/types";
import { mockFetch } from "../test/mockApi";
import { AsRole } from "../test/asRole";
import { attentionCopy, greeting, Overview } from "./Overview";

const NOW = Date.now();
const WEEK = 7 * 86_400_000;

export function overviewData(extra: Partial<OverviewData> = {}): OverviewData {
  return {
    generated_ms: NOW,
    weeks: Array.from({ length: 8 }, (_, i) => ({ start_ms: NOW - (8 - i) * WEEK,
                                                 found: i === 7 ? 12 : 0, redacted: i === 7 ? 9 : 0 })),
    uploads: { found: 12, redacted: 9, not_redacted: 1, awaiting: 2, files: 5 },
    sources: { connected: 2, failing: 1, assets_scanned: 40, values: 31 },
    categories: [
      { id: "pi", found: 10, redacted: 8, source_values: 20 },
      { id: "phi", found: 0, redacted: 0, source_values: 0 },
      { id: "pfi", found: 2, redacted: 1, source_values: 10 },
      { id: "sens", found: 0, redacted: 0, source_values: 0 },
      { id: "oid", found: 0, redacted: 0, source_values: 0 },
      { id: "cred", found: 0, redacted: 0, source_values: 1 },
    ],
    regulations: [
      { id: "DPDP_INDIA", label: "DPDP Act 2023", found: 12, redacted: 9, upload_scans: 1, sources: 2 },
      { id: "HIPAA", label: "HIPAA", found: 0, redacted: 0, upload_scans: 0, sources: 0 },
    ],
    hotspots: [
      { kind: "source", id: "s1", name: "share", source_kind: "fs", unit: "values", unredacted: 31,
        top_category: "pi", risk: "high" },
      { kind: "upload", id: "u1", name: "Q3 records", source_kind: "upload", unit: "items",
        unredacted: 3, top_category: "pfi", risk: "medium" },
    ],
    active_scans: { count: 1, scans: [{ id: "u2", name: "HR forms", state: "running",
                                        files_finished: 1, files_total: 4 }] },
    attention: [
      { kind: "awaiting_review", tone: "warning", count: 2, scans: 1, scan_id: "u1", scan_name: "Q3 records" },
      { kind: "source_failed", tone: "destructive", source_id: "s2", source_name: "crm-db",
        error_code: null },
    ],
    truncated: false,
    ...extra,
  };
}

function renderPage() {
  return render(<AsRole role="reviewer"><MemoryRouter><Overview /></MemoryRouter></AsRole>);
}

afterEach(() => vi.unstubAllGlobals());

describe("Overview", () => {
  // web W26 (PRD V4), web K15
  it("shows upload items and source values apart, never added together", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    const kpis = await screen.findByRole("region", { name: "Key numbers" });
    await within(kpis).findByText("Found in Uploads");
    expect(kpis.textContent).toContain("12");
    expect(kpis.textContent).toContain("31 values more in sources");
    expect(kpis.textContent).toContain("75%");  // 9 of 12 upload items
    expect(kpis.textContent).toContain("1 needs attention");
    expect(kpis.textContent).toContain("5 uploaded · 40 in sources");
    expect(screen.getByText("Total: 9 of 12 redacted. 3 still need action.")).toBeTruthy();
  });

  it("greets the signed-in person by name, not the canvas's sample name", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    expect(await screen.findByText(/, asha$/)).toBeTruthy();
    expect(screen.queryByText(/Priya/)).toBeNull();
    expect([greeting(9), greeting(14), greeting(20)]).toEqual(
      ["Good morning", "Good afternoon", "Good evening"]);
  });

  it("lists what needs attention, linking only to pages that exist", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    const section = await screen.findByRole("region", { name: /Needs Your Attention/ });
    const review = within(section).getByRole("link", { name: /2 items awaiting review/ });
    expect(review.getAttribute("href")).toBe("/scans/u1/results");
    expect(within(section).getByText("crm-db couldn't be scanned")).toBeTruthy();
    expect(within(section).getAllByRole("link")).toHaveLength(1);  // no Sources page yet
  });

  it("says when nothing is waiting, without calling the data safe", async () => {
    mockFetch({ "GET /v1/overview": overviewData({ attention: [] }) });
    renderPage();
    expect(await screen.findByText("No reviews, failures or secrets are waiting.")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/\bsafe\b|compliant|protected/i);
  });

  // web K16
  it("ranks hotspots with their unit and risk", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows[0].textContent).toContain("share");
    expect(rows[0].textContent).toContain("31 values");
    expect(rows[0].textContent).toContain("High");
    expect(rows[1].textContent).toContain("3 items");
    expect(within(rows[1]).getByRole("link", { name: "Q3 records" }).getAttribute("href"))
      .toBe("/scans/u1/results");
  });

  it("shows active scans with progress by files", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    const bar = await screen.findByRole("progressbar", { name: "HR forms progress" });
    expect(bar.getAttribute("aria-valuenow")).toBe("25");
    expect(screen.getByRole("link", { name: "View All 1" }).getAttribute("href")).toBe("/scans");
  });

  // web K12: the regulation tiles are the packs the API sends, nothing more.
  it("shows each built pack's share of upload items redacted", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    expect(await screen.findByRole("img", { name: "DPDP Act 2023: 75% of upload items redacted" })).toBeTruthy();
    expect(screen.getByText("Nothing of this pack found yet")).toBeTruthy();
    expect(screen.queryByText("PCI DSS")).toBeNull();
  });

  it("asks for the chosen period", async () => {
    const fetchMock = mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    await screen.findByRole("region", { name: "Key numbers" });
    expect(String(fetchMock.mock.calls[0][0])).toBe("/api/v1/overview?weeks=8");
  });

  it("words every kind of attention item", () => {
    expect(attentionCopy({ kind: "secrets", tone: "warning", items: 2, values: 1 }).fix)
      .toBe("2 items in uploads not redacted, 1 value in connected sources. Review them and rotate them.");
    expect(attentionCopy({ kind: "scan_failed", tone: "destructive", scan_id: "x", scan_name: "Q" }))
      .toMatchObject({ title: "Q failed", to: "/scans/x/results" });
    expect(attentionCopy({ kind: "awaiting_review", tone: "warning", count: 5, scans: 3,
                           scan_id: "x", scan_name: "Q" }).fix).toBe("In 3 scans. Q has the most.");
  });
});
