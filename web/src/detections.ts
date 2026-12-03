/**
 * The detection viewer's helpers (web W33; K20): split a section's text at its detections
 * and say how each detection was found (web W15: the server names sections). No value passes through here that
 * the API did not send (shapes by default, the original only on a reviewer's request).
 */
import type { DocumentSpan } from "./api/types";

export type Piece = { text: string; span: DocumentSpan | null };

/** The text as plain pieces and detections. Offsets are the server's (Python): code points,
 *  not JavaScript's UTF-16 units, so the text is sliced by code point; otherwise anything
 *  after an emoji would be cut in the wrong place (review of PR #9). Spans arrive sorted by
 *  start (longest first); one that starts inside one already drawn is not drawn again (it
 *  stays in the table; the redacted view uses the writer's merged redactions instead). */
export function pieces<S extends { start: number; end: number }>(text: string, spans: S[]):
    { text: string; span: S | null }[] {
  const chars = Array.from(text);
  const out: { text: string; span: S | null }[] = [];
  let at = 0;
  for (const span of spans) {
    if (span.start < at || span.end > chars.length || span.end <= span.start) continue;
    if (span.start > at) out.push({ text: chars.slice(at, span.start).join(""), span: null });
    out.push({ text: chars.slice(span.start, span.end).join(""), span });
    at = span.end;
  }
  if (at < chars.length) out.push({ text: chars.slice(at).join(""), span: null });
  return out;
}

/** web W38: the pieces line by line, so a line of one column can sit level with the same line
 *  of the other. A detection that runs over a line break is split into one fragment per line;
 *  `first` marks the fragment where it starts (the label, or what the copy writes, goes there
 *  once). Both columns split the same text, so they have the same number of lines. */
export function lines<S>(all: { text: string; span: S | null }[]):
    { text: string; span: S | null; first: boolean }[][] {
  const out: { text: string; span: S | null; first: boolean }[][] = [[]];
  for (const piece of all) {
    piece.text.split("\n").forEach((part, index) => {
      if (index > 0) out.push([]);
      if (part || (piece.span && index === 0)) out[out.length - 1].push({ text: part, span: piece.span, first: index === 0 });
    });
  }
  return out;
}

/** web W94: which lines to show and which to fold. `hits[n]` says line n holds a detection. A run
 *  of lines with none folds into one when at least `min` of its lines would be hidden; `context`
 *  lines stay beside each detection. Ranges are [from, to), in order, covering every line. */
export type Fold = { kind: "lines" | "fold"; from: number; to: number };
export function folds(hits: boolean[], context = 2, min = 6): Fold[] {
  const out: Fold[] = [];
  const add = (kind: Fold["kind"], from: number, to: number) => {
    if (to <= from) return;
    const last = out[out.length - 1];
    if (last && last.kind === kind && last.to === from) last.to = to;
    else out.push({ kind, from, to });
  };
  for (let n = 0; n < hits.length;) {
    if (hits[n]) { add("lines", n, n + 1); n += 1; continue; }
    let end = n;
    while (end < hits.length && !hits[end]) end += 1;
    const before = n > 0 ? context : 0;  // lines after the detection above
    const after = end < hits.length ? context : 0;  // lines before the detection below
    if (end - n - before - after >= min) {
      add("lines", n, n + before);
      add("fold", n + before, end - after);
      add("lines", end - after, end);
    } else {
      add("lines", n, end);
    }
    n = end;
  }
  return out;
}

/** web W104 (the canvas's File Viewer: a spreadsheet's cells, an email's header block, a record's
 *  fields): how a section's lines are laid out. The scan reads a row, a record or a header block
 *  as "name: value" lines, and the viewer keeps those lines (offsets stay the server's); "fields"
 *  and "headers" only set each line's name apart. A ZIP member's own place decides. */
export type Layout = "fields" | "headers" | "text";
const FIELD_KINDS = new Set(["csv", "xlsx", "xls", "parquet", "json", "jsonl", "yaml", "xml", "avro", "cobol"]);
export function layoutOf(locus: string): Layout {
  const parts = locus.split("/");
  while (parts[0] === "zip" && /^\d+$/.test(parts[1] ?? "")) parts.splice(0, 2);
  if ((parts[0] === "eml" || parts[0] === "msg") && parts[1] === "headers") return "headers";
  return FIELD_KINDS.has(parts[0]) ? "fields" : "text";
}

/** web W104: the length of a line's leading "name: " (0 when it has none or starts with a detection). */
export function fieldName(first: { text: string; span: unknown } | undefined): number {
  if (!first || first.span) return 0;
  return /^[^:\n]{1,80}: /.exec(first.text)?.[0].length ?? 0;
}

/** "Model" or "Rules" (or both), from the detector names the scan recorded. */
export function foundBy(detectors: string[]): string {
  const kinds = new Set(detectors.map((d) => (/^gliner2|model/i.test(d) ? "Model" : "Rules")));
  return [...kinds].sort().join(" + ") || "Rules";
}

/** "94%" for a model score; null for a rule match, which has no score. */
export function confidence(score: number | null): string | null {
  return score == null ? null : `${Math.round(score * 100)}%`;
}

/** The validation code as words: "label_nearby" -> "Label nearby". */
export function why(validation: string): string {
  const words = validation.replace(/_/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : "";
}
