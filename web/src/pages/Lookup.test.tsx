import { render, screen, waitFor, within } from "@testing-library/react";
import { StrictMode } from "react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { PersonPlaceSource, PersonPlaceUpload, PersonResult } from "../api/types";
import { AsRole } from "../test/asRole";
import { CATALOG } from "../test/catalog";
import { mockFetch } from "../test/mockApi";
import { Lookup } from "./Lookup";

afterEach(() => { vi.unstubAllGlobals(); window.sessionStorage.clear(); });

const EMAIL = "alex.morgan@example.com";
const PHONE = "+91 98765 43210";
const HISTORY = { lookups: [{ actor: "priya", entity: "EMAIL", matches: 2, looked_up_ms: Date.UTC(2026, 10, 27, 9) }] };
const SOURCE = (over: Partial<PersonPlaceSource>): PersonPlaceSource => ({ kind: "source", source: "Finance share", asset_id: "a1", locator: "f***/i****.pdf",
  coverage: "full", matched: ["EMAIL"], finding_ids: ["fd1"], status: "current", suppressed: false,
  also_found: [], ...over });
const UPLOAD = (over: Partial<PersonPlaceUpload>): PersonPlaceUpload => ({ kind: "upload", scan_id: "s1", scan: "Q3 records", file_id: "f1",
  file: "file-0.txt", matched: ["EMAIL"], places: 2, also_found: [], ...over });

function Where() {
  const { pathname, search } = useLocation();
  return <p data-testid="where">{pathname + search}</p>;
}

const ANSWER = (over: Partial<PersonResult>): PersonResult => ({
  identifiers: [{ entity: "EMAIL", sources: 0, upload_files: 0 }], places: [],
  summary: { sources: 0, source_places: 0, upload_scans: 0, upload_files: 0, data_types: [] },
  awaiting_rescan: [], uploads_awaiting_rescan: [], ...over });

function show(answer: unknown, role: "admin" | "viewer" = "admin") {
  const fetchMock = mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/lookups": HISTORY,
                                "POST /v1/lookup/person": answer });
  // StrictMode, as the app runs in development: it mounts twice (an answer was once dropped)
  render(<StrictMode><AsRole role={role}><MemoryRouter initialEntries={["/lookup"]}><Routes>
    <Route path="/lookup" element={<><Lookup /><Where /></>} />
  </Routes></MemoryRouter></AsRole></StrictMode>);
  return { fetchMock, user: userEvent.setup() };
}

async function choose(user: ReturnType<typeof userEvent.setup>, n: number, type: string, value: string) {
  const group = await screen.findByRole("group", { name: `Data type ${n}` });
  await waitFor(() => expect(within(group).getByRole("button")).toBeTruthy());
  await user.click(within(group).getByRole("button"));
  await user.click(within(group).getByRole("option", { name: type }));
  await user.type(screen.getByRole("textbox", { name: `Value ${n}` }), value);
}

async function lookUp(user: ReturnType<typeof userEvent.setup>, both = false) {
  await choose(user, 1, "Email address", EMAIL);
  if (both) {
    await user.click(screen.getByRole("button", { name: /Add Identifier/ }));
    await choose(user, 2, "Phone number", PHONE);
  }
  await user.click(screen.getByRole("button", { name: /Find This Person/ }));
}

/** No value anywhere after the lookup: not in a field, the page, the address or storage. */
function valuesGone() {
  for (const box of screen.getAllByRole("textbox", { name: /^Value / })) {
    expect((box as HTMLInputElement).value).toBe("");
  }
  for (const value of [EMAIL, PHONE]) {
    expect(document.body.textContent).not.toContain(value);
    expect(JSON.stringify({ ...window.sessionStorage })).not.toContain(value);
  }
  expect(screen.getByTestId("where").textContent).toBe("/lookup");
}

// web W56 (redesign E3, R6), web W112: admins; one person by several identifiers, answered by place;
// values in the body only, cleared after every outcome; uploads and sources counted apart
describe("Person Lookup", () => {
  it("finds one person by several identifiers and answers by place, held places first", async () => {
    const { fetchMock, user } = show(ANSWER({
      identifiers: [{ entity: "EMAIL", sources: 2, upload_files: 1 }, { entity: "PHONE", sources: 0, upload_files: 0 }],
      places: [
        SOURCE({ asset_id: "old", source: "HR share", status: "not_detected" }),
        SOURCE({ matched: ["EMAIL", "PHONE"], also_found: ["BANK_ACCOUNT"] }),
        UPLOAD({}),
      ],
      summary: { sources: 1, source_places: 1, upload_scans: 1, upload_files: 1, data_types: ["BANK_ACCOUNT", "EMAIL", "PHONE"] },
    }));
    await lookUp(user, true);
    const where = await screen.findByRole("region", { name: "2 · Where Their Data Is" });
    expect(where.textContent).toMatch(/Sources1Places in Sources1Upload Files1Data Types There3/);
    expect(within(where).getByRole("list", { name: "Each identifier" }).textContent)
      .toBe("Email address: 2 places in sources, 1 upload filePhone number: no match");
    expect(within(where).getAllByRole("row").slice(1).map((r) => r.textContent)).toEqual([
      "Finance shareConnected sourcef***/i****.pdfEmail addressPhone numberBank account numberFound in the latest runReview Findings",
      "Q3 recordsUpload scanfile-0.txt · 2 placesEmail addressNothing elseIn the scan's resultsReview and Redact",
      "HR shareConnected sourcef***/i****.pdfEmail addressNothing elseNot found in the latest runReview Findings"]);
    expect(within(where).getByRole("link", { name: "Review and Redact" }).getAttribute("href"))
      .toBe("/scans/s1/detections?file=f1");
    expect(within(where).getAllByRole("link", { name: "Review Findings" })[0].getAttribute("href"))
      .toBe("/findings?scope=sources&source=Finance%20share");
    expect(where.textContent).toContain("they may not be this person's");
    expect(screen.getByRole("region", { name: "3 · Act on the Request" })).toBeTruthy();
    const [, init] = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/v1/lookup/person"))!;
    expect(JSON.parse(init!.body as string)).toEqual({ identifiers: [
      { entity: "EMAIL", value: EMAIL }, { entity: "PHONE", value: PHONE }] });
    expect(fetchMock.mock.calls.every(([u]) => !String(u).includes("example") && !String(u).includes("98765"))).toBe(true);
    valuesGone();
  });

  it("says no match is not absence, and names what awaits a rescan", async () => {
    const { user } = show(ANSWER({ awaiting_rescan: ["Finance share"],
                                   uploads_awaiting_rescan: [{ scan_id: "s9", scan: "May intake" }] }));
    await lookUp(user);
    const where = await screen.findByRole("region", { name: "2 · Where Their Data Is" });
    expect(where.textContent).toContain("Email address: no match");
    expect(where.textContent).toContain("No match does not mean their data isn't held");
    const notes = within(where).getAllByRole("status").map((n) => n.textContent);
    expect(notes[0]).toContain("awaiting a rescan: Finance share");
    expect(notes[1]).toContain("scanned under older rules: May intake");
    expect(screen.queryByRole("region", { name: "3 · Act on the Request" })).toBeNull();
    valuesGone();
  });

  it.each([
    [422, "unknown_data_type", "That data type can't be looked up."],
    [503, "hmac_key_unavailable", "fingerprint key isn't loaded"],
    [403, "named_actor_required", "Lookups need your own sign-in, not a shared key."],
  ])("explains a %i %s and still clears every value", async (status, code, words) => {
    const { user } = show(new Response(JSON.stringify({ detail: code }), { status }));
    await lookUp(user, true);
    expect((await screen.findByRole("alert")).textContent).toContain(words);
    expect(screen.queryByRole("region", { name: "2 · Where Their Data Is" })).toBeNull();
    valuesGone();
  });

  it("adds and removes identifiers, up to ten, and waits until each is filled", async () => {
    const { user } = show(ANSWER({}));
    await screen.findByRole("group", { name: "Data type 1" });
    const find = () => screen.getByRole("button", { name: /Find This Person/ });
    expect(find().hasAttribute("disabled")).toBe(true);
    expect(screen.queryByRole("button", { name: "Remove identifier 1" })).toBeNull();
    for (let i = 0; i < 9; i++) await user.click(screen.getByRole("button", { name: /Add Identifier/ }));
    expect(screen.getAllByRole("textbox", { name: /^Value / })).toHaveLength(10);
    expect(screen.getByRole("button", { name: /Add Identifier/ }).hasAttribute("disabled")).toBe(true);
    await user.click(screen.getByRole("button", { name: "Remove identifier 10" }));
    expect(screen.getAllByRole("textbox", { name: /^Value / })).toHaveLength(9);
    expect(screen.getByRole("textbox", { name: "Value 1" }).getAttribute("autocomplete")).toBe("off");
  }, 20_000);  // ten rows of clicks: slow on a busy machine

  it("says what is searched and lists past lookups", async () => {
    show(ANSWER({}));
    const past = await screen.findByRole("region", { name: "Past Lookups" });
    await waitFor(() => expect(within(past).getAllByRole("row")).toHaveLength(2));
    expect(within(past).getAllByRole("row")[1].textContent).toContain("priyaEmail address2");
    expect(screen.getByText(/Searches scheduled sources and upload scans still holding their files/)).toBeTruthy();
  });

  it("tells a viewer the lookup is an admin's", async () => {
    show(ANSWER({}), "viewer");
    expect(await screen.findByText(/Looking up a person's data needs/)).toBeTruthy();
  });
});
