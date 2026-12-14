import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { FilePage } from "../api/types";
import { mockFetch } from "../test/mockApi";
import { lineBoxes, DocumentPages } from "./DocumentViewer";

const PIXEL = btoa("jpeg-bytes");
const span = { start: 0, end: 5, detectors: ["rules"], validation: "checksum", needs_review: false,
               where: "Page 1 · read from the picture" };
const PAGE: FilePage = {
  file_id: "f1", name: "scan.png", page: 1, pages: 2, method: "image_ocr", width: 1000, height: 800,
  before: PIXEL, after: PIXEL, after_reason: null,
  detections: [
    { ...span, occurrence_id: "o1", entity: "EMAIL", type_name: "Email address", category: "pi", score: null,
      decision: "redact", shape: "XXXX@XXXX.XXX", rects: [[0.1, 0.1, 0.3, 0.14]] },
    { ...span, occurrence_id: "o2", entity: "PHONE", type_name: "Phone number", category: "pi", score: 0.62,
      decision: "keep", needs_review: true, shape: "+XX XXXXX XXXXX",
      rects: [[0.1, 0.2, 0.13, 0.24], [0.14, 0.2, 0.2, 0.24], [0.21, 0.2, 0.28, 0.24]] },
  ],
  redactions: [{ entity: "EMAIL", rects: [[0.1, 0.1, 0.3, 0.14]], occurrence_ids: ["o1"] }],
  unplaced: [], unavailable_reason: null,
};

beforeEach(() => {
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:page"), revokeObjectURL: vi.fn() }));
});
afterEach(() => { vi.unstubAllGlobals(); });

// web W40
describe("DocumentPages", () => {
  it("joins a line's word boxes into one box", () => {
    expect(lineBoxes([[0.21, 0.2, 0.28, 0.24], [0.1, 0.2, 0.13, 0.24], [0.1, 0.5, 0.2, 0.54]]))
      .toEqual([[0.1, 0.2, 0.28, 0.24], [0.1, 0.5, 0.2, 0.54]]);
  });

  it("draws what was found and what the copy holds, fetching the page once", async () => {
    const fetchMock = mockFetch({ "GET /v1/upload-scans/s1/files/f1/pages/1": PAGE });
    const onPick = vi.fn();
    const { rerender } = render(<DocumentPages scanId="s1" fileId="f1" style="label" selection={null} onPick={onPick} />);
    expect(await screen.findByRole("img", { name: "Page 1, with what was found marked" })).toBeTruthy();
    expect(screen.getByRole("img", { name: "Page 1 as the redacted copy will hold it" })).toBeTruthy();
    // Before: shapes and types, never values; three word boxes on one line are one box
    const email = screen.getByRole("button", { name: "Email address, to redact" });
    expect(email.textContent).toContain("XXXX@XXXX.XXX");
    expect(screen.getByRole("button", { name: "Phone number 62%, kept" }).className).toContain("pv-hit--review");
    // After: the black box, and the kept value left as is
    expect(screen.getByRole("button", { name: "Email address, covered by a black box" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Phone number, left as it is" }).textContent).toContain("Left as is");
    expect(screen.getByText("1 to redact · 1 left as is")).toBeTruthy();
    expect(screen.getByText(/An image has no text to write a label into/)).toBeTruthy();
    // The file bar, as in the mockup: kind, name, page, how the text was read, which view, zoom
    expect(screen.getAllByText("Image · page 1 of 2")).toHaveLength(2);
    expect(screen.getAllByText("Text read from image")).toHaveLength(2);
    expect(screen.getByText("Detection view")).toBeTruthy();
    expect(screen.getByText("Redacted copy")).toBeTruthy();

    await userEvent.click(email);
    expect(onPick).toHaveBeenCalledWith("o1");
    // A new render with the same file, page and style is not another view (each view is recorded)
    rerender(<DocumentPages scanId="s1" fileId="f1" style="label" selection="o1" onPick={onPick} />);
    expect(fetchMock.mock.calls.filter(([u]) => String(u).includes("/pages/"))).toHaveLength(1);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/upload-scans/s1/files/f1/pages/1?style=label");
  });

  it("moves between pages", async () => {
    const fetchMock = mockFetch({
      "GET /v1/upload-scans/s1/files/f1/pages/1": PAGE,
      "GET /v1/upload-scans/s1/files/f1/pages/2": { ...PAGE, page: 2, detections: [], redactions: [] },
    });
    render(<DocumentPages scanId="s1" fileId="f1" selection={null} onPick={() => {}} panes="detection" />);
    await screen.findByText("Page 1 of 2");
    expect(screen.queryByRole("heading", { name: /After/ })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(await screen.findByText("Page 2 of 2")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Next page" })).toHaveProperty("disabled", true);
    expect(fetchMock.mock.calls.map(([u]) => String(u))).toEqual([
      "/api/v1/upload-scans/s1/files/f1/pages/1", "/api/v1/upload-scans/s1/files/f1/pages/2"]);
  });

  // web W96: Detection Review's panes: Original File (shapes in place, no boxes) beside What We
  // Detect (the boxes); Show Values takes the shapes away and asks for the values, once
  it("shows the original page beside what was detected", async () => {
    const fetchMock = mockFetch({ "GET /v1/upload-scans/s1/files/f1/pages/1": PAGE });
    const { container } = render(<DocumentPages scanId="s1" fileId="f1" selection={null} onPick={() => {}}
                                                panes="detection" canShowValues />);
    const original = (await screen.findByRole("heading", { name: "Original File" })).closest("section")!;
    const detected = screen.getByRole("heading", { name: "What We Detect" }).closest("section")!;
    expect(within(original).queryAllByRole("button")).toHaveLength(0);
    expect(original.querySelectorAll(".pv-orig").length).toBeGreaterThan(0);
    expect(within(detected).getAllByRole("button").length).toBeGreaterThan(0);
    expect(within(original).getByText("Original")).toBeTruthy();
    expect(within(detected).getByText("Detection view")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Show Values" }));
    await screen.findByRole("button", { name: "Hide Values" });
    expect(container.querySelectorAll(".pv-orig")).toHaveLength(0);
    expect(fetchMock.mock.calls.map(([u]) => String(u))).toEqual([
      "/api/v1/upload-scans/s1/files/f1/pages/1", "/api/v1/upload-scans/s1/files/f1/pages/1?values=true"]);
  });

  it("zooms both sides together", async () => {
    mockFetch({ "GET /v1/upload-scans/s1/files/f1/pages/1": PAGE });
    const { container } = render(<DocumentPages scanId="s1" fileId="f1" selection={null} onPick={() => {}} />);
    await screen.findByText("Page 1 of 2");
    expect(screen.getAllByText("100%")).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Zoom out" })).toHaveProperty("disabled", true);
    await userEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(screen.getAllByText("150%")).toHaveLength(2);
    expect([...container.querySelectorAll<HTMLElement>(".pv-sheet")].map((s) => s.style.width)).toEqual(["150%", "150%"]);
  });

  it("says why a page can't be shown", async () => {
    mockFetch({ "GET /v1/upload-scans/s1/files/f1/pages/1": {
      ...PAGE, before: null, after: null, detections: [], redactions: [], unavailable_reason: "source_map_mismatch" } });
    render(<DocumentPages scanId="s1" fileId="f1" selection={null} onPick={() => {}} />);
    expect(await screen.findByText(/The page reads differently now than when it was scanned/)).toBeTruthy();
    expect(screen.queryByRole("img")).toBeNull();
  });
});
