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

// web W56 (redesign E3, R6): admins; the value in the body only, cleared after every outcome
describe("Person Lookup", () => {
  it("says where the value was found, current first, then clears it everywhere", async () => {
    const { fetchMock, user } = show({ entity: "EMAIL", awaiting_rescan: [], matches: [
      MATCH({ finding_id: "old", status: "not_detected", source: "HR share" }),
      MATCH({ finding_id: "fd1" }), MATCH({ finding_id: "fd2", structural_path: "customers/*/email", source: "CRM" }),
      MATCH({ finding_id: "fp", suppressed: true })] });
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
    const { user } = show({ entity: "EMAIL", matches: [], awaiting_rescan: ["Finance share"] });
    await lookUp(user);
    const where = await screen.findByRole("region", { name: "Where It Was Found" });
    expect(where.textContent).toContain("Email address: no match in scheduled sources.");
    expect(where.textContent).toContain("No match does not mean it isn't held");
    expect(within(where).getByRole("status").textContent).toContain("awaiting a rescan: Finance share");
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

  it("says uploads are not searched, keeps autocomplete off and lists past lookups", async () => {
    show({ entity: "EMAIL", matches: [], awaiting_rescan: [] });
    const past = await screen.findByRole("region", { name: "Past Lookups" });
    await waitFor(() => expect(within(past).getAllByRole("row")).toHaveLength(2));
    expect(within(past).getAllByRole("row")[1].textContent).toContain("priyaEmail address2");
    expect(screen.getByText(/Uploads are not searched/)).toBeTruthy();
    expect(screen.getByRole("textbox", { name: "Value" }).getAttribute("autocomplete")).toBe("off");
    expect(screen.getByRole("button", { name: /Search/ }).hasAttribute("disabled")).toBe(true);
  });

  it("tells a viewer the lookup is an admin's", async () => {
    show({ entity: "EMAIL", matches: [], awaiting_rescan: [] }, "viewer");
    expect(await screen.findByText(/Looking up a person's data needs/)).toBeTruthy();
  });
});
