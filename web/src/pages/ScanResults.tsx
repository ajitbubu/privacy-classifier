/**
 * Scan Results (ScanResults.dc.html) with ui design 1A, 1C, 2A, 2D, 3D and
 * ui eng D24-D26:
 *  - coverage row above the findings, "Completed with exceptions" when any
 *    file wasn't fully scanned; each file has a Coverage and an Outcome badge;
 *  - detected = redacted + not redacted + awaiting, for totals, categories,
 *    types and files; before approval everything awaits and Redacted is 0;
 *  - zero findings is a neutral state, never the success colour;
 *  - retention deadline, "Delete Scan Files Now" with confirmation; counts
 *    stay after deletion;
 *  - the redaction run's progress, then "From approval at <time> by <person>".
 * Values never appear here, masked or not.
 *
 * web W12 (PRD R2, R4, R10): tabs (Summary, What Was Redacted, Not Redacted; the tab is in the
 * address so a count can link to it); every count also in unique values; "% masked" for the
 * totals, each type and each file; each file's type; partial counts labelled.
 *
 * web W13 (PRD R5, R9): What Was Redacted is the Redacted Log (RedactedLog.tsx), one row per
 * value, for a reviewer; others see the counts by file and type. A Redacted or Not Redacted
 * count opens its tab filtered to exactly those findings (?entity=, ?file=).
 *
 * web W14 (PRD R6, R7): a Keep says whether a reviewer dismissed that finding or its data type
 * is report only; a copy refused after its re-scan lists what remained, by data type and place.
 */
import { Download, FileCheck, Info, ShieldCheck, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { RoleBanner, useCan, useMayControl } from "../session/SessionGate";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { Catalog, Counts, OutcomeCounts, Results, Scan } from "../api/types";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useAnnounce } from "../components/Announcer";
import { errorCopy } from "../copy/errors";
import { reasonCopy } from "../copy/reasons";
import { Button, Table, TableBody, TableCell, TableHead, TableHeader, TableRow, TabsList, TabsTrigger } from "../ds";
import { formatDate, formatDateTime, formatDuration } from "../format";
import { usePoll } from "../hooks/usePoll";
import { CATEGORY_SHORT } from "../setup";
import { COVERAGE, OUTCOME, ScanStateBadge, StatusBadge } from "../status/badges";
import { STYLE_NAMES } from "../styleSamples";
import { PageHeader } from "../components/PageHeader";
import { ReceiptPanel } from "../components/ReceiptPanel";
import { RedactedLog } from "./RedactedLog";

const IDLE = new Set(["draft", "paused", "stopped", "completed", "failed"]);

const RECEIPT_OUTCOMES = new Set(["verified", "not_redacted", "failed"]);

export function ScanResults() {
  const { id = "" } = useParams();
  const announce = useAnnounce();
  const [interval, setIntervalMs] = useState<number | null>(3000);
  const scan = usePoll(() => api.getScan(id), interval, [id]);
  const results = usePoll(() => api.results(id), interval, [id]);
  const catalog = usePoll(api.catalog, null);
  const lastRunState = useRef<string | null>(null);

  const runState = results.data?.run?.state ?? null;
  useEffect(() => {
    const active = scan.data && !IDLE.has(scan.data.state);
    const redacting = runState === "queued" || runState === "running";
    setIntervalMs(active || redacting ? 3000 : null);
    if (lastRunState.current && lastRunState.current !== runState && runState === "completed" && results.data) {
      const { redacted, detected } = results.data.totals;
      announce(`Redaction finished: ${redacted} of ${detected} findings redacted`);
    }
    lastRunState.current = runState;
  }, [scan.data, runState, results.data, announce]);

  const error = scan.error ?? results.error;
  if (error && !(scan.data && results.data)) {
    return <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>;
  }
  if (!scan.data || !results.data) return <p className="muted" aria-busy="true">Loading results…</p>;
  return <ResultsView scan={scan.data} results={results.data} catalog={catalog.data}
                      onChanged={() => { void scan.refresh(); void results.refresh(); }} />;
}

function share(part: number, whole: number): string {
  return whole ? `${(part / whole) * 100}%` : "0%";
}

/** web W12: the share of what was detected that is now masked, in whole percent. */
export function masked(counts: Counts): string {
  return counts.detected ? `${Math.floor((counts.redacted / counts.detected) * 100)}%` : "—";
}

/** web W12 (PRD R2): "N unique" when known (counts saved before W12 have none). */
function uniqueOf(counts: Counts, key: keyof Counts = "detected"): string | null {
  const value = counts.unique?.[key as keyof NonNullable<Counts["unique"]>];
  return value === undefined ? null : `${value} unique`;
}

const TABS = [
  { id: "summary", label: "Summary" },
  { id: "redacted", label: "What Was Redacted" },
  { id: "not-redacted", label: "Not Redacted" },
] as const;
type Tab = (typeof TABS)[number]["id"];

/** web W13 (PRD R9): a count that opens its tab filtered to exactly those findings. */
function CountLink({ count, tab, entity, file, what }: {
  count: number; tab: "redacted" | "not-redacted"; entity?: string; file?: string; what: string;
}) {
  if (count === 0) return <>{count}</>;
  const search = new URLSearchParams({ tab });
  if (entity) search.set("entity", entity);
  if (file) search.set("file", file);
  return <Link to={{ search: `?${search}` }} aria-label={`${count} ${what}: show them`}>{count}</Link>;
}

function OutcomeBar({ counts, label }: { counts: Counts; label: string }) {
  const { detected, redacted, not_redacted, awaiting } = counts;
  return (
    <span role="img" className="obar"
          aria-label={`${label}: ${detected} detected, ${redacted} redacted, ${not_redacted} not redacted, ${awaiting} awaiting review`}>
      <span className="obar-red" style={{ width: share(redacted, detected) }} />
      <span className="obar-not" style={{ width: share(not_redacted, detected) }} />
      <span className="obar-await" style={{ width: share(awaiting, detected) }} />
    </span>
  );
}

// PRD R1, R3, R4, R5, R6, R10, X10
export function ResultsView({ scan, results, catalog, onChanged }: {
  scan: Scan; results: Results; catalog: Catalog | null; onChanged: () => void;
}) {
  const announce = useAnnounce();
  const can = useCan();
  // web W17 (PRD S8; web K18): scanning again is the owner's or an admin's, as Pause and Stop are
  const mine = useMayControl()(scan.created_by);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [receiptFor, setReceiptFor] = useState<{ id: string; name: string } | null>(null);  // web W55
  const [problem, setProblem] = useState<string | null>(null);
  const { totals, coverage, run } = results;
  const files = results.files;
  const notScanned = coverage.not_scanned + coverage.failed + coverage.partial;
  const exceptions = scan.state === "completed" && notScanned > 0;
  const redacting = run?.state === "queued" || run?.state === "running";
  const filesPresent = results.files_state === "present";
  const canReview = filesPresent && totals.awaiting > 0 && !redacting && IDLE.has(scan.state) && scan.state !== "draft";
  // web W32 (K19): a redaction job can start (again, with another style) whenever there are findings.
  const canRedact = filesPresent && totals.detected > 0 && !redacting && IDLE.has(scan.state) && scan.state !== "draft";
  const anyDownload = files.some((f) => f.downloadable);
  const level = scan.config.mode === "strict" ? "Strict" : "Balanced";
  const typeName = (entity: string) => catalog?.data_types.find((t) => t.id === entity)?.name ?? entity;
  const categoryOf = (entity: string) => catalog?.data_types.find((t) => t.id === entity)?.category ?? "pi";
  const scannedCount = coverage.scanned + coverage.partial;
  const log = results.redaction_log ?? [];
  // web W12: the tab is in the address (?tab=), so a count elsewhere can open it
  const [params, setParams] = useSearchParams();
  const tab: Tab = (TABS.find((t) => t.id === params.get("tab"))?.id ?? "summary");
  const choose = (id: Tab) => setParams((now) => {
    const next = new URLSearchParams(now);
    if (id === "summary") next.delete("tab"); else next.set("tab", id);
    for (const name of ["entity", "file", "style"]) next.delete(name);  // a tab opens unfiltered
    return next;
  }, { replace: true });
  // web W13 (PRD R9): the filter a count opened its tab with
  const onlyEntity = params.get("entity");
  const onlyFile = params.get("file");
  const notRedacted = log.filter((e) => e.result === "not_redacted"
    && (!onlyEntity || e.entity === onlyEntity) && (!onlyFile || e.file_id === onlyFile));
  // web W14 (PRD R7): what the re-scan of each refused copy still found
  const residuals = files.flatMap((f) => (f.residuals ?? []).map((r, index) => ({ ...r, file: f, index })))
    .filter((r) => (!onlyEntity || r.entity === onlyEntity) && (!onlyFile || r.file.file_id === onlyFile));
  const partial = results.partial;

  async function remove() {
    setConfirmDelete(false);
    setProblem(null);
    try {
      await api.deleteFiles(scan.id);
      announce("Scan files deleted");
      onChanged();
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setProblem(`${copy.title} ${copy.fix}`);
    }
  }
  async function rescanBalanced() {
    try {
      await api.rescan(scan.id, "balanced");
      onChanged();
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setProblem(`${copy.title} ${copy.fix}`);
    }
  }

  const categories = catalog ? catalog.categories.map((c) => {
    const rows = results.by_type.filter((t) => categoryOf(t.entity) === c.id);
    const sum = (k: keyof OutcomeCounts) => rows.reduce((n, r) => n + r[k], 0);
    return { id: c.id, name: c.name, short: CATEGORY_SHORT[c.id] ?? c.name, types: rows.length,
             counts: { detected: sum("detected"), redacted: sum("redacted"),
                       not_redacted: sum("not_redacted"), awaiting: sum("awaiting") } };
  }).filter((c) => c.counts.detected > 0) : [];

  return (
    <>
      <PageHeader title="Scan Results" badge={<ScanStateBadge state={exceptions ? "completed_with_exceptions" : scan.state} />}
        crumbs={<nav aria-label="Breadcrumb" className="breadcrumb">
          <Link to="/scans">Discovery Scans</Link><span aria-hidden="true"> / </span>{scan.name}
        </nav>}
        actions={<div className="header-actions">
          {anyDownload && (
            <Button variant="default" size="xl" as="a" href={api.archiveUrl(scan.id)} download>
              <Download aria-hidden="true" />Download Redacted Files
            </Button>
          )}
          {canRedact && (
            <Button variant={anyDownload ? "outline" : "default"} size="xl" as={Link} to={`/scans/${scan.id}/redaction`}>
              Start Redaction Job
            </Button>
          )}
          {/* web W33 (K20): the file's text with its detections, side by side */}
          {filesPresent && totals.detected > 0 && (
            <Button variant="outline" size="xl" as={Link} to={`/scans/${scan.id}/detections`}>Review Detections</Button>
          )}
          {scan.state !== "draft" && (
            <Button variant="outline" size="xl" as="a" href={api.reportUrl(scan.id)} download>
              <Download aria-hidden="true" />Download Report
            </Button>
          )}
          {/* web W17 (PRD R8): the same numbers as a PDF to read or print */}
          {scan.state !== "draft" && (
            <Button variant="outline" size="xl" as="a" href={api.reportPdfUrl(scan.id)} download>
              <Download aria-hidden="true" />PDF Report
            </Button>
          )}
        </div>} />

      {problem && <p role="alert" className="inline-error">{problem}</p>}

      <div className="card retention" role="group" aria-label="File retention">
        <span>
          {filesPresent
            ? <>Files are kept until <strong>{formatDate(results.expires_ms)}</strong>, then deleted.</>
            : <>Expired: files were deleted on <strong>{formatDate(results.files_deleted_ms ?? results.expires_ms)}</strong>.
                Counts stay; previews and downloads are no longer available.</>}
        </span>
        {filesPresent && (
          <span style={{ display: "inline-flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            {!can("admin")
              ? <span className="muted" id="delete-hint">Deleting a scan's files needs an administrator.</span>
              : (!IDLE.has(scan.state) || redacting) && <span className="muted" id="delete-hint">Pause or stop the scan first.</span>}
            <Button variant="destructive" className="h44" disabled={!can("admin") || !IDLE.has(scan.state) || redacting}
                    aria-describedby={!can("admin") || !IDLE.has(scan.state) || redacting ? "delete-hint" : undefined}
                    onClick={() => setConfirmDelete(true)}>
              <Trash2 aria-hidden="true" />Delete Scan Files Now
            </Button>
          </span>
        )}
      </div>

      {run && redacting && (
        <div className="banner banner-info" role="status">
          <ShieldCheck aria-hidden="true" />
          <span style={{ flex: 1 }}><strong>Redacting… {run.files_done} of {run.files_total} files</strong>
            <span style={{ display: "block" }}>Downloads unlock when the run finishes.</span></span>
        </div>
      )}
      {run && run.state === "completed" && (
        <p className="muted" style={{ margin: 0 }}>
          From approval at {formatDateTime(run.approved_ms)} by {run.approved_by}{run.approved_by.endsWith(".") ? "" : "."}
        </p>
      )}

      {partial && (
        <div className="banner banner-warn" role="status">
          <Info aria-hidden="true" />
          <span style={{ flex: 1 }}><strong>Partial results</strong>
            <span style={{ display: "block" }}>
              {partial.reason === "stopped"
                ? `The scan was stopped before ${partial.files_not_scanned} ${partial.files_not_scanned === 1 ? "file was" : "files were"} scanned. These counts cover the files it read.`
                : partial.reason === "paused"
                  ? "The scan is paused. These counts cover the files read so far."
                  : "The scan is still running. These counts grow as files are read."}</span></span>
        </div>
      )}

      <section aria-label="Scan summary" className="card section-pad">
        <dl className="summary">
          <div><dt>Duration</dt><dd>{scan.started_ms && scan.finished_ms
            ? `${formatDuration(scan.finished_ms - scan.started_ms)} · ${formatDateTime(scan.started_ms)}` : "—"}</dd></div>
          <div><dt>Files</dt><dd>{scan.files_total} · {scannedCount} scanned
            {coverage.failed > 0 && `, ${coverage.failed} couldn't be read`}</dd></div>
          <div><dt>Configuration</dt><dd>{catalog?.packs.find((p) => p.id === scan.config.pack)?.label ?? scan.config.pack}
            {" "}· {level}
            {/* web W30 (PRD C10): the same files with other settings */}
            {filesPresent && IDLE.has(scan.state) && scan.state !== "draft" && scan.state !== "paused"
              && can("reviewer") && mine && (
              <>{" "}· <Link to={`/scans/${scan.id}/configure?again=1`}>Change and Scan Again</Link></>
            )}</dd></div>
          <div><dt>Started by</dt><dd>{scan.created_by}</dd></div>
        </dl>
      </section>

      <section aria-labelledby="cov-title" className="card section-pad">
        <h2 id="cov-title" className="section-title">File Coverage</h2>
        <ul className="coverage">
          {(["scanned", "partial", "not_scanned", "failed"] as const).map((k) => (
            <li key={k} className={coverage[k] === 0 ? "cov-zero" : undefined}>
              {/* A zero count is a fact, not an alert: no warning colours. */}
              {coverage[k] === 0 ? <span className="cov-label">{COVERAGE[k].label}</span> : <StatusBadge spec={COVERAGE[k]} />}
              <span className="num cov-count">{coverage[k]}</span></li>
          ))}
        </ul>
      </section>

      <TabsList variant="line" aria-label="Results">
        {TABS.map((t) => (
          <TabsTrigger key={t.id} id={`tab-${t.id}`} aria-controls={`panel-${t.id}`} active={tab === t.id}
                       onSelect={() => choose(t.id)}>
            {t.label}{t.id === "redacted" && totals.redacted > 0 ? ` (${totals.redacted})` : ""}
            {t.id === "not-redacted" && totals.not_redacted > 0 ? ` (${totals.not_redacted})` : ""}
          </TabsTrigger>
        ))}
      </TabsList>

      {tab === "summary" && <div role="tabpanel" id="panel-summary" aria-labelledby="tab-summary" className="tab-panel">
      {totals.detected === 0 ? (
        <section aria-labelledby="zero-title" className="card section-pad zero">
          <Info aria-hidden="true" className="zero-icon" />
          <h2 id="zero-title" className="section-title">No findings at {level} in {scannedCount} scanned
            {scannedCount === 1 ? " file" : " files"}</h2>
          <p style={{ margin: 0 }}>This doesn't mean the files are free of personal data. Detection can miss values
            {notScanned > 0 ? `, and ${notScanned} ${notScanned === 1 ? "file wasn't" : "files weren't"} fully scanned.` : "."}</p>
          {notScanned > 0 && (
            <ul className="unscanned">
              {files.filter((f) => f.coverage !== "scanned").map((f) => (
                <li key={f.file_id}>{f.name}: {reasonCopy(f.coverage_reasons[0]?.code ?? f.error_code ?? "scan_stopped").text}</li>
              ))}
            </ul>
          )}
          {scan.config.mode === "strict" && filesPresent && (
            <div>
              <RoleBanner need="reviewer" what="Scanning again" />
              <Button variant="outline" size="xl" disabled={!can("reviewer") || !mine} onClick={() => void rescanBalanced()}>Scan Again with Strict Off</Button>
            </div>
          )}
        </section>
      ) : (
        <>
          <section aria-labelledby="tot-title" className="card section-pad">
            <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", gap: 12 }}>
              <h2 id="tot-title" className="section-title">Totals</h2>
            </div>
            <OutcomeBar counts={totals} label="All findings" />
            <p style={{ margin: 0 }}><strong>{totals.detected} detected</strong> ={" "}
              <CountLink count={totals.redacted} tab="redacted" what="redacted" /> redacted +{" "}
              <CountLink count={totals.not_redacted} tab="not-redacted" what="not redacted" /> not redacted +{" "}
              {totals.awaiting} awaiting review.</p>
            {/* web W12 (PRD R2): every place a value appears, and each value once */}
            <dl className="unique-line">
              {totals.unique && <div><dt>Unique values</dt><dd className="num">{totals.unique.detected} detected · {totals.unique.redacted} redacted
                · {totals.unique.not_redacted} not redacted · {totals.unique.awaiting} awaiting</dd></div>}
              <div><dt>Masked</dt><dd className="num">{masked(totals)} of occurrences</dd></div>
            </dl>
            <Legend />
          </section>

          {categories.length > 0 && (
            <section aria-labelledby="cat-title" className="card section-pad">
              <div className="section-head">
                <h2 id="cat-title" className="section-title">By Category</h2>
                <p className="muted section-lede">Each bar is everything detected in that category. Solid is redacted.</p>
              </div>
              <ul className="cats">
                {categories.map((c) => (
                  <li key={c.id}>
                    <span className="cat-label"><span className={`sw sw-${c.id}`} aria-hidden="true" />{c.name}
                      <span className="muted"> · {c.types} {c.types === 1 ? "type" : "types"}</span></span>
                    <OutcomeBar counts={c.counts} label={c.name} />
                    <span className="num">{c.counts.redacted} of {c.counts.detected} redacted</span>
                  </li>
                ))}
              </ul>
            </section>
          )}

          <section aria-labelledby="type-title" className="card" style={{ padding: "20px 0 8px", display: "flex", flexDirection: "column", gap: 12 }}>
            <div className="section-head" style={{ padding: "0 20px" }}>
              <h2 id="type-title" className="section-title">By Data Type</h2>
            </div>
            <Table aria-labelledby="type-title">
              <TableHeader><TableRow>
                <TableHead style={{ paddingLeft: 20 }}>Data Type</TableHead><TableHead>Category</TableHead>
                <TableHead style={{ textAlign: "right" }}>Detected</TableHead><TableHead style={{ textAlign: "right" }}>Redacted</TableHead>
                <TableHead>Detected vs Redacted</TableHead><TableHead style={{ textAlign: "right" }}>Masked</TableHead>
                <TableHead style={{ textAlign: "right" }}>Not Redacted</TableHead>
                <TableHead style={{ textAlign: "right", paddingRight: 20 }}>Awaiting Review</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {results.by_type.map((t) => (
                  <TableRow key={t.entity}>
                    <TableCell style={{ paddingLeft: 20, fontWeight: 500 }}>{typeName(t.entity)}</TableCell>
                    <TableCell><span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                      <span className={`sw sw-${categoryOf(t.entity)}`} aria-hidden="true" />{CATEGORY_SHORT[categoryOf(t.entity)]}</span></TableCell>
                    <TableCell className="num" style={{ textAlign: "right" }}>{t.detected}
                      {uniqueOf(t) && <span className="muted cell-sub">{uniqueOf(t)}</span>}</TableCell>
                    <TableCell className="num" style={{ textAlign: "right" }}>
                      <CountLink count={t.redacted} tab="redacted" entity={t.entity} what={`${typeName(t.entity)} redacted`} />
                      {uniqueOf(t, "redacted") && <span className="muted cell-sub">{uniqueOf(t, "redacted")}</span>}</TableCell>
                    <TableCell style={{ minWidth: 140 }}><OutcomeBar counts={t} label={typeName(t.entity)} /></TableCell>
                    <TableCell className="num" style={{ textAlign: "right" }}>{masked(t)}</TableCell>
                    <TableCell className="num" style={{ textAlign: "right" }}>
                      <CountLink count={t.not_redacted} tab="not-redacted" entity={t.entity} what={`${typeName(t.entity)} not redacted`} /></TableCell>
                    <TableCell className="num" style={{ textAlign: "right", paddingRight: 20 }}>{t.awaiting}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </section>
        </>
      )}

      <section aria-labelledby="file-title" className="card" style={{ padding: "20px 0 8px", display: "flex", flexDirection: "column", gap: 12 }}>
        <div className="section-head" style={{ padding: "0 20px" }}>
          <h2 id="file-title" className="section-title">By File</h2>
          <p className="muted section-lede">After redacting, each file is checked position by position and scanned
            again to confirm nothing was left behind.</p>
        </div>
        <Table aria-labelledby="file-title">
          <TableHeader><TableRow>
            <TableHead style={{ paddingLeft: 20 }}>File</TableHead><TableHead>Type</TableHead><TableHead>Coverage</TableHead>
            <TableHead style={{ textAlign: "right" }}>Detected</TableHead><TableHead style={{ textAlign: "right" }}>Redacted</TableHead>
            <TableHead style={{ textAlign: "right" }}>Masked</TableHead>
            <TableHead style={{ textAlign: "right" }}>Not Redacted</TableHead><TableHead style={{ textAlign: "right" }}>Awaiting</TableHead>
            <TableHead>Redaction</TableHead><TableHead style={{ paddingRight: 20 }}><span className="sr-only">Download</span></TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {files.map((f) => (
              <TableRow key={f.file_id}>
                <TableCell style={{ paddingLeft: 20, fontWeight: 500 }}>
                  {filesPresent && f.detected > 0
                    ? <Link to={`/scans/${scan.id}/detections?file=${f.file_id}`}
                            aria-label={`Review detections in ${f.name}`}>{f.name}</Link>
                    : f.name}
                </TableCell>
                <TableCell className="muted">{f.extension ? f.extension.slice(1).toUpperCase() : "—"}</TableCell>
                <TableCell style={{ whiteSpace: "normal", minWidth: 150 }}>
                  {f.coverage && <StatusBadge spec={COVERAGE[f.coverage]} />}
                  {f.coverage && f.coverage !== "scanned" && (f.coverage_reasons[0] || f.error_code) && (
                    <span className="muted" style={{ display: "block", fontSize: 12, marginTop: 4 }}>
                      {reasonCopy(f.coverage_reasons[0]?.code ?? f.error_code!).text}</span>
                  )}
                </TableCell>
                <TableCell className="num" style={{ textAlign: "right" }}>{f.detected}
                  {uniqueOf(f) && <span className="muted cell-sub">{uniqueOf(f)}</span>}</TableCell>
                <TableCell className="num" style={{ textAlign: "right" }}>
                  <CountLink count={f.redacted} tab="redacted" file={f.file_id} what={`redacted in ${f.name}`} /></TableCell>
                <TableCell className="num" style={{ textAlign: "right" }}>{masked(f)}</TableCell>
                <TableCell className="num" style={{ textAlign: "right" }}>
                  <CountLink count={f.not_redacted} tab="not-redacted" file={f.file_id} what={`not redacted in ${f.name}`} /></TableCell>
                <TableCell className="num" style={{ textAlign: "right" }}>{f.awaiting}</TableCell>
                <TableCell style={{ whiteSpace: "normal", minWidth: 170 }}>
                  <StatusBadge spec={OUTCOME[f.outcome]} />
                  {f.outcome_reason && f.outcome_reason !== "nothing_to_redact" && (
                    <span className="muted" style={{ display: "block", fontSize: 12, marginTop: 4 }}>
                      {reasonCopy(f.outcome_reason).text}</span>
                  )}
                </TableCell>
                <TableCell style={{ paddingRight: 20 }}>
                  <span className="dl-cell">
                    {f.downloadable && (
                      <a className="dl" href={api.fileDownloadUrl(scan.id, f.file_id)} download
                         aria-label={`Download redacted ${f.name}`}><Download aria-hidden="true" />Download</a>
                    )}
                    {/* web W55: a finished redaction's receipt, kept after the files are deleted */}
                    {can("reviewer") && RECEIPT_OUTCOMES.has(f.outcome) && (
                      <button type="button" className="dl" onClick={() => setReceiptFor({ id: f.file_id, name: f.name })}
                              aria-label={`Receipt for ${f.name}`}><FileCheck aria-hidden="true" />Receipt</button>
                    )}
                  </span>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </section>
      </div>}

      {tab === "redacted" && <div role="tabpanel" id="panel-redacted" aria-labelledby="tab-redacted" className="tab-panel">
      {can("reviewer") ? <RedactedLog scanId={scan.id} results={results} typeName={typeName} /> : <>
      <RoleBanner need="reviewer" what="The per-value Redacted Log" />
      {log.length === 0 && <p className="card section-pad muted" style={{ margin: 0 }}>Nothing is redacted yet: a redaction job's results appear here once it finishes.</p>}
      {log.length > 0 && (
        <section aria-labelledby="log-title" className="card" style={{ padding: "20px 0 8px", display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="section-head" style={{ padding: "0 20px" }}>
            <h2 id="log-title" className="section-title">What Was Redacted</h2>
            <p className="muted section-lede">Every decided finding, by file and data type, from the latest approval.</p>
          </div>
          <Table aria-labelledby="log-title">
            <TableHeader><TableRow>
              <TableHead style={{ paddingLeft: 20 }}>File</TableHead><TableHead>Data Type</TableHead>
              <TableHead style={{ textAlign: "right" }}>Occurrences</TableHead>
              <TableHead style={{ paddingRight: 20 }}>Result</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {log.map((entry) => (
                <TableRow key={`${entry.file_id}|${entry.entity}|${entry.result}|${entry.style ?? entry.reason}`}>
                  <TableCell style={{ paddingLeft: 20, fontWeight: 500 }}>
                    {files.find((f) => f.file_id === entry.file_id)?.name ?? "—"}</TableCell>
                  <TableCell>{typeName(entry.entity)}</TableCell>
                  <TableCell className="num" style={{ textAlign: "right" }}>{entry.count}</TableCell>
                  <TableCell style={{ whiteSpace: "normal", paddingRight: 20 }}>
                    {entry.result === "redacted"
                      ? `Redacted${entry.style ? ` · ${STYLE_NAMES[entry.style]}` : ""}`
                      : `Not redacted: ${reasonCopy(entry.reason ?? "not_redacted").text}`}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </section>
      )}
      </>}
      </div>}

      {tab === "not-redacted" && <div role="tabpanel" id="panel-not-redacted" aria-labelledby="tab-not-redacted" className="tab-panel">
      {results.not_redacted_reasons.length === 0 && <p className="card section-pad muted" style={{ margin: 0 }}>Nothing was left unredacted by a decision or a failure.</p>}
      {results.not_redacted_reasons.length > 0 && (
        <section aria-labelledby="not-title" className="card section-pad">
          <div className="section-head">
            <h2 id="not-title" className="section-title">Not Redacted: {totals.not_redacted} Occurrences</h2>
            <p className="muted section-lede">These are still in your redacted files. Each reason says how to fix it.</p>
          </div>
          <ul className="reasons">
            {results.not_redacted_reasons.map((r) => (
              <li key={r.reason}><strong className="num">{r.count}</strong>
                <span><span style={{ fontWeight: 600 }}>{reasonCopy(r.reason).text}</span>
                  <span className="muted" style={{ display: "block" }}>{reasonCopy(r.reason).fix}</span></span></li>
            ))}
          </ul>
          <p className="muted" style={{ margin: 0 }}>{results.not_redacted_reasons.map((r) => r.count).join(" + ")} ={" "}
            {totals.not_redacted} occurrences not redacted.</p>
        </section>
      )}
      {residuals.length > 0 && (
        <section aria-labelledby="left-title" className="card" style={{ padding: "20px 0 8px", display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="section-head" style={{ padding: "0 20px" }}>
            <h2 id="left-title" className="section-title">Left After Verification</h2>
            <p className="muted section-lede">Each redacted copy is scanned again. These copies still held personal data,
              so they weren't kept: your files are unchanged and nothing here was written.</p>
          </div>
          <Table aria-labelledby="left-title">
            <TableHeader><TableRow>
              <TableHead style={{ paddingLeft: 20 }}>File</TableHead><TableHead>Data Type</TableHead><TableHead>Location</TableHead>
              <TableHead style={{ textAlign: "right" }}>Times</TableHead><TableHead style={{ paddingRight: 20 }}>Found</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {residuals.map((r) => (
                <TableRow key={`${r.file.file_id}|${r.index}`}>
                  <TableCell style={{ paddingLeft: 20, fontWeight: 500 }}>{r.file.name}</TableCell>
                  <TableCell>{r.entity ? typeName(r.entity) : "—"}</TableCell>
                  <TableCell><span className="mono cell-sub">{r.locus ?? "—"}</span></TableCell>
                  <TableCell className="num" style={{ textAlign: "right" }}>{r.count}</TableCell>
                  <TableCell style={{ whiteSpace: "normal", paddingRight: 20 }}>{reasonCopy(r.code).text}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </section>
      )}
      {(onlyEntity || onlyFile) && (
        <section aria-labelledby="not-only-title" className="card" style={{ padding: "20px 0 8px", display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="section-head" style={{ padding: "0 20px" }}>
            <h2 id="not-only-title" className="section-title">Not Redacted: {[onlyEntity && typeName(onlyEntity),
              onlyFile && (files.find((f) => f.file_id === onlyFile)?.name ?? onlyFile)].filter(Boolean).join(" · ")}</h2>
            <Button variant="ghost" onClick={() => choose("not-redacted")}>Show All</Button>
          </div>
          <Table aria-labelledby="not-only-title">
            <TableHeader><TableRow>
              <TableHead style={{ paddingLeft: 20 }}>File</TableHead><TableHead>Data Type</TableHead>
              <TableHead style={{ textAlign: "right" }}>Occurrences</TableHead><TableHead style={{ paddingRight: 20 }}>Reason</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {notRedacted.map((e) => (
                <TableRow key={`${e.file_id}|${e.entity}|${e.reason}`}>
                  <TableCell style={{ paddingLeft: 20, fontWeight: 500 }}>{files.find((f) => f.file_id === e.file_id)?.name ?? "—"}</TableCell>
                  <TableCell>{typeName(e.entity)}</TableCell>
                  <TableCell className="num" style={{ textAlign: "right" }}>{e.count}</TableCell>
                  <TableCell style={{ whiteSpace: "normal", paddingRight: 20 }}>{reasonCopy(e.reason ?? "not_redacted").text}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </section>
      )}
      </div>}

      {canReview && totals.detected > 0 && (
        <div className="card footer-bar">
          <p style={{ margin: 0 }}>{totals.awaiting} {totals.awaiting === 1 ? "finding is" : "findings are"} waiting for
            you. Detection is done; redaction is a separate job: choose a style, review, then approve.</p>
          <Button variant="default" size="xl" as={Link} to={`/scans/${scan.id}/redaction`}>Start Redaction Job</Button>
        </div>
      )}

      {receiptFor && <ReceiptPanel scanId={scan.id} fileId={receiptFor.id} fileName={receiptFor.name}
                                   onClose={() => setReceiptFor(null)} />}
      <AccessibleDialog open={confirmDelete} onClose={() => setConfirmDelete(false)}
        title="Delete scan files now?"
        description={`Delete the ${scan.files_total} uploaded ${scan.files_total === 1 ? "file" : "files"} and their redacted copies now? Counts and the report stay. This can't be undone.`}
        footer={<>
          <Button variant="outline" data-autofocus onClick={() => setConfirmDelete(false)}>Keep Files</Button>
          <Button variant="destructive" onClick={() => void remove()}>Delete Files</Button>
        </>} />
    </>
  );
}

function Legend() {
  return (
    <ul className="legend" aria-hidden="true">
      <li><span className="obar-red" />Redacted</li>
      <li><span className="obar-not" />Not redacted</li>
      <li><span className="obar-await" />Awaiting review</li>
    </ul>
  );
}
