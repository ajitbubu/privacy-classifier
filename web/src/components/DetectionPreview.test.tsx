/** gap T74: Configure's Detection Preview narrows the server's candidates to the choices, live. */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import "../ds";
import type { DetectionPreview as Preview } from "../api/types";
import { CATALOG } from "../test/catalog";
import { mockFetch } from "../test/mockApi";
import { defaultSetup, type Setup } from "../setup";
import { DetectionPreview, resultOf } from "./DetectionPreview";

afterEach(() => vi.unstubAllGlobals());

const VIEW: Preview = {
  file_id: "f1", name: "notes.txt", place: "Text", more_places: false, read_from_image: false,
  sections: [{ segment_id: "s1", where: "Text", text: "XXXXX: XXXX.XXXXXX@XXXXXXX.XXX\nXXX XXXX XXXX XXXX" }],
  candidates: [
    { segment_id: "s1", start: 7, end: 30, entity: "EMAIL", type_name: "Email address", category: "pi",
      source: "rules", score: null, validation: "format", review: false, kept: { strict: false, balanced: true, broad: true },
      rects: [] },
    { segment_id: "s1", start: 35, end: 49, entity: "BANK_ACCOUNT", type_name: "Bank account number", category: "pfi",
      source: "rules", score: null, validation: "broad", review: true, kept: { strict: false, balanced: false, broad: true },
      rects: [] },
  ],
  page: null, unavailable_reason: null, places: ["Text"], place_index: 0,
};

function show(setup: Setup, extra: Partial<Parameters<typeof DetectionPreview>[0]> = {}) {
  const fetchMock = mockFetch({ "POST /v1/upload-scans/s1/files/f1/detection-preview": VIEW });
  const view = render(<DetectionPreview scanId="s1" files={[{ id: "f1", name: "notes.txt" }]} setup={setup}
                                        onTurnOn={() => {}} onMode={() => {}} {...extra} />);
  return { fetchMock, ...view };
}

describe("Detection Preview (gap T74)", () => {
  it("works out what the choices keep from each candidate's levels", () => {
    const base = { ...defaultSetup(CATALOG), selected: ["EMAIL", "BANK_ACCOUNT"] };
    expect(resultOf(VIEW.candidates[0], { ...base, mode: "balanced" })).toBe("hit");
    expect(resultOf(VIEW.candidates[0], { ...base, mode: "strict" })).toBe("low");
    expect(resultOf(VIEW.candidates[1], { ...base, mode: "broad" })).toBe("hit");
    expect(resultOf(VIEW.candidates[0], { ...base, selected: ["PHONE"] })).toBe("off");
  });

  it("asks once, then counts, marks and offers the fix for the current choices", async () => {
    const user = userEvent.setup();
    const onTurnOn = vi.fn();
    const onMode = vi.fn();
    const setup = { ...defaultSetup(CATALOG), selected: ["EMAIL"], mode: "balanced" as const };
    const { fetchMock, rerender } = show(setup, { onTurnOn, onMode });
    // web W103: the first file is previewed when the page opens (the canvas shows a result)
    const counts = await screen.findByText("Detected with these settings");
    expect(counts.closest("dl")!.textContent).toBe(
      "Detected with these settings1Found, but below your confidence level0Not looked for: data type is off1");
    expect(document.body.textContent).not.toContain("@example");  // shapes only
    const table = screen.getByRole("table", { name: "Detection Preview findings" });
    expect(within(table).getByText("Missed · type is off")).toBeTruthy();
    await user.click(within(table).getByRole("button", { name: "Turn On" }));
    expect(onTurnOn).toHaveBeenCalledWith("BANK_ACCOUNT");
    // the bank account turned on: below Balanced, which Broad keeps
    rerender(<DetectionPreview scanId="s1" files={[{ id: "f1", name: "notes.txt" }]} onTurnOn={onTurnOn} onMode={onMode}
                               setup={{ ...setup, selected: ["EMAIL", "BANK_ACCOUNT"] }} />);
    expect(screen.getByText("Missed · below Balanced")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Use Broad" }));
    expect(onMode).toHaveBeenCalledWith("broad");
    expect(fetchMock).toHaveBeenCalledTimes(1);  // the choices changed; nothing was asked again
    expect(screen.getByText(/Finding none\s+here doesn't mean the file holds no personal data/)).toBeTruthy();
  });

  it("says why a file can't be previewed, without counts", async () => {
    mockFetch({ "POST /v1/upload-scans/s1/files/f1/detection-preview": { ...VIEW, candidates: [], sections: [],
                                                                         unavailable_reason: "place_too_long_to_preview" } });
    render(<DetectionPreview scanId="s1" files={[{ id: "f1", name: "notes.txt" }]} setup={defaultSetup(CATALOG)}
                             onTurnOn={() => {}} onMode={() => {}} />);
    expect(await screen.findByText(/too long to preview\. The scan reads it in full\./)).toBeTruthy();
    expect(screen.queryByText("Detected with these settings")).toBeNull();
  });
});

// web W103 (the canvas's 02): another page of the file, picked; the page zooms
describe("Detection Preview, pages and zoom (web W103)", () => {
  it("previews the page picked, and zooms the page", async () => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:p"), revokeObjectURL: vi.fn() }));
    const user = userEvent.setup();
    const pdf = (at: number) => ({ ...VIEW, name: "form.pdf", place: `Page ${at + 1}`, places: ["Page 1", "Page 2", "Page 3"],
      place_index: at, page: { page: at + 1, pages: 3, method: "pdf_native", before: btoa("x"), unavailable_reason: null } });
    const fetchMock = mockFetch({ "POST /v1/upload-scans/s1/files/f1/detection-preview":
      () => pdf(fetchMock.mock.calls.length > 1 ? 1 : 0) });
    const { container } = render(<DetectionPreview scanId="s1" files={[{ id: "f1", name: "form.pdf" }]}
      setup={{ ...defaultSetup(CATALOG), selected: ["EMAIL"] }} onTurnOn={() => {}} onMode={() => {}} />);
    const part = await screen.findByRole("group", { name: "Part of the file" });
    await user.click(within(part).getByRole("button"));
    await user.click(within(part).getByRole("option", { name: "Page 2" }));
    expect(await screen.findAllByText(/Page 2 of 3/)).toBeTruthy();
    expect(String(fetchMock.mock.calls.at(-1)![0])).toContain("place=1");
    await user.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(screen.getByRole("group", { name: "Zoom" }).textContent).toContain("125%");
    expect((container.querySelector(".dp-stage .pv-sheet") as HTMLElement).style.width).toBe("125%");
  });
});

// web W97: the design's Original File beside What We Detect
describe("Detection Preview, original beside detected (web W97)", () => {
  const setup = { ...defaultSetup(CATALOG), selected: ["EMAIL"], mode: "balanced" as const };

  it("shows a text file's shapes beside what was detected, and its original when a reviewer asks", async () => {
    const user = userEvent.setup();
    let asked = 0;  // the first answer is the shapes, the second (Show Original) the original
    const fetchMock = mockFetch({ "POST /v1/upload-scans/s1/files/f1/detection-preview": () => (
      ++asked === 2
        ? { ...VIEW, sections: VIEW.sections.map((x) => ({ ...x, original: "Email: alex.morgan@example.com\nacc 1234 5678 9012" })) }
        : VIEW) });
    render(<DetectionPreview scanId="s1" files={[{ id: "f1", name: "notes.txt" }]} setup={setup}
                             onTurnOn={() => {}} onMode={() => {}} />);
    const original = (await screen.findByRole("heading", { name: "Original File" })).closest("section")!;
    const detected = screen.getByRole("heading", { name: "What We Detect" }).closest("section")!;
    expect(original.textContent).toContain("XXXXX: XXXX.XXXXXX@XXXXXXX.XXX");
    expect(original.querySelector("mark")).toBeNull();
    expect(detected.querySelectorAll("mark")).toHaveLength(2);
    await user.click(within(original).getByRole("button", { name: "Show Original" }));
    expect(await within(original).findByText(/alex\.morgan@example\.com/)).toBeTruthy();
    expect(within(original).getByText(/recorded on the scan's activity/)).toBeTruthy();
    expect(detected.textContent).not.toContain("@example");  // What We Detect keeps the shapes
    await user.click(within(original).getByRole("button", { name: "Hide Original" }));
    expect(original.textContent).not.toContain("@example");
    expect(fetchMock.mock.calls.map(([u]) => String(u))).toEqual([
      "/api/v1/upload-scans/s1/files/f1/detection-preview",
      "/api/v1/upload-scans/s1/files/f1/detection-preview?original=true"]);
  });

  it("shows a PDF's page twice: shapes in place, and each candidate boxed by what the choices do", async () => {
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:p"), revokeObjectURL: vi.fn() }));
    const user = userEvent.setup();
    const page = { page: 1, pages: 3, method: "pdf_native", before: btoa("x"), unavailable_reason: null };
    const pdf = { ...VIEW, name: "form.pdf", place: "Page 1", page,
      candidates: VIEW.candidates.map((c, i) => ({ ...c, rects: [[0.1, 0.1 + i * 0.2, 0.5, 0.15 + i * 0.2]] as [number, number, number, number][] })) };
    const fetchMock = mockFetch({ "POST /v1/upload-scans/s1/files/f1/detection-preview": pdf });
    const { container } = render(<DetectionPreview scanId="s1" files={[{ id: "f1", name: "form.pdf" }]} setup={setup}
                                                   onTurnOn={() => {}} onMode={() => {}} />);
    const original = (await screen.findByRole("heading", { name: "Original File" })).closest("section")!;
    const detected = screen.getByRole("heading", { name: "What We Detect" }).closest("section")!;
    expect(await within(original).findByRole("img")).toBeTruthy();  // W103: the panes are drawn before the preview arrives
    expect(within(original).getByText("Original")).toBeTruthy();
    expect(within(detected).getByText("Detection view")).toBeTruthy();
    expect(original.querySelectorAll(".pv-orig")).toHaveLength(2);
    expect(original.textContent).toContain("Page 1 of 3");
    // the email is detected; the bank account's type is off
    expect(detected.querySelector(".dp-box--hit.cat-pi")).toBeTruthy();
    expect(detected.querySelector(".dp-box--off")?.textContent).toContain("Off");
    await user.click(screen.getByRole("button", { name: "Show Values" }));
    await screen.findByRole("button", { name: "Hide Values" });
    expect(container.querySelectorAll(".pv-orig")).toHaveLength(0);
    expect(fetchMock.mock.calls.map(([u]) => String(u))[1]).toContain("original=true");
    await user.click(screen.getByRole("button", { name: "Hide Values" }));
    expect(original.querySelectorAll(".pv-orig")).toHaveLength(2);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
