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
 */
import { Eye, EyeOff, Info } from "lucide-react";
import { useState } from "react";

import { api, ApiError } from "../api/client";
import type { DocumentSpan, Scan, Style } from "../api/types";
import { errorCopy } from "../copy/errors";
import { Button, Input, TabsList, TabsTrigger } from "../ds";
import { confidence, foundBy, pieces, sectionTitle, why } from "../detections";
import { usePoll } from "../hooks/usePoll";
import { STYLE_NAMES } from "../styleSamples";

type Decision = { decision: "redact" | "keep" | null; reason?: string | null };

const CATEGORY: Record<string, string> = {
  pi: "Personal information", phi: "Health information", pfi: "Financial information",
  sens: "Sensitive category", oid: "Online identifier", cred: "Credential", custom: "Custom",
};

export function RedactionSideBySide({ scan, style, version, readOnly, canSeeOriginal, onSet }: {
  scan: Scan; style: Style; version: number; readOnly: boolean; canSeeOriginal: boolean;
  onSet: (occurrenceId: string, body: Decision) => void;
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

  const data = doc.data && doc.data.file_id === fileId ? doc.data : null;
  const original = originals[fileId];
  const placed = data ? data.sections.flatMap((s) => s.spans.map((span) => ({ span, locus: s.locus }))) : [];
  // Review of PR #9: detections whose place couldn't be shown still count and can be decided.
  const unplaced = (data?.unplaced ?? []).map((span) => ({ span: span as DocumentSpan, locus: span.locus }));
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
  const chooseFile = (next: string) => { setFileId(next); setSelected(null); setKeeping(false); };
  const isOn = (span: DocumentSpan, locus: string) => !!chosen && chosen.locus === locus &&
    span.start <= chosen.span.start && chosen.span.end <= span.end;

  const column = (side: "original" | "redacted") => data?.sections.map((section) => {
    const text = original?.[section.locus] ?? section.text;
    if (side === "redacted" && section.output === "removed") {
      return (
        <div key={section.locus} className="dv-section">
          <span className="dv-section-title">{sectionTitle(section.locus)}</span>
          <p className="rv-removed">Left out of the copy: form fields are not carried into a redacted PDF,
            so none of these values is in it.</p>
        </div>
      );
    }
    if (side === "original") {
      return (
        <div key={section.locus} className="dv-section">
          <span className="dv-section-title">{sectionTitle(section.locus)}</span>
          <div className="dv-text">
            {pieces(text, section.spans).map((piece, index) => piece.span ? (
              <button key={index} type="button" onClick={() => pick(piece.span!.occurrence_id)}
                      aria-pressed={isOn(piece.span, section.locus)}
                      className={`dv-hit dv-cat-${piece.span.category}` +
                        (isOn(piece.span, section.locus) ? " dv-hit--on" : "")}>
                {piece.text}<span className="sr-only"> ({piece.span.type_name})</span>
              </button>
            ) : <span key={index}>{piece.text}</span>)}
          </div>
        </div>
      );
    }
    // The redacted side: the writer's merged redactions (a redacted detection inside a kept
    // one is still redacted; overlaps take their union and the strictest style), and the
    // kept detections nothing redacts, outlined (review of PR #9).
    const redactions = section.redactions ?? [];
    const byId = new Map(section.spans.map((span) => [span.occurrence_id, span]));
    const items = [
      ...redactions.map((r) => ({ start: r.start, end: r.end, redaction: r, kept: null as DocumentSpan | null })),
      ...section.spans.filter((span) => span.decision === "keep"
          && !redactions.some((r) => r.start < span.end && span.start < r.end))
        .map((span) => ({ start: span.start, end: span.end, redaction: null, kept: span })),
    ].sort((a, b) => a.start - b.start || b.end - a.end);
    return (
      <div key={section.locus} className="dv-section">
        <span className="dv-section-title">{sectionTitle(section.locus)}</span>
        <div className="dv-text">
          {pieces(text, items).map((piece, index) => {
            if (!piece.span) return <span key={index}>{piece.text}</span>;
            const { redaction, kept } = piece.span;
            const first = kept ?? byId.get(redaction!.occurrence_ids[0]);
            if (!first) return <span key={index}>{piece.text}</span>;
            const on = isOn(first, section.locus) || (!!redaction && !!chosen && chosen.locus === section.locus
              && redaction.occurrence_ids.includes(chosen.span.occurrence_id));
            return (
              <button key={index} type="button" onClick={() => pick(first.occurrence_id)} aria-pressed={on}
                      aria-label={kept ? `${kept.type_name}, kept as it is`
                        : section.output === "boxes" ? `${first.type_name}, covered by a black box`
                        : `${first.type_name}, written as ${redaction!.after ?? "a label"}`}
                      className={`dv-hit dv-cat-${first.category}` +
                        (kept ? " rv-kept" : section.output === "boxes" ? " rv-box" : " rv-out") +
                        (on ? " dv-hit--on" : "")}>
                {kept ? piece.text : redaction!.after ?? "█"}
              </button>
            );
          })}
        </div>
      </div>
    );
  });

  const d = chosen?.span;
  // What the copy holds in this detection's place, as the writer produces it.
  const writes = (span: DocumentSpan, locus: string) => {
    const output = data?.sections.find((s) => s.locus === locus)?.output;
    if (output === undefined) return "Not shown in the text; decided here as usual";
    if (output === "removed") return "Nothing: form fields are left out of the copy";
    if (span.decision === "keep") return "Unchanged (kept)";
    if (output === "boxes") return "A black box (PDF pages are images)";
    return span.after ?? "—";
  };
  return (
    <section aria-labelledby="sbs-title" className="rv">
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
        {data && !data.unavailable_reason && (
          <p className="muted" style={{ margin: 0, fontSize: 13 }}>
            Style: <strong className="dv-count">{STYLE_NAMES[style]}</strong> · <strong className="dv-count">{redactCount} redact</strong> ·{" "}
            <strong className="dv-count">{spans.length - redactCount} keep</strong> in this file
          </p>
        )}
      </div>

      {problem && <p role="alert" className="inline-error">{problem}</p>}
      {doc.error && <p role="alert" className="inline-error">{errorCopy(doc.error.code).title}</p>}
      {!data && !doc.error && <p className="muted" aria-busy="true">Reading the file…</p>}
      {data?.unavailable_reason && (
        <p role="status" className="card section-pad" style={{ margin: 0 }}>
          This file can't be shown side by side ({errorCopy(data.unavailable_reason).title.toLowerCase()}). Its
          findings are in the tables below.
        </p>
      )}

      {data && !data.unavailable_reason && (
        <div className="dv-panes">
          <section aria-labelledby="rv-orig" className="card dv-pane">
            <div className="dv-pane-head">
              <div>
                <h3 id="rv-orig" className="section-title">Original</h3>
                <span className="muted dv-sub">{original ? "As read from the file" : "The text as shapes until you show it"}</span>
              </div>
              {canSeeOriginal && (original
                ? <Button variant="outline" onClick={hideOriginal}><EyeOff aria-hidden="true" />Hide Original</Button>
                : <Button variant="outline" disabled={loadingOriginal} onClick={() => void showOriginal()}>
                    <Eye aria-hidden="true" />{loadingOriginal ? "Showing…" : "Show Original"}</Button>)}
            </div>
            {original && (
              <p role="status" className="banner banner-info dv-note">
                <Info aria-hidden="true" />
                <span>Shown because you asked, as a reviewer, and recorded on the scan's activity (who and
                  when, never the text).</span>
              </p>
            )}
            <div className="dv-body">{column("original")}</div>
          </section>

          <section aria-labelledby="rv-red" className="card dv-pane">
            <div className="dv-pane-head">
              <div>
                <h3 id="rv-red" className="section-title">Redacted</h3>
                <span className="muted dv-sub">What the copy will contain (values as shapes)</span>
              </div>
            </div>
            <div className="dv-body">
              {column("redacted")}
              {data.sections.some((s) => s.output === "boxes") && (
                <p className="muted rv-foot">This PDF is written as page images: every redacted value is a
                  black box, whatever the style, and its text can't be selected.</p>
              )}
            </div>
          </section>

          {d && chosen && (
            <aside aria-labelledby="rv-detail" className="card rv-detail">
              <div>
                <span className="dv-section-title">Detection detail</span>
                <h3 id="rv-detail" className="rv-detail-title">{d.type_name}</h3>
              </div>
              <dl className="rv-dl">
                <dt>Category</dt><dd>{CATEGORY[d.category] ?? d.category}</dd>
                <dt>Where</dt><dd>{sectionTitle(chosen.locus)}</dd>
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
          )}
        </div>
      )}
      {unplaced.length > 0 && (
        <section aria-labelledby="rv-unplaced" className="card section-pad">
          <h3 id="rv-unplaced" className="section-title">Not Shown in the Text ({unplaced.length})</h3>
          <p className="muted" style={{ margin: 0 }}>Their place in the text read again couldn't be confirmed
            (for example a page the scan read with OCR). They are redacted or kept as decided; select one
            to see it and decide.</p>
          <ul className="rv-unplaced">
            {unplaced.map(({ span, locus }) => (
              <li key={span.occurrence_id}>
                <button type="button" className="dv-row-pick" aria-pressed={chosen?.span.occurrence_id === span.occurrence_id}
                        onClick={() => pick(span.occurrence_id)}>{span.type_name}</button>
                <span className="muted"> · {sectionTitle(locus)} · {span.decision === "keep" ? "Keep" : "Redact"}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </section>
  );
}
