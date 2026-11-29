import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import { mockFetch } from "../test/mockApi";
import { overviewData } from "../test/overview";
import { AsRole } from "../test/asRole";
import { attentionCopy, greeting, Overview } from "./Overview";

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
    expect(kpis.textContent).toContain("31 values in sources, counted apart");  // web K15: never "more"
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

  it("lists what needs attention, each linking to where it is fixed", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    const section = await screen.findByRole("region", { name: /Needs Your Attention/ });
    const review = within(section).getByRole("link", { name: /2 items awaiting review/ });
    expect(review.getAttribute("href")).toBe("/scans/u1/results");
    expect(within(section).getByText("crm-db couldn't be scanned")).toBeTruthy();
    expect(within(section).getByRole("link", { name: /crm-db couldn't be scanned/ }).getAttribute("href"))
      .toBe("/sources");  // web W22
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
    // web W39: the period is a switch of 4, 8 and 12 weeks
    const period = screen.getByRole("radiogroup", { name: "Period for the weekly chart" });
    expect((within(period).getByRole("radio", { name: "8 weeks" }) as HTMLInputElement).checked).toBe(true);
    await userEvent.setup().click(within(period).getByRole("radio", { name: "12 weeks" }));
    await waitFor(() => expect(fetchMock.mock.calls.map(([u]) => String(u)))
      .toContain("/api/v1/overview?weeks=12"));
  });

  // web W39: a trend only where there is a weekly series (found and redacted), said in words
  // The caption names what each line plots and its weeks; colours follow the weekly chart.
  it("draws trends for found and redacted only", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    const kpis = await screen.findByRole("region", { name: "Key numbers" });
    await within(kpis).findByText("Line: found by week, last 8 weeks");
    expect(within(kpis).getByText("Line: items redacted by week, last 8 weeks")).toBeTruthy();
    expect([...kpis.querySelectorAll("svg.sparkline")].map((s) => s.getAttribute("class")))
      .toEqual(["sparkline sparkline--tint", "sparkline sparkline--primary"]);
  });

  // web W53 (redesign R3): the weekly chart and the pack panel are folded under More; the key
  // numbers, attention, categories, hotspots and active scans stay on the page.
  it("folds the weekly trend and the regulation packs under More", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    await screen.findByRole("region", { name: "Key numbers" });
    const more = screen.getByText("More").closest("details") as HTMLDetailsElement;
    expect(more.open).toBe(false);
    expect(within(more).getByRole("heading", { name: "Found and Redacted, by Week" })).toBeTruthy();
    expect(within(more).getByRole("heading", { name: "Redaction by Regulation Pack" })).toBeTruthy();
    for (const kept of ["Risk Hotspots", "Active Scans", "Sensitive Data by Category"]) {
      expect(screen.getByRole("heading", { name: kept }).closest("details")).toBeNull();
    }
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
