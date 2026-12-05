/** web W65: the Detection page, from GET /v1/inventory's estate and systems. Invented names only. */
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { InventoryEstate, InventoryPage, InventorySystem } from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { AsRole } from "../test/asRole";
import { mockFetch } from "../test/mockApi";
import { Detection, TOP_SYSTEMS } from "./Detection";

afterEach(() => vi.restoreAllMocks());

const COUNTS = { failed: 1, partial: 2, metadata_only: 1, sampled: 3, complete: 10 };

function system(name: string, extra: Partial<InventorySystem> = {}): InventorySystem {
  return { name, source_id: `id-${name}`, kind: "sql", state: "scanned", deleted_ms: null, run_state: null,
           run: null, risk: "CONFIDENTIAL", types: [], needs_action: 2, regulations: [], owner: null,
           coverage: { worst: "complete", counts: { ...COUNTS, failed: 0, partial: 0, metadata_only: 0, sampled: 0 },
                       sample: null, not_fully_read: false },
           objects: 10, newest_ms: 1, oldest_ms: 1, family: "relational", shape: "structured",
           size_bytes: null, sized: 0, application: null, hosting: null, hosting_derived: false, residency: null,
           elements: null, ...extra };
}

function estate(extra: Partial<InventoryEstate> = {}): InventoryEstate {
  return { systems_scanned: 3, high_risk: 1, not_fully_read: 2, objects: 17, coverage: COUNTS, none_listed: 0,
           types: [{ entity: "EMAIL", name: "Email address", category: "pi", systems: 2, column_name_systems: 1 },
                   { entity: "US_SSN", name: "US Social Security number", category: "pi", systems: 1, column_name_systems: 0 }],
           ...extra };
}

function page(systems: InventorySystem[], extra: Partial<InventoryPage> = {}): InventoryPage {
  return { counts: { systems: systems.length, high_risk: 1, not_fully_read: 2 }, estate: estate(), systems,
           groups: null, range: { newest_ms: 1, oldest_ms: 1 }, types_present: [], ...extra };
}

function show(body: unknown, role: "admin" | "viewer" = "admin", status = 200) {
  const fetch = mockFetch({ "GET /v1/inventory": () => new Response(JSON.stringify(body), { status }) });
  render(<AsRole role={role}><MemoryRouter><AnnouncerProvider><Detection /></AnnouncerProvider></MemoryRouter></AsRole>);
  return fetch;
}

describe("Detection (web W65)", () => {
  it("shows the estate's figures, its coverage with words, and the types by systems", async () => {
    show(page([system("HR Postgres", { risk: "RESTRICTED" }), system("Finance share", { kind: "fs" })]));
    const figures = await screen.findByLabelText("Key numbers");
    expect(within(figures).getByText("Systems scanned").nextSibling?.textContent).toBe("3");
    expect(within(figures).getByText("Objects").nextSibling?.textContent).toBe("17");
    expect(within(figures).getByText("High risk").nextSibling?.textContent).toBe("1");
    for (const label of ["Read in full", "Sampled", "Partly read", "Failed", "Column names only"]) {
      expect(screen.getByText(label)).toBeTruthy();  // every texture named in the legend
    }
    expect(screen.getByText("2 systems + 1 by column name")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Email address" }).getAttribute("href")).toBe("/inventory?type=EMAIL");
    expect(screen.getByRole("link", { name: "Scans" }).getAttribute("href")).toBe("/scans");
  });

  it("lists scanned systems worst first, at most a page, with a link to every one", async () => {
    const many = Array.from({ length: TOP_SYSTEMS + 2 }, (_, i) => system(`sys-${i}`));
    show(page([...many, system("later", { state: "not_scanned_yet", coverage: null })]));
    const table = await screen.findByRole("table", { name: "Where personal data lives" });
    expect(within(table).getAllByRole("row")).toHaveLength(TOP_SYSTEMS + 1);  // header + rows
    expect(within(table).queryByText("later")).toBeNull();  // only scanned systems on the map
    expect(screen.getByRole("link", { name: `All ${TOP_SYSTEMS + 2} systems in the Inventory` })).toBeTruthy();
  });

  it("says when systems listed nothing, never as read", async () => {
    show(page([system("db")], { estate: estate({ none_listed: 1 }) }));
    expect(await screen.findByText("1 system listed nothing in their latest run: not read at all.")).toBeTruthy();
  });

  it("with nothing scanned, says so without calling it clean, with the next step per role", async () => {
    show(page([], { estate: estate({ systems_scanned: 0, types: [] }) }), "viewer");
    expect(await screen.findByText("No source scanned yet")).toBeTruthy();
    expect(screen.getByText("Nothing here doesn't mean you hold no personal data.")).toBeTruthy();
    expect(screen.getByText("Ask an admin to add one.")).toBeTruthy();
    expect(screen.queryByLabelText("Key numbers")).toBeNull();  // no zero figures
  });

  it("shows an error with Retry, never zero figures", async () => {
    show({ error: { code: "unexpected_error" } }, "admin", 500);
    expect(await screen.findByRole("button", { name: "Retry" })).toBeTruthy();
    expect(screen.queryByLabelText("Key numbers")).toBeNull();
  });
});
