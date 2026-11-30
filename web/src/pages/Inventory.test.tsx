import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type {
  InventoryCoverageClass, InventoryObject, InventoryPage, InventorySystem as System, InventorySystemPage,
} from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { mockFetch } from "../test/mockApi";
import { AsRole } from "../test/asRole";
import { Inventory } from "./Inventory";
import { InventorySystem } from "./InventorySystem";

const NOW = Date.now();
const DAY = 86_400_000;
const coverage = (worst: InventoryCoverageClass, extra = {}) => ({
  worst, counts: { failed: 0, partial: 0, metadata_only: 0, sampled: 0, complete: 1 }, sample: null,
  not_fully_read: ["failed", "partial", "metadata_only"].includes(worst), ...extra });

function system(name: string, extra: Partial<System> = {}): System {
  return { name, source_id: `id-${name}`, kind: "sql", state: "scanned", deleted_ms: null, run_state: null,
           run: { status: "completed", finished_ms: NOW, error_code: null }, risk: "CONFIDENTIAL",
           types: [{ entity: "EMAIL", name: "Email address", category: "pi", unverified: false, from_column_names: false }],
           needs_action: 3, regulations: ["GDPR"], owner: null, coverage: coverage("complete"), objects: 4,
           newest_ms: NOW - DAY, oldest_ms: NOW - 2 * DAY, ...extra };
}

function page(systems: System[], extra: Partial<InventoryPage> = {}): InventoryPage {
  return { counts: { systems: systems.length, high_risk: systems.filter((s) => s.risk === "RESTRICTED").length,
                     not_fully_read: systems.filter((s) => s.coverage?.not_fully_read).length },
           estate: { systems_scanned: systems.length, high_risk: 0, not_fully_read: 0, objects: 0,
                     coverage: { failed: 0, partial: 0, metadata_only: 0, sampled: 0, complete: 0 },
                     none_listed: 0, types: [] },
           systems, groups: null, range: { newest_ms: NOW - DAY, oldest_ms: NOW - 40 * DAY },
           types_present: [{ entity: "EMAIL", name: "Email address" }, { entity: "PHONE", name: "Phone number" }],
           ...extra };
}

const ESTATE = [
  system("HR Postgres", { risk: "RESTRICTED" }),
  system("Finance share", { kind: "fs", risk: "none_found", types: [], needs_action: 0, newest_ms: NOW - 40 * DAY }),
  system("New CRM", { source_id: null, kind: "salesforce", state: "not_scanned_yet", risk: null, types: [],
                      needs_action: 0, coverage: null, objects: 0, newest_ms: null, oldest_ms: null }),
];

function renderAt(path: string, role: "viewer" | "reviewer" | "admin" = "admin") {
  return render(
    <AsRole role={role}><MemoryRouter initialEntries={[path]}><AnnouncerProvider>
      <Routes>
        <Route path="/inventory" element={<Inventory />} />
        <Route path="/inventory/sources/:name" element={<InventorySystem />} />
      </Routes>
    </AnnouncerProvider></MemoryRouter></AsRole>);
}

afterEach(() => vi.unstubAllGlobals());

// web W63 (docs/designs/data-inventory.md)
describe("Inventory", () => {
  it("lists systems with their kind, risk, owner and a link to their findings; none found is never a risk", async () => {
    mockFetch({ "GET /v1/inventory": page(ESTATE) });
    renderAt("/inventory");
    const table = await screen.findByRole("table", { name: "Systems" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getAllByRole("link")[0].textContent)).toEqual(["HR Postgres", "Finance share", "New CRM"]);
    expect(within(rows[0]).getByText("High")).toBeTruthy();
    expect(within(rows[0]).getByText("SQL database")).toBeTruthy();
    expect(within(rows[0]).getByRole("link", { name: /3 findings need action/ }).getAttribute("href"))
      .toBe("/findings?scope=sources&status=needs_action&source=id-HR%20Postgres");
    expect(within(rows[1]).getByText("None found")).toBeTruthy();
    expect(within(table).queryByText("Low")).toBeNull();
    // design DD12: old reads marked (twice in jsdom: the 768-1199 px folded copy is CSS-hidden)
    expect(within(rows[1]).getAllByText("40 days ago").length).toBeGreaterThan(0);
    expect(within(rows[2]).getByText("Not scanned yet")).toBeTruthy();
    const summary = screen.getByRole("region", { name: "Summary" });
    expect(summary.textContent).toContain("High risk1");
  });

  it("keeps filters in the address and names the chosen types joined by or", async () => {
    const fetchMock = mockFetch({ "GET /v1/inventory": page([ESTATE[0]]) });
    renderAt("/inventory?type=EMAIL&type=PHONE");
    await screen.findByRole("table", { name: "Systems" });
    expect(String(fetchMock.mock.calls[0][0])).toBe("/api/v1/inventory?type=EMAIL&type=PHONE");
    expect(screen.getByText(/Filtered by Email address or Phone number/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Remove Phone number from the filter" }));
    await waitFor(() => expect(String(fetchMock.mock.calls.at(-1)![0])).toBe("/api/v1/inventory?type=EMAIL"));
    await userEvent.click(screen.getByRole("button", { name: /High risk/ }));
    await waitFor(() => expect(String(fetchMock.mock.calls.at(-1)![0])).toBe("/api/v1/inventory?type=EMAIL&high_risk=true"));
  });

  it("says nothing is connected without calling the estate clean, with the right next step per role", async () => {
    mockFetch({ "GET /v1/inventory": page([]) });
    const { unmount } = renderAt("/inventory", "admin");
    expect(await screen.findByText("No systems connected yet")).toBeTruthy();
    expect(screen.getByText("Nothing here doesn't mean you hold no personal data.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Add a Source" }).getAttribute("href")).toBe("/sources");
    unmount();
    renderAt("/inventory", "viewer");
    expect(await screen.findByText("Ask an admin to add one.")).toBeTruthy();
  });

  it("offers Clear Filters when filters match nothing, and Retry after an error", async () => {
    let fail = true;
    mockFetch({ "GET /v1/inventory": () => (fail ? new Response(JSON.stringify({ detail: "api_unreachable" }), { status: 503 }) : page([])) });
    renderAt("/inventory?kind=fs");
    const alert = await screen.findByRole("alert");
    fail = false;
    await userEvent.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("No systems match these filters")).toBeTruthy();
  });

  it("lets an admin set an owner inline and waits for the server; others see who to ask", async () => {
    const fetchMock = mockFetch({
      "GET /v1/inventory": page([ESTATE[0]]),
      "PUT /v1/sources/HR%20Postgres/owner": () => ({ source: "HR Postgres", owner: "HR Ops team", set_by: "asha", set_ms: NOW }),
    });
    const { unmount } = renderAt("/inventory");
    await userEvent.click(await screen.findByRole("button", { name: "Set owner of HR Postgres" }));
    const input = screen.getByRole("textbox", { name: "Owner of HR Postgres" });
    await userEvent.type(input, "HR Ops team{Enter}");
    await screen.findByText("HR Ops team");
    const put = fetchMock.mock.calls.find((c) => (c[1] as RequestInit)?.method === "PUT")!;
    expect(JSON.parse(String((put[1] as RequestInit).body))).toEqual({ owner: "HR Ops team" });
    unmount();
    renderAt("/inventory", "reviewer");
    expect(await screen.findByText("No owner · an admin can set this")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /owner of/ })).toBeNull();
  });

  it("shows an owner error inline and Escape cancels the edit", async () => {
    mockFetch({
      "GET /v1/inventory": page([ESTATE[0]]),
      "PUT /v1/sources/HR%20Postgres/owner": () => new Response(JSON.stringify({ detail: "owner_invalid" }), { status: 422 }),
    });
    renderAt("/inventory");
    await userEvent.click(await screen.findByRole("button", { name: "Set owner of HR Postgres" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Owner of HR Postgres" }), "x{Enter}");
    expect((await screen.findByRole("alert")).textContent).toContain("An owner needs 1 to 200 characters.");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("textbox", { name: "Owner of HR Postgres" })).toBeNull();
  });

  it("lists groups first, says when they overlap, and opens one", async () => {
    mockFetch({ "GET /v1/inventory": page(ESTATE.slice(0, 2), { groups: { by: "shape", overlap: true, items: [
      { id: "structured", count: 2, systems: ["HR Postgres", "Finance share"] },
      { id: "unstructured", count: 1, systems: ["Finance share"] }] } }) });
    renderAt("/inventory?group=shape");
    expect(await screen.findByText("A system can count under several, so groups don't add up.")).toBeTruthy();
    const button = screen.getByRole("button", { name: "structured: 2 systems" });
    expect(button.getAttribute("aria-expanded")).toBe("false");
    await userEvent.click(button);
    expect(await screen.findByRole("table", { name: "Systems: Structured" })).toBeTruthy();
  });

  it("names what the export holds and fetches it with the filters", async () => {
    const fetchMock = mockFetch({
      "GET /v1/inventory": page([ESTATE[0]]),
      "GET /v1/inventory/export": () => new Response("x", { status: 200 }),
    });
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:x", revokeObjectURL: () => {} }));
    renderAt("/inventory?type=EMAIL");
    await userEvent.click(await screen.findByText("Export 1 system (filtered)"));
    await userEvent.click(screen.getByRole("button", { name: /XLSX/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some((c) => String(c[0]).includes("/v1/inventory/export"))).toBe(true));
    const url = String(fetchMock.mock.calls.find((c) => String(c[0]).includes("/export"))![0]);
    expect(url).toBe("/api/v1/inventory/export?type=EMAIL&format=xlsx&level=systems");
  });
});

function object(name: string, extra: Partial<InventoryObject> = {}): InventoryObject {
  return { key: name, name, object_type: "table", shape: "structured", risk: "CONFIDENTIAL",
           types: [{ entity: "EMAIL", name: "Email address", category: "pi", unverified: false, from_column_names: false }],
           needs_action: 1, regulations: [], coverage: coverage("complete"), newest_ms: NOW, oldest_ms: NOW,
           messages: null, ...extra };
}

function systemPage(objects: InventoryObject[], extra: Partial<InventorySystemPage> = {}): InventorySystemPage {
  return { system: system("HR Postgres", { owner: { owner: "HR Ops team", set_by: "asha", set_ms: NOW } }),
           objects, total: objects.length, offset: 0, page: 200, groups: null, ...extra };
}

// web W76 (the canvas's S3 Data Inventory): the chosen system's objects beside the list
describe("Data Inventory detail panel", () => {
  it("shows the first scanned system's objects with personal data, and another on Details", async () => {
    const user = userEvent.setup();
    mockFetch({
      "GET /v1/inventory": page(ESTATE.slice(0, 2)),
      "GET /v1/inventory/sources/HR%20Postgres": systemPage([object("hr.people", { types: [
        { entity: "EMAIL", name: "Email address", category: "pi", unverified: false, from_column_names: false }] })]),
      "GET /v1/inventory/sources/Finance%20share": systemPage([]),
    });
    renderAt("/inventory");
    const panel = await screen.findByRole("complementary", { name: "HR Postgres" });
    expect(await within(panel).findByRole("table", { name: "Objects in HR Postgres with personal data" })).toBeTruthy();
    expect(panel.textContent).toContain("hr.people");
    await user.click(screen.getByRole("button", { name: "Show Finance share's objects" }));
    const other = await screen.findByRole("complementary", { name: "Finance share" });
    expect(await within(other).findByText(/No data type found in what was read/)).toBeTruthy();
  });
});

describe("InventorySystem", () => {
  it("shows the system's owner and regulations and its objects, marking types the latest read could not check", async () => {
    mockFetch({ "GET /v1/inventory/sources/HR%20Postgres": systemPage([
      object("hr.people", { risk: "RESTRICTED", types: [
        { entity: "US_SSN", name: "US SSN", category: "pi", unverified: true, from_column_names: false },
        { entity: "EMAIL", name: "Email address", category: "pi", unverified: false, from_column_names: false },
        { entity: "PHONE", name: "Phone number", category: "pi", unverified: false, from_column_names: false },
        { entity: "PERSON", name: "Person", category: "pi", unverified: false, from_column_names: true }] }),
      object("hr.audit", { risk: "column_names_only", types: [], needs_action: 0,
                           coverage: coverage("metadata_only") }),
    ]) });
    renderAt("/inventory/sources/HR%20Postgres");
    const table = await screen.findByRole("table", { name: "Objects in HR Postgres" });
    expect(screen.getByRole("navigation", { name: "Breadcrumb" }).textContent).toContain("Data Inventory");  // web W70
    expect(screen.getByText("HR Ops team")).toBeTruthy();
    expect(screen.getByText(/Candidate regulations: GDPR/)).toBeTruthy();
    const more = within(table).getByRole("button", { name: /All 4 data types/ });
    expect(more.getAttribute("aria-label")).toContain("US SSN (not seen in the latest read)");
    expect(more.getAttribute("aria-label")).toContain("Person (from column names)");
    expect(within(table).getAllByText("Column names only").length).toBeGreaterThan(0);
    expect(document.activeElement?.textContent).toBe("HR Postgres");  // design DD18
  });

  it("says it is preparing a large system, then pages and announces where it is", async () => {
    const objects = Array.from({ length: 200 }, (_, i) => object(`t${i}`));
    const fetchMock = mockFetch({ "GET /v1/inventory/sources/HR%20Postgres": systemPage(objects, { total: 450 }) });
    render(
      <AsRole role="viewer"><MemoryRouter initialEntries={[{ pathname: "/inventory/sources/HR%20Postgres", state: { objects: 450 } }]}>
        <AnnouncerProvider><Routes><Route path="/inventory/sources/:name" element={<InventorySystem />} /></Routes></AnnouncerProvider>
      </MemoryRouter></AsRole>);
    expect(screen.getByText("Preparing 450 objects…")).toBeTruthy();
    expect(await screen.findByText("Showing 1–200 of 450 objects")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Next page" }));
    await waitFor(() => expect(String(fetchMock.mock.calls.at(-1)![0])).toBe("/api/v1/inventory/sources/HR%20Postgres?offset=200"));
  });

  it("explains an unknown system, one not scanned yet, and an empty latest listing", async () => {
    mockFetch({ "GET /v1/inventory/sources/Gone": () => new Response(JSON.stringify({ detail: "source_not_found" }), { status: 404 }) });
    const first = renderAt("/inventory/sources/Gone");
    expect(await screen.findByText("This system isn't in the inventory")).toBeTruthy();
    first.unmount();
    mockFetch({ "GET /v1/inventory/sources/New": systemPage([], { system: system("New", { state: "not_scanned_yet", source_id: null }) }) });
    const second = renderAt("/inventory/sources/New");
    expect(await screen.findByText("This system's objects appear after its first scan.")).toBeTruthy();
    second.unmount();
    mockFetch({ "GET /v1/inventory/sources/Empty": systemPage([], { system: system("Empty") }) });
    renderAt("/inventory/sources/Empty");
    expect(await screen.findByText("The latest scan listed no objects in this system.")).toBeTruthy();
  });

  it("rolls mail up into mailboxes with their message counts", async () => {
    mockFetch({ "GET /v1/inventory/sources/HR%20Postgres": systemPage([
      object("[EMAIL#ab12cd34]", { object_type: "mailbox", shape: "semi_structured", messages: 300,
                                   coverage: coverage("failed", { counts: { failed: 2, partial: 5, metadata_only: 0, sampled: 0, complete: 293 } }) })]) });
    renderAt("/inventory/sources/HR%20Postgres");
    expect(await screen.findByText(/Mailbox · Semi-structured · 300 messages/)).toBeTruthy();
    expect(screen.getAllByText("2 failed, 5 partly read of 300").length).toBeGreaterThan(0);
  });
});

// web W65: a scanned source with nothing listed is never shown as read in full
describe("CoverageCell", () => {
  it("says Nothing listed, without a texture, when a scanned source listed nothing", async () => {
    const { CoverageCell } = await import("./inventoryParts");
    const { container } = render(<CoverageCell coverage={{
      worst: "none_listed", counts: { failed: 0, partial: 0, metadata_only: 0, sampled: 0, complete: 0 },
      sample: null, not_fully_read: true }} />);
    expect(screen.getByText("Nothing listed")).toBeTruthy();
    expect(screen.queryByText("Scanned")).toBeNull();
    expect(container.querySelector(".cov")).toBeNull();
  });
});
