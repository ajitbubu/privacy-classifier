import { describe, expect, it } from "vitest";
import { outcomeCopy, reasonCopy } from "./reasons";

// gap T146: the check refuses the same file the same way each time, so the copy never says to
// scan it again; a PDF's result names which check refused it.
describe("verification failure copy", () => {
  it("never tells people to scan the same file again", () => {
    expect(reasonCopy("verification_failed").fix).not.toMatch(/scan (it|the file)? ?again/i);
  });

  it.each([
    ["pdf_kept_text_under_box", "under a black box"],
    ["pdf_page_keys_left", "notes, links or other extras"],
    ["pdf_page_count_changed", "same pages"],
    ["pdf_text_layer_mismatch", "text kept"],
    ["pdf_page_size_changed", "different size"],
    ["pdf_box_not_black", "solid black"],
  ])("says what %s means", (detail, words) => {
    const copy = outcomeCopy("verification_failed", detail);
    // one colon in the banner's "1 file: ..." line: the check's words in brackets (gap T146)
    expect(copy.text).toMatch(/^The redacted copy failed its check \([^:]*\)$/);
    expect(copy.text).toContain(words);
    expect(copy.fix).toMatch(/^Nothing was written\./);
    expect(copy.fix).not.toMatch(/scan (it|the file)? ?again/i);
    expect(`${copy.text} ${copy.fix}`).not.toContain(detail);
  });

  it("doesn't tell people to approve a box that wasn't black again: the check repeats", () => {
    expect(outcomeCopy("verification_failed", "pdf_box_not_black").fix).toBe(
      "Nothing was written. Print the PDF to a new PDF, upload that copy, and approve its redaction.");
  });

  it("falls back to the reason without a detail, or with one it doesn't know", () => {
    expect(outcomeCopy("verification_failed")).toEqual(reasonCopy("verification_failed"));
    expect(outcomeCopy("verification_failed", null)).toEqual(reasonCopy("verification_failed"));
    expect(outcomeCopy("verification_failed", "something_new")).toEqual(reasonCopy("verification_failed"));
    expect(outcomeCopy("source_map_mismatch", null)).toEqual(reasonCopy("source_map_mismatch"));
  });
});
