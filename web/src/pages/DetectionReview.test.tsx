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
    detectors: ["gliner2/2.1.0"], validation: "label_nearby", score: 0.94, decision: "redact", needs_review: false },
  { occurrence_id: "o2", start: 32, end: 42, entity: "PAYMENT_CARD", type_name: "Payment card number",
    category: "pfi", detectors: ["gliner2/2.1.0"], validation: "review_band", score: 0.58, decision: "keep",
    needs_review: true },
];
const TEXT = "Full name: Asha Verma\nServices: Debit card";
const SHAPED = "XXXX XXXX: XXXX XXXXX\nXXXXXXXX: XXXXX XXXX";
const doc = (original: boolean): FileDocument => ({ file_id: "f2", name: "form.pdf", original,
  sections: [{ locus: "pdf/page/1/form", text: original ? TEXT : SHAPED, spans: SPANS as FileDocument["sections"][0]["spans"] }],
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

// web W33 (K20)
describe("Detection Review", () => {
  it("opens the first file with detections, as shapes with labels, the original hidden", async () => {
    const fetchMock = routes();
    renderPage();
    const labels = (await screen.findByRole("heading", { name: "Detections" })).closest("section")!;
    expect(labels.textContent).toContain("XXXX XXXX: [PERSON] 94%");
    expect(labels.textContent).toContain("[PAYMENT CARD NUMBER] 58%");
    expect(screen.getByText("The original is hidden")).toBeTruthy();
    expect(document.body.textContent).not.toContain("Asha");
    expect(fetchMock.mock.calls.map(([u]) => String(u)).filter((u) => u.includes("/document")))
      .toEqual(["/api/v1/upload-scans/s1/files/f2/document"]);
    const table = screen.getByRole("table");
    expect(within(table).getAllByRole("row")).toHaveLength(3);
    expect(within(table).getByText("NEEDS REVIEW")).toBeTruthy();
    expect(within(table).getByText("Label nearby")).toBeTruthy();
  });

  // web K6: the original, for a reviewer who asks; fetched once, not polled
  it("shows the original next to the labels when a reviewer asks", async () => {
    const user = userEvent.setup();
    const fetchMock = mockFetch({
      "GET /v1/upload-scans/s1": SCAN,
      "GET /v1/upload-scans/s1/files/f2/document": () => doc(false),
    });
    renderPage();
    await screen.findByText("The original is hidden");
    fetchMock.mockImplementation(async (url: string) => new Response(JSON.stringify(
      String(url).includes("/document") ? doc(String(url).includes("original=true")) : SCAN), { status: 200 }));
    await user.click(screen.getByRole("button", { name: /Show Original/ }));
    const original = (await screen.findByRole("heading", { name: "Original" })).closest("section")!;
    await waitFor(() => expect(original.textContent).toContain("Full name: Asha Verma"));
    expect(original.textContent).toContain("recorded on the scan's activity");
    const labels = screen.getByRole("heading", { name: "Detections" }).closest("section")!;
    expect(labels.textContent).toContain("Full name: [PERSON] 94%");
    expect(fetchMock.mock.calls.filter(([u]) => String(u).includes("original=true"))).toHaveLength(1);
  });

  it("highlights a detection on both sides and in the table when one is selected", async () => {
    const user = userEvent.setup();
    routes();
    renderPage();
    const pick = await screen.findByRole("button", { name: "Person, 94% confidence" });
    await user.click(pick);
    expect(pick.getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "Person" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("lights up the outer detection when one inside it is selected", async () => {
    const user = userEvent.setup();
    const first = { ...SPANS[0], occurrence_id: "o3", start: 11, end: 15, entity: "FIRST_NAME", type_name: "First name" };
    mockFetch({ "GET /v1/upload-scans/s1": SCAN, "GET /v1/upload-scans/s1/files/f2/document": () => ({
      ...doc(false), sections: [{ locus: "pdf/page/1/form", text: SHAPED, spans: [SPANS[0], first, SPANS[1]] }] }) });
    renderPage();
    const table = await screen.findByRole("table");
    await user.click(within(table).getByRole("button", { name: "First name" }));
    expect(screen.getByRole("button", { name: "Person, 94% confidence" }).getAttribute("aria-pressed")).toBe("true");
  });

  // web K6, K18: viewers never see the original
  it("offers no Show Original to a viewer", async () => {
    routes();
    renderPage("viewer");
    await screen.findByText("The original is hidden");
    expect(screen.queryByRole("button", { name: /Show Original/ })).toBeNull();
    expect(screen.queryByRole("link", { name: "Start Redaction Job" })).toBeNull();
  });

  it("says why a file can't be shown", async () => {
    mockFetch({ "GET /v1/upload-scans/s1": SCAN, "GET /v1/upload-scans/s1/files/f2/document":
      { ...doc(false), sections: [], unavailable_reason: "format_not_viewable" } });
    renderPage();
    expect((await screen.findByRole("status")).textContent).toContain("can't be shown as text yet");
  });
});
