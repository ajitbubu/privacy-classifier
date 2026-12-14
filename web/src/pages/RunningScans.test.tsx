import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it } from "vitest";
import { vi } from "vitest";

import "../ds";
import type { Scan, SourceRun } from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { HEALTH_OK, mockFetch as mockApi } from "../test/mockApi";
import { AsRole } from "../test/asRole";
import { RunningScans, runLink, runTimeLeft, scheduleText, startsAfter } from "./RunningScans";
import { CATALOG } from "../test/catalog";

const now = Date.now();
function scan(id: string, state: Scan["state"], extra: Partial<Scan> = {}): Scan {
  return { id, name: `Scan ${id}`, state, control: null, created_by: "alex", created_ms: now - 60_000,
           started_ms: now - 50_000, finished_ms: null, expires_ms: now + 1e9, files_total: 4,
           files_state: "present", error_code: null, config: {},
           progress: { files_finished: 1, findings: 12, percent: 25 }, ...extra };
}

// web W41: the page also lists source runs; none unless a test gives some.
const mockFetch = (routes: Record<string, unknown>) =>
  mockApi({ "GET /v1/source-runs": { runs: [], truncated: false }, ...routes });

function run(id: string, status: SourceRun["status"], extra: Partial<SourceRun> = {}): SourceRun {
  return { id, source: `share-${id}`, source_id: `src-${id}`, kind: "fs", status, started_ms: now - 600_000, finished_ms: null,
           assets_total: 10, assets_done: 4, findings_found: 7, started_by: "Priya Menon", control: null,
           control_by: null, error_code: null, reason: null, resumable: true, stale: false, ...extra };
}

function renderPage() {
  return render(<MemoryRouter><AnnouncerProvider><RunningScans /></AnnouncerProvider></MemoryRouter>);
}

afterEach(() => vi.unstubAllGlobals());

describe("Running Scans", () => {
  // PRD V1, V2
  it("lists active scans with progress, findings and tab counts", async () => {
    mockFetch({ "GET /v1/upload-scans": { scans: [scan("a", "running"), scan("b", "paused"),
                scan("c", "completed"), scan("d", "draft", { files_state: "deleted" })] },
                "GET /v1/health": HEALTH_OK });
    renderPage();
    const table = await screen.findByRole("table", { name: "Active scans" });
    expect(within(table).getAllByRole("row")).toHaveLength(3);  // header + 2
    expect(screen.getByRole("tab", { name: /Active 2/ })).toBeTruthy();
    expect(screen.getByRole("tab", { name: /Completed 1/ })).toBeTruthy();
    expect(within(table).getByRole("progressbar", { name: "Scan a progress" })
      .getAttribute("aria-valuenow")).toBe("25");
    expect(within(table).getAllByText("12")).toHaveLength(2);
    expect(within(table).getByRole("link", { name: "Scan a" }).getAttribute("href")).toBe("/scans/a");
    expect(within(table).queryByText("Scan d")).toBeNull();  // cancelled draft is gone
  });

  // web W98: the percent is the scan page's (bytes), from the API, not files finished of all
  it("shows the percent the scan's own page shows", async () => {
    mockFetch({ "GET /v1/upload-scans": { scans: [scan("a", "running", {
                  progress: { files_finished: 1, findings: 0, percent: 62 } })] },
                "GET /v1/health": HEALTH_OK });
    renderPage();
    const table = await screen.findByRole("table", { name: "Active scans" });
    expect(within(table).getByRole("progressbar", { name: "Scan a progress" })
      .getAttribute("aria-valuenow")).toBe("62");
  });

  // web W98: a draft goes on to its setup; the tabs carry no count until the lists load
  it("offers Continue Setup on a draft, and no tab counts while loading", async () => {
    mockFetch({ "GET /v1/upload-scans": { scans: [scan("d", "draft", { started_ms: null, progress: undefined })] },
                "GET /v1/health": HEALTH_OK });
    renderPage();
    expect(screen.getByRole("tab", { name: "Active" })).toBeTruthy();  // loading: no "0"
    const table = await screen.findByRole("table", { name: "Active scans" });
    expect(within(table).getByRole("link", { name: "Continue Setup: Scan d" }).getAttribute("href"))
      .toBe("/scans/d/configure");
    expect(screen.getByRole("tab", { name: /Active 1/ })).toBeTruthy();
  });

  // web W84: the canvas's lede, no number cards (another design's), and a queued scan's place
  it("says what the page is for, and when a queued scan starts", async () => {
    mockFetch({ "GET /v1/upload-scans": { scans: [scan("a", "running"), scan("q", "queued", { created_ms: now - 30_000 }),
                scan("r", "queued", { created_ms: now - 10_000 })] }, "GET /v1/health": HEALTH_OK });
    renderPage();
    expect(await screen.findByText("See every scan, how far it has got, and pause, resume or stop it.")).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Scans now" })).toBeNull();
    expect(startsAfter(scan("r", "queued", { created_ms: now - 10_000 }), [scan("a", "running"),
      scan("q", "queued", { created_ms: now - 30_000 })])).toBe("Starts after 2 scans");
    expect(startsAfter(scan("q", "queued"), [])).toBe("Starts next");
  });

  it("asks before cancelling a queued scan, in the canvas's words", async () => {
    mockFetch({ "GET /v1/upload-scans": { scans: [scan("q", "queued")] }, "GET /v1/health": HEALTH_OK });
    renderPage();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Cancel Scan q" }));
    expect(screen.getByRole("dialog", { name: "Cancel Scan q?" }).textContent)
      .toContain("This scan hasn't started. It will be removed from the queue; you can start it again later.");
  });

  // PRD V5
  it("lists only scans started within the period, last 7 days by default", async () => {
    mockFetch({ "GET /v1/upload-scans": { scans: [scan("a", "running"),
                scan("old", "paused", { created_ms: now - 30 * 86_400_000 })] },
                "GET /v1/health": HEALTH_OK });
    renderPage();
    const table = await screen.findByRole("table", { name: "Active scans" });
    expect(within(table).getByRole("link", { name: "Scan a" })).toBeTruthy();
    expect(within(table).queryByText("Scan old")).toBeNull();
  });

  // Regression: the API caps the list; the page must say so (PR #1 review).
  it("says when only the newest scans are listed", async () => {
    mockFetch({ "GET /v1/upload-scans": { scans: [scan("a", "running")], truncated: true },
                "GET /v1/health": HEALTH_OK });
    renderPage();
    expect(await screen.findByText(/Showing the newest 200 scans/)).toBeTruthy();
  });

  it("adds no note when the list is complete", async () => {
    mockFetch({ "GET /v1/upload-scans": { scans: [scan("a", "running")], truncated: false },
                "GET /v1/health": HEALTH_OK });
    renderPage();
    await screen.findByRole("table", { name: "Active scans" });
    expect(screen.queryByText(/Showing the newest/)).toBeNull();
  });

  it("says a queued scan is waiting when no worker is running", async () => {
    mockFetch({ "GET /v1/upload-scans": { scans: [scan("q", "queued")] },
                "GET /v1/health": { ...HEALTH_OK, worker: "stale" } });
    renderPage();
    expect(await screen.findByText("Waiting for a worker")).toBeTruthy();
  });

  it("confirms Stop in a dialog that traps focus and returns it", async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch({
      "GET /v1/upload-scans": { scans: [scan("a", "running")] }, "GET /v1/health": HEALTH_OK,
      "POST /v1/upload-scans/a/control": scan("a", "running", { control: "stop" }) });
    renderPage();
    const stop = await screen.findByRole("button", { name: "Stop Scan a" });
    await user.click(stop);
    const dialog = screen.getByRole("dialog", { name: "Stop Scan a?" });  // web W84: the canvas's row dialog
    expect(dialog.textContent).toContain("We'll finish the file in progress, then stop. You keep results for the files already scanned, and nothing is redacted until you approve it.");
    expect(document.activeElement?.textContent).toBe("Keep Scanning");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(stop);
    expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/control"))).toBe(false);

    await user.click(stop);
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Stop Scan" }));
    const call = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/control"))!;
    expect(JSON.parse(call[1]!.body as string)).toEqual({ action: "stop" });
  });

  // PRD V3
  it("pauses a running scan", async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch({
      "GET /v1/upload-scans": { scans: [scan("a", "running")] }, "GET /v1/health": HEALTH_OK,
      "POST /v1/upload-scans/a/control": scan("a", "pausing") });
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Pause Scan a" }));
    const call = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/control"))!;
    expect(JSON.parse(call[1]!.body as string)).toEqual({ action: "pause" });
  });

  // web W41 (mockup 05): the Active tab's empty state, then another tab
  it("shows the empty state when nothing is active", async () => {
    mockFetch({ "GET /v1/upload-scans": { scans: [scan("c", "completed")] }, "GET /v1/health": HEALTH_OK });
    renderPage();
    expect(await screen.findByText("No active scans")).toBeTruthy();
    expect(screen.getByText("When you start a scan, you can follow its progress and pause or stop it here.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Start a New Scan" })).toBeTruthy();
    await act(async () => {
      await userEvent.setup().click(screen.getByRole("tab", { name: /Completed 1/ }));
    });
    const table = screen.getByRole("table", { name: "Completed scans" });
    // web W106 (canvas 05): nothing here can be paused or stopped, so no empty select column
    expect(within(table).getAllByRole("columnheader")[0].textContent).toBe("Scan");
    expect(within(table).queryByRole("checkbox")).toBeNull();
  });

  // PRD S8
  it("turns scan controls off for a viewer and says why", async () => {
    mockFetch({ "GET /v1/upload-scans": { scans: [scan("a", "running")] }, "GET /v1/health": HEALTH_OK });
    render(<AsRole role="viewer"><MemoryRouter><AnnouncerProvider><RunningScans /></AnnouncerProvider></MemoryRouter></AsRole>);
    const table = await screen.findByRole("table", { name: "Active scans" });
    expect((await within(table).findByRole("button", { name: "Pause Scan a" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "New Scan" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByRole("link", { name: "New Scan" })).toBeNull();
    expect(screen.getByText(
      "You are signed in as a viewer. Starting, pausing or stopping a scan needs a reviewer.")).toBeTruthy();
    expect(within(table).getByRole("link", { name: "Scan a" })).toBeTruthy();  // reading stays open
  });

  it.each(["reviewer", "admin", null] as const)("leaves scan controls on for %s", async (role) => {
    // web W11 (K18): the reviewer's own scan (AsRole signs in as asha)
    mockFetch({ "GET /v1/upload-scans": { scans: [scan("a", "running", { created_by: "asha" })] }, "GET /v1/health": HEALTH_OK });
    render(<AsRole role={role}><MemoryRouter><AnnouncerProvider><RunningScans /></AnnouncerProvider></MemoryRouter></AsRole>);
    const table = await screen.findByRole("table", { name: "Active scans" });
    expect((await within(table).findByRole("button", { name: "Pause Scan a" }) as HTMLButtonElement).disabled).toBe(false);
    expect(screen.getByRole("link", { name: "New Scan" })).toBeTruthy();
    expect(screen.queryByText(/You are signed in as/)).toBeNull();
  });

  // web W41: mockup 05 Running Scans
  describe("mockup 05 Running Scans", () => {
    const routes = (extra: Record<string, unknown> = {}) => ({
      "GET /v1/upload-scans": { scans: [
        scan("a", "running", { name: "Payroll", created_by: "Arjun Rao", config: { pack: CATALOG.packs[0].id } }),
        scan("b", "paused", { name: "Claims" }), scan("c", "failed"),
        scan("d", "completed", { finished_ms: now - 1000 })] },
      "GET /v1/health": HEALTH_OK, "GET /v1/catalog": CATALOG,
      "GET /v1/source-runs": { runs: [run("r1", "running"), run("r2", "paused", { reason: "uploads_first" }),
                                      run("r3", "running", { kind: "sharepoint", resumable: false, started_by: null })],
                              truncated: false },
      ...extra,
    });

    it("shows safe SAP request and recovery counters in run history", async () => {
      mockFetch(routes({ "GET /v1/source-runs": { runs: [run("sap", "completed", {
        kind: "s4hana", started_ms: now - 1000, finished_ms: now, assets_done: 2,
        sap_telemetry: { http_requests: 23, http_failures: 2, throttled_retries: 1,
          auth_renewals: 1, cursor_expired_restarts: 1, provider_budget_wait_ms: 4_500,
          throttle_retry_wait_ms: 2_000, provider_budget_deferrals: 1 },
      })], truncated: false } }));
      renderPage();
      await userEvent.setup().click(await screen.findByRole("tab", { name: /Completed/ }));
      const table = await screen.findByRole("table", { name: "Completed scans" });
      expect(within(table).getByText(
        "SAP S/4HANA · 10 files · Average run rate: 2.00 objects/s · HTTP requests: 23 · HTTP failures: 2 · Throttle retries: 1 · Auth renewals: 1 · Cursor restarts: 1 · Provider wait: 4.5s · Retry-After wait: 2.0s · Deferred waits: 1",
      )).toBeTruthy();
    });

    // sap R18 (app check): a run stopped because its source was deleted says so, in the style a
    // failed run's reason uses; a run a person stopped has no reason to show
    it("says why a run was stopped when it has a reason", async () => {
      mockFetch(routes({ "GET /v1/source-runs": { runs: [
        run("gone", "stopped", { finished_ms: now - 1000, error_code: "source_deleted" }),
        run("asked", "stopped", { finished_ms: now - 2000, control: "stop", control_by: "Priya Menon" }),
      ], truncated: false } }));
      renderPage();
      await userEvent.setup().click(await screen.findByRole("tab", { name: /Stopped/ }));
      const table = await screen.findByRole("table", { name: "Stopped scans" });
      const note = within(table).getByText("The scan stopped because its source was deleted.");
      expect(note.className).toBe("sc-problem");
      expect(within(table).queryByText("source_deleted")).toBeNull();
      expect(table.querySelectorAll(".sc-problem")).toHaveLength(1);
    });

    it("has no number tiles and no scheduled list: the list is the page", async () => {
      mockFetch(routes());
      renderPage();
      await screen.findByRole("table", { name: "Active scans" });
      expect(screen.getByRole("heading", { name: "Running Scans" })).toBeTruthy();
      expect(screen.queryByRole("region", { name: "Scan totals" })).toBeNull();
      expect(screen.queryByRole("region", { name: "Scheduled Scans" })).toBeNull();
    });

    it("lists upload scans and source runs together, with who started each", async () => {
      mockFetch(routes());
      renderPage();
      const table = await screen.findByRole("table", { name: "Active scans" });
      expect(await within(table).findByText("share-r1")).toBeTruthy();
      expect(within(table).getAllByRole("row")).toHaveLength(6);  // header + 2 uploads + 3 runs
      expect(screen.getByRole("tab", { name: /Active 5/ })).toBeTruthy();
      expect(within(table).getByText(`Upload · 4 files · ${CATALOG.packs[0].label}`)).toBeTruthy();
      expect(within(table).getAllByText("Folder · 10 files")).toHaveLength(2);
      expect(within(table).getByText("SharePoint · 10 files")).toBeTruthy();
      expect(within(table).getByRole("progressbar", { name: "share-r1 progress" }).getAttribute("aria-valuenow")).toBe("40");
      expect(within(table).getByText("AR")).toBeTruthy();  // Arjun Rao's initials
      expect(within(table).getByText("Schedule")).toBeTruthy();  // a scheduled run
      expect(within(table).getByText("Gave way to an upload; goes on after it")).toBeTruthy();
    });

    it("pauses, resumes and stops a source run; a CLI run has Stop only", async () => {
      const user = userEvent.setup();
      const fetchMock = mockFetch({ ...routes(),
        "POST /v1/source-runs/r1/control": { state: "pause_requested" },
        "POST /v1/source-runs/r2/control": { state: "resumed" },
        "POST /v1/source-runs/r3/control": { state: "stop_requested" } });
      renderPage();
      await user.click(await screen.findByRole("button", { name: "Pause share-r1" }));
      await user.click(screen.getByRole("button", { name: "Resume share-r2" }));
      expect(screen.queryByRole("button", { name: "Pause share-r3" })).toBeNull();
      await user.click(screen.getByRole("button", { name: "Stop share-r3" }));
      const dialog = screen.getByRole("dialog", { name: "Stop this scan of share-r3?" });
      expect(dialog.textContent).toContain("nothing that wasn't reached is taken to be gone");
      await user.click(within(dialog).getByRole("button", { name: "Stop Scan" }));
      const bodies = fetchMock.mock.calls.filter(([u]) => String(u).includes("/v1/source-runs/"))
        .map(([u, init]) => [String(u).split("/")[4], JSON.parse(init!.body as string).action]);
      expect(bodies).toEqual([["r1", "pause"], ["r2", "resume"], ["r3", "stop"]]);
    });

    it("shows a resumed scan as queued until it goes on", async () => {
      mockFetch(routes({ "GET /v1/source-runs": { runs: [run("r1", "resumed")], truncated: false } }));
      renderPage();
      const table = await screen.findByRole("table", { name: "Active scans" });
      expect(await within(table).findByText("Queued")).toBeTruthy();
      expect(within(table).getByText("Goes on next")).toBeTruthy();
      expect(within(table).queryByRole("button", { name: /share-r1/ })).toBeNull();
    });

    // web W92: a pause on its way can still become a stop; a stop on its way is not offered again
    it("offers Stop on a pausing run, and nothing once a stop is on its way", async () => {
      mockFetch(routes({ "GET /v1/source-runs": { runs: [run("r1", "running", { control: "pause" }),
                                                          run("r2", "running", { control: "stop" })], truncated: false } }));
      renderPage();
      const table = await screen.findByRole("table", { name: "Active scans" });
      expect(await within(table).findByText("Pausing")).toBeTruthy();
      expect(within(table).getByRole("button", { name: "Stop share-r1" })).toBeTruthy();
      expect(within(table).queryByRole("button", { name: "Pause share-r1" })).toBeNull();
      expect(within(table).queryByRole("button", { name: /share-r2/ })).toBeNull();
    });

    // web W92: a run whose worker is gone never reaches a file boundary: it says so, offers only
    // Stop, and Stop ends it at once
    it("stops a run whose worker is gone at once, and says why it is stuck", async () => {
      const user = userEvent.setup();
      const fetchMock = mockFetch(routes({
        "GET /v1/source-runs": { runs: [run("r1", "running", { control: "stop", stale: true })], truncated: false },
        "POST /v1/source-runs/r1/control": { state: "stopped" } }));
      renderPage();
      const row = (await screen.findByText("share-r1")).closest("tr")!;
      expect(row.textContent).toContain("The worker is not running this scan");
      expect(within(row).queryByRole("button", { name: "Pause share-r1" })).toBeNull();
      await user.click(within(row).getByRole("button", { name: "Stop share-r1" }));
      const dialog = screen.getByRole("dialog", { name: "Stop this scan of share-r1?" });
      expect(dialog.textContent).toContain("stops at once");
      await user.click(within(dialog).getByRole("button", { name: "Stop Scan" }));
      expect(fetchMock.mock.calls.some(([u, init]) => String(u).includes("/v1/source-runs/r1/control")
        && JSON.parse((init as RequestInit).body as string).action === "stop")).toBe(true);
      expect(await screen.findByText("Scan stopped")).toBeTruthy();
    });

    // web W92: Scan Again on a run that ended, for a saved source (an admin's, as Scan Now is)
    it("offers Scan Again on an ended run of a saved source, to an admin", async () => {
      const user = userEvent.setup();
      const ended = { runs: [run("r1", "stopped", { finished_ms: now - 1000 }),
                             run("r2", "stopped", { finished_ms: now - 1000, resumable: false })], truncated: false };
      const fetchMock = mockFetch(routes({ "GET /v1/source-runs": ended,
                                           "POST /v1/saved-sources/share-r1/scan": { requested: true } }));
      render(<MemoryRouter><AnnouncerProvider><AsRole role="admin"><RunningScans /></AsRole></AnnouncerProvider></MemoryRouter>);
      await user.click(await screen.findByRole("tab", { name: /Stopped/ }));
      await user.click(await screen.findByRole("button", { name: "Scan Again share-r1" }));
      expect(screen.queryByRole("button", { name: "Scan Again share-r2" })).toBeNull();  // a CLI job's run
      expect(fetchMock.mock.calls.some(([u, init]) => String(u).includes("/v1/saved-sources/share-r1/scan")
        && (init as RequestInit).method === "POST")).toBe(true);
      expect(await screen.findByText("Scan of share-r1 asked for")).toBeTruthy();
    });

    it("offers no Scan Again to a reviewer, who cannot ask for a saved source", async () => {
      mockFetch(routes({ "GET /v1/source-runs": { runs: [run("r1", "stopped", { finished_ms: now - 1000 })], truncated: false } }));
      const user = userEvent.setup();
      render(<MemoryRouter><AnnouncerProvider><AsRole role="reviewer"><RunningScans /></AsRole></AnnouncerProvider></MemoryRouter>);
      await user.click(await screen.findByRole("tab", { name: /Stopped/ }));
      await screen.findByText("share-r1");
      expect(screen.queryByRole("button", { name: "Scan Again share-r1" })).toBeNull();
    });

    it("filters by state, source and person, and clears them", async () => {
      const user = userEvent.setup();
      mockFetch(routes());
      renderPage();
      const table = await screen.findByRole("table", { name: "Active scans" });
      await within(table).findByText("share-r1");
      // web W84: always there, as the canvas; off while nothing is narrowed
      expect((screen.getByRole("button", { name: "Clear Filters" }) as HTMLButtonElement).disabled).toBe(true);
      await user.type(screen.getByRole("searchbox", { name: "Search scans" }), "pay");
      expect(within(table).getAllByRole("row")).toHaveLength(2);  // header + Payroll
      await user.click(screen.getByRole("button", { name: "Clear Filters" }));
      expect(within(table).getAllByRole("row")).toHaveLength(6);
    });

    it("words a schedule", () => {
      expect(scheduleText({ interval_minutes: null, hint: null, watch: false })).toBe("Run by hand or by your own scheduler");
      expect(scheduleText({ interval_minutes: 60, hint: null, watch: true })).toBe("Every hour, and as files change");
      expect(scheduleText({ interval_minutes: 2880, hint: null, watch: false })).toBe("Every 2 days");
      expect(scheduleText({ interval_minutes: 45, hint: "Nightly at 1:00", watch: false })).toBe("Nightly at 1:00");
    });

    it("makes a time left from the run's pace", () => {
      expect(runTimeLeft(run("x", "running", { assets_total: null }), now)).toBe("Listing files…");
      expect(runTimeLeft(run("x", "running", { assets_done: 0 }), now)).toBe("Estimating…");
      // 4 of 10 files in 10 minutes: about 15 minutes for the other 6
      expect(runTimeLeft(run("x", "running"), now)).toBe("About 15 min");
      // Nearly done: words, not "About Under a minute"
      expect(runTimeLeft(run("x", "running", { assets_done: 9, started_ms: now - 30_000 }), now)).toBe("Less than a minute");
    });
  });

  // web W11 (PRD S8; web K18): a reviewer controls only the scans they started; an admin any
  it("lets a reviewer control only the scans they started", async () => {
    mockFetch({ "GET /v1/upload-scans": { scans: [scan("a", "running", { created_by: "asha" }),
                                                  scan("b", "running", { created_by: "Arjun Rao" })] },
                "GET /v1/health": HEALTH_OK,
                "GET /v1/source-runs": { runs: [run("r1", "running", { started_by: null })], truncated: false } });
    render(<AsRole role="reviewer"><MemoryRouter><AnnouncerProvider><RunningScans /></AnnouncerProvider></MemoryRouter></AsRole>);
    const table = await screen.findByRole("table", { name: "Active scans" });
    expect((within(table).getByRole("button", { name: "Pause Scan a" }) as HTMLButtonElement).disabled).toBe(false);
    expect((within(table).getByRole("button", { name: "Pause Scan b" }) as HTMLButtonElement).disabled).toBe(true);
    expect(within(table).getByText("Only Arjun Rao or an administrator can change it")).toBeTruthy();
    expect((await within(table).findByRole("button", { name: "Pause share-r1" }) as HTMLButtonElement).disabled).toBe(true);
    expect(within(table).getByText("Only an administrator can change it")).toBeTruthy();  // a scheduled run
    expect(within(table).queryByRole("checkbox", { name: "Select Scan b" })).toBeNull();
    expect(within(table).getByRole("checkbox", { name: "Select Scan a" })).toBeTruthy();
  });

  // web W11 (PRD V5): sort by start time or time left
  it("sorts by start time or by time left", async () => {
    const user = userEvent.setup();
    const t = (id: string, startedAgo: number, finished: number) => scan(id, "running", {
      created_ms: now - startedAgo, started_ms: now - 600_000, segment_started_ms: now - 600_000, active_ms: 0,
      files_total: 10, progress: { files_finished: finished, findings: 0, percent: finished * 10 } });
    mockFetch({ "GET /v1/upload-scans": { scans: [t("slow", 1000, 1), t("fast", 5000, 9), t("new", 500, 0)] },
                "GET /v1/health": HEALTH_OK });
    renderPage();
    const table = await screen.findByRole("table", { name: "Active scans" });
    const order = () => within(table).getAllByRole("link").map((a) => a.textContent);
    expect(order()).toEqual(["Scan new", "Scan slow", "Scan fast"]);  // newest first
    const sort = screen.getByRole("group", { name: "Sort" });
    await user.click(within(sort).getByRole("button"));
    await user.click(within(sort).getByRole("option", { name: "Least time left" }));
    expect(order()).toEqual(["Scan fast", "Scan slow", "Scan new"]);  // no estimate yet: last
    await user.click(within(sort).getByRole("button"));
    await user.click(within(sort).getByRole("option", { name: "Oldest first" }));
    expect(order()).toEqual(["Scan fast", "Scan slow", "Scan new"]);
  });

  // web W11 (PRD V6): select several and pause, resume or stop them together
  it("pauses or stops several scans together, a stop after confirming", async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch({
      "GET /v1/upload-scans": { scans: [scan("a", "running"), scan("b", "running"), scan("c", "paused"),
                                        scan("d", "completed")] },
      "GET /v1/health": HEALTH_OK,
      "POST /v1/upload-scans/a/control": scan("a", "pausing"),
      "POST /v1/upload-scans/b/control": new Response(JSON.stringify({ detail: "scan_not_running" }), { status: 409 }),
      "POST /v1/upload-scans/c/control": scan("c", "stopped") });
    renderPage();
    const table = await screen.findByRole("table", { name: "Active scans" });
    await user.click(within(table).getByRole("checkbox", { name: "Select every scan you can control" }));
    const bar = screen.getByRole("group", { name: "Selected scans" });
    expect(bar.textContent).toContain("3 selected");
    await user.click(within(bar).getByRole("button", { name: /Pause 2/ }));
    const posts = () => fetchMock.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === "POST")
      .map(([u, init]) => [String(u).split("/")[4], JSON.parse((init as RequestInit).body as string).action]);
    expect(posts()).toEqual([["a", "pause"], ["b", "pause"]]);  // the paused one isn't paused again
    expect((await screen.findByRole("alert")).textContent).toContain("Not changed: Scan b");
    expect(screen.queryByRole("group", { name: "Selected scans" })).toBeNull();  // the selection is done

    await user.click(within(table).getByRole("checkbox", { name: "Select Scan c" }));
    await user.click(within(screen.getByRole("group", { name: "Selected scans" })).getByRole("button", { name: /Stop 1/ }));
    const dialog = screen.getByRole("dialog", { name: "Stop 1 scan?" });
    expect(dialog.textContent).toContain("finishes the file in hand first");
    await user.click(within(dialog).getByRole("button", { name: "Stop Scans" }));
    expect(posts().at(-1)).toEqual(["c", "stop"]);
  });
});

// web W46: a finished source run links to its source's findings, as an upload links to its results
describe("A source's run", () => {
  it("offers View Results once finished, to the Findings page narrowed to its source", async () => {
    mockFetch({ "GET /v1/upload-scans": { scans: [], truncated: false }, "GET /v1/health": HEALTH_OK,
                "GET /v1/source-runs": { runs: [run("sf", "completed", { source: "Salesforce-consent", kind: "salesforce",
                                                                        source_id: "id/1", finished_ms: now })], truncated: false } });
    renderPage();
    await userEvent.setup().click(await screen.findByRole("tab", { name: /Completed/ }));
    const button = await screen.findByRole("link", { name: "View Results: Salesforce-consent" });
    expect(button.getAttribute("href")).toBe("/findings?scope=sources&source=id%2F1");
    expect(screen.getByRole("link", { name: "Salesforce-consent" }).getAttribute("href"))
      .toBe("/findings?scope=sources&source=id%2F1");
  });

  it.each(["stopped", "partial", "failed"] as const)("offers it for a %s run too", (status) => {
    expect(runLink(run("x", status))).toBe("/findings?scope=sources&source=src-x");
  });

  it.each(["running", "paused", "resumed"] as const)("offers none while it is %s", (status) => {
    expect(runLink(run("x", status))).toBeNull();
  });
});

// web W48: a source asked to scan waits under Active, saying what it waits for
describe("A queued source", () => {
  it("is listed under Active as queued, waiting for the source being scanned", async () => {
    mockFetch({ "GET /v1/upload-scans": { scans: [], truncated: false }, "GET /v1/health": HEALTH_OK,
                "GET /v1/source-runs": { runs: [run("d", "running", { source: "my-drive", kind: "gdrive" })], truncated: false,
                                         queued: [{ source: "mongo-leave-planner", kind: "mongodb", requested_by: "Priya Menon",
                                                    requested_ms: now - 60_000 }] } });
    renderPage();
    const row = (await screen.findByText("mongo-leave-planner")).closest("tr")!;
    expect(row.textContent).toContain("Waits for my-drive to finish");
    expect(row.textContent).toContain("Waiting in the queue");
    // web W92: nothing to pause or stop yet, but it can be taken out of the queue
    expect(within(row).getAllByRole("button").map((b) => b.getAttribute("aria-label")))
      .toEqual(["Cancel mongo-leave-planner"]);
  });

  // web W92: Cancel takes a queued source out of the queue
  it("takes a queued source out of the queue", async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch({ "GET /v1/upload-scans": { scans: [], truncated: false }, "GET /v1/health": HEALTH_OK,
      "GET /v1/source-runs": { runs: [], truncated: false, queued: [
        { source: "mongo-leave-planner", kind: "mongodb", requested_by: "Priya Menon", requested_ms: now }] },
      "DELETE /v1/saved-sources/mongo-leave-planner/scan": new Response(null, { status: 204 }) });
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Cancel mongo-leave-planner" }));
    expect(fetchMock.mock.calls.some(([u, init]) => String(u).includes("/v1/saved-sources/mongo-leave-planner/scan")
      && (init as RequestInit).method === "DELETE")).toBe(true);
    expect(await screen.findByText("mongo-leave-planner taken out of the queue")).toBeTruthy();
  });

  it("starts when the worker is free when nothing else is being scanned", async () => {
    mockFetch({ "GET /v1/upload-scans": { scans: [], truncated: false }, "GET /v1/health": HEALTH_OK,
                "GET /v1/source-runs": { runs: [], truncated: false, queued: [
                  { source: "mongo-leave-planner", kind: "mongodb", requested_by: null, requested_ms: now }] } });
    renderPage();
    expect((await screen.findByText("mongo-leave-planner")).closest("tr")!.textContent)
      .toContain("Starts when the worker is free");
  });
});

