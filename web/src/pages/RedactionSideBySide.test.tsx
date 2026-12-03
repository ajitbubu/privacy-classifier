import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { FileDocument, Scan } from "../api/types";
import { mockFetch } from "../test/mockApi";
import { RedactionSideBySide } from "./RedactionSideBySide";

afterEach(() => { vi.unstubAllGlobals(); });

const SCAN = { id: "s1", name: "Form review", state: "completed", files_state: "present", files_total: 1,
  config: { pack: "GDPR", style: "label" },
  files: [{ id: "f2", name: "form.pdf", findings_count: 2 }] } as unknown as Scan;
const TEXT = "Full name: Asha Verma\nServices: Debit card";
const SHAPED = "XXXX XXXX: XXXX XXXXX\nXXXXXXXX: XXXXX XXXX";
const span = (extra: object) => ({ detectors: ["gliner2/2.1.0"], validation: "model_candidate", category: "pi",
  needs_review: false, reason: null, where: "Page 1 · form fields", ...extra });
const SPANS = [
  span({ occurrence_id: "o1", start: 11, end: 21, entity: "PERSON", type_name: "Person", score: 0.94,
         decision: "redact", style: "label", after: "[PERSON]" }),
  span({ occurrence_id: "o2", start: 32, end: 42, entity: "PAYMENT_CARD", type_name: "Payment card number",
         category: "pfi", score: 0.58, decision: "keep", style: null, after: null, needs_review: true }),
];
// What the writer redacts (the server merges these): Person; the kept card is not one.
const REDACTIONS = [{ start: 11, end: 21, entity: "PERSON", after: "[PERSON]", occurrence_ids: ["o1"] }];
const doc = (original: boolean, output = "text") => ({ file_id: "f2", name: "form.pdf", original, unplaced: [],
  unavailable_reason: null,
  sections: [{ locus: "pdf/page/1/form", where: "Page 1 · form fields", text: original ? TEXT : SHAPED, spans: SPANS, output,
               redactions: REDACTIONS }] }) as unknown as FileDocument;

function show(onSet = vi.fn(), readOnly = false) {
  render(<RedactionSideBySide scan={SCAN} style="label" version={0} readOnly={readOnly} canSeeOriginal={!readOnly}
                              onSet={onSet} />);
  return onSet;
}

// web W34 (K21)
describe("Redaction job, side by side", () => {
  it("shows what the copy will contain next to the original, and the selected detection's detail", async () => {
    mockFetch({ "GET /v1/upload-scans/s1/files/f2/document": () => doc(false) });
    show();
    const redacted = (await screen.findByRole("heading", { name: "After · Exactly As It Will Be Written" })).closest("section")!;
    expect(redacted.textContent).toContain("XXXX XXXX: [PERSON]");
    expect(redacted.textContent).toContain("XXXXX XXXX");  // kept: unchanged (as shapes until shown)
    const detail = screen.getByRole("complementary");
    // The detection that needs review is selected first.
    expect(within(detail).getByRole("heading", { name: "Payment card number" })).toBeTruthy();
    expect(detail.textContent).toContain("58%");
    expect(detail.textContent).toContain("Unchanged (kept)");
    expect(detail.textContent).toContain("wasn't sure");
    expect(document.body.textContent).not.toContain("Asha");
  });

  it("asks for the original once, and keeps it while decisions change", async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch({ "GET /v1/upload-scans/s1/files/f2/document": () => doc(false) });
    show();
    await screen.findByRole("heading", { name: "After · Exactly As It Will Be Written" });
    fetchMock.mockImplementation(async (url: string) =>
      new Response(JSON.stringify(doc(String(url).includes("original=true"))), { status: 200 }));
    await user.click(screen.getByRole("button", { name: /Show Original/ }));
    const original = screen.getByRole("heading", { name: "Before · What We Found" }).closest("section")!;
    await waitFor(() => expect(original.textContent).toContain("Full name: Asha Verma"));
    const redacted = screen.getByRole("heading", { name: "After · Exactly As It Will Be Written" }).closest("section")!;
    expect(redacted.textContent).toContain("Full name: [PERSON]");
    expect(redacted.textContent).toContain("Debit card");  // kept, so the copy keeps it
    expect(fetchMock.mock.calls.filter(([u]) => String(u).includes("original=true"))).toHaveLength(1);
    expect(String(fetchMock.mock.calls.at(-1)![0])).toContain("style=label");
  });

  it("redacts a kept detection, or keeps one with a reason", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/upload-scans/s1/files/f2/document": () => doc(false) });
    const onSet = show();
    const detail = await screen.findByRole("complementary");
    await user.click(within(detail).getByRole("button", { name: "Redact" }));
    expect(onSet).toHaveBeenCalledWith("o2", { decision: "redact" });

    await user.click(screen.getByRole("button", { name: "Person, written as [PERSON]" }));
    await user.click(within(detail).getByRole("button", { name: "Keep…" }));
    await user.type(within(detail).getByLabelText(/Reason for keeping/), "Public figure");
    await user.click(within(detail).getByRole("button", { name: "Save" }));
    expect(onSet).toHaveBeenCalledWith("o1", { decision: "keep", reason: "Public figure" });
  });

  // web W34: a PDF copy is page images (black boxes) and leaves its form fields out
  it("shows a PDF's black boxes and left-out form fields as the copy has them", async () => {
    mockFetch({ "GET /v1/upload-scans/s1/files/f2/document": () => ({
      ...doc(false), sections: [
        { locus: "pdf/page/1", where: "Page 1 · page text", text: SHAPED, spans: SPANS, output: "boxes",
          redactions: [{ ...REDACTIONS[0], after: "█".repeat(10) }] },
        { locus: "pdf/page/1/form", where: "Page 1 · form fields", text: SHAPED, spans: SPANS, output: "removed", redactions: [] }] }) });
    show();
    const redacted = (await screen.findByRole("heading", { name: "After · Exactly As It Will Be Written" })).closest("section")!;
    expect(within(redacted).getByRole("button", { name: "Person, covered by a black box" })).toBeTruthy();
    expect(redacted.textContent).not.toContain("[PERSON]");
    expect(redacted.textContent).toContain("Left out of the copy");
    expect(redacted.textContent).toContain("every redacted value is a black box");
  });

  // Review of PR #9: the redacted side is what the writer writes: a redacted detection inside
  // a kept one is redacted (the server's merged redactions), and unplaced ones are listed
  it("redacts what the writer redacts, inside a kept detection too, and lists unplaced ones", async () => {
    const user = userEvent.setup();
    const outer = { ...SPANS[0], occurrence_id: "outer", decision: "keep", style: null, after: null };
    const inner = { ...SPANS[0], occurrence_id: "inner", start: 11, end: 15, entity: "FIRST_NAME",
                    type_name: "First name", after: "[FIRST NAME]" };
    const lost = { ...SPANS[0], occurrence_id: "lost", locus: "pdf/page/2", where: "Page 2 · page text", type_name: "Email address" };
    mockFetch({ "GET /v1/upload-scans/s1/files/f2/document": () => ({ ...doc(false), unplaced: [lost],
      sections: [{ locus: "pdf/page/1/form", where: "Page 1 · form fields", text: SHAPED, spans: [outer, inner], output: "text",
                   redactions: [{ start: 11, end: 15, entity: "FIRST_NAME", after: "[FIRST NAME]",
                                  occurrence_ids: ["inner"] }] }] }) });
    show();
    const redacted = (await screen.findByRole("heading", { name: "After · Exactly As It Will Be Written" })).closest("section")!;
    expect(redacted.textContent).toContain("XXXX XXXX: [FIRST NAME] XXXXX");
    const list = screen.getByRole("heading", { name: /Not Shown in the Text \(1\)/ }).closest("section")!;
    await user.click(within(list).getByRole("button", { name: "Email address" }));
    const detail = screen.getByRole("complementary");
    expect(within(detail).getByRole("heading", { name: "Email address" })).toBeTruthy();
    expect(detail.textContent).toContain("Not shown in the text");
  });

  // web W38: line for line; a value over a line break is written once; form fields left out
  // of a PDF copy say so once, beside all of their lines
  it("lays the original and the copy out row for row", async () => {
    const twoLines = "Name: Asha\nVerma\nCity: Pune";  // the Person runs over the line break
    const shaped = twoLines.replace(/[A-Za-z]/g, "X");
    const person = { ...SPANS[0], start: 6, end: 16 };
    mockFetch({ "GET /v1/upload-scans/s1/files/f2/document": () => ({ ...doc(false), sections: [
      { locus: "text", where: "Text", text: shaped, spans: [person], output: "text",
        redactions: [{ start: 6, end: 16, entity: "PERSON", after: "[PERSON]", occurrence_ids: ["o1"] }] },
      { locus: "pdf/page/1/form", where: "Page 1 · form fields", text: shaped, spans: [], output: "removed", redactions: [] }] }) });
    show();
    const redacted = (await screen.findByRole("heading", { name: "After · Exactly As It Will Be Written" })).closest("section")!;
    const original = screen.getByRole("heading", { name: "Before · What We Found" }).closest("section")!;
    const cells = (side: Element) => [...side.querySelectorAll<HTMLElement>(".sbs-line")]
      .map((cell) => [cell.style.getPropertyValue("--r"), cell.textContent]);
    expect(cells(original).map(([row]) => row)).toEqual(["4", "5", "6", "8", "9", "10"]);
    expect(cells(redacted)).toEqual([
      ["4", "XXXX: [PERSON]"], ["5", ""], ["6", "XXXX: XXXX"],
      ["8 / span 3", expect.stringContaining("Left out of the copy")]]);
    expect(within(redacted).getAllByRole("button", { name: /Person, written as/ })).toHaveLength(1);
  });

  it("gives a viewer no original and no decisions", async () => {
    mockFetch({ "GET /v1/upload-scans/s1/files/f2/document": () => doc(false) });
    show(vi.fn(), true);
    const detail = await screen.findByRole("complementary");
    expect(screen.queryByRole("button", { name: /Show Original/ })).toBeNull();
    expect(within(detail).queryByRole("button", { name: /Redact|Keep/ })).toBeNull();
  });
  // web W40, W94 (K21 departure): a reviewer's PDF opens as its page, before and after; deciding
  // from it works as before
  it("opens a reviewer's PDF as its page, with the detail and decisions beside it", async () => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:p"), revokeObjectURL: vi.fn() }));
    const page = { file_id: "f2", name: "form.pdf", page: 1, pages: 1, method: "pdf_native", width: 10, height: 10,
      before: btoa("x"), after: btoa("x"), after_reason: null, unavailable_reason: null,
      detections: [{ ...SPANS[0], shape: "XXXX XXXXX", rects: [[0.1, 0.1, 0.5, 0.2]] }],
      redactions: [{ entity: "PERSON", rects: [[0.1, 0.1, 0.5, 0.2]], occurrence_ids: ["o1"] }],
      unplaced: [{ ...SPANS[1], locus: "pdf/page/1/form" }] };
    const fetchMock = mockFetch({ "GET /v1/upload-scans/s1/files/f2/document": () => doc(false),
                                  "GET /v1/upload-scans/s1/files/f2/pages/1": page });
    const scan = { ...SCAN, files: [{ id: "f2", name: "form.pdf", extension: ".pdf", findings_count: 2 }] } as unknown as Scan;
    const onSet = vi.fn();
    render(<RedactionSideBySide scan={scan} style="label" version={0} readOnly={false} canSeeOriginal onSet={onSet} />);
    await userEvent.click(await screen.findByRole("button", { name: "Person 94%, to redact" }));
    expect(screen.getByText(/The page keeps its own text where it can/)).toBeTruthy();  // web W98
    expect(screen.getByText(/recorded on the scan's activity/)).toBeTruthy();
    const detail = screen.getByRole("complementary");
    expect(within(detail).getByRole("heading", { name: "Person" })).toBeTruthy();
    expect(detail.textContent).toContain("A black box over it, whatever the style");
    await userEvent.click(within(detail).getByRole("button", { name: "Keep…" }));
    // The form value is not on the page: listed and decided as before
    expect(screen.getByRole("heading", { name: "Not Shown in the Text (1)" })).toBeTruthy();
    expect(fetchMock.mock.calls.filter(([u]) => String(u).includes("/pages/"))).toHaveLength(1);
    await userEvent.click(screen.getByRole("button", { name: "Show as Text" }));
    expect(await screen.findByRole("heading", { name: "After · Exactly As It Will Be Written" })).toBeTruthy();
  });

  it("offers no page for a text file", async () => {
    mockFetch({ "GET /v1/upload-scans/s1/files/f2/document": () => doc(false) });
    const scan = { ...SCAN, files: [{ id: "f2", name: "notes.txt", extension: ".txt", findings_count: 2 }] } as unknown as Scan;
    render(<RedactionSideBySide scan={scan} style="label" version={0} readOnly={false} canSeeOriginal onSet={vi.fn()} />);
    await screen.findByRole("heading", { name: "After · Exactly As It Will Be Written" });
    expect(screen.queryByRole("button", { name: "Show the Page" })).toBeNull();
  });

  // web W95 (K1 departure): Show Values asks for the page with its values, outlined and labelled
  // above, never drawn over; Hide Values goes back to the masked page
  it("shows the page's values only when a reviewer asks", async () => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:p"), revokeObjectURL: vi.fn() }));
    const page = { file_id: "f2", name: "form.pdf", page: 1, pages: 1, method: "pdf_native", width: 10, height: 10,
      before: btoa("x"), after: btoa("x"), after_reason: null, unavailable_reason: null, unplaced: [],
      detections: [{ ...SPANS[0], shape: "XXXX XXXXX", rects: [[0.1, 0.1, 0.5, 0.2]] }],
      redactions: [{ entity: "PERSON", rects: [[0.1, 0.1, 0.5, 0.2]], occurrence_ids: ["o1"] }] };
    const fetchMock = mockFetch({ "GET /v1/upload-scans/s1/files/f2/document": () => doc(false),
                                  "GET /v1/upload-scans/s1/files/f2/pages/1": page });
    const scan = { ...SCAN, files: [{ id: "f2", name: "form.pdf", extension: ".pdf", findings_count: 2 }] } as unknown as Scan;
    const { container } = render(<RedactionSideBySide scan={scan} style="label" version={0} readOnly={false}
                                                       canSeeOriginal onSet={vi.fn()} />);
    const user = userEvent.setup();
    await screen.findByRole("button", { name: "Person 94%, to redact" });
    const asked = () => fetchMock.mock.calls.map(([u]) => String(u)).filter((u) => u.includes("/pages/1"));
    expect(asked().some((u) => u.includes("values=true"))).toBe(false);
    expect(container.querySelector(".pv-shape")?.textContent).toBe("XXXX XXXXX");
    await user.click(screen.getByRole("button", { name: "Show Values" }));
    await waitFor(() => expect(asked().filter((u) => u.includes("values=true"))).toHaveLength(1));
    await screen.findByRole("button", { name: "Hide Values" });
    expect(container.querySelector(".pv-sheet--values")).toBeTruthy();
    expect(container.querySelector(".pv-shape")).toBeNull();  // the value itself shows, outlined
    expect(container.querySelector(".pv-label")?.textContent).toContain("94%");
    expect(screen.getByText(/Values shown because you asked/)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Hide Values" }));
    await screen.findByRole("button", { name: "Show Values" });
    expect(container.querySelector(".pv-sheet--values")).toBeNull();
  });

  // web W45 (K6): in the redaction job too, a PDF's original is its page (W94: also after Show as Text)
  it("opens a PDF's page beside the copy when a reviewer shows the original", async () => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:p"), revokeObjectURL: vi.fn() }));
    const fetchMock = mockFetch({ "GET /v1/upload-scans/s1/files/f2/document": () => doc(false),
      "GET /v1/upload-scans/s1/files/f2/pages/1": { file_id: "f2", name: "form.pdf", page: 1, pages: 1, method: "pdf_native", width: 10, height: 10,
      before: btoa("x"), after: btoa("x"), after_reason: null, unplaced: [], unavailable_reason: null,
      detections: [], redactions: [] } });
    render(<RedactionSideBySide scan={{ ...SCAN, files: [{ id: "f2", name: "form.pdf", extension: ".pdf", findings_count: 2 }] } as Scan}
                                style="label" version={0} readOnly={false} canSeeOriginal onSet={vi.fn()} />);
    const pageCalls = () => fetchMock.mock.calls.filter(([u]) => String(u).includes("/files/f2/pages/1")).length;
    await waitFor(() => expect(pageCalls()).toBe(1));
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Show as Text" }));
    await user.click(await screen.findByRole("button", { name: /Show Original/ }));
    await waitFor(() => expect(pageCalls()).toBe(2));
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("original=true"))).toBe(false);
  });

  // web W94: the page opens by itself only for a reviewer; a viewer keeps the shapes
  it("never asks for a page for a viewer", async () => {
    const fetchMock = mockFetch({ "GET /v1/upload-scans/s1/files/f2/document": () => doc(false) });
    render(<RedactionSideBySide scan={{ ...SCAN, files: [{ id: "f2", name: "form.pdf", extension: ".pdf", findings_count: 2 }] } as Scan}
                                style="label" version={0} readOnly canSeeOriginal={false} onSet={vi.fn()} />);
    const redacted = (await screen.findByRole("heading", { name: "After · Exactly As It Will Be Written" })).closest("section")!;
    expect(redacted.textContent).toContain("XXXX XXXX: [PERSON]");
    expect(screen.queryByRole("button", { name: /Show the Page|Show as Text/ })).toBeNull();
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/pages/"))).toBe(false);
  });

  // web W94: a long run of lines with nothing found folds into one row, and opens again on a click
  it("folds the lines with nothing found, keeping two beside each detection", async () => {
    const plain = Array.from({ length: 12 }, (_, n) => `XXXX ${n}`);
    const text = [...plain, "XXXX XXXX: XXXX XXXXX", ...plain].join("\n");
    const start = plain.join("\n").length + 1 + 11;
    mockFetch({ "GET /v1/upload-scans/s1/files/f2/document": () => ({ ...doc(false), sections: [{
      locus: "text", where: "Text", text, output: "text", spans: [{ ...SPANS[0], start, end: start + 10 }],
      redactions: [{ ...REDACTIONS[0], start, end: start + 10 }] }] }) });
    const scan = { ...SCAN, files: [{ id: "f2", name: "notes.txt", extension: ".txt", findings_count: 1 }] } as unknown as Scan;
    render(<RedactionSideBySide scan={scan} style="label" version={0} readOnly={false} canSeeOriginal onSet={vi.fn()} />);
    const before = (await screen.findByRole("heading", { name: "Before · What We Found" })).closest("section")!;
    const after = screen.getByRole("heading", { name: "After · Exactly As It Will Be Written" }).closest("section")!;
    // 12 lines above: 10 fold, 2 stay; 12 below: 2 stay, 10 fold
    expect(within(before).getAllByRole("button", { name: "10 lines, nothing found. Show them" })).toHaveLength(2);
    expect(after.textContent).toContain("10 lines, nothing redacted");
    expect(before.textContent).toContain("XXXX 10");
    expect(before.textContent).not.toContain("XXXX 9");
    expect(after.textContent).toContain("XXXX XXXX: [PERSON]");
    await userEvent.click(within(before).getAllByRole("button", { name: "10 lines, nothing found. Show them" })[0]);
    expect(before.textContent).toContain("XXXX 9");
    expect(within(before).getAllByRole("button", { name: /lines, nothing found/ })).toHaveLength(1);
  });
});
