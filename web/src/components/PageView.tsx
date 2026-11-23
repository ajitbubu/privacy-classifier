/**
 * The page view (web W40; K6; mockup 07 Redaction Preview): one page of an image or PDF as it
 * looks. Before: what was found, each detected value already painted out by the server, with
 * its shape and type drawn over the spot. After: the page as the copy will hold it: a black box
 * over each redacted value, whatever the style (PRD X9), and a kept value painted out and
 * marked as left as is.
 *
 * The page shows text the scan didn't flag, so it is the original: shown only to a reviewer who
 * asks, and each fetch is recorded by the API. A page is fetched once when shown, never polled;
 * its pictures are kept in memory as blob: URLs and let go when the page changes.
 */
import { ChevronLeft, ChevronRight } from "lucide-react";
import { useEffect, useState } from "react";

import { api, ApiError } from "../api/client";
import type { FilePage, PageDetection, PageRect, Style } from "../api/types";
import { CATEGORY_SHORT } from "../categories";
import { errorCopy } from "../copy/errors";
import { Button } from "../ds";

export const PAGE_EXTENSIONS = [".png", ".jpg", ".jpeg", ".tif", ".tiff", ".pdf"];

/** Word boxes on one line become one box, as the PDF writer joins a line's characters. */
export function lineBoxes(rects: PageRect[]): PageRect[] {
  const out: PageRect[] = [];
  for (const r of [...rects].sort((a, b) => a[1] - b[1] || a[0] - b[0])) {
    const last = out[out.length - 1];
    if (last && Math.min(last[3], r[3]) - Math.max(last[1], r[1])
        >= 0.5 * Math.min(last[3] - last[1], r[3] - r[1])) {
      out[out.length - 1] = [Math.min(last[0], r[0]), Math.min(last[1], r[1]),
                             Math.max(last[2], r[2]), Math.max(last[3], r[3])];
    } else {
      out.push(r);
    }
  }
  return out;
}

function pictureUrl(base64: string): string {
  const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
  return URL.createObjectURL(new Blob([bytes], { type: "image/jpeg" }));
}

const place = (r: PageRect) => ({ left: `${r[0] * 100}%`, top: `${r[1] * 100}%`,
                                  width: `${(r[2] - r[0]) * 100}%`, height: `${(r[3] - r[1]) * 100}%` });

const score = (d: PageDetection) => (d.score == null ? "" : ` ${Math.round(d.score * 100)}%`);

export function PageView({ scanId, fileId, style, version, selection, onPick, onLoad, showAfter = true }: {
  scanId: string; fileId: string; style?: Style; version?: number;
  selection: string | null; onPick: (occurrenceId: string) => void;
  /** The page's detections, for the detail panel and the decisions (null while loading). */
  onLoad?: (page: FilePage | null) => void;
  showAfter?: boolean;
}) {
  const [number, setNumber] = useState(1);
  const [page, setPage] = useState<FilePage | null>(null);
  const [urls, setUrls] = useState<{ before: string | null; after: string | null }>({ before: null, after: null });
  const [problem, setProblem] = useState<string | null>(null);

  // Parents key this by file, so another file starts again at its first page.
  useEffect(() => {
    let live = true;
    let made: string[] = [];
    setPage(null);
    setProblem(null);
    onLoad?.(null);
    api.filePage(scanId, fileId, number, style).then((loaded) => {
      if (!live) return;
      const before = loaded.before ? pictureUrl(loaded.before) : null;
      const after = loaded.after ? pictureUrl(loaded.after) : null;
      made = [before, after].filter((u): u is string => u !== null);
      setUrls({ before, after });
      setPage(loaded);
      onLoad?.(loaded);
    }).catch((caught: unknown) => {
      if (live) setProblem(errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error").title);
    });
    return () => { live = false; made.forEach((u) => URL.revokeObjectURL(u)); };
    // Not onLoad: a new function each render must not fetch (and record a view) again.
  }, [scanId, fileId, number, style, version]);

  if (problem) return <p role="alert" className="inline-error">{problem}</p>;
  if (!page) return <p className="muted" aria-busy="true">Reading the page… a picture is read again with OCR, which can take a few seconds.</p>;
  if (page.unavailable_reason) {
    const copy = errorCopy(page.unavailable_reason);
    return <p role="status" className="card section-pad" style={{ margin: 0 }}>{copy.title} {copy.fix}</p>;
  }

  const kept = new Set(page.detections.filter((d) => d.decision === "keep").map((d) => d.occurrence_id));
  const byId = new Map(page.detections.map((d) => [d.occurrence_id, d]));
  const toMask = page.detections.length - kept.size;
  const pages = page.pages ?? 1;

  const found = page.detections.flatMap((d) => lineBoxes(d.rects).map((r, i) => {
    const on = selection === d.occurrence_id;
    return (
      <button key={`${d.occurrence_id}-${i}`} type="button" style={place(r)} aria-pressed={on}
              aria-label={i === 0 ? `${d.type_name}${score(d)}, ${d.decision === "keep" ? "kept" : "to redact"}` : undefined}
              aria-hidden={i > 0 || undefined} tabIndex={i > 0 ? -1 : undefined}
              className={`pv-hit dv-cat-${d.category}` + (d.decision === "keep" ? " pv-hit--kept" : "")
                + (d.needs_review ? " pv-hit--review" : "") + (on ? " dv-hit--on" : "")}
              onClick={() => onPick(d.occurrence_id)}>
        {i === 0 && <span className="pv-shape" aria-hidden="true">{d.shape}</span>}
        {i === 0 && <span className="pv-tag" aria-hidden="true">
          {CATEGORY_SHORT[d.category as keyof typeof CATEGORY_SHORT] ?? d.category}{score(d)}</span>}
      </button>
    );
  }));

  const written = [
    ...page.redactions.flatMap((red, n) => lineBoxes(red.rects).map((r, i) => {
      const first = byId.get(red.occurrence_ids[0]);
      const on = !!selection && red.occurrence_ids.includes(selection);
      return (
        <button key={`r${n}-${i}`} type="button" style={place(r)} aria-pressed={on}
                aria-label={i === 0 ? `${first?.type_name ?? red.entity}, covered by a black box` : undefined}
                aria-hidden={i > 0 || undefined} tabIndex={i > 0 ? -1 : undefined}
                className={"pv-hit pv-hit--box" + (on ? " dv-hit--on" : "")}
                onClick={() => first && onPick(first.occurrence_id)} />
      );
    })),
    ...page.detections.filter((d) => kept.has(d.occurrence_id)
        && !page.redactions.some((red) => red.occurrence_ids.includes(d.occurrence_id)))
      .flatMap((d) => lineBoxes(d.rects).map((r, i) => {
        const on = selection === d.occurrence_id;
        return (
          <button key={`k${d.occurrence_id}-${i}`} type="button" style={place(r)} aria-pressed={on}
                  aria-label={i === 0 ? `${d.type_name}, left as it is` : undefined}
                  aria-hidden={i > 0 || undefined} tabIndex={i > 0 ? -1 : undefined}
                  className={`pv-hit pv-hit--kept dv-cat-${d.category}` + (on ? " dv-hit--on" : "")}
                  onClick={() => onPick(d.occurrence_id)}>
            {i === 0 && <span className="pv-shape" aria-hidden="true">{d.shape}</span>}
            {i === 0 && <span className="pv-tag pv-tag--kept" aria-hidden="true">Left as is</span>}
          </button>
        );
      })),
  ];

  return (
    <div className="pv">
      <div className="pv-nav">
        <Button variant="outline" className="h44" aria-label="Previous page" disabled={number <= 1}
                onClick={() => setNumber(number - 1)}><ChevronLeft aria-hidden="true" /></Button>
        <span className="num">Page {number} of {pages}</span>
        <Button variant="outline" className="h44" aria-label="Next page" disabled={number >= pages}
                onClick={() => setNumber(number + 1)}><ChevronRight aria-hidden="true" /></Button>
        <span className="muted pv-count">{toMask} to redact · {kept.size} left as is</span>
      </div>
      <div className={showAfter ? "pv-panes" : "pv-panes pv-panes--one"}>
        <section className="card pv-pane" aria-labelledby="pv-before">
          <div className="section-head">
            <h3 id="pv-before" className="section-title">Before · What We Found</h3>
            <p className="muted section-lede">Values are painted out on this screen too, so no one sees them while reviewing.</p>
          </div>
          <div className="pv-stage">
            {urls.before && <img src={urls.before} alt={`Page ${number}, with what was found marked`} />}
            {found}
          </div>
        </section>
        {showAfter && (
          <section className="card pv-pane" aria-labelledby="pv-after">
            <div className="section-head">
              <h3 id="pv-after" className="section-title">After · Exactly As It Will Be Written</h3>
              <p className="muted section-lede">
                {page.method === "image_ocr"
                  ? "An image has no text to write a label into, so every redacted value is a black box, whatever the style."
                  : "PDF pages are written as images: every redacted value is a black box, whatever the style, and pictures on a page with text are left out."}
              </p>
            </div>
            {urls.after ? (
              <div className="pv-stage">
                <img src={urls.after} alt={`Page ${number} as the redacted copy will hold it`} />
                {written}
              </div>
            ) : (
              <p role="status" className="muted">{errorCopy(page.after_reason ?? "page_unreadable").title}</p>
            )}
          </section>
        )}
      </div>
    </div>
  );
}
