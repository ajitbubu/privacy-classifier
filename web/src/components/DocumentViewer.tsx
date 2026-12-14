/**
 * The document viewer (web W54, redesign E1; replaces SideBySide and PageView, retired here).
 *
 * DocumentViewer: a file's text, line for line (web W38), in one column or two: Detection Review
 * (web W94) has the original file, covered until a reviewer asks, next to what we detect (each
 * detection with a category underline, K1); the redaction job has the original next to what the
 * copy will contain (web W34). Each column is its own region;
 * on two, a line of one is level with the same line of the other. A position strip at the right
 * edge marks where the detections are. Nothing here changes what text is shown: the pages pass
 * what the API sent (shapes, or the original a reviewer asked for, recorded by the API, K6).
 *
 * DocumentPages (web W40, W45; K6): one page of an image or PDF as it looks. Before: what was
 * found, each detected value painted out by the server, with its shape and type drawn over the
 * spot. After: the page as the copy will hold it: a black box over each redacted value, whatever
 * the style (PRD X9). The page is the original, so it is shown only to a reviewer, and each fetch
 * is recorded by the API; it is fetched once when shown, never polled. In Detection Review only
 * after Show Original or Show the Page; in the redaction job a reviewer's PDF or image opens as its
 * page (web W94). Its pictures are kept in memory as blob: URLs and let go when the page changes.
 *
 * web W96: `panes="detection"` (Detection Review) shows the page twice, as the design's Detection
 * Preview draws it: Original File (each detected value's shape in its place, or the page as the
 * file has it after Show Values) beside What We Detect (each detection boxed with its type).
 *
 * web W95 (K1 departure): where `canShowValues`, a reviewer's Show Values fetches the page again
 * with its found values as the file has them (recorded by the API as values_viewed); each is
 * outlined with its label above, not drawn over. Hide Values goes back to the masked page.
 */
import { ChevronLeft, ChevronRight, Eye, EyeOff, Minus, Plus } from "lucide-react";
import { type CSSProperties, type ReactNode, useEffect, useRef, useState } from "react";

import { api, ApiError } from "../api/client";
import type { FilePage, PageDetection, PageRect, Style } from "../api/types";
import { CATEGORY_SHORT } from "../categories";
import { errorCopy } from "../copy/errors";
import { Button } from "../ds";

export type DocRow = {
  key: string; kind: "title" | "line" | "fold"; left: ReactNode; right: ReactNode;
  /** The right cell spans this many rows (from this one); the rows it covers set `covered`. */
  rightRows?: number; covered?: boolean;
  /** web W104: a line of a record's fields or an email's headers (detections.layoutOf). */
  tone?: "fields" | "headers";
};

type Column = { id: string; title: string; sub: ReactNode; action?: ReactNode; note?: ReactNode };

const at = (row: string) => ({ "--r": row }) as CSSProperties;
const FIRST = 3;  // row 1: the heads; row 2: the notes

/** A mark on the position strip: where in the file a detection is (0 to 1), and its category. */
export type StripMark = { key: string; at: number; category: string; on?: boolean };

export function DocumentViewer({ level = "h2", left, right, rows, cover, selection, marks, onMark }: {
  level?: "h2" | "h3"; left: Column; right?: Column; rows: DocRow[];
  /** web W54: the position strip at the right edge (Detection Review). */
  marks?: StripMark[]; onMark?: (key: string) => void;
  /** Shown in place of the left column's lines (the original, hidden). */
  cover?: ReactNode;
  /** When it changes, the selected detection is scrolled into view. */
  selection?: string | null;
}) {
  const box = useRef<HTMLDivElement>(null);
  // A detection chosen in the table (or anywhere out of sight) is brought to the middle;
  // one already in sight, as when it is clicked in the text, stays where it is.
  useEffect(() => {
    const scroller = box.current;
    const hit = selection ? scroller?.querySelector(".dv-hit--on") : null;
    if (!scroller || !hit) return;
    const outer = scroller.getBoundingClientRect();
    const inner = hit.getBoundingClientRect();
    const head = scroller.querySelector(".sbs-head")?.getBoundingClientRect().height ?? 0;
    const hidden = inner.top < Math.max(outer.top + head, 0) || inner.bottom > Math.min(outer.bottom, window.innerHeight);
    if (hidden) hit.scrollIntoView?.({ block: "center" });
  }, [selection]);
  const Heading = level;
  // Both notes' cells are drawn when either has one, so the line between the columns is whole.
  const notes = Boolean(left.note || right?.note);
  const head = (column: Column) => (
    <>
      <div className="sbs-head" style={at("1")}>
        <div>
          <Heading id={column.id} className="section-title">{column.title}</Heading>
          <span className="muted dv-sub">{column.sub}</span>
        </div>
        {column.action}
      </div>
      {notes && <div className="sbs-note" style={at("2")}>{column.note}</div>}
    </>
  );
  const viewer = (
    <div ref={box} className={`card sbs${right ? "" : " sbs--single"}`}>
      <section aria-labelledby={left.id} className="sbs-col">
        {head(left)}
        {cover ? <div className="sbs-cover" style={at(`${FIRST} / span ${Math.max(rows.length, 1)}`)}>{cover}</div>
          : rows.map((row, index) => (
            <div key={row.key} className={`sbs-cell sbs-${row.kind}${row.tone ? ` sbs-${row.tone}` : ""}`} style={at(String(FIRST + index))}>{row.left}</div>
          ))}
      </section>
      {right && (
        <section aria-labelledby={right.id} className="sbs-col sbs-col--right">
          {head(right)}
          {rows.map((row, index) => row.covered ? null : (
            <div key={row.key} className={`sbs-cell sbs-${row.kind}${row.tone ? ` sbs-${row.tone}` : ""}`}
                 style={at(row.rightRows ? `${FIRST + index} / span ${row.rightRows}` : String(FIRST + index))}>{row.right}</div>
          ))}
        </section>
      )}
    </div>
  );
  if (!marks) return viewer;
  // web W54: where the detections are in the whole file, beside the scrolling text (like a
  // scrollbar's marks); a mark picks its detection. The text's own buttons stay the way in for a
  // keyboard or a screen reader, so the strip is left out of both.
  return (
    <div className="dv-frame">
      {viewer}
      <div className="dv-strip" aria-hidden="true">
        {marks.map((m) => (
          <button key={m.key} type="button" tabIndex={-1} className={`dv-mark dv-cat-${m.category}${m.on ? " dv-mark--on" : ""}`}
                  style={{ top: `${(m.at * 100).toFixed(2)}%` }} onClick={() => onMark?.(m.key)} />
        ))}
      </div>
    </div>
  );
}

// web W109: also BMP, GIF and WebP (with a redacted copy since web W122) and HEIC photos (W110)
export const PAGE_EXTENSIONS = [".png", ".jpg", ".jpeg", ".tif", ".tiff", ".pdf",
  ".bmp", ".gif", ".webp", ".heic", ".heif"];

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

export function pictureUrl(base64: string): string {
  const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
  return URL.createObjectURL(new Blob([bytes], { type: "image/jpeg" }));
}

export const place = (r: PageRect) => ({ left: `${r[0] * 100}%`, top: `${r[1] * 100}%`,
                                  width: `${(r[2] - r[0]) * 100}%`, height: `${(r[3] - r[1]) * 100}%` });

const score = (d: PageDetection) => (d.score == null ? "" : ` ${Math.round(d.score * 100)}%`);

/** How the page's text was read, as the file bar says it (mockup 07). */
const READ: Record<string, string> = {
  image_ocr: "Text read from image", pdf_ocr: "Text read from image", pdf_native: "Text from the PDF",
  pdf_picture: "No text on this page",
};
const ZOOMS = [1, 1.5, 2, 3];

export function DocumentPages({ scanId, fileId, style, version, selection, onPick, onLoad, panes = "redaction",
                          firstPage = 1, canShowValues = false, pageCounts }: {
  scanId: string; fileId: string; style?: Style; version?: number;
  selection: string | null; onPick: (occurrenceId: string) => void;
  /** The page's detections, for the detail panel and the decisions (null while loading). */
  onLoad?: (page: FilePage | null) => void;
  /** Before and After (the redaction job), or Original File and What We Detect (web W96). */
  panes?: "redaction" | "detection";
  /** web W15: the page to open at (Preview's "Show in context"). */
  firstPage?: number;
  /** web W95: offer Show Values (the redaction job's page view, a reviewer's). */
  canShowValues?: boolean;
  /** web W104: detections per page number, from the text the API sent (shapes), for the page strip. */
  pageCounts?: Record<number, number>;
}) {
  const [number, setNumber] = useState(firstPage);
  const [values, setValues] = useState(false);
  const [page, setPage] = useState<FilePage | null>(null);
  const [urls, setUrls] = useState<{ before: string | null; after: string | null }>({ before: null, after: null });
  const [problem, setProblem] = useState<string | null>(null);
  // Both sides zoom together and scroll together, so a spot on one is the same spot on the other.
  const [zoom, setZoom] = useState(1);
  const stages = useRef<(HTMLDivElement | null)[]>([null, null]);
  const following = useRef(false);
  const follow = (from: number) => () => {
    if (following.current) { following.current = false; return; }
    const source = stages.current[from];
    const other = stages.current[1 - from];
    if (!source || !other) return;
    following.current = true;
    other.scrollTop = source.scrollTop;
    other.scrollLeft = source.scrollLeft;
  };

  // Parents key this by file, so another file starts again at its first page.
  useEffect(() => {
    let live = true;
    let made: string[] = [];
    setPage(null);
    setProblem(null);
    onLoad?.(null);
    api.filePage(scanId, fileId, number, style, values).then((loaded) => {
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
  }, [scanId, fileId, number, style, version, values]);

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
        {/* web W95: with the values shown, the label sits above the box, the value in it */}
        {i === 0 && values && <span className="pv-label" aria-hidden="true">
          <span className="pv-label-tag">{CATEGORY_SHORT[d.category as keyof typeof CATEGORY_SHORT] ?? d.category}</span>
          {d.score != null && <span className="pv-label-score">{score(d).trim()}</span>}</span>}
        {i === 0 && !values && <span className="pv-shape" aria-hidden="true">{d.shape}</span>}
        {i === 0 && !values && <span className="pv-tag" aria-hidden="true">
          {CATEGORY_SHORT[d.category as keyof typeof CATEGORY_SHORT] ?? d.category}</span>}
        {i === 0 && !values && d.score != null && <span className="pv-score" aria-hidden="true">{score(d).trim()}</span>}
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
            {i === 0 && !values && <span className="pv-shape" aria-hidden="true">{d.shape}</span>}
            {i === 0 && <span className="pv-tag pv-tag--kept" aria-hidden="true">Left as is</span>}
          </button>
        );
      })),
  ];

  // web W96: Original File: each value's shape where the server painted it out; with the values
  // shown, the page alone
  const originalMarks = values ? [] : page.detections.flatMap((d) => lineBoxes(d.rects).slice(0, 1).map((r) => (
    <span key={`o${d.occurrence_id}`} aria-hidden="true" className="pv-orig" style={place(r)}>
      <span className="pv-shape">{d.shape}</span></span>)));
  const review = page.detections.filter((d) => d.needs_review).length;

  const kind = (page.name.split(".").pop() ?? "").toUpperCase();
  const where = `${kind === "PDF" ? "PDF" : "Image"} · page ${number} of ${pages}`;
  const bar = (view: string) => (
    <div className="pv-file">
      <span className="pv-kind" aria-hidden="true">{kind}</span>
      <span className="pv-file-name"><strong>{page.name}</strong><span className="muted">{where}</span></span>
      {page.method && <span className="pv-chip pv-chip--read">{READ[page.method]}</span>}
      <span className="pv-chip">{view}</span>
      <span className="pv-chip num">{Math.round(zoom * 100)}%</span>
    </div>
  );
  const stage = (side: number, url: string, alt: string, boxes: ReactNode[]) => (
    <div className="pv-stage" ref={(el) => { stages.current[side] = el; }} onScroll={follow(side)}>
      <div className={values ? "pv-sheet pv-sheet--values" : "pv-sheet"} style={{ width: `${zoom * 100}%` }}>
        <img src={url} alt={alt} />
        {boxes}
      </div>
    </div>
  );

  return (
    <div className="pv">
      <div className="pv-nav">
        <Button variant="outline" className="h44" aria-label="Previous page" disabled={number <= 1}
                onClick={() => setNumber(number - 1)}><ChevronLeft aria-hidden="true" /></Button>
        <span className="num">Page {number} of {pages}</span>
        <Button variant="outline" className="h44" aria-label="Next page" disabled={number >= pages}
                onClick={() => setNumber(number + 1)}><ChevronRight aria-hidden="true" /></Button>
        <span className="pv-zoom" role="group" aria-label="Zoom">
          <Button variant="outline" className="h44" aria-label="Zoom out" disabled={zoom <= ZOOMS[0]}
                  onClick={() => setZoom(ZOOMS[ZOOMS.indexOf(zoom) - 1])}><Minus aria-hidden="true" /></Button>
          <Button variant="outline" className="h44" aria-label="Zoom in" disabled={zoom >= ZOOMS[ZOOMS.length - 1]}
                  onClick={() => setZoom(ZOOMS[ZOOMS.indexOf(zoom) + 1])}><Plus aria-hidden="true" /></Button>
        </span>
        <span className="muted pv-count">{panes === "detection"
          ? `${page.detections.length} found on this page${review ? ` · ${review} need review` : ""}`
          : `${toMask} to redact · ${kept.size} left as is`}</span>
        {canShowValues && (values
          ? <Button variant="outline" className="h44" onClick={() => setValues(false)}>
              <EyeOff aria-hidden="true" />Hide Values</Button>
          : <Button variant="outline" className="h44" onClick={() => setValues(true)}>
              <Eye aria-hidden="true" />Show Values</Button>)}
      </div>
      <div className={pages > 1 ? "pv-body" : undefined}>
      {pages > 1 && (
        // web W104 (the canvas's File Viewer thumbnails, K6 departure): a tile per page with its
        // page number and what was found there, not a picture: each picture of a page is the
        // original, and fetching one per tile would show (and record) pages nobody opened.
        <nav className="pv-thumbs" aria-label="Pages">
          {Array.from({ length: pages }, (_, i) => i + 1).map((n) => {
            const count = pageCounts?.[n];
            return (
              <button key={n} type="button" className="pv-thumb" aria-current={n === number ? "page" : undefined}
                      aria-label={`Page ${n}${count == null ? "" : `, ${count} found`}`}
                      onClick={() => setNumber(n)}>
                <span className="pv-thumb-sheet" aria-hidden="true">{count ? <span className="pv-thumb-count">{count}</span> : null}</span>
                <span className="num" aria-hidden="true">{n}</span>
              </button>
            );
          })}
        </nav>
      )}
      {panes === "detection" ? (
      <div className="pv-panes">
        <section className="card pv-pane" aria-labelledby="pv-original">
          <div className="pv-pane-head">
            <h3 id="pv-original" className="section-title">Original File</h3>
          </div>
          {bar("Original")}
          {urls.before && stage(0, urls.before, `Page ${number} as the file has it`, originalMarks)}
          <p className="muted pv-foot">{values
            ? "Values shown because you asked, as a reviewer, and recorded on the scan's activity (who and when, never the page)."
            : "Each found value is shown as its shape, so no one sees the originals while reviewing."}</p>
        </section>
        <section className="card pv-pane" aria-labelledby="pv-detect">
          <div className="pv-pane-head">
            <h3 id="pv-detect" className="section-title">What We Detect</h3>
            <span className="pv-chip">{page.detections.length} found{review ? ` · ${review} need review` : ""}</span>
          </div>
          {bar("Detection view")}
          {urls.before && stage(1, urls.before, `Page ${number}, with what was found marked`, found)}
          <p className="muted pv-foot">Each box is a detection, its colour the category; a dashed box needs review
            or is kept. Scores are the model's, not calibrated.</p>
        </section>
      </div>
      ) : (
      <div className="pv-panes">
        <section className="card pv-pane" aria-labelledby="pv-before">
          <div className="pv-pane-head">
            <h3 id="pv-before" className="section-title">Before · What We Found</h3>
            <span className="pv-chip">{toMask} to mask · {kept.size} left as is</span>
          </div>
          {bar("Detection view")}
          {urls.before && stage(0, urls.before, `Page ${number}, with what was found marked`, found)}
          <p className="muted pv-foot">{values
            ? "Values shown because you asked, as a reviewer, and recorded on the scan's activity (who and when, never the page)."
            : "Values are masked on this screen too, so no one sees the originals while reviewing."}</p>
        </section>
        <section className="card pv-pane" aria-labelledby="pv-after">
          <div className="pv-pane-head">
            <h3 id="pv-after" className="section-title">After · Exactly As It Will Be Written</h3>
            <span className="pv-chip pv-chip--info">Black boxes</span>
          </div>
          {bar("Redacted copy")}
          {urls.after
            ? stage(1, urls.after, `Page ${number} as the redacted copy will hold it`, written)
            : <p role="status" className="muted">{errorCopy(page.after_reason ?? "page_unreadable").title}</p>}
          <p className="muted pv-foot">
            {page.method === "image_ocr"
              ? "An image has no text to write a label into, so every redacted value is a black box, whatever the style. The covered pixels are replaced in the file itself."
              // gap T71, T69 (web W98): pages stay vector; only a redacted line is a picture
              : "The page keeps its own text where it can: a line holding a redacted value becomes a picture, with a black box whatever the style. Pictures on a page with text are left out. The rest of the copy can be searched; a redacted value can't be copied, searched or recovered."}
          </p>
        </section>
      </div>
      )}
      </div>
    </div>
  );
}
