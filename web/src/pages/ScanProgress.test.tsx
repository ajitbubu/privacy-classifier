import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { Scan, ScanFile } from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { CATALOG } from "../test/catalog";
import { mockFetch } from "../test/mockApi";
import { fileProgress, ScanProgress } from "./ScanProgress";

afterEach(() => vi.unstubAllGlobals());

const t0 = Date.now() - 600_000;
function file(ordinal: number, stage: ScanFile["stage"], findings = 0): ScanFile {
  const finished = ["done", "failed", "not_scanned"].includes(stage);
  return { id: `f${ordinal}`, name: `file-${ordinal}.txt`, ordinal, extension: ".txt", size_bytes: 2048,
           stage, coverage: stage === "done" ? "scanned" : null, coverage_reasons: [],
           error_code: stage === "failed" ? "extraction_crashed" : null, findings_count: findings,
           started_ms: t0, finished_ms: finished ? t0 + 60_000 * (ordinal + 1) : null };
}
function scan(state: Scan["state"], files: ScanFile[], extra: Partial<Scan> = {}): Scan {
  return { id: "s1", name: "Q3 records", state, control: null, created_by: "alex", created_ms: t0 - 1000,
           started_ms: t0, finished_ms: null, expires_ms: t0 + 1e9, files_total: files.length,
           files_state: "present", error_code: null,
           config: { pack: "GDPR", mode: "balanced", style: "label", data_types: ["PERSON", "BANK_ACCOUNT"] },
           files, ...extra };
}

function renderPage(body: Scan, extra: Record<string, unknown> = {}) {
  const fetchMock = mockFetch({ "GET /v1/upload-scans/s1": body, "GET /v1/catalog": CATALOG, ...extra });
  render(
    <MemoryRouter initialEntries={["/scans/s1"]}>
      <AnnouncerProvider>
        <Routes>
          <Route path="/scans/:id" element={<ScanProgress />} />
          <Route path="/scans/:id/results" element={<h1>Results page</h1>} />
        </Routes>
      </AnnouncerProvider>
    </MemoryRouter>);
  return fetchMock;
}

describe("Scan in Progress", () => {
  // web W19 (PRD U7): an archive's files, one row each, with how each went and its findings
  it("shows the files inside an archive on request", async () => {
    const zip: ScanFile = { ...file(0, "done", 3), name: "bundle.zip", extension: ".zip", coverage: "partial",
      coverage_reasons: [{ code: "archive_member_not_scanned", locus: "zip/3", detail: "member_type_not_scanned" }],
      members: [
        { locus: "zip/1", name: "team/notes.txt", extension: ".txt", size: 25, status: "scanned", code: null, findings: 2 },
        { locus: "zip/2", name: "data/staff.csv", extension: ".csv", size: 40, status: "scanned", code: null, findings: 1 },
        { locus: "zip/3", name: "tools/setup.exe", extension: ".exe", size: 17, status: "skipped", code: "member_type_not_scanned" },
      ] };
    renderPage(scan("completed", [zip], { finished_ms: t0 + 120_000 }));
    const user = userEvent.setup();
    const table = await screen.findByRole("table", { name: "Files" });
    expect(within(table).queryByText("team/notes.txt")).toBeNull();
    const toggle = within(table).getByRole("button", { name: /Show 3 files inside/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    await user.click(toggle);
    const rows = within(table).getAllByRole("row").slice(2).map((r) => r.textContent);
    expect(rows[0]).toContain("team/notes.txt");
    expect(rows[0]).toContain("Scanned");
    expect(rows[0]).toContain("2");
    expect(rows[2]).toContain("tools/setup.exe");
    expect(rows[2]).toContain("Skipped");
    expect(rows[2]).toContain("This type of file isn't scanned.");
    await user.click(within(table).getByRole("button", { name: /Hide 3 files inside/ }));
    expect(within(table).queryByText("team/notes.txt")).toBeNull();
  });

  // PRD P1, P2, P5, P6
  it("counts finished files only and shows the in-flight file separately", async () => {
    renderPage(scan("running", [file(0, "done", 5), file(1, "failed"), file(2, "detecting"), file(3, "queued")]));
    expect(await screen.findByText("50%")).toBeTruthy();
    const figures = screen.getByText("Files Done").closest("dl")!;
    expect(within(figures).getByText("Findings So Far").nextSibling?.textContent).toBe("5");
    expect(within(figures).getByText("Files Failed").nextSibling?.textContent).toBe("1");
    const now = screen.getByRole("heading", { name: "Now Scanning" }).closest("section")!;
    expect(within(now).getByText("file-2.txt")).toBeTruthy();
    expect(within(now).getByText("Detecting").getAttribute("aria-current")).toBe("step");
    const table = screen.getByRole("table", { name: "Files" });
    expect(within(table).getByText("In progress")).toBeTruthy();
    expect(within(table).getAllByRole("row")[1].textContent).toContain("file-2.txt");  // in flight first
  });

  // PRD P3
  it("shows when the scan started, the time elapsed and the time left", async () => {
    renderPage(scan("running", [file(0, "done"), file(1, "queued")]));
    expect((await screen.findByText("Elapsed")).nextSibling?.textContent).toBe("10 min");
    expect(screen.getByText("Estimated Time Left").nextSibling?.textContent).toMatch(/^About /);
  });

  // PRD P8
  it("keeps the duration and files per minute of a finished scan", async () => {
    renderPage(scan("completed", [file(0, "done"), file(1, "done")], { finished_ms: t0 + 120_000 }));
    expect((await screen.findByText("Elapsed")).nextSibling?.textContent).toBe("2 min");
    expect(screen.getByText("Speed").nextSibling?.textContent).toBe("1.0");
  });

  // web K2 (PRD S2): Pausing finishes the file in hand, and says so.
  it("says Pausing finishes the current file", async () => {
    renderPage(scan("pausing", [file(0, "done"), file(1, "extracting")]));
    const banner = await screen.findByText("Finishing the current file.");
    expect(banner.parentElement!.textContent).toContain(
      "The scan will pause as soon as file-1.txt is done. Nothing will be lost.");
    expect((screen.getByRole("button", { name: /Pausing/ }) as HTMLButtonElement).disabled).toBe(true);
  });

  // web K3 (PRD S4): Stopping is shown while the file in hand finishes; no Stop button meanwhile.
  it("shows Stopping while the current file finishes", async () => {
    renderPage(scan("stopping", [file(0, "done"), file(1, "detecting")]));
    const banner = await screen.findByText("Finishing the current file.");
    expect(banner.parentElement!.textContent).toContain("The scan will stop as soon as file-1.txt is done.");
    expect((screen.getByRole("button", { name: /Stopping/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  });

  // web K2: nothing was cut off, so Resume simply continues.
  it("says Resume continues with the next file", async () => {
    const fetchMock = renderPage(scan("paused", [file(0, "done"), file(1, "queued")]),
                                 { "POST /v1/upload-scans/s1/control": scan("queued", []) });
    expect((await screen.findByText(/Resume continues with the next file/)).textContent).not.toContain("restart");
    await userEvent.setup().click(screen.getByRole("button", { name: "Resume" }));
    const call = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/control"))!;
    expect(JSON.parse(call[1]!.body as string)).toEqual({ action: "resume" });
  });

  it("names the in-flight file in the Stop dialog", async () => {
    renderPage(scan("running", [file(0, "done"), file(1, "detecting")]));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Stop" }));
    expect(screen.getByRole("dialog").textContent).toContain(  // web K3
      "We'll finish file-1.txt, then stop. Files not yet scanned won't be scanned; you can scan " +
      "them later with the same settings. 1 completed file keeps its results.");
  });

  // PRD S7, V7: every control action on the timeline, with who asked and when.
  it("lists who started, paused and resumed the scan", async () => {
    renderPage(scan("running", [file(0, "done"), file(1, "extracting")], { events: [
      { action: "started", actor: "priya", at_ms: t0 },
      { action: "pause_requested", actor: "arjun", at_ms: t0 + 60_000 },
      { action: "paused", actor: null, at_ms: t0 + 90_000 },
      { action: "resumed", actor: "arjun", at_ms: t0 + 120_000 },
    ] }));
    const activity = (await screen.findByRole("heading", { name: "Activity" })).closest("section")!;
    const items = [...activity.querySelectorAll("li")].map((li) => li.textContent ?? "");
    const labels = ["Scan created", "Scan started", "Pause requested", "Paused", "Resumed"];
    expect(items).toHaveLength(labels.length);
    labels.forEach((label, i) => expect(items[i].startsWith(label)).toBe(true));
    expect(items[2]).toContain("arjun · ");
    expect(items[3]).not.toContain(" · ");  // the scan itself paused: no actor
  });

  // PRD S9, R10
  it("explains partial results after a stop", async () => {
    renderPage(scan("stopped", [file(0, "done"), file(1, "not_scanned"), file(2, "not_scanned")],
                    { finished_ms: t0 + 300_000 }));
    expect(await screen.findByText("Stopped with partial results: 1 of 3 files scanned")).toBeTruthy();
    expect(screen.getByRole("link", { name: "View Partial Results" }).getAttribute("href")).toBe("/scans/s1/results");
  });

  it("scans only the files a stop left unscanned", async () => {
    const fetchMock = renderPage(
      scan("stopped", [file(0, "done"), file(1, "not_scanned"), file(2, "not_scanned")]),
      { "POST /v1/upload-scans/s1/rescan": scan("queued", [file(0, "done"), file(1, "queued"), file(2, "queued")]) });
    await userEvent.setup().click(await screen.findByRole("button", { name: "Scan the Other 2 Files" }));
    const call = fetchMock.mock.calls.find(([url, init]) =>
      String(url).endsWith("/rescan") && (init as RequestInit).method === "POST")!;
    expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual({ only: "not_scanned" });
  });

  it("offers no partial scan once the files are deleted or nothing was left out", async () => {
    renderPage(scan("stopped", [file(0, "done"), file(1, "not_scanned")], { files_state: "deleted" }));
    await screen.findByText("Stopped with partial results: 1 of 2 files scanned");
    expect(screen.queryByRole("button", { name: /Scan the Other/ })).toBeNull();
  });

  // PRD V7
  it("shows the configuration used, including changes to the pack", async () => {
    renderPage(scan("running", [file(0, "queued")]));
    const config = (await screen.findByRole("heading", { name: "Configuration Used" })).closest("section")!;
    expect(config.textContent).toContain("GDPR (modified: 2 types off, 1 on)");
    expect(config.textContent).toContain("2 · PI 1, PFI 1");
    expect(config.textContent).toContain("Label by default");
    expect(config.textContent).not.toContain("Style options");  // defaults: nothing to say
  });

  it("names the style options that differ from the defaults", async () => {
    renderPage(scan("running", [file(0, "queued")], { config: {
      pack: "GDPR", mode: "balanced", style: "asterisks", data_types: ["PERSON"],
      style_options: { asterisk_char: "#", asterisk_fixed: true, label_brackets: "curly",
                       label_case: "title", partial_keep: 2, partial_side: "start", label_text: {}, label_numbered: false } } }));
    const config = (await screen.findByRole("heading", { name: "Configuration Used" })).closest("section")!;
    expect(config.textContent).toContain(
      "asterisks written as #; asterisk masks always 8 characters; labels in {{ }}; " +
      "labels in Title Case; partial mask keeps 2 at the start");
  });
});

describe("Stop while paused", () => {
  it("says the remaining files won't be scanned", async () => {
    renderPage(scan("paused", [file(0, "done"), file(1, "queued"), file(2, "queued")]));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Stop" }));
    expect(screen.getByRole("dialog").textContent).toContain(
      "The 2 files not yet scanned won't be scanned; you can scan them later with the same settings. " +
      "1 completed file keeps its results.");
  });

  // PRD P9
  it("explains why a file failed", async () => {
    const failed = { ...file(0, "failed"), error_code: "invalid_pdf_signature" };
    renderPage(scan("completed", [failed], { finished_ms: t0 + 1000 }));
    expect(await screen.findByText("This isn't a valid PDF.")).toBeTruthy();
  });

  // web W16 (PRD P5, P6): a scanned page is read with OCR, and the file says how far it has got
  it("shows the OCR stage and how far through the file the scan is", async () => {
    const scanning = { ...file(1, "reading_image"), name: "scans.pdf", extension: ".pdf",
                       progress_done: 2, progress_total: 40, progress_unit: "pages" as const };
    renderPage(scan("running", [file(0, "done", 3), scanning]));
    const now = (await screen.findByRole("heading", { name: "Now Scanning" })).closest("section")!;
    const steps = within(now).getByRole("list", { name: "Stages for this file" });
    expect(within(steps).getAllByRole("listitem").map((li) => li.textContent))
      .toEqual(["Extracting Text", "Reading Image (OCR)", "Detecting", "Done"]);
    expect(within(steps).getByText("Reading Image (OCR)").getAttribute("aria-current")).toBe("step");
    expect(within(now).getByRole("progressbar", { name: "scans.pdf: how far through the file" })
      .getAttribute("aria-valuetext")).toBe("Page 3 of 40");
    const table = screen.getByRole("table");
    expect(within(table).getByText("Reading image (OCR)")).toBeTruthy();
    expect(within(table).getByText("Page 3 of 40")).toBeTruthy();
  });

  it("words a file's progress in pages, frames or bytes", () => {
    const base = file(0, "extracting");
    expect(fileProgress(base)).toBeNull();  // not known yet
    expect(fileProgress({ ...base, extension: ".tiff", progress_done: 0, progress_total: 3, progress_unit: "pages" })!.text)
      .toBe("Frame 1 of 3");
    expect(fileProgress({ ...base, progress_done: 512, progress_total: 2048, progress_unit: "bytes" }))
      .toEqual({ text: "25% read", pct: 25 });
  });

  // web W16 (PRD P9): a failed file of a finished scan has Retry; it asks for that file only
  it("retries a failed file once the scan has finished", async () => {
    const fetchMock = renderPage(scan("completed", [file(0, "done", 2), file(1, "failed")], { finished_ms: t0 + 1000 }), {
      "POST /v1/upload-scans/s1/files/f1/retry": scan("queued", [file(0, "done", 2), file(1, "queued")]),
    });
    await userEvent.setup().click(await screen.findByRole("button", { name: "Retry file-1.txt" }));
    expect(fetchMock.mock.calls.some(([url, init]) => String(url).endsWith("/files/f1/retry") && init?.method === "POST")).toBe(true);
    expect(screen.queryByRole("button", { name: "Retry file-0.txt" })).toBeNull();
  });

  it("offers no Retry while the scan still runs", async () => {
    renderPage(scan("running", [file(0, "failed"), file(1, "extracting")]));
    await screen.findByRole("heading", { name: "Now Scanning" });
    expect(screen.queryByRole("button", { name: /^Retry/ })).toBeNull();
  });
});
