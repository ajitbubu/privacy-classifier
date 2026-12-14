/**
 * Detection Preview (gap T74; the Original Design canvas's Configure Detection): before the
 * scan, one uploaded file's first place, detected with every built-in type at the Broad level
 * (POST .../detection-preview). The server returns each candidate with the levels that keep
 * it, so what the person's current choices would keep is worked out here, live, as they change
 * data types or the confidence level; nothing is asked again.
 *
 * The file is shown as its shape (web K1: every character masked, one for one), so the page
 * shows where each candidate sits and nothing of the file. Scores are the model's and are not
 * calibrated, so they are shown as scores, never as a percentage or a probability. A preview of
 * one place says nothing about the rest of the file or the other files: the counts say so.
 *
 * web W97 (the design's two panes): Original File beside What We Detect. A PDF or image shows its
 * first page twice, as a picture the server painted the found values out of: each value's shape in
 * its place, and each candidate boxed by what the current choices do with it (detected, below the
 * level, type off). A reviewer's Show Values asks again with `original` and shows the page as the
 * file has it on the Original side (recorded by the API); a text format's Show Original gives its
 * text there. Hiding keeps what was fetched, so showing it again records nothing new.
 */
import { Eye, EyeOff, ZoomIn, ZoomOut } from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";

import { api, ApiError } from "../api/client";
import type { DetectionCandidate, DetectionPreview as Preview, ScanFile } from "../api/types";
import { lineBoxes, pictureUrl, place } from "./DocumentViewer";
import { CATEGORY_SHORT, MODE_NAMES, type Mode, type Setup } from "../setup";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Select, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";

type Result = "hit" | "low" | "off";
const UNAVAILABLE: Record<string, string> = {
  files_deleted: "This upload's files were deleted.",
  file_too_large_to_preview: "This file is too large to preview. The scan reads it in full.",
  source_unavailable: "This file couldn't be read for a preview.",
  nothing_to_preview: "No text was found in this file's first part.",
  place_too_long_to_preview: "This part of the file is too long to preview. The scan reads it in full.",
  place_not_found: "That part of the file wasn't found.",
};

/** What the person's choices do with one candidate. */
export function resultOf(c: DetectionCandidate, setup: Pick<Setup, "selected" | "mode">): Result {
  if (!setup.selected.includes(c.entity)) return "off";
  return c.kept[setup.mode] ? "hit" : "low";
}

/** The lowest level that keeps it, when the current one doesn't. */
function levelThatKeeps(c: DetectionCandidate, mode: Mode): Mode | null {
  if (c.kept[mode]) return null;
  return (["strict", "balanced", "broad"] as Mode[]).find((m) => c.kept[m]) ?? null;
}

/** A picture from the API as a blob: URL, let go when it changes or the pane goes. */
function useBlob(base64: string | null | undefined): string | null {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!base64) { setUrl(null); return; }
    const made = pictureUrl(base64);
    setUrl(made);
    return () => URL.revokeObjectURL(made);
  }, [base64]);
  return url;
}

const TAG: Record<Result, (c: DetectionCandidate) => string> = {
  hit: (c) => CATEGORY_SHORT[c.category] ?? c.category,
  low: (c) => (c.score === null ? "Low" : c.score.toFixed(2)),
  off: () => "Off",
};

export function DetectionPreview({ scanId, files, setup, onTurnOn, onMode }: {
  scanId: string; files: Pick<ScanFile, "id" | "name">[]; setup: Setup;
  onTurnOn: (entity: string) => void; onMode: (mode: Mode) => void;
}) {
  const [fileId, setFileId] = useState(files[0]?.id ?? "");
  const [placeIndex, setPlaceIndex] = useState(0);  // web W103: the page or part shown
  const [zoom, setZoom] = useState(100);  // web W103: the page's zoom, in percent
  const [view, setView] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  // web W97: the answer with the original, kept once fetched; shown while `showing`
  const [withOriginal, setWithOriginal] = useState<Preview | null>(null);
  const [showing, setShowing] = useState(false);
  const masked = useBlob(view?.page?.before);
  const unmasked = useBlob(showing ? withOriginal?.page?.before : null);

  async function ask(original: boolean, at = placeIndex, file = fileId) {
    if (!file) return;
    setBusy(true);
    setProblem(null);
    try {
      const answer = await api.detectionPreview(scanId, file, original, at);
      if (original) { setWithOriginal(answer); setShowing(true); }
      else { setView(answer); setWithOriginal(null); setShowing(false); }
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setProblem(`${copy.title} ${copy.fix}`.trim());
    } finally {
      setBusy(false);
    }
  }
  const run = () => ask(false);
  // web W103 (the canvas's 02 shows a result straight away): the first file is previewed when the
  // page opens, once; another file or part is previewed when picked
  const asked = useRef(false);
  useEffect(() => {
    if (asked.current || !fileId) return;
    asked.current = true;
    void ask(false);
  }, [fileId]);  // eslint-disable-line react-hooks/exhaustive-deps
  const pickPlace = (at: number) => { setPlaceIndex(at); setWithOriginal(null); setShowing(false); void ask(false, at); };
  const show = () => (withOriginal ? setShowing(true) : void ask(true));

  const results = (view?.candidates ?? []).map((c) => ({ c, result: resultOf(c, setup) }));
  const count = (r: Result) => results.filter((x) => x.result === r).length;
  return (
    <section aria-labelledby="dp-title" className="card section-pad dp">
      <div className="section-head">
        <h2 id="dp-title" className="section-title">Detection Preview</h2>
        <p className="muted section-lede">See what these settings find in one of your files before you scan.
          It updates as you change data types or confidence. The file is shown as its shape: every
          character masked.</p>
      </div>
      <div className="dp-pick">
        <Select size="lg" aria-label="Sample file" value={fileId}
                onValueChange={(v: string) => { setFileId(v); setPlaceIndex(0); setView(null); setWithOriginal(null);
                                                setShowing(false); void ask(false, 0, v); }}
                options={files.map((f) => ({ value: f.id, label: f.name }))} />
        {view && view.places.length > 1 && (
          <Select size="lg" aria-label="Part of the file" value={String(placeIndex)}
                  onValueChange={(v: string) => pickPlace(Number(v))}
                  options={view.places.map((label, i) => ({ value: String(i), label }))} />
        )}
        <Button variant="outline" disabled={!fileId || busy} onClick={() => void run()}>
          <Eye aria-hidden="true" />{busy ? "Previewing…" : view ? "Preview Again" : "Preview This File"}
        </Button>
      </div>
      {problem && <p role="alert" className="inline-error" style={{ margin: 0 }}>{problem}</p>}
      {view?.unavailable_reason && <p role="status" className="muted" style={{ margin: 0 }}>
        {UNAVAILABLE[view.unavailable_reason] ?? "Preview isn't available for this file."}</p>}
      {view && !view.unavailable_reason && (
        <>
          <dl className="dp-counts" aria-live="polite">
            <div><dt>Detected with these settings</dt><dd className="num">{count("hit")}</dd></div>
            <div><dt>Found, but below your confidence level</dt><dd className="num">{count("low")}</dd></div>
            <div><dt>Not looked for: data type is off</dt><dd className="num">{count("off")}</dd></div>
          </dl>
          <p className="muted dp-where">{view.name} · {view.place}{view.read_from_image ? " · text read from image" : ""}
            {view.more_places ? ". Only this part is shown; the scan reads the whole file." : "."} Finding none
            here doesn't mean the file holds no personal data.</p>
          <Panes view={view} results={results} busy={busy} masked={masked} unmasked={unmasked}
                 original={showing ? withOriginal : null} zoom={zoom} onZoom={setZoom}
                 onShow={show} onHide={() => setShowing(false)} />
          <p className="dp-legend muted">
            <span className="dp-mark dp-mark--hit cat-pi">Detected</span> colour is the category ·
            <span className="dp-mark dp-mark--low">Found, below your level</span> ·
            <span className="dp-mark dp-mark--off">Not looked for</span>
          </p>
          {results.length > 0 && (
            <div className="table-scroll">
              <Table aria-label="Detection Preview findings">
                <TableHeader><TableRow>
                  <TableHead className="cell-first">Value</TableHead><TableHead>Data Type</TableHead>
                  <TableHead>Score</TableHead><TableHead>Result</TableHead>
                  <TableHead className="cell-last"><span className="sr-only">Fix</span></TableHead>
                </TableRow></TableHeader>
                <TableBody>
                  {results.map(({ c, result }, i) => {
                    const text = view.sections.find((s) => s.segment_id === c.segment_id)?.text ?? "";
                    const keeps = levelThatKeeps(c, setup.mode);
                    return (
                      <TableRow key={i}>
                        <TableCell className="cell-first mono">{text.slice(c.start, c.end)}</TableCell>
                        <TableCell><span className={`cchip cchip--${c.category}`}><span className="cchip-dot" aria-hidden="true" />
                          {CATEGORY_SHORT[c.category] ?? c.category}</span> {c.type_name}</TableCell>
                        <TableCell className="num">{c.score === null ? "Rule" : c.score.toFixed(2)}</TableCell>
                        <TableCell>{result === "hit" ? <Badge variant="accent">Detected{c.review ? " · for review" : ""}</Badge>
                          : result === "low" ? <Badge variant="warning">Missed · below {MODE_NAMES[setup.mode]}</Badge>
                          : <Badge variant="outline">Missed · type is off</Badge>}</TableCell>
                        <TableCell className="cell-last">
                          {result === "off" ? <Button variant="link" onClick={() => onTurnOn(c.entity)}>Turn On</Button>
                            : result === "low" && keeps ? <Button variant="link" onClick={() => onMode(keeps)}>Use {MODE_NAMES[keeps]}</Button>
                            : null}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
          )}
          <p className="muted" style={{ margin: 0 }}>Scores come from the model and are not calibrated
            probabilities; rules have none.</p>
        </>
      )}
    </section>
  );
}

/** web W97: Original File beside What We Detect, as the page (a PDF or image) or as text. */
function Panes({ view, results, busy, masked, unmasked, original, onShow, onHide, zoom = 100, onZoom }: {
  view: Preview; results: { c: DetectionCandidate; result: Result }[]; busy: boolean;
  masked: string | null; unmasked: string | null; original: Preview | null;
  onShow: () => void; onHide: () => void;
  /** web W103: the pages' zoom, in percent, and its control */
  zoom?: number; onZoom?: (zoom: number) => void;
}) {
  const page = view.page;
  const asPage = !!page && !!masked;
  const shown = asPage ? !!unmasked : !!original;
  const noun = asPage ? "Values" : "Original";
  const kind = (view.name.split(".").pop() ?? "").toUpperCase();
  const where = page ? `Page ${page.page}${page.pages ? ` of ${page.pages}` : ""}` : view.place ?? "";
  const text = (segmentId: string) => view.sections.find((s) => s.segment_id === segmentId)?.text ?? "";
  const bar = (chip: string) => (
    <div className="pv-file">
      <span className="pv-kind" aria-hidden="true">{kind}</span>
      <span className="pv-file-name"><strong>{view.name}</strong><span className="muted">{where}</span></span>
      <span className="pv-chip">{chip}</span>
    </div>
  );
  const sheet = (url: string, alt: string, marks: ReactNode[]) => (
    <div className="pv-stage dp-stage"><div className="pv-sheet" style={{ width: `${zoom}%` }}><img src={url} alt={alt} />{marks}</div></div>
  );
  const shapes = shown ? [] : results.flatMap(({ c }, i) => lineBoxes(c.rects).slice(0, 1).map((r) => (
    <span key={i} aria-hidden="true" className="pv-orig" style={place(r)}>
      <span className="pv-shape">{text(c.segment_id).slice(c.start, c.end)}</span></span>)));
  const boxes = results.flatMap(({ c, result }, i) => lineBoxes(c.rects).map((r, n) => (
    <span key={`${i}-${n}`} aria-hidden="true" style={place(r)}
          className={`dp-box dp-box--${result} cat-${c.category}`}>
      {n === 0 && <span className="pv-shape">{text(c.segment_id).slice(c.start, c.end)}</span>}
      {n === 0 && <span className="dp-box-tag">{TAG[result](c)}</span>}
    </span>)));
  return (
    <>
      {page?.unavailable_reason && (
        <p role="status" className="muted" style={{ margin: 0 }}>The page couldn't be drawn
          ({errorCopy(page.unavailable_reason).title.replace(/\.$/, "").toLowerCase()}), so it is shown as text.</p>
      )}
      {asPage && onZoom && (  // web W103: the canvas's zoom
        <div className="dp-zoom" role="group" aria-label="Zoom">
          <Button variant="ghost" size="icon" aria-label="Zoom out" disabled={zoom <= 50}
                  onClick={() => onZoom(zoom - 25)}><ZoomOut aria-hidden="true" /></Button>
          <span className="num" aria-live="polite">{zoom}%</span>
          <Button variant="ghost" size="icon" aria-label="Zoom in" disabled={zoom >= 200}
                  onClick={() => onZoom(zoom + 25)}><ZoomIn aria-hidden="true" /></Button>
        </div>
      )}
      <div className="pv-panes dp-panes">
        <section className="card pv-pane" aria-labelledby="dp-orig">
          <div className="pv-pane-head">
            <h3 id="dp-orig" className="section-title">Original File</h3>
            {shown
              ? <Button variant="outline" onClick={onHide}><EyeOff aria-hidden="true" />Hide {noun}</Button>
              : <Button variant="outline" disabled={busy} onClick={onShow}><Eye aria-hidden="true" />Show {noun}</Button>}
          </div>
          {bar("Original")}
          {asPage
            ? sheet((shown && unmasked) || masked!, `${where} as the file has it`, shapes)
            : <div className="dp-doc">{(original ?? view).sections.map((s) => (
                <pre key={s.segment_id} className="dp-section">{original ? s.original ?? s.text : s.text}</pre>))}</div>}
          <p className="muted pv-foot">{shown
            ? "Shown because you asked, as a reviewer, and recorded on the scan's activity (who and when, never the file)."
            : asPage ? "Each found value is shown as its shape until you show the values."
              : "The text as shapes, every character masked, until you show it."}</p>
        </section>
        <section className="card pv-pane" aria-labelledby="dp-detect">
          <div className="pv-pane-head">
            <h3 id="dp-detect" className="section-title">What We Detect</h3>
          </div>
          {bar("Detection view")}
          {asPage
            ? sheet(masked!, `${where}, with what these settings find marked`, boxes)
            : <div className="dp-doc" aria-label="What we detect">
                {view.sections.map((s) => <Section key={s.segment_id} text={s.text}
                  marks={results.filter((x) => x.c.segment_id === s.segment_id)} />)}
              </div>}
        </section>
      </div>
    </>
  );
}

/** One section's shape with its candidates marked; overlapping ones are marked once, the first. */
function Section({ text, marks }: { text: string; marks: { c: DetectionCandidate; result: Result }[] }) {
  const parts: ReactNode[] = [];
  let at = 0;
  for (const { c, result } of [...marks].sort((a, b) => a.c.start - b.c.start)) {
    if (c.start < at) continue;
    if (c.start > at) parts.push(text.slice(at, c.start));
    parts.push(<mark key={`${c.start}-${c.entity}`} className={`dp-mark dp-mark--${result} cat-${c.category}`}
                     title={`${c.type_name}${c.score === null ? "" : ` · score ${c.score.toFixed(2)}`}${
                       result === "low" ? " · below your confidence level" : result === "off" ? " · data type is off" : ""}`}>
      {text.slice(c.start, c.end)}</mark>);
    at = c.end;
  }
  parts.push(text.slice(at));
  return <pre className="dp-section">{parts}</pre>;
}
