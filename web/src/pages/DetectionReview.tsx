/**
 * Detection Review (web W33; K6, K20; design canvas "Side-by-Side Detection & Redaction
 * Review", Main artboard): a file's text with every detection marked by its label, next to
 * the original. Detection only: nothing is redacted here (K19).
 *
 * The API sends the text as shapes unless a reviewer asks for the original; each such
 * request is recorded on the scan's timeline (who and when, never the text). So the labelled
 * side shows shapes around the labels until the original is shown, and viewers never see it.
 * A detection is selected from either side or the table, and is highlighted in all three.
 *
 * web W40: a reviewer can show an image or PDF as its pages instead (components/PageView.tsx),
 * each page as it looks with what was found marked; each page shown is recorded.
 */
import { ArrowLeft, Eye, EyeOff, FileImage, Info, Lock, TextQuote } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { api } from "../api/client";
import type { DocumentSpan, FileDocument, FilePage } from "../api/types";
import { PAGE_EXTENSIONS, PageView } from "../components/PageView";
import { SideBySide, type SideRow } from "../components/SideBySide";
import { errorCopy } from "../copy/errors";
import { Badge, Button, TabsList, TabsTrigger } from "../ds";
import { confidence, foundBy, lines, pieces, why } from "../detections";
import { usePoll } from "../hooks/usePoll";
import { RoleBanner, useCan } from "../session/SessionGate";

const UNAVAILABLE: Record<string, string> = {
  files_deleted: "The scan's files have been deleted, so their text can't be shown. Counts stay on the results.",
  file_too_large_to_view: "This file is too large to show here. Its detections are on the results and in Preview.",
  document_too_long_to_view: "This file's text is too long to show here. Its detections are on the results and in Preview.",
  format_not_viewable: "This file type can't be shown as text yet. Its detections are on the results and in Preview.",
  source_unavailable: "The file couldn't be read just now. Try again; if it keeps failing, scan it again.",
};

const label = (span: DocumentSpan) => `[${span.type_name.toUpperCase()}]`;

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
  const [asPage, setAsPage] = useState(false);  // web W40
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

  // One fragment of a line (web W38). A detection over a line break is drawn on each line it
  // covers; its button (and, on the labels side, its label) is where it starts.
  const fragment = (side: "original" | "labels", locus: string, index: number,
                    piece: { text: string; span: DocumentSpan | null; first: boolean }) => {
    const span = piece.span;
    if (!span) return <span key={index}>{piece.text}</span>;
    const className = `dv-hit dv-hit--${side} dv-cat-${span.category}` +
      (span.needs_review ? " dv-hit--review" : "") + (isOn(span, locus) ? " dv-hit--on" : "");
    if (!piece.first) return side === "labels" ? null : <span key={index} className={className}>{piece.text}</span>;
    return (
      <button key={index} type="button" onClick={() => pick(span)} aria-pressed={isOn(span, locus)}
              aria-label={side === "labels"
                ? `${span.type_name}${span.score != null ? `, ${confidence(span.score)} confidence` : ", found by a rule"}` +
                  (span.needs_review ? ", needs review" : "")
                : undefined}
              className={className}>
        {side === "labels" ? <>{label(span)}{span.score != null &&
          <span className="dv-conf"> {confidence(span.score)}</span>}</>
          : <>{piece.text}<span className="sr-only"> ({span.type_name}
              {span.needs_review ? ", needs review" : ""})</span></>}
      </button>
    );
  };
  const rows: SideRow[] = (data?.sections ?? []).flatMap((section) => {
    const title = <span className="dv-section-title">{section.where}</span>;
    return [{ key: `${section.locus}#title`, kind: "title" as const, left: title, right: title },
      ...lines(pieces(section.text, section.spans)).map((line, n) => ({
        key: `${section.locus}#${n}`, kind: "line" as const,
        left: line.map((piece, index) => fragment("original", section.locus, index, piece)),
        right: line.map((piece, index) => fragment("labels", section.locus, index, piece)),
      }))];
  });

  return (
    <>
      <header className="page-header">
        <div className="page-header-text">
          <nav aria-label="Breadcrumb" className="breadcrumb">
            <Link to="/scans">Scans</Link><span aria-hidden="true"> / </span>
            <Link to={`/scans/${id}/results`}>{scan.data.name}</Link><span aria-hidden="true"> / </span>Detections
          </nav>
          <h1 className="page-title">Detection Review</h1>
          <p className="page-lede">Each detection is marked on the file's own text. Check what was found
            before you start a redaction job; nothing is redacted here.</p>
        </div>
        <div className="header-actions">
          <Button variant="outline" size="xl" as={Link} to={`/scans/${id}/results`}>
            <ArrowLeft aria-hidden="true" />Back to Results
          </Button>
          {finished && can("reviewer") && (
            <Button variant="default" size="xl" as={Link} to={`/scans/${id}/redaction`}>Start Redaction Job</Button>
          )}
        </div>
      </header>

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
        {can("reviewer") && file && PAGE_EXTENSIONS.includes(file.extension) && (
          <div className="pv-toggle">
            {showPage
              ? <Button variant="outline" className="h44" onClick={() => setAsPage(false)}>
                  <TextQuote aria-hidden="true" />Show as Text</Button>
              : <Button variant="outline" className="h44" onClick={() => setAsPage(true)}>
                  <FileImage aria-hidden="true" />Show the Page</Button>}
            <span className="muted">{showPage
              ? "Shown because you asked, as a reviewer, and recorded on the scan's activity (who and when, never the page)."
              : "See each page as it looks, with what was found marked. The page is the original, so viewing it is recorded."}</span>
          </div>
        )}
      </section>

      {showPage && (
        <div className="dv-panes">
          <PageView key={fileId} scanId={id} fileId={fileId} showAfter={false}
                    selection={selected} onPick={setSelected} onLoad={setPage} />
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
        <SideBySide selection={selected} rows={rows}
          left={{
            id: "dv-orig", title: "Original", sub: "The text as read from the file",
            action: can("reviewer") && (
              // web W45: a PDF's or image's original is its page, opened through the page route
              <Button variant="outline" onClick={() => {
                setOriginalProblem(null);
                if (!original && file && PAGE_EXTENSIONS.includes(file.extension)) setAsPage(true);
                else setOriginal(!original);
              }}>
                {original ? <><EyeOff aria-hidden="true" />Hide Original</> : <><Eye aria-hidden="true" />Show Original</>}
              </Button>
            ),
            note: shown && (
              <p role="status" className="banner banner-info">
                <Info aria-hidden="true" />
                <span>Shown because you asked, as a reviewer. This view was recorded on the scan's
                  activity (who and when, never the text). Nothing here is stored.</span>
              </p>
            ),
          }}
          right={{
            id: "dv-lab", title: "Detections",
            sub: shown ? "Each value replaced by its label" : "Labels in place; the rest of the text as shapes",
            action: (
              <span className="muted"><strong className="dv-count">{spans.length} {spans.length === 1 ? "detection" : "detections"}</strong>
                {review > 0 && ` · ${review} needs review`}</span>
            ),
          }}
          cover={shown ? undefined : (
            <div className="dv-locked">
              <span className="dv-lock" aria-hidden="true"><Lock /></span>
              <h3>The original is hidden</h3>
              <p className="muted">Reviewers and admins can show it next to the detections. Each time
                it's shown, who and when is recorded, never the text. Everyone else sees the
                labelled side, with the text as shapes.</p>
              <RoleBanner need="reviewer" what="Showing the original text" />
            </div>
          )} />
      )}
      </>}

      {(shownPage || (!showPage && data && !data.unavailable_reason)) && spans.length > 0 && (
        <section aria-labelledby="dv-list" className="card" style={{ padding: "20px 0 8px", display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="section-head" style={{ padding: "0 20px" }}>
            <h2 id="dv-list" className="section-title">Detections in This File</h2>
            <p className="muted section-lede">Select one to find it on both sides.</p>
          </div>
          <div className="dv-table">
            <table>
              <thead>
                <tr><th scope="col">Data type</th><th scope="col">Where</th><th scope="col">Found by</th>
                  <th scope="col" className="num">Confidence</th><th scope="col">Why</th><th scope="col">Status</th></tr>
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
                    <td>{span.needs_review ? <Badge variant="warning">NEEDS REVIEW</Badge>
                         : span.decision === "keep" ? <Badge variant="outline">KEEP</Badge>
                         : <Badge variant="info">DETECTED</Badge>}</td>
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
