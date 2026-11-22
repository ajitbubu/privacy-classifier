import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it } from "vitest";
import { vi } from "vitest";

import "../ds";
import type { Scan } from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { HEALTH_OK, mockFetch } from "../test/mockApi";
import { AsRole } from "../test/asRole";
import { finishedByWeek, RunningScans, scheduleText } from "./RunningScans";
import { CATALOG } from "../test/catalog";

const now = Date.now();
function scan(id: string, state: Scan["state"], extra: Partial<Scan> = {}): Scan {
  return { id, name: `Scan ${id}`, state, control: null, created_by: "alex", created_ms: now - 60_000,
           started_ms: now - 50_000, finished_ms: null, expires_ms: now + 1e9, files_total: 4,
           files_state: "present", error_code: null, config: {},
           progress: { files_finished: 1, findings: 12 }, ...extra };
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

  it("shows the empty state when nothing is active", async () => {
    mockFetch({ "GET /v1/upload-scans": { scans: [scan("c", "completed")] }, "GET /v1/health": HEALTH_OK });
    renderPage();
    expect(await screen.findByText("No active scans")).toBeTruthy();
    await act(async () => {
      await userEvent.setup().click(screen.getByRole("button", { name: "View Completed Scans" }));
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

  // Canvas "AI Data Discovery", 03 Scans
  describe("canvas 03 Scans", () => {
    const routes = (extra: Record<string, unknown> = {}) => ({
      "GET /v1/upload-scans": { scans: [
        scan("a", "running", { name: "Payroll", config: { pack: CATALOG.packs[0].id } }),
        scan("b", "paused", { name: "Claims" }), scan("c", "failed"),
        scan("d", "completed", { finished_ms: now - 1000 })] },
      "GET /v1/health": HEALTH_OK, "GET /v1/catalog": CATALOG,
      "GET /v1/sources": { sources: [{ id: "s1", name: "branch-share", kind: "fs", created_ms: 1,
        status: "failing", latest_run: { status: "failed", error_code: "source_unreachable",
                                         started_ms: now - 3_600_000, finished_ms: now, kind: null },
        schedule: { interval_minutes: 1440, hint: null, watch: false, full_rescan_every: 7 },
        next_run_ms: now + 82_800_000, assets_scanned: 2, values: 6, top_category: "pi",
        risk: "high", packs: ["GDPR"] }] },
      ...extra,
    });

    it("shows totals over every scan", async () => {
      mockFetch(routes());
      renderPage();
      const totals = await screen.findByRole("region", { name: "Scan totals" });
      await within(totals).findByText("see the Failed tab");
      expect(totals.textContent).toMatch(/Running Now\s*1/);
      expect(totals.textContent).toMatch(/Paused or Queued\s*1/);
      expect(totals.textContent).toMatch(/Finished This Month\s*1/);
    });

    it("searches by name and shows each scan's pack", async () => {
      mockFetch(routes());
      renderPage();
      const table = await screen.findByRole("table", { name: "Active scans" });
      expect(await within(table).findByText(CATALOG.packs[0].label)).toBeTruthy();
      await userEvent.setup().type(screen.getByRole("searchbox", { name: "Search scans" }), "pay");
      expect(within(table).getAllByRole("row")).toHaveLength(2);  // header + Payroll
      expect(within(table).queryByText("Claims")).toBeNull();
    });

    it("lists scheduled sources with their schedule and a failed last run", async () => {
      mockFetch(routes());
      renderPage();
      const card = await screen.findByRole("region", { name: "Scheduled Scans" });
      expect(await within(card).findByText("branch-share")).toBeTruthy();
      expect(card.textContent).toContain("Every day");
      expect(within(card).getByText(/Last run failed/)).toBeTruthy();
      expect(within(card).getByText("GDPR")).toBeTruthy();
    });

    it("words a schedule", () => {
      expect(scheduleText({ interval_minutes: null, hint: null, watch: false })).toBe("Run by hand or by your own scheduler");
      expect(scheduleText({ interval_minutes: 60, hint: null, watch: true })).toBe("Every hour, and as files change");
      expect(scheduleText({ interval_minutes: 2880, hint: null, watch: false })).toBe("Every 2 days");
      expect(scheduleText({ interval_minutes: 45, hint: "Nightly at 1:00", watch: false })).toBe("Nightly at 1:00");
    });
  });

  // web W39: completed scans per week for the Finished tile and the weekly chart
  it("counts finished scans by week, this week last", () => {
    const week = 7 * 86_400_000;
    const scans = [scan("a", "completed", { finished_ms: now - 1000 }),
                   scan("b", "completed", { finished_ms: now - week - 1000 }),
                   scan("c", "completed", { finished_ms: now - 3 * week - 1000 }),
                   scan("d", "completed", { finished_ms: now - 9 * week }),  // too old
                   scan("e", "failed", { finished_ms: now - 1000 })];  // only completed scans
    expect(finishedByWeek(scans, now)).toEqual([0, 0, 0, 0, 1, 0, 1, 1]);
  });

  it("counts a finish ahead of the clock in this week, and stops at exactly 8 weeks back", () => {
    const week = 7 * 86_400_000;
    const scans = [scan("a", "completed", { finished_ms: now + 60_000 }),  // server clock ahead
                   scan("b", "completed", { finished_ms: now - 8 * week + 1 }),  // oldest bar
                   scan("c", "completed", { finished_ms: now - 8 * week }),  // one past it
                   scan("d", "completed", { finished_ms: null })];
    expect(finishedByWeek(scans, now)).toEqual([1, 0, 0, 0, 0, 0, 0, 1]);
  });

  it("draws no weekly chart when the scan list fails to load", async () => {
    mockFetch({ "GET /v1/upload-scans": () => new Response(JSON.stringify({ detail: "unexpected_error" }), { status: 500 }),
                "GET /v1/health": HEALTH_OK, "GET /v1/sources": { sources: [] } });
    renderPage();
    await screen.findAllByRole("alert");
    expect(screen.getByRole("heading", { name: "Scans Finished by Week" })).toBeTruthy();
    expect(screen.queryByRole("img", { name: /Scans finished by week/ })).toBeNull();
  });

  it("shows scans finished by week beside the scheduled scans", async () => {
    mockFetch({ "GET /v1/upload-scans": { scans: [scan("a", "completed", { finished_ms: now - 1000 })] },
                "GET /v1/health": HEALTH_OK, "GET /v1/sources": { sources: [] } });
    renderPage();
    expect(await screen.findByRole("img", { name: "Scans finished by week, oldest first: 0, 0, 0, 0, 0, 0, 0, 1" }))
      .toBeTruthy();
    expect(screen.getByRole("heading", { name: "Scheduled Scans" })).toBeTruthy();
  });
});
