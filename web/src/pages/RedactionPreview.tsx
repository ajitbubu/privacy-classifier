/**
 * Redaction Preview (RedactionPreview.dc.html) with ui design 1A, 3B, 3C, 3D and
 * ui eng D4, D13, D17, D22, D24, D27:
 *  - findings 25 per page, each masked before and exactly as it will be written
 *    after; values are masked on the server and never stored;
 *  - Decisions table per data type (Redact / Keep with a reason / another style)
 *    and Keep with a reason on any single finding; "Partly redacted" when a kept
 *    finding overlaps a redacted one;
 *  - per-file "Will also be removed" panel; Approve and Redact sends the hashes
 *    of what is on screen, and a stale snapshot opens "Something changed";
 *  - web W15: Samples by page or message: the first findings of every place by default, or
 *    one place's; the places shown are counted for this visit only, never stored. "Style to
 *    apply" is what the approval sends; "Compare with" shows a second style beside it and
 *    never changes the approval.
 */
import { ArrowLeft, ChevronLeft, ChevronRight, ShieldCheck } from "lucide-react";
import { useEffect, useState } from "react";
import { RoleBanner, useCan } from "../session/SessionGate";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { Preview, PreviewFilePlaces, PreviewRow, Scan, Style } from "../api/types";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useAnnounce } from "../components/Announcer";
import { PageHeader } from "../components/PageHeader";
import { Steps } from "../components/Steps";
import { type Focus, RedactionSideBySide } from "./RedactionSideBySide";
import { errorCopy } from "../copy/errors";
import { reasonCopy } from "../copy/reasons";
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
  // web W15: null shows the first SAMPLES_PER_PLACE findings of every place; else one file or place
  const [sample, setSample] = useState<{ file: string; place?: string } | null>(null);
  const [compare, setCompare] = useState<Style | null>(null);
  // web W15 (K6): "Show in context" moves the side by side; reviewers and admins only
  const [focus, setFocus] = useState<Focus | null>(null);
  const preview = usePoll(() => api.preview(scan.id, page, style,
                                            { ...(sample ?? { first: SAMPLES_PER_PLACE }), ...(compare ? { compare } : {}) }),
                          null, [scan.id, page, style, sample?.file, sample?.place, compare]);
  const seen = useSeenPlaces(preview.data);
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
      <PageHeader
        crumbs={<nav aria-label="Breadcrumb" className="breadcrumb">
          <Link to="/scans">Scans</Link><span aria-hidden="true"> · </span>
          <Link to={`/scans/${scan.id}/results`}>{scan.name}</Link><span aria-hidden="true"> · </span>Redaction Job
        </nav>}
        title="Redaction Preview"
        meta="Check how your files will look before anything is changed. Values are masked here; nothing is written until you approve."
        actions={<Button variant="outline" size="xl" as={Link} to={`/scans/${scan.id}/results`}>
          <ArrowLeft aria-hidden="true" />Back to Results
        </Button>} />

      <Steps current={2} scanId={scan.id} flow="redaction" />
      <RoleBanner need="reviewer" what="Changing a decision or approving a redaction" />
      {problem && <p role="alert" className="inline-error">{problem}</p>}
      {/* Review of PR #57: a later request can fail too (a style, place or file it can't show) */}
      {preview.error && <p role="alert" className="inline-error">{errorCopy(preview.error.code).title}
        {data && " The findings below are from before that change."}</p>}

      {/* web W72: the canvas's Preview Toolbar, a card */}
      <div className="card style-bar">
        <span id="style-label" className="field-label">Style to apply</span>
        <TabsList variant="pill" className="pv-styles" aria-labelledby="style-label">
          {styles.map((s) => (
            <TabsTrigger key={s} active={style === s}
                         onSelect={() => { setStyle(s); setChecked(false); if (compare === s) setCompare(null); }}>{STYLE_NAMES[s]}</TabsTrigger>
          ))}
        </TabsList>
        {/* web W15: a second style to look at; the approval and the tick box stay as they are */}
        <Select className="h44" size="lg" aria-label="Compare with" value={compare ?? "none"}
                options={[{ value: "none", label: "Compare with: nothing" },
                          ...styles.filter((s) => s !== style).map((s) => ({ value: s, label: `Compare with ${STYLE_NAMES[s]}` }))]}
                onValueChange={(v: string) => setCompare(v === "none" ? null : v as Style)} />
      </div>

      {data && <SamplePager data={data} sample={sample} onPick={(next) => { setSample(next); setPage(1); }} />}
      {/* web W89: the canvas's note above the after side: the types with their own style */}
      {data && data.types.some((t) => t.rule?.decision === "redact" && t.rule.style && t.rule.style !== style) && (
        <p className="muted" role="note" style={{ margin: 0 }}>
          {data.types.filter((t) => t.rule?.decision === "redact" && t.rule.style && t.rule.style !== style)
            .map((t) => t.type_name).join(", ")} keep their own style because of your per-type overrides.</p>
      )}

      {!data ? <p className="muted" aria-busy="true">Loading findings…</p> : (
        <>
          <RedactionSideBySide scan={scan} style={style} version={version} readOnly={readOnly}
                               canSeeOriginal={!readOnly} focus={focus}
                               onSet={(occurrence, body) => void act(() => api.setFindingDecision(scan.id, occurrence, body))} />
          <Samples data={data} sample={sample} seen={seen}
                   onPick={(next) => { setSample(next); setPage(1); }} />
          <DecisionsTable data={data} styles={styles} readOnly={readOnly} onSet={(entity, body) => act(() => api.setTypeDecision(scan.id, entity, body))}
                          onClear={(entity) => act(() => api.clearTypeDecision(scan.id, entity))} />
          <FindingsTable data={data} page={page} onPage={setPage} readOnly={readOnly} sampled={sample === null}
                         onContext={readOnly ? undefined : (r) => setFocus((before) => ({
                           fileId: r.file_id, occurrenceId: r.occurrence_id, seq: (before?.seq ?? 0) + 1,
                           page: Number(/^page\/(\d+)$/.exec(r.place_key)?.[1]) || null }))}
                         onSet={(row, body) => act(() => api.setFindingDecision(scan.id, row.occurrence_id, body))} />
          <Removals data={data} />
          {/* web W72 (the canvas's Approval): one row: the tick and what it approves, then the actions */}
          <section aria-labelledby="approve-title" className="card section-pad pv-approve">
            <h2 id="approve-title" className="sr-only">Approve Redaction</h2>
            <div className="pv-approve-row">
              <label className="approve-check">
                <Checkbox checked={checked} onCheckedChange={setChecked} aria-describedby="approve-text" />
                <span className="pv-approve-text">
                  <strong className="pv-approve-label">I've checked these samples and approve the redaction</strong>
                  <ApprovalText data={data} style={style} seen={seen} />
                </span>
              </label>
              <span className="header-actions">
                <Button variant="outline" size="xl" as={Link} to={`/scans/${scan.id}/redaction`}>Change Style</Button>
                <Button variant="default" size="xl" disabled={readOnly || !checked || saving} onClick={() => void approve(data)}>
                  <ShieldCheck aria-hidden="true" />{saving ? "Saving approval…" : "Approve and Run"}
                </Button>
              </span>
            </div>
            <NotPreviewed data={data} />
            {data.totals.keep_needs_review > 0 && (
              <p role="note" style={{ margin: 0 }}>
                <strong>{data.totals.keep_needs_review} of the kept findings need review.</strong>{" "}
                The detector was not sure they are personal data, so they stay in the copies unless you choose Redact for them above.
              </p>
            )}
            {!checked && <span className="muted">Tick the box to turn on Approve and Run.</span>}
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

// web W15: how many findings of each place the default view shows
const SAMPLES_PER_PLACE = 3;
// A file with more places than this lists them on request
const PLACES_SHOWN = 50;
const placeId = (fileId: string, key: string) => `${fileId}|${key}`;

const shownRows = (data: Preview | null) => (data?.rows ?? []).filter((r) => r.masked !== null);

/** web W15: the places whose findings this visit has shown (never stored), and how many
 *  places there are. */
function useSeenPlaces(data: Preview | null) {
  const [shown, setShown] = useState<Set<string>>(() => new Set());
  useEffect(() => {
    if (!data) return;
    setShown((before) => {
      const ids = shownRows(data).map((r) => placeId(r.file_id, r.place_key)).filter((id) => !before.has(id));
      return ids.length ? new Set([...before, ...ids]) : before;
    });
  }, [data]);
  // The rows on screen count at once, before the effect above has kept them. Only rows whose
  // value was shown count: a place whose values can't be read has not been looked at.
  const onScreen = new Set(shownRows(data).map((r) => placeId(r.file_id, r.place_key)));
  const has = (id: string) => shown.has(id) || onScreen.has(id);
  // A file Preview can't read has no place that can be looked at, so none of its places count.
  const all = (data?.places ?? []).filter((f) => !f.unavailable_reason)
    .flatMap((f) => f.places.map((p) => placeId(f.file_id, p.key)));
  return { has, count: all.filter(has).length, total: all.length };
}

/** web W89: the canvas's "Sample n of N" pager over every place the preview can show, file by file;
 *  before a pick, the first findings of every place. */
function SamplePager({ data, sample, onPick }: {
  data: Preview; sample: { file: string; place?: string } | null;
  onPick: (next: { file: string; place?: string } | null) => void;
}) {
  const all = data.places.filter((f) => !f.unavailable_reason)
    .flatMap((f) => f.places.map((p) => ({ file: f.file_id, place: p.key, name: f.name, label: p.label })));
  const at = sample?.place ? all.findIndex((p) => p.file === sample.file && p.place === sample.place) : -1;
  if (all.length === 0) return null;
  const go = (i: number) => onPick({ file: all[i].file, place: all[i].place });
  return (
    <div className="card pv-pager" role="group" aria-label="Samples">
      <Button variant="outline" aria-label="Previous sample" disabled={at <= 0}
              onClick={() => go(at - 1)}><ChevronLeft aria-hidden="true" /></Button>
      <span aria-live="polite" className="pv-pager-text">
        {at < 0 ? <><strong>First findings of every place</strong><span className="muted"> · {all.length} {all.length === 1 ? "sample" : "samples"}</span></>
          : <><strong>Sample {at + 1} of {all.length}</strong><span className="muted"> · {all[at].name}, {all[at].label}</span></>}
      </span>
      <Button variant="outline" aria-label="Next sample" disabled={at >= all.length - 1}
              onClick={() => go(at + 1)}><ChevronRight aria-hidden="true" /></Button>
      {at >= 0 && <Button variant="ghost" onClick={() => onPick(null)}>Show First of Every Place</Button>}
    </div>
  );
}

function Samples({ data, sample, seen, onPick }: {
  data: Preview; sample: { file: string; place?: string } | null; seen: ReturnType<typeof useSeenPlaces>;
  onPick: (next: { file: string; place?: string } | null) => void;
}) {
  return (
    <section aria-labelledby="samples-title" className="card section-pad samples">
      <div className="section-head">
        <h2 id="samples-title" className="section-title">Samples</h2>
        <p className="muted section-lede">Check each file page by page or message by message. By default the
          findings below are the first {SAMPLES_PER_PLACE} of every page, message part or block of rows.</p>
      </div>
      <p className="samples-seen" role="status">You have looked at <strong>{seen.count} of {seen.total}</strong> pages
        and messages.</p>
      <div>
        <button type="button" className="sample-pick" aria-pressed={sample === null} onClick={() => onPick(null)}>
          First from each place</button>
      </div>
      {data.places.map((f) => <FilePlaces key={f.file_id} file={f} sample={sample} seen={seen} onPick={onPick} />)}
    </section>
  );
}

function FilePlaces({ file, sample, seen, onPick }: {
  file: PreviewFilePlaces; sample: { file: string; place?: string } | null; seen: ReturnType<typeof useSeenPlaces>;
  onPick: (next: { file: string; place?: string }) => void;
}) {
  const [all, setAll] = useState(false);
  const places = all ? file.places : file.places.slice(0, PLACES_SHOWN);
  const count = (n: number) => `${n} finding${n === 1 ? "" : "s"}`;
  return (
    <div className="sample-file">
      <h3 className="sample-file-name">
        <button type="button" className="sample-pick" aria-pressed={sample?.file === file.file_id && !sample.place}
                onClick={() => onPick({ file: file.file_id })}>{file.name}</button>
        {file.unavailable_reason && <span className="muted"> · {UNAVAILABLE[file.unavailable_reason] ?? "Preview isn't available"}</span>}
      </h3>
      <ul className="sample-places">
        {places.map((p) => {
          const looked = seen.has(placeId(file.file_id, p.key));
          return (
            <li key={p.key}>
              <button type="button" className="sample-pick" aria-pressed={sample?.file === file.file_id && sample.place === p.key}
                      aria-label={`${file.name}, ${p.label}: ${count(p.count)}${looked ? ", looked at" : ""}`}
                      onClick={() => onPick({ file: file.file_id, place: p.key })}>
                {p.label} <span className="muted">· {count(p.count)}</span>{looked && <span className="sample-seen" aria-hidden="true"> ✓</span>}
              </button>
            </li>
          );
        })}
      </ul>
      {file.places.length > PLACES_SHOWN && (
        <Button variant="ghost" className="h44" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${file.places.length} places`}</Button>
      )}
    </div>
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

function FindingsTable({ data, page, onPage, readOnly, sampled, onContext, onSet }: {
  data: Preview; page: number; onPage: (p: number) => void; readOnly: boolean; sampled: boolean;
  /** web W15 (K6): reviewers and admins only; a viewer keeps the table with shapes. */
  onContext?: (row: PreviewRow) => void;
  onSet: (row: PreviewRow, body: { decision: "redact" | "keep" | null; reason?: string | null }) => void;
}) {
  const [keeping, setKeeping] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const pages = Math.max(1, Math.ceil(data.rows_total / data.page_size));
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
          <TableHead style={{ paddingLeft: 20 }}>File</TableHead><TableHead>Where</TableHead><TableHead>Data Type</TableHead>
          <TableHead>Before</TableHead><TableHead>After</TableHead>
          {data.compare && <TableHead>With {STYLE_NAMES[data.compare]}</TableHead>}
          <TableHead style={{ paddingRight: 20 }}>Decision</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          {data.rows.map((r) => (
            <TableRow key={r.occurrence_id}>
              <TableCell style={{ paddingLeft: 20 }}>{r.file_name}</TableCell>
              <TableCell>
                {r.where}
                {onContext && (
                  <Button variant="ghost" className="h44" style={{ display: "block", paddingLeft: 0 }}
                          aria-label={`Show this ${r.type_name} in context, ${r.file_name}, ${r.where}`}
                          onClick={() => onContext(r)}>Show in context</Button>
                )}
              </TableCell>
              <TableCell>{r.type_name}</TableCell>
              <TableCell className="ex">{r.masked ?? <span className="muted">{UNAVAILABLE[r.unavailable_reason ?? ""] ?? "—"}</span>}</TableCell>
              <TableCell className="ex">
                <Written row={r} after={r.after} />
                {r.partly_redacted && (
                  <span className="partly">Partly redacted: overlaps a redacted finding</span>
                )}
              </TableCell>
              {data.compare && <TableCell className="ex"><Written row={r} after={r.after_compare ?? null} /></TableCell>}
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
      <p className="table-note">
        {sampled ? `${data.rows_total} samples` : `${data.rows_total} findings here`} · {data.total} findings in all · {data.page_size} per page.</p>
    </section>
  );
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** web W15: the approval names what is approved, from the preview answer. */
function ApprovalText({ data, style, seen }: { data: Preview; style: Style; seen: ReturnType<typeof useSeenPlaces> }) {
  // Review of PR #57: findings in a file that gets no redacted copy are not counted as redacted.
  const copied = data.places.filter((f) => !f.not_redacted_reason);
  const redact = (files: PreviewFilePlaces[]) => files.flatMap((f) => f.places).reduce((n, p) => n + p.redact, 0);
  const files = copied.filter((f) => f.places.some((p) => p.redact > 0)).length;
  const stuck = redact(data.places) - redact(copied);
  // A type rule sets a type otherwise when it keeps it or redacts it in another style.
  const otherwise = data.types.filter((t) => t.rule && (t.rule.decision === "keep"
    || (t.rule.style !== null && t.rule.style !== style))).length;
  const review = data.totals.keep_needs_review;
  return (
    <span id="approve-text">
      Redact <strong>{plural(redact(copied), "finding")}</strong> in <strong>{plural(files, "file")}</strong> with{" "}
      {STYLE_NAMES[style]}{otherwise > 0 && ` (${plural(otherwise, "data type")} set otherwise)`}, keep{" "}
      <strong>{plural(data.totals.keep, "finding")}</strong>{review > 0 && ` (${review} of them still need review)`},
      and remove the parts listed.{stuck > 0 && <> <strong>{plural(stuck, "finding")} marked Redact
      {stuck === 1 ? " is" : " are"} in files that get no redacted copy</strong> (listed below).</>} You have
      looked at {seen.count} of {plural(seen.total, "page and message", "pages and messages")}. Your
      original files stay untouched.
    </span>
  );
}

/** web W15: files that get no redacted copy, and files that can't be previewed but are still
 *  redacted (review of PR #57: never "redacted all the same" for a file the run refuses). */
function NotPreviewed({ data }: { data: Preview }) {
  const refused = data.places.filter((f) => f.not_redacted_reason);
  const unseen = data.places.filter((f) => f.unavailable_reason && !f.not_redacted_reason);
  const checked = data.places.filter((f) => f.checked_on_redaction);
  const list = (files: PreviewFilePlaces[], why: (f: PreviewFilePlaces) => string) => (
    <ul style={{ margin: "4px 0 0", paddingLeft: 20 }}>
      {files.map((f) => <li key={f.file_id}><strong>{f.name}:</strong> {why(f)}</li>)}
    </ul>
  );
  return (
    <>
      {refused.length > 0 && (
        <div role="note" aria-label="Files that won't be redacted">
          <p style={{ margin: 0 }}><strong>These files won't be redacted:</strong> approving gives them no redacted copy,
            so their findings stay in the original.</p>
          {list(refused, (f) => f.not_redacted_reason === "files_deleted" ? UNAVAILABLE.files_deleted
            : reasonCopy(f.not_redacted_reason!).text)}
        </div>
      )}
      {checked.length > 0 && (
        <div>
          <p style={{ margin: 0 }}>Part of these files wasn't scanned. Each is redacted only if its copy leaves
            out every unscanned part; if not, it is not redacted and the results say why:</p>
          {list(checked, () => reasonCopy("file_not_fully_scanned").text)}
        </div>
      )}
      {unseen.length > 0 && (
        <div>
          <p style={{ margin: 0 }}>These files can't be previewed; their findings are redacted all the same:</p>
          {list(unseen, (f) => UNAVAILABLE[f.unavailable_reason!] ?? "Preview isn't available")}
        </div>
      )}
    </>
  );
}

/** What the copy holds for a finding: the style's output, a black box, left out, or as is. */
function Written({ row, after }: { row: PreviewRow; after: string | null }) {
  return (
    <>
      {row.output === "removed" ? <span className="muted">Left out of the copy (form field)</span>
        : row.decision === "keep" ? <span className="muted">Kept as is</span>
        : (after ?? <span className="muted">—</span>)}
      {row.output === "boxes" && row.decision === "redact" && after && (
        <span className="muted" style={{ display: "block", fontSize: 12 }}>A black box: PDF pages become images</span>
      )}
    </>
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
