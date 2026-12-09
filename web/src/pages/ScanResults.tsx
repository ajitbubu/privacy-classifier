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
 *
 * web W72 (the canvas's 06 Scan Results): a four-cell summary strip, four stat cards, the count
 * tile (sentence over a 20 px bar, legend with counts), four tabs with counts (Breakdown, By
 * File, Redacted Log, Not Redacted & Review), every category and data type with what was on,
 * and the report actions on every tab. File coverage sits in the strip and on each file.
 */
import { CircleAlert, Clock, Download, EyeOff, FileCheck, Info, Search, ShieldCheck, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { RoleBanner, useCan, useMayControl } from "../session/SessionGate";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { Catalog, Counts, OutcomeCounts, Results, Scan } from "../api/types";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useAnnounce } from "../components/Announcer";
import { errorCopy } from "../copy/errors";
import { outcomeCopy, reasonCopy } from "../copy/reasons";
import { Badge, Button, StatCard, Table, TableBody, TableCell, TableHead, TableHeader, TableRow, TabsList, TabsTrigger } from "../ds";
import { formatBytes, formatDate, formatDateTime, formatDuration, formatTime } from "../format";
import { usePoll } from "../hooks/usePoll";
import { CATEGORY_SHORT, MODE_NAMES, packTypes } from "../setup";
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

/** web W12, W85: the share of what was detected that is now masked, to one decimal, rounded down
 *  (never shows more masked than was): "96.9%", as the canvas. */
export function masked(counts: Counts): string {
  if (!counts.detected) return "—";
  const tenths = Math.floor((counts.redacted / counts.detected) * 1000);
  return `${tenths % 10 === 0 ? tenths / 10 : (tenths / 10).toFixed(1)}%`;
}

/** web W12 (PRD R2): "N unique" when known (counts saved before W12 have none). */
function uniqueOf(counts: Counts, key: keyof Counts = "detected"): string | null {
  const value = counts.unique?.[key as keyof NonNullable<Counts["unique"]>];
  return value === undefined ? null : `${value} unique`;
}

// web W72: the canvas's four tabs; the ids stay, so counts elsewhere keep linking to them
const TABS = [
  { id: "summary", label: "Breakdown" },
  { id: "files", label: "By File" },
  { id: "redacted", label: "Redacted Log" },
  { id: "not-redacted", label: "Not Redacted & Review" },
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

function OutcomeBar({ counts, label, big = false }: { counts: Counts; label: string; big?: boolean }) {
  const { detected, redacted, not_redacted, awaiting } = counts;
  return (
    <span role="img" className={big ? "obar obar--tile" : "obar"}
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
  const [allTypes, setAllTypes] = useState(false);  // web W72: every data type, or only those found
  const { totals, coverage, run } = results;
  const files = results.files;
  const notScanned = coverage.not_scanned + coverage.failed + coverage.partial;
  const exceptions = scan.state === "completed" && notScanned > 0;
  const redacting = run?.state === "queued" || run?.state === "running";
  const filesPresent = results.files_state === "present";
  // web W32 (K19): a redaction job can start (again, with another style) whenever there are findings.
  const canRedact = filesPresent && totals.detected > 0 && !redacting && IDLE.has(scan.state) && scan.state !== "draft";
  const anyDownload = files.some((f) => f.downloadable);
  // web W107: a finished run's files, the ones with a redacted copy, and why the rest have none
  const finished = run?.state === "completed" || run?.state === "failed";
  const runFiles = files.filter((f) => f.outcome !== "awaiting");
  const redactedFiles = runFiles.filter((f) => f.outcome === "verified").length;
  const left = runFiles.filter((f) => f.outcome === "failed" || f.outcome === "not_redacted");
  // gap T146: files refused by different checks are told apart
  const whyLeft = [...left.reduce((by, f) => {
    const copy = outcomeCopy(f.outcome_reason ?? "not_redacted", f.outcome_detail);
    const seen = by.get(copy.text);
    return by.set(copy.text, { copy, n: (seen?.n ?? 0) + 1 });
  }, new Map<string, { copy: { text: string; fix: string }; n: number }>()).values()];
  const plural = (n: number, word: string) => (n === 1 ? word : `${word}s`);
  const level = MODE_NAMES[scan.config.mode ?? "balanced"];
  const typeOf = (entity: string) => catalog?.data_types.find((t) => t.id === entity);
  const typeName = (entity: string) => typeOf(entity)?.name ?? entity;
  const categoryOf = (entity: string) => typeOf(entity)?.category ?? "pi";
  const scannedCount = coverage.scanned + coverage.partial;
  const log = results.redaction_log ?? [];
  // web W30 (PRD C10): the same files with other settings
  const canScanAgain = filesPresent && IDLE.has(scan.state) && scan.state !== "draft" && scan.state !== "paused"
    && can("reviewer") && mine;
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

  // web W72: what this scan looked for, so a category or type it didn't is "Not scanned", never 0
  const pack = catalog?.packs.find((p) => p.id === scan.config.pack);
  const lookedFor = new Set(scan.config.data_types ?? (catalog ? packTypes(catalog, scan.config.pack ?? "") : []));
  const countsOf = (entity: string): OutcomeCounts => results.by_type.find((t) => t.entity === entity)
    ?? { detected: 0, redacted: 0, not_redacted: 0, awaiting: 0 };
  const categories = catalog ? catalog.categories.map((c) => {
    const types = catalog.data_types.filter((t) => t.category === c.id);
    const on = types.filter((t) => lookedFor.has(t.id) || countsOf(t.id).detected > 0);
    const rows = results.by_type.filter((t) => categoryOf(t.entity) === c.id);
    const sum = (k: keyof OutcomeCounts) => rows.reduce((n, r) => n + r[k], 0);
    return { id: c.id, name: c.name, short: CATEGORY_SHORT[c.id] ?? c.name, types, on: on.length,
             counts: { detected: sum("detected"), redacted: sum("redacted"),
                       not_redacted: sum("not_redacted"), awaiting: sum("awaiting") } };
  }) : [];
  const onCount = categories.reduce((n, c) => n + c.on, 0);
  const typeCount = categories.reduce((n, c) => n + c.types.length, 0);
  const sizes = new Map((scan.files ?? []).map((f) => [f.id, f.size_bytes]));
  const totalBytes = (scan.files ?? []).reduce((n, f) => n + f.size_bytes, 0);
  const overrides = Object.keys(scan.config.type_styles ?? {}).length;
  const counts: Record<Tab, number> = {
    summary: catalog ? catalog.data_types.length : results.by_type.length, files: files.length,  // web W85: every type
    redacted: totals.redacted, "not-redacted": totals.not_redacted + totals.awaiting,
  };
  const countLabel: Record<Tab, string> = {
    summary: counts.summary === 1 ? "type" : "types", files: counts.files === 1 ? "file" : "files",
    redacted: "", "not-redacted": "",
  };

  const primary = anyDownload ? (
    <Button variant="default" size="xl" as="a" href={api.archiveUrl(scan.id)} download>
      <Download aria-hidden="true" />Download Redacted Files
    </Button>
  ) : canRedact ? (
    <Button variant="default" size="xl" as={Link} to={`/scans/${scan.id}/redaction`}>Start Redaction Job</Button>
  ) : null;

  return (
    <>
      <PageHeader title="Scan Results" badge={<ScanStateBadge state={exceptions ? "completed_with_exceptions" : scan.state} />}
        meta="Here's what we found in your files, what was masked, and proof that nothing was left behind."
        crumbs={<nav aria-label="Breadcrumb" className="breadcrumb">
          <Link to="/scans">Scans</Link><span aria-hidden="true"> · </span>{scan.name}
        </nav>}
        actions={<div className="header-actions">
          {/* web W33 (K20): the file's text with its detections, side by side */}
          {filesPresent && totals.detected > 0 && (
            <Button variant="outline" size="xl" as={Link} to={`/scans/${scan.id}/detections`}>Review Detections</Button>
          )}
          {anyDownload && canRedact && (
            <Button variant="outline" size="xl" as={Link} to={`/scans/${scan.id}/redaction`}>Start Redaction Job</Button>
          )}
          {/* web W85: the canvas's Download Report beside the main action */}
          {scan.state !== "draft" && (
            <Button variant="outline" size="xl" as="a" href={api.reportUrl(scan.id)} download>
              <Download aria-hidden="true" />Download Report
            </Button>
          )}
          {primary}
        </div>} />

      {problem && <p role="alert" className="inline-error">{problem}</p>}

      {run && redacting && (
        <div className="banner banner-info" role="status">
          <ShieldCheck aria-hidden="true" />
          <span style={{ flex: 1 }}><strong>Redacting… {run.files_done} of {run.files_total} files</strong>
            <span style={{ display: "block" }}>Downloads unlock when the run finishes.</span></span>
        </div>
      )}
      {run && finished && (
        // web W107: how the finished run ended, and why a file has no redacted copy
        <div className={`banner ${left.length || run.state === "failed" ? "banner-warn" : "banner-info"}`}
             role="status" aria-label="Redaction">
          {left.length || run.state === "failed" ? <CircleAlert aria-hidden="true" /> : <ShieldCheck aria-hidden="true" />}
          <span style={{ flex: 1 }}>
            <strong>{run.state === "failed" ? "The redaction job stopped before it finished."
              : left.length === 0 ? `Redaction complete: ${redactedFiles} of ${runFiles.length} ${plural(runFiles.length, "file")} redacted and checked.`
              : redactedFiles === 0 ? "Redaction finished, but no file could be redacted, so there is nothing to download."
              : `Redaction finished: ${redactedFiles} of ${runFiles.length} ${plural(runFiles.length, "file")} redacted. ${left.length} couldn't be:`}</strong>
            {whyLeft.map(({ copy, n }) => (
              <span key={copy.text} style={{ display: "block" }}>
                {n} {plural(n, "file")}: {copy.text}. <span className="muted">{copy.fix}</span></span>
            ))}
          </span>
          {left.length > 0 && (
            <Button variant="outline" size="sm" as={Link} to={`/scans/${scan.id}/results?tab=files`}>See Each File</Button>
          )}
        </div>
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

      {/* web W72: the canvas's Scan Summary Strip; file coverage is its Files cell */}
      <section aria-label="Scan summary" className="card rs-strip">
        <dl className="rs-strip-list">
          <div><dt>Duration</dt>
            <dd>{scan.started_ms && scan.finished_ms ? formatDuration(scan.finished_ms - scan.started_ms) : "—"}</dd>
            {/* web W85: the canvas's range, start to finish */}
            <dd className="rs-sub">{scan.started_ms ? `${formatDateTime(scan.started_ms)}${scan.finished_ms ? ` to ${formatTime(scan.finished_ms)}` : ""}` : "Not started"}</dd></div>
          <div><dt>Files</dt>
            <dd>{scannedCount} of {scan.files_total} scanned</dd>
            <dd className="rs-sub rs-coverage">
              {(["partial", "not_scanned", "failed"] as const).filter((k) => coverage[k] > 0).map((k) => (
                <StatusBadge key={k} spec={{ ...COVERAGE[k], label: `${COVERAGE[k].label} ${coverage[k]}` }} />
              ))}
              {notScanned === 0 && <span>Every file read in full</span>}
              {totalBytes > 0 && <span>{formatBytes(totalBytes)}</span>}
            </dd></div>
          <div><dt>Configuration Used</dt>
            <dd>{pack?.label ?? scan.config.pack} · {lookedFor.size} data types</dd>
            <dd className="rs-sub">
              {categories.filter((c) => c.on > 0).map((c) => `${c.short} ${c.on}`).join(", ")}
              {categories.some((c) => c.on > 0) ? " · " : ""}{level}
              {canScanAgain && <>{" "}· <Link to={`/scans/${scan.id}/configure?again=1`}>Change and Scan Again</Link></>}
            </dd></div>
          <div><dt>Redaction</dt>
            <dd>{scan.config.style ? `${STYLE_NAMES[scan.config.style]} style${overrides ? ` · ${overrides} ${overrides === 1 ? "override" : "overrides"}` : ""}` : "No redaction job yet"}</dd>
            <dd className="rs-sub">{run?.state === "completed"
              ? <>From approval at {formatDateTime(run.approved_ms)} by {run.approved_by}{run.approved_by.endsWith(".") ? "" : "."}</>
              : <>Scan started by {scan.created_by}</>}</dd></div>
        </dl>
      </section>

      {/* web W72: the canvas's Headline Tiles */}
      <section aria-label="Key numbers" className="kpis">
        <StatCard label="Detected" value={totals.detected} tone="violet" icon={<Search aria-hidden="true" />}
                  hint={uniqueOf(totals) && <span className="kpi-hint">{uniqueOf(totals)}</span>} />
        <StatCard label="Redacted" value={totals.redacted} tone="blue" icon={<EyeOff aria-hidden="true" />}
                  hint={<span className="kpi-hint">{[uniqueOf(totals, "redacted"), totals.detected ? `${masked(totals)} masked` : null].filter(Boolean).join(" · ")}</span>} />
        <StatCard label="Not Redacted" value={totals.not_redacted} icon={<CircleAlert aria-hidden="true" />}
                  iconStyle={{ background: "var(--solid-neutral)" }}
                  hint={uniqueOf(totals, "not_redacted") && <span className="kpi-hint">{uniqueOf(totals, "not_redacted")}</span>} />
        <StatCard label="Awaiting Review" value={totals.awaiting} tone="amber" icon={<Clock aria-hidden="true" />}
                  hint={uniqueOf(totals, "awaiting") && <span className="kpi-hint">{uniqueOf(totals, "awaiting")}</span>} />
      </section>

      {totals.detected > 0 && (
        <section aria-labelledby="tot-title" className="card rs-tile">
          <h2 id="tot-title" className="sr-only">Totals</h2>
          <div className="rs-tile-head">
            <p className="rs-tile-sum"><strong>{totals.detected} detected</strong> ={" "}
              <CountLink count={totals.redacted} tab="redacted" what="redacted" /> redacted +{" "}
              <CountLink count={totals.not_redacted} tab="not-redacted" what="not redacted" /> not redacted +{" "}
              {totals.awaiting} awaiting review</p>
            <p className="muted num">{masked(totals)} of everything found is masked</p>
          </div>
          <OutcomeBar counts={totals} label="All findings" big />
          <Legend counts={totals} />
        </section>
      )}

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

      <div className="rs-tabs">
        <TabsList variant="line" aria-label="Results" className="tabs44">
          {TABS.map((t) => (
            <TabsTrigger key={t.id} id={`tab-${t.id}`} aria-controls={`panel-${t.id}`} active={tab === t.id}
                         onSelect={() => choose(t.id)}>
              {t.label}
              <Badge variant={tab === t.id ? "default" : "secondary"}>
                {counts[t.id]}{countLabel[t.id] && ` ${countLabel[t.id]}`}
              </Badge>
            </TabsTrigger>
          ))}
        </TabsList>
      </div>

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
          {categories.length > 0 && (
            <section aria-labelledby="cat-title" className="card rs-table-card">
              <div className="section-bar section-pad-x">
                <div className="section-head">
                  <h2 id="cat-title" className="section-title">By Category</h2>
                  <p className="muted section-lede">Every category we can detect. The light bar is everything found;
                    the solid bar is what was masked.</p>
                </div>
                <p className="muted rs-aside">{categories.filter((c) => c.on > 0).length} of {categories.length} categories
                  scanned · {onCount} of {typeCount} data types on</p>
              </div>
              <div className="table-scroll">
                <Table aria-labelledby="cat-title">
                  <TableHeader><TableRow>
                    <TableHead className="cell-first">Category</TableHead><TableHead>Coverage</TableHead>
                    <TableHead className="num">Redacted of Detected</TableHead><TableHead className="num">Not Redacted</TableHead>
                    <TableHead className="num cell-last">Awaiting Review</TableHead>
                  </TableRow></TableHeader>
                  <TableBody>
                    {categories.map((c) => (
                      <TableRow key={c.id}>
                        <TableCell className="cell-first">
                          <span className="rs-cat"><span className={`cchip cchip--${c.id}`}><span className="cchip-dot" aria-hidden="true" />{c.short}</span>
                            <span className="cell-strong">{c.name}</span></span>
                        </TableCell>
                        {c.on === 0 ? (
                          <TableCell colSpan={4} className="cell-last rs-off">
                            <Badge variant="outline">Not Scanned</Badge>
                            <span className="muted">{c.types.length === 0 ? "You haven't added any custom data types yet."
                              : `${c.types.length} ${c.types.length === 1 ? "data type was" : "data types were"} off for this scan, so nothing in this category was looked for.`}</span>
                            {c.types.length === 0 && c.id === "custom" && <Link to="/policies">Add a Custom Type</Link>}
                            {canScanAgain && c.types.length > 0 && (
                              <Link to={`/scans/${scan.id}/configure?again=1`}>Turn On and Scan Again</Link>
                            )}
                          </TableCell>
                        ) : (
                          <>
                            <TableCell><CategoryBar id={c.id} counts={c.counts} label={c.name} /></TableCell>
                            <TableCell className="num">{c.counts.redacted} of {c.counts.detected}</TableCell>
                            <TableCell className="num">{c.counts.not_redacted}</TableCell>
                            <TableCell className="num cell-last">{c.counts.awaiting}</TableCell>
                          </>
                        )}
                      </TableRow>
                    ))}
                    <TableRow className="rs-total">
                      <TableCell className="cell-first">Total</TableCell>
                      <TableCell className="num">{masked(totals)} masked</TableCell>
                      <TableCell className="num">{totals.redacted} of {totals.detected}</TableCell>
                      <TableCell className="num">{totals.not_redacted}</TableCell>
                      <TableCell className="num cell-last">{totals.awaiting}</TableCell>
                    </TableRow>
                  </TableBody>
                </Table>
              </div>
            </section>
          )}

          <section aria-labelledby="type-title" className="card rs-table-card">
            <div className="section-head section-pad-x">
              <h2 id="type-title" className="section-title">All Data Types</h2>
              <p className="muted section-lede">All {typeCount} data types, grouped by category. Types that were off
                for this scan show what to do to include them next time. An example shows a value's shape, never a
                value from your files.</p>
              {/* web W85: the canvas's legend */}
              <p className="muted rs-legend"><Badge variant="accent">Scanned</Badge> On for this scan
                <Badge variant="outline">Off</Badge> Not looked for</p>
            </div>
            <div className="table-scroll">
              <Table aria-labelledby="type-title">
                <TableHeader><TableRow>
                  <TableHead className="cell-first">Data Type</TableHead><TableHead>Status</TableHead>
                  <TableHead className="num">Detected</TableHead><TableHead className="num">Redacted</TableHead>
                  <TableHead className="num">Not Redacted</TableHead><TableHead className="num">Awaiting Review</TableHead>
                  <TableHead className="cell-last">Coverage</TableHead>
                </TableRow></TableHeader>
                <TableBody>
                  {categories.filter((c) => c.types.length > 0).flatMap((c) => [
                    <TableRow key={`g-${c.id}`} className="rs-group">
                      <TableCell className="cell-first">
                        <span className="rs-cat"><span className={`cchip cchip--${c.id}`}><span className="cchip-dot" aria-hidden="true" />{c.short}</span>
                          <span className="cell-strong">{c.name}</span></span>
                      </TableCell>
                      <TableCell className="muted">{c.on} of {c.types.length} on</TableCell>
                      <TableCell className="num">{c.counts.detected}</TableCell><TableCell className="num">{c.counts.redacted}</TableCell>
                      <TableCell className="num">{c.counts.not_redacted}</TableCell><TableCell className="num">{c.counts.awaiting}</TableCell>
                      <TableCell className="num cell-last">{masked(c.counts)}</TableCell>
                    </TableRow>,
                    ...c.types.filter((t) => allTypes || countsOf(t.id).detected > 0).map((t) => {
                      const n = countsOf(t.id);
                      const on = lookedFor.has(t.id) || n.detected > 0;
                      return (
                        <TableRow key={t.id}>
                          <TableCell className="cell-first rs-type">
                            <span className="cell-stack"><span className="cell-strong">{t.name}</span>
                              <span className="mono cell-sub">{t.masked_example}</span></span>
                          </TableCell>
                          <TableCell>{on ? <Badge variant="accent">Scanned</Badge> : <Badge variant="outline">Off</Badge>}</TableCell>
                          {on ? (
                            <>
                              <TableCell className="num">{n.detected}
                                {uniqueOf(n as Counts) && <span className="muted cell-sub">{uniqueOf(n as Counts)}</span>}</TableCell>
                              <TableCell className="num">
                                <CountLink count={n.redacted} tab="redacted" entity={t.id} what={`${t.name} redacted`} /></TableCell>
                              <TableCell className="num">
                                <CountLink count={n.not_redacted} tab="not-redacted" entity={t.id} what={`${t.name} not redacted`} /></TableCell>
                              <TableCell className="num">{n.awaiting}</TableCell>
                              <TableCell className="cell-last">
                                {n.detected > 0 ? <span className="rs-cov"><OutcomeBar counts={n as Counts} label={t.name} />
                                  <span className="num">{masked(n as Counts)}</span></span> : <span className="muted">None found</span>}
                              </TableCell>
                            </>
                          ) : (
                            <>
                              {[0, 1, 2, 3].map((i) => <TableCell key={i} className="num muted">—</TableCell>)}
                              <TableCell className="muted cell-last">Not scanned · {canScanAgain
                                ? <Link to={`/scans/${scan.id}/configure?again=1`}>turn on in Configure</Link> : "turn on in Configure"}</TableCell>
                            </>
                          )}
                        </TableRow>
                      );
                    }),
                    ...(allTypes ? [] : (() => {
                      const quiet = c.types.filter((t) => countsOf(t.id).detected === 0);
                      const off = quiet.filter((t) => !lookedFor.has(t.id)).length;
                      if (quiet.length === 0) return [];
                      return [
                        <TableRow key={`q-${c.id}`}>
                          <TableCell colSpan={7} className="cell-first cell-last muted rs-type">
                            {quiet.length - off > 0 && `${quiet.length - off} more on with nothing found`}
                            {quiet.length - off > 0 && off > 0 && " · "}
                            {off > 0 && `${off} off`}
                          </TableCell>
                        </TableRow>,
                      ];
                    })()),
                  ])}
                  {/* web W85: the canvas's totals row */}
                  <TableRow className="rs-total">
                    <TableCell className="cell-first">All data types</TableCell>
                    <TableCell className="muted">{onCount} of {typeCount} on</TableCell>
                    <TableCell className="num">{totals.detected}</TableCell><TableCell className="num">{totals.redacted}</TableCell>
                    <TableCell className="num">{totals.not_redacted}</TableCell><TableCell className="num">{totals.awaiting}</TableCell>
                    <TableCell className="num cell-last">{masked(totals)}</TableCell>
                  </TableRow>
                </TableBody>
              </Table>
            </div>
            <div className="section-pad-x">
              <Button variant="outline" onClick={() => setAllTypes((all) => !all)} aria-expanded={allTypes}>
                {allTypes ? "Show Only Types Found" : `Show All ${typeCount} Data Types`}
              </Button>
            </div>
          </section>
        </>
      )}
      </div>}

      {tab === "files" && <div role="tabpanel" id="panel-files" aria-labelledby="tab-files" className="tab-panel">
      <section aria-labelledby="file-title" className="card rs-table-card">
        <div className="section-head section-pad-x">
          <h2 id="file-title" className="section-title">By File</h2>
          <p className="muted section-lede">After masking, we scan each redacted file again to check nothing sensitive
            is left.</p>
        </div>
        <div className="table-scroll">
          <Table aria-labelledby="file-title">
            <TableHeader><TableRow>
              <TableHead className="cell-first">File</TableHead>
              <TableHead className="num">Detected</TableHead><TableHead className="num">Redacted</TableHead>
              <TableHead>Detected vs Redacted</TableHead><TableHead>Verification</TableHead>
              <TableHead className="cell-last"><span className="sr-only">Download</span></TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {files.map((f) => (
                <TableRow key={f.file_id}>
                  <TableCell className="cell-first rs-file">
                    <span className="cell-stack">
                      {filesPresent && f.detected > 0
                        ? <Link className="cell-strong" to={`/scans/${scan.id}/detections?file=${f.file_id}`}
                                aria-label={`Review detections in ${f.name}`}>{f.name}</Link>
                        : <span className="cell-strong">{f.name}</span>}
                      <span className="cell-sub">
                        {[f.extension ? f.extension.slice(1).toUpperCase() : null,
                          sizes.has(f.file_id) ? formatBytes(sizes.get(f.file_id)!) : null].filter(Boolean).join(" · ") || "—"}
                      </span>
                      {f.coverage && f.coverage !== "scanned" && (
                        <span className="rs-file-cov"><StatusBadge spec={COVERAGE[f.coverage]} />
                          {(f.coverage_reasons[0] || f.error_code) && (
                            <span className="muted cell-sub">{reasonCopy(f.coverage_reasons[0]?.code ?? f.error_code!).text}</span>
                          )}</span>
                      )}
                    </span>
                  </TableCell>
                  <TableCell className="num">{f.detected}
                    {uniqueOf(f) && <span className="muted cell-sub">{uniqueOf(f)}</span>}</TableCell>
                  <TableCell className="num">
                    <CountLink count={f.redacted} tab="redacted" file={f.file_id} what={`redacted in ${f.name}`} />
                    <span className="muted cell-sub">{masked(f)}</span></TableCell>
                  <TableCell style={{ minWidth: 180 }}><OutcomeBar counts={f} label={f.name} /></TableCell>
                  <TableCell style={{ whiteSpace: "normal", minWidth: 200 }}>
                    <StatusBadge spec={OUTCOME[f.outcome]} />
                    {f.outcome_reason && f.outcome_reason !== "nothing_to_redact" && (
                      <span className="muted cell-sub">{outcomeCopy(f.outcome_reason, f.outcome_detail).text}</span>
                    )}
                    {(f.not_redacted > 0 || f.awaiting > 0) && (
                      <span className="muted cell-sub">
                        <CountLink count={f.not_redacted} tab="not-redacted" file={f.file_id} what={`not redacted in ${f.name}`} /> not
                        redacted · {f.awaiting} awaiting review</span>
                    )}
                  </TableCell>
                  <TableCell className="cell-last">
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
        </div>
        {coverage.failed + coverage.not_scanned > 0 && (
          <p className="table-note">{coverage.failed + coverage.not_scanned} {coverage.failed + coverage.not_scanned === 1 ? "file wasn't" : "files weren't"} read:
            {" "}what they hold isn't in these counts.</p>
        )}
      </section>
      </div>}

      {tab === "redacted" && <div role="tabpanel" id="panel-redacted" aria-labelledby="tab-redacted" className="tab-panel">
      {can("reviewer") ? <RedactedLog scanId={scan.id} results={results} typeName={typeName} categoryOf={categoryOf} /> : <>
      <RoleBanner need="reviewer" what="The per-value Redacted Log" />
      {log.length === 0 && <p className="card section-pad muted" style={{ margin: 0 }}>Nothing is redacted yet: a redaction job's results appear here once it finishes.</p>}
      {log.length > 0 && (
        <section aria-labelledby="log-title" className="card rs-table-card">
          <div className="section-head section-pad-x">
            <h2 id="log-title" className="section-title">What Was Redacted</h2>
            <p className="muted section-lede">Every decided finding, by file and data type, from the latest approval.</p>
          </div>
          <div className="table-scroll">
            <Table aria-labelledby="log-title">
              <TableHeader><TableRow>
                <TableHead className="cell-first">File</TableHead><TableHead>Data Type</TableHead>
                <TableHead className="num">Occurrences</TableHead>
                <TableHead className="cell-last">Result</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {log.map((entry) => (
                  <TableRow key={`${entry.file_id}|${entry.entity}|${entry.result}|${entry.style ?? entry.reason}`}>
                    <TableCell className="cell-first cell-strong">
                      {files.find((f) => f.file_id === entry.file_id)?.name ?? "—"}</TableCell>
                    <TableCell>{typeName(entry.entity)}</TableCell>
                    <TableCell className="num">{entry.count}</TableCell>
                    <TableCell className="cell-last" style={{ whiteSpace: "normal" }}>
                      {entry.result === "redacted"
                        ? `Redacted${entry.style ? ` · ${STYLE_NAMES[entry.style]}` : ""}`
                        : `Not redacted: ${reasonCopy(entry.reason ?? "not_redacted").text}`}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </section>
      )}
      </>}
      </div>}

      {tab === "not-redacted" && <div role="tabpanel" id="panel-not-redacted" aria-labelledby="tab-not-redacted" className="tab-panel">
      <div className="rs-review-row">
        <section aria-labelledby="not-title" className="card section-pad rs-not">
          <div className="section-head">
            <h2 id="not-title" className="section-title">Not Redacted · {totals.not_redacted}</h2>
            <p className="muted section-lede">These were found but left as they are. Each reason says how to fix it.</p>
          </div>
          {results.not_redacted_reasons.length === 0 ? (
            <p className="muted" style={{ margin: 0 }}>Nothing was left unredacted by a decision or a failure.</p>
          ) : (
            <>
              <ul className="reasons">
                {results.not_redacted_reasons.map((r) => (
                  <li key={r.reason}><strong className="num rs-count">{r.count}</strong>
                    <span><span style={{ fontWeight: 600 }}>{reasonCopy(r.reason).text}</span>
                      <span className="muted" style={{ display: "block" }}>{reasonCopy(r.reason).fix}</span></span></li>
                ))}
              </ul>
              <p className="muted" style={{ margin: 0 }}>{results.not_redacted_reasons.map((r) => r.count).join(" + ")} ={" "}
                {totals.not_redacted} not redacted.</p>
            </>
          )}
        </section>
        <section aria-labelledby="await-title" className="card section-pad rs-await">
          <div className="section-head">
            <h2 id="await-title" className="section-title"><span className="rs-hatch" aria-hidden="true" />Awaiting Review · {totals.awaiting}</h2>
            <p className="muted section-lede">These items are ready to mask but need your approval first: review a
              preview, then approve. Nothing is masked until then.</p>
          </div>
          {totals.awaiting > 0 && (
            <dl className="rs-await-list">
              {categories.filter((c) => c.counts.awaiting > 0).map((c) => (
                <div key={c.id}><dt>{c.name}</dt><dd className="num">{c.counts.awaiting}</dd></div>
              ))}
            </dl>
          )}
          {canRedact && totals.awaiting > 0 && (
            <Button variant="default" size="xl" as={Link} to={`/scans/${scan.id}/preview`}>Review {totals.awaiting} {totals.awaiting === 1 ? "Item" : "Items"}</Button>
          )}
        </section>
      </div>
      {residuals.length > 0 && (
        <section aria-labelledby="left-title" className="card rs-table-card">
          <div className="section-head section-pad-x">
            <h2 id="left-title" className="section-title">Left After Verification</h2>
            <p className="muted section-lede">Each redacted copy is scanned again. These copies still held personal data,
              so they weren't kept: your files are unchanged and nothing here was written.</p>
          </div>
          <div className="table-scroll">
            <Table aria-labelledby="left-title">
              <TableHeader><TableRow>
                <TableHead className="cell-first">File</TableHead><TableHead>Data Type</TableHead><TableHead>Location</TableHead>
                <TableHead className="num">Times</TableHead><TableHead className="cell-last">Found</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {residuals.map((r) => (
                  <TableRow key={`${r.file.file_id}|${r.index}`}>
                    <TableCell className="cell-first cell-strong">{r.file.name}</TableCell>
                    <TableCell>{r.entity ? typeName(r.entity) : "—"}</TableCell>
                    <TableCell><span className="mono cell-sub">{r.locus ?? "—"}</span></TableCell>
                    <TableCell className="num">{r.count}</TableCell>
                    <TableCell className="cell-last" style={{ whiteSpace: "normal" }}>{reasonCopy(r.code).text}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </section>
      )}
      {(onlyEntity || onlyFile) && (
        <section aria-labelledby="not-only-title" className="card rs-table-card">
          <div className="section-bar section-pad-x">
            <h2 id="not-only-title" className="section-title">Not Redacted: {[onlyEntity && typeName(onlyEntity),
              onlyFile && (files.find((f) => f.file_id === onlyFile)?.name ?? onlyFile)].filter(Boolean).join(" · ")}</h2>
            <Button variant="ghost" onClick={() => choose("not-redacted")}>Show All</Button>
          </div>
          <div className="table-scroll">
            <Table aria-labelledby="not-only-title">
              <TableHeader><TableRow>
                <TableHead className="cell-first">File</TableHead><TableHead>Data Type</TableHead>
                <TableHead className="num">Occurrences</TableHead><TableHead className="cell-last">Reason</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {notRedacted.map((e) => (
                  <TableRow key={`${e.file_id}|${e.entity}|${e.reason}`}>
                    <TableCell className="cell-first cell-strong">{files.find((f) => f.file_id === e.file_id)?.name ?? "—"}</TableCell>
                    <TableCell>{typeName(e.entity)}</TableCell>
                    <TableCell className="num">{e.count}</TableCell>
                    <TableCell className="cell-last" style={{ whiteSpace: "normal" }}>{reasonCopy(e.reason ?? "not_redacted").text}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </section>
      )}
      </div>}

      {/* web W72: the canvas's Action Bar, on every tab */}
      {scan.state !== "draft" && (
        <div className="card footer-bar">
          <p style={{ margin: 0 }}>The report includes every count on this page, the configuration used and the
            verification result for each file.</p>
          <div className="header-actions">
            {/* web W85: Download Report is in the header, as the canvas. web W17 (PRD R8): the same numbers as a PDF to read or print */}
            <Button variant="outline" size="xl" as="a" href={api.reportPdfUrl(scan.id)} download>
              <Download aria-hidden="true" />PDF Report
            </Button>
            {/* web W85: the canvas's Open Redaction Preview */}
            {canRedact ? <Button variant="default" size="xl" as={Link} to={`/scans/${scan.id}/preview`}>Open Redaction Preview</Button> : primary}
          </div>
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

/** web W72: a category's masked share on its own tint, as the canvas's By Category rows. */
function CategoryBar({ id, counts, label }: { id: string; counts: Counts | OutcomeCounts; label: string }) {
  const share = counts.detected ? Math.min(100, (counts.redacted / counts.detected) * 100) : 0;
  return (
    <span className="rs-cov">
      <span role="img" aria-label={`${label}: ${counts.redacted} of ${counts.detected} masked`} className={`rs-catbar cchip--${id}`}>
        <span style={{ width: `${share}%` }} />
      </span>
      <span className="num rs-pct">{masked(counts as Counts)}</span>
    </span>
  );
}

function Legend({ counts }: { counts: Counts }) {
  return (
    <ul className="legend" aria-hidden="true">
      <li><span className="obar-red" />Redacted {counts.redacted}</li>
      <li><span className="obar-not" />Not redacted {counts.not_redacted}</li>
      <li><span className="obar-await" />Awaiting review {counts.awaiting}</li>
    </ul>
  );
}
