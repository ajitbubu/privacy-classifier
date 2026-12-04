import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { FileDocument } from "../api/types";
import { AsRole } from "../test/asRole";
import { mockFetch } from "../test/mockApi";
import { DetectionReview } from "./DetectionReview";

afterEach(() => { vi.unstubAllGlobals(); });

const SCAN = { id: "s1", name: "Form review", state: "completed", files_state: "present", files_total: 2,
  config: { pack: "GDPR" }, files: [
    { id: "f1", name: "notes.txt", findings_count: 0 },
    { id: "f2", name: "form.pdf", findings_count: 2 }] };
const SPANS = [
  { occurrence_id: "o1", start: 11, end: 21, entity: "PERSON", type_name: "Person", category: "pi",
    detectors: ["gliner2/2.1.0"], validation: "label_nearby", score: 0.94, decision: "redact", needs_review: false,
    where: "Page 1 · form fields" },
  { occurrence_id: "o2", start: 32, end: 42, entity: "PAYMENT_CARD", type_name: "Payment card number",
    category: "pfi", detectors: ["gliner2/2.1.0"], validation: "review_band", score: 0.58, decision: "keep",
    needs_review: true, where: "Page 1 · form fields" },
];
const TEXT = "Full name: Asha Verma\nServices: Debit card";
const SHAPED = "XXXX XXXX: XXXX XXXXX\nXXXXXXXX: XXXXX XXXX";
const doc = (original: boolean): FileDocument => ({ file_id: "f2", name: "form.pdf", original,
  sections: [{ locus: "pdf/page/1/form", where: "Page 1 · form fields", text: original ? TEXT : SHAPED, spans: SPANS as FileDocument["sections"][0]["spans"] }],
  unplaced: [], unavailable_reason: null });

function renderPage(role: "viewer" | "reviewer" = "reviewer") {
  return render(<AsRole role={role}><MemoryRouter initialEntries={["/scans/s1/detections"]}><Routes>
    <Route path="/scans/:id/detections" element={<DetectionReview />} />
  </Routes></MemoryRouter></AsRole>);
}

const routes = () => mockFetch({
  "GET /v1/upload-scans/s1": SCAN,
  "GET /v1/upload-scans/s1/files/f2/document": () => doc(false),
});

const viewer = async () => (await screen.findByRole("heading", { name: "What We Detect" })).closest("section")!;

// web W33 (K20), W54 (redesign E1), W96: Original File beside What We Detect, the text as shapes
describe("Detection Review", () => {
  it("opens the first file with detections, as shapes beside what was detected, the original never in the page", async () => {
    const fetchMock = routes();
    renderPage();
    const text = await viewer();
    expect(text.textContent).toContain("XXXX XXXX: XXXX XXXXX");
    expect(within(text).getByRole("button", { name: "Person, 1 of 2" }).className).toContain("dv-cat-pi");
    expect(within(text).getByRole("button", { name: "Payment card number, needs review, 2 of 2" })).toBeTruthy();
    // web W96: the same lines on the Original File side, with nothing marked
    const original = screen.getByRole("heading", { name: "Original File" }).closest("section")!;
    expect(original.textContent).toContain("XXXX XXXX: XXXX XXXXX");
    expect(within(original).queryByRole("button", { name: /Person|Payment/ })).toBeNull();
    expect(document.body.textContent).not.toContain("Asha");
    expect(fetchMock.mock.calls.map(([u]) => String(u)).filter((u) => u.includes("/document")))
      .toEqual(["/api/v1/upload-scans/s1/files/f2/document"]);
    const table = screen.getByRole("table");
    expect(within(table).getAllByRole("row")).toHaveLength(3);
    expect(within(table).getByText("NEEDS REVIEW")).toBeTruthy();
    expect(within(table).getByText("Label nearby")).toBeTruthy();
  });

  // web K6: the original, for a reviewer who asks; fetched once, not polled
  it("shows the original in place of the shapes when a reviewer asks, and records it", async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch({
      "GET /v1/upload-scans/s1": SCAN,
      "GET /v1/upload-scans/s1/files/f2/document": () => doc(false),
    });
    renderPage();
    await viewer();
    fetchMock.mockImplementation(async (url: string) => new Response(JSON.stringify(
      String(url).includes("/document") ? doc(String(url).includes("original=true")) : SCAN), { status: 200 }));
    await user.click(screen.getByRole("button", { name: /Show Original/ }));
    const text = await viewer();
    await waitFor(() => expect(text.textContent).toContain("Full name: Asha Verma"));
    const original = screen.getByRole("heading", { name: "Original File" }).closest("section")!;
    expect(original.textContent).toContain("Full name: Asha Verma");
    expect(original.textContent).toContain("recorded on the scan's activity");
    expect(fetchMock.mock.calls.filter(([u]) => String(u).includes("original=true"))).toHaveLength(1);
  });

  // web W38, W54: the whole text, every line; W104: a long run with nothing found folded until opened
  it("shows every line of a long file, whole, once its empty run is opened", async () => {
    const user = userEvent.setup();
    const many = Array.from({ length: 300 }, (_, n) => `Line ${n}: Asha Verma`).join("\n");
    const last = many.length - "Asha Verma".length;
    const longDoc = (original: boolean): FileDocument => ({ ...doc(original), sections: [{
      locus: "text", where: "Text", text: original ? many : many.replace(/[A-Za-z0-9]/g, "X"),
      spans: [{ ...SPANS[0], start: last, end: many.length }] as FileDocument["sections"][0]["spans"] }] });
    const fetchMock = mockFetch({ "GET /v1/upload-scans/s1": SCAN,
                                  "GET /v1/upload-scans/s1/files/f2/document": () => longDoc(false) });
    renderPage();
    // lines 0-296 have nothing found: one row; two lines of context stay above the detection
    expect((await viewer()).querySelectorAll(".sbs-line")).toHaveLength(3);
    expect(screen.getAllByText("297 lines, nothing found")).toHaveLength(1);
    fetchMock.mockImplementation(async (url: string) => new Response(JSON.stringify(
      String(url).includes("/document") ? longDoc(String(url).includes("original=true")) : SCAN), { status: 200 }));
    await user.click(screen.getByRole("button", { name: /Show Original/ }));
    const text = await viewer();
    await waitFor(() => expect(text.textContent).toContain("Line 299: Asha Verma"));
    await user.click(screen.getByRole("button", { name: "297 lines, nothing found. Show them" }));
    const lines = text.querySelectorAll(".sbs-line");
    expect(lines).toHaveLength(300);
    expect(lines[0].textContent).toBe("Line 0: Asha Verma");
    expect(lines[299].textContent).toBe("Line 299: Asha VermaPI");  // the detection and its tag
    // the strip still marks the detection, and j still reaches it
    expect(document.querySelectorAll(".dv-mark")).toHaveLength(1);
  });

  // web W104 (the canvas's File Viewer): each detection carries its category's short tag;
  // a record's field names are set apart, and an email's headers are a block of their own
  it("tags each detection and sets a record's field names apart", async () => {
    const shaped = "XXXX: XXXX XXXXX\nXXXXX: XXXX@XXXXXXX.XXX";
    const spans = [{ ...SPANS[0], start: 6, end: 16 }, { ...SPANS[0], occurrence_id: "o3", start: 24, end: 39,
      entity: "EMAIL", type_name: "Email address" }];
    mockFetch({ "GET /v1/upload-scans/s1": SCAN, "GET /v1/upload-scans/s1/files/f2/document": () => ({
      ...doc(false), sections: [
        { locus: "csv/row/2", where: "Row 2", text: shaped, spans },
        { locus: "eml/headers", where: "Email headers", text: "XXXX: XXXX", spans: [] },
        { locus: "text", where: "Text", text: "XXXX: XXXX", spans: [] }] }) });
    renderPage();
    const text = await viewer();
    const person = within(text).getByRole("button", { name: "Person, 1 of 2" });
    expect(person.querySelector(".dv-tag")?.textContent).toBe("PI");
    expect(person.querySelector(".dv-tag")?.getAttribute("aria-hidden")).toBe("true");
    const keys = [...text.querySelectorAll(".sbs-fields .dv-key")].map((k) => k.textContent);
    expect(keys).toEqual(["XXXX: ", "XXXXX: "]);
    const original = screen.getByRole("heading", { name: "Original File" }).closest("section")!;
    expect([...original.querySelectorAll(".sbs-fields .dv-key")].map((k) => k.textContent)).toEqual(keys);
    expect(text.querySelectorAll(".sbs-headers .dv-key")).toHaveLength(1);
    // plain text keeps its lines as they are
    expect(text.querySelectorAll(".dv-key")).toHaveLength(3);
  });

  it("highlights a detection in the text and the table, and shows it in the inspector", async () => {
    const user = userEvent.setup();
    routes();
    renderPage();
    const pick = await screen.findByRole("button", { name: "Person, 1 of 2" });
    const inspector = screen.getByRole("complementary", { name: "Selected Detection" });
    expect(inspector.textContent).toContain("press j and k");
    await user.click(pick);
    expect(pick.getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "Person" }).getAttribute("aria-pressed")).toBe("true");
    for (const fact of ["Person", "Page 1 · form fields", "Label nearby", "94%, uncalibrated", "DETECTED"]) {
      expect(inspector.textContent).toContain(fact);
    }
  });

  // web W54: j and k step through the detections in order; never while typing
  it("steps through the detections with j and k", async () => {
    const user = userEvent.setup();
    routes();
    renderPage();
    const first = await screen.findByRole("button", { name: "Person, 1 of 2" });
    const second = screen.getByRole("button", { name: "Payment card number, needs review, 2 of 2" });
    const inspector = screen.getByRole("complementary", { name: "Selected Detection" });
    await user.keyboard("j");
    expect(first.getAttribute("aria-pressed")).toBe("true");
    await user.keyboard("j");
    expect(second.getAttribute("aria-pressed")).toBe("true");
    expect(inspector.textContent).toContain("58%, uncalibrated");
    expect(inspector.textContent).toContain("NEEDS REVIEW");
    await user.keyboard("j");  // stays on the last
    expect(second.getAttribute("aria-pressed")).toBe("true");
    await user.keyboard("k");
    expect(first.getAttribute("aria-pressed")).toBe("true");
    // the position strip marks each detection, in its category
    const marks = document.querySelectorAll(".dv-strip .dv-mark");
    expect([...marks].map((m) => m.className)).toEqual(["dv-mark dv-cat-pi dv-mark--on", "dv-mark dv-cat-pfi"]);
    // Show Original has no key (redesign E1): typing letters never asks for it
    await user.keyboard("os");
    expect(document.body.textContent).not.toContain("Asha");
  });

  it("ignores j and k while typing in a field", async () => {
    const user = userEvent.setup();
    routes();
    render(<AsRole role="reviewer"><MemoryRouter initialEntries={["/scans/s1/detections"]}>
      <input aria-label="A field" />
      <Routes><Route path="/scans/:id/detections" element={<DetectionReview />} /></Routes>
    </MemoryRouter></AsRole>);
    const first = await screen.findByRole("button", { name: "Person, 1 of 2" });
    await user.click(screen.getByRole("textbox", { name: "A field" }));
    await user.keyboard("j");
    expect(first.getAttribute("aria-pressed")).toBe("false");
  });

  it("says so, without calling the file safe, when it has no detections", async () => {
    mockFetch({ "GET /v1/upload-scans/s1": SCAN, "GET /v1/upload-scans/s1/files/f2/document": () => ({
      ...doc(false), sections: [{ locus: "text", where: "Text", text: SHAPED, spans: [] }] }) });
    renderPage();
    const inspector = await screen.findByRole("complementary", { name: "Selected Detection" });
    expect(inspector.textContent).toContain("No detections were found in this file. That doesn't mean it holds no personal data.");
    await userEvent.setup().keyboard("j");  // nothing to step to
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("lights up the outer detection when one inside it is selected", async () => {
    const user = userEvent.setup();
    const first = { ...SPANS[0], occurrence_id: "o3", start: 11, end: 15, entity: "FIRST_NAME", type_name: "First name" };
    mockFetch({ "GET /v1/upload-scans/s1": SCAN, "GET /v1/upload-scans/s1/files/f2/document": () => ({
      ...doc(false), sections: [{ locus: "pdf/page/1/form", where: "Page 1 · form fields", text: SHAPED, spans: [SPANS[0], first, SPANS[1]] }] }) });
    renderPage();
    const table = await screen.findByRole("table");
    await user.click(within(table).getByRole("button", { name: "First name" }));
    expect(screen.getByRole("button", { name: /^Person, \d of 3$/ }).getAttribute("aria-pressed")).toBe("true");
  });

  // Review of PR #9: after Hide Original, the original text is gone at once, never left on
  // screen while (or because) the shapes are slow to come
  it("hides the original at once, even while the shapes are still coming", async () => {
    const user = userEvent.setup();
    let release: () => void = () => {};
    const fetchMock = vi.fn(async (url: string) => {
      if (!String(url).includes("/document")) return new Response(JSON.stringify(SCAN), { status: 200 });
      if (String(url).includes("original=true")) return new Response(JSON.stringify(doc(true)), { status: 200 });
      await new Promise<void>((resolve) => { release = resolve; });  // shapes: slow
      return new Response(JSON.stringify(doc(false)), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
    renderPage();
    await screen.findByText("Reading the file…");
    release();
    await user.click(await screen.findByRole("button", { name: /Show Original/ }));
    await waitFor(() => expect(document.body.textContent).toContain("Asha Verma"));
    await user.click(screen.getByRole("button", { name: /Hide Original/ }));
    expect(document.body.textContent).not.toContain("Asha Verma");  // before the shapes arrive
    release();
  });

  // Review of PR #9: a file id from a link is used only if it is one of this scan's files
  it("never requests a file that isn't one of the scan's", async () => {
    const fetchMock = routes();
    render(<AsRole role="reviewer"><MemoryRouter
        initialEntries={["/scans/s1/detections?file=f2%2Fdocument%3Foriginal%3Dtrue%23"]}><Routes>
      <Route path="/scans/:id/detections" element={<DetectionReview />} />
    </Routes></MemoryRouter></AsRole>);
    await screen.findByRole("heading", { name: "What We Detect" });
    expect(fetchMock.mock.calls.map(([u]) => String(u)).filter((u) => u.includes("/files/")))
      .toEqual(["/api/v1/upload-scans/s1/files/f2/document"]);
  });

  it("names every category in the legend, health as health", async () => {
    mockFetch({ "GET /v1/upload-scans/s1": SCAN, "GET /v1/upload-scans/s1/files/f2/document": () => ({
      ...doc(false), sections: [{ locus: "pdf/page/1/form", where: "Page 1 · form fields", text: SHAPED,
        spans: [{ ...SPANS[0], category: "phi", type_name: "Medical record number" }] }] }) });
    renderPage();
    const legend = await screen.findByRole("list", { name: "Legend" });
    await waitFor(() => expect(legend.textContent).toContain("Health information"));
    expect(legend.textContent).not.toContain("Personal information");
  });

  // Review of PR #9: a refused original goes back to the shapes and says why; the toggle and
  // the labelled pane never disappear
  it("goes back to the shapes when the original can't be shown", async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch({ "GET /v1/upload-scans/s1": SCAN });
    fetchMock.mockImplementation(async (url: string) => {
      if (!String(url).includes("/document")) return new Response(JSON.stringify(SCAN), { status: 200 });
      if (String(url).includes("original=true")) {
        return new Response(JSON.stringify({ detail: "role_required" }), { status: 403 });
      }
      return new Response(JSON.stringify(doc(false)), { status: 200 });
    });
    renderPage();
    await user.click(await screen.findByRole("button", { name: /Show Original/ }));
    expect((await screen.findByRole("alert")).textContent).toContain("The original couldn't be shown");
    expect(await screen.findByRole("button", { name: /Show Original/ })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "What We Detect" })).toBeTruthy();
  });

  // web K6, K18: viewers never see the original
  it("offers no Show Original to a viewer", async () => {
    routes();
    renderPage("viewer");
    await viewer();
    expect(screen.getByText(/Showing the original text needs/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Show Original/ })).toBeNull();
    expect(screen.queryByRole("link", { name: "Start Redaction Job" })).toBeNull();
  });

  it("says why a file can't be shown", async () => {
    mockFetch({ "GET /v1/upload-scans/s1": SCAN, "GET /v1/upload-scans/s1/files/f2/document":
      { ...doc(false), sections: [], unavailable_reason: "format_not_viewable" } });
    renderPage();
    expect((await screen.findByRole("status")).textContent).toContain("can't be shown as text yet");
  });

  // web W40 (K6), W96: a reviewer's image opens as its page, Original File beside What We Detect;
  // the table follows the page
  it("opens a reviewer's image as its page, the original beside what was detected", async () => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:p"), revokeObjectURL: vi.fn() }));
    const scan = { ...SCAN, files: [{ id: "f3", name: "scan.png", extension: ".png", findings_count: 1 }] };
    const page = { file_id: "f3", name: "scan.png", page: 1, pages: 1, method: "image_ocr", width: 10, height: 10,
      before: btoa("x"), after: btoa("x"), after_reason: null, unplaced: [], unavailable_reason: null,
      detections: [{ ...SPANS[0], where: "Page 1 · read from the picture", shape: "XXXX XXXXX", rects: [[0.1, 0.1, 0.5, 0.2]] }],
      redactions: [{ entity: "PERSON", rects: [[0.1, 0.1, 0.5, 0.2]], occurrence_ids: ["o1"] }] };
    const fetchMock = mockFetch({
      "GET /v1/upload-scans/s1": scan,
      "GET /v1/upload-scans/s1/files/f3/document": { ...doc(false), file_id: "f3", sections: [],
                                                      unavailable_reason: "format_not_viewable" },
      "GET /v1/upload-scans/s1/files/f3/pages/1": page,
    });
    renderPage();
    const pageCalls = () => fetchMock.mock.calls.filter(([u]) => String(u).includes("/pages/"));
    expect(await screen.findByRole("button", { name: "Person 94%, to redact" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Original File" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "What We Detect" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: /After/ })).toBeNull();  // detection only (K19)
    expect(within(screen.getByRole("table")).getByText("Page 1 · read from the picture")).toBeTruthy();
    expect(pageCalls()).toHaveLength(1);
    expect(document.body.textContent).not.toContain("Asha");
  });

  // web W109: a HEIC photo opens as its page too; the header counts the file's detections, never 0,
  // where nothing lists them
  it("opens a reviewer's HEIC photo as its page", async () => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:p"), revokeObjectURL: vi.fn() }));
    const scan = { ...SCAN, files: [{ id: "f4", name: "IMG_1.heic", extension: ".heic", findings_count: 1 }] };
    mockFetch({
      "GET /v1/upload-scans/s1": scan,
      "GET /v1/upload-scans/s1/files/f4/document": { ...doc(false), file_id: "f4", sections: [],
                                                      unavailable_reason: "format_not_viewable" },
      "GET /v1/upload-scans/s1/files/f4/pages/1": { file_id: "f4", name: "IMG_1.heic", page: 1, pages: 1,
        method: "image_ocr", width: 10, height: 10, before: btoa("x"), after: null,
        after_reason: "format_not_supported", unplaced: [], unavailable_reason: null, redactions: [],
        detections: [{ ...SPANS[0], where: "Page 1 · read from the picture", shape: "XXXX XXXXX",
                       rects: [[0.1, 0.1, 0.5, 0.2]] }] },
    });
    renderPage();
    expect(await screen.findByRole("button", { name: "Person 94%, to redact" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "What We Detect" })).toBeTruthy();
    expect(document.querySelector(".dv-count")?.textContent).toBe("1 detection");
  });

  it("counts a file's detections in the header when its text can't be shown", async () => {
    mockFetch({
      "GET /v1/upload-scans/s1": { ...SCAN, files: [{ id: "f4", name: "IMG_1.heic", extension: ".heic", findings_count: 8 }] },
      "GET /v1/upload-scans/s1/files/f4/document": { ...doc(false), file_id: "f4", sections: [],
                                                      unavailable_reason: "format_not_viewable" },
    });
    renderPage("viewer");
    await screen.findByRole("status");
    expect(document.querySelector(".dv-count")?.textContent).toBe("8 detections");
  });

  it("offers a viewer no page", async () => {
    mockFetch({
      "GET /v1/upload-scans/s1": { ...SCAN, files: [{ id: "f3", name: "scan.png", extension: ".png", findings_count: 1 }] },
      "GET /v1/upload-scans/s1/files/f3/document": { ...doc(false), file_id: "f3", sections: [],
                                                      unavailable_reason: "format_not_viewable" },
    });
    renderPage("viewer");
    await screen.findByRole("status");
    expect(screen.queryByRole("button", { name: /Show Original/ })).toBeNull();
  });

  // web W45 (K6), W96: a PDF's original is its page, through the page route: a reviewer's opens
  // as it; after Show as Text, Show Original opens it again
  it("opens a PDF's page, not its text, for a reviewer", async () => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:p"), revokeObjectURL: vi.fn() }));
    const scan = { ...SCAN, files: [{ id: "f2", name: "form.pdf", extension: ".pdf", findings_count: 2 }] };
    const fetchMock = mockFetch({ "GET /v1/upload-scans/s1": scan,
      "GET /v1/upload-scans/s1/files/f2/document": () => doc(false),
      "GET /v1/upload-scans/s1/files/f2/pages/1": { file_id: "f2", name: "form.pdf", page: 1, pages: 1, method: "pdf_native", width: 10, height: 10,
      before: btoa("x"), after: btoa("x"), after_reason: null, unplaced: [], unavailable_reason: null,
      detections: [], redactions: [] } });
    renderPage();
    const pageCalls = () => fetchMock.mock.calls.filter(([u]) => String(u).includes("/files/f2/pages/1")).length;
    await waitFor(() => expect(pageCalls()).toBe(1));
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Show as Text" }));
    expect(await screen.findByRole("heading", { name: "What We Detect" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: /Show Original/ }));
    await waitFor(() => expect(pageCalls()).toBe(2));
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("original=true"))).toBe(false);
  });

  // web W104: a strip of the file's pages, each with what was found on it; a tile opens its page.
  // No picture per tile: each would be the original, fetched (and recorded) unasked.
  it("lists a PDF's pages with what was found on each, and opens one", async () => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:p"), revokeObjectURL: vi.fn() }));
    const scan = { ...SCAN, files: [{ id: "f2", name: "form.pdf", extension: ".pdf", findings_count: 2 }] };
    const pdfPage = (n: number) => ({ file_id: "f2", name: "form.pdf", page: n, pages: 3, method: "pdf_native",
      width: 10, height: 10, before: btoa("x"), after: btoa("x"), after_reason: null, unplaced: [],
      unavailable_reason: null, detections: [], redactions: [] });
    const fetchMock = mockFetch({ "GET /v1/upload-scans/s1": scan,
      "GET /v1/upload-scans/s1/files/f2/document": () => ({ ...doc(false), sections: [
        { ...doc(false).sections[0], locus: "pdf/page/1" },
        { ...doc(false).sections[0], locus: "pdf/page/3/form", spans: [SPANS[0]] }] }),
      "GET /v1/upload-scans/s1/files/f2/pages/1": pdfPage(1),
      "GET /v1/upload-scans/s1/files/f2/pages/2": pdfPage(2) });
    renderPage();
    const strip = await screen.findByRole("navigation", { name: "Pages" });
    const tiles = within(strip).getAllByRole("button");
    expect(tiles.map((t) => t.getAttribute("aria-label"))).toEqual(["Page 1, 2 found", "Page 2", "Page 3, 1 found"]);
    expect(tiles[0].getAttribute("aria-current")).toBe("page");
    await userEvent.setup().click(tiles[1]);
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/pages/2"))).toBe(true));
    expect(within(screen.getByRole("navigation", { name: "Pages" })).getByRole("button", { name: "Page 2" })
      .getAttribute("aria-current")).toBe("page");
    // only the pages opened were fetched
    expect(fetchMock.mock.calls.filter(([u]) => String(u).includes("/pages/"))).toHaveLength(2);
  });

  // web W96: a viewer's PDF stays text as shapes, both columns; no page is asked for
  it("never asks for a viewer's page", async () => {
    const scan = { ...SCAN, files: [{ id: "f2", name: "form.pdf", extension: ".pdf", findings_count: 2 }] };
    const fetchMock = mockFetch({ "GET /v1/upload-scans/s1": scan,
      "GET /v1/upload-scans/s1/files/f2/document": () => doc(false) });
    renderPage("viewer");
    expect((await viewer()).textContent).toContain("XXXX XXXX: XXXX XXXXX");
    expect(screen.getByRole("heading", { name: "Original File" })).toBeTruthy();
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/pages/"))).toBe(false);
  });

  it("still shows a text file's original text", async () => {
    const scan = { ...SCAN, files: [{ id: "f2", name: "form.txt", extension: ".txt", findings_count: 2 }] };
    const fetchMock = mockFetch({ "GET /v1/upload-scans/s1": scan,
      "GET /v1/upload-scans/s1/files/f2/document": () => doc(false) });
    renderPage();
    await userEvent.setup().click(await screen.findByRole("button", { name: /Show Original/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("original=true"))).toBe(true));
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/pages/"))).toBe(false);
  });
});
