/** web W87: Choose Data's source mode: pick a connected source, see what a scan reads, Scan Now. */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { SourceView } from "../api/types";
import { AnnouncerProvider } from "./Announcer";
import { AsRole } from "../test/asRole";
import { mockFetch } from "../test/mockApi";
import { SourceMode } from "./SourceMode";

afterEach(() => vi.unstubAllGlobals());

function source(name: string, extra: Partial<SourceView> = {}): SourceView {
  return { id: name, name, kind: "sql", created_ms: 1, status: "ok",
           latest_run: { status: "completed", error_code: null, started_ms: 1, finished_ms: 2, kind: null },
           schedule: { interval_minutes: 1440, hint: null, watch: false, full_rescan_every: 7, at: null },
           next_run_ms: null, assets_scanned: 4, values: 9, top_category: "pi", risk: "high", packs: [],
           folder_source: false, scan_requested: false, saved_source: true, job_file: false,
           scheduler_running: false, schedule_on: true, ...extra };
}

const show = (role: "admin" | "reviewer" = "admin") => render(
  <AsRole role={role}><MemoryRouter initialEntries={["/scans/new"]}><AnnouncerProvider><Routes>
    <Route path="/scans/new" element={<SourceMode />} />
    <Route path="/scans" element={<h1>Running Scans</h1>} />
  </Routes></AnnouncerProvider></MemoryRouter></AsRole>);

describe("Choose Data, a connected source (web W87)", () => {
  it("scans a picked source now with its own settings, and follows it on Running Scans", async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch({
      "GET /v1/sources": { sources: [source("customers-db"), source("share", { kind: "fs", folder_source: true, saved_source: false })] },
      "GET /v1/inventory/sources/customers-db": { system: {}, objects: [{ key: "t1", name: "public.c******s", object_type: "table" }],
                                                  total: 1, offset: 0, page: 1, groups: null },
      "POST /v1/saved-sources/customers-db/scan": { requested: true } });
    show();
    expect((screen.getByRole("button", { name: /Scan Now/ }) as HTMLButtonElement).disabled).toBe(true);  // none picked
    await user.click(await screen.findByRole("button", { name: /^customers-db/ }));
    const scope = screen.getByRole("heading", { name: "What a Scan of customers-db Reads" }).closest("section")!;
    expect(await within(scope).findByText("public.c******s")).toBeTruthy();
    expect(scope.textContent).toContain("can't be narrowed for one scan");
    expect(scope.textContent).toContain("every 7th scan reads them all again");
    expect(screen.getByText(/We only read\. Nothing in/)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: /Scan Now/ }));
    expect(await screen.findByRole("heading", { name: "Running Scans" })).toBeTruthy();
    expect(fetchMock.mock.calls.some(([u, i]) => String(u).endsWith("/v1/saved-sources/customers-db/scan")
      && (i as RequestInit).method === "POST")).toBe(true);
  });

  it("says what is wrong with a failing source and holds the scan", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/sources": { sources: [source("crm", { kind: "salesforce", status: "failing",
      latest_run: { status: "failed", error_code: "source_unreachable", started_ms: 1, finished_ms: 2, kind: null } })] },
      "GET /v1/inventory/sources/crm": { system: {}, objects: [], total: 0, offset: 0, page: 1, groups: null } });
    show();
    await user.click(await screen.findByRole("button", { name: /^crm/ }));
    expect(screen.getByRole("alert")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Reconnect" }).getAttribute("href")).toBe("/sources");
    expect((screen.getByRole("button", { name: /Scan Now/ }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("leaves Scan Now to an administrator", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/sources": { sources: [source("customers-db")] },
                "GET /v1/inventory/sources/customers-db": { system: {}, objects: [], total: 0, offset: 0, page: 1, groups: null } });
    show("reviewer");
    await user.click(await screen.findByRole("button", { name: /^customers-db/ }));
    expect(screen.getByText(/Only an administrator can start a source scan\./)).toBeTruthy();
    expect((screen.getByRole("button", { name: /Scan Now/ }) as HTMLButtonElement).disabled).toBe(true);
  });
});
