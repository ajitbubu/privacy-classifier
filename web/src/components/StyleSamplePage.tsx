/**
 * web W102 (the canvas's 03 "Preview on a Sample Page"): before the scan, the first place of one
 * uploaded file as shapes (the Detection Preview's, gap T74), and the same place as the chosen
 * styles would write it. What a scan would keep is worked out as Configure does (the level, the
 * data types on); each kept value becomes its style's output, made from its shape (styleSamples,
 * which mirrors the writer). Never a value: the shapes are all the browser gets. Nothing is
 * stored, and nothing is redacted until a preview is approved after the scan.
 */
import { useEffect, useRef, useState } from "react";

import { api, ApiError } from "../api/client";
import type { Catalog, DetectionCandidate, DetectionPreview } from "../api/types";
import { errorCopy } from "../copy/errors";
import { Button } from "../ds";
import type { Setup } from "../setup";
import { sample, STYLE_NAMES } from "../styleSamples";
import { AccessibleDialog } from "./AccessibleDialog";

/** web W102: a kept candidate, the style it gets, and its output. */
export function afterText(text: string, candidates: DetectionCandidate[], setup: Setup,
                          label: (entity: string) => string): string {
  let out = "";
  let at = 0;
  for (const c of [...candidates].sort((a, b) => a.start - b.start)) {
    if (c.start < at) continue;  // overlapping: the first one wins, as the writer's spans do
    const style = setup.overrides[c.entity] ?? setup.style;
    out += text.slice(at, c.start) + sample(style, { masked_example: text.slice(c.start, c.end),
                                                     label: label(c.entity), id: c.entity }, setup.options);
    at = c.end;
  }
  return out + text.slice(at);
}

export function keptCandidates(preview: DetectionPreview, setup: Setup): DetectionCandidate[] {
  return preview.candidates.filter((c) => c.kept[setup.mode] && setup.selected.includes(c.entity));
}

export function StyleSamplePage({ scanId, fileId, setup, catalog, onClose }: {
  scanId: string; fileId: string; setup: Setup; catalog: Catalog; onClose: () => void;
}) {
  const [preview, setPreview] = useState<DetectionPreview | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  // One request per file: the server runs one preview at a time (a second is scanner_busy), and
  // React may run this effect twice (StrictMode), so a re-run waits on the same answer.
  const asked = useRef<{ key: string; answer: Promise<DetectionPreview> } | null>(null);
  useEffect(() => {
    const key = `${scanId}/${fileId}`;
    if (asked.current?.key !== key) asked.current = { key, answer: api.detectionPreview(scanId, fileId) };
    let live = true;
    asked.current.answer.then((p) => { if (live) setPreview(p); }).catch((caught) => {
      if (!live) return;
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setProblem(`${copy.title} ${copy.fix}`.trim());
    });
    return () => { live = false; };
  }, [scanId, fileId]);
  const label = (entity: string) => catalog.data_types.find((t) => t.id === entity)?.label ?? entity;
  const kept = preview ? keptCandidates(preview, setup) : [];
  const overrides = Object.keys(setup.overrides).length;

  return (
    <AccessibleDialog open onClose={onClose} drawer title="Preview on a Sample Page"
      description={<>{preview ? `${preview.name}${preview.place ? ` · ${preview.place}` : ""} · ` : ""}
        {STYLE_NAMES[setup.style]} style{overrides ? `, ${overrides} ${overrides === 1 ? "override" : "overrides"}` : ""}.
        Values are shown as shapes; nothing is redacted until you approve a preview after the scan.</>}
      footer={<Button variant="default" data-autofocus onClick={onClose}>Done</Button>}>
      {problem && <p role="alert" className="inline-error">{problem}</p>}
      {!preview && !problem && <p className="muted" aria-busy="true">Reading the file…</p>}
      {preview?.unavailable_reason && <p role="status" className="muted">{errorCopy(preview.unavailable_reason).title}</p>}
      {preview && !preview.unavailable_reason && (
        <>
          <p role="status" className="muted" style={{ margin: 0 }}>
            {kept.length === 0 ? "Nothing would be redacted here with these choices. That doesn't mean the file holds no personal data."
              : `${kept.length} ${kept.length === 1 ? "value" : "values"} would be redacted here.`}</p>
          {preview.sections.map((section) => {
            const here = kept.filter((c) => c.segment_id === section.segment_id);
            return (
              <section key={section.segment_id} className="ssp-section" aria-label={section.where}>
                <h3 className="live-label">{section.where}</h3>
                <div className="ssp-panes">
                  <div><span className="live-label">Before</span><pre className="ex ssp-text">{section.text}</pre></div>
                  <div><span className="live-label">After</span>
                    <pre className="ex ssp-text ssp-text--after">{afterText(section.text, here, setup, label)}</pre></div>
                </div>
              </section>
            );
          })}
          {preview.more_places && <p className="muted" style={{ margin: 0 }}>Only the file's first part is shown.</p>}
        </>
      )}
    </AccessibleDialog>
  );
}
