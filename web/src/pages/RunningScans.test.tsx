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
import { initials, RunningScans, runTimeLeft, scheduleText } from "./RunningScans";
import { CATALOG } from "../test/catalog";

const now = Date.now();
function scan(id: string, state: Scan["state"], extra: Partial<Scan> = {}): Scan {
  return { id, name: `Scan ${id}`, state, control: null, created_by: "alex", created_ms: now - 60_000,
           started_ms: now - 50_000, finished_ms: null, expires_ms: now + 1e9, files_total: 4,
           files_state: "present", error_code: null, config: {},
           progress: { files_finished: 1, findings: 12 }, ...extra };
}

// web W41: the page also lists source runs; none unless a test gives some.
const mockFetch = (routes: Record<string, unknown>) =>
  mockApi({ "GET /v1/source-runs": { runs: [], truncated: false }, ...routes });

function run(id: string, status: SourceRun["status"], extra: Partial<SourceRun> = {}): SourceRun {
  return { id, source: `share-${id}`, kind: "fs", status, started_ms: now - 600_000, finished_ms: null,
           assets_total: 10, assets_done: 4, findings_found: 7, started_by: "Priya Menon", control: null,
           control_by: null, error_code: null, reason: null, resumable: true, ...extra };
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
    const dialog = screen.getByRole("dialog", { name: "Stop this scan?" });
    expect(within(dialog).getByText(/1 completed file keeps its results/)).toBeTruthy();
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
    expect(screen.getByRole("table", { name: "Completed scans" })).toBeTruthy();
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
    mockFetch({ "GET /v1/upload-scans": { scans: [scan("a", "running")] }, "GET /v1/health": HEALTH_OK });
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

    it("says a Pause or Stop is on its way instead of offering it again", async () => {
      mockFetch(routes({ "GET /v1/source-runs": { runs: [run("r1", "running", { control: "pause" })], truncated: false } }));
      renderPage();
      const table = await screen.findByRole("table", { name: "Active scans" });
      expect(await within(table).findByText("Pausing")).toBeTruthy();
      expect(within(table).queryByRole("button", { name: /share-r1/ })).toBeNull();
    });

    it("filters by state, source and person, and clears them", async () => {
      const user = userEvent.setup();
      mockFetch(routes());
      renderPage();
      const table = await screen.findByRole("table", { name: "Active scans" });
      await within(table).findByText("share-r1");
      expect(screen.queryByRole("button", { name: "Clear Filters" })).toBeNull();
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

    it("makes initials and a time left from the run's pace", () => {
      expect([initials("Priya Menon"), initials("alex"), initials("neha.kapoor@example.com")]).toEqual(["PM", "AL", "NK"]);
      expect(runTimeLeft(run("x", "running", { assets_total: null }), now)).toBe("Listing files…");
      expect(runTimeLeft(run("x", "running", { assets_done: 0 }), now)).toBe("Estimating…");
      // 4 of 10 files in 10 minutes: about 15 minutes for the other 6
      expect(runTimeLeft(run("x", "running"), now)).toBe("About 15 min");
      // Nearly done: words, not "About Under a minute"
      expect(runTimeLeft(run("x", "running", { assets_done: 9, started_ms: now - 30_000 }), now)).toBe("Less than a minute");
    });
  });
});
