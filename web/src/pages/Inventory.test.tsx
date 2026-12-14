import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type {
  ElementRow, InventoryAnyObject, InventoryCoverageClass, InventoryObject, InventoryPage, InventorySystem as System,
  InventorySystemPage, InventoryUploadsPage, ObjectElements, OverviewCategory, SourceView,
} from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { mockFetch } from "../test/mockApi";
import { AsRole } from "../test/asRole";
import { Inventory } from "./Inventory";
import { InventorySystem } from "./InventorySystem";
import { InventoryUploads } from "./InventoryUploads";
import { fileKind, pageNumbers } from "./inventoryParts";
import { shortCount } from "./InventoryElements";
import { formatBytes } from "../format";

const NOW = Date.now();
const DAY = 86_400_000;
const coverage = (worst: InventoryCoverageClass, extra = {}) => ({
  worst, counts: { failed: 0, partial: 0, metadata_only: 0, sampled: 0, complete: 1 }, sample: null,
  not_fully_read: ["failed", "partial", "metadata_only"].includes(worst), ...extra });

function system(name: string, extra: Partial<System> = {}): System {
  return { name, source_id: `id-${name}`, kind: "sql", state: "scanned", deleted_ms: null, run_state: null,
           run: { status: "completed", finished_ms: NOW, error_code: null }, risk: "CONFIDENTIAL",
           types: [{ entity: "EMAIL", name: "Email address", category: "pi", count: 3, unverified: false, from_column_names: false }],
           needs_action: 3, regulations: ["GDPR"], owner: null, coverage: coverage("complete"), objects: 4,
           newest_ms: NOW - DAY, oldest_ms: NOW - 2 * DAY, family: "relational", shape: "structured",
           size_bytes: null, sized: 0, application: null, hosting: null, hosting_derived: false, residency: null,
           elements: null, ...extra };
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
  system("Finance share", { kind: "fs", risk: "none_found", types: [], needs_action: 0, newest_ms: NOW - 40 * DAY,
                            family: "file_storage", shape: "unstructured", size_bytes: 1_536, sized: 3,
                            coverage: coverage("failed", { counts: { failed: 1, partial: 0, metadata_only: 0, sampled: 0, complete: 3 } }) }),
  system("New CRM", { source_id: null, kind: "salesforce", state: "not_scanned_yet", risk: null, types: [],
                      needs_action: 0, coverage: null, objects: 0, newest_ms: null, oldest_ms: null,
                      family: "enterprise_apps", shape: null }),
];

function renderAt(path: string, role: "viewer" | "reviewer" | "admin" = "admin") {
  return render(
    <AsRole role={role}><MemoryRouter initialEntries={[path]}><AnnouncerProvider>
      <Routes>
        <Route path="/inventory" element={<Inventory />} />
        <Route path="/inventory/sources/:name" element={<InventorySystem />} />
        <Route path="/inventory/uploads" element={<InventoryUploads />} />
      </Routes>
    </AnnouncerProvider></MemoryRouter></AsRole>);
}

afterEach(() => vi.unstubAllGlobals());

const calls = (fetchMock: ReturnType<typeof mockFetch>, path: string) =>
  fetchMock.mock.calls.map((c) => String(c[0])).filter((u) => u.split("?")[0] === `/api${path}`);

const UPLOADS: InventoryUploadsPage = {
  summary: { files: 12, scans: 2, size_bytes: 2_048, findings: 7, shape: "unstructured",
             coverage: { scanned: 11, partial: 0, not_scanned: 1, failed: 0 },
             by_category: { pi: 5, pfi: 2 }, found: { yes: 3, no: 8 } },
  found_counts: { yes: 1, no: 0 }, searched: 2,
  files: [{ file_id: "f1", scan_id: "s1", scan_name: "Q3 records", name: "claims.pdf", shape: "unstructured",
            size_bytes: 1_024, coverage: "scanned", findings: 4, scanned_ms: NOW - DAY,
            types: [{ entity: "EMAIL", name: "Email address", category: "pi", count: 3 },
                    { entity: "IBAN", name: "IBAN", category: "pfi", count: 1 }] },
          { file_id: "f2", scan_id: "s1", scan_name: "Q3 records", name: "notes.txt", shape: "unstructured",
            size_bytes: 1_024, coverage: "not_scanned", findings: null, scanned_ms: null, types: [] }],
  total: 2, offset: 0, page: 10,
};

function anyObject(name: string, extra: Partial<InventoryAnyObject> = {}): InventoryAnyObject {
  return { system: "HR Postgres", source_id: "id-HR Postgres", kind: "sql", key: name, name, object_type: "table",
           shape: "structured", size_bytes: null, records: 1_200, coverage: coverage("complete"), newest_ms: NOW,
           messages: null, last_run: "c53e5d0a-run", risk: "none_found", types: [], needs_action: 0,
           sap_read: null, ...extra };
}

// web W121: an object's elements as the API answers
function element(path: string, entity: string, name: string, category: OverviewCategory, values: number,
                 extra: Partial<ElementRow> = {}): ElementRow {
  return { path, entity, name, category, values, unverified: false, confirmed: null, tag: null, review: null,
           new_since_rejected: false, ...extra };
}
function elements(rows: ElementRow[], extra: Partial<ObjectElements> = {}): ObjectElements {
  const standing = rows.filter((r) => r.values > 0);
  const confirmed = standing.filter((r) => r.confirmed);
  return { object: { key: "hr.people", name: "hr.people", object_type: "table", shape: "structured" },
           source: { name: "HR Postgres", kind: "sql", policy_source_type: "sql" },
           figures: { detected: standing.reduce((n, r) => n + r.values, 0), identified: standing.length,
                      confirmed: confirmed.length, confirmed_by_check: confirmed.filter((r) => r.confirmed === "check").length,
                      confirmed_by_reviewer: confirmed.filter((r) => r.confirmed === "reviewer").length,
                      rejected: rows.filter((r) => r.review?.decision === "rejected").length, tagged: null },
           policy: { status: "not_set" }, elements: rows, ...extra };
}

// web W63 (docs/designs/data-inventory.md), laid out as the Data Ecosystem design (web W114)
describe("Inventory", () => {
  it("lists sources with the design's measured columns and a link to their findings", async () => {
    mockFetch({ "GET /v1/inventory": page(ESTATE) });
    renderAt("/inventory");
    expect(screen.getByRole("heading", { level: 1, name: "Data Ecosystem" })).toBeTruthy();
    const table = await screen.findByRole("table", { name: "Data sources" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Data Source", "Status", "Data Objects", "Data Elements", "Confidential", "Discovery Coverage", "Size", "Actions"]);
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getAllByRole("link")[0].textContent)).toEqual(["HR Postgres", "Finance share", "New CRM"]);
    expect(rows[0].textContent).toContain("Relational Database · Structured");
    expect(rows[0].textContent).toContain("Needs attentionNo owner");  // web W115
    // web W130: under the design's 80% coverage target is a reason too
    expect(rows[1].textContent).toContain("1 file failed to read · Coverage 75%, below the 80% target · No owner");
    expect(within(rows[0]).getByText("SQL database")).toBeTruthy();
    expect(within(rows[0]).getByRole("link", { name: /3 findings need action/ }).getAttribute("href"))
      .toBe("/findings?scope=sources&status=needs_action&source=id-HR%20Postgres");
    expect(rows[0].textContent).toContain("100%1 of 1 table");
    expect(rows[1].textContent).toContain("File Storage & Content");
    expect(rows[1].textContent).toContain("Unstructured");
    expect(rows[1].textContent).toContain("75%3 of 4 files");  // a failed read is not discovered
    expect(rows[1].textContent).toContain("1.5 KB");
    expect(rows[1].textContent).toContain("3 of 4 sized");  // a size recorded for some objects only
    expect(rows[0].textContent).toContain("—");  // a table's size is never guessed
    expect(within(rows[2]).getByText("Not scanned yet")).toBeTruthy();
    expect(within(table).queryByText("Low")).toBeNull();
    const figures = screen.getByRole("region", { name: "Key numbers" });  // web W115: the sources shown
    // web W130 (08): the four key numbers
    expect(within(figures).getByRole("region", { name: "Confidential Findings" }).textContent).toContain("3");
    expect(within(figures).getByRole("region", { name: "Discovery Coverage" }).textContent).toContain("80%1 of 2 at 100%");
    expect(within(figures).getByRole("region", { name: "Need Attention" }).textContent).toContain("2of 2 sources");
    const tabs = screen.getByRole("tablist", { name: "Data Ecosystem" });
    expect(within(tabs).getAllByRole("tab").map((t) => t.textContent)).toEqual(["Data Sources 3", "Data Objects —", "Applications —"]);
  });

  it("keeps filters in the address behind Filters and names the chosen types joined by or", async () => {
    const fetchMock = mockFetch({ "GET /v1/inventory": page([ESTATE[0]]) });
    renderAt("/inventory?type=EMAIL&type=PHONE");
    await screen.findByRole("table", { name: "Data sources" });
    expect(calls(fetchMock, "/v1/inventory")[0]).toBe("/api/v1/inventory?type=EMAIL&type=PHONE");
    expect(screen.getByRole("button", { name: "More Filters (2)" }).getAttribute("aria-expanded")).toBe("true");
    await userEvent.click(screen.getByRole("button", { name: "Remove Phone number from the filter" }));
    await waitFor(() => expect(calls(fetchMock, "/v1/inventory").at(-1)).toBe("/api/v1/inventory?type=EMAIL"));
    await userEvent.click(screen.getByRole("button", { name: /High risk/ }));
    await waitFor(() => expect(calls(fetchMock, "/v1/inventory").at(-1)).toBe("/api/v1/inventory?type=EMAIL&high_risk=true"));
  });

  it("opens Filters on demand and searches by name", async () => {
    const fetchMock = mockFetch({ "GET /v1/inventory": page([ESTATE[0]]) });
    renderAt("/inventory");
    await screen.findByRole("table", { name: "Data sources" });
    expect(screen.queryByRole("group", { name: "More filters" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "More Filters" }));
    expect(screen.getByRole("group", { name: "More filters" })).toBeTruthy();
    await userEvent.type(screen.getByRole("searchbox", { name: "Search data sources" }), "hr{Enter}");
    await waitFor(() => expect(calls(fetchMock, "/v1/inventory").at(-1)).toBe("/api/v1/inventory?q=hr"));
  });

  it("says nothing is connected without calling the estate clean, with the right next step per role", async () => {
    mockFetch({ "GET /v1/inventory": page([]) });
    const { unmount } = renderAt("/inventory", "admin");
    expect(await screen.findByText("No sources connected yet")).toBeTruthy();
    expect(screen.getByText("Connect a source to see where personal data lives. An empty list doesn't mean you hold none.")).toBeTruthy();
    expect(screen.getAllByRole("link", { name: "Add Data Source" }).map((l) => l.getAttribute("href"))).toEqual(["/sources", "/sources"]);
    unmount();
    renderAt("/inventory", "viewer");
    expect(await screen.findByText("Ask an admin to add one.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Add Data Source" })).toBeNull();
  });

  it("offers Clear Filters when filters match nothing, and Retry after an error", async () => {
    let fail = true;
    mockFetch({ "GET /v1/inventory": () => (fail ? new Response(JSON.stringify({ detail: "api_unreachable" }), { status: 503 }) : page([])) });
    renderAt("/inventory?kind=fs");
    const alert = await screen.findByRole("alert");
    fail = false;
    await userEvent.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("No sources match these filters")).toBeTruthy();
  });

  it("lets an admin set an owner inline and waits for the server; others see who to ask", async () => {
    const fetchMock = mockFetch({
      "GET /v1/inventory": page([ESTATE[0]]),
      "PUT /v1/sources/HR%20Postgres/owner": () => ({ source: "HR Postgres", owner: "HR Ops team", set_by: "asha", set_ms: NOW }),
    });
    const { unmount } = renderAt("/inventory?view=ownership");
    await userEvent.click(await screen.findByRole("button", { name: "Set owner of HR Postgres" }));
    const input = screen.getByRole("textbox", { name: "Owner of HR Postgres" });
    await userEvent.type(input, "HR Ops team{Enter}");
    await screen.findByText("HR Ops team");
    const put = fetchMock.mock.calls.find((c) => (c[1] as RequestInit)?.method === "PUT")!;
    expect(JSON.parse(String((put[1] as RequestInit).body))).toEqual({ owner: "HR Ops team" });
    unmount();
    renderAt("/inventory?view=ownership", "reviewer");
    expect(await screen.findByText("No owner · an admin can set this")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /owner of/ })).toBeNull();
  });

  it("shows an owner error inline and Escape cancels the edit", async () => {
    mockFetch({
      "GET /v1/inventory": page([ESTATE[0]]),
      "PUT /v1/sources/HR%20Postgres/owner": () => new Response(JSON.stringify({ detail: "owner_invalid" }), { status: 422 }),
    });
    renderAt("/inventory?view=ownership");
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
    expect(await screen.findByText("A source can count under several, so groups don't add up.")).toBeTruthy();
    const button = screen.getByRole("button", { name: "structured: 2 sources" });
    expect(button.getAttribute("aria-expanded")).toBe("false");
    await userEvent.click(button);
    expect(await screen.findByRole("table", { name: "Sources: Structured" })).toBeTruthy();
  });

  it("names what the export holds and fetches it with the filters", async () => {
    const fetchMock = mockFetch({
      "GET /v1/inventory": page([ESTATE[0]]),
      "GET /v1/inventory/export": () => new Response("x", { status: 200 }),
    });
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:x", revokeObjectURL: () => {} }));
    renderAt("/inventory?type=EMAIL&offset=10&limit=25");
    await userEvent.click(await screen.findByText("Export 1 source (filtered)"));
    await userEvent.click(screen.getByRole("button", { name: /XLSX/ }));
    await waitFor(() => expect(calls(fetchMock, "/v1/inventory/export")).toHaveLength(1));
    expect(calls(fetchMock, "/v1/inventory/export")[0]).toBe("/api/v1/inventory/export?type=EMAIL&format=xlsx&level=systems");
  });

  // web W114, web K15: the uploaded files are a row of their own, never among the sources
  it("lists the uploaded files first as their own row, not counted among the sources", async () => {
    mockFetch({ "GET /v1/inventory": page(ESTATE.slice(0, 2)), "GET /v1/inventory/uploads": UPLOADS });
    renderAt("/inventory");
    const table = await screen.findByRole("table", { name: "Data sources" });
    const first = (await within(table).findAllByRole("row"))[1];
    await waitFor(() => expect(within(first).getByRole("link", { name: "Uploaded files" }).getAttribute("href")).toBe("/inventory/uploads"));
    expect(first.textContent).toContain("Counted apart from the sources");
    expect(first.textContent).toContain("91%11 of 12 files");
    expect(first.textContent).toContain("2.0 KB");
    expect(screen.getByRole("tab", { name: /Data Sources/ }).textContent).toBe("Data Sources 2");
    expect(screen.getByText("Showing 1–2 of 2 sources")).toBeTruthy();
  });

  it("leaves the uploaded files out of a filtered list", async () => {
    mockFetch({ "GET /v1/inventory": page([ESTATE[0]]), "GET /v1/inventory/uploads": UPLOADS });
    renderAt("/inventory?kind=sql");
    await screen.findByRole("table", { name: "Data sources" });
    await waitFor(() => expect(screen.queryByRole("link", { name: "Uploaded files" })).toBeNull());
  });

  it("pages the sources, keeps the page in the address, and changes rows per page", async () => {
    const many = Array.from({ length: 12 }, (_, i) => system(`db-${String(i).padStart(2, "0")}`));
    const fetchMock = mockFetch({ "GET /v1/inventory": page(many) });
    renderAt("/inventory");
    const table = await screen.findByRole("table", { name: "Data sources" });
    expect(within(table).getAllByRole("row")).toHaveLength(11);
    expect(screen.getByText("Showing 1–10 of 12 sources")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Page 2" }));
    expect(await screen.findByText("Showing 11–12 of 12 sources")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Page 2" }).getAttribute("aria-current")).toBe("page");
    expect(calls(fetchMock, "/v1/inventory")).toHaveLength(1);  // paging asks nothing new
  });

  it("offers the first, last and nearby pages", () => {
    expect(pageNumbers(1, 7)).toEqual([1, 2, null, 7]);
    expect(pageNumbers(4, 7)).toEqual([1, null, 3, 4, 5, null, 7]);
    expect(pageNumbers(1, 1)).toEqual([1]);
  });

  it("lists every object on the Data Objects tab, by source, searchable and in pages", async () => {
    const fetchMock = mockFetch({
      "GET /v1/inventory": page([ESTATE[0]]),
      "GET /v1/inventory/objects": { objects: [anyObject("hr.people"),
        anyObject("in/claims.pdf", { system: "Finance share", kind: "fs", object_type: "file", shape: "unstructured",
                                     size_bytes: 2_048, records: null, coverage: coverage("sampled"), needs_action: 4 })],
        total: 459, offset: 0, page: 10, statuses: { discovered: 450, partly_read: 6, failed: 3 } },
    });
    renderAt("/inventory");
    const tab = await screen.findByRole("tab", { name: /Data Objects/ });
    await waitFor(() => expect(tab.textContent).toBe("Data Objects 459"));
    await userEvent.click(tab);
    const table = await screen.findByRole("table", { name: "Data objects" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(within(rows[0]).getByRole("link", { name: "HR Postgres" }).getAttribute("href")).toBe("/inventory/sources/HR%20Postgres");
    expect(rows[0].textContent).toContain("1,200 rows");
    expect(rows[0].textContent).toContain("Discovered");  // web W115: the design's word, never a success colour
    expect(rows[0].textContent).toContain("None found");
    expect(rows[1].textContent).toContain("2.0 KB");
    expect(rows[1].textContent).toContain("Sampled");
    expect(rows[1].textContent).toContain("4need action");
    const cards = screen.getByRole("region", { name: "Data objects by discovery status" });
    expect(within(cards).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "All objects459100%In 1 scanned source", "Discovered45098%Read in full or sampled",  // web W131: share as a chip
      "Partly read61%Part read, or column names only", "Failed3<1%Need a retry"]);
    expect(screen.getByText("Showing 1–2 of 459 objects")).toBeTruthy();
    await userEvent.type(screen.getByRole("searchbox", { name: "Search data objects" }), "claims{Enter}");
    await waitFor(() => expect(calls(fetchMock, "/v1/inventory/objects").at(-1))
      .toBe("/api/v1/inventory/objects?q=claims&offset=0&limit=10"));
    await userEvent.click(within(cards).getByRole("button", { name: /^Failed/ }));
    await waitFor(() => expect(calls(fetchMock, "/v1/inventory/objects").at(-1))
      .toBe("/api/v1/inventory/objects?q=claims&offset=0&limit=10&status=failed"));
    expect(within(cards).getByRole("button", { name: /^Failed/ }).getAttribute("aria-pressed")).toBe("true");
  });

  // web W131 (08c): Last Job names the run; Ownership shows the source's owner, application and hosting
  it("shows each object's last job and, under Ownership, its source's owner, application and hosting", async () => {
    mockFetch({
      "GET /v1/inventory": page([{ ...ESTATE[0], owner: { owner: "Asha", set_by: "a", set_ms: 1 }, hosting: "on_prem",
                                   application: { id: "app1", name: "Payroll", organization: null, department: null } }]),
      "GET /v1/inventory/objects": { objects: [anyObject("hr.people"), anyObject("hr.notes", { newest_ms: null, last_run: null })],
        total: 2, offset: 0, page: 10, statuses: { discovered: 1, partly_read: 1, failed: 0 } },
    });
    renderAt("/inventory?tab=objects");
    const table = await screen.findByRole("table", { name: "Data objects" });
    const heads = () => within(screen.getByRole("table", { name: "Data objects" })).getAllByRole("columnheader").map((h) => h.textContent);
    expect(heads()).toEqual(["Data Object", "Discovery Status", "Data Source", "Size", "Confidential", "Last Job", "Actions"]);
    const [people, notes] = within(table).getAllByRole("row").slice(1);
    expect(within(people).getByTitle("Run c53e5d0a-run").textContent).toBe("Run c53e5d");
    expect(notes.textContent).toContain("Not read yet");
    await userEvent.click(screen.getByRole("button", { name: "Ownership" }));
    expect(heads()).toEqual(["Data Object", "Data Source", "Owner", "Application", "Hosting", "Actions"]);
    expect(within(screen.getByRole("table", { name: "Data objects" })).getAllByRole("row")[1].textContent)
      .toContain("AshaPayrollOn premises");
    await userEvent.click(screen.getByRole("button", { name: "All Columns" }));
    expect(heads()).toHaveLength(10);
  });

  // web W115: a name opens its data types, as counts by category; never a value
  it("opens an object's data types from the Data Objects tab", async () => {
    mockFetch({
      "GET /v1/inventory": page([ESTATE[0]]),
      "GET /v1/inventory/objects": { objects: [anyObject("hr.people", { needs_action: 9, risk: "RESTRICTED", types: [
        { entity: "FIRST_NAME", name: "First name", category: "pi", count: 6, unverified: false, from_column_names: false },
        { entity: "IBAN", name: "IBAN", category: "pfi", count: 3, unverified: false, from_column_names: false }] })],
        total: 1, offset: 0, page: 10, statuses: { discovered: 1, partly_read: 0, failed: 0 } },
      "GET /v1/inventory/sources/HR%20Postgres/elements": elements([
        element("people/first_name", "FIRST_NAME", "First name", "pi", 6, { confirmed: "check" }),
        element("people/iban", "IBAN", "IBAN", "pfi", 3)]),
    });
    renderAt("/inventory?tab=objects");
    await userEvent.click(await screen.findByRole("button", { name: "Elements in hr.people" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("heading", { name: "hr.people" })).toBeTruthy();
    expect(dialog.textContent).toContain("HR Postgres · Table · 1,200 rows");
    const types = await within(dialog).findByRole("table", { name: "Elements in hr.people" });
    expect(within(types).getAllByRole("row").slice(1).map((r) => r.textContent)).toEqual([
      "people/first_nameFIRST_NAMEFirst namePI6By a checkNot Sensitive—", "people/ibanIBANIBANPFI3Not yetConfirmNot Sensitive—"]);
    expect(dialog.textContent).toContain("Detected9");
    expect(within(dialog).getByRole("link", { name: "Review in Findings" }).getAttribute("href"))
      .toBe("/findings?scope=sources&status=needs_action&source=id-HR%20Postgres");
    await userEvent.click(within(dialog).getAllByRole("button", { name: "Close" }).at(-1)!);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("narrows the sources by category and status, and switches to the ownership columns", async () => {
    const fetchMock = mockFetch({ "GET /v1/inventory": page(ESTATE) });
    renderAt("/inventory?family=file_storage");
    const table = await screen.findByRole("table", { name: "Data sources" });
    expect(within(table).getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("link")[0].textContent)).toEqual(["Finance share"]);
    expect(calls(fetchMock, "/v1/inventory")[0]).toBe("/api/v1/inventory?");  // narrowed here, not asked again
    await userEvent.click(screen.getByRole("button", { name: "Ownership" }));
    expect(within(await screen.findByRole("table", { name: "Data sources" })).getAllByRole("columnheader").map((h) => h.textContent))
      .toEqual(["Data Source", "Status", "Owner", "Application", "Hosting", "Last Scan", "Actions"]);
  });
});

function object(name: string, extra: Partial<InventoryObject> = {}): InventoryObject {
  return { key: name, name, object_type: "table", shape: "structured", risk: "CONFIDENTIAL",
           types: [{ entity: "EMAIL", name: "Email address", category: "pi", count: 1, unverified: false, from_column_names: false }],
           needs_action: 1, regulations: [], coverage: coverage("complete"), newest_ms: NOW, oldest_ms: NOW,
           messages: null, size_bytes: null, records: 1_200, last_run: "c53e5d0a-run", elements: null,
           sap_read: null, ...extra };
}

function systemPage(objects: InventoryObject[], extra: Partial<InventorySystemPage> = {}): InventorySystemPage {
  return { system: system("HR Postgres", { owner: { owner: "HR Ops team", set_by: "asha", set_ms: NOW } }),
           objects, total: objects.length, offset: 0, page: 10, groups: null,
           statuses: { discovered: objects.length, partly_read: 0, failed: 0 },
           found_counts: { yes: objects.filter((o) => o.needs_action > 0).length, no: objects.filter((o) => !o.needs_action).length },
           extensions: [], ...extra };
}

const SOURCE = { name: "HR Postgres", kind: "sql", saved_source: true, folder_source: false, job_file: false,
                 scheduler_running: false, schedule_on: true,
                 schedule: { interval_minutes: 1440, hint: null, watch: false, full_rescan_every: null, at: null } } as unknown as SourceView;

describe("InventorySystem", () => {
  it("shows the system's facts and its tables; a name opens its data types", async () => {
    mockFetch({ "GET /v1/inventory/sources/HR%20Postgres/elements": elements([
        element("people/ssn", "US_SSN", "US SSN", "pi", 2, { unverified: true })]),
      "GET /v1/inventory/sources/HR%20Postgres": systemPage([
      object("hr.people", { risk: "RESTRICTED", types: [
        { entity: "US_SSN", name: "US SSN", category: "pi", count: 2, unverified: true, from_column_names: false },
        { entity: "EMAIL", name: "Email address", category: "pi", count: 5, unverified: false, from_column_names: false },
        { entity: "IBAN", name: "IBAN", category: "pfi", count: 1, unverified: false, from_column_names: false },
        { entity: "PERSON", name: "Person", category: "pi", count: 0, unverified: false, from_column_names: true }] }),
      object("hr.audit", { risk: "column_names_only", types: [], needs_action: 0,
                           coverage: coverage("metadata_only") }),
    ]) });
    renderAt("/inventory/sources/HR%20Postgres");
    const table = await screen.findByRole("table", { name: "Tables in HR Postgres" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Table", "Rows", "Size", "Confidential", "Discovery Status", "Last Scan", "Actions"]);
    expect(screen.getByRole("navigation", { name: "Breadcrumb" }).textContent).toContain("Data Ecosystem");  // web W70
    expect(screen.getByRole("heading", { name: "Tables · 4" })).toBeTruthy();
    expect(screen.getByText("HR Ops team")).toBeTruthy();
    expect(screen.getByText("Candidate regulations").parentElement!.textContent).toContain("GDPR (without legal review)");
    expect(screen.getByText("Category").parentElement!.textContent).toBe("CategoryRelational Database");
    expect(within(table).getByText("Column names only")).toBeTruthy();
    expect(within(table).getAllByText("1,200")).toHaveLength(2);
    const rows = within(table).getAllByRole("row").slice(1);
    expect(within(rows[0]).getByLabelText("By category: PI 7, PFI 1")).toBeTruthy();  // column names never counted
    expect(document.activeElement?.textContent).toBe("HR Postgres");  // design DD18
    await userEvent.click(within(table).getByRole("button", { name: "hr.people" }));
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText(/not seen in the latest read/)).toBeTruthy();
    expect(dialog.textContent).toContain("Column names suggest Person. Values weren't read, so these aren't findings.");
    expect(within(dialog).getByText("High")).toBeTruthy();
  });

  it("shows the design's four figures, the schedule and Run Discovery for an administrator", async () => {
    mockFetch({
      "GET /v1/inventory/sources/HR%20Postgres": systemPage([object("hr.people")], {
        system: system("HR Postgres", { kind: "fs", family: "file_storage", shape: "unstructured", objects: 4,
                                        size_bytes: 1_536, sized: 4, needs_action: 7,
                                        coverage: coverage("failed", { counts: { failed: 1, partial: 0, metadata_only: 0, sampled: 1, complete: 2 } }) }) }),
      "GET /v1/sources": { sources: [SOURCE] },
    });
    const { unmount } = renderAt("/inventory/sources/HR%20Postgres");
    const figures = await screen.findByRole("region", { name: "Key numbers" });
    const card = (name: string) => within(figures).getByRole("region", { name }).textContent;
    expect(card("Files")).toContain("4");  // named for what the source holds
    expect(card("Total Size")).toContain("1.5 KBSum of the 4 files");  // web W132: no tables, so its size
    expect(card("Confidential Findings")).toContain("7");
    expect(card("Discovery Coverage")).toContain("75%3 of 4 files");
    expect(screen.getAllByText("Needs attention").length).toBeGreaterThan(0);
    expect(screen.getByText("Unstructured")).toBeTruthy();
    expect((await screen.findByRole("link", { name: /Run Discovery/ })).getAttribute("href")).toBe("/scans/new?source=HR%20Postgres");
    expect((await screen.findByText("Schedule")).parentElement!.textContent).toBe("ScheduleEvery day · Set Schedule");
    expect(screen.getByText("Download Report")).toBeTruthy();
    unmount();
    renderAt("/inventory/sources/HR%20Postgres", "viewer");
    await screen.findByRole("region", { name: "Key numbers" });
    expect(screen.queryByRole("link", { name: /Run Discovery/ })).toBeNull();
  });

  // web W132 (08b): chips by findings found; discovery status, file type and category as dropdowns
  it("filters by findings found, counting each, and keeps a status chosen in the address", async () => {
    const fetchMock = mockFetch({ "GET /v1/inventory/sources/HR%20Postgres": systemPage([object("t1")], {
      statuses: { discovered: 4, partly_read: 0, failed: 2 }, found_counts: { yes: 4, no: 2 } }) });
    renderAt("/inventory/sources/HR%20Postgres?status=failed");
    const chips = await screen.findByRole("group", { name: "Findings" });
    expect(within(chips).getAllByRole("button").map((b) => b.textContent))
      .toEqual(["All tables · 6", "Confidential found · 4", "None found · 2"]);
    expect(calls(fetchMock, "/v1/inventory/sources/HR%20Postgres")[0]).toBe("/api/v1/inventory/sources/HR%20Postgres?limit=10&status=failed");
    await userEvent.click(within(chips).getByRole("button", { name: /None found/ }));
    await waitFor(() => expect(calls(fetchMock, "/v1/inventory/sources/HR%20Postgres").at(-1))
      .toBe("/api/v1/inventory/sources/HR%20Postgres?limit=10&status=failed&found=no"));
    expect(screen.getByRole("group", { name: "Narrow the list" })).toBeTruthy();
  });

  it("offers the file types and categories the source holds, and a table's columns read", async () => {
    const fetchMock = mockFetch({ "GET /v1/inventory/sources/HR%20Postgres": systemPage(
      [object("people", { elements: { listed: 12, read: 10 } }), object("logs")], {
        extensions: [{ extension: ".pdf", count: 3 }],
        system: system("HR Postgres", { needs_action: 9, elements: { tables: 2, listed: 12, read: 10 }, found: { yes: 2, no: 0 },
          types: [{ entity: "EMAIL", name: "Email address", category: "pi", count: 6, unverified: false, from_column_names: false },
                  { entity: "IBAN", name: "IBAN", category: "pfi", count: 3, unverified: false, from_column_names: false }] }) }) });
    renderAt("/inventory/sources/HR%20Postgres");
    const table = await screen.findByRole("table", { name: "Tables in HR Postgres" });
    const [people, logs] = within(table).getAllByRole("row").slice(1);
    expect(within(people).getByText("columns read").parentElement!.textContent).toBe("10 of 12columns read");
    expect(logs.textContent).not.toContain("columns read");
    const figures = screen.getByRole("region", { name: "Key numbers" });
    expect(within(figures).getByRole("region", { name: "Data Elements Processed" }).textContent).toContain("1083% of listed");
    expect(within(figures).getByRole("list", { name: "Findings by category" }).textContent).toBe("PI6PFI3");
    expect(within(figures).getByRole("list", { name: "Tables by findings" }).textContent).toBe("Confidential found2None found0");
    expect(screen.getByLabelText("File type").textContent).toContain("All file types");
    expect(screen.getByLabelText("Category found")).toBeTruthy();
    await userEvent.click(within(figures).getByRole("button", { name: "Show tables" }));
    await waitFor(() => expect(calls(fetchMock, "/v1/inventory/sources/HR%20Postgres").at(-1))
      .toBe("/api/v1/inventory/sources/HR%20Postgres?limit=10&found=yes"));
    expect(within(figures).getByRole("button", { name: "Showing" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("says it is preparing a large system, then pages and announces where it is", async () => {
    const objects = Array.from({ length: 10 }, (_, i) => object(`t${i}`));
    const fetchMock = mockFetch({ "GET /v1/inventory/sources/HR%20Postgres": systemPage(objects, { total: 450 }) });
    render(
      <AsRole role="viewer"><MemoryRouter initialEntries={[{ pathname: "/inventory/sources/HR%20Postgres", state: { objects: 450 } }]}>
        <AnnouncerProvider><Routes><Route path="/inventory/sources/:name" element={<InventorySystem />} /></Routes></AnnouncerProvider>
      </MemoryRouter></AsRole>);
    expect(screen.getByText("Preparing 450 objects…")).toBeTruthy();
    expect(await screen.findByText("Showing 1–10 of 450 tables")).toBeTruthy();
    expect(calls(fetchMock, "/v1/inventory/sources/HR%20Postgres")[0]).toBe("/api/v1/inventory/sources/HR%20Postgres?limit=10");
    await userEvent.click(screen.getByRole("button", { name: "Next page" }));
    await waitFor(() => expect(calls(fetchMock, "/v1/inventory/sources/HR%20Postgres").at(-1))
      .toBe("/api/v1/inventory/sources/HR%20Postgres?offset=10&limit=10"));
  });

  it("explains an unknown system, one not scanned yet, and an empty latest listing", async () => {
    mockFetch({ "GET /v1/inventory/sources/Gone": () => new Response(JSON.stringify({ detail: "source_not_found" }), { status: 404 }) });
    const first = renderAt("/inventory/sources/Gone");
    expect(await screen.findByText("This source isn't in the Data Ecosystem")).toBeTruthy();
    first.unmount();
    mockFetch({ "GET /v1/inventory/sources/New": systemPage([], { system: system("New", { state: "not_scanned_yet", source_id: null }) }) });
    const second = renderAt("/inventory/sources/New");
    expect(await screen.findByText("This source's tables appear after its first scan.")).toBeTruthy();
    second.unmount();
    mockFetch({ "GET /v1/inventory/sources/Empty": systemPage([], { system: system("Empty") }) });
    renderAt("/inventory/sources/Empty");
    expect(await screen.findByText("The latest scan listed no tables in this source.")).toBeTruthy();
  });

  it("rolls mail up into mailboxes with their message counts", async () => {
    mockFetch({ "GET /v1/inventory/sources/HR%20Postgres": systemPage([
      object("[EMAIL#ab12cd34]", { object_type: "mailbox", shape: "semi_structured", messages: 300, records: null,
                                   coverage: coverage("failed", { counts: { failed: 2, partial: 5, metadata_only: 0, sampled: 0, complete: 293 } }) })]) });
    renderAt("/inventory/sources/HR%20Postgres");
    expect(await screen.findByText("Mailbox · Semi-structured")).toBeTruthy();
    const table = screen.getByRole("table", { name: /in HR Postgres/ });
    expect(within(table).getAllByRole("columnheader")[1].textContent).toBe("Messages");
    expect(within(table).getByText("300")).toBeTruthy();
    expect(screen.getByText("2 failed, 5 partly read of 300")).toBeTruthy();
  });
});

// web W114, web K15: the uploaded files as one place, their findings items in files
describe("InventoryUploads", () => {
  it("shows the files with their scan, size, findings and status, and searches them", async () => {
    const fetchMock = mockFetch({ "GET /v1/inventory/uploads": UPLOADS });
    renderAt("/inventory/uploads");
    const table = await screen.findByRole("table", { name: "Uploaded files" });
    const figures = screen.getByRole("region", { name: "Key numbers" });
    // web W132 (08b): the design's cards, each file's kind and its items by category
    const card = (name: string) => within(figures).getByRole("region", { name }).textContent;
    expect(card("Files")).toContain("12in 2 scansConfidential found3None found8");
    expect(card("Findings")).toContain("7Items in 11 scanned files, counted apart from the sources");
    expect(screen.getByRole("button", { name: /All files/ }).textContent).toBe("All files · 2");  // a failed file too
    expect(within(figures).getByRole("list", { name: "Items by category" }).textContent).toBe("PI5PFI2");
    expect(card("Discovery Coverage")).toContain("91%11 of 12 files");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(within(rows[0]).getByRole("link", { name: "claims.pdf" }).getAttribute("href")).toBe("/scans/s1/results");
    expect(rows[0].textContent).toContain("PDF document · Q3 records");
    expect(within(rows[0]).getByLabelText("By category: PI 3, PFI 1")).toBeTruthy();
    expect(rows[0].textContent).toContain("Scanned");
    expect(rows[1].textContent).toContain("Not scanned yet");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent))
      .toEqual(["Data Object", "Size", "Confidential Found", "Discovery Status", "Scanned"]);
    await userEvent.click(within(screen.getByRole("group", { name: "Findings" })).getByRole("button", { name: /None found/ }));
    await waitFor(() => expect(calls(fetchMock, "/v1/inventory/uploads").at(-1))
      .toBe("/api/v1/inventory/uploads?offset=0&limit=10&found=no"));
    await userEvent.click(within(screen.getByRole("group", { name: "Findings" })).getByRole("button", { name: /All files/ }));
    expect(screen.getByRole("link", { name: /Upload Files/ }).getAttribute("href")).toBe("/scans/new");
    await userEvent.type(screen.getByRole("searchbox", { name: "Search data objects" }), "claims{Enter}");
    await waitFor(() => expect(calls(fetchMock, "/v1/inventory/uploads").at(-1))
      .toBe("/api/v1/inventory/uploads?q=claims&offset=0&limit=10"));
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

// data-display check (2026-12-04): sizes past a terabyte, figures that fit a tile rounded down,
// web W119: applications (groups of sources) and a source's business context
const APPS = { applications: [
  { id: "app-1", name: "Payroll", organization: "Acme India", department: "HR", owner: "HR Ops team", sources: 1 },
  { id: "app-2", name: "Claims", organization: "Acme India", department: "Finance", owner: null, sources: 0 },
] };
const PAYROLL = { id: "app-1", name: "Payroll", organization: "Acme India", department: "HR" };

describe("Applications and business context", () => {
  it("lists each application with its sources and their findings, and the sources in none", async () => {
    mockFetch({ "GET /v1/inventory": page([system("HR Postgres", { application: PAYROLL, needs_action: 5 }), ESTATE[1]]),
                "GET /v1/applications": APPS });
    renderAt("/inventory?tab=applications");
    const table = await screen.findByRole("table", { name: "Applications" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Application", "Organization", "Department", "Owner", "Data Sources", "Data Objects", "Confidential", "Actions"]);
    const rows = within(table).getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("cell").slice(0, 7).map((c) => c.textContent));
    expect(rows).toEqual([["Payroll", "Acme India", "HR", "HR Ops team", "1", "4", "5"],
                          ["Claims", "Acme India", "Finance", "No owner", "0", "0", "0"],
                          ["No application", "—", "—", "—", "1", "4", "0"]]);
    expect(within(screen.getByRole("tablist", { name: "Data Ecosystem" })).getAllByRole("tab")[2].textContent).toBe("Applications 2");
    await userEvent.click(within(table).getByRole("button", { name: "Payroll: open its 1 source" }));
    await screen.findByRole("table", { name: "Data sources" });
    expect(screen.getByRole("group", { name: "Application" }).textContent).toContain("Payroll");  // the filter shows it
    expect(screen.getByRole("button", { name: "More Filters (1)" })).toBeTruthy();
  });

  it("lets an admin add, edit and delete an application; others only read", async () => {
    let apps = APPS.applications.slice(0, 1);
    const fetchMock = mockFetch({
      "GET /v1/inventory": page([ESTATE[0]]),
      "GET /v1/applications": () => ({ applications: apps }),
      "POST /v1/applications": (init: RequestInit) => {
        const body = JSON.parse(String(init.body));
        apps = [...apps, { id: "app-9", ...body, sources: 0 }];
        return { id: "app-9", ...body };
      },
      "PUT /v1/applications/app-1": () => new Response(JSON.stringify({ detail: "application_name_taken" }), { status: 409 }),
      "DELETE /v1/applications/app-1": () => { apps = apps.slice(1); return new Response(null, { status: 204 }); },
    });
    const { unmount } = renderAt("/inventory?tab=applications");
    await screen.findByRole("table", { name: "Applications" });
    await userEvent.click(screen.getByRole("button", { name: "Add Application" }));
    const dialog = await screen.findByRole("dialog", { name: "Add Application" });
    await userEvent.type(within(dialog).getByLabelText("Name"), "  Customer Portal ");
    await userEvent.type(within(dialog).getByLabelText("Department (optional)"), "Support");
    await userEvent.click(within(dialog).getByRole("button", { name: "Add Application" }));
    await screen.findByRole("button", { name: "Customer Portal: open its 0 sources" });
    const post = fetchMock.mock.calls.find((c) => (c[1] as RequestInit)?.method === "POST")!;
    expect(JSON.parse(String((post[1] as RequestInit).body))).toEqual(
      { name: "Customer Portal", organization: null, department: "Support", owner: null });

    await userEvent.click(screen.getByRole("button", { name: "Edit Payroll" }));
    const edit = await screen.findByRole("dialog", { name: "Edit Payroll" });
    await userEvent.click(within(edit).getByRole("button", { name: "Save Application" }));
    expect((await within(edit).findByRole("alert")).textContent).toContain("An application with this name already exists.");
    await userEvent.click(within(edit).getByRole("button", { name: "Cancel" }));

    await userEvent.click(screen.getByRole("button", { name: "Delete Payroll" }));
    const confirm = await screen.findByRole("dialog", { name: "Delete Payroll?" });
    expect(confirm.textContent).toContain("Its 1 source is left without an application.");
    await userEvent.click(within(confirm).getByRole("button", { name: "Delete Application" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: /^Payroll:/ })).toBeNull());
    unmount();
    renderAt("/inventory?tab=applications", "reviewer");
    await screen.findByRole("table", { name: "Applications" });
    expect(screen.queryByRole("button", { name: "Add Application" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Edit / })).toBeNull();
  });

  it("says how to start when there are no applications, per role", async () => {
    mockFetch({ "GET /v1/inventory": page([ESTATE[0]]), "GET /v1/applications": { applications: [] } });
    renderAt("/inventory?tab=applications", "viewer");
    expect(await screen.findByText("No applications yet")).toBeTruthy();
    expect(screen.getByText("Ask an admin to add one.")).toBeTruthy();
  });

  it("shows a source's application, hosting and residency, and filters by them", async () => {
    const fetchMock = mockFetch({
      "GET /v1/inventory": page([
        system("HR Postgres", { application: PAYROLL, hosting: "on_prem", residency: "India" }),
        system("CRM", { kind: "salesforce", hosting: "cloud", hosting_derived: true })]),
      "GET /v1/applications": APPS,
    });
    renderAt("/inventory?view=ownership&application=app-1&hosting=on_prem");
    const table = await screen.findByRole("table", { name: "Data sources" });
    const [crm, hr] = within(table).getAllByRole("row").slice(1);  // tied on findings: by name
    expect(within(hr).getAllByRole("cell")[3].textContent).toBe("PayrollAcme India · HR");
    expect(within(hr).getAllByRole("cell")[4].textContent).toBe("On premisesResides in India");
    expect(within(crm).getAllByRole("cell")[3].textContent).toBe("No application");
    expect(within(crm).getAllByRole("cell")[4].textContent).toBe("Cloud / SaaSFrom its connector");
    expect(calls(fetchMock, "/v1/inventory")[0]).toBe("/api/v1/inventory?application=app-1&hosting=on_prem");
    expect(screen.getByRole("button", { name: "More Filters (2)" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Organization" })).toBeTruthy();  // offered: an application names one
    await userEvent.click(screen.getByRole("button", { name: "Clear Filters" }));
    await waitFor(() => expect(calls(fetchMock, "/v1/inventory").at(-1)).toBe("/api/v1/inventory?"));
  });

  it("lets an admin set a source's business context from its page", async () => {
    let saved: unknown = null;
    mockFetch({
      "GET /v1/inventory/sources/HR%20Postgres": () => systemPage([object("hr.people")], saved ? {
        system: system("HR Postgres", { application: PAYROLL, hosting: "on_prem", residency: "India" }) } : {}),
      "GET /v1/applications": APPS,
      "PUT /v1/sources/HR%20Postgres/context": (init: RequestInit) => {
        saved = JSON.parse(String(init.body));
        return { source: "HR Postgres", ...(saved as object), set_by: "asha", set_ms: NOW };
      },
    });
    const { unmount } = renderAt("/inventory/sources/HR%20Postgres");
    expect((await screen.findByText("Application")).parentElement!.textContent).toBe("ApplicationNone");
    expect(screen.getByText("Hosting").parentElement!.textContent).toBe("HostingNot set");
    await userEvent.click(screen.getByRole("button", { name: "Edit Context" }));
    const dialog = await screen.findByRole("dialog", { name: "Business context of HR Postgres" });
    await userEvent.click(within(within(dialog).getByRole("group", { name: "Application" })).getByRole("button"));
    await userEvent.click(await screen.findByRole("option", { name: "Payroll" }));
    await userEvent.click(within(within(dialog).getByRole("group", { name: "Hosting" })).getByRole("button"));
    await userEvent.click(await screen.findByRole("option", { name: "On premises" }));
    await userEvent.type(within(dialog).getByLabelText("Data residency (optional)"), "India");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save Context" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(saved).toEqual({ application_id: "app-1", hosting: "on_prem", residency: "India" });
    expect((await screen.findByText("Payroll")).parentElement!.textContent).toBe("ApplicationPayroll (Acme India · HR)");
    expect(screen.getByText("Data residency").parentElement!.textContent).toContain("India");
    unmount();
    renderAt("/inventory/sources/HR%20Postgres", "viewer");
    await screen.findByText("Data residency");
    expect(screen.queryByRole("button", { name: "Edit Context" })).toBeNull();
  });
});

// and a phone card that keeps each value's column name
describe("Data display", () => {
  it("says terabytes, and rounds a tile's figure down, never up", () => {
    expect(formatBytes(10 * 1024 ** 4)).toBe("10 TB");
    expect(formatBytes(1.5 * 1024 ** 4)).toBe("1.5 TB");
    expect([99_999, 370_371, 999_999, 17_407_437].map(shortCount)).toEqual(["99,999", "370.3k", "999.9k", "17.4M"]);
  });

  it("labels every value cell with its column, for the phone's cards", async () => {
    mockFetch({ "GET /v1/inventory": page([ESTATE[0]]) });
    renderAt("/inventory?view=all");
    const table = await screen.findByRole("table", { name: "Data sources" });
    const [row] = within(table).getAllByRole("row").slice(1);
    const labels = within(row).getAllByRole("cell").map((c) => c.getAttribute("data-label"));
    expect(labels).toEqual([null, "Status", "Data Objects", "Data Elements", "Confidential", "Discovery Coverage", "Size", "Owner", "Application", "Hosting", "Last Scan", null]);
  });
});

// web W126: a Word 97-2003 file is a Word document, as a .docx is
describe("fileKind", () => {
  it("names .doc and .docx alike", () => {
    expect(fileKind("letters/OLD.DOC")).toEqual({ tag: "DOC", words: "Word document" });
    expect(fileKind("letters/new.docx")).toEqual(fileKind("letters/OLD.DOC"));
  });
  // web W127: and a PowerPoint 97-2003 deck a PowerPoint deck, as a .pptx is
  it("names .ppt and .pptx alike", () => {
    expect(fileKind("decks/Q3.PPT")).toEqual({ tag: "PPT", words: "PowerPoint deck" });
    expect(fileKind("decks/q4.pptx")).toEqual(fileKind("decks/Q3.PPT"));
  });
});

// web W130 (08, the user's choice 1A): data elements, sortable columns and the four key numbers
describe("Data Ecosystem key numbers and order", () => {
  const cov = (complete: number, failed = 0) =>
    coverage(failed ? "failed" : "complete", { counts: { failed, partial: 0, metadata_only: 0, sampled: 0, complete } });
  const ROWS = [
    system("core-db", { needs_action: 40, elements: { tables: 3, listed: 30, read: 24 }, coverage: cov(3), owner: { owner: "Asha", set_by: "a", set_ms: 1 } }),
    system("crm", { needs_action: 90, elements: { tables: 2, listed: 10, read: 10 }, coverage: cov(9, 1), owner: { owner: "Ravi", set_by: "a", set_ms: 1 } }),
    system("share", { kind: "fs", needs_action: 5, elements: null, coverage: cov(2, 3) }),
  ];
  const names = (table: HTMLElement) => within(table).getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("link")[0].textContent);

  it("shows each source's columns read of listed, and says why a folder has none", async () => {
    mockFetch({ "GET /v1/inventory": page(ROWS) });
    renderAt("/inventory");
    const table = await screen.findByRole("table", { name: "Data sources" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows[1].textContent).toContain("24 of 30columns in 3 tables");
    expect(rows[2].textContent).toContain("No tables");
    const kpis = screen.getByRole("region", { name: "Key numbers" });
    expect(within(kpis).getByRole("region", { name: "Data Elements Processed" }).textContent)
      .toContain("3485% of listed");  // 34 of 40 columns, rounded down
  });

  it("sorts by a column header, announcing the direction, and keeps it in the address", async () => {
    mockFetch({ "GET /v1/inventory": page(ROWS) });
    renderAt("/inventory");
    const table = await screen.findByRole("table", { name: "Data sources" });
    expect(names(table)).toEqual(["crm", "core-db", "share"]);  // confidential, most first
    expect(within(table).getByRole("columnheader", { name: "Confidential" }).getAttribute("aria-sort")).toBe("descending");
    await userEvent.click(within(table).getByRole("button", { name: "Discovery Coverage" }));
    expect(names(table)).toEqual(["share", "crm", "core-db"]);  // 40%, 90%, 100%: lowest first
    expect(within(table).getByRole("columnheader", { name: "Discovery Coverage" }).getAttribute("aria-sort")).toBe("ascending");
    expect(screen.getByText(/Sorted by discovery coverage, lowest first\./)).toBeTruthy();
    await userEvent.click(within(table).getByRole("button", { name: /Discovery Coverage/ }));
    expect(names(table)).toEqual(["core-db", "crm", "share"]);
    await userEvent.click(within(table).getByRole("button", { name: "Data Elements" }));
    expect(names(table)).toEqual(["core-db", "crm", "share"]);  // 24, 10, then the source with no tables
  });

  it("sorts from a key number's action, and Show them narrows to the sources needing attention", async () => {
    mockFetch({ "GET /v1/inventory": page(ROWS) });
    renderAt("/inventory");
    const table = await screen.findByRole("table", { name: "Data sources" });
    const kpis = screen.getByRole("region", { name: "Key numbers" });
    const coverageCard = within(kpis).getByRole("region", { name: "Discovery Coverage" });
    expect(coverageCard.textContent).toContain("1 of 3 at 100%");
    expect(within(coverageCard).getByRole("list", { name: "Sources by discovery coverage" }).textContent).toBe("95%+180-94%1Under 80%1");
    await userEvent.click(within(coverageCard).getByRole("button", { name: "Lowest first" }));
    expect(names(table)).toEqual(["share", "crm", "core-db"]);
    expect(within(coverageCard).getByRole("button", { name: "Sorted" }).getAttribute("aria-pressed")).toBe("true");
    const attention = within(kpis).getByRole("region", { name: "Need Attention" });
    expect(within(attention).getByRole("list", { name: "Sources by reason" }).textContent)
      .toBe("Coverage under 80%1No owner1A read failed2Partly read0");
    await userEvent.click(within(attention).getByRole("button", { name: "Show them" }));
    expect(names(screen.getByRole("table", { name: "Data sources" }))).toEqual(["share", "crm"]);  // still lowest first
  });

  it("holds the key numbers' place while loading, and leaves them out when the list fails", async () => {
    mockFetch({ "GET /v1/inventory": page(ROWS) });
    const { unmount } = renderAt("/inventory");
    const loading = screen.getByRole("region", { name: "Key numbers" });
    expect(loading.getAttribute("aria-busy")).toBe("true");
    expect(loading.querySelectorAll(".kpi-card--loading")).toHaveLength(4);
    await screen.findByRole("region", { name: "Data Elements Processed" });
    expect(screen.getByRole("region", { name: "Key numbers" }).getAttribute("aria-busy")).toBeNull();
    unmount();
    mockFetch({ "GET /v1/inventory": new Response(JSON.stringify({ detail: { code: "internal_error" } }), { status: 500 }) });
    renderAt("/inventory");
    await screen.findByRole("button", { name: "Retry" });
    expect(screen.queryByRole("region", { name: "Key numbers" })).toBeNull();
  });
});
