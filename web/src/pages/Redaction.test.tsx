import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { RedactionOverview } from "../api/types";
import { mockFetch } from "../test/mockApi";
import { attention, Redaction, STEPS } from "./Redaction";

function data(extra: Partial<RedactionOverview> = {}): RedactionOverview {
  return {
    totals: { redacted: 30, awaiting: 12, files_written: 4, files_not_redacted: 1 },
    styles: [{ category: "pi", style: "label", items: 28, by_style: [{ style: "label", items: 28 }, { style: "blackout", items: 2 }] }],
    waiting: [{ category: "phi", count: 12, packs: ["HIPAA", "GDPR"], oldest_ms: Date.now() - 86_400_000, scans: 2, scan_id: "s2" }],
    jobs: [
      { scan_id: "s1", scan_name: "Q3 records", run_id: "r1", state: "completed", approved_by: "alex", approved_ms: 1,
        finished_ms: 2, items_redacted: 30, files_total: 5, files_done: 5, files_written: 4, files_not_redacted: 1,
        reasons: [{ reason: "format_not_supported", files: 1 }], downloadable: true, files_state: "present" },
      { scan_id: "s3", scan_name: "HR forms", run_id: "r3", state: "completed", approved_by: "sam", approved_ms: 1,
        finished_ms: 3, items_redacted: 5, files_total: 1, files_done: 1, files_written: 1, files_not_redacted: 0,
        reasons: [], downloadable: false, files_state: "deleted" },
    ],
    ...extra,
  };
}

function renderPage() {
  return render(<MemoryRouter><Redaction /></MemoryRouter>);
}

afterEach(() => vi.unstubAllGlobals());

describe("Redaction", () => {
  // web W28
  it("shows totals and links the waiting items to Findings", async () => {
    mockFetch({ "GET /v1/redaction": data() });
    renderPage();
    const totals = await screen.findByRole("region", { name: "Redaction totals" });
    await within(totals).findByText("12");
    // web W66 (eng D8): three figures with their units; written copies are the verified ones
    expect(within(totals).getByText("Verified Copies").parentElement?.textContent).toContain("4");
    expect(within(totals).getByText("Not Redacted").parentElement?.textContent).toContain("files, each with a reason");
    expect(within(totals).queryByText("Redacted Copies Made")).toBeNull();
    expect(screen.getByRole("link", { name: "Review 12 Items" }).getAttribute("href")).toBe("/findings?status=awaiting");
    expect(screen.getByRole("link", { name: "Review PHI · Health waiting for approval" }).getAttribute("href"))
      .toBe("/findings?status=awaiting&category=phi");
  });

  it("lists jobs with their check, never calling a copy clean", async () => {
    mockFetch({ "GET /v1/redaction": data() });
    renderPage();
    const table = await screen.findByRole("table", { name: "Redaction jobs" });
    const [, first, second] = within(table).getAllByRole("row");
    expect(first.textContent).toContain("1 file not redacted");
    expect(first.textContent).toContain("Redaction for this file type isn't available yet");
    expect(within(first).getByRole("link", { name: "Download redacted copies of Q3 records" }).getAttribute("href"))
      .toBe("/api/v1/upload-scans/s1/redactions/archive");
    expect(second.textContent).toContain("Every copy checked");
    expect(within(second).getByRole("link", { name: "Results of HR forms" })).toBeTruthy();  // files deleted
    expect(document.body.textContent).not.toMatch(/\bclean\b|\bsafe\b/i);
  });

  // canvas 06a: the styles a redaction job can use, each shown on an example, and each
  // job's style
  it("lists the masking styles to choose from, and each job's style", async () => {
    mockFetch({ "GET /v1/redaction": data(),
                "GET /v1/upload-scans": { scans: [{ id: "s1", state: "completed", config: { style: "label" } }], truncated: false } });
    renderPage();
    const styles = (await screen.findByRole("heading", { name: "Masking Styles" })).closest("section")!;
    expect(styles.textContent).toContain("Label");
    expect(styles.textContent).toContain("Black Out");
    expect(within(styles).getByRole("link", { name: "Start Redaction Job" }).getAttribute("href")).toBe("/scans");
    const table = await screen.findByRole("table", { name: "Redaction jobs" });
    await within(table).findByText(/Style:/);
    expect(within(table).getAllByRole("row")[1].textContent).toContain("Style: Label");
  });

  it("says when nothing has been redacted or is waiting", async () => {
    mockFetch({ "GET /v1/redaction": data({ styles: [], waiting: [], jobs: [],
      totals: { redacted: 0, awaiting: 0, files_written: 0, files_not_redacted: 0 } }) });
    renderPage();
    expect(await screen.findByText("Nothing is waiting.")).toBeTruthy();
    expect(screen.getByText("No redaction job yet. Start one from a finished scan's results.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: /^Review \d/ })).toBeNull();
  });

  // web W66: the steps strip shows one scan, by a fixed rule
  it("shows the scan waiting longest for approval at Preview and approve", async () => {
    const older = { category: "pi" as const, count: 3, packs: [], oldest_ms: 1, scans: 1, scan_id: "s9" };
    mockFetch({ "GET /v1/redaction": data({ waiting: [...data().waiting, older] }) });
    renderPage();
    const steps = (await screen.findByRole("heading", { name: "Waiting longest for approval" })).closest("section")!;
    expect(within(steps).getByRole("link", { name: "Open the Redaction Job" }).getAttribute("href")).toBe("/scans/s9/redaction");
    const current = steps.querySelector('[aria-current="step"]');
    expect(current?.textContent).toContain("Preview and approve");
    expect(steps.querySelectorAll(".rd-step--done")).toHaveLength(2);
  });
});

describe("attention (web W66)", () => {
  const job = (scan_id: string, state: string, finished_ms: number | null) => ({
    ...data().jobs[0], scan_id, scan_name: scan_id, run_id: scan_id, state, finished_ms, approved_ms: 1 });

  it("without waiting scans, takes the newest job still writing", () => {
    const at = attention(data({ waiting: [], jobs: [job("old", "completed", 5), job("now", "running", null)] }));
    expect(at).toMatchObject({ scanId: "now", step: 3, failed: false, to: "/scans/now/results" });
  });

  it("else the newest finished job: every step done, or failed at writing", () => {
    expect(attention(data({ waiting: [], jobs: [job("a", "completed", 5), job("b", "completed", 9)] })))
      .toMatchObject({ scanId: "b", step: STEPS.length, failed: false });
    expect(attention(data({ waiting: [], jobs: [job("a", "failed", 9)] }))).toMatchObject({ step: 3, failed: true });
  });

  it("with nothing waiting and no job, shows no strip", () => {
    expect(attention(data({ waiting: [], jobs: [] }))).toBeNull();
  });
});
