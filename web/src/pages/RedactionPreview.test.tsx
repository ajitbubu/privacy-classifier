import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { Preview, Scan } from "../api/types";
import { AnnouncerProvider } from "../components/Announcer";
import { mockFetch } from "../test/mockApi";
import { AsRole } from "../test/asRole";
import { PreviewScreen } from "./RedactionPreview";

afterEach(() => vi.unstubAllGlobals());

const SCAN = { id: "s1", name: "Q3 records", state: "completed", config: { style: "label" } } as Scan;
const HASHES = { occurrences: "o", config: "c", style: "s1", sources: "x" };

function preview(extra: Partial<Preview> = {}): Preview {
  return {
    page: 1, page_size: 25, total: 2, rows_total: 2, style: "label", compare: null, hashes: HASHES,
    places: [{ file_id: "f1", name: "notes.txt", unavailable_reason: null, not_redacted_reason: null, checked_on_redaction: false,
               places: [{ key: "text", label: "Text", count: 2, redact: 2, keep: 0 }] }], totals: { redact: 2, keep: 0, keep_needs_review: 0 },
    types: [{ entity: "EMAIL", type_name: "Email address", count: 1, redact: 1, keep: 0, rule: null },
            { entity: "PHONE", type_name: "Phone number", count: 1, redact: 1, keep: 0, rule: null }],
    removals: [{ file_id: "f1", name: "notes.txt", items: [] }],
    rows: [
      { occurrence_id: "o1", file_id: "f1", file_name: "notes.txt", entity: "EMAIL", type_name: "Email address",
        masked: "XXXX.XXXXXX@XXXXXXX.XXX", after: "[EMAIL ADDRESS]", unavailable_reason: null,
        decision: "redact", style: "label", reason: null, provenance: "default", partly_redacted: false,
        place: "Text", place_key: "text", where: "Text" },
      { occurrence_id: "o2", file_id: "f1", file_name: "notes.txt", entity: "PHONE", type_name: "Phone number",
        masked: "+XX XXXXX XXXXX", after: "[PHONE NUMBER]", unavailable_reason: null,
        decision: "keep", style: null, reason: "Helpline", provenance: "occurrence", partly_redacted: true,
        place: "Text", place_key: "text", where: "Text" },
    ], ...extra };
}

function renderScreen(routes: Record<string, unknown>) {
  const fetchMock = mockFetch({ "GET /v1/upload-scans/s1/preview": preview(), ...routes });
  render(
    <MemoryRouter initialEntries={["/scans/s1/preview"]}>
      <AnnouncerProvider>
        <Routes>
          <Route path="/scans/:id/preview" element={<PreviewScreen scan={SCAN} />} />
          <Route path="/scans/:id/results" element={<h1>Results page</h1>} />
        </Routes>
      </AnnouncerProvider>
    </MemoryRouter>);
  return fetchMock;
}

const bodyOf = (fetchMock: ReturnType<typeof mockFetch>, method: string, path: string) =>
  JSON.parse(fetchMock.mock.calls.find(([u, i]) => String(u).endsWith(path) && i?.method === method)![1]!.body as string);

describe("Redaction Preview", () => {
  // web W36: a PDF copy is page images: a black box on its pages, its form fields left out
  it("says how a PDF copy writes each value", async () => {
    const pdf = (o: string, output: "boxes" | "removed", after: string | null) => ({
      occurrence_id: o, file_id: "f2", file_name: "form.pdf", entity: "PERSON", type_name: "Person",
      masked: "XXXX XXXXX", after, unavailable_reason: null, decision: "redact" as const, style: "label" as const,
      reason: null, provenance: "default", partly_redacted: false, output,
      place: "Page 1", place_key: "page/1", where: "Page 1 · page text" });
    renderScreen({ "GET /v1/upload-scans/s1/preview": preview({
      rows: [pdf("p1", "boxes", "██████████"), pdf("p2", "removed", null)] }) });
    const table = await screen.findByRole("table", { name: "Findings" });
    expect(within(table).getByText("A black box: PDF pages become images")).toBeTruthy();
    expect(within(table).getByText("Left out of the copy (form field)")).toBeTruthy();
    expect(within(table).queryByText("[PERSON]")).toBeNull();
  });

  // gap T26b
  it("offers Hash and Pseudonymize as styles only when the server has their key", async () => {
    renderScreen({ "GET /v1/limits": { styles: ["blackout", "asterisks", "label", "partial", "generalize"] } });
    expect(await screen.findByText("Generalize")).toBeTruthy();
    expect(screen.queryByText("Hash")).toBeNull();
    cleanup();
    renderScreen({ "GET /v1/limits": { styles: ["blackout", "label", "pseudonymize", "hash"] } });
    expect(await screen.findByText("Hash")).toBeTruthy();
    expect(screen.getByText("Pseudonymize")).toBeTruthy();
    expect(screen.queryByText("Generalize")).toBeNull();
  });

  it("shows masked before and exact after, and marks a partly redacted keep", async () => {
    renderScreen({});
    const table = await screen.findByRole("table", { name: "Findings" });
    expect(within(table).getByText("XXXX.XXXXXX@XXXXXXX.XXX")).toBeTruthy();
    expect(within(table).getByText("[EMAIL ADDRESS]")).toBeTruthy();
    expect(within(table).getByText("Kept: Helpline")).toBeTruthy();
    expect(within(table).getByText("Partly redacted: overlaps a redacted finding")).toBeTruthy();
    expect(screen.getByText(/Nothing else is removed/)).toBeTruthy();
  });

  it("keeps Approve off until the reviewer confirms, then approves exactly what was shown", async () => {
    const user = userEvent.setup();
    const fetchMock = renderScreen({ "POST /v1/upload-scans/s1/approve": { run_id: "r1", state: "queued" } });
    const approve = await screen.findByRole("button", { name: /Approve and Run/ });
    expect((approve as HTMLButtonElement).disabled).toBe(true);
    const box = screen.getByRole("checkbox");
    expect(screen.getByText(/and remove the parts listed/).textContent).toBe(
      "Redact 2 findings in 1 file with Label, keep 0 findings, and remove the parts listed. "
      + "You have looked at 1 of 1 page and message. Your original files stay untouched.");
    await user.click(box);
    await user.click(approve);
    expect(await screen.findByText("Results page")).toBeTruthy();
    expect(bodyOf(fetchMock, "POST", "/approve")).toEqual({ style: "label", hashes: HASHES, confirm: true });
  });

  it("opens Something changed when the snapshot is stale, and previews again", async () => {
    const user = userEvent.setup();
    const fetchMock = renderScreen({ "POST /v1/upload-scans/s1/approve": () => new Response(
      JSON.stringify({ detail: { code: "approval_stale", changed: ["style", "sources"] } }), { status: 409 }) });
    await user.click(await screen.findByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: /Approve and Run/ }));
    const dialog = await screen.findByRole("dialog", { name: "Something changed since you opened this preview" });
    expect(dialog.textContent).toContain("The style or a decision was changed");
    expect(dialog.textContent).toContain("A source file changed");
    const before = fetchMock.mock.calls.filter(([u]) => String(u).includes("/preview")).length;
    await user.click(within(dialog).getByRole("button", { name: "Preview Again" }));
    await waitFor(() => expect(fetchMock.mock.calls.filter(([u]) => String(u).includes("/preview")).length)
      .toBeGreaterThan(before));
    expect((screen.getByRole("checkbox")).getAttribute("aria-checked")).toBe("false");
  });

  it("needs a reason to keep a single finding", async () => {
    const user = userEvent.setup();
    const fetchMock = renderScreen({ "PUT /v1/upload-scans/s1/decisions/findings/o1": { decision: "keep" } });
    await user.click(await screen.findByRole("button", { name: "Keep this Email address in notes.txt" }));
    const save = screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    await user.type(screen.getByLabelText(/Reason for keeping this Email address/), "Shared inbox");
    await user.click(save);
    expect(bodyOf(fetchMock, "PUT", "/decisions/findings/o1")).toEqual({ decision: "keep", reason: "Shared inbox" });
  });

  it("previews another default style on request", async () => {
    const user = userEvent.setup();
    const fetchMock = renderScreen({});
    await user.click(await screen.findByRole("tab", { name: "Black Out" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("style=blackout"))).toBe(true));
  });
});

// web W15
describe("Samples by page or message", () => {
  const PLACES = [{ file_id: "f2", name: "form.pdf", unavailable_reason: null, not_redacted_reason: null, checked_on_redaction: false, places: [
    { key: "page/1", label: "Page 1", count: 4, redact: 4, keep: 0 },
    { key: "page/2", label: "Page 2", count: 1, redact: 1, keep: 0 }] },
    { file_id: "f3", name: "bundle.zip", unavailable_reason: "format_not_previewable", not_redacted_reason: null, checked_on_redaction: false, places: [
      { key: "zip/1/text", label: "Member 1 · Text", count: 1, redact: 1, keep: 0 }] }];
  const row = (o: string, file: string, key: string, where: string) => ({ ...preview().rows[0], occurrence_id: o,
    file_id: file, place_key: key, place: key, where });
  const answer = (rows = [row("a", "f2", "page/1", "Page 1 · page text")]) => preview({ places: PLACES, rows, rows_total: rows.length });
  const samples = async () => (await screen.findByRole("heading", { name: "Samples" })).closest("section")!;
  const calls = (fetchMock: ReturnType<typeof mockFetch>) =>
    fetchMock.mock.calls.map(([u]) => String(u)).filter((u) => u.includes("/preview?"));

  it("shows the first findings of every place by default, and where each one is", async () => {
    const fetchMock = renderScreen({ "GET /v1/upload-scans/s1/preview": answer() });
    const table = await screen.findByRole("table", { name: "Findings" });
    expect(within(table).getByText("Page 1 · page text")).toBeTruthy();
    expect(calls(fetchMock)[0]).toContain("first=3");
    expect(screen.getByRole("button", { name: "First from each place" }).getAttribute("aria-pressed")).toBe("true");
    expect(within(await samples()).getByText(/Preview isn't available for this file type/)).toBeTruthy();  // bundle.zip
  });

  it("shows one place's findings when a reviewer picks it, from its first page", async () => {
    const user = userEvent.setup();
    const fetchMock = renderScreen({ "GET /v1/upload-scans/s1/preview": answer() });
    const pick = await screen.findByRole("button", { name: "form.pdf, Page 2: 1 finding" });
    await user.click(pick);
    await waitFor(() => expect(calls(fetchMock).at(-1)).toContain("file=f2&place=page%2F2"));
    expect(calls(fetchMock).at(-1)).toContain("page=1");
    expect(calls(fetchMock).at(-1)).not.toContain("first=");
    expect(pick.getAttribute("aria-pressed")).toBe("true");
    await user.click(screen.getByRole("button", { name: "form.pdf" }));
    await waitFor(() => expect(calls(fetchMock).at(-1)).toMatch(/file=f2$/));
  });

  it("counts the places this visit has shown, never storing them", async () => {
    const fetchMock = renderScreen({ "GET /v1/upload-scans/s1/preview": answer([
      row("a", "f2", "page/1", "Page 1 · page text"), row("b", "f3", "zip/1/text", "Member 1 · Text")]) });
    expect(within(await samples()).getByText(/You have looked at/).textContent).toContain("1 of 2 pages and messages");
    expect(screen.getByRole("button", { name: "form.pdf, Page 1: 4 findings, looked at" })).toBeTruthy();
    // Review of PR #57: bundle.zip can't be previewed, so its places are not in the count.
    expect(screen.getByRole("button", { name: "form.pdf, Page 2: 1 finding" })).toBeTruthy();
    expect(fetchMock.mock.calls.every(([, init]) => !init?.method || init.method === "GET")).toBe(true);
  });
});

// web W15
describe("Compare with", () => {
  const compared = preview({ compare: "asterisks", rows: preview().rows.map((r) => ({
    ...r, after_compare: r.decision === "keep" ? null : "****.******@*******.***", style_compare: r.style && "asterisks" })) });

  it("shows a second style beside the one to apply, and keeps the approval as it is", async () => {
    const user = userEvent.setup();
    const fetchMock = renderScreen({ "POST /v1/upload-scans/s1/approve": { run_id: "r1", state: "queued" } });
    await user.click(await screen.findByRole("checkbox"));
    const group = screen.getByRole("group", { name: "Compare with" });
    await user.click(within(group).getByRole("button"));
    await user.click(within(group).getByRole("option", { name: "Compare with Asterisks" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("compare=asterisks"))).toBe(true));
    expect(screen.getByRole("checkbox").getAttribute("aria-checked")).toBe("true");  // still ticked
    await user.click(screen.getByRole("button", { name: /Approve and Run/ }));
    await screen.findByText("Results page");
    expect(bodyOf(fetchMock, "POST", "/approve")).toEqual({ style: "label", hashes: HASHES, confirm: true });
  });

  it("adds a With column, and a kept finding is as is in both", async () => {
    renderScreen({ "GET /v1/upload-scans/s1/preview": compared });
    const table = await screen.findByRole("table", { name: "Findings" });
    expect(within(table).getByRole("columnheader", { name: "With Asterisks" })).toBeTruthy();
    expect(within(table).getByText("****.******@*******.***")).toBeTruthy();
    expect(within(table).getAllByText("Kept as is")).toHaveLength(2);
  });

  it("offers no comparison with the style already applied, and drops it when that style is applied", async () => {
    const user = userEvent.setup();
    renderScreen({});
    const group = await screen.findByRole("group", { name: "Compare with" });
    await user.click(within(group).getByRole("button"));
    expect(within(group).queryByRole("option", { name: "Compare with Label" })).toBeNull();
    await user.click(within(group).getByRole("option", { name: "Compare with Black Out" }));
    await user.click(screen.getByRole("tab", { name: "Black Out" }));
    expect(within(screen.getByRole("group", { name: "Compare with" })).getByRole("button").textContent)
      .toContain("Compare with: nothing");
  });
});

// web W15
describe("Approval copy", () => {
  const answer = preview({
    totals: { redact: 6, keep: 3, keep_needs_review: 2 },
    types: [{ entity: "EMAIL", type_name: "Email address", count: 4, redact: 4, keep: 0,
              rule: { decision: "redact", style: "blackout", reason: null } },
            { entity: "PHONE", type_name: "Phone number", count: 4, redact: 1, keep: 3,
              rule: { decision: "redact", style: "label", reason: null } }],  // the style applied: not "otherwise"
    places: [{ file_id: "f1", name: "notes.txt", unavailable_reason: null, not_redacted_reason: null, checked_on_redaction: false,
               places: [{ key: "text", label: "Text", count: 7, redact: 4, keep: 3 }] },
             { file_id: "f2", name: "people.xml", unavailable_reason: "format_not_previewable", not_redacted_reason: null, checked_on_redaction: false,
               places: [{ key: "xml", label: "Fields", count: 1, redact: 1, keep: 0 }] },
             { file_id: "f3", name: "bundle.zip", unavailable_reason: "format_not_previewable",
               not_redacted_reason: "format_not_supported", checked_on_redaction: false,
               places: [{ key: "zip/1/text", label: "Member 1 · Text", count: 1, redact: 1, keep: 0 }] }] });

  it("names the style, the types set otherwise, what still needs review and what wasn't seen", async () => {
    renderScreen({ "GET /v1/upload-scans/s1/preview": answer });
    const text = await screen.findByText(/and remove the parts listed/);
    expect(text.textContent).toBe("Redact 5 findings in 2 files with Label (1 data type set otherwise), keep 3 findings "
      + "(2 of them still need review), and remove the parts listed. 1 finding marked Redact is in files that get "
      + "no redacted copy (listed below). You have looked at 1 of 1 page and message. Your original files stay untouched.");
    expect(screen.getByRole("button", { name: "Approve and Run" })).toBeTruthy();  // the button's name stays
  });

  // Review of PR #57: a file the redaction run refuses is never said to be redacted.
  it("says which files won't be redacted, apart from those only not previewed", async () => {
    renderScreen({ "GET /v1/upload-scans/s1/preview": answer });
    const refused = await screen.findByRole("note", { name: "Files that won't be redacted" });
    expect(refused.textContent).toContain("bundle.zip: Redaction for this file type isn't available yet");
    expect(refused.textContent).not.toContain("people.xml");
    const unseen = screen.getByText(/their findings are redacted all the same/).closest("div")!;
    expect(unseen.textContent).toContain("people.xml: Preview isn't available for this file type");
    expect(unseen.textContent).not.toContain("bundle.zip");
  });

  // Review of PR #57: a place whose values couldn't be read hasn't been looked at.
  it("counts only places whose values were shown", async () => {
    const row = preview().rows[0];
    const readable = answer.places.map((f) => f.file_id === "f2" ? { ...f, unavailable_reason: null } : f);
    renderScreen({ "GET /v1/upload-scans/s1/preview": { ...answer, places: readable, rows: [
      row, { ...row, occurrence_id: "x", file_id: "f2", place_key: "xml", masked: null,
             unavailable_reason: "source_unavailable" }] } });  // read, but the read failed
    expect((await screen.findByText(/and remove the parts listed/)).textContent)
      .toContain("You have looked at 1 of 2 pages and messages.");
  });

  // Review of PR #57: a partly scanned file is checked only when its copy is made.
  it("says a partly scanned file is redacted only if its copy leaves out what wasn't scanned", async () => {
    renderScreen({ "GET /v1/upload-scans/s1/preview": { ...answer, places: [...answer.places,
      { file_id: "f4", name: "thread.eml", unavailable_reason: null, not_redacted_reason: null,
        checked_on_redaction: true, places: [{ key: "eml/headers", label: "Email headers", count: 1, redact: 1, keep: 0 }] }] } });
    const note = (await screen.findByText(/Part of these files wasn't scanned/)).closest("div")!;
    expect(note.textContent).toContain("thread.eml: Part of the file wasn't scanned");
    expect(note.textContent).not.toContain("notes.txt");
  });

  // Review of PR #57: a request that fails after the first one is said, not hidden.
  it("says when a later preview request fails, and that the rows are from before", async () => {
    const user = userEvent.setup();
    let calls = 0;
    renderScreen({ "GET /v1/upload-scans/s1/preview": () => (++calls === 1 ? answer
      : new Response(JSON.stringify({ detail: "pseudonym_key_not_configured" }), { status: 409 })) });
    const group = await screen.findByRole("group", { name: "Compare with" });
    await user.click(within(group).getByRole("button"));
    await user.click(within(group).getByRole("option", { name: "Compare with Black Out" }));
    expect((await screen.findByRole("alert")).textContent).toContain("The findings below are from before that change.");
  });
});

// web W15 (K6)
describe("Show in context", () => {
  const FILES = { ...SCAN, files: [{ id: "f1", name: "notes.txt", extension: ".txt", findings_count: 1 },
                                   { id: "f2", name: "form.pdf", extension: ".pdf", findings_count: 1 }] } as Scan;
  const rows = [
    { ...preview().rows[0] },
    { ...preview().rows[0], occurrence_id: "p1", file_id: "f2", file_name: "form.pdf", place: "Page 2",
      place_key: "page/2", where: "Page 2 · page text", type_name: "Person" }];
  const doc = (id: string) => ({ file_id: id, name: "x", original: false, unplaced: [], unavailable_reason: null,
    sections: [{ locus: "text", where: "Text", text: "XXXX", output: "text", redactions: [],
                 spans: [{ occurrence_id: "o1", start: 0, end: 4, entity: "EMAIL", type_name: "Email address",
                           category: "pi", detectors: ["rules"], validation: "format", score: null,
                           decision: "redact", needs_review: false, where: "Text", style: "label", after: "[EMAIL]" }] }] });
  const page = { file_id: "f2", name: "form.pdf", page: 2, pages: 3, method: "pdf_native", width: 10, height: 10,
    before: btoa("x"), after: btoa("x"), after_reason: null, detections: [], redactions: [], unplaced: [],
    unavailable_reason: null };
  function show(role: "reviewer" | "viewer") {
    const fetchMock = mockFetch({
      "GET /v1/upload-scans/s1/preview": preview({ rows }),
      "GET /v1/upload-scans/s1/files/f1/document": doc("f1"), "GET /v1/upload-scans/s1/files/f2/document": doc("f2"),
      "GET /v1/upload-scans/s1/files/f2/pages/2": page,
      "GET /v1/upload-scans/s1/files/f2/pages/3": { ...page, page: 3 },
      "GET /v1/upload-scans/s1/files/f2/pages/1": { ...page, page: 1 },
    });
    render(<AsRole role={role}><MemoryRouter><AnnouncerProvider><PreviewScreen scan={FILES} /></AnnouncerProvider></MemoryRouter></AsRole>);
    return fetchMock;
  }
  const urls = (fetchMock: ReturnType<typeof mockFetch>) => fetchMock.mock.calls.map(([u]) => String(u));

  it("opens a PDF finding's page in the side by side, through the recorded page route", async () => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:p"), revokeObjectURL: vi.fn() }));
    const fetchMock = show("reviewer");
    expect(urls(fetchMock).some((u) => u.includes("/pages/"))).toBe(false);  // never without asking
    await userEvent.setup().click(await screen.findByRole("button",
      { name: "Show this Person in context, form.pdf, Page 2 · page text" }));
    await waitFor(() => expect(urls(fetchMock).some((u) => u.includes("/files/f2/pages/2"))).toBe(true));
    expect(screen.getByRole("tab", { name: /form\.pdf/ }).getAttribute("aria-selected")).toBe("true");
  });

  // Review of PR #57: asked again after moving pages, it goes back to the finding's page.
  it("goes back to the finding's page when asked again", async () => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:p"), revokeObjectURL: vi.fn() }));
    const fetchMock = show("reviewer");
    const user = userEvent.setup();
    const context = await screen.findByRole("button", { name: "Show this Person in context, form.pdf, Page 2 · page text" });
    await user.click(context);
    const side = screen.getByRole("heading", { name: "Side by Side" }).closest("section")!;
    await user.click(await within(side).findByRole("button", { name: "Next page" }));
    await waitFor(() => expect(urls(fetchMock).some((u) => u.includes("/pages/3"))).toBe(true));
    const before = urls(fetchMock).filter((u) => u.includes("/pages/2")).length;
    await user.click(context);
    await waitFor(() => expect(urls(fetchMock).filter((u) => u.includes("/pages/2")).length).toBe(before + 1));
  });

  // Review of PR #57: the page view is the reviewer's choice; a text finding doesn't turn it off.
  it("keeps the page view on after showing a text finding, and opens a PDF at page 1 again", async () => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:p"), revokeObjectURL: vi.fn() }));
    const fetchMock = show("reviewer");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Show this Person in context, form.pdf, Page 2 · page text" }));
    await waitFor(() => expect(urls(fetchMock).some((u) => u.includes("/files/f2/pages/2"))).toBe(true));
    await user.click(screen.getByRole("button", { name: "Show this Email address in context, notes.txt, Text" }));
    await user.click(screen.getByRole("tab", { name: /form\.pdf/ }));
    await waitFor(() => expect(urls(fetchMock).some((u) => u.includes("/files/f2/pages/1"))).toBe(true));
  });

  it("selects a text finding in its file, as shapes", async () => {
    const fetchMock = show("reviewer");
    await screen.findByRole("tab", { name: /notes\.txt/ });
    await userEvent.setup().click(await screen.findByRole("button",
      { name: "Show this Email address in context, notes.txt, Text" }));
    await waitFor(() => expect(screen.getByRole("button", { name: /XXXX \(Email address\)/ })
      .getAttribute("aria-pressed")).toBe("true"));
    expect(urls(fetchMock).some((u) => u.includes("original=true") || u.includes("/pages/"))).toBe(false);
  });

  it("is not offered to a viewer", async () => {
    show("viewer");
    await screen.findByRole("table", { name: "Findings" });
    expect(screen.queryByRole("button", { name: /in context/ })).toBeNull();
  });
});

// gap T33
describe("Findings that need review", () => {
  const unsure = preview({ totals: { redact: 1, keep: 1, keep_needs_review: 1 } });
  unsure.rows[1] = { ...unsure.rows[1], decision: "keep", reason: null, provenance: "default:needs_review",
                     partly_redacted: false };

  it("start as kept, say so, and can be redacted with one click", async () => {
    const fetchMock = renderScreen({ "GET /v1/upload-scans/s1/preview": unsure,
                                     "PUT /v1/upload-scans/s1/decisions/findings/o2": { decision: "redact" } });
    const table = await screen.findByRole("table", { name: "Findings" });
    expect(within(table).getByText("Kept (needs review)")).toBeTruthy();
    expect(screen.getByRole("note").textContent).toContain("1 of the kept findings need review.");
    await userEvent.setup().click(
      within(table).getByRole("button", { name: "Redact this Phone number in notes.txt" }));
    await waitFor(() => expect(bodyOf(fetchMock, "PUT", "/decisions/findings/o2")).toEqual({ decision: "redact" }));
  });

  it("offer no Redact button to a viewer, who still sees they are kept", async () => {
    mockFetch({ "GET /v1/upload-scans/s1/preview": unsure });
    render(
      <AsRole role="viewer">
        <MemoryRouter><AnnouncerProvider><PreviewScreen scan={SCAN} /></AnnouncerProvider></MemoryRouter>
      </AsRole>);
    const table = await screen.findByRole("table", { name: "Findings" });
    expect(within(table).getByText("Kept (needs review)")).toBeTruthy();
    expect(within(table).queryByRole("button", { name: /Redact this/ })).toBeNull();
  });

  it("show no note when nothing needs review", async () => {
    renderScreen({});
    await screen.findByRole("table", { name: "Findings" });
    expect(screen.queryByRole("note")).toBeNull();
  });
});

describe("Decisions table", () => {
  it("labels each Select and needs a reason to keep a whole type", async () => {
    const user = userEvent.setup();
    const fetchMock = renderScreen({ "PUT /v1/upload-scans/s1/decisions/types/PHONE": { decision: "keep" } });
    const group = await screen.findByRole("group", { name: "Decision for Phone number" });
    await user.click(within(group).getByRole("button", { name: /Redact \(default style\)/ }));
    await user.click(within(group).getByRole("option", { name: "Keep" }));
    const reason = screen.getByLabelText(/Reason for keeping every Phone number/);
    await user.type(reason, "Company helpline");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(bodyOf(fetchMock, "PUT", "/decisions/types/PHONE")).toEqual({ decision: "keep", reason: "Company helpline" });
  });
});

describe("Will Also Be Removed", () => {
  it("names each file and what its copy drops", async () => {
    mockFetch({ "GET /v1/upload-scans/s1/preview": preview({ removals: [
      { file_id: "f1", name: "notes.txt", items: [] },
      { file_id: "f2", name: "people.xml", items: ["1 comment", "the document type declaration"] }] }) });
    render(<MemoryRouter><AnnouncerProvider><PreviewScreen scan={SCAN} /></AnnouncerProvider></MemoryRouter>);
    const section = (await screen.findByRole("heading", { name: "Will Also Be Removed" })).closest("section")!;
    expect(section.textContent).toContain("people.xml: 1 comment, the document type declaration");
    expect(section.textContent).toContain("Other files: nothing else is removed.");
  });

  it("is read-only for a viewer: no decisions, and Approve stays off", async () => {
    const user = userEvent.setup();
    mockFetch({ "GET /v1/upload-scans/s1/preview": preview() });
    render(
      <AsRole role="viewer">
        <MemoryRouter><AnnouncerProvider><PreviewScreen scan={SCAN} /></AnnouncerProvider></MemoryRouter>
      </AsRole>);
    const findings = await screen.findByRole("table", { name: "Findings" });
    expect(within(findings).getByText("XXXX.XXXXXX@XXXXXXX.XXX")).toBeTruthy();  // still readable
    expect(within(findings).queryByRole("button", { name: /Keep this/ })).toBeNull();
    expect(within(findings).queryByRole("button", { name: /Undo the decision/ })).toBeNull();
    const decisions = screen.getByRole("table", { name: "Decisions" });
    expect(within(decisions).queryByLabelText("Decision for Email address")).toBeNull();
    expect(within(decisions).getAllByText("Redact (default style)")).toHaveLength(2);
    await user.click(screen.getByRole("checkbox"));
    expect((screen.getByRole("button", { name: "Approve and Run" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(
      "You are signed in as a viewer. Changing a decision or approving a redaction needs a reviewer.")).toBeTruthy();
  });

  // web W89: the canvas's pager over the places, and the per-type style note
  it("pages through the samples one place at a time, and names the types with their own style", async () => {
    const user = userEvent.setup();
    const fetchMock = renderScreen({ "GET /v1/upload-scans/s1/preview": preview({
      places: [{ file_id: "f1", name: "notes.txt", unavailable_reason: null, not_redacted_reason: null, checked_on_redaction: false,
                 places: [{ key: "page/1", label: "Page 1", count: 1, redact: 1, keep: 0 },
                          { key: "page/2", label: "Page 2", count: 1, redact: 1, keep: 0 }] }],
      types: [{ entity: "PHONE", type_name: "Phone number", count: 1, redact: 1, keep: 0,
                rule: { decision: "redact", style: "partial", reason: null } }] }) });
    const pager = await screen.findByRole("group", { name: "Samples" });
    expect(pager.textContent).toContain("First findings of every place · 2 samples");
    expect(screen.getByRole("note").textContent).toBe("Phone number keep their own style because of your per-type overrides.");
    await user.click(within(pager).getByRole("button", { name: "Next sample" }));
    expect(pager.textContent).toContain("Sample 1 of 2 · notes.txt, Page 1");
    await user.click(within(pager).getByRole("button", { name: "Next sample" }));
    expect(pager.textContent).toContain("Sample 2 of 2 · notes.txt, Page 2");
    expect((within(pager).getByRole("button", { name: "Next sample" }) as HTMLButtonElement).disabled).toBe(true);
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes("page%2F2"))).toBe(true));
  });
});
