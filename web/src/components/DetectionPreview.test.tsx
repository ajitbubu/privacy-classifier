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
      source: "rules", score: null, validation: "format", review: false, kept: { strict: false, balanced: true, broad: true } },
    { segment_id: "s1", start: 35, end: 49, entity: "BANK_ACCOUNT", type_name: "Bank account number", category: "pfi",
      source: "rules", score: null, validation: "broad", review: true, kept: { strict: false, balanced: false, broad: true } },
  ],
  unavailable_reason: null,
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
    expect(fetchMock).not.toHaveBeenCalled();  // it runs the model: only on request
    await user.click(screen.getByRole("button", { name: "Preview This File" }));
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
    await userEvent.setup().click(screen.getByRole("button", { name: "Preview This File" }));
    expect(await screen.findByText(/too long to preview\. The scan reads it in full\./)).toBeTruthy();
    expect(screen.queryByText("Detected with these settings")).toBeNull();
  });
});
