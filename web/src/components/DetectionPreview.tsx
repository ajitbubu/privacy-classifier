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
 */
import { Eye } from "lucide-react";
import { type ReactNode, useState } from "react";

import { api, ApiError } from "../api/client";
import type { DetectionCandidate, DetectionPreview as Preview, ScanFile } from "../api/types";
import { CATEGORY_SHORT, MODE_NAMES, type Mode, type Setup } from "../setup";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Select, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";

type Result = "hit" | "low" | "off";
const UNAVAILABLE: Record<string, string> = {
  files_deleted: "This upload's files were deleted.",
  file_too_large_to_preview: "This file is too large to preview. The scan reads it in full.",
  source_unavailable: "This file couldn't be read for a preview.",
  nothing_to_preview: "No text was found in this file's first part.",
  place_too_long_to_preview: "This file's first part is too long to preview. The scan reads it in full.",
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

export function DetectionPreview({ scanId, files, setup, onTurnOn, onMode }: {
  scanId: string; files: Pick<ScanFile, "id" | "name">[]; setup: Setup;
  onTurnOn: (entity: string) => void; onMode: (mode: Mode) => void;
}) {
  const [fileId, setFileId] = useState(files[0]?.id ?? "");
  const [view, setView] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function run() {
    setBusy(true);
    setProblem(null);
    try {
      setView(await api.detectionPreview(scanId, fileId));
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setProblem(`${copy.title} ${copy.fix}`.trim());
    } finally {
      setBusy(false);
    }
  }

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
        <Select size="lg" aria-label="Sample file" value={fileId} onValueChange={(v: string) => { setFileId(v); setView(null); }}
                options={files.map((f) => ({ value: f.id, label: f.name }))} />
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
          <div className="dp-doc" aria-label="What we detect">
            {view.sections.map((s) => <Section key={s.segment_id} text={s.text}
              marks={results.filter((x) => x.c.segment_id === s.segment_id)} />)}
          </div>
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
