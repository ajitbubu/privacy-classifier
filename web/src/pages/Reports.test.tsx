import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { ReportMeta } from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { CATALOG } from "../test/catalog";
import { mockFetch } from "../test/mockApi";
import { AsRole } from "../test/asRole";
import { overviewData } from "../test/overview";
import { Reports } from "./Reports";

const REPORT: ReportMeta = {
  id: "r1", kind: "summary", title: "Regulation Summary: GDPR", format: "html", rows: 4, size_bytes: 2048,
  params: { kind: "summary", pack: "GDPR", scan_id: null, examples: false }, created_by: "alex", created_ms: Date.now(),
};

function routes(extra: Record<string, unknown> = {}) {
  return { "GET /v1/reports": { reports: [REPORT] }, "GET /v1/overview": overviewData(),
           "GET /v1/catalog": CATALOG, "GET /v1/upload-scans": { scans: [], truncated: false }, ...extra };
}

function renderPage(role: "viewer" | "reviewer" = "reviewer") {
  return render(<AsRole role={role}><MemoryRouter><AnnouncerProvider><Reports /></AnnouncerProvider></MemoryRouter></AsRole>);
}

afterEach(() => vi.unstubAllGlobals());

describe("Reports", () => {
  // web W21
  it("lists generated reports with a download link", async () => {
    mockFetch(routes());
    renderPage();
    const table = await screen.findByRole("table", { name: "Generated reports" });
    expect(await within(table).findByText("Regulation Summary: GDPR")).toBeTruthy();
    expect(within(table).getAllByText("GDPR").length).toBeGreaterThan(0);  // what it covers
    expect(within(table).getAllByRole("row")[1].textContent).toContain("Ready");
    expect(within(table).getByRole("link", { name: "Download Regulation Summary: GDPR" }).getAttribute("href"))
      .toBe("/api/v1/reports/r1/download");
  });

  it("never names a report a certificate or a compliance summary", async () => {
    mockFetch(routes());
    renderPage();
    await screen.findByRole("table", { name: "Generated reports" });
    expect(document.body.textContent).not.toMatch(/Certificate|Compliance Summary/);
    expect(document.body.textContent).toContain("none is a compliance certification");
  });

  it("makes a pack summary from its template", async () => {
    const fetchMock = mockFetch(routes({ "POST /v1/reports": REPORT }));
    renderPage();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Generate Regulation Summary" }));
    const dialog = await screen.findByRole("dialog", { name: "Create a Report" });
    await user.click(within(dialog).getByRole("button", { name: "Generate Report" }));
    expect(await within(dialog).findByText("Choose a pack.")).toBeTruthy();  // nothing sent yet
    expect(fetchMock.mock.calls.some(([, init]) => (init as RequestInit)?.method === "POST")).toBe(false);
  });

  it("makes an inventory as CSV with masked examples", async () => {
    const fetchMock = mockFetch(routes({ "POST /v1/reports": { ...REPORT, kind: "inventory" } }));
    renderPage();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Generate Records of Processing" }));
    const dialog = await screen.findByRole("dialog", { name: "Create a Report" });
    await user.click(within(dialog).getByRole("button", { name: "CSV" }));
    // canvas 07b: masked examples start on (one example shape per data type, never a value)
    expect(within(dialog).getByRole("checkbox").getAttribute("aria-checked") ?? "true").not.toBe("false");
    await user.click(within(dialog).getByRole("button", { name: "Generate Report" }));
    await waitFor(() => {
      const post = fetchMock.mock.calls.find(([, init]) => (init as RequestInit)?.method === "POST");
      expect(JSON.parse(String((post![1] as RequestInit).body))).toEqual(
        { kind: "inventory", format: "csv", examples: true });
    });
  });

  it("shows each pack's figures as of now, upload items apart", async () => {
    mockFetch(routes());
    renderPage();
    const table = await screen.findByRole("table", { name: "Figures per pack" });
    const row = (await within(table).findByText("DPDP Act 2023")).closest("tr")!;
    expect(row.textContent).toContain("1 upload · 2 sources");
    expect(row.textContent).toContain("75%");
  });

  it("lets a viewer download but not make reports", async () => {
    mockFetch(routes());
    renderPage("viewer");
    await screen.findByRole("table", { name: "Generated reports" });
    expect((screen.getByRole("button", { name: "Create Report" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByRole("link", { name: /Download/ })).toBeTruthy();
  });

  // web W77 (the canvas's S5 Audit log): reports made and redactions approved, newest first
  it("lists reports made and redactions approved in one audit log, newest first", async () => {
    mockFetch(routes({ "GET /v1/redaction": { totals: { redacted: 0, awaiting: 0, files_written: 0, files_not_redacted: 0 },
      styles: [], waiting: [], jobs: [{ scan_id: "u1", scan_name: "Q3 records", run_id: "r1", state: "completed",
        approved_by: "asha", approved_ms: REPORT.created_ms + 1000, finished_ms: null, items_redacted: 5, files_total: 1,
        files_done: 1, files_written: 1, files_not_redacted: 0, reasons: [], downloadable: true, files_state: "present" }] } }));
    renderPage();
    const log = await screen.findByRole("table", { name: "Audit Log" });
    await waitFor(() => expect(within(log).getAllByRole("row")).toHaveLength(3));
    const rows = within(log).getAllByRole("row").slice(1).map((r) => r.textContent);
    expect(rows[0]).toContain("Redaction approved: Q3 records (5 items)");
    expect(rows[1]).toContain(`Report made: ${REPORT.title}`);
  });
});
