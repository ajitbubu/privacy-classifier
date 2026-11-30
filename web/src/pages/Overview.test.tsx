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
    expect(kpis.textContent).toContain("5 files");  // web W75: files uploaded beside the items
    expect(screen.getByText("Total: 9 of 12 redacted. 3 still need action.")).toBeTruthy();
  });

  it("greets the signed-in person by name, not the canvas's sample name", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    expect(await screen.findByText(/, asha\. Posture/)).toBeTruthy();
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

  // web K12, W72: Policies in Use is the packs the API sends whose data types were found
  it("shows the packs in use as tiles, each with its share of upload items redacted", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    const packs = await screen.findByRole("region", { name: "Policies in Use" });
    expect(within(packs).getByText("DPDP Act 2023")).toBeTruthy();
    expect(within(packs).getByText("75% of upload items redacted")).toBeTruthy();
    expect(within(packs).getByText("1 upload · 2 sources")).toBeTruthy();
    expect(within(packs).queryByText("HIPAA")).toBeNull();  // nothing of it found
    expect(screen.queryByText("PCI DSS")).toBeNull();
  });

  it("asks for the chosen period", async () => {
    const fetchMock = mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    await screen.findByRole("region", { name: "Key numbers" });
    expect(String(fetchMock.mock.calls[0][0])).toBe("/api/v1/overview?weeks=8");
    // web W39, W72: the period is the design system's select: 4, 8 or 12 weeks
    const period = screen.getByRole("group", { name: "Period for the weekly chart" });
    expect(within(period).getByRole("button").textContent).toContain("Last 8 weeks");
    await userEvent.setup().click(within(period).getByRole("button"));
    await userEvent.setup().click(await screen.findByRole("option", { name: "Last 12 weeks" }));
    await waitFor(() => expect(fetchMock.mock.calls.map(([u]) => String(u)))
      .toContain("/api/v1/overview?weeks=12"));
  });

  // web W72 (the canvas's 00a Overview): stat cards with icons; the weekly chart and the packs on
  // the page, nothing folded away
  it("lays out the canvas's cards, nothing folded", async () => {
    mockFetch({ "GET /v1/overview": overviewData() });
    renderPage();
    const kpis = await screen.findByRole("region", { name: "Key numbers" });
    expect(kpis.querySelectorAll(".dsg-statcard .dsg-statcard-icon svg")).toHaveLength(4);
    expect(document.querySelector("details")).toBeNull();
    for (const name of ["Found and Redacted, by Week", "Sensitive Data by Category", "Risk Hotspots",
                        "Active Scans", "Policies in Use"]) {
      expect(screen.getByRole("heading", { name })).toBeTruthy();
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

  // web W75 (the canvas's S1): the riskiest systems from the Data Inventory, the redaction styles used
  it("lists the riskiest systems and the redaction style mix, from real data", async () => {
    const coverage = { worst: "complete", counts: { failed: 0, partial: 0, metadata_only: 0, sampled: 0, complete: 4 },
                       sample: null, not_fully_read: false };
    mockFetch({
      "GET /v1/overview": overviewData(),
      "GET /v1/inventory": { counts: { systems: 1, high_risk: 1, not_fully_read: 0 }, estate: {}, groups: null,
        range: { newest_ms: 1, oldest_ms: 1 }, types_present: [],
        systems: [{ name: "crm-db", source_id: "s1", kind: "sql", state: "scanned", deleted_ms: null, run_state: null, run: null,
                    risk: "RESTRICTED", types: [], needs_action: 7, regulations: [], owner: { owner: "Asha", set_by: "x", set_ms: 1 },
                    coverage, objects: 4, newest_ms: 1, oldest_ms: 1 }] },
      "GET /v1/redaction": { totals: { redacted: 9, awaiting: 0, files_written: 1, files_not_redacted: 0 }, waiting: [], jobs: [],
        styles: [{ category: "pi", style: "label", items: 9, by_style: [{ style: "label", items: 6 }, { style: "blackout", items: 3 }] }] },
    });
    renderPage();
    const systems = await screen.findByRole("table", { name: "Riskiest Systems" });
    expect(await within(systems).findByText("crm-db")).toBeTruthy();
    expect(systems.textContent).toContain("Asha");
    const mix = screen.getByRole("region", { name: "Redaction Style Mix" });
    await waitFor(() => expect(mix.textContent).toContain("9 upload items redacted, by style."));
    expect(mix.textContent).toMatch(/Label6.*66\.7%/);
    const kpis = screen.getByRole("region", { name: "Key numbers" });
    await waitFor(() => expect(kpis.textContent).toContain("of 1 system in the Data Inventory"));
  });
});
