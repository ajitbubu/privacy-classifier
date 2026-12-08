// web W121: an object's elements, identified, confirmed (by a check or a reviewer) and tagged by
// the policy file; reviewers confirm, mark not sensitive (with a reason) and undo. Invented names only.
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { ElementRow, ObjectElements, Session } from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { mockFetch } from "../test/mockApi";
import { AsRole } from "../test/asRole";
import { ElementsDialog, type ElementsObject } from "./InventoryElements";

const PATH = "/v1/inventory/sources/HR%20Postgres/elements";
const OBJECT: ElementsObject = {
  key: "hr.people", name: "hr.people", object_type: "table", types: [], needs_action: 4, risk: "RESTRICTED",
  coverage: { worst: "complete", counts: { failed: 0, partial: 0, metadata_only: 0, sampled: 0, complete: 1 },
              sample: null, not_fully_read: false },
  records: 1_200, messages: null, size_bytes: null, newest_ms: Date.now(),
};

function row(path: string, entity: string, name: string, values: number, extra: Partial<ElementRow> = {}): ElementRow {
  return { path, entity, name, category: "pi", values, unverified: false, confirmed: null, tag: null, review: null,
           new_since_rejected: false, ...extra };
}

const ROWS = [
  row("people/pan", "IN_PAN", "PAN", 3, { confirmed: "check", tag: "redact" }),
  row("people/email", "EMAIL", "Email address", 2, { confirmed: "reviewer", tag: "mask",
      review: { decision: "confirmed", reason: null, by: "ravi", at_ms: 1 } }),
  row("people/phone", "PHONE", "Phone number", 1),
  row("people/name", "PERSON", "Person", 0, { review: { decision: "rejected", reason: "Team names", by: "asha", at_ms: 1 } }),
];

function answer(extra: Partial<ObjectElements> = {}): ObjectElements {
  return { object: { key: "hr.people", name: "hr.people", object_type: "table", shape: "structured" },
           source: { name: "HR Postgres", kind: "sql", policy_source_type: "sql" },
           figures: { detected: 6, identified: 3, confirmed: 2, confirmed_by_check: 1, confirmed_by_reviewer: 1,
                      rejected: 1, tagged: 2 },
           policy: { status: "set" }, elements: ROWS, ...extra };
}

function open(role: Session["role"] = "reviewer", object: ElementsObject = OBJECT) {
  return render(
    <AsRole role={role}><MemoryRouter><AnnouncerProvider>
      <ElementsDialog object={object} system="HR Postgres" sourceId="id-hr" onClose={() => {}} />
    </AnnouncerProvider></MemoryRouter></AsRole>);
}

const puts = (fetchMock: ReturnType<typeof mockFetch>) => fetchMock.mock.calls
  .filter((c) => (c[1] as RequestInit | undefined)?.method === "PUT")
  .map((c) => JSON.parse(String((c[1] as RequestInit).body)));

afterEach(() => vi.unstubAllGlobals());

describe("ElementsDialog (web W121)", () => {
  it("explains SAP best-effort consistency and missing record keys", async () => {
    const fetchMock = mockFetch({ [`GET ${PATH}`]: answer() });
    open("viewer", { ...OBJECT, sap_read: { product: "s4hana_odata_v2", contract_version: "1", mode: "full",
      consistency: "best_effort", resumable: true, resume_key_required: true,
      checkpoint_available: true, records_without_identity: 2 } });
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("without a shared source snapshot");
    expect(dialog.textContent).toContain("SAP connector contract v1");
    expect(dialog.textContent).toContain("An encrypted resume checkpoint is stored for this SAP object");
    expect(dialog.textContent).toContain("2 records could not be linked to a stable source key");
    expect(fetchMock).toHaveBeenCalled();
  });

  it("explains when SAP resume requires a checkpoint key that is not configured", async () => {
    mockFetch({ [`GET ${PATH}`]: answer() });
    open("viewer", { ...OBJECT, sap_read: { product: "s4hana_odata_v2", mode: "full",
      consistency: "best_effort", resumable: true, resume_key_required: true,
      checkpoint_available: false } });
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain(
      "Resuming this SAP read requires a configured checkpoint key; no checkpoint is currently stored for this object",
    );
  });

  it("shows the four figures, how each element was confirmed and its tag", async () => {
    const fetchMock = mockFetch({ [`GET ${PATH}`]: answer() });
    open("viewer");
    const table = await screen.findByRole("table", { name: "Elements in hr.people" });
    expect(String(fetchMock.mock.calls[0][0])).toBe(`/api${PATH}?object=hr.people`);
    const dialog = screen.getByRole("dialog");
    expect(dialog.textContent).toContain("Detected6Values found");
    expect(dialog.textContent).toContain("Identified31 marked not sensitive");
    // web W133: a drop only between figures counting elements
    expect(dialog.textContent).toContain("Confirmed2\u22121 from identified1 by a check · 1 by a reviewer");
    expect(dialog.textContent).toContain("Tagged2All confirmed");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent))
      .toEqual(["Column or field", "Category", "Values", "Confirmed", "Tag"]);
    expect(within(table).getAllByRole("row").slice(1).map((r) => r.textContent)).toEqual([
      "people/panIN_PANPANPI3By a checkRedact",
      "people/emailEMAILEmail addressPI2By a reviewer · raviMask",
      "people/phonePHONEPhone numberPI1Not yet—",
      "people/namePERSONPersonPI0Not sensitive · by asha: “Team names”—",
    ]);
    expect(dialog.textContent).toContain("3 elements found · 1 marked not sensitive");
    expect(within(dialog).queryByRole("button", { name: /^(Confirm|Mark|Undo) / })).toBeNull();
  });

  it("says when no policy file is set, and shows a broken one as an error, never zero tags", async () => {
    mockFetch({ [`GET ${PATH}`]: answer({ policy: { status: "not_set" }, figures: { ...answer().figures, tagged: null } }) });
    const { unmount } = open();
    expect(await screen.findByText("No policy file set")).toBeTruthy();
    unmount();
    mockFetch({ [`GET ${PATH}`]: answer({ policy: { status: "error", code: "policy_invalid" },
                                          figures: { ...answer().figures, tagged: null } }) });
    open();
    expect(await screen.findByText("Policy file can't be used (policy_invalid)")).toBeTruthy();
    expect(screen.getByRole("dialog").textContent).not.toContain("Tagged0");
  });

  it("puts the status on the title's line and says what each figure counts (web W133)", async () => {
    mockFetch({ [`GET ${PATH}`]: answer() });
    open("viewer");
    await screen.findByRole("table", { name: "Elements in hr.people" });
    const dialog = screen.getByRole("dialog", { name: "hr.people" });
    expect(within(dialog).getByText("Discovered")).toBeTruthy();
    for (const label of ["Detected", "Identified", "Confirmed", "Tagged"]) {
      expect(within(dialog).getByRole("button", { name: new RegExp(`^About ${label}: `) })).toBeTruthy();
    }
    // a policy file set: every confirmed element is tagged, so no banner
    expect(within(dialog).queryByRole("note")).toBeNull();
    // web W134: the object's reports from the footer
    expect(within(dialog).getByRole("button", { name: "Summary Report" })).toBeTruthy();
    expect(within(dialog).getByRole("button", { name: "Detailed Report" })).toBeTruthy();
  });

  it("says when confirmed elements have no tag and opens Policies (web W133)", async () => {
    mockFetch({ [`GET ${PATH}`]: answer({ policy: { status: "not_set" }, figures: { ...answer().figures, tagged: null } }) });
    const { unmount } = open("viewer");
    const note = await screen.findByRole("note");
    expect(note.textContent).toBe("2 confirmed elements have no tag yet. A tag is the policy file's action for a data type, and no policy file is set.Open Policies");
    expect(within(note).getByRole("link", { name: "Open Policies" }).getAttribute("href")).toBe("/policies");
    unmount();
    mockFetch({ [`GET ${PATH}`]: answer({ policy: { status: "error", code: "policy_invalid" },
                                          figures: { ...answer().figures, confirmed: 1, tagged: null } }) });
    const second = open("viewer");
    expect((await screen.findByRole("note")).textContent).toContain(
      "1 confirmed element has no tag yet. A tag is the policy file's action for a data type, and the policy file can't be used (policy_invalid).");
    second.unmount();
    // nothing confirmed: nothing untagged to say
    mockFetch({ [`GET ${PATH}`]: answer({ policy: { status: "not_set" }, figures: { ...answer().figures, confirmed: 0, tagged: null } }) });
    open("viewer");
    await screen.findByRole("table", { name: "Elements in hr.people" });
    expect(screen.queryByRole("note")).toBeNull();
  });

  it("lets a reviewer confirm an element and undo a review", async () => {
    const fetchMock = mockFetch({ [`GET ${PATH}`]: answer(), [`PUT ${PATH}/review`]: { decision: "confirmed" } });
    open();
    await userEvent.click(await screen.findByRole("button", { name: "Confirm people/phone (Phone number)" }));
    await userEvent.click(screen.getByRole("button", { name: "Undo the review of people/name (Person)" }));
    await waitFor(() => expect(puts(fetchMock)).toEqual([
      { object: "hr.people", path: "people/phone", entity: "PHONE", decision: "confirmed" },
      { object: "hr.people", path: "people/name", entity: "PERSON", decision: "none" }]));
    // a check already confirmed the PAN: no Confirm; a rejected element with no new value: Undo only
    expect(screen.queryByRole("button", { name: "Confirm people/pan (PAN)" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Mark people/name (Person) not sensitive" })).toBeNull();
  });

  it("asks a reviewer why before marking an element not sensitive", async () => {
    const fetchMock = mockFetch({ [`GET ${PATH}`]: answer(), [`PUT ${PATH}/review`]: { decision: "rejected" } });
    open();
    await userEvent.click(await screen.findByRole("button", { name: "Mark people/phone (Phone number) not sensitive" }));
    const form = screen.getByRole("form", { name: "Mark people/phone (Phone number) not sensitive" });
    await userEvent.click(within(form).getByRole("button", { name: "Mark Not Sensitive" }));
    expect(within(form).getByRole("alert").textContent).toBe("Say why it isn't personal data.");
    expect(puts(fetchMock)).toEqual([]);
    await userEvent.type(within(form).getByLabelText("Why people/phone (Phone number) isn't personal data"), "Switchboard numbers");
    await userEvent.click(within(form).getByRole("button", { name: "Mark Not Sensitive" }));
    await waitFor(() => expect(puts(fetchMock)).toEqual([
      { object: "hr.people", path: "people/phone", entity: "PHONE", decision: "rejected", reason: "Switchboard numbers" }]));
    await waitFor(() => expect(screen.queryByRole("form")).toBeNull());
  });

  it("shows values found after a rejection, which can be marked again", async () => {
    mockFetch({ [`GET ${PATH}`]: answer({ elements: [row("people/name", "PERSON", "Person", 2, {
      new_since_rejected: true, review: { decision: "rejected", reason: "Team names", by: "asha", at_ms: 1 } })] }) });
    open();
    expect(await screen.findByText("New values since rejected")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Mark people/name (Person) not sensitive" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Undo the review of people/name (Person)" })).toBeTruthy();
  });

  it("explains a refused review", async () => {
    mockFetch({ [`GET ${PATH}`]: answer(),
                [`PUT ${PATH}/review`]: () => new Response(JSON.stringify({ detail: "element_review_conflict" }), { status: 409 }) });
    open();
    await userEvent.click(await screen.findByRole("button", { name: "Confirm people/phone (Phone number)" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Someone else reviewed this element at the same moment.");
  });

  it("says when the object is gone", async () => {
    mockFetch({ [`GET ${PATH}`]: () => new Response(JSON.stringify({ detail: "object_not_found" }), { status: 404 }) });
    open();
    expect((await screen.findByRole("alert")).textContent).toContain("This object isn't in the source's latest read.");
  });
});
