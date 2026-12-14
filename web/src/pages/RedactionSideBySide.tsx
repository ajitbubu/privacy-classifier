/**
 * The redaction job's side-by-side review (web W34; K21; design canvas "Side-by-Side
 * Detection & Redaction Review", Redaction artboard): a file's original next to what the
 * redacted copy will contain, with the selected detection's detail and its decision.
 *
 * The redacted column is built from what the API says each detection becomes (`after`, built
 * from the value's shape as Preview's After column is; a kept detection stays as it is). The
 * text around the detections is shown as shapes until a reviewer shows the original; the
 * original is fetched once per file when asked (and recorded by the API), and kept in memory
 * while decisions change, so a decision does not record another view.
 *
 * web W40: an image or PDF can be shown as its pages instead (components/DocumentViewer.tsx), the
 * page as it looks before and after. web W94 (K21 departure): a reviewer's opens as its pages
 * (each recorded by the page route); Show as Text goes back to the shapes. In the text view, a
 * long run of lines with nothing found folds into one row (detections.folds).
 *
 * web W15: `focus` (Preview's "Show in context", reviewers and admins only, K6) moves the view
 * to a file and selects a detection; for a page format it opens that page.
 */
import { Eye, EyeOff, FileImage, Info, TextQuote } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { api, ApiError } from "../api/client";
import type { DocumentSpan, FileDocument, FilePage, Scan, Style } from "../api/types";
import { DocumentPages, DocumentViewer, type DocRow, PAGE_EXTENSIONS } from "../components/DocumentViewer";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Input, TabsList, TabsTrigger } from "../ds";
import { confidence, folds, foundBy, lines, pieces, why } from "../detections";
import { usePoll } from "../hooks/usePoll";
import { CATEGORY_SHORT } from "../setup";
import { STYLE_NAMES } from "../styleSamples";

type Decision = { decision: "redact" | "keep" | null; reason?: string | null };
type Section = FileDocument["sections"][number];
type Redaction = NonNullable<Section["redactions"]>[number];

const CATEGORY: Record<string, string> = {
  pi: "Personal information", phi: "Health information", pfi: "Financial information",
  sens: "Sensitive category", oid: "Online identifier", cred: "Credential", custom: "Custom",
};

/** web W15: where Preview asked the view to go; `seq` makes the same place askable twice. */
export type Focus = { fileId: string; occurrenceId: string; page: number | null; seq: number };

export function RedactionSideBySide({ scan, style, version, readOnly, canSeeOriginal, onSet, focus = null }: {
  scan: Scan; style: Style; version: number; readOnly: boolean; canSeeOriginal: boolean;
  onSet: (occurrenceId: string, body: Decision) => void; focus?: Focus | null;
}) {
  const files = scan.files ?? [];
  const [fileId, setFileId] = useState(files.find((f) => f.findings_count > 0)?.id ?? files[0]?.id ?? "");
  const doc = usePoll(() => (fileId ? api.fileDocument(scan.id, fileId, false, style) : Promise.resolve(null)),
                      null, [scan.id, fileId, style, version]);
  const [originals, setOriginals] = useState<Record<string, Record<string, string>>>({});
  const [loadingOriginal, setLoadingOriginal] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [keeping, setKeeping] = useState(false);
  const [reason, setReason] = useState("");
  // web W40: the page view, a reviewer's choice kept while moving between files; web W94: on
  // until they choose the text (`pageable` below holds it to a reviewer's PDF or image)
  const [asPage, setAsPage] = useState(true);
  // web W94: the folded runs of lines opened again, by file, place and first line
  const [opened, setOpened] = useState<ReadonlySet<string>>(() => new Set());
  const [page, setPage] = useState<FilePage | null>(null);
  const [firstPage, setFirstPage] = useState(1);
  const top = useRef<HTMLElement>(null);

  // web W15 (K6): only a reviewer gets a focus with a page; the page is the original, so
  // opening it goes through the page route, which records it.
  useEffect(() => {
    if (!focus) return;
    const target = files.find((f) => f.id === focus.fileId);
    setFileId(focus.fileId);
    setSelected(focus.occurrenceId);
    setKeeping(false);
    if (focus.page && canSeeOriginal && target && PAGE_EXTENSIONS.includes(target.extension)) {
      setAsPage(true);
      setFirstPage(focus.page);
    } else {
      setFirstPage(1);  // the page view stays the reviewer's choice (review of PR #57)
    }
    top.current?.scrollIntoView?.({ block: "start" });
  }, [focus?.seq]);  // eslint-disable-line react-hooks/exhaustive-deps

  const data = doc.data && doc.data.file_id === fileId ? doc.data : null;
  const file = files.find((f) => f.id === fileId);
  const pageable = canSeeOriginal && !!file && PAGE_EXTENSIONS.includes(file.extension);
  const showPage = asPage && pageable;
  const shownPage = showPage && page && page.file_id === fileId && !page.unavailable_reason ? page : null;
  const pageLocus = shownPage && (file?.extension === ".pdf" ? `pdf/page/${shownPage.page}` : `image/frame/${shownPage.page}`);
  const original = originals[fileId];
  const placed = shownPage ? shownPage.detections.map((span) => ({ span: span as DocumentSpan, locus: pageLocus! }))
    : data ? data.sections.flatMap((s) => s.spans.map((span) => ({ span, locus: s.locus }))) : [];
  // Review of PR #9: detections whose place couldn't be shown still count and can be decided.
  const unplaced = ((shownPage ? shownPage.unplaced : data?.unplaced) ?? [])
    .map((span) => ({ span: span as DocumentSpan, locus: span.locus }));
  const spans = [...placed, ...unplaced];
  const chosen = spans.find((x) => x.span.occurrence_id === selected)
    ?? spans.find((x) => x.span.needs_review) ?? spans[0];
  const redactCount = spans.filter((x) => x.span.decision === "redact").length;
  const pick = (occurrenceId: string) => { setSelected(occurrenceId); setKeeping(false); };

  async function showOriginal() {
    setLoadingOriginal(true);
    setProblem(null);
    try {
      const full = await api.fileDocument(scan.id, fileId, true, style);
      setOriginals((now) => ({ ...now, [fileId]: Object.fromEntries(full.sections.map((s) => [s.locus, s.text])) }));
    } catch (caught) {
      setProblem(errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error").title);
    }
    setLoadingOriginal(false);
  }
  const hideOriginal = () => setOriginals((now) => { const next = { ...now }; delete next[fileId]; return next; });
  const chooseFile = (next: string) => { setFileId(next); setSelected(null); setKeeping(false); setFirstPage(1); };
  const isOn = (span: DocumentSpan, locus: string) => !!chosen && chosen.locus === locus &&
    span.start <= chosen.span.start && chosen.span.end <= span.end;

  // The original side, one line's fragments (web W38): a detection over a line break is
  // drawn on each line; its button is where it starts.
  const originalLine = (locus: string, line: { text: string; span: DocumentSpan | null; first: boolean }[]) =>
    line.map((piece, index) => {
      const span = piece.span;
      if (!span) return <span key={index}>{piece.text}</span>;
      const className = `dv-hit dv-cat-${span.category}` + (isOn(span, locus) ? " dv-hit--on" : "");
      if (!piece.first) return <span key={index} className={className}>{piece.text}</span>;
      return (
        <button key={index} type="button" onClick={() => pick(span.occurrence_id)}
                aria-pressed={isOn(span, locus)} className={className}>
          {piece.text}<span className="sr-only"> ({span.type_name})</span>
        </button>
      );
    });

  // The redacted side: the writer's merged redactions (a redacted detection inside a kept
  // one is still redacted; overlaps take their union and the strictest style), and the
  // kept detections nothing redacts, outlined (review of PR #9).
  type Item = { start: number; end: number; redaction: Redaction | null; kept: DocumentSpan | null };
  const redactedLine = (section: Section, line: { text: string; span: Item | null; first: boolean }[]) => {
    const byId = new Map(section.spans.map((span) => [span.occurrence_id, span]));
    return line.map((piece, index) => {
      if (!piece.span) return <span key={index}>{piece.text}</span>;
      const { redaction, kept } = piece.span;
      const first = kept ?? byId.get(redaction!.occurrence_ids[0]);
      if (!first) return <span key={index}>{piece.text}</span>;
      const on = isOn(first, section.locus) || (!!redaction && !!chosen && chosen.locus === section.locus
        && redaction.occurrence_ids.includes(chosen.span.occurrence_id));
      const className = `dv-hit dv-cat-${first.category}` +
        (kept ? " rv-kept" : section.output === "boxes" ? " rv-box" : " rv-out") + (on ? " dv-hit--on" : "");
      if (!piece.first) {
        // Past a line break: a kept value goes on as it is; a page box covers this line too;
        // what a text copy writes stands once, where the value starts.
        if (kept) return <span key={index} className={className}>{piece.text}</span>;
        return section.output === "boxes"
          ? <span key={index} aria-hidden="true" className={className}>{"█".repeat(Array.from(piece.text).length)}</span>
          : null;
      }
      return (
        <button key={index} type="button" onClick={() => pick(first.occurrence_id)} aria-pressed={on}
                aria-label={kept ? `${kept.type_name}, kept as it is`
                  : section.output === "boxes" ? `${first.type_name}, covered by a black box`
                  : `${first.type_name}, written as ${redaction!.after ?? "a label"}`}
                className={className}>
          {kept ? piece.text : redaction!.after ?? "█"}
        </button>
      );
    });
  };

  const rows: DocRow[] = (data?.sections ?? []).flatMap((section) => {
    const text = original?.[section.locus] ?? section.text;
    const title = <span className="dv-section-title">{section.where}</span>;
    const left = lines(pieces(text, section.spans));
    const redactions = section.redactions ?? [];
    const items: Item[] = [
      ...redactions.map((r) => ({ start: r.start, end: r.end, redaction: r, kept: null })),
      ...section.spans.filter((span) => span.decision === "keep"
          && !redactions.some((r) => r.start < span.end && span.start < r.end))
        .map((span) => ({ start: span.start, end: span.end, redaction: null, kept: span })),
    ].sort((a, b) => a.start - b.start || b.end - a.end);
    // Both sides split the same text, so they have the same lines.
    const right = lines(pieces(text, items));
    const removed = section.output === "removed";
    const lineRow = (n: number): DocRow => ({
      key: `${section.locus}#${n}`, kind: "line", left: originalLine(section.locus, left[n]),
      right: removed ? (n === 0 && <p className="rv-removed">Left out of the copy: form fields are not
        carried into a redacted PDF, so none of these values is in it.</p>)
        : redactedLine(section, right[n] ?? []),
      rightRows: removed && n === 0 ? left.length : undefined, covered: removed && n > 0,
    });
    // web W94: a long run of lines with nothing found is one row until opened (not a form
    // section left out of the copy: its note spans all its lines)
    const hits = left.map((line, n) => line.some((p) => p.span) || (right[n] ?? []).some((p) => p.span));
    const body = removed ? left.map((_, n) => lineRow(n)) : folds(hits).flatMap((part): DocRow[] => {
      const key = `${fileId}:${section.locus}#${part.from}`;
      const count = part.to - part.from;
      if (part.kind === "lines" || opened.has(key)) {
        return Array.from({ length: count }, (_, i) => lineRow(part.from + i));
      }
      return [{ key: `${section.locus}#fold${part.from}`, kind: "fold",
        left: <button type="button" className="sbs-fold-open" aria-label={`${count} lines, nothing found. Show them`}
                      onClick={() => setOpened((now) => new Set(now).add(key))}>
                {count} lines, nothing found · <span className="sbs-fold-show">Show them</span></button>,
        right: <span className="muted">{count} lines, nothing redacted</span> }];
    });
    return [{ key: `${section.locus}#title`, kind: "title" as const, left: title, right: title }, ...body];
  });

  const d = chosen?.span;
  // What the copy holds in this detection's place, as the writer produces it.
  const writes = (span: DocumentSpan, locus: string) => {
    if (shownPage) {  // web W40: images and PDF pages are written as pictures
      if (locus.endsWith("/form")) return "Nothing: form fields are left out of the copy";
      return span.decision === "keep" ? "Unchanged (kept)" : "A black box over it, whatever the style";
    }
    const output = data?.sections.find((s) => s.locus === locus)?.output;
    if (output === undefined) return "Not shown in the text; decided here as usual";
    if (output === "removed") return "Nothing: form fields are left out of the copy";
    if (span.decision === "keep") return "Unchanged (kept)";
    if (output === "boxes") return "A black box (PDF pages are images)";
    return span.after ?? "—";
  };
  const detail = () => d && chosen && (
    <aside aria-labelledby="rv-detail" className="card rv-detail">
      <div>
        <span className="dv-section-title">Detection detail</span>
        <h3 id="rv-detail" className="rv-detail-title">{d.type_name}</h3>
      </div>
      <dl className="rv-dl">
        <dt>Category</dt><dd>{CATEGORY[d.category] ?? d.category}</dd>
        <dt>Where</dt><dd>{chosen.span.where}</dd>
        <dt>Found by</dt><dd>{foundBy(d.detectors)}</dd>
        <dt>Confidence</dt><dd>{confidence(d.score) ?? "Rule match"}</dd>
        <dt>Why</dt><dd>{why(d.validation)}</dd>
        <dt>Style</dt><dd>{d.style ? STYLE_NAMES[d.style] : "None (kept)"}</dd>
        <dt>Writes</dt><dd className={d.decision === "redact" && d.after && data?.sections.find(
          (s) => s.locus === chosen.locus)?.output === "text" ? "ex" : undefined}>{writes(d, chosen.locus)}</dd>
        {d.decision === "keep" && d.reason && <><dt>Reason</dt><dd>{d.reason}</dd></>}
      </dl>
      {d.needs_review && (
        <p className="rv-review">The detector wasn't sure this is personal data, so it is kept unless
          you choose Redact.</p>
      )}
      {!readOnly && (keeping ? (
        <div className="reason-form">
          <label htmlFor="rv-reason" className="field-label">Reason for keeping this {d.type_name} (required)</label>
          <Input id="rv-reason" value={reason} maxLength={500} autoFocus
                 onChange={(e: { target: { value: string } }) => setReason(e.target.value)} />
          <div style={{ display: "flex", gap: 8 }}>
            <Button variant="default" className="h44" disabled={!reason.trim()}
                    onClick={() => { onSet(d.occurrence_id, { decision: "keep", reason }); setKeeping(false); }}>Save</Button>
            <Button variant="ghost" className="h44" onClick={() => setKeeping(false)}>Cancel</Button>
          </div>
        </div>
      ) : (
        <div className="rv-actions" role="group" aria-label={`Decision for this ${d.type_name}`}>
          {d.decision === "keep"
            ? <Button variant="default" className="h44" onClick={() => onSet(d.occurrence_id, { decision: "redact" })}>Redact</Button>
            : <Button variant="outline" className="h44" onClick={() => { setKeeping(true); setReason(""); }}>Keep…</Button>}
        </div>
      ))}
    </aside>
  );
  return (
    <section ref={top} aria-labelledby="sbs-title" className="rv">
      <div className="card dv-bar">
        <div className="section-head">
          <h2 id="sbs-title" className="section-title">Side by Side</h2>
          <p className="muted section-lede">The original next to what the copy will contain. Values are
            shown as shapes, so a kept character reads as X.</p>
        </div>
        <TabsList variant="line" className="tabs44" aria-label="Files">
          {files.map((f) => (
            <TabsTrigger key={f.id} active={f.id === fileId} onSelect={() => chooseFile(f.id)}>
              {f.name} · {f.findings_count}
            </TabsTrigger>
          ))}
        </TabsList>
        {pageable && (
          <div className="pv-toggle">
            {showPage
              ? <Button variant="outline" className="h44" onClick={() => setAsPage(false)}>
                  <TextQuote aria-hidden="true" />Show as Text</Button>
              : <Button variant="outline" className="h44" onClick={() => setAsPage(true)}>
                  <FileImage aria-hidden="true" />Show the Page</Button>}
            <span className="muted">{showPage
              ? "Shown to you as a reviewer, and recorded on the scan's activity (who and when, never the page). Show as Text for the text as shapes."
              : "See each page as it looks, before and after. The page is the original, so viewing it is recorded."}</span>
          </div>
        )}
        {(shownPage || (!showPage && data && !data.unavailable_reason)) && (
          // web W72 (the canvas's Before / After): the counts as a badge, the categories as chips
          <div className="rv-counts">
            <Badge variant="info">{STYLE_NAMES[style]} style</Badge>
            <Badge variant="secondary">{redactCount} to mask · {spans.length - redactCount} left as is</Badge>
            <span className="sr-only">in this file</span>
            {[...new Set(spans.map((x) => x.span.category))].map((c) => (
              <span key={c} className={`cchip cchip--${c}`}><span className="cchip-dot" aria-hidden="true" />
                {CATEGORY_SHORT[c] ?? c} · {spans.filter((x) => x.span.category === c).length}</span>
            ))}
          </div>
        )}
      </div>

      {problem && <p role="alert" className="inline-error">{problem}</p>}
      {showPage && (
        <div className="dv-panes">
          <DocumentPages key={`${fileId}:${firstPage}:${focus?.seq ?? 0}`} firstPage={firstPage} scanId={scan.id} fileId={fileId} style={style} version={version}
                    selection={chosen?.span.occurrence_id ?? null} onPick={pick} onLoad={setPage}
                    canShowValues />
          {detail()}
        </div>
      )}
      {!showPage && doc.error && <p role="alert" className="inline-error">{errorCopy(doc.error.code).title}</p>}
      {!showPage && !data && !doc.error && <p className="muted" aria-busy="true">Reading the file…</p>}
      {!showPage && data?.unavailable_reason && (
        <p role="status" className="card section-pad" style={{ margin: 0 }}>
          This file can't be shown side by side ({errorCopy(data.unavailable_reason).title.toLowerCase()}). Its
          findings are in the tables below.{pageable && " A reviewer can show its pages instead."}
        </p>
      )}

      {!showPage && data && !data.unavailable_reason && (
        <div className="dv-panes">
          <DocumentViewer level="h3" selection={selected} rows={rows}
            left={{
              id: "rv-orig", title: "Before · What We Found",
              sub: original ? "As read from the file" : "The text as shapes until you show it",
              action: canSeeOriginal && (original
                ? <Button variant="outline" onClick={hideOriginal}><EyeOff aria-hidden="true" />Hide Original</Button>
                // web W45: a PDF's or image's original is its page, opened through the page route
                : <Button variant="outline" disabled={loadingOriginal}
                          onClick={() => (pageable ? setAsPage(true) : void showOriginal())}>
                    <Eye aria-hidden="true" />{loadingOriginal ? "Showing…" : "Show Original"}</Button>),
              note: original ? (
                <p role="status" className="banner banner-info">
                  <Info aria-hidden="true" />
                  <span>Shown because you asked, as a reviewer, and recorded on the scan's activity (who and
                    when, never the text).</span>
                </p>
              ) : <p className="muted rv-foot">Values are masked on this screen too, so no one sees the originals while reviewing.</p>,
            }}
            right={{
              id: "rv-red", title: "After · Exactly As It Will Be Written", sub: "What the copy will contain (values as shapes)",
              note: data.sections.some((s) => s.output === "boxes") ? (
                <p className="muted rv-foot">This PDF is written as page images: every redacted value is a
                  black box, whatever the style, and its text can't be selected.</p>
              ) : <p className="muted rv-foot">Masked text is replaced in the file itself: it can't be copied, searched
                  or recovered from the redacted copy.</p>,
            }} />

          {detail()}
        </div>
      )}
      {unplaced.length > 0 && (
        <section aria-labelledby="rv-unplaced" className="card section-pad">
          <h3 id="rv-unplaced" className="section-title">Not Shown in the Text ({unplaced.length})</h3>
          <p className="muted" style={{ margin: 0 }}>Their place in the text read again couldn't be confirmed
            (for example a page the scan read with OCR). They are redacted or kept as decided; select one
            to see it and decide.</p>
          <ul className="rv-unplaced">
            {unplaced.map(({ span }) => (
              <li key={span.occurrence_id}>
                <button type="button" className="dv-row-pick" aria-pressed={chosen?.span.occurrence_id === span.occurrence_id}
                        onClick={() => pick(span.occurrence_id)}>{span.type_name}</button>
                <span className="muted"> · {span.where} · {span.decision === "keep" ? "Keep" : "Redact"}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </section>
  );
}
