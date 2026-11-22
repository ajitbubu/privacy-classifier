/**
 * Detection Review (web W33; K6, K20; design canvas "Side-by-Side Detection & Redaction
 * Review", Main artboard): a file's text with every detection marked by its label, next to
 * the original. Detection only: nothing is redacted here (K19).
 *
 * The API sends the text as shapes unless a reviewer asks for the original; each such
 * request is recorded on the scan's timeline (who and when, never the text). So the labelled
 * side shows shapes around the labels until the original is shown, and viewers never see it.
 * A detection is selected from either side or the table, and is highlighted in all three.
 */
import { ArrowLeft, Eye, EyeOff, Info, Lock } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { api } from "../api/client";
import type { DocumentSpan, FileDocument } from "../api/types";
import { errorCopy } from "../copy/errors";
import { Badge, Button, TabsList, TabsTrigger } from "../ds";
import { confidence, foundBy, pieces, sectionTitle, why } from "../detections";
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
  const spans = data ? [...data.sections.flatMap((s) => s.spans), ...data.unplaced] : [];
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

  const text = (side: "original" | "labels") => data?.sections.map((section) => (
    <div key={section.locus} className="dv-section">
      <span className="dv-section-title">{sectionTitle(section.locus)}</span>
      <div className="dv-text">
        {pieces(section.text, section.spans).map((piece, index) => piece.span ? (
          <button key={index} type="button" onClick={() => pick(piece.span!)}
                  aria-pressed={isOn(piece.span, section.locus)}
                  aria-label={side === "labels"
                    ? `${piece.span.type_name}${piece.span.score != null ? `, ${confidence(piece.span.score)} confidence` : ", found by a rule"}` +
                      (piece.span.needs_review ? ", needs review" : "")
                    : undefined}
                  className={`dv-hit dv-hit--${side} dv-cat-${piece.span.category}` +
                             (piece.span.needs_review ? " dv-hit--review" : "") +
                             (isOn(piece.span, section.locus) ? " dv-hit--on" : "")}>
            {side === "labels" ? <>{label(piece.span)}{piece.span.score != null &&
              <span className="dv-conf"> {confidence(piece.span.score)}</span>}</>
              : <>{piece.text}<span className="sr-only"> ({piece.span.type_name}
                  {piece.span.needs_review ? ", needs review" : ""})</span></>}
          </button>
        ) : <span key={index}>{piece.text}</span>)}
      </div>
    </div>
  ));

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
      </section>

      {originalProblem && <p role="alert" className="inline-error">The original couldn't be shown: {originalProblem}</p>}
      {doc.error && !original && <p role="alert" className="inline-error">{errorCopy(doc.error.code).title}</p>}
      {data?.unavailable_reason && (
        <p role="status" className="card section-pad" style={{ margin: 0 }}>
          {UNAVAILABLE[data.unavailable_reason] ?? errorCopy(data.unavailable_reason).title}
        </p>
      )}
      {!data && !doc.error && <p className="muted" aria-busy="true">Reading the file…</p>}

      {data && !data.unavailable_reason && (
        <div className="dv-panes">
          <section aria-labelledby="dv-orig" className="card dv-pane">
            <div className="dv-pane-head">
              <div>
                <h2 id="dv-orig" className="section-title">Original</h2>
                <span className="muted dv-sub">The text as read from the file</span>
              </div>
              {can("reviewer") && (
                <Button variant="outline" onClick={() => { setOriginalProblem(null); setOriginal(!original); }}>
                  {original ? <><EyeOff aria-hidden="true" />Hide Original</> : <><Eye aria-hidden="true" />Show Original</>}
                </Button>
              )}
            </div>
            {shown ? (
              <>
                <p role="status" className="banner banner-info dv-note">
                  <Info aria-hidden="true" />
                  <span>Shown because you asked, as a reviewer. This view was recorded on the scan's
                    activity (who and when, never the text). Nothing here is stored.</span>
                </p>
                <div className="dv-body">{text("original")}</div>
              </>
            ) : (
              <div className="dv-locked">
                <span className="dv-lock" aria-hidden="true"><Lock /></span>
                <h3>The original is hidden</h3>
                <p className="muted">Reviewers and admins can show it next to the detections. Each time
                  it's shown, who and when is recorded, never the text. Everyone else sees the
                  labelled side, with the text as shapes.</p>
                <RoleBanner need="reviewer" what="Showing the original text" />
              </div>
            )}
          </section>

          <section aria-labelledby="dv-lab" className="card dv-pane">
            <div className="dv-pane-head">
              <div>
                <h2 id="dv-lab" className="section-title">Detections</h2>
                <span className="muted dv-sub">{shown ? "Each value replaced by its label"
                                                     : "Labels in place; the rest of the text as shapes"}</span>
              </div>
              <span className="muted"><strong className="dv-count">{spans.length} {spans.length === 1 ? "detection" : "detections"}</strong>
                {review > 0 && ` · ${review} needs review`}</span>
            </div>
            <div className="dv-body">{text("labels")}</div>
          </section>
        </div>
      )}

      {data && !data.unavailable_reason && spans.length > 0 && (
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
                    <td className="muted">{"locus" in span ? `${sectionTitle(String(span.locus))} (not placed)`
                      : sectionTitle(data.sections.find((s) => s.spans.includes(span))?.locus ?? "")}</td>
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
