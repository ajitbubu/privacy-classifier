import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { Receipt } from "../api/types";
import { mockFetch } from "../test/mockApi";
import { ReceiptPanel } from "./ReceiptPanel";

afterEach(() => vi.unstubAllGlobals());

const URL_ = "GET /v1/upload-scans/s1/redactions/files/f1/receipt";
const BASE: Receipt = {
  scan_name: "Q3 records", files_deleted: false, file: { id: "f1", name: "a.txt", ordinal: 1 },
  run: { id: "r1", state: "completed", approved_by: "alex", approved_ms: Date.UTC(2026, 10, 13, 10), started_ms: null,
         finished_ms: Date.UTC(2026, 10, 13, 11) },
  status: "verified", statement: "The re-scan of the copy found no approved value left and no new detection.",
  reason_code: null, reason: null, counts_kind: "written",
  counts: [{ entity: "EMAIL", name: "Email address", count: 3 }, { entity: "PHONE", name: "Phone number", count: 1 }],
  leftovers: [],
  versions: { detection: { policy_version: "2026.11", model_reference: "gliner2@abc" },
              verification: { policy_version: "2026.11", normalization_version: 3 } },
};

const open = (receipt: unknown) => {
  const fetchMock = mockFetch({ [URL_]: receipt });
  render(<ReceiptPanel scanId="s1" fileId="f1" fileName="a.txt" onClose={() => {}} />);
  return fetchMock;
};

// web W55 (redesign E2): one receipt per real status; never a value
describe("ReceiptPanel", () => {
  it("shows a verified copy's written counts, approval and versions, in neutral words", async () => {
    open(BASE);
    const dialog = await screen.findByRole("dialog", { name: "Verification Receipt" });
    await waitFor(() => expect(dialog.textContent).toContain("Written, by Data Type"));
    const statement = dialog.querySelector(".receipt-statement")!;
    expect(statement.textContent).toBe(BASE.statement);
    expect(statement.textContent).not.toMatch(/clean|safe/i);  // K10
    const counts = within(dialog).getAllByRole("table")[0];
    expect(within(counts).getAllByRole("row").slice(1).map((r) => r.textContent)).toEqual(["Email address3", "Phone number1"]);
    expect(dialog.textContent).toContain("by alex");
    expect(dialog.textContent).toContain("Policy 2026.11 · Model gliner2@abc");
    expect(dialog.textContent).toContain("Policy 2026.11 · Normalization 3");
    expect(dialog.textContent).toContain("does not make the copy compliant, anonymous or safe to share");
  });

  it("says counts were not recorded for a copy written before receipts kept them", async () => {
    open({ ...BASE, counts: null, counts_kind: null, versions: { detection: null, verification: null } });
    expect(await screen.findByText(/Counts not recorded/)).toBeTruthy();
    expect(screen.getAllByText("Not recorded")).toHaveLength(2);
  });

  it("lists what was left on a copy not written, counts as approved, and the places not listed", async () => {
    open({ ...BASE, status: "not_redacted", statement: "Not written: the re-scan found values left.", counts_kind: "approved",
      leftovers: [{ code: "approved_value_left", label: "Approved value still in the copy", entity: "EMAIL",
                    name: "Email address", place: "line 4", count: 2 },
                  { code: "residuals_not_listed", label: "More places, not listed", entity: null, name: null, place: null, count: 5 }] });
    const dialog = await screen.findByRole("dialog");
    await waitFor(() => expect(dialog.textContent).toContain("Approved for Redaction, by Data Type"));
    const left = within(dialog).getByRole("heading", { name: "Left After Verification" }).closest("section")!;
    expect(within(left).getAllByRole("row").slice(1).map((r) => r.textContent)).toEqual([
      "Approved value still in the copyEmail addressline 42", "More places, not listed—More places5"]);
  });

  it("gives a failed copy's reason", async () => {
    open({ ...BASE, status: "failed", statement: "Nothing was written.", counts_kind: "approved",
           reason_code: "writer_failed", reason: "The redacted copy couldn't be written" });
    expect(await screen.findByText("The redacted copy couldn't be written")).toBeTruthy();
    expect(screen.getByText("Nothing was written.")).toBeTruthy();
  });

  it("downloads the JSON already fetched (one recorded fetch) and links the PDF", async () => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:r"), revokeObjectURL: vi.fn() }));
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const fetchMock = open(BASE);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /Download JSON/ }));
    expect(click).toHaveBeenCalledOnce();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("link", { name: /Download PDF/ }).getAttribute("href"))
      .toBe("/api/v1/upload-scans/s1/redactions/files/f1/receipt.pdf");
    click.mockRestore();
  });

  it("says why when the API refuses it", async () => {
    open(new Response(JSON.stringify({ detail: "role_required" }), { status: 403 }));
    expect((await screen.findByRole("alert")).textContent).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Download JSON/ })).toBeNull();
  });
});
