/**
 * Detection Review (web W33, W54, W96; redesign E1; K6, K19, K20): one file's detections on its
 * own text. Detection only: nothing is redacted here (K19).
 *
 * web W96 (the design's Detection Preview): two columns, Original File beside What We Detect,
 * line for line (components/DocumentViewer.tsx), with the text as the API sends it: shapes
 * unless a reviewer asks for the original, each such request recorded on the scan's timeline
 * (who and when, never the text), so viewers never see it. In What We Detect each detection is its
 * shape with a category underline; the strip at the right edge marks where they are; j and k
 * step to the next and previous one (not while typing); the inspector shows the selected one, its
 * score labelled uncalibrated (CLAUDE.md). Show Original is a button, never a single key.
 *
 * web W40, W45, W96: an image's or PDF's original is its pages (DocumentPages, Original File
 * beside What We Detect). A reviewer's opens as its pages, each page shown recorded; Show as
 * Text goes back to the text; Show Values (web W95) shows the page with its values, recorded.
 * Viewers keep the text as shapes.
 */
import { ArrowLeft, Eye, EyeOff, Info, TextQuote } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { api } from "../api/client";
import type { DocumentSpan, FileDocument, FilePage } from "../api/types";
import { DocumentPages, DocumentViewer, type DocRow, PAGE_EXTENSIONS, type StripMark } from "../components/DocumentViewer";
import { PageHeader } from "../components/PageHeader";
import { errorCopy } from "../copy/errors";
import { Badge, Button, TabsList, TabsTrigger } from "../ds";
import { CATEGORY_SHORT } from "../categories";
import { confidence, fieldName, folds, foundBy, layoutOf, lines, pieces, why } from "../detections";
import { usePoll } from "../hooks/usePoll";
import { RoleBanner, useCan } from "../session/SessionGate";
import { typing } from "../shell/CommandPalette";

const UNAVAILABLE: Record<string, string> = {
  files_deleted: "The scan's files have been deleted, so their text can't be shown. Counts stay on the results.",
  file_too_large_to_view: "This file is too large to show here. Its detections are on the results and in Preview.",
  document_too_long_to_view: "This file's text is too long to show here. Its detections are on the results and in Preview.",
  format_not_viewable: "This file type can't be shown as text yet. Its detections are on the results and in Preview.",
  source_unavailable: "The file couldn't be read just now. Try again; if it keeps failing, scan it again.",
};

const status = (span: DocumentSpan) => span.needs_review ? <Badge variant="warning">NEEDS REVIEW</Badge>
  : span.decision === "keep" ? <Badge variant="outline">KEEP</Badge> : <Badge variant="info">DETECTED</Badge>;

// CLAUDE.md: model scores are uncalibrated unless measured
const scoreText = (span: DocumentSpan) => span.score == null ? "None (found by a rule)" : `${confidence(span.score)}, uncalibrated`;

export const CATEGORY_NAMES: Record<string, string> = {
  pi: "Personal information", phi: "Health information", pfi: "Financial information",
  sens: "Sensitive category", oid: "Online identifier", cred: "Credential", custom: "Custom",
};

export function DetectionReview() {
  const { id = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const can = useCan();
  const scan = usePoll(() => api.getScan(id), null, [id]);
  const files = scan.data?.files ?? [];
  // Only one of this scan's files: an id from a link is never put in a request unchecked.
  const wanted = params.get("file");
  const fileId = files.find((f) => f.id === wanted)?.id
    ?? files.find((f) => f.findings_count > 0)?.id ?? files[0]?.id ?? "";
  const [original, setOriginal] = useState(false);
  // Fetched once per file and mode, never polled: each original view is recorded.
  const doc = usePoll<FileDocument | null>(
    () => (fileId ? api.fileDocument(id, fileId, original) : Promise.resolve(null)), null,
    [id, fileId, original]);
  const [selected, setSelected] = useState<string | null>(null);
  // web W104: the folded runs of lines opened again, by file, place and first line (as W94's)
  const [opened, setOpened] = useState<ReadonlySet<string>>(() => new Set());
  const [asPage, setAsPage] = useState(true);  // web W40; W96: a reviewer's page format opens as its pages
  const [page, setPage] = useState<FilePage | null>(null);
  // Review of PR #9: when the original can't be had (refused, offline), go back to the
  // shapes and say why, so neither pane nor the toggle disappears.
  const [originalProblem, setOriginalProblem] = useState<string | null>(null);
  useEffect(() => {
    if (original && doc.error) {
      setOriginalProblem(errorCopy(doc.error.code).title);
      setOriginal(false);
    }
  }, [original, doc.error]);
  // web W54: j and k step through this file's detections in order; never while typing, with a
  // modifier held, or over a dialog. Show Original has no key (redesign E1).
  const [steps, setSteps] = useState<string[]>([]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey || typing(event)) return;
      if (event.key !== "j" && event.key !== "k") return;
      if (document.querySelector("[role='dialog'], [role='alertdialog']") || steps.length === 0) return;
      event.preventDefault();
      setSelected((now) => {
        const at = now == null ? -1 : steps.indexOf(now);
        if (event.key === "j") return steps[Math.min(at + 1, steps.length - 1)];
        return steps[at <= 0 ? 0 : at - 1];
      });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [steps]);

  if (scan.error) return <p role="alert" className="inline-error">{errorCopy(scan.error.code).title}</p>;
  if (!scan.data) return <p className="muted" aria-busy="true">Loading…</p>;
  // The answer for this file AND this mode: after Hide Original, never the original's text.
  const data = doc.data && doc.data.file_id === fileId && doc.data.original === original ? doc.data : null;
  const shown = original && data?.original === true;
  const file = files.find((f) => f.id === fileId);
  const showPage = asPage && can("reviewer") && !!file && PAGE_EXTENSIONS.includes(file.extension);
  const shownPage = showPage && page && page.file_id === fileId && !page.unavailable_reason ? page : null;
  const spans: DocumentSpan[] = shownPage ? [...shownPage.detections, ...shownPage.unplaced]
    : showPage ? [] : data ? [...data.sections.flatMap((s) => s.spans), ...data.unplaced] : [];
  // web W15: the server names the place
  const where = (span: DocumentSpan) => "locus" in span ? `${span.where} (not placed)` : span.where;
  const review = spans.filter((s) => s.needs_review).length;
  const pick = (span: DocumentSpan) => setSelected(span.occurrence_id);
  // A detection inside another (First name inside Person) is drawn as the outer one, so
  // selecting it lights the outer one up.
  const chosen = data?.sections.flatMap((s) => s.spans.map((span) => ({ span, locus: s.locus })))
    .find((x) => x.span.occurrence_id === selected);
  const isOn = (span: DocumentSpan, locus: string) => !!chosen && chosen.locus === locus &&
    span.start <= chosen.span.start && chosen.span.end <= span.end;
  const chooseFile = (next: string) => {
    setSelected(null);
    setOriginal(false);
    setParams({ file: next }, { replace: true });
  };
  const finished = ["completed", "stopped"].includes(scan.data.state) && scan.data.files_state === "present";

  const order = spans.map((s) => s.occurrence_id);
  if (order.join("|") !== steps.join("|")) setSteps(order);
  const current = spans.find((s) => s.occurrence_id === selected) ?? null;

  // One fragment of a line (web W38). A detection over a line break is drawn on each line it
  // covers; its button is where it starts.
  const fragment = (locus: string, index: number,
                    piece: { text: string; span: DocumentSpan | null; first: boolean }) => {
    const span = piece.span;
    if (!span) return <span key={index}>{piece.text}</span>;
    const className = `dv-hit dv-cat-${span.category}` +
      (span.needs_review ? " dv-hit--review" : "") + (isOn(span, locus) ? " dv-hit--on" : "");
    if (!piece.first) return <span key={index} className={className}>{piece.text}</span>;
    // web W104 (the canvas's File Viewer): each detection carries its category's short tag
    const tag = CATEGORY_SHORT[span.category as keyof typeof CATEGORY_SHORT] ?? span.category;
    return (
      <button key={index} type="button" onClick={() => pick(span)} aria-pressed={isOn(span, locus)}
              aria-label={`${span.type_name}${span.needs_review ? ", needs review" : ""}, ` +
                          `${order.indexOf(span.occurrence_id) + 1} of ${order.length}`}
              className={className}>{piece.text}<span className="dv-tag" aria-hidden="true">{tag}</span></button>
    );
  };
  const marks: StripMark[] = [];
  const rows: DocRow[] = [];
  for (const section of data?.sections ?? []) {
    const title = <span className="dv-section-title">{section.where}</span>;
    rows.push({ key: `${section.locus}#title`, kind: "title", left: title, right: title });
    const all = lines(pieces(section.text, section.spans));
    const layout = layoutOf(section.locus);
    const lineRow = (n: number) => {
      const line = all[n];
      for (const piece of line) {
        if (piece.span && piece.first) marks.push({ key: piece.span.occurrence_id, at: rows.length,
          category: piece.span.category, on: isOn(piece.span, section.locus) });
      }
      const text = line.map((piece) => piece.text).join("");
      const marked = line.map((piece, index) => fragment(section.locus, index, piece));
      // web W104: a field's or header's name set apart from its value, on both sides
      const name = layout === "text" ? 0 : fieldName(line[0]);
      if (name === 0) {
        // web W96: the same line, unmarked, on the Original File side
        rows.push({ key: `${section.locus}#${n}`, kind: "line", left: text, right: marked,
                    tone: layout === "text" ? undefined : layout });
        return;
      }
      const key = <span className="dv-key">{text.slice(0, name)}</span>;
      rows.push({ key: `${section.locus}#${n}`, kind: "line", tone: layout as "fields" | "headers",
                  left: <>{key}{text.slice(name)}</>,
                  right: <>{key}{line[0].text.slice(name)}{marked.slice(1)}</> });
    };
    // web W104: a long run of lines with nothing found is one row until opened (W94's folding);
    // a detection's line is never folded, so the strip, j and k still reach every one
    for (const part of folds(all.map((line) => line.some((p) => p.span)))) {
      const key = `${fileId}:${original}:${section.locus}#${part.from}`;
      const count = part.to - part.from;
      if (part.kind === "lines" || opened.has(key)) {
        for (let n = part.from; n < part.to; n += 1) lineRow(n);
        continue;
      }
      const open = () => setOpened((now) => new Set(now).add(key));
      rows.push({ key: `${section.locus}#fold${part.from}`, kind: "fold",
        left: <button type="button" className="sbs-fold-open" aria-label={`${count} lines, nothing found. Show them`}
                      onClick={open}>
                {count} lines, nothing found · <span className="sbs-fold-show">Show them</span></button>,
        right: <span className="muted">{count} lines, nothing found</span> });
    }
  }
  for (const mark of marks) mark.at /= Math.max(rows.length, 1);

  const pages = can("reviewer") && !!file && PAGE_EXTENSIONS.includes(file.extension);
  // web W104: how many detections each page holds, for the page strip (from the shapes' text)
  const pageCounts: Record<number, number> = {};
  for (const section of data?.sections ?? []) {
    const n = Number(/(?:^|\/)(?:page|frame)\/(\d+)/.exec(section.locus)?.[1]);
    if (n) pageCounts[n] = (pageCounts[n] ?? 0) + section.spans.length;
  }
  // web W109: while nothing lists the detections (the file can't be shown, or its page is still
  // loading), the header gives the file's own count, never 0
  const listed = !!shownPage || (!showPage && !!data && !data.unavailable_reason);
  const total = listed ? spans.length : (file?.findings_count ?? 0);
  const count = `${total} ${total === 1 ? "detection" : "detections"}` + (listed && review > 0 ? ` · ${review} needs review` : "");

  return (
    <>
      <PageHeader
        crumbs={<nav aria-label="Breadcrumb" className="breadcrumb">
          <Link to="/scans">Scans</Link><span aria-hidden="true"> / </span>
          <Link to={`/scans/${id}/results`}>{scan.data.name}</Link><span aria-hidden="true"> / </span>Detections
        </nav>}
        title="Detection Review"
        meta={<>{file?.name ?? ""}{file ? " · " : ""}<strong className="dv-count">{count}</strong> · nothing is redacted here</>}
        actions={<div className="header-actions">
          <Button variant="outline" size="xl" as={Link} to={`/scans/${id}/results`}>
            <ArrowLeft aria-hidden="true" />Back to Results
          </Button>
          {finished && can("reviewer") && (
            <Button variant="default" size="xl" as={Link} to={`/scans/${id}/redaction`}>Start Redaction Job</Button>
          )}
        </div>} />

      <section aria-label="Files" className="card dv-bar">
        <TabsList variant="line" className="tabs44" aria-label="Files">
          {files.map((f) => (
            <TabsTrigger key={f.id} active={f.id === fileId} onSelect={() => chooseFile(f.id)}>
              {f.name} · {f.findings_count}
            </TabsTrigger>
          ))}
        </TabsList>
        <ul className="dv-legend" aria-label="Legend">
          {/* Every category this file has, each in its own colour (review of PR #9) */}
          {[...new Set(spans.map((s) => s.category))].sort().map((category) => (
            <li key={category}><span aria-hidden="true" className={`dv-swatch dv-cat-${category}`} />
              {CATEGORY_NAMES[category] ?? category}</li>
          ))}
          {review > 0 && <li><span aria-hidden="true" className="dv-swatch dv-swatch--review" />Needs review</li>}
        </ul>
        {pages && (
          // web W45, W96: an image's or PDF's original is its pages, a reviewer's by default
          <div className="pv-toggle">
            {showPage
              ? <Button variant="outline" className="h44" onClick={() => setAsPage(false)}>
                  <TextQuote aria-hidden="true" />Show as Text</Button>
              : <Button variant="outline" className="h44" onClick={() => { setOriginal(false); setAsPage(true); }}>
                  <Eye aria-hidden="true" />Show Original</Button>}
            <span className="muted">{showPage
              ? "Shown to you as a reviewer, and recorded on the scan's activity (who and when, never the page). Show as Text for the text as shapes."
              : "The original is each page as it looks. Viewing it is recorded."}</span>
          </div>
        )}
      </section>

      <div className="dr-layout">
        <div className="dr-main">
          {showPage && (
            <div className="dv-panes">
              <DocumentPages key={fileId} scanId={id} fileId={fileId} panes="detection" canShowValues
                             selection={selected} onPick={setSelected} onLoad={setPage}
                             pageCounts={pageCounts} />
            </div>
          )}

          {!showPage && <>
          {originalProblem && <p role="alert" className="inline-error">The original couldn't be shown: {originalProblem}</p>}
          {doc.error && !original && <p role="alert" className="inline-error">{errorCopy(doc.error.code).title}</p>}
          {data?.unavailable_reason && (
            <p role="status" className="card section-pad" style={{ margin: 0 }}>
              {UNAVAILABLE[data.unavailable_reason] ?? errorCopy(data.unavailable_reason).title}
            </p>
          )}
          {!data && !doc.error && <p className="muted" aria-busy="true">Reading the file…</p>}

          {data && !data.unavailable_reason && (
            <DocumentViewer selection={selected} rows={rows} marks={marks} onMark={setSelected}
              cover={shown ? undefined : (
                <div className="dv-locked">
                  <span className="dv-lock"><EyeOff aria-hidden="true" /></span>
                  <h3>The original is hidden</h3>
                  <p className="muted">{pages
                    ? "This file's original is its pages: use Show Original above. Each view is recorded on the scan's activity (who and when, never the content)."
                    : "Shown only when a reviewer asks. Each view is recorded on the scan's activity (who and when, never the text)."}</p>
                  {can("reviewer") && !pages && (
                    <Button variant="outline" onClick={() => { setOriginalProblem(null); setOriginal(true); }}>
                      <Eye aria-hidden="true" />Show Original</Button>
                  )}
                  {!can("reviewer") && <RoleBanner need="reviewer" what="Showing the original text" />}
                </div>
              )}
              left={{
                id: "dv-orig", title: "Original File",
                sub: shown ? "As read from the file" : "The text as shapes until you show it",
                action: can("reviewer") && !pages && (
                  <Button variant="outline" onClick={() => { setOriginalProblem(null); setOriginal(!original); }}>
                    {original ? <><EyeOff aria-hidden="true" />Hide Original</> : <><Eye aria-hidden="true" />Show Original</>}
                  </Button>
                ),
                note: shown ? (
                  <p role="status" className="banner banner-info">
                    <Info aria-hidden="true" />
                    <span>Shown because you asked, as a reviewer. This view was recorded on the scan's
                      activity (who and when, never the text). Nothing here is stored.</span>
                  </p>
                ) : <RoleBanner need="reviewer" what="Showing the original text" />,
              }}
              right={{
                id: "dv-doc", title: "What We Detect",
                sub: "Each detection underlined, its colour the category",
              }} />
          )}
          </>}
        </div>

        {(shownPage || (!showPage && data && !data.unavailable_reason)) && (
          <aside aria-labelledby="dr-inspector" className="card dr-inspector">
            <h2 id="dr-inspector" className="section-title">Selected Detection</h2>
            {spans.length === 0 ? (
              <p className="muted">No detections were found in this file. That doesn't mean it holds no personal data.</p>
            ) : current ? (
              <dl className="dr-facts">
                <dt>Data type</dt><dd>{current.type_name}</dd>
                <dt>Where</dt><dd>{where(current)}</dd>
                <dt>Found by</dt><dd>{foundBy(current.detectors)}</dd>
                <dt>Why</dt><dd>{why(current.validation)}</dd>
                <dt>Score</dt><dd>{scoreText(current)}</dd>
                <dt>Status</dt><dd>{status(current)}</dd>
              </dl>
            ) : (
              <p className="muted">Select a detection, or press <kbd>j</kbd> and <kbd>k</kbd> to step through them.</p>
            )}
          </aside>
        )}
      </div>

      {(shownPage || (!showPage && data && !data.unavailable_reason)) && spans.length > 0 && (
        <section aria-labelledby="dv-list" className="card" style={{ padding: "20px 0 8px", display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="section-head" style={{ padding: "0 20px" }}>
            <h2 id="dv-list" className="section-title">Detections in This File</h2>
          </div>
          <div className="dv-table">
            <table>
              <thead>
                <tr><th scope="col">Data type</th><th scope="col">Where</th><th scope="col">Found by</th>
                  <th scope="col" className="num">Score (uncalibrated)</th><th scope="col">Why</th><th scope="col">Status</th></tr>
              </thead>
              <tbody>
                {spans.map((span) => (
                  <tr key={span.occurrence_id} className={selected === span.occurrence_id ? "dv-row--on" : undefined}>
                    <td><button type="button" className="dv-row-pick" onClick={() => pick(span)}
                                aria-pressed={selected === span.occurrence_id}>{span.type_name}</button></td>
                    <td className="muted">{where(span)}</td>
                    <td>{foundBy(span.detectors)}</td>
                    <td className="num">{confidence(span.score) ?? "Rule"}</td>
                    <td className="muted">{why(span.validation)}</td>
                    <td>{status(span)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </>
  );
}
