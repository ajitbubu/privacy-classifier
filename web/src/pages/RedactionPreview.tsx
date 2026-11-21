/**
 * Redaction Preview (RedactionPreview.dc.html) with ui design 1A, 3B, 3C, 3D and
 * ui eng D4, D13, D17, D22, D24, D27:
 *  - findings 25 per page, each masked before and exactly as it will be written
 *    after; values are masked on the server and never stored;
 *  - Decisions table per data type (Redact / Keep with a reason / another style)
 *    and Keep with a reason on any single finding; "Partly redacted" when a kept
 *    finding overlaps a redacted one;
 *  - per-file "Will also be removed" panel; Approve and Redact sends the hashes
 *    of what is on screen, and a stale snapshot opens "Something changed".
 */
import { ArrowLeft, ChevronLeft, ChevronRight, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { RoleBanner, useCan } from "../session/SessionGate";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { Preview, PreviewRow, Scan, Style } from "../api/types";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useAnnounce } from "../components/Announcer";
import { Steps } from "../components/Steps";
import { RedactionSideBySide } from "./RedactionSideBySide";
import { errorCopy } from "../copy/errors";
import { Button, Checkbox, Input, Select, Table, TableBody, TableCell, TableHead, TableHeader,
         TableRow, TabsList, TabsTrigger } from "../ds";
import { usePoll } from "../hooks/usePoll";
import { availableStyles, STYLE_NAMES } from "../styleSamples";
export const CHANGED: Record<string, string> = {
  occurrences: "Findings were re-scanned",
  config: "Detection settings were changed",
  style: "The style or a decision was changed",
  sources: "A source file changed",
};
const UNAVAILABLE: Record<string, string> = {
  format_not_previewable: "Preview isn't available for this file type",
  file_too_large_to_preview: "Preview isn't available for files of this type over 10 MB",
  files_deleted: "Files were deleted",
  source_unavailable: "The file couldn't be read",
};

export function RedactionPreview() {
  const { id = "" } = useParams();
  const scan = usePoll(() => api.getScan(id), null, [id]);
  if (scan.error) return <p role="alert" className="inline-error">{errorCopy(scan.error.code).title}</p>;
  if (!scan.data) return <p className="muted" aria-busy="true">Loading…</p>;
  return <PreviewScreen scan={scan.data} />;
}

export function PreviewScreen({ scan }: { scan: Scan }) {
  const navigate = useNavigate();
  const announce = useAnnounce();
  const [page, setPage] = useState(1);
  const [style, setStyle] = useState<Style>(scan.config.style ?? "label");
  const preview = usePoll(() => api.preview(scan.id, page, style), null, [scan.id, page, style]);
  // gap T26b: hash and pseudonymize only where the server has their key.
  const limits = usePoll(api.limits, null);
  const styles = availableStyles(limits.data);
  const readOnly = !useCan()("reviewer");
  // web W34: the side-by-side view reloads after every decision change
  const [version, setVersion] = useState(0);
  const [checked, setChecked] = useState(false);
  const [saving, setSaving] = useState(false);
  const [stale, setStale] = useState<string[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  async function act(work: () => Promise<unknown>) {
    setProblem(null);
    try {
      await work();
      setChecked(false);  // what was checked has changed
      setVersion((v) => v + 1);
      await preview.refresh();
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setProblem(`${copy.title} ${copy.fix}`);
    }
  }

  async function approve(data: Preview) {
    setSaving(true);
    setProblem(null);
    try {
      await api.approve(scan.id, style, data.hashes);
      announce("Approval saved. Redacting.");
      navigate(`/scans/${scan.id}/results`);
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "approval_stale") {
        setStale((caught.detail as { changed?: string[] })?.changed ?? []);
      } else {
        const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
        setProblem(`${copy.title} ${copy.fix}`);
      }
      setSaving(false);
    }
  }

  const data = preview.data;
  return (
    <>
      <header className="page-header">
        <div className="page-header-text">
          <nav aria-label="Breadcrumb" className="breadcrumb">
            <Link to="/scans">Scans</Link><span aria-hidden="true"> / </span>
            <Link to={`/scans/${scan.id}/results`}>{scan.name}</Link><span aria-hidden="true"> / </span>Redaction Job
          </nav>
          <h1 className="page-title">Redaction Preview</h1>
          <p className="page-lede">Check exactly how your files will look before we write the redacted copies.
            Values are masked here; nothing is written until you approve.</p>
        </div>
        <Button variant="outline" size="xl" as={Link} to={`/scans/${scan.id}/results`}>
          <ArrowLeft aria-hidden="true" />Back to Results
        </Button>
      </header>

      <Steps current={2} scanId={scan.id} flow="redaction" />
      <RoleBanner need="reviewer" what="Changing a decision or approving a redaction" />
      {problem && <p role="alert" className="inline-error">{problem}</p>}
      {preview.error && !data && <p role="alert" className="inline-error">{errorCopy(preview.error.code).title}</p>}

      <div className="style-bar">
        <span id="style-label" className="field-label">Default style</span>
        <TabsList variant="line" className="tabs44" aria-labelledby="style-label">
          {styles.map((s) => (
            <TabsTrigger key={s} active={style === s}
                         onSelect={() => { setStyle(s); setChecked(false); }}>{STYLE_NAMES[s]}</TabsTrigger>
          ))}
        </TabsList>
      </div>

      {!data ? <p className="muted" aria-busy="true">Loading findings…</p> : (
        <>
          <RedactionSideBySide scan={scan} style={style} version={version} readOnly={readOnly}
                               canSeeOriginal={!readOnly}
                               onSet={(occurrence, body) => void act(() => api.setFindingDecision(scan.id, occurrence, body))} />
          <DecisionsTable data={data} styles={styles} readOnly={readOnly} onSet={(entity, body) => act(() => api.setTypeDecision(scan.id, entity, body))}
                          onClear={(entity) => act(() => api.clearTypeDecision(scan.id, entity))} />
          <FindingsTable data={data} page={page} onPage={setPage} readOnly={readOnly}
                         onSet={(row, body) => act(() => api.setFindingDecision(scan.id, row.occurrence_id, body))} />
          <Removals data={data} />
          <section aria-labelledby="approve-title" className="card section-pad">
            <h2 id="approve-title" className="section-title">Approve Redaction</h2>
            <label className="approve-check">
              <Checkbox checked={checked} onCheckedChange={setChecked} aria-describedby="approve-text" />
              <span id="approve-text">I've checked these samples. Redact the <strong>{data.totals.redact} findings</strong> and
                keep <strong>{data.totals.keep}</strong> in <strong>{data.removals.length} files</strong> using{" "}
                {STYLE_NAMES[style]} as the default style, and remove the parts listed.</span>
            </label>
            <p className="muted" style={{ margin: 0 }}>{data.totals.redact} findings will be redacted, {data.totals.keep} kept.</p>
            {data.totals.keep_needs_review > 0 && (
              <p role="note" style={{ margin: 0 }}>
                <strong>{data.totals.keep_needs_review} of the kept findings need review.</strong>{" "}
                The detector was not sure they are personal data, so they stay in the copies unless you choose Redact for them above.
              </p>
            )}
            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 12 }}>
              <Button variant="default" size="xl" disabled={readOnly || !checked || saving} onClick={() => void approve(data)}>
                <ShieldCheck aria-hidden="true" />{saving ? "Saving approval…" : "Approve and Redact"}
              </Button>
              {!checked && <span className="muted">Tick the box above to turn on Approve and Redact.</span>}
            </div>
          </section>
        </>
      )}

      <AccessibleDialog open={stale !== null} onClose={() => setStale(null)}
        title="Something changed since you opened this preview"
        description="Approve only what you've seen: preview again, then approve."
        footer={<Button variant="default" data-autofocus onClick={() => {
          setStale(null); setChecked(false); void preview.refresh(); }}>Preview Again</Button>}>
        <ul style={{ margin: 0, paddingLeft: 20 }}>
          {(stale ?? []).map((d) => <li key={d}>{CHANGED[d] ?? d}</li>)}
        </ul>
        <p className="muted" style={{ margin: 0 }}>Your decisions are kept wherever the same finding still exists.</p>
      </AccessibleDialog>
    </>
  );
}

type TypeBody = { decision: "redact" | "keep"; style?: Style | null; reason?: string | null };

// gap T33: provenance of a finding kept by default because it needs review (store.NEEDS_REVIEW).
const NEEDS_REVIEW = "default:needs_review";

function DecisionsTable({ data, styles, readOnly, onSet, onClear }: {
  data: Preview; styles: Style[]; readOnly: boolean; onSet: (entity: string, body: TypeBody) => void; onClear: (entity: string) => void;
}) {
  const [keeping, setKeeping] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const options = [{ value: "default", label: "Redact (default style)" }, { value: "keep", label: "Keep" },
                   ...styles.map((s) => ({ value: `style:${s}`, label: `Redact as ${STYLE_NAMES[s]}` }))];
  const valueOf = (t: Preview["types"][number]) =>
    !t.rule ? "default" : t.rule.decision === "keep" ? "keep" : t.rule.style ? `style:${t.rule.style}` : "default";
  function pick(entity: string, value: string) {
    if (value === "keep") { setKeeping(entity); setReason(""); return; }
    setKeeping(null);
    if (value === "default") onClear(entity);
    else onSet(entity, { decision: "redact", style: value.slice(6) as Style });
  }
  return (
    <section aria-labelledby="dec-title" className="card" style={{ padding: "20px 0 8px", display: "flex", flexDirection: "column", gap: 12 }}>
      <div className="section-head" style={{ padding: "0 20px" }}>
        <h2 id="dec-title" className="section-title">Decisions</h2>
        <p className="muted section-lede">One row per data type. A choice here applies to every finding of that
          type, including ones found later, unless you change a single finding below.</p>
      </div>
      <Table aria-labelledby="dec-title">
        <TableHeader><TableRow>
          <TableHead style={{ paddingLeft: 20 }}>Data Type</TableHead>
          <TableHead style={{ textAlign: "right" }}>Findings</TableHead>
          <TableHead>Decision</TableHead>
          <TableHead style={{ paddingRight: 20 }}>Result</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          {data.types.map((t) => (
            <TableRow key={t.entity}>
              <TableCell style={{ paddingLeft: 20, fontWeight: 500 }}>{t.type_name}</TableCell>
              <TableCell className="num" style={{ textAlign: "right" }}>{t.count}</TableCell>
              <TableCell style={{ minWidth: 220, whiteSpace: "normal" }}>
                {readOnly ? <span>{options.find((o) => o.value === valueOf(t))?.label}</span> : (
                  <Select className="h44" size="lg" aria-label={`Decision for ${t.type_name}`}
                          value={keeping === t.entity ? "keep" : valueOf(t)} options={options}
                          onValueChange={(v: string) => pick(t.entity, v)} />
                )}
                {keeping === t.entity && (
                  <ReasonForm label={`Reason for keeping every ${t.type_name}`}
                              value={reason} onChange={setReason} onCancel={() => setKeeping(null)}
                              onSave={() => { onSet(t.entity, { decision: "keep", reason }); setKeeping(null); }} />
                )}
                {t.rule?.decision === "keep" && keeping !== t.entity && (
                  <span className="muted" style={{ display: "block", fontSize: 12, marginTop: 4 }}>Reason: {t.rule.reason}</span>
                )}
              </TableCell>
              <TableCell style={{ paddingRight: 20 }}>{t.redact} redacted, {t.keep} kept</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </section>
  );
}

function ReasonForm({ label, value, onChange, onSave, onCancel }: {
  label: string; value: string; onChange: (v: string) => void; onSave: () => void; onCancel: () => void;
}) {
  const id = `reason-${label.replace(/\W+/g, "-")}`;
  return (
    <div className="reason-form">
      <label htmlFor={id} className="field-label">{label} (required)</label>
      <Input id={id} value={value} maxLength={500} autoFocus
             onChange={(e: { target: { value: string } }) => onChange(e.target.value)} />
      <div style={{ display: "flex", gap: 8 }}>
        <Button variant="default" className="h44" disabled={!value.trim()} onClick={onSave}>Save</Button>
        <Button variant="ghost" className="h44" onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  );
}

function FindingsTable({ data, page, onPage, readOnly, onSet }: {
  data: Preview; page: number; onPage: (p: number) => void; readOnly: boolean;
  onSet: (row: PreviewRow, body: { decision: "redact" | "keep" | null; reason?: string | null }) => void;
}) {
  const [keeping, setKeeping] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const pages = Math.max(1, Math.ceil(data.total / data.page_size));
  return (
    <section aria-labelledby="find-title" className="card" style={{ padding: "20px 0 8px", display: "flex", flexDirection: "column", gap: 12 }}>
      <div style={{ padding: "0 20px", display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
        <div className="section-head">
          <h2 id="find-title" className="section-title">Findings</h2>
          <p className="muted section-lede">Before is masked; After is exactly what will be written.</p>
        </div>
        <nav aria-label="Findings pages" style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <Button variant="outline" size="icon" className="h44" aria-label="Previous page" disabled={page <= 1}
                  onClick={() => onPage(page - 1)}><ChevronLeft aria-hidden="true" /></Button>
          <span className="num">Page {page} of {pages}</span>
          <Button variant="outline" size="icon" className="h44" aria-label="Next page" disabled={page >= pages}
                  onClick={() => onPage(page + 1)}><ChevronRight aria-hidden="true" /></Button>
        </nav>
      </div>
      <Table aria-labelledby="find-title">
        <TableHeader><TableRow>
          <TableHead style={{ paddingLeft: 20 }}>File</TableHead><TableHead>Data Type</TableHead>
          <TableHead>Before</TableHead><TableHead>After</TableHead>
          <TableHead style={{ paddingRight: 20 }}>Decision</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          {data.rows.map((r) => (
            <TableRow key={r.occurrence_id}>
              <TableCell style={{ paddingLeft: 20 }}>{r.file_name}</TableCell>
              <TableCell>{r.type_name}</TableCell>
              <TableCell className="ex">{r.masked ?? <span className="muted">{UNAVAILABLE[r.unavailable_reason ?? ""] ?? "—"}</span>}</TableCell>
              <TableCell className="ex">
                {r.output === "removed" ? <span className="muted">Left out of the copy (form field)</span>
                  : r.decision === "keep" ? <span className="muted">Kept as is</span>
                  : (r.after ?? <span className="muted">—</span>)}
                {r.output === "boxes" && r.decision === "redact" && r.after && (
                  <span className="muted" style={{ display: "block", fontSize: 12 }}>A black box: PDF pages become images</span>
                )}
                {r.partly_redacted && (
                  <span className="partly">Partly redacted: overlaps a redacted finding</span>
                )}
              </TableCell>
              <TableCell style={{ paddingRight: 20, minWidth: 220, whiteSpace: "normal" }}>
                {r.provenance === "occurrence" ? (
                  <>
                    <span>{r.decision === "keep" ? `Kept: ${r.reason}` : "Redact (this finding)"}</span>
                    {!readOnly && (
                      <Button variant="ghost" className="h44" aria-label={`Undo the decision for this ${r.type_name}`}
                              onClick={() => onSet(r, { decision: null })}>Undo</Button>
                    )}
                  </>
                ) : keeping === r.occurrence_id ? (
                  <ReasonForm label={`Reason for keeping this ${r.type_name}`} value={reason} onChange={setReason}
                              onCancel={() => setKeeping(null)}
                              onSave={() => { onSet(r, { decision: "keep", reason }); setKeeping(null); }} />
                ) : (
                  <>
                    <span className="muted" style={{ marginRight: 8 }}>
                      {r.provenance === NEEDS_REVIEW ? "Kept (needs review)"
                        : r.decision === "keep" ? "Kept (type rule)" : r.provenance === "default" ? "Redact (default)" : "Redact (type rule)"}
                    </span>
                    {/* gap T33: a finding the model was unsure of is kept until someone chooses Redact */}
                    {r.provenance === NEEDS_REVIEW && !readOnly && (
                      <Button variant="outline" className="h44" aria-label={`Redact this ${r.type_name} in ${r.file_name}`}
                              onClick={() => onSet(r, { decision: "redact" })}>Redact</Button>
                    )}
                    {r.decision === "redact" && !readOnly && (
                      <Button variant="outline" className="h44" aria-label={`Keep this ${r.type_name} in ${r.file_name}`}
                              onClick={() => { setKeeping(r.occurrence_id); setReason(""); }}>Keep…</Button>
                    )}
                  </>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <p className="table-note">{data.total} findings in all · {data.page_size} per page.</p>
    </section>
  );
}

function Removals({ data }: { data: Preview }) {
  const withRemovals = data.removals.filter((r) => r.items.length > 0);
  return (
    <section aria-labelledby="rm-title" className="card section-pad">
      <div className="section-head">
        <h2 id="rm-title" className="section-title">Will Also Be Removed</h2>
        <p className="muted section-lede">Parts the scan can't read are left out of the redacted copies,
          so nothing unchecked is passed on.</p>
      </div>
      {withRemovals.length === 0 ? (
        <p style={{ margin: 0 }}>Nothing else is removed: these files have no parts outside what was scanned.</p>
      ) : (
        <ul style={{ margin: 0, paddingLeft: 20 }}>
          {withRemovals.map((r) => <li key={r.file_id}><strong>{r.name}:</strong> {r.items.join(", ")}</li>)}
          {data.removals.length > withRemovals.length && (
            <li className="muted">Other files: nothing else is removed.</li>
          )}
        </ul>
      )}
    </section>
  );
}
