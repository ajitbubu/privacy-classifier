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
import { RunningScans } from "./RunningScans";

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
});
