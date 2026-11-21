import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import { AnnouncerProvider } from "../components/Announcer";
import { saveSetup, defaultSetup } from "../setup";
import { CATALOG } from "../test/catalog";
import { mockFetch } from "../test/mockApi";
import { RedactionStyle } from "./RedactionStyle";

afterEach(() => { vi.unstubAllGlobals(); window.sessionStorage.clear(); });

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/scans/s1/style"]}>
      <AnnouncerProvider>
        <Routes>
          <Route path="/scans/:id/style" element={<RedactionStyle />} />
          <Route path="/scans/:id" element={<h1>Progress page</h1>} />
        </Routes>
      </AnnouncerProvider>
    </MemoryRouter>);
}

const DRAFT = { id: "s1", state: "draft", files_total: 2, config: {} };
/** The example sentence of one style in "How Each Style Looks". */
const example = (list: HTMLElement, style: string) =>
  within(list).getByText(style, { selector: "dt" }).parentElement!.querySelector("dd")!.textContent;
const LIMITS = { styles: ["blackout", "asterisks", "label", "partial", "generalize"] };

describe("Redaction Style", () => {
  // gap T26b
  it("offers Hash and Pseudonymize only when the server has their key", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1": DRAFT, "GET /v1/limits": LIMITS });
    renderPage();
    const list = (await screen.findByRole("heading", { name: "How Each Style Looks" })).closest("section")!;
    expect(example(list, "Generalize")).toBe("[PERSON], [PHONE NUMBER], [EMAIL ADDRESS]");
    expect(within(list).queryByText("Hash", { selector: "dt" })).toBeNull();
    expect(within(list).queryByText("Pseudonymize", { selector: "dt" })).toBeNull();
    expect(screen.getAllByRole("radio")).toHaveLength(5);
  });

  // gap T26b
  it("shows illustrative codes for Hash and Pseudonymize when the key is there", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1": DRAFT,
                "GET /v1/limits": { styles: [...LIMITS.styles, "pseudonymize", "hash"] } });
    renderPage();
    const list = (await screen.findByRole("heading", { name: "How Each Style Looks" })).closest("section")!;
    await waitFor(() => expect(screen.getAllByRole("radio")).toHaveLength(7));
    expect(example(list, "Hash")).toBe("5f1c9a20e7b3d846, 5f1c9a20e7b3d846, 5f1c9a20e7b3d846");
    expect(example(list, "Pseudonymize")).toMatch(/^\[PERSON 5F1C9A20E7B3\], \[PHONE NUMBER 5F1C9A20E7B3\]/);
  });

  // PRD X1
  it("previews every style from catalog examples", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1": DRAFT });
    renderPage();
    const compare = await screen.findByRole("heading", { name: "How Each Style Looks" });
    const list = compare.closest("section")!;
    expect(example(list, "Label")).toBe("[PERSON], [PHONE NUMBER], [EMAIL ADDRESS]");
    expect(within(list).getByText(/\+\*\* \*\*\*\*\* \*····/)).toBeTruthy();  // web K1
    expect(screen.getAllByRole("button", { name: /Start Detection/ })).toHaveLength(2);
    expect(screen.queryByRole("button", { name: /Start Scan/ })).toBeNull();
  });

  // PRD X2
  it("starts detection with the setup and the per-type styles", async () => {
    const user = userEvent.setup();
    saveSetup("s1", { ...defaultSetup(CATALOG), mode: "strict", style: "blackout",
                      overrides: { PHONE: "partial" } });
    const fetchMock = mockFetch({
      "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1": DRAFT,
      "PUT /v1/upload-scans/s1/decisions/types/PHONE": { entity: "PHONE", decision: "redact" },
      "POST /v1/upload-scans/s1/start": { ...DRAFT, state: "queued" } });
    renderPage();
    const [start] = await screen.findAllByRole("button", { name: /Start Detection/ });
    await user.click(start);
    expect(await screen.findByText("Progress page")).toBeTruthy();
    const body = (path: string) => JSON.parse(
      fetchMock.mock.calls.find(([u]) => String(u).endsWith(path))![1]!.body as string);
    expect(body("/decisions/types/PHONE")).toEqual({ decision: "redact", style: "partial" });
    expect(body("/start")).toEqual({
      pack: "GDPR", mode: "strict", style: "blackout", data_types: null,
      style_options: { asterisk_char: "*", asterisk_fixed: false, label_brackets: "square",
                       label_case: "upper", partial_keep: 4, partial_side: "end", label_text: {}, label_numbered: false } });
    await waitFor(() => expect(window.sessionStorage.getItem("pii-setup:s1")).toBeNull());
  });

  it("rebuilds every example from the style options and sends them at start", async () => {
    const user = userEvent.setup();
    saveSetup("s1", { ...defaultSetup(CATALOG), style: "label",
                      options: { asterisk_char: "#", asterisk_fixed: true, label_brackets: "curly",
                                 label_case: "title", partial_keep: 2, partial_side: "end", label_text: {}, label_numbered: false } });
    const fetchMock = mockFetch({
      "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1": DRAFT,
      "POST /v1/upload-scans/s1/start": { ...DRAFT, state: "queued" } });
    renderPage();
    const list = (await screen.findByRole("heading", { name: "How Each Style Looks" })).closest("section")!;
    expect(example(list, "Label")).toBe("{{Person}}, {{Phone Number}}, {{Email Address}}");
    expect(within(list).getByText("#####, #####, #####")).toBeTruthy();
    expect(within(list).getByText(/\+\*\* \*\*\*\*\* \*\*\*··/)).toBeTruthy();
    const options = screen.getByRole("heading", { name: "Style Options" }).closest("section")!;
    for (const name of ["Asterisk character", "Asterisk length", "Label brackets", "Label case",
                        "Characters kept", "Kept at"]) {
      expect(within(options).getByRole("group", { name })).toBeTruthy();
    }

    await user.click(screen.getAllByRole("button", { name: /Start Detection/ })[0]);
    expect(await screen.findByText("Progress page")).toBeTruthy();
    const sent = JSON.parse(fetchMock.mock.calls.find(([u]) => String(u).endsWith("/start"))![1]!.body as string);
    expect(sent.style_options).toEqual({ asterisk_char: "#", asterisk_fixed: true, label_brackets: "curly",
                                         label_case: "title", partial_keep: 2, partial_side: "end", label_text: {}, label_numbered: false });
  });

  it("sets a data type's own label text, cleaned, and sends it for types that are on", async () => {
    const user = userEvent.setup();
    saveSetup("s1", { ...defaultSetup(CATALOG),
                      options: { ...defaultSetup(CATALOG).options, label_text: { BANK_ACCOUNT: "ACCT" } } });
    const fetchMock = mockFetch({
      "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1": DRAFT,
      "POST /v1/upload-scans/s1/start": { ...DRAFT, state: "queued" } });
    renderPage();
    await user.click(await screen.findByText("Change per type"));
    await user.type(screen.getByRole("textbox", { name: "Label text for Phone number" }), "<TEL> ");
    const list = screen.getByRole("heading", { name: "How Each Style Looks" }).closest("section")!;
    expect(example(list, "Label")).toBe("[PERSON], [TEL ], [EMAIL ADDRESS]");

    await user.click(screen.getAllByRole("button", { name: /Start Detection/ })[0]);
    expect(await screen.findByText("Progress page")).toBeTruthy();
    const sent = JSON.parse(fetchMock.mock.calls.find(([u]) => String(u).endsWith("/start"))![1]!.body as string);
    // Trimmed; BANK_ACCOUNT is not one of this scan's data types, so its text is not sent.
    expect(sent.style_options.label_text).toEqual({ PHONE: "TEL" });
  });

  it("keeps a setup saved before style options existed", async () => {
    const { options: _dropped, ...older } = defaultSetup(CATALOG);
    window.sessionStorage.setItem("pii-setup:s1", JSON.stringify(older));
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1": DRAFT });
    renderPage();
    const list = (await screen.findByRole("heading", { name: "How Each Style Looks" })).closest("section")!;
    expect(example(list, "Label")).toBe("[PERSON], [PHONE NUMBER], [EMAIL ADDRESS]");
  });

  it("refuses to restart a scan that already started", async () => {
    mockFetch({ "GET /v1/catalog": CATALOG, "GET /v1/upload-scans/s1": { ...DRAFT, state: "running" } });
    renderPage();
    expect((await screen.findByRole("alert")).textContent).toContain("already started");
  });
});
