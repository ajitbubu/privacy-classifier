/**
 * The detection viewer's helpers (web W33; K20): split a section's text at its detections,
 * name sections and say how each detection was found. No value passes through here that
 * the API did not send (shapes by default, the original only on a reviewer's request).
 */
import type { DocumentSpan } from "./api/types";

export type Piece = { text: string; span: DocumentSpan | null };

/** The text as plain pieces and detections. Spans arrive sorted by start (longest first); a
 *  span inside one already drawn is not drawn again (it stays in the table). */
export function pieces(text: string, spans: DocumentSpan[]): Piece[] {
  const out: Piece[] = [];
  let at = 0;
  for (const span of spans) {
    if (span.start < at || span.end > text.length || span.end <= span.start) continue;
    if (span.start > at) out.push({ text: text.slice(at, span.start), span: null });
    out.push({ text: text.slice(span.start, span.end), span });
    at = span.end;
  }
  if (at < text.length) out.push({ text: text.slice(at), span: null });
  return out;
}

/** "Page 2 · form fields", "Row 14", "Text". */
export function sectionTitle(locus: string): string {
  const page = /^pdf\/page\/(\d+)(\/form)?$/.exec(locus);
  if (page) return `Page ${page[1]} · ${page[2] ? "form fields" : "page text"}`;
  const row = /^csv\/row\/(\d+)$/.exec(locus);
  if (row) return `Row ${row[1]}`;
  const body = /^eml\/body\/(\d+)$/.exec(locus);
  if (body) return `Email body ${body[1]}`;
  if (locus === "eml/headers") return "Email headers";
  if (locus === "text") return "Text";
  if (locus === "log") return "Log";
  return locus.replace(/\//g, " / ");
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
