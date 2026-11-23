import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { Results, Scan } from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { CATALOG } from "../test/catalog";
import { mockFetch } from "../test/mockApi";
import { ResultsView } from "./ScanResults";

afterEach(() => vi.unstubAllGlobals());

const t0 = Date.UTC(2026, 10, 13, 10, 0);
const SCAN: Scan = { id: "s1", name: "Q3 records", state: "completed", control: null, created_by: "alex",
  created_ms: t0, started_ms: t0, finished_ms: t0 + 120_000, expires_ms: t0 + 7 * 86_400_000,
  files_total: 2, files_state: "present", error_code: null,
  config: { pack: "GDPR", mode: "balanced", style: "label" } };

const counts = (detected: number, redacted = 0, not_redacted = 0, awaiting = detected - redacted - not_redacted) =>
  ({ detected, redacted, not_redacted, awaiting });

function results(extra: Partial<Results> = {}): Results {
  return {
    totals: counts(3), by_type: [{ entity: "EMAIL", ...counts(2) }, { entity: "PHONE", ...counts(1) }],
    files: [
      { file_id: "a", name: "a.txt", coverage: "scanned", coverage_reasons: [], error_code: null, ...counts(2),
        outcome: "awaiting", outcome_reason: null, downloadable: false },
      { file_id: "b", name: "b.txt", coverage: "scanned", coverage_reasons: [], error_code: null, ...counts(1),
        outcome: "awaiting", outcome_reason: null, downloadable: false },
    ],
    coverage: { scanned: 2, partial: 0, not_scanned: 0, failed: 0 }, not_redacted_reasons: [], run: null,
    files_state: "present", files_deleted_ms: null, expires_ms: SCAN.expires_ms, from_snapshot: false, ...extra };
}

function show(r: Results, scan: Scan = SCAN, onChanged = vi.fn()) {
  render(<MemoryRouter><AnnouncerProvider>
    <ResultsView scan={scan} results={r} catalog={CATALOG} onChanged={onChanged} />
  </AnnouncerProvider></MemoryRouter>);
  return onChanged;
}

describe("Scan Results", () => {
  // PRD R1, R3
  it("before approval: everything awaits, nothing is called redacted", () => {
    show(results());
    expect(screen.getByText(/3 detected/).closest("p")!.textContent).toBe(
      "3 detected = 0 redacted + 0 not redacted + 3 awaiting review.");
    // web W32 (K19): redaction is its own job, started from the results
    expect(screen.getAllByRole("link", { name: "Start Redaction Job" }).map((a) => a.getAttribute("href")))
      .toContain("/scans/s1/redaction");
    expect(screen.queryByRole("link", { name: /Download Redacted Files/ })).toBeNull();
    expect(screen.getByRole("link", { name: "Download Report" }).getAttribute("href"))
      .toBe("/api/v1/upload-scans/s1/report");
    expect(screen.queryByRole("heading", { name: "What Was Redacted" })).toBeNull();
    expect(screen.getByRole("group", { name: "File retention" }).textContent).toContain("Files are kept until");
    expect(screen.getAllByText("Awaiting approval")).toHaveLength(2);
  });

  it("says Completed with exceptions when a file wasn't fully scanned", () => {
    const r = results({ coverage: { scanned: 1, partial: 1, not_scanned: 0, failed: 0 } });
    r.files[1] = { ...r.files[1], coverage: "partial",
                   coverage_reasons: [{ code: "page_without_text_ocr_off", locus: "pdf/page/2", detail: null }] };
    show(r);
    expect(screen.getByText("Completed with exceptions")).toBeTruthy();
    expect(screen.getByText("A page had no text and text recognition is off")).toBeTruthy();
  });

  it("shows zero findings as a neutral state, never success", () => {
    const r = results({ totals: counts(0), by_type: [],
                        coverage: { scanned: 1, partial: 0, not_scanned: 1, failed: 0 } });
    r.files = [{ ...r.files[0], ...counts(0) },
               { ...r.files[1], ...counts(0), coverage: "not_scanned",
                 coverage_reasons: [{ code: "scan_stopped", locus: null, detail: null }] }];
    show(r, { ...SCAN, config: { ...SCAN.config, mode: "strict" } });
    const zero = screen.getByRole("heading", { name: "No findings at Strict in 1 scanned file" }).closest("section")!;
    expect(zero.textContent).toContain("This doesn't mean the files are free of personal data.");
    expect(zero.textContent).toContain("1 file wasn't fully scanned");
    expect(zero.querySelector(".dsg-badge--success")).toBeNull();
    expect(within(zero).getByRole("button", { name: "Scan Again with Strict Off" })).toBeTruthy();
  });

  // PRD R5, X10
  it("after the run: labels the approval, unlocks downloads, and adds up the reasons", async () => {
    const user = userEvent.setup();
    const r = results({
      totals: counts(3, 2, 1), by_type: [{ entity: "EMAIL", ...counts(2, 2) }, { entity: "PHONE", ...counts(1, 0, 1) }],
      not_redacted_reasons: [{ reason: "kept_by_reviewer", count: 1 }],
      redaction_log: [
        { file_id: "a", entity: "EMAIL", result: "redacted", style: "label", reason: null, count: 2 },
        { file_id: "b", entity: "PHONE", result: "not_redacted", style: null, reason: "kept_by_reviewer", count: 1 }],
      run: { id: "r1", state: "completed", approved_by: "alex", approved_ms: t0 + 300_000,
             finished_ms: t0 + 400_000, files_done: 2, files_total: 2 } });
    r.files = r.files.map((f) => ({ ...f, outcome: "verified", downloadable: true, awaiting: 0 }));
    show(r);
    expect(screen.getByText(/From approval at .* by alex\./)).toBeTruthy();
    const coverage = screen.getByRole("heading", { name: "File Coverage" }).closest("section")!;
    expect(coverage.querySelector(".dsg-badge--destructive")).toBeNull();  // "Failed 0" isn't an alert
    expect(screen.getByRole("link", { name: /Download Redacted Files/ }).getAttribute("href"))
      .toBe("/api/v1/upload-scans/s1/redactions/archive");
    expect(screen.getByRole("link", { name: "Download redacted a.txt" })).toBeTruthy();
    // web W12: the log and the reasons are tabs of their own, their counts in their names
    await user.click(screen.getByRole("tab", { name: "What Was Redacted (2)" }));
    const log = screen.getByRole("heading", { name: "What Was Redacted" }).closest("section")!;
    expect(within(log).getAllByRole("row").slice(1).map((row) => row.textContent)).toEqual([
      "a.txtEmail address2Redacted · Label", "b.txtPhone number1Not redacted: Kept by reviewer"]);
    await user.click(screen.getByRole("tab", { name: "Not Redacted (1)" }));
    expect(screen.getAllByText("Kept by reviewer").length).toBeGreaterThan(0);
    expect(screen.getByText("1 = 1 occurrences not redacted.")).toBeTruthy();
  });

  // web W12 (PRD R2, R4, R10): unique values beside occurrences, % masked, each file's type, the
  // tab in the address, and partial counts labelled.
  it("gives unique values, the share masked, file types and a partial label", async () => {
    const user = userEvent.setup();
    const r = results({
      totals: { ...counts(5, 4, 0, 1), unique: counts(2, 2, 0, 1) },
      by_type: [{ entity: "EMAIL", ...counts(4, 4), unique: counts(1, 1) }, { entity: "PHONE", ...counts(1, 0, 0, 1), unique: counts(1, 0, 0, 1) }],
      partial: { reason: "stopped", files_not_scanned: 3 } });
    r.files = r.files.map((f) => ({ ...f, extension: ".pdf" }));
    show(r);
    expect(screen.getByText("Partial results")).toBeTruthy();
    expect(screen.getByText(/stopped before 3 files were scanned/)).toBeTruthy();
    expect(screen.getByText(/2 detected · 2 redacted · 0 not redacted · 1 awaiting/)).toBeTruthy();
    expect(screen.getByText("80% of occurrences")).toBeTruthy();
    const types = screen.getByRole("table", { name: "By Data Type" });
    const email = within(types).getAllByRole("row")[1];
    expect(email.textContent).toContain("1 unique");
    expect(email.textContent).toContain("100%");
    const files = screen.getByRole("table", { name: "By File" });
    expect(within(files).getAllByRole("columnheader").map((h) => h.textContent)).toContain("Type");
    expect(within(files).getAllByRole("row")[1].textContent).toContain("PDF");
    expect(screen.getByRole("tab", { name: "Summary" }).getAttribute("aria-selected")).toBe("true");
    await user.click(screen.getByRole("tab", { name: "Not Redacted" }));
    expect(screen.queryByRole("table", { name: "By File" })).toBeNull();
  });

  it("shows the run's progress and blocks deletion while redacting", () => {
    show(results({ run: { id: "r1", state: "running", approved_by: "alex", approved_ms: t0,
                          finished_ms: null, files_done: 1, files_total: 2 } }));
    expect(screen.getByText("Redacting… 1 of 2 files")).toBeTruthy();
    const del = screen.getByRole("button", { name: /Delete Scan Files Now/ }) as HTMLButtonElement;
    expect(del.disabled).toBe(true);
    expect(screen.getByText("Pause or stop the scan first.")).toBeTruthy();
  });

  it("confirms Delete Scan Files Now and keeps counts after deletion", async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch({ "DELETE /v1/upload-scans/s1/files": { ...SCAN, files_state: "deleted" } });
    const onChanged = show(results());
    await user.click(screen.getByRole("button", { name: /Delete Scan Files Now/ }));
    expect(screen.getByRole("dialog").textContent).toContain(
      "Delete the 2 uploaded files and their redacted copies now? Counts and the report stay. This can't be undone.");
    await user.click(screen.getByRole("button", { name: "Delete Files" }));
    expect(fetchMock).toHaveBeenCalled();
    expect(onChanged).toHaveBeenCalled();
  });

  it("after deletion says when and offers no previews or downloads", () => {
    show(results({ files_state: "deleted", files_deleted_ms: t0 + 86_400_000, from_snapshot: true }),
         { ...SCAN, files_state: "deleted" });
    expect(screen.getByRole("group", { name: "File retention" }).textContent).toContain("Expired: files were deleted on");
    expect(screen.queryByRole("button", { name: /Delete Scan Files Now/ })).toBeNull();
    expect(screen.queryByRole("link", { name: /Start Redaction Job/ })).toBeNull();
    expect(screen.getByText(/3 detected/)).toBeTruthy();  // counts stay
  });
});
