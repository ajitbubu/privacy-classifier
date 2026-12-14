import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { Results, Scan } from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { CATALOG } from "../test/catalog";
import { AsRole } from "../test/asRole";
import { mockFetch } from "../test/mockApi";
import { pageList } from "./RedactedLog";
import { masked, ResultsView } from "./ScanResults";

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

function show(r: Results, scan: Scan = SCAN, onChanged = vi.fn(),
              { role = "admin", path = "/scans/s1/results" }: { role?: "viewer" | "reviewer" | "admin"; path?: string } = {}) {
  render(<AsRole role={role}><MemoryRouter initialEntries={[path]}><AnnouncerProvider>
    <ResultsView scan={scan} results={r} catalog={CATALOG} onChanged={onChanged} />
  </AnnouncerProvider></MemoryRouter></AsRole>);
  return onChanged;
}

describe("Scan Results", () => {
  // PRD R1, R3
  it("before approval: everything awaits, nothing is called redacted", async () => {
    show(results());
    expect(screen.getByText(/3 detected/).closest("p")!.textContent).toBe(
      "3 detected = 0 redacted + 0 not redacted + 3 awaiting review");  // web W85: the canvas's sentence
    // web W32 (K19): redaction is its own job, started from the results
    expect(screen.getAllByRole("link", { name: "Start Redaction Job" }).map((a) => a.getAttribute("href")))
      .toContain("/scans/s1/redaction");
    expect(screen.queryByRole("link", { name: /Download Redacted Files/ })).toBeNull();
    expect(screen.getByRole("link", { name: "Download Report" }).getAttribute("href"))
      .toBe("/api/v1/upload-scans/s1/report");
    // web W30 (PRD C10): the same files with other settings
    expect(screen.getByRole("link", { name: "Change and Scan Again" }).getAttribute("href"))
      .toBe("/scans/s1/configure?again=1");
    // web W17 (PRD R8): and as a PDF
    expect(screen.getByRole("link", { name: "PDF Report" }).getAttribute("href"))
      .toBe("/api/v1/upload-scans/s1/report.pdf");
    expect(screen.queryByRole("heading", { name: "What Was Redacted" })).toBeNull();
    expect(screen.getByRole("group", { name: "File retention" }).textContent).toContain("Files are kept until");
    // web W72: the canvas's four stat cards; each file's outcome on the By File tab
    const kpis = screen.getByRole("region", { name: "Key numbers" });
    expect([...kpis.querySelectorAll(".dsg-statcard-label")].map((l) => l.textContent))
      .toEqual(["Detected", "Redacted", "Not Redacted", "Awaiting Review"]);
    await userEvent.setup().click(screen.getByRole("tab", { name: /^By File/ }));
    expect(screen.getAllByText("Awaiting approval")).toHaveLength(2);
  });

  it("says Completed with exceptions when a file wasn't fully scanned", async () => {
    const r = results({ coverage: { scanned: 1, partial: 1, not_scanned: 0, failed: 0 } });
    r.files[1] = { ...r.files[1], coverage: "partial",
                   coverage_reasons: [{ code: "page_without_text_ocr_off", locus: "pdf/page/2", detail: null }] };
    show(r);
    expect(screen.getByText("Completed with exceptions")).toBeTruthy();
    expect(screen.getByRole("region", { name: "Scan summary" }).textContent).toContain("Partly scanned 1");  // web W72
    await userEvent.setup().click(screen.getByRole("tab", { name: /^By File/ }));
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
    show(r, SCAN, vi.fn(), { role: "viewer" });  // web W13: the per-value log is a reviewer's
    const summary = screen.getByRole("region", { name: "Scan summary" });
    expect(summary.textContent).toMatch(/From approval at .* by alex\./);
    expect(summary.textContent).toContain("Every file read in full");
    expect(summary.querySelector(".dsg-badge--destructive")).toBeNull();  // "Failed 0" isn't an alert
    expect(screen.getAllByRole("link", { name: /Download Redacted Files/ })[0].getAttribute("href"))
      .toBe("/api/v1/upload-scans/s1/redactions/archive");
    await user.click(screen.getByRole("tab", { name: /^By File/ }));
    expect(screen.getByRole("link", { name: "Download redacted a.txt" })).toBeTruthy();
    // web W12, W72: the log and the reasons are tabs of their own, their counts in their names
    await user.click(screen.getByRole("tab", { name: "Redacted Log 2" }));
    const log = screen.getByRole("heading", { name: "What Was Redacted" }).closest("section")!;
    expect(within(log).getAllByRole("row").slice(1).map((row) => row.textContent)).toEqual([
      "a.txtEmail address2Redacted · Label", "b.txtPhone number1Not redacted: Kept by reviewer"]);
    await user.click(screen.getByRole("tab", { name: "Not Redacted & Review 1" }));
    expect(screen.getByRole("heading", { name: "Not Redacted · 1" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: /Awaiting Review · 0/ })).toBeTruthy();
    expect(screen.getAllByText("Kept by reviewer").length).toBeGreaterThan(0);
    expect(screen.getByText("1 = 1 not redacted.")).toBeTruthy();
  });

  // web W55: a finished file's receipt, for reviewers, even after the files are deleted
  it("offers each finished file's receipt to a reviewer, not a viewer", async () => {
    const r = results({ files_state: "deleted" });
    r.files = [{ ...r.files[0], outcome: "verified" }, { ...r.files[1], outcome: "awaiting" }];
    mockFetch({ "GET /v1/upload-scans/s1/redactions/files/a/receipt": {
      scan_name: "Q3 records", files_deleted: true, file: { id: "a", name: "File 1", ordinal: 1 },
      run: { id: "r1", state: "completed", approved_by: "alex", approved_ms: t0, started_ms: t0, finished_ms: t0 },
      status: "verified", statement: "The re-scan of the copy found no approved value left and no new detection.",
      reason_code: null, reason: null, counts_kind: "written", counts: [], leftovers: [],
      versions: { detection: null, verification: null } } });
    show(r, { ...SCAN, files_state: "deleted" }, vi.fn(), { role: "reviewer", path: "/scans/s1/results?tab=files" });
    expect(screen.queryByRole("button", { name: "Receipt for b.txt" })).toBeNull();  // not finished
    await userEvent.setup().click(screen.getByRole("button", { name: "Receipt for a.txt" }));
    const dialog = await screen.findByRole("dialog", { name: "Verification Receipt" });
    expect(await within(dialog).findByText("Deleted; this receipt was kept")).toBeTruthy();
  });

  it("offers a viewer no receipt", () => {
    const r = results();
    r.files = r.files.map((f) => ({ ...f, outcome: "verified" as const }));
    show(r, SCAN, vi.fn(), { role: "viewer", path: "/scans/s1/results?tab=files" });
    expect(screen.getByRole("table", { name: "By File" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Receipt for/ })).toBeNull();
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
    // web W72: unique values are the stat cards' hints
    const kpis = screen.getByRole("region", { name: "Key numbers" });
    expect(kpis.textContent).toContain("2 unique");
    expect(kpis.textContent).toContain("2 unique · 80% masked");
    expect(screen.getByText("80% of everything found is masked")).toBeTruthy();
    const types = screen.getByRole("table", { name: "All Data Types" });
    const email = within(types).getAllByRole("row").find((row) => row.textContent?.startsWith("Email address"))!;
    expect(email.textContent).toContain("1 unique");
    expect(email.textContent).toContain("100%");
    expect(screen.getByRole("tab", { name: /^Breakdown/ }).getAttribute("aria-selected")).toBe("true");
    await user.click(screen.getByRole("tab", { name: /^By File/ }));
    const files = screen.getByRole("table", { name: "By File" });
    expect(within(files).getAllByRole("row")[1].textContent).toContain("PDF");
    await user.click(screen.getByRole("tab", { name: /^Not Redacted/ }));
    expect(screen.queryByRole("table", { name: "By File" })).toBeNull();
  });

  // web W72: every category and data type, what was on; the types found first, the rest on request
  it("lists categories and data types with what this scan looked for", async () => {
    const user = userEvent.setup();
    show(results());
    const cats = screen.getByRole("table", { name: "By Category" });
    const financial = within(cats).getAllByRole("row").find((row) => row.textContent?.includes("Financial"))!;
    expect(financial.textContent).toContain("Not Scanned");  // the GDPR pack has no financial type
    expect(financial.textContent).toContain("1 data type was off for this scan, so nothing in this category was looked for.");
    const types = screen.getByRole("table", { name: "All Data Types" });
    expect(within(types).queryByText("Person")).toBeNull();  // on, nothing found: folded
    expect(types.textContent).toContain("1 more on with nothing found");
    expect(types.textContent).toContain("1 off");
    await user.click(screen.getByRole("button", { name: "Show All 4 Data Types" }));
    const person = within(types).getByText("Person").closest("tr")!;
    expect(person.textContent).toContain("None found");  // never a success state
    expect(within(types).getByText("Bank account number").closest("tr")!.textContent).toContain("Not scanned · turn on in Configure");
  });

  it("shows the run's progress and blocks deletion while redacting", () => {
    show(results({ run: { id: "r1", state: "running", approved_by: "alex", approved_ms: t0,
                          finished_ms: null, files_done: 1, files_total: 2 } }));
    expect(screen.getByText("Redacting… 1 of 2 files")).toBeTruthy();
    const del = screen.getByRole("button", { name: /Delete Scan Files Now/ }) as HTMLButtonElement;
    expect(del.disabled).toBe(true);
    expect(screen.getByText("Pause or stop the scan first.")).toBeTruthy();
  });

  // web W107: a finished run says how it ended; a run whose files all failed was silent (no copy,
  // no download, and Start Redaction Job again), so it looked as if nothing had happened
  it("says when a finished redaction run could not redact any file", () => {
    const failed = { outcome: "failed" as const, outcome_reason: "redaction_failed", downloadable: false };
    show(results({
      totals: counts(3, 0, 3),
      files: results().files.map((f) => ({ ...f, ...failed, not_redacted: f.detected, awaiting: 0 })),
      not_redacted_reasons: [{ reason: "redaction_failed", count: 3 }],
      run: { id: "r1", state: "completed", approved_by: "alex", approved_ms: t0, finished_ms: t0, files_done: 2, files_total: 2 } }));
    const status = screen.getByRole("status", { name: "Redaction" });
    expect(status.textContent).toContain("Redaction finished, but no file could be redacted, so there is nothing to download.");
    expect(status.textContent).toContain("2 files: This file couldn't be redacted.");
    expect(status.textContent).toContain("Open and re-save the file, then scan and approve again.");
    expect(within(status).getByRole("link", { name: "See Each File" }).getAttribute("href")).toBe("/scans/s1/results?tab=files");
    expect(screen.queryByRole("link", { name: /Download Redacted Files/ })).toBeNull();
  });

  it("says how many files a finished run redacted when only some could be", () => {
    show(results({
      totals: counts(3, 2, 1),
      files: [
        { ...results().files[0], outcome: "verified", outcome_reason: null, downloadable: true, redacted: 2, awaiting: 0 },
        { ...results().files[1], outcome: "not_redacted", outcome_reason: "source_map_mismatch", not_redacted: 1, awaiting: 0 }],
      run: { id: "r1", state: "completed", approved_by: "alex", approved_ms: t0, finished_ms: t0, files_done: 2, files_total: 2 } }));
    const status = screen.getByRole("status", { name: "Redaction" });
    expect(status.textContent).toContain("Redaction finished: 1 of 2 files redacted. 1 couldn't be:");
    expect(status.textContent).toContain("1 file: The file couldn't be mapped for redaction.");
    expect(screen.getAllByRole("link", { name: /Download Redacted Files/ }).length).toBeGreaterThan(0);
  });

  // gap T146: a PDF copy refused by its checks says which check, per file and in the banner,
  // and never tells people to scan the same file again
  it("says which check refused a PDF copy", () => {
    const r = results({
      totals: counts(3, 0, 3),
      files: [
        { ...results().files[0], outcome: "not_redacted", outcome_reason: "verification_failed",
          outcome_detail: "pdf_kept_text_under_box", not_redacted: 2, awaiting: 0 },
        { ...results().files[1], outcome: "not_redacted", outcome_reason: "verification_failed",
          outcome_detail: null, not_redacted: 1, awaiting: 0 }],
      run: { id: "r1", state: "completed", approved_by: "alex", approved_ms: t0, finished_ms: t0, files_done: 2, files_total: 2 } });
    show(r);
    const status = screen.getByRole("status", { name: "Redaction" });
    expect(status.textContent).toContain(
      "1 file: The redacted copy failed its check (text that stays in the copy would be under a black box).");
    expect(status.textContent).toContain("1 file: The redacted copy failed its check. Nothing was written.");
    expect(status.textContent).not.toMatch(/scan (it|the file)? ?again/i);
    cleanup();
    show(r, SCAN, vi.fn(), { role: "reviewer", path: "/scans/s1/results?tab=files" });  // each file's row
    expect(screen.getAllByText(
      "The redacted copy failed its check (text that stays in the copy would be under a black box)").length).toBeGreaterThan(0);
  });

  it("says a run is complete when every file was redacted", () => {
    show(results({
      totals: counts(3, 3),
      files: results().files.map((f) => ({ ...f, outcome: "verified" as const, downloadable: true, redacted: f.detected, awaiting: 0 })),
      run: { id: "r1", state: "completed", approved_by: "alex", approved_ms: t0, finished_ms: t0, files_done: 2, files_total: 2 } }));
    expect(screen.getByRole("status", { name: "Redaction" }).textContent)
      .toContain("Redaction complete: 2 of 2 files redacted and checked.");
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

  // web W13 (PRD R5, R9, X10): the Redacted Log, one row per value, filtered from the address
  describe("Redacted Log", () => {
    const done = () => {
      const r = results({
        totals: counts(3, 2, 1), by_type: [{ entity: "EMAIL", ...counts(2, 2) }, { entity: "PHONE", ...counts(1, 0, 1) }],
        not_redacted_reasons: [{ reason: "kept_by_reviewer", count: 1 }],
        redaction_log: [
          { file_id: "a", entity: "EMAIL", result: "redacted", style: "label", reason: null, count: 2 },
          { file_id: "b", entity: "PHONE", result: "not_redacted", style: null, reason: "kept_by_reviewer", count: 1 }],
        run: { id: "r1", state: "completed", approved_by: "alex", approved_ms: t0, finished_ms: t0, files_done: 2, files_total: 2 } });
      r.files = [{ ...r.files[0], ...counts(2, 2), outcome: "verified" }, { ...r.files[1], ...counts(1, 0, 1), outcome: "verified" }];
      return r;
    };
    const row = (extra: object) => ({ id: "o1", entity: "EMAIL", shape: "XXXX.XXXXXX@XXXXXXX.XXX",
      masked_output: "[EMAIL ADDRESS]", file_id: "a", file: "a.txt", locus: "text", style: "label",
      drawn: "text", redacted_ms: t0, approved_by: "alex", ...extra });
    const page = (rows: object[], total = rows.length) =>
      ({ rows, total, offset: 0, run: { id: "r1", approved_by: "alex", approved_ms: t0 }, files_state: "present" });

    it("lists each redacted value: its output and shape, file and place, style and approver", async () => {
      const fetchMock = mockFetch({ "GET /v1/upload-scans/s1/redacted-log": page([
        row({}), row({ id: "o2", file: "scan.png", file_id: "b", locus: "image/text", drawn: "boxes", masked_output: null }),
        row({ id: "o3", style: "hash", masked_output: null })]) });
      show(done(), SCAN, vi.fn(), { role: "reviewer", path: "/scans/s1/results?tab=redacted&entity=EMAIL" });
      // web W101 (canvas 06b): What Was Redacted; the copy's text with "was <shape>" under it
      const log = (await screen.findByRole("heading", { name: "What Was Redacted" })).closest("section")!;
      const rows = await within(log).findAllByRole("row");
      expect(within(log).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(
        ["Data Type", "Masked Preview", "File and Location", "Style Used", "Time", "Approved By"]);
      expect(rows[1].textContent).toContain("[EMAIL ADDRESS]");
      expect(rows[1].textContent).toContain("was XXXX.XXXXXX@XXXXXXX.XXX");
      expect(rows[1].textContent).toContain("a.txttext");
      expect(rows[1].textContent).toContain("alex");
      expect(rows[2].textContent).toContain("Black box");
      expect(rows[3].textContent).toContain("Not shown for this style");
      expect(log.textContent).toContain("Filtered by Email address.");  // R9: opened filtered
      expect(String(fetchMock.mock.calls[0][0])).toContain("entity=EMAIL");
      expect(within(log).getByRole("link", { name: /Export/ }).getAttribute("href"))
        .toBe("/api/v1/upload-scans/s1/redacted-log.csv?entity=EMAIL");
      expect(log.textContent).toContain("Showing 1–3 of 3 redacted values");
    });

    it("pages through a long log", async () => {
      const user = userEvent.setup();
      const fetchMock = mockFetch({ "GET /v1/upload-scans/s1/redacted-log": page([row({})], 120) });
      show(done(), SCAN, vi.fn(), { role: "reviewer", path: "/scans/s1/results?tab=redacted" });
      // web W101: numbered pages
      expect((await screen.findByRole("button", { name: "Page 1" })).getAttribute("aria-current")).toBe("page");
      await user.click(screen.getByRole("button", { name: "Next page" }));
      await vi.waitFor(() => expect(screen.getByRole("button", { name: "Page 2" }).getAttribute("aria-current")).toBe("page"));
      expect(String(fetchMock.mock.calls.at(-1)![0])).toContain("offset=50");
      await user.click(screen.getByRole("button", { name: "Page 3" }));
      await vi.waitFor(() => expect(String(fetchMock.mock.calls.at(-1)![0])).toContain("offset=100"));
    });

    // web W101 (canvas 06b): search by file or location, sent once typing pauses, in the export too
    it("searches by file or location", async () => {
      const user = userEvent.setup();
      const fetchMock = mockFetch({ "GET /v1/upload-scans/s1/redacted-log": page([row({ place: "Page 4" })]) });
      show(done(), SCAN, vi.fn(), { role: "reviewer", path: "/scans/s1/results?tab=redacted" });
      const box = await screen.findByRole("searchbox", { name: "Search by file or location" });
      expect((await screen.findAllByRole("row"))[1].textContent).toContain("Page 4");
      await user.type(box, "a.txt");
      await vi.waitFor(() => expect(String(fetchMock.mock.calls.at(-1)![0])).toContain("q=a.txt"));
      expect(screen.getByRole("link", { name: /Export/ }).getAttribute("href")).toContain("q=a.txt");
      expect(screen.getByText(/Filtered by “a.txt”/)).toBeTruthy();
    });

    it("numbers pages with a gap where some are skipped", () => {
      expect(pageList(1, 5)).toEqual([1, 2, 3, 4, 5]);
      expect(pageList(1, 2150)).toEqual([1, 2, 3, 4, "…", 2150]);
      expect(pageList(50, 2150)).toEqual([1, "…", 49, 50, 51, "…", 2150]);
      expect(pageList(2150, 2150)).toEqual([1, "…", 2147, 2148, 2149, 2150]);
    });

    it("says why when the API refuses the log", async () => {
      mockFetch({ "GET /v1/upload-scans/s1/redacted-log": new Response(JSON.stringify({ detail: "role_required" }), { status: 403 }) });
      show(done(), SCAN, vi.fn(), { role: "reviewer", path: "/scans/s1/results?tab=redacted" });
      expect((await screen.findByRole("alert")).textContent).toContain("Only a reviewer or an administrator");
    });

    // PRD R9: a count opens its tab filtered to exactly those findings
    it("links every redacted and not-redacted count to its findings", async () => {
      const user = userEvent.setup();
      show(done());
      await user.click(screen.getByRole("tab", { name: /^By File/ }));
      const files = screen.getByRole("table", { name: "By File" });
      expect(within(files).getByRole("link", { name: "2 redacted in a.txt: show them" }).getAttribute("href"))
        .toBe("/scans/s1/results?tab=redacted&file=a");
      await user.click(screen.getByRole("tab", { name: /^Breakdown/ }));
      const types = screen.getByRole("table", { name: "All Data Types" });
      expect(within(types).getByRole("link", { name: "2 Email address redacted: show them" }).getAttribute("href"))
        .toBe("/scans/s1/results?tab=redacted&entity=EMAIL");
      await user.click(within(types).getByRole("link", { name: "1 Phone number not redacted: show them" }));
      const only = screen.getByRole("heading", { name: "Not Redacted: Phone number" }).closest("section")!;
      expect(within(only).getAllByRole("row").slice(1).map((r) => r.textContent)).toEqual(["b.txtPhone number1Kept by reviewer"]);
      expect(screen.getByRole("tab", { name: "Not Redacted & Review 1" }).getAttribute("aria-selected")).toBe("true");
    });
  });

  // web W14 (PRD R6, R7): why each Keep, and what the re-scan of a refused copy still found
  it("says dismissed or report only, and lists what remained after verification", async () => {
    const user = userEvent.setup();
    const r = results({
      totals: counts(4, 0, 4), by_type: [{ entity: "EMAIL", ...counts(3, 0, 3) }, { entity: "PHONE", ...counts(1, 0, 1) }],
      not_redacted_reasons: [{ reason: "residual_detection", count: 2 }, { reason: "dismissed", count: 1 }, { reason: "report_only", count: 1 }],
      run: { id: "r1", state: "completed", approved_by: "alex", approved_ms: t0, finished_ms: t0, files_done: 2, files_total: 2 } });
    r.files = [
      { ...r.files[0], ...counts(2, 0, 2), outcome: "not_redacted", outcome_reason: "residual_detection",
        residuals: [{ code: "residual_detection", entity: "EMAIL", locus: "csv/row/2", count: 2 },
                    { code: "residuals_not_listed", entity: null, locus: null, count: 7 }] },
      { ...r.files[1], ...counts(2, 0, 2), outcome: "verified", residuals: [] }];
    show(r, SCAN, vi.fn(), { path: "/scans/s1/results?tab=not-redacted" });
    expect(screen.getByText("Dismissed by a reviewer")).toBeTruthy();
    expect(screen.getByText("Report only: its data type is reported, not redacted")).toBeTruthy();
    const left = screen.getByRole("heading", { name: "Left After Verification" }).closest("section")!;
    expect(within(left).getAllByRole("row").slice(1).map((row) => row.textContent)).toEqual([
      "a.txtEmail addresscsv/row/22A value was still detected after masking",
      "a.txt——7More places were still detected"]);
    await user.click(screen.getByRole("tab", { name: /^Breakdown/ }));
    expect(screen.queryByRole("heading", { name: "Left After Verification" })).toBeNull();
  });

  // web W85: the canvas's one-decimal share, rounded down
  it("gives the share masked to one decimal, never rounded up", () => {
    const c = (detected: number, redacted: number) => ({ detected, redacted, not_redacted: detected - redacted, awaiting: 0 });
    expect(masked(c(22176, 21492))).toBe("96.9%");
    expect(masked(c(10, 8))).toBe("80%");
    expect(masked(c(1000, 999))).toBe("99.9%");
    expect(masked(c(0, 0))).toBe("—");
  });
});
