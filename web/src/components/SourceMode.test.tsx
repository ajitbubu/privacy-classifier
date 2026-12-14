/** web W87, web W113: Choose Data's source mode, as the canvas's 01c: pick a connected source,
 *  choose what this scan reads in it, Continue to Configure. */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { ScanObjects, SourceView } from "../api/types";
import { AnnouncerProvider } from "./Announcer";
import { AsRole } from "../test/asRole";
import { mockFetch } from "../test/mockApi";
import { healthOf, SourceMode } from "./SourceMode";

afterEach(() => vi.unstubAllGlobals());

function source(name: string, extra: Partial<SourceView> = {}): SourceView {
  return { id: name, name, kind: "sql", created_ms: 1, status: "ok",
           latest_run: { status: "completed", error_code: null, started_ms: 1, finished_ms: 2, kind: null },
           latest_test: null,
           last_completed_ms: 2,
           schedule: { interval_minutes: 1440, hint: null, watch: false, full_rescan_every: 7, at: null },
           next_run_ms: null, assets_scanned: 4, values: 9, top_category: "pi", risk: "high", packs: [],
           folder_source: false, scan_requested: false, saved_source: true, job_file: false,
           scheduler_running: false, schedule_on: true, ...extra };
}
const failed = (code: string): Partial<SourceView> => ({ status: "failing",
  latest_run: { status: "failed", error_code: code, started_ms: 1, finished_ms: 2, kind: null } });
const OBJECTS = (names: string[], rows: number | null = null): ScanObjects => ({
  objects: names.map((name) => ({ name, object_type: "table", rows })), total: names.length,
  choosable: true, reason: null });

/** Where Continue to Configure went, and what it carried. */
function Next() {
  const { state } = useLocation();
  return <pre data-testid="next">{JSON.stringify(state)}</pre>;
}

const show = (role: "admin" | "reviewer" = "admin") => render(
  <AsRole role={role}><MemoryRouter initialEntries={["/scans/new"]}><AnnouncerProvider><Routes>
    <Route path="/scans/new" element={<SourceMode />} />
    <Route path="/scans/new/source" element={<Next />} />
    <Route path="/scans" element={<h1>Running Scans</h1>} />
  </Routes></AnnouncerProvider></MemoryRouter></AsRole>);

const next = () => screen.getByRole("button", { name: "Continue to Configure" }) as HTMLButtonElement;

describe("Choose Data, a connected source (web W113)", () => {
  it("lists sources by family with their state in words", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/sources": { sources: [
      source("customers-db"), source("crm", { kind: "salesforce", ...failed("salesforce_auth_failed") }),
      source("branch", { kind: "fs", folder_source: true, saved_source: false, ...failed("source_unreachable") }),
      source("mail", { kind: "m365mail", status: "never_run", latest_run: null })] },
      "GET /v1/saved-sources": { saved_sources: [] } });
    show();
    const list = await screen.findByRole("list", { name: "Connected sources" });
    expect(within(list).getAllByRole("button").map((b) => b.textContent)).toEqual([
      expect.stringMatching(/^customers-db.* · 4 tablesConnected$/),
      expect.stringMatching(/^crm.* · 4 objectsSign-in failed$/),
      expect.stringMatching(/^branch.* · 4 filesCan't reach$/),
      expect.stringMatching(/^mail.*Not scanned yet$/)]);
    const tabs = screen.getByRole("group", { name: "Kind of source" });
    expect(within(tabs).getAllByRole("button").map((b) => b.textContent))
      .toEqual(["All", "Databases", "Business Apps", "File Storage", "Email and Chat"]);
    await user.click(within(tabs).getByRole("button", { name: "File Storage" }));
    expect(within(list).getAllByRole("button")).toHaveLength(1);
    expect(screen.getByText(/4 sources are connected/)).toBeTruthy();
  });

  it("says a sign-in problem plainly", () => {
    expect(healthOf(source("a", failed("oauth_grant_unusable"))).label).toBe("Sign-in expired");
    expect(healthOf(source("a", failed("hubspot_forbidden"))).label).toBe("No access");
    expect(healthOf(source("a", failed("sql_connect_failed"))).label).toBe("Can't reach");
    expect(healthOf(source("a", failed("something_else"))).label).toBe("Needs attention");
  });

  it("chooses objects for this scan and carries them to Configure", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/sources": { sources: [source("customers-db")] },
                "GET /v1/saved-sources": { saved_sources: [] },
                "GET /v1/inventory/sources/customers-db/objects": OBJECTS(["public.c******s", "public.o****s", "public.l**s"], 1200) });
    show();
    await user.click(await screen.findByRole("button", { name: /^customers-db/ }));
    const scope = (await screen.findByRole("heading", { name: "Choose What to Scan in customers-db" })).closest("section")!;
    const boxes = await within(scope).findAllByRole("checkbox");
    expect(boxes.map((b) => b.getAttribute("aria-checked") ?? String((b as HTMLInputElement).checked))).toEqual(["true", "true", "true"]);
    expect(scope.textContent).toContain("1,200 records");
    expect(within(scope).getByRole("status").textContent).toContain("3 tables of 3 chosen");
    expect(within(scope).queryByRole("switch")).toBeNull();  // a database: sampled again every scan
    await user.click(within(scope).getByRole("button", { name: "Clear" }));
    expect(next().disabled).toBe(true);
    expect(screen.getByText("Choose at least one object to continue.")).toBeTruthy();
    await user.click(within(scope).getByRole("checkbox", { name: "public.o****s" }));
    expect(within(scope).getByRole("status").textContent).toContain("1 table of 3 chosen");
    await user.click(next());
    expect(JSON.parse(screen.getByTestId("next").textContent!)).toEqual({
      source: "customers-db", kind: "sql", folder: false, objects: ["public.o****s"], listed: 3,
      fullRead: false, files: null });
  });

  it("chooses the one object a Rescan asked for and reads it again (web W134)", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/sources": { sources: [source("share", { kind: "fs", folder_source: true, saved_source: false })] },
                "GET /v1/saved-sources": { saved_sources: [] },
                "GET /v1/inventory/sources/share/objects": OBJECTS(["a.txt", "b.txt", "c.txt"]) });
    render(<AsRole role="admin"><MemoryRouter initialEntries={["/scans/new"]}><AnnouncerProvider><Routes>
      <Route path="/scans/new" element={<SourceMode initial="share" initialObject="b.txt" />} />
      <Route path="/scans/new/source" element={<Next />} />
    </Routes></AnnouncerProvider></MemoryRouter></AsRole>);
    const scope = (await screen.findByRole("heading", { name: "Choose What to Scan in share" })).closest("section")!;
    expect(await within(scope).findByText(/1 file of 3 chosen/)).toBeTruthy();
    expect(within(scope).getAllByRole("checkbox").map((b) => b.getAttribute("aria-checked") ?? String((b as HTMLInputElement).checked)))
      .toEqual(["false", "true", "false"]);
    expect(within(scope).getByRole("switch", { name: "Only what changed since the last scan" }).getAttribute("aria-checked")).toBe("false");
    await user.click(next());
    expect(JSON.parse(screen.getByTestId("next").textContent!)).toMatchObject({ objects: ["b.txt"], fullRead: true });
  });

  it("says when the object a Rescan asked for can't be chosen alone (web W134)", async () => {
    mockFetch({ "GET /v1/sources": { sources: [source("share", { kind: "fs", folder_source: true, saved_source: false })] },
                "GET /v1/saved-sources": { saved_sources: [] },
                "GET /v1/inventory/sources/share/objects": OBJECTS(["a.txt"]) });
    render(<AsRole role="admin"><MemoryRouter initialEntries={["/scans/new"]}><AnnouncerProvider><Routes>
      <Route path="/scans/new" element={<SourceMode initial="share" initialObject="gone.txt" />} />
    </Routes></AnnouncerProvider></MemoryRouter></AsRole>);
    expect(await screen.findByText(/gone\.txt can't be chosen on its own here/)).toBeTruthy();
  });

  it("offers only what changed and attached files where they apply", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/sources": { sources: [source("crm", { kind: "salesforce" }), source("share", { kind: "fs", folder_source: true, saved_source: false })] },
                "GET /v1/saved-sources": { saved_sources: [{ name: "crm", kind: "salesforce", settings: { files: true } }] },
                "GET /v1/inventory/sources/crm/objects": OBJECTS(["Contact", "Lead"]),
                "GET /v1/inventory/sources/share/objects": OBJECTS(["a.txt"]) });
    show();
    await user.click(await screen.findByRole("button", { name: /^crm/ }));
    const files = await screen.findByRole("switch", { name: "Include attached files" });
    expect(files.getAttribute("aria-checked")).toBe("true");  // the source's own setting
    expect(screen.queryByRole("switch", { name: /Only what changed/ })).toBeNull();
    await user.click(files);
    await user.click(next());
    expect(JSON.parse(screen.getByTestId("next").textContent!)).toMatchObject({ objects: null, files: false, fullRead: false });
  });

  it("reads everything again when only what changed is off", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/sources": { sources: [source("share", { kind: "fs", folder_source: true, saved_source: false })] },
                "GET /v1/saved-sources": { saved_sources: [] },
                "GET /v1/inventory/sources/share/objects": OBJECTS(["a.txt"]) });
    show();
    await user.click(await screen.findByRole("button", { name: /^share/ }));
    await user.click(await screen.findByRole("switch", { name: "Only what changed since the last scan" }));
    await user.click(next());
    expect(JSON.parse(screen.getByTestId("next").textContent!)).toMatchObject({ folder: true, fullRead: true, objects: null });
  });

  it("holds a failing source with a red banner and keeps the choices", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/sources": { sources: [source("crm", { kind: "salesforce", ...failed("oauth_grant_unusable") }), source("db")] },
                "GET /v1/saved-sources": { saved_sources: [] },
                "GET /v1/inventory/sources/crm/objects": OBJECTS(["Contact", "Lead"]),
                "GET /v1/inventory/sources/db/objects": OBJECTS(["t"]) });
    show();
    await user.click(await screen.findByRole("button", { name: /^crm/ }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toMatch(/needs you to sign in again.*Your choices here are kept\./);
    expect(within(alert).getByRole("link", { name: /^Reconnect/ }).getAttribute("href")).toBe("/sources");
    await user.click(await screen.findByRole("checkbox", { name: "Lead" }));
    expect(screen.getByRole("status").textContent).toContain("can't start until crm is fixed");
    expect(next().disabled).toBe(true);
    expect(screen.getByText("Fix the connection problem above to continue.")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: /^db/ }));
    await user.click(screen.getByRole("button", { name: /^crm/ }));
    expect((await screen.findByRole("checkbox", { name: "Lead" })).getAttribute("aria-checked")).toBe("false");
  });

  it("says why there is nothing to choose", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/sources": { sources: [source("mail", { kind: "m365mail" }), source("new", { status: "never_run" })] },
                "GET /v1/saved-sources": { saved_sources: [] },
                "GET /v1/inventory/sources/mail/objects": { objects: [], total: 9, choosable: false, reason: "mail" },
                "GET /v1/inventory/sources/new/objects": { objects: [], total: 0, choosable: false, reason: null } });
    show();
    await user.click(await screen.findByRole("button", { name: /^mail/ }));
    expect(await screen.findByText(/Every mailbox its settings list is read/)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: /^new/ }));
    expect(await screen.findByText(/the first scan reads everything/)).toBeTruthy();
    expect(next().disabled).toBe(false);
  });

  it("scans a job file's source as its file says", async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch({ "GET /v1/sources": { sources: [source("nightly", { job_file: true, saved_source: false, scheduler_running: true })] },
                                  "GET /v1/saved-sources": { saved_sources: [] },
                                  "POST /v1/sources/nightly/scan": { requested: true } });
    show();
    await user.click(await screen.findByRole("button", { name: /^nightly/ }));
    expect(screen.getByText(/defined in a job file/)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: /Scan Now/ }));
    expect(await screen.findByRole("heading", { name: "Running Scans" })).toBeTruthy();
    expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/v1/sources/nightly/scan"))).toBe(true);
  });

  it("leaves starting a source scan to an administrator", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/sources": { sources: [source("customers-db")] },
                "GET /v1/inventory/sources/customers-db/objects": OBJECTS(["t"]) });
    show("reviewer");
    await user.click(await screen.findByRole("button", { name: /^customers-db/ }));
    expect(screen.getByText("Only an administrator can start a source scan.")).toBeTruthy();
    expect(next().disabled).toBe(true);
  });
});
