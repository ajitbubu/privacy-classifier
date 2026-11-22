import { describe, expect, it } from "vitest";
import type { DocumentSpan } from "./api/types";
import { confidence, foundBy, lines, pieces, sectionTitle, why } from "./detections";

const span = (start: number, end: number, extra: Partial<DocumentSpan> = {}): DocumentSpan => ({
  occurrence_id: `o${start}`, start, end, entity: "EMAIL", type_name: "Email address", category: "pi",
  detectors: ["rules/0.4.0"], validation: "format", score: null, decision: "redact", needs_review: false,
  ...extra,
});

// web W33 (K20)
describe("detection viewer helpers", () => {
  it("splits text at its detections, keeping every character once", () => {
    const text = "Email: a@b.co, again a@b.co";
    const out = pieces(text, [span(7, 13), span(21, 27)]);
    expect(out.map((p) => [p.text, p.span?.start ?? null])).toEqual(
      [["Email: ", null], ["a@b.co", 7], [", again ", null], ["a@b.co", 21]]);
    expect(out.map((p) => p.text).join("")).toBe(text);
  });

  // Review of PR #9: the server's offsets count code points; an emoji is one, not two
  it("counts code points, as the server does, so nothing after an emoji is cut wrong", () => {
    const text = "😀 Email: a@b.co";
    const out = pieces(text, [span(9, 15)]);  // Python: text.index("a@b") == 9
    expect(out.map((p) => p.text)).toEqual(["😀 Email: ", "a@b.co"]);
  });

  it("draws a detection inside another once, and skips one past the end", () => {
    const out = pieces("Asha Verma here", [span(0, 10), span(0, 4), span(5, 30)]);
    expect(out.map((p) => p.text)).toEqual(["Asha Verma", " here"]);
  });

  // web W38: line by line, so the two columns can be laid out row for row
  it("splits pieces into lines, a detection over a line break on each line it covers", () => {
    const text = "Name: Asha\nVerma\n\nEnd";
    const out = lines(pieces(text, [span(6, 16)]));
    expect(out.map((line) => line.map((p) => [p.text, p.span ? "hit" : null, p.first]))).toEqual([
      [["Name: ", null, true], ["Asha", "hit", true]],
      [["Verma", "hit", false]],
      [],
      [["End", null, false]],  // the plain piece "\n\nEnd" goes on; only a detection uses `first`
    ]);
    expect(out.length).toBe(text.split("\n").length);
    // The same text with other spans has the same lines, so the columns line up.
    expect(lines(pieces(text, [])).length).toBe(out.length);
  });

  it("names sections, finders, confidence and reasons", () => {
    expect(sectionTitle("pdf/page/2/form")).toBe("Page 2 · form fields");
    expect(sectionTitle("pdf/page/1")).toBe("Page 1 · page text");
    expect(sectionTitle("csv/row/14")).toBe("Row 14");
    expect(sectionTitle("text")).toBe("Text");
    expect(foundBy(["gliner2/2.1.0+labels@870c"])).toBe("Model");
    expect(foundBy(["rules/0.4.0", "gliner2/2.1.0"])).toBe("Model + Rules");
    expect(confidence(0.936)).toBe("94%");
    expect(confidence(null)).toBeNull();
    expect(why("label_nearby")).toBe("Label nearby");
  });
});
