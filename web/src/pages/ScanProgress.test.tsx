import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { Scan, ScanFile } from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { CATALOG } from "../test/catalog";
import { AsRole } from "../test/asRole";
import { mockFetch } from "../test/mockApi";
import { errorCopy } from "../copy/errors";
import { reasonCopy } from "../copy/reasons";
import { bytesPercent, fileProgress, ScanProgress, typeOf } from "./ScanProgress";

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

/** web W72: a stat card's number, found by its label. */
function stat(label: string): string | null | undefined {
  return screen.getByText(label).closest(".dsg-statcard")?.querySelector(".dsg-statcard-number")?.textContent;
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
    // web W72: the canvas's counters, as stat cards
    expect(stat("Files Done")).toBe("2");  // finished: done or failed
    expect(stat("Findings So Far")).toBe("5");
    expect(stat("Files Failed")).toBe("1");
    const now = screen.getByRole("heading", { name: "Now scanning" }).closest("section")!;
    expect(within(now).getByText("file-2.txt")).toBeTruthy();
    expect(within(now).getByText("Detecting")).toBeTruthy();  // the file's stage badge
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
    expect(stat("Speed")).toBe("1");  // web W84: a whole number, as the canvas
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

  // web K2, W84: nothing was cut off, so Resume simply continues; the canvas's paused lines
  it("says nothing is lost and Resume continues", async () => {
    const fetchMock = renderPage(scan("paused", [file(0, "done"), file(1, "queued")]),
                                 { "POST /v1/upload-scans/s1/control": scan("queued", []) });
    expect(await screen.findByText("The scan is paused. Nothing is lost. Resume when you're ready.")).toBeTruthy();
    expect(screen.getByText("Resume to continue")).toBeTruthy();
    expect(document.body.textContent).not.toContain("restart");
    await userEvent.setup().click(screen.getByRole("button", { name: "Resume" }));
    const call = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/control"))!;
    expect(JSON.parse(call[1]!.body as string)).toEqual({ action: "resume" });
  });

  it("names the in-flight file in the Stop dialog", async () => {
    renderPage(scan("running", [file(0, "done"), file(1, "detecting"), file(2, "queued"), file(3, "queued")]));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Stop" }));
    const text = screen.getByRole("dialog").textContent;  // web K3, W72
    expect(text).toContain("We'll finish file-1.txt, then stop.");
    expect(text).toContain("You keep results for the 1 file already scanned.");
    expect(text).toContain("The other 2 files won't be scanned. You can scan them later with the same settings.");  // web W84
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
    // web W72, W84: newest first, as the canvas's Control Timeline, under its live row
    const labels = ["Scanning 2 files", "Scan resumed", "Scan paused", "Pause requested", "Scan started", "Scan created"];
    expect(items).toHaveLength(labels.length);
    labels.forEach((label, i) => expect(items[i].startsWith(label)).toBe(true));
    expect(items[0]).toContain("System · now");
    expect(items[3]).toContain("arjun · ");
    expect(items[2]).not.toContain(" · ");  // the scan itself paused: no actor
    expect(activity.querySelector(".tl-dot--pause")).toBeTruthy();
  });

  // PRD S9, R10
  it("explains partial results after a stop", async () => {
    renderPage(scan("stopped", [file(0, "done"), file(1, "not_scanned"), file(2, "not_scanned")],
                    { finished_ms: t0 + 300_000 }));
    // web W84: the canvas's stopped lines
    expect(await screen.findByText(/^1 of 3 files scanned · 0 findings ready to review/)).toBeTruthy();
    expect(screen.getByText(/2 files were not\s+scanned\. You can start a new scan with only those files and the same settings\./)).toBeTruthy();
    expect(screen.getByText("This scan was stopped. 1 of 3 files scanned. Results for those files are ready to review.")).toBeTruthy();
    // web W72: files the stop left unread count neither in the percent nor as done
    expect(screen.getByRole("progressbar", { name: "Scan progress" }).getAttribute("aria-valuenow")).toBe("33");
    // web W98: nor in the bytes read (they once counted whole: "6.0 KB of 6.0 KB")
    expect(screen.getByText("· 2.0 KB of 6.0 KB")).toBeTruthy();
    expect(stat("Files Done")).toBe("1");
    expect(screen.getByRole("link", { name: "View Partial Results" }).getAttribute("href")).toBe("/scans/s1/results");
    // web W106 (canvas 04d): the summary has its own way to the results
    const summary = screen.getByText(/^1 of 3 files scanned/).closest(".sp-stopped")!;
    expect(within(summary as HTMLElement).getByRole("link", { name: /View Partial Results/i })
      .getAttribute("href")).toBe("/scans/s1/results");
  });

  // web W106 (canvas 04): the file being read, the next one up, finished files newest first, the rest
  it("lists what is being read, then the next file, then finished files newest first", async () => {
    renderPage(scan("pausing", [file(0, "done"), file(1, "done"), file(2, "extracting"), file(3, "queued"),
                                file(4, "queued"), file(5, "failed")]));
    const table = await screen.findByRole("table");
    const names = within(table).getAllByRole("row").slice(1).map((r) => r.querySelector("td")?.textContent ?? "");
    expect(names.map((n) => n.match(/file-\d/)?.[0])).toEqual(
      ["file-2", "file-3", "file-5", "file-1", "file-0", "file-4"]);
    expect(screen.getByText("files / min · pausing")).toBeTruthy();
  });

  it("scans only the files a stop left unscanned", async () => {
    const fetchMock = renderPage(
      scan("stopped", [file(0, "done"), file(1, "not_scanned"), file(2, "not_scanned")]),
      { "POST /v1/upload-scans/s1/rescan": scan("queued", [file(0, "done"), file(1, "queued"), file(2, "queued")]) });
    await userEvent.setup().click(await screen.findByRole("button", { name: "Scan Remaining 2 Files" }));
    const call = fetchMock.mock.calls.find(([url, init]) =>
      String(url).endsWith("/rescan") && (init as RequestInit).method === "POST")!;
    expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual({ only: "not_scanned" });
  });

  it("offers no partial scan once the files are deleted or nothing was left out", async () => {
    renderPage(scan("stopped", [file(0, "done"), file(1, "not_scanned")], { files_state: "deleted" }));
    await screen.findByText(/^1 of 2 files scanned/);
    expect(screen.queryByRole("button", { name: /Scan Remaining/ })).toBeNull();
  });

  // PRD V7
  it("shows the configuration used, including changes to the pack", async () => {
    renderPage(scan("running", [file(0, "queued")]));
    const config = (await screen.findByRole("heading", { name: "Configuration Used" })).closest("section")!;
    // web W84: one line per part, as the canvas
    expect(config.textContent).toContain("GDPR · 2 data types (PI 1, PFI 1); modified: 2 off, 1 on");
    expect(config.textContent).toContain("Label style");
    expect(config.textContent).toContain("Started Byalex");
    expect(config.textContent).toContain("Upload · 1 file (");
  });

  it("names the style options that differ from the defaults", async () => {
    renderPage(scan("running", [file(0, "queued")], { config: {
      pack: "GDPR", mode: "balanced", style: "asterisks", data_types: ["PERSON"],
      style_options: { asterisk_char: "#", asterisk_fixed: true, label_brackets: "curly",
                       label_case: "title", partial_keep: 2, partial_side: "start", label_text: {}, label_numbered: false } } }));
    // web W84: the options are in the full configuration
    await userEvent.setup().click(await screen.findByRole("button", { name: "View Full Configuration" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog.textContent).toContain(
      "asterisks written as #; asterisk masks always 8 characters; labels in {{ }}; " +
      "labels in Title Case; partial mask keeps 2 at the start");
    expect(dialog.textContent).toContain("Person");
  });
});

describe("Stop while paused", () => {
  it("says the remaining files won't be scanned", async () => {
    renderPage(scan("paused", [file(0, "done"), file(1, "queued"), file(2, "queued")]));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Stop" }));
    const text = screen.getByRole("dialog").textContent;
    expect(text).toContain("The 2 files won't be scanned. You can scan them later with the same settings.");
    expect(text).toContain("You keep results for the 1 file already scanned.");
  });

  // PRD P9
  it("explains why a file failed", async () => {
    const failed = { ...file(0, "failed"), error_code: "invalid_pdf_signature" };
    renderPage(scan("completed", [failed], { finished_ms: t0 + 1000 }));
    expect((await screen.findByText(/^This isn't a valid PDF\./)).className).toBe("sp-fail");  // web W72: with its fix
  });

  // web W16 (PRD P5, P6): a scanned page is read with OCR, and the file says how far it has got
  it("shows the OCR stage and how far through the file the scan is", async () => {
    const scanning = { ...file(1, "reading_image"), name: "scans.pdf", extension: ".pdf",
                       progress_done: 2, progress_total: 40, progress_unit: "pages" as const };
    renderPage(scan("running", [file(0, "done", 3), scanning]));
    const now = (await screen.findByRole("heading", { name: "Now scanning" })).closest("section")!;
    expect(within(now).getByText("Reading Image")).toBeTruthy();  // web W72: the stage badge
    expect(within(now).getByText(/^PDF · .+ · Page 3 of 40$/)).toBeTruthy();
    expect(within(now).getByRole("progressbar", { name: "scans.pdf: how far through the file" })
      .getAttribute("aria-valuetext")).toBe("Page 3 of 40");
    const table = screen.getByRole("table");
    expect(within(table).getByText("Reading Image")).toBeTruthy();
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
    await screen.findByRole("heading", { name: "Now scanning" });
    expect(screen.queryByRole("button", { name: /^Retry/ })).toBeNull();
  });

  // web W10 (PRD P1): the percent is of the bytes read, so one large file does not stall it
  it("counts progress by bytes, the file in hand as far as it has got", () => {
    const big = { ...file(1, "extracting"), size_bytes: 8000, progress_done: 4000, progress_total: 8000,
                  progress_unit: "bytes" as const };
    expect(bytesPercent([{ ...file(0, "done"), size_bytes: 2000 }, big])).toBe(60);  // (2000 + 4000) / 10000
    expect(bytesPercent([{ ...file(0, "done"), size_bytes: 9999 }, { ...file(1, "queued"), size_bytes: 1 }])).toBe(99);
    expect(bytesPercent([file(0, "done"), file(1, "failed")])).toBe(100);
    expect(bytesPercent([{ ...file(0, "done"), size_bytes: 0 }, { ...file(1, "queued"), size_bytes: 0 }])).toBe(50);
    const pages = { ...file(2, "reading_image"), extension: ".pdf", size_bytes: 1000, progress_done: 1,
                    progress_total: 4, progress_unit: "pages" as const };
    expect(bytesPercent([pages])).toBe(25);
    // web W98: a file a stop left unscanned was never read
    expect(bytesPercent([file(0, "done"), file(1, "not_scanned")])).toBe(50);
  });

  // web W10: each file's type, and filters by type and stage
  it("filters the files by type and stage", async () => {
    const user = userEvent.setup();
    renderPage(scan("running", [file(0, "done"), { ...file(1, "failed"), name: "scan.pdf", extension: ".pdf" },
                                file(2, "extracting"), file(3, "queued")]));
    const table = await screen.findByRole("table", { name: "Files" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toContain("Type");
    const names = () => within(table).getAllByRole("row").slice(1).map((r) => r.querySelector("td span")?.textContent);
    expect(names()).toHaveLength(4);
    const stage = screen.getByRole("group", { name: "Stage" });
    await user.click(within(stage).getByRole("button"));
    await user.click(within(stage).getByRole("option", { name: "In progress" }));
    expect(names()).toEqual(["file-2.txt"]);
    expect(screen.getByText(/1 of 4 files/)).toBeTruthy();
    await user.click(within(stage).getByRole("button"));
    await user.click(within(stage).getByRole("option", { name: "All stages" }));
    const type = screen.getByRole("group", { name: "File type" });
    await user.click(within(type).getByRole("button"));
    await user.click(within(type).getByRole("option", { name: "PDF" }));
    expect(names()).toEqual(["scan.pdf"]);
  });

  // web W10 (K2): Pause says first that the file in hand is finished
  it("asks before pausing and says the current file is finished first", async () => {
    const user = userEvent.setup();
    const fetchMock = renderPage(scan("running", [file(0, "done"), file(1, "detecting"), file(2, "queued")]),
                                 { "POST /v1/upload-scans/s1/control": scan("pausing", [file(0, "done"), file(1, "detecting"), file(2, "queued")]) });
    await user.click(await screen.findByRole("button", { name: "Pause" }));
    const dialog = screen.getByRole("dialog");
    expect(dialog.textContent).toContain("We'll finish file-1.txt, then pause. Nothing is lost");
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith("/control"))).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "Pause After This File" }));
    const call = fetchMock.mock.calls.find(([url]) => String(url).endsWith("/control"))!;
    expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual({ action: "pause" });
  });

  // web W10: a stopped scan names what wasn't scanned; a finished one says when it finished
  it("names the files a stop left and when the scan finished", async () => {
    renderPage(scan("stopped", [file(0, "done", 4), file(1, "not_scanned"), file(2, "not_scanned")],
                    { finished_ms: t0 + 300_000 }));
    expect(await screen.findByText("Not scanned: file-1.txt, file-2.txt")).toBeTruthy();
    expect(screen.getByText(/4 findings/)).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "Time" })).getByText("Scan stopped")).toBeTruthy();  // web W84
  });

  // web W13: the Redacted Log's events are named on the timeline
  it("names the Redacted Log's events", async () => {
    renderPage(scan("completed", [file(0, "done")], { finished_ms: t0 + 60_000, events: [
      { action: "redacted_log_viewed", actor: "priya", at_ms: t0 + 1 },
      { action: "redacted_log_exported", actor: "priya", at_ms: t0 + 2 }] }));
    const activity = (await screen.findByRole("heading", { name: "Activity" })).closest("section")!;
    expect(activity.textContent).toContain("Redacted Log viewed");
    expect(activity.textContent).toContain("Redacted Log downloaded");
  });

  // web W11 (PRD S8; web K18): only the person who started a scan, or an admin, pauses or stops it
  it("turns Pause and Stop off for a reviewer who didn't start the scan", async () => {
    mockFetch({ "GET /v1/upload-scans/s1": scan("running", [file(0, "detecting")]), "GET /v1/catalog": CATALOG });
    render(<AsRole role="reviewer"><MemoryRouter initialEntries={["/scans/s1"]}><AnnouncerProvider><Routes>
      <Route path="/scans/:id" element={<ScanProgress />} /></Routes></AnnouncerProvider></MemoryRouter></AsRole>);
    expect((await screen.findByRole("button", { name: "Pause" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Stop" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("Only alex, who started this scan, or an administrator can pause or stop it.")).toBeTruthy();
  });

  // web W17 (PRD S8; web K18): Retry and Scan the Other Files are the owner's too
  it("turns Retry and Scan the Other Files off for a reviewer who didn't start the scan", async () => {
    mockFetch({ "GET /v1/upload-scans/s1": scan("stopped", [file(0, "failed"), file(1, "not_scanned")]),
                "GET /v1/catalog": CATALOG });
    render(<AsRole role="reviewer"><MemoryRouter initialEntries={["/scans/s1"]}><AnnouncerProvider><Routes>
      <Route path="/scans/:id" element={<ScanProgress />} /></Routes></AnnouncerProvider></MemoryRouter></AsRole>);
    expect((await screen.findByRole("button", { name: "Scan Remaining 1 File" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByRole("button", { name: "Retry file-0.txt" })).toBeNull();
  });

  // web W84: the canvas's friendly kind of file in the Files table
  it("names each file's kind as the canvas does", () => {
    expect([".tiff", ".eml", ".xlsx", ".docx", ".pdf", ".txt", ".zzz", ""].map((extension) => typeOf({ extension })))
      .toEqual(["Image", "Email", "Spreadsheet", "Word", "PDF", "Text", "ZZZ", "—"]);
  });
  // web W123: an SVG is a drawing, and its codes have plain words
  it("names an SVG as a drawing and says why one couldn't be read", () => {
    expect(typeOf({ extension: ".SVG" })).toBe("Drawing");
    expect(errorCopy("svg_invalid").title).toBe("This SVG drawing can't be read.");
    expect(reasonCopy("embedded_image_not_scanned").text).toBe("A picture inside the file isn't scanned");
  });

  // web W125: a DICOM file is a medical image
  it("names a DICOM file as a medical image and says when its pixels weren't read", () => {
    expect(typeOf({ extension: ".dcm" })).toBe("Medical image");
    expect(errorCopy("dicom_invalid").title).toBe("This DICOM file can't be read.");
    expect(reasonCopy("dicom_pixels_not_read").text).toBe("The image's pixels weren't read for burned-in text");
  });
  // web W126, W127: Word and PowerPoint 97-2003 files, and why their pictures weren't read
  it("names .doc and .ppt files and says their pictures weren't scanned", () => {
    expect(typeOf({ extension: ".doc" })).toBe("Word");
    expect(typeOf({ extension: ".ppt" })).toBe("Presentation");
    expect(errorCopy("encrypted_ppt_not_supported").title).toBe("Password-protected PowerPoint decks aren't scanned.");
    expect(reasonCopy("ppt_pictures_not_read").text).toBe("Pictures in the PowerPoint deck weren't scanned");
    expect(reasonCopy("doc_pictures_not_read").text).toBe("Pictures in the Word document weren't scanned");
  });
  // web W128: a deck's master that couldn't be read (its slides were)
  it("says when a PowerPoint master couldn't be read", () => {
    expect(reasonCopy("masters_not_read").text).toBe("A master slide in the PowerPoint deck couldn't be read");
  });
});
