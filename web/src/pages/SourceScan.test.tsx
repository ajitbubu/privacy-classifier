/** web W113: a source scan's Configure Detection and Scan steps: what to look for, what the scan
 *  does in words, and Start Scan with the choices for that scan only. */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { SourcePick } from "../components/SourceMode";
import { AnnouncerProvider } from "../components/Announcer";
import { AsRole } from "../test/asRole";
import { CATALOG } from "../test/catalog";
import { mockFetch } from "../test/mockApi";
import { SourceScan } from "./SourceScan";

afterEach(() => vi.unstubAllGlobals());

const PICK: SourcePick = { source: "crm", kind: "salesforce", folder: false, objects: ["Contact", "Lead"],
                           listed: 6, fullRead: false, files: true };

function show(pick: SourcePick | null, role: "admin" | "reviewer" = "admin", reply: unknown = { requested: true }) {
  const fetchMock = mockFetch({ "GET /v1/catalog": CATALOG, "POST /v1/saved-sources/crm/scan": reply,
                                "POST /v1/folder-sources/share/scan": { requested: true } });
  render(<AsRole role={role}><MemoryRouter initialEntries={[{ pathname: "/scans/new/source", state: pick }]}>
    <AnnouncerProvider><Routes>
      <Route path="/scans/new/source" element={<SourceScan />} />
      <Route path="/scans/new" element={<h1>Choose What to Scan</h1>} />
      <Route path="/scans" element={<h1>Running Scans</h1>} />
    </Routes></AnnouncerProvider></MemoryRouter></AsRole>);
  return { fetchMock, user: userEvent.setup() };
}

const sent = (fetchMock: ReturnType<typeof mockFetch>, path: string) => {
  const call = fetchMock.mock.calls.find(([u, i]) => String(u).endsWith(path) && (i as RequestInit).method === "POST");
  return call ? JSON.parse((call[1] as RequestInit).body as string) : undefined;
};

describe("A source scan's Configure and Scan steps (web W113)", () => {
  it("looks for some data types in the chosen objects and starts with those choices", async () => {
    const { fetchMock, user } = show(PICK);
    expect(await screen.findByRole("heading", { level: 1, name: "Configure Detection" })).toBeTruthy();
    const steps = screen.getByRole("navigation", { name: "New scan steps" });
    expect(steps.textContent).toContain("Redaction StyleNot used for a source scan");
    expect(within(steps).getByRole("link", { name: "Choose Data" }).getAttribute("href")).toBe("/scans/new?source=crm");
    expect(screen.getByText(/4 of 4 data types on/)).toBeTruthy();  // Everything, at first
    await user.click(screen.getByRole("switch", { name: "All of Financial Information" }));
    expect(screen.getByText(/3 of 4 data types on/)).toBeTruthy();
    await user.click(screen.getAllByRole("button", { name: /Continue to Scan/ })[0]);

    expect(await screen.findByRole("heading", { level: 1, name: "Scan" })).toBeTruthy();
    const summary = screen.getByRole("region", { name: "This Scan" });
    expect(summary.textContent).toContain("2 of 6 chosen");
    expect(summary.textContent).toContain("Attached filesIncluded");
    expect(summary.textContent).toContain("3 data types: Email address, Person, Phone number");
    expect(summary.textContent).toContain("other data types is kept as it was");
    await user.click(screen.getAllByRole("button", { name: /Start Scan/ })[0]);
    expect(await screen.findByRole("heading", { name: "Running Scans" })).toBeTruthy();
    expect(sent(fetchMock, "/v1/saved-sources/crm/scan")).toEqual({
      objects: ["Contact", "Lead"], files: true, data_types: ["EMAIL", "PERSON", "PHONE"] });
  });

  it("sends nothing it was not asked to change", async () => {
    const { fetchMock, user } = show({ source: "share", kind: "fs", folder: true, objects: null, listed: 3,
                                       fullRead: true, files: null });
    await user.click((await screen.findAllByRole("button", { name: /Continue to Scan/ }))[0]);
    const summary = screen.getByRole("region", { name: "This Scan" });
    expect(summary.textContent).toContain("All 3");
    expect(summary.textContent).toContain("Every data type (4)");
    expect(summary.textContent).not.toContain("Attached files");
    await user.click(screen.getAllByRole("button", { name: /Start Scan/ })[0]);
    expect(await screen.findByRole("heading", { name: "Running Scans" })).toBeTruthy();
    expect(sent(fetchMock, "/v1/folder-sources/share/scan")).toEqual({ full_read: true });
  });

  it("needs a data type, and a pack replaces the selection", async () => {
    const { user } = show(PICK);
    await user.click(await screen.findByRole("switch", { name: "All of Personal Information" }));
    await user.click(screen.getByRole("switch", { name: "All of Financial Information" }));
    for (const b of screen.getAllByRole("button", { name: /Continue to Scan/ })) expect((b as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("Switch on at least one data type.")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: /Personal Information/ }));
    expect(screen.getByRole("switch", { name: "Email address" }).getAttribute("aria-checked")).toBe("false");
  });

  it("says why a scan didn't start, and leaves starting it to an administrator", async () => {
    const { user } = show(PICK, "admin", new Response(JSON.stringify({ detail: "saved_source_not_found" }), { status: 404 }));
    await user.click((await screen.findAllByRole("button", { name: /Continue to Scan/ }))[0]);
    await user.click(screen.getAllByRole("button", { name: /Start Scan/ })[0]);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Running Scans" })).toBeNull();
  });

  it("is an administrator's to start", async () => {
    const { user } = show(PICK, "reviewer");
    await user.click((await screen.findAllByRole("button", { name: /Continue to Scan/ }))[0]);
    for (const b of screen.getAllByRole("button", { name: /Start Scan/ })) expect((b as HTMLButtonElement).disabled).toBe(true);
  });

  it("goes back to Choose Data without its choices (a reload)", async () => {
    show(null);
    expect(await screen.findByRole("heading", { name: "Choose What to Scan" })).toBeTruthy();
  });
});

describe("A source scan's steps (web W113)", () => {
  it("goes back to Configure from the stepper, keeping the choices", async () => {
    const { user } = show(PICK);
    await user.click(await screen.findByRole("switch", { name: "All of Financial Information" }));
    await user.click(screen.getAllByRole("button", { name: /Continue to Scan/ })[0]);
    await user.click(screen.getByRole("button", { name: "Configure Detection" }));
    expect(screen.getByText(/3 of 4 data types on/)).toBeTruthy();
  });
});
