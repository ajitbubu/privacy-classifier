import { describe, expect, it } from "vitest";
import type { DocumentSpan } from "./api/types";
import { confidence, fieldName, folds, foundBy, layoutOf, lines, pieces, why } from "./detections";

const span = (start: number, end: number, extra: Partial<DocumentSpan> = {}): DocumentSpan => ({
  occurrence_id: `o${start}`, start, end, entity: "EMAIL", type_name: "Email address", category: "pi",
  detectors: ["rules/0.4.0"], validation: "format", score: null, decision: "redact", needs_review: false,
  where: "Text", ...extra,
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

  it("names finders, confidence and reasons", () => {
    expect(foundBy(["gliner2/2.1.0+labels@870c"])).toBe("Model");
    expect(foundBy(["rules/0.4.0", "gliner2/2.1.0"])).toBe("Model + Rules");
    expect(confidence(0.936)).toBe("94%");
    expect(confidence(null)).toBeNull();
    expect(why("label_nearby")).toBe("Label nearby");
  });
});

// web W94: long runs of lines with nothing found fold, two lines kept beside each detection
describe("folds", () => {
  const hits = (pattern: string) => Array.from(pattern, (c) => c === "#");
  it("folds the run before, between and after detections, keeping two lines of context", () => {
    expect(folds(hits("..........#..........#.........."))).toEqual([
      { kind: "fold", from: 0, to: 8 }, { kind: "lines", from: 8, to: 13 },
      { kind: "fold", from: 13, to: 19 }, { kind: "lines", from: 19, to: 24 },
      { kind: "fold", from: 24, to: 32 }]);
  });
  it("leaves a short run as it is", () => {
    expect(folds(hits("...#.......#..."))).toEqual([{ kind: "lines", from: 0, to: 15 }]);
  });
  it("folds a section with nothing found whole, and keeps a short one", () => {
    expect(folds(hits(".........."))).toEqual([{ kind: "fold", from: 0, to: 10 }]);
    expect(folds(hits("....."))).toEqual([{ kind: "lines", from: 0, to: 5 }]);
    expect(folds([])).toEqual([]);
  });
});

// web W104: a record's, a row's or an email's headers' lines have their names set apart
describe("layoutOf and fieldName", () => {
  it("lays out rows, records and headers by their place", () => {
    expect(layoutOf("csv/row/2")).toBe("fields");
    expect(layoutOf("xlsx/sheet/1/row/4")).toBe("fields");
    expect(layoutOf("json/customers/0")).toBe("fields");
    expect(layoutOf("zip/3/jsonl/7")).toBe("fields");
    expect(layoutOf("eml/headers")).toBe("headers");
    expect(layoutOf("msg/headers")).toBe("headers");
    expect(layoutOf("eml/body/1")).toBe("text");
    expect(layoutOf("pdf/page/1")).toBe("text");
    expect(layoutOf("text")).toBe("text");
  });

  it("finds a line's leading name, never inside a detection", () => {
    expect(fieldName({ text: "email: x@y.z", span: null })).toBe("email: ".length);
    expect(fieldName({ text: "email: ", span: null })).toBe(7);
    expect(fieldName({ text: "Asha Verma", span: { start: 0 } })).toBe(0);
    expect(fieldName({ text: "no name here", span: null })).toBe(0);
    expect(fieldName(undefined)).toBe(0);
  });
});
