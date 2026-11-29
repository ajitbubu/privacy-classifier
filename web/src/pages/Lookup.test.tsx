import { render, screen, waitFor, within } from "@testing-library/react";
import { StrictMode } from "react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import { AsRole } from "../test/asRole";
import { CATALOG } from "../test/catalog";
import { mockFetch } from "../test/mockApi";
import { Lookup } from "./Lookup";

afterEach(() => { vi.unstubAllGlobals(); window.sessionStorage.clear(); });

const VALUE = "alex.morgan@example.com";
const HISTORY = { lookups: [{ actor: "priya", entity: "EMAIL", matches: 2, looked_up_ms: Date.UTC(2026, 10, 27, 9) }] };
const MATCH = (over: object) => ({ source: "Finance share", locator: "f***/i****.pdf", coverage: "full",
  structural_path: null, finding_id: "fd1", status: "current", suppressed: false, ...over });

function Where() {
  const { pathname, search } = useLocation();
  return <p data-testid="where">{pathname + search}</p>;
}

/** An answer with no upload matches unless given (redesign R6: uploads are answered apart). */
const ANSWER = (over: object) => ({ entity: "EMAIL", matches: [], awaiting_rescan: [], uploads: [],
  uploads_awaiting_rescan: [], ...over });

function show(lookup: unknown, role: "admin" | "viewer" = "admin") {
  const fetchMock = mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/lookups": HISTORY, "POST /v1/lookup": lookup });
  // StrictMode, as the app runs in development: it mounts twice (an answer was once dropped)
  render(<StrictMode><AsRole role={role}><MemoryRouter initialEntries={["/lookup"]}><Routes>
    <Route path="/lookup" element={<><Lookup /><Where /></>} />
  </Routes></MemoryRouter></AsRole></StrictMode>);
  return { fetchMock, user: userEvent.setup() };
}

async function lookUp(user: ReturnType<typeof userEvent.setup>) {
  const type = await screen.findByRole("group", { name: "Data type" });
  await waitFor(() => expect(within(type).getByRole("button")).toBeTruthy());
  await user.click(within(type).getByRole("button"));
  await user.click(within(type).getByRole("option", { name: "Email address" }));
  await user.type(screen.getByRole("textbox", { name: "Value" }), VALUE);
  await user.click(screen.getByRole("button", { name: /Search/ }));
}

/** The value is nowhere after the lookup: not in the field, the page, the address or storage. */
function valueGone() {
  expect((screen.getByRole("textbox", { name: "Value" }) as HTMLInputElement).value).toBe("");
  expect(document.body.textContent).not.toContain(VALUE);
  expect(screen.getByTestId("where").textContent).toBe("/lookup");
  expect(JSON.stringify({ ...window.sessionStorage })).not.toContain(VALUE);
}

// web W56 (redesign E3, R6): admins; the value in the body only, cleared after every outcome;
// upload scans still holding their files answered apart from sources
describe("Person Lookup", () => {
  it("says where the value was found, current first, then clears it everywhere", async () => {
    const { fetchMock, user } = show(ANSWER({ matches: [
      MATCH({ finding_id: "old", status: "not_detected", source: "HR share" }),
      MATCH({ finding_id: "fd1" }), MATCH({ finding_id: "fd2", structural_path: "customers/*/email", source: "CRM" }),
      MATCH({ finding_id: "fp", suppressed: true })] }));
    await lookUp(user);
    const where = await screen.findByRole("region", { name: "Where It Was Found" });
    expect(where.textContent).toContain("Email address: found in 2 places in 2 sources.");
    expect(within(where).getAllByRole("row").slice(1).map((r) => r.textContent)).toEqual([
      "Finance sharef***/i****.pdfFound in the latest run",
      "CRMf***/i****.pdf · customers/*/emailFound in the latest run",
      "HR sharef***/i****.pdfNot found in the latest run",
      "Finance sharef***/i****.pdfFound in the latest run · marked a false positive"]);
    const [, init] = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/v1/lookup"))!;
    expect(JSON.parse(init!.body as string)).toEqual({ entity: "EMAIL", value: VALUE });
    expect(fetchMock.mock.calls.every(([u]) => !String(u).includes("example"))).toBe(true);  // never in a URL
    valueGone();
  });

  it("says no match is not absence, and names the sources awaiting a rescan", async () => {
    const { user } = show(ANSWER({ awaiting_rescan: ["Finance share"] }));
    await lookUp(user);
    const where = await screen.findByRole("region", { name: "Where It Was Found" });
    expect(where.textContent).toContain("Email address: no match in scheduled sources.");
    expect(where.textContent).toContain("No match does not mean it isn't held");
    expect(within(where).getByRole("status").textContent).toContain("awaiting a rescan: Finance share");
    expect(where.textContent).toContain("No match in upload scans still holding their files.");
    valueGone();
  });

  // TODOS.md (redesign R6): upload scans still holding files, apart from sources (web K15)
  it("lists upload files holding the value apart from sources, each linked to its review", async () => {
    const { user } = show(ANSWER({ matches: [MATCH({})], uploads: [
      { scan_id: "s1", scan: "Q3 records", file_id: "f1", file: "file-0.txt", places: 2 },
      { scan_id: "s1", scan: "Q3 records", file_id: "f2", file: "file-2.txt", places: 1 }] }));
    await lookUp(user);
    const where = await screen.findByRole("region", { name: "Where It Was Found" });
    expect(where.textContent).toContain("Email address: found in 1 place in 1 source.");
    expect(where.textContent).toContain("Found in 2 files in 1 upload scan still holding their files.");
    expect(where.textContent).not.toContain("No match does not mean");
    const [, uploadTable] = within(where).getAllByRole("table");
    expect(within(uploadTable).getAllByRole("row").slice(1).map((r) => r.textContent)).toEqual([
      "Q3 recordsfile-0.txt2", "Q3 recordsfile-2.txt1"]);
    expect(within(uploadTable).getByRole("link", { name: "file-0.txt" }).getAttribute("href"))
      .toBe("/scans/s1/detections?file=f1");
    valueGone();
  });

  it("names upload scans scanned under older rules, and keeps the not-absence note with no match", async () => {
    const { user } = show(ANSWER({ uploads_awaiting_rescan: [{ scan_id: "s9", scan: "May intake" }] }));
    await lookUp(user);
    const where = await screen.findByRole("region", { name: "Where It Was Found" });
    expect(within(where).getByRole("status").textContent).toContain("scanned under older rules: May intake");
    expect(where.textContent).toContain("No match does not mean it isn't held");
    valueGone();
  });

  it.each([
    [422, "unknown_data_type", "That data type can't be looked up."],
    [503, "hmac_key_unavailable", "fingerprint key isn't loaded"],
    [403, "named_actor_required", "Lookups need your own sign-in, not a shared key."],
  ])("explains a %i %s and still clears the value", async (status, code, words) => {
    const { user } = show(new Response(JSON.stringify({ detail: code }), { status }));
    await lookUp(user);
    expect((await screen.findByRole("alert")).textContent).toContain(words);
    expect(screen.queryByRole("region", { name: "Where It Was Found" })).toBeNull();
    valueGone();
  });

  it("says what is searched, keeps autocomplete off and lists past lookups", async () => {
    show(ANSWER({}));
    const past = await screen.findByRole("region", { name: "Past Lookups" });
    await waitFor(() => expect(within(past).getAllByRole("row")).toHaveLength(2));
    expect(within(past).getAllByRole("row")[1].textContent).toContain("priyaEmail address2");
    expect(screen.getByText(/Searches scheduled sources and upload scans still holding their files/)).toBeTruthy();
    expect(screen.queryByText(/Uploads are not searched/)).toBeNull();
    expect(screen.getByRole("textbox", { name: "Value" }).getAttribute("autocomplete")).toBe("off");
    expect(screen.getByRole("button", { name: /Search/ }).hasAttribute("disabled")).toBe(true);
  });

  it("tells a viewer the lookup is an admin's", async () => {
    show(ANSWER({}), "viewer");
    expect(await screen.findByText(/Looking up a person's data needs/)).toBeTruthy();
  });
});
