import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import { AnnouncerProvider } from "../components/Announcer";
import { CATALOG } from "../test/catalog";
import { mockFetch } from "../test/mockApi";
import { defaultSetup, saveSetup } from "../setup";
import { PreScanStyle, RedactionStyle } from "./RedactionStyle";

afterEach(() => { vi.unstubAllGlobals(); window.sessionStorage.clear(); });

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/scans/s1/redaction"]}>
      <AnnouncerProvider>
        <Routes>
          <Route path="/scans/:id/redaction" element={<RedactionStyle />} />
          <Route path="/scans/:id/preview" element={<h1>Preview page</h1>} />
        </Routes>
      </AnnouncerProvider>
    </MemoryRouter>);
}

// web W32 (K19): the style is chosen in the redaction job, after detection
const DONE = { id: "s1", name: "Q3", state: "completed", files_state: "present", files_total: 2,
               config: { pack: "GDPR", mode: "balanced", style: "label" } };
// What detection found: the job offers styles for these types only.
const FOUND = { by_type: ["PERSON", "PHONE", "EMAIL", "BANK_ACCOUNT"].map((entity) => (
  { entity, detected: 1, redacted: 0, not_redacted: 0, awaiting: 1 })) };
/** The example sentence of one style in "Compare All Styles". */
const example = (list: HTMLElement, style: string) =>
  within(list).getByText(style, { selector: "dt" }).parentElement!.querySelector("dd")!.textContent;
const LIMITS = { styles: ["blackout", "asterisks", "label", "partial", "generalize"] };
const sentBody = (fetchMock: ReturnType<typeof mockFetch>, path: string) => JSON.parse(
  fetchMock.mock.calls.find(([u]) => String(u).endsWith(path))![1]!.body as string);

describe("Redaction Style (redaction job, step 1)", () => {
  // gap T26b
  it("offers Hash and Pseudonymize only when the server has their key", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1/results": FOUND, "GET /v1/upload-scans/s1": DONE, "GET /v1/limits": LIMITS });
    renderPage();
    const list = (await screen.findByRole("heading", { name: "Compare All Styles" })).closest("section")!;
    expect(example(list, "Generalize")).toBe("[PERSON], [PHONE NUMBER], [EMAIL ADDRESS]");
    expect(within(list).queryByText("Hash", { selector: "dt" })).toBeNull();
    expect(within(list).queryByText("Pseudonymize", { selector: "dt" })).toBeNull();
    expect(screen.getAllByRole("radio")).toHaveLength(5);
  });

  // gap T26b
  it("shows illustrative codes for Hash and Pseudonymize when the key is there", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1/results": FOUND, "GET /v1/upload-scans/s1": DONE,
                "GET /v1/limits": { styles: [...LIMITS.styles, "pseudonymize", "hash"] } });
    renderPage();
    const list = (await screen.findByRole("heading", { name: "Compare All Styles" })).closest("section")!;
    await waitFor(() => expect(screen.getAllByRole("radio")).toHaveLength(7));
    expect(example(list, "Hash")).toBe("5f1c9a20e7b3d846, 5f1c9a20e7b3d846, 5f1c9a20e7b3d846");
    expect(example(list, "Pseudonymize")).toMatch(/^\[PERSON 5F1C9A20E7B3\], \[PHONE NUMBER 5F1C9A20E7B3\]/);
  });

  // PRD X1; web W32
  it("previews every style and is the first step of the redaction job", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1/results": FOUND, "GET /v1/upload-scans/s1": DONE });
    renderPage();
    const compare = await screen.findByRole("heading", { name: "Compare All Styles" });
    const list = compare.closest("section")!;
    expect(example(list, "Label")).toBe("[PERSON], [PHONE NUMBER], [EMAIL ADDRESS]");
    expect(within(list).getByText(/\+\*\* \*\*\*\*\* \*····/)).toBeTruthy();  // web K1
    const steps = screen.getByRole("navigation", { name: "Redaction job steps" });
    expect(within(steps).getByText("Redaction Style").closest("li")!.getAttribute("aria-current")).toBe("step");
    expect(screen.getAllByRole("button", { name: /Continue to Review/ })).toHaveLength(2);
    expect(screen.queryByRole("button", { name: /Start Detection/ })).toBeNull();
  });

  // web W32: the job starts from the style the scan carries (a policy's, or the default)
  it("starts from the scan's style and options", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1/results": FOUND, "GET /v1/upload-scans/s1": { ...DONE, config: {
      ...DONE.config, style: "asterisks", style_options: { asterisk_char: "#", asterisk_fixed: true } } } });
    renderPage();
    const list = (await screen.findByRole("heading", { name: "Compare All Styles" })).closest("section")!;
    expect((screen.getByRole("radio", { name: /Asterisks/ }) as HTMLInputElement).checked).toBe(true);
    expect(within(list).getByText("########, ########, ########")).toBeTruthy();
  });

  // gap T75: the first letter of names, shown in the example as the copy will write it
  it("shows names keeping their first letter when that option is on", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1/results": FOUND, "GET /v1/upload-scans/s1": { ...DONE, config: {
      ...DONE.config, style: "partial", style_options: { partial_names: true } } } });
    renderPage();
    const list = (await screen.findByRole("heading", { name: "Compare All Styles" })).closest("section")!;
    expect(example(list, "Partial Mask")).toMatch(/^·\*{4} ·\*{5}/);
    expect(screen.getByText(/this is\s+not anonymous/)).toBeTruthy();
  });

  // PRD X2, X3, X4; web W32
  it("saves the style and its options, then goes to review", async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch({
      "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1/results": FOUND, "GET /v1/upload-scans/s1": DONE,
      "PUT /v1/upload-scans/s1/redaction-style": DONE,
      "PUT /v1/upload-scans/s1/decisions/types/PHONE": { entity: "PHONE", decision: "redact" } });
    renderPage();
    await user.click(await screen.findByRole("radio", { name: /Black Out/ }));
    await user.type(screen.getByRole("textbox", { name: "Label text for Phone number" }), "<TEL> ");
    const list = screen.getByRole("heading", { name: "Compare All Styles" }).closest("section")!;
    expect(example(list, "Label")).toBe("[PERSON], [TEL ], [EMAIL ADDRESS]");
    await user.click(screen.getAllByRole("button", { name: /Continue to Review/ })[0]);
    expect(await screen.findByText("Preview page")).toBeTruthy();
    expect(sentBody(fetchMock, "/redaction-style")).toEqual({
      style: "blackout",
      style_options: { asterisk_char: "*", asterisk_fixed: false, label_brackets: "square",
                       label_case: "upper", partial_keep: 4, partial_side: "end",
                       label_text: { PHONE: "TEL" }, label_numbered: false, partial_names: false },
      type_styles: {} });
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/start"))).toBe(false);
    // Review of PR #9: a style never becomes a decision to redact.
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/decisions/"))).toBe(false);
  });

  it("shows why the style could not be saved", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1/results": FOUND, "GET /v1/upload-scans/s1": DONE,
                "PUT /v1/upload-scans/s1/redaction-style": () => new Response(
                  JSON.stringify({ detail: "redaction_in_progress" }), { status: 409 }) });
    renderPage();
    await user.click((await screen.findAllByRole("button", { name: /Continue to Review/ }))[0]);
    expect((await screen.findByRole("alert")).textContent).not.toBe("");
    expect(screen.queryByText("Preview page")).toBeNull();
  });

  // web W32: the per-type table lists the types this scan found, not every type it looked for
  it("offers a style per data type for the types found", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1/results": FOUND, "GET /v1/upload-scans/s1": DONE });
    renderPage();
    expect((await screen.findByRole("heading", { name: "Style by Data Type" })).closest("section")!.textContent)
      .toContain("0 of 4 have an override");
    const table = screen.getByRole("table", { name: "Style by data type" });
    expect(within(table).getAllByRole("row")).toHaveLength(1 + 4);
  });

  // web W9: only the options of the styles in use; a live before-and-after beside them
  it("shows the options of the styles in use only, and a live example", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1/results": FOUND, "GET /v1/limits": LIMITS,
                "GET /v1/upload-scans/s1": { ...DONE, config: { ...DONE.config, type_styles: { PHONE: "asterisks" } } } });
    renderPage();
    // The default (Label) and Phone number's own style (Asterisks): both sets, nothing else.
    expect(await screen.findByRole("heading", { name: "Style Options" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Label" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Asterisks" })).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Partial Mask" })).toBeNull();
    const live = screen.getByRole("complementary", { name: "Live Example" });
    expect(live.querySelector(".live-box")!.textContent).toBe("XXXXX XXXXXX, +XX XXXXX XXXXX, XXXXX@XXXXXXX.XXX");
    const after = live.querySelector("[aria-live]")!;
    expect(after.textContent).toBe("[PERSON], [PHONE NUMBER], [EMAIL ADDRESS]");

    await user.click(screen.getByRole("radio", { name: /^Partial Mask/ }));
    expect(screen.getByRole("group", { name: "Partial Mask" })).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Label" })).toBeNull();
    expect(after.textContent).not.toBe("[PERSON], [PHONE NUMBER], [EMAIL ADDRESS]");  // live
    expect(after.textContent).toBe(example(live.querySelector("section")!, "Partial Mask"));
  });

  it("says when the chosen style has no options", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1/results": FOUND,
                "GET /v1/upload-scans/s1": DONE, "GET /v1/limits": LIMITS });
    renderPage();
    expect(await screen.findByRole("heading", { name: "Label Options" })).toBeTruthy();
    await user.click(screen.getByRole("radio", { name: /^Black Out/ }));
    expect(screen.getByText("Black Out has no options.")).toBeTruthy();
    for (const name of ["Asterisks", "Label", "Partial Mask"]) {
      expect(screen.queryByRole("group", { name })).toBeNull();
    }
  });

  // web W72 (the canvas's 03 Redaction Style): every style in one grid, in the canvas's order; the
  // options and the per-type styles are cards on the page, nothing folded (supersedes web W54)
  it("shows every style in one grid, the options and per-type styles on the page", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1/results": FOUND,
                "GET /v1/upload-scans/s1": DONE, "GET /v1/limits": LIMITS });
    renderPage();
    const main = await screen.findByRole("radiogroup", { name: "Default Style" });
    expect(within(main).getAllByRole("radio").map((r) => (r as HTMLInputElement).value))
      .toEqual(["blackout", "asterisks", "label", "partial", "generalize"]);
    expect(document.querySelector("details")).toBeNull();
    expect(screen.getByRole("heading", { name: "Label Options" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Style by Data Type" })).toBeTruthy();
  });

  it("starts with the scan's own style selected", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1/results": FOUND, "GET /v1/limits": LIMITS,
                "GET /v1/upload-scans/s1": { ...DONE, config: { ...DONE.config, style: "partial" } } });
    renderPage();
    expect((await screen.findByRole("radio", { name: /Partial Mask/ }) as HTMLInputElement).checked).toBe(true);
  });

  it("resets every per-type style to the default", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1/results": FOUND, "GET /v1/limits": LIMITS,
                "GET /v1/upload-scans/s1": { ...DONE, config: { ...DONE.config, type_styles: { PHONE: "asterisks" } } } });
    renderPage();
    const card = (await screen.findByRole("heading", { name: "Style by Data Type" })).closest("section")!;
    expect(card.textContent).toContain("1 of 4 have an override");
    await user.click(within(card).getByRole("button", { name: "Reset All to Default" }));
    expect(card.textContent).toContain("0 of 4 have an override");
  });

  // web W32: nothing to redact before detection has finished
  it("waits for detection to finish", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1/results": FOUND, "GET /v1/upload-scans/s1": { ...DONE, state: "running" } });
    renderPage();
    expect((await screen.findByRole("alert")).textContent).toContain("once detection has finished");
  });
});

// web W102 (the canvas's 03): Label Options as button groups and a switch, live in the examples
describe("Label options", () => {
  it("changes the brackets, case and numbering with buttons and a switch", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1/results": FOUND, "GET /v1/limits": LIMITS,
                "GET /v1/upload-scans/s1": DONE });
    renderPage();
    const brackets = await screen.findByRole("group", { name: "Brackets" });
    await user.click(within(brackets).getByRole("button", { name: "< >" }));
    expect(within(brackets).getByRole("button", { name: "< >" }).getAttribute("aria-pressed")).toBe("true");
    await user.click(within(screen.getByRole("group", { name: "Label case" })).getByRole("button", { name: "Title Case" }));
    await user.click(screen.getByRole("switch", { name: "Number each label" }));
    const after = screen.getByRole("complementary", { name: "Live Example" }).querySelector("[aria-live]")!;
    expect(after.textContent).toContain("<Email Address 1>");
  });
});

// web W86 (the handoff's 4-step wizard): Redaction Style before the scan, then Start Scan
describe("Choose Redaction Style (new scan, step 3)", () => {
  const DRAFT = { id: "s1", name: "Q3", state: "draft", files_state: "present", files_total: 2, config: {} };
  const renderStep = () => render(
    <MemoryRouter initialEntries={["/scans/s1/style"]}><AnnouncerProvider><Routes>
      <Route path="/scans/:id/style" element={<PreScanStyle />} />
      <Route path="/scans/:id/redaction" element={<h1>Redaction job</h1>} />
      <Route path="/scans/:id" element={<h1>Progress page</h1>} />
    </Routes></AnnouncerProvider></MemoryRouter>);

  it("starts the scan with Configure's choices and the style chosen here", async () => {
    const user = userEvent.setup();
    saveSetup("s1", { ...defaultSetup(CATALOG), pack: "GDPR", selected: ["EMAIL", "PHONE"], mode: "strict",
                      overrides: { PHONE: "partial" } });
    const fetchMock = mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1": DRAFT, "GET /v1/limits": LIMITS,
                                  "POST /v1/upload-scans/s1/start": { ...DRAFT, state: "queued" } });
    renderStep();
    expect(await screen.findByRole("heading", { name: "Choose Redaction Style", level: 1 })).toBeTruthy();
    const steps = screen.getByRole("navigation", { name: "New scan steps" });
    expect(within(steps).getByText("Redaction Style").closest("li")!.getAttribute("aria-current")).toBe("step");
    await user.click(screen.getByRole("radio", { name: /Black Out/ }));
    await user.click(screen.getAllByRole("button", { name: /Start Scan/ })[0]);
    expect(await screen.findByText("Progress page")).toBeTruthy();
    expect(sentBody(fetchMock, "/start")).toMatchObject({
      pack: "GDPR", mode: "strict", style: "blackout", data_types: ["EMAIL", "PHONE"], type_styles: { PHONE: "partial" } });
    // Review of PR #9: a style never becomes a decision to redact
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/decisions/"))).toBe(false);
    await waitFor(() => expect(window.sessionStorage.getItem("pii-setup:s1")).toBeNull());
  });

  // web W102 (the canvas's 03): Preview on a Sample Page: the first file's first part as shapes,
  // and as the chosen style writes it, for what the level and data types keep
  it("previews the chosen style on a sample page before the scan", async () => {
    const user = userEvent.setup();
    saveSetup("s1", { ...defaultSetup(CATALOG), selected: ["EMAIL", "PHONE"], mode: "balanced", style: "label",
                      overrides: { PHONE: "blackout" } });
    const shapes = "Write to XXXX@XXXXXXX.XXX or +XX XXXXX";
    const preview = { file_id: "f1", name: "notes.txt", place: null, more_places: false, read_from_image: false,
      sections: [{ segment_id: "text", where: "Text", text: shapes }], page: null, unavailable_reason: null,
      candidates: [
        { segment_id: "text", start: 9, end: 25, entity: "EMAIL", type_name: "Email address", category: "pi",
          source: "rules", score: null, validation: "", review: false, kept: { strict: true, balanced: true, broad: true }, rects: [] },
        { segment_id: "text", start: 29, end: 38, entity: "PHONE", type_name: "Phone number", category: "pi",
          source: "rules", score: null, validation: "", review: false, kept: { strict: true, balanced: true, broad: true }, rects: [] }] };
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/limits": LIMITS,
                "GET /v1/upload-scans/s1": { ...DRAFT, files: [{ id: "f1", size_bytes: 10 }] },
                "POST /v1/upload-scans/s1/files/f1/detection-preview": preview });
    renderStep();
    await user.click(await screen.findByRole("button", { name: "Preview on a Sample Page" }));
    const dialog = await screen.findByRole("dialog", { name: "Preview on a Sample Page" });
    expect(await within(dialog).findByText(shapes)).toBeTruthy();
    expect(within(dialog).getByText("Write to [EMAIL ADDRESS] or █████████")).toBeTruthy();
    expect(dialog.textContent).toContain("2 values would be redacted here.");
  });

  it("opens the redaction job's own style page for a scan that has started", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1": DONE, "GET /v1/limits": LIMITS });
    renderStep();
    expect(await screen.findByText("Redaction job")).toBeTruthy();
  });
});
