/**
 * Scan in Progress (ScanProgress.dc.html and its Pausing / Paused / Stopped
 * variants) with ui design 3A and 4A: honest pause and stop copy; counters only
 * count finished files, so they never go down; the file being scanned shows
 * its own state in Now Scanning; figures are one row inside one card.
 *
 * web W16 (PRD P5, P6, P9): a file read with OCR says so; the file being scanned shows how far
 * through it the scan is (pages, or a large text file's bytes); a failed file has Retry.
 *
 * web W10 (PRD P1, V7): the percent is of the bytes read, so one large file does not stall the
 * bar; the files table has each file's type and filters by type and stage; Pause, like Stop, says
 * first that the file in hand is finished (K2, K3); a stopped scan says what was and wasn't
 * scanned; the time block says when the scan finished.
 *
 * web W72 (the canvas's 04 Scan in Progress): a 48 px percent over a 16 px bar coloured by state
 * with the state's note, the pausing and stopped notes inside that card, four stat cards, a
 * three-cell time block, Now Scanning as one row, stage badges, newest-first activity.
 */
import { ChevronDown, ChevronRight, CircleStop, FileText, Gauge, Hourglass, Pause, Play, RotateCcw, Search, TriangleAlert, CircleCheck } from "lucide-react";
import { Fragment, useEffect, useRef, useState } from "react";
import { RoleBanner, useCan, useMayControl } from "../session/SessionGate";
import { Link, useParams } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { Catalog, Scan, ScanEvent, ScanFile } from "../api/types";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useAnnounce } from "../components/Announcer";
import { errorCopy } from "../copy/errors";
import { Button, Select, StatCard, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { formatBytes, formatDateTime, formatDuration } from "../format";
import { activeMs, filesPerMinute, timeLeft } from "../status/time";
import { usePoll } from "../hooks/usePoll";
import { CATEGORY_SHORT, MODE_NAMES, packTypes } from "../setup";
import { ScanStateBadge, STAGE, StatusBadge } from "../status/badges";
import { optionsSummary, STYLE_NAMES } from "../styleSamples";
import { PageHeader } from "../components/PageHeader";
import { StopDialog } from "./RunningScans";

const FINISHED = new Set(["done", "failed", "not_scanned"]);
const READ = new Set(["done", "failed"]);  // web W98: not_scanned was never read
const IN_FLIGHT = new Set(["extracting", "reading_image", "detecting"]);
// web W16: formats whose pages may be scanned images, read with OCR
const PAGED = new Set([".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff"]);

/** web W16 (PRD P6): how far through a file the scan is, in words; null when not known. */
export function fileProgress(f: ScanFile): { text: string; pct: number } | null {
  const total = f.progress_total ?? 0;
  if (!total || f.progress_done == null) return null;
  const done = Math.min(f.progress_done, total);
  if (f.progress_unit === "pages") {
    const word = PAGED.has(f.extension) && f.extension !== ".pdf" ? "Frame" : "Page";
    return { text: `${word} ${Math.min(done + 1, total)} of ${total}`, pct: Math.round((done / total) * 100) };
  }
  const pct = Math.round((done / total) * 100);
  return { text: `${pct}% read`, pct };
}
const ACTIVE = new Set(["queued", "running", "pausing", "stopping"]);

/** web W10, W98 (PRD P1): percent of the data read, from counts. By bytes, or by files when
 *  every file is empty. 100 only when every file was read, so a scan whose stop left files
 *  unscanned never reads "100%". The API's read_percent (store.py) is the same rule, for the
 *  lists: keep the two alike. */
export function progressPercent(filesRead: number, files: number, bytesRead: number, bytesTotal: number): number {
  if (!bytesTotal) return files ? Math.floor((filesRead / files) * 100) : 0;
  if (filesRead === files) return 100;
  return Math.min(Math.floor((bytesRead / bytesTotal) * 100), 99);
}

/** web W10 (PRD P1): percent of the bytes read. A read file counts whole; the file in hand
 *  counts as far as the scan has got through it (its bytes, or its pages as a share of its
 *  size); a file a stop left unscanned counts nothing. Whole files are what Files Done counts,
 *  so the bar and the count can differ. */
export function bytesPercent(files: ScanFile[]): number {
  const read = files.filter((f) => READ.has(f.stage)).length;
  return progressPercent(read, files.length, bytesRead(files), files.reduce((n, f) => n + f.size_bytes, 0));
}

/** web W10: the stage filter's groups. */
const STAGE_FILTERS = [
  { value: "all", label: "All stages" }, { value: "queued", label: "Queued" },
  { value: "in_progress", label: "In progress" }, { value: "done", label: "Done" },
  { value: "failed", label: "Failed" }, { value: "not_scanned", label: "Not scanned" },
] as const;
const stageGroup = (f: ScanFile) => (IN_FLIGHT.has(f.stage) ? "in_progress" : f.stage);
// web W84: the canvas's friendly kind of file (Image, Email, PDF, Spreadsheet, Word)
const KINDS: Record<string, string> = {
  ".pdf": "PDF", ".doc": "Word", ".docx": "Word", ".rtf": "Word", ".xls": "Spreadsheet", ".xlsx": "Spreadsheet",
  ".csv": "Spreadsheet", ".png": "Image", ".jpg": "Image", ".jpeg": "Image", ".tif": "Image", ".tiff": "Image",
  ".eml": "Email", ".msg": "Email", ".pptx": "Presentation", ".ppt": "Presentation", ".zip": "Archive", ".txt": "Text", ".md": "Text",
  ".log": "Text", ".json": "Data", ".jsonl": "Data", ".xml": "Data", ".yaml": "Data", ".yml": "Data",
  ".html": "Web page", ".htm": "Web page", ".parquet": "Data", ".avro": "Data",
  ".svg": "Drawing",  // web W123
  ".dcm": "Medical image",  // web W125
};
export const typeOf = (f: Pick<ScanFile, "extension">) =>
  (f.extension ? KINDS[f.extension.toLowerCase()] ?? f.extension.slice(1).toUpperCase() : "—");

/** web W19: how an archive's file went. */
const MEMBER_LABEL: Record<"scanned" | "skipped" | "failed", string> = {
  scanned: "Scanned", skipped: "Skipped", failed: "Failed",
};

export function ScanProgress() {
  const { id = "" } = useParams();
  const announce = useAnnounce();
  const [interval, setIntervalMs] = useState<number | null>(2000);
  const { data: scan, error, refresh } = usePoll(() => api.getScan(id), interval, [id]);
  const catalog = usePoll(api.catalog, null);
  const canRun = useCan()("reviewer");
  const mayControl = useMayControl();  // web W11 (K18): a reviewer controls only their own scans
  const [stopping, setStopping] = useState(false);
  const [pausing, setPausing] = useState(false);  // web W10 (K2): the finish-the-file dialog
  const [typeFilter, setTypeFilter] = useState("all");
  const [stageFilter, setStageFilter] = useState("all");
  const [problem, setProblem] = useState<string | null>(null);
  const [retrying, setRetrying] = useState<string | null>(null);
  // web W19: archives whose files are shown
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  const toggle = (id: string) => setOpen((now) => {
    const next = new Set(now);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });
  const lastState = useRef<string | null>(null);
  const lastDecile = useRef<number>(-1);

  const files = scan?.files ?? [];
  const finished = files.filter((f) => FINISHED.has(f.stage));
  // PRD P1 (web W10): percent of the bytes read, not of the files
  const pct = bytesPercent(files);

  useEffect(() => {
    if (!scan) return;
    setIntervalMs(ACTIVE.has(scan.state) ? 2000 : scan.state === "paused" ? 5000 : null);
    if (lastState.current && lastState.current !== scan.state) {
      announce({ pausing: "Scan pausing", stopping: "Scan stopping", paused: "Scan paused",
                 running: "Scan running",
                 completed: "Scan finished", stopped: "Scan stopped", failed: "Scan failed",
                 queued: "Scan queued", draft: "" }[scan.state]);
    }
    lastState.current = scan.state;
    const decile = Math.floor(pct / 10);  // announce progress at most every 10 points (6A)
    if (scan.state === "running" && lastDecile.current >= 0 && decile > lastDecile.current) {
      announce(`${decile * 10} percent scanned`);
    }
    lastDecile.current = decile;
  }, [scan, pct, announce]);

  if (error && !scan) return <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>;
  if (!scan) return <p className="muted" aria-busy="true">Loading scan…</p>;

  const notScanned = files.filter((f) => f.stage === "not_scanned").length;
  // web W72: files a stop left unscanned were never read: they count neither in the percent nor as
  // scanned, so a stopped scan never reads "100%" or "40 of 40 files scanned".
  const read = finished.filter((f) => f.stage !== "not_scanned");
  async function scanOthers() {
    setProblem(null);
    try {
      await api.rescanNotScanned(id);
      await refresh();
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setProblem(`${copy.title} ${copy.fix}`);
    }
  }
  // web W16 (PRD P9): scan one failed file again, with the scan's settings
  async function retry(f: ScanFile) {
    setProblem(null);
    setRetrying(f.id);
    try {
      await api.retryFile(id, f.id);
      announce(`${f.name} will be scanned again.`);
      await refresh();
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setProblem(`${copy.title} ${copy.fix}`);
    } finally {
      setRetrying(null);
    }
  }
  async function control(action: "pause" | "resume" | "stop") {
    setProblem(null);
    try {
      await api.control(id, action);
      await refresh();
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setProblem(`${copy.title} ${copy.fix}`);
    }
  }

  // PRD P6: the file being scanned now
  const current = files.find((f) => IN_FLIGHT.has(f.stage));
  const currentProgress = current ? fileProgress(current) : null;
  // web W72: a paused scan names the last file it finished
  const lastDone = [...files].filter((f) => f.stage === "done" && f.finished_ms)
    .sort((x, y) => (y.finished_ms ?? 0) - (x.finished_ms ?? 0))[0];
  // web W11 (PRD S8; web K18): Pause, Resume and Stop are the owner's or an admin's
  const canControl = canRun && mayControl(scan.created_by);
  const canRetry = canControl && scan.files_state === "present" && ["completed", "stopped", "failed"].includes(scan.state);
  const failed = files.filter((f) => f.stage === "failed").length;
  const findings = files.filter((f) => f.stage === "done").reduce((n, f) => n + f.findings_count, 0);
  const now = Date.now();
  // PRD P3, P4, P8 (web W5): active time without pauses, "Estimating…" at first, files per minute
  const elapsedMs = activeMs(scan, now);
  const perMinute = filesPerMinute(scan, finished.length, now);
  const left = timeLeft(scan, finished.length, now);
  // web W106 (canvas 04): what is being read, the next file up, then the finished ones newest first,
  // then the rest of the queue
  const next = files.filter((f) => f.stage === "queued").sort((a, b) => a.ordinal - b.ordinal)[0];
  const sorted = [...files].sort((a, b) => rank(a, next) - rank(b, next) || (b.finished_ms ?? 0) - (a.finished_ms ?? 0)
                                           || a.ordinal - b.ordinal);
  // web W10: filter the files table by type and stage
  const types = [...new Set(files.map(typeOf))].sort();
  const shown = sorted.filter((f) => (typeFilter === "all" || typeOf(f) === typeFilter)
                                     && (stageFilter === "all" || stageGroup(f) === stageFilter));
  const notScannedFiles = files.filter((f) => f.stage === "not_scanned");

  return (
    <>
      <PageHeader title={scan.name} badge={<ScanStateBadge state={scan.state} />} meta={<span role="status">{lede(scan, read.length)}</span>}
        crumbs={<nav aria-label="Breadcrumb" className="breadcrumb">
          <Link to="/scans">Scans</Link><span aria-hidden="true"> · </span>{scan.name}
        </nav>}
        actions={<div role="group" aria-label="Scan controls" className="header-actions">
          {scan.state === "running" && (
            <Button variant="outline" size="xl" disabled={!canControl} onClick={() => setPausing(true)}>
              <Pause aria-hidden="true" />Pause
            </Button>
          )}
          {scan.state === "pausing" && (
            <Button variant="outline" size="xl" disabled aria-label="Pausing, finishing the current file">
              <Hourglass aria-hidden="true" />Pausing…
            </Button>
          )}
          {scan.state === "stopping" && (
            <Button variant="outline" size="xl" disabled aria-label="Stopping, finishing the current file">
              <Hourglass aria-hidden="true" />Stopping…
            </Button>
          )}
          {scan.state === "paused" && (
            <Button variant="default" size="xl" disabled={!canControl} onClick={() => void control("resume")}>
              <Play aria-hidden="true" />Resume
            </Button>
          )}
          {["queued", "running", "pausing", "paused"].includes(scan.state) && (
            <Button variant="destructive" size="xl" disabled={!canControl} onClick={() => setStopping(true)}>
              <CircleStop aria-hidden="true" />{scan.state === "queued" ? "Cancel" : "Stop"}
            </Button>
          )}
          {scan.state === "stopped" && notScanned > 0 && scan.files_state === "present" && (
            <Button variant="outline" size="xl" disabled={!canControl} onClick={() => void scanOthers()}>
              Scan Remaining {notScanned} {notScanned === 1 ? "File" : "Files"}
            </Button>
          )}
          {/* web W84: the canvas puts a stopped scan's View Partial Results in the header */}
          {["completed", "failed", "stopped"].includes(scan.state) && (
            <Button variant="default" size="xl" as={Link} to={`/scans/${id}/results`}>
              {scan.state === "completed" ? "View Results" : "View Partial Results"}
            </Button>
          )}
        </div>} />

      <RoleBanner need="reviewer" what="Pausing, stopping or continuing a scan" />
      {canRun && !canControl && ACTIVE.has(scan.state) && (
        <p className="muted" style={{ margin: 0 }}>Only {scan.created_by}, who started this scan, or an administrator can pause or stop it.</p>
      )}
      {problem && <p role="alert" className="inline-error">{problem}</p>}
      {scan.state === "failed" && (
        <div className="banner banner-stop" role="status">
          <TriangleAlert aria-hidden="true" />
          <span><strong>{errorCopy(scan.error_code ?? "scan_failed").title}</strong></span>
        </div>
      )}

      <div className="progress-layout">
        <div className="progress-main">
          <section aria-labelledby="prog-title" className="card sp-card">
            <h2 id="prog-title" className="sr-only">Progress</h2>
            <div className="sp-head">
              <span className="sp-pct num">{pct}%</span>
              <span className="sp-count num"><strong>{read.length}</strong> of {scan.files_total} files scanned
                <span className="muted"> · {formatBytes(Math.round(bytesRead(files)))} of {formatBytes(files.reduce((n, f) => n + f.size_bytes, 0))}</span></span>
              <span className={`sp-note sp-note--${scan.state}`}>{stateNote(scan, left, notScanned, perMinute)}</span>
            </div>
            <div className={`bar sp-bar sp-bar--${scan.state}`} role="progressbar"
                 aria-label="Scan progress" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}
                 aria-valuetext={`${pct}% of the data read; ${read.length} of ${scan.files_total} files scanned`}>
              <div style={{ width: `${pct}%` }} />
            </div>
            {/* web K2, K3 (PRD S2, S4): the file in hand is finished, so nothing is lost. */}
            {(scan.state === "pausing" || scan.state === "stopping") && (
              <div className="sp-pausing" role="status">
                <Hourglass aria-hidden="true" />
                <span><strong>Finishing the current file.</strong>{" "}
                  The scan will {scan.state === "pausing" ? "pause" : "stop"} as soon
                  as {current ? <b>{current.name}</b> : "it"} is done. Nothing will be lost.</span>
              </div>
            )}
            {/* PRD S9, R10: a stopped scan says N of M files scanned; web W10: and which weren't */}
            {scan.state === "stopped" && (
              <div className="sp-stopped" role="status">
                <span className="sp-stopped-text">
                  <strong>{read.length.toLocaleString()} of {scan.files_total.toLocaleString()} files scanned
                    {" "}· {findings.toLocaleString()} {findings === 1 ? "finding" : "findings"} ready to review</strong>
                  {notScannedFiles.length > 0 && (
                    <span className="muted">{notScannedFiles.length.toLocaleString()} {notScannedFiles.length === 1 ? "file was" : "files were"} not
                      scanned. You can start a new scan with only those files and the same settings.</span>
                  )}
                  {failed > 0 && <span className="muted">{failed} couldn't be read; see the table.</span>}
                  {notScannedFiles.length > 0 && (
                    <span className="muted sp-small">
                      Not scanned: {notScannedFiles.slice(0, 5).map((f) => f.name).join(", ")}
                      {notScannedFiles.length > 5 ? ` and ${notScannedFiles.length - 5} more` : ""}</span>
                  )}
                </span>
                {/* web W106 (canvas 04d): the summary's own way to the results */}
                <Button variant="default" as={Link} to={`/scans/${id}/results`}
                        aria-label="View partial results from the summary">View Partial Results</Button>
              </div>
            )}
          </section>

          {/* web W72: the canvas's Counters */}
          <section aria-label="Counters" className="kpis">
            <StatCard label="Files Done" value={read.length} tone="blue" icon={<CircleCheck aria-hidden="true" />}
                      hint={<span className="kpi-hint">of {scan.files_total}</span>} />
            <StatCard label="Findings So Far" value={findings.toLocaleString()} tone="violet" icon={<Search aria-hidden="true" />} />
            <StatCard label="Files Failed" value={failed} tone="red" icon={<TriangleAlert aria-hidden="true" />}
                      hint={<span className="kpi-hint">see table</span>} />
            <StatCard label="Speed" value={perMinute ? Math.round(perMinute) : "—"} tone="green" icon={<Gauge aria-hidden="true" />}
                      hint={<span className="kpi-hint">files / min{scan.state === "paused" ? " · paused"
                        : scan.state === "pausing" ? " · pausing" : ""}</span>} />
          </section>

          {/* web W72: the canvas's Time Block */}
          <section aria-label="Time" className="card sp-time">
            <dl className="rs-strip-list">
              <div><dt>Started</dt><dd className="sp-time-v">{scan.started_ms ? formatDateTime(scan.started_ms) : "Not yet"}</dd>
                <dd className="rs-sub">by {scan.created_by}</dd></div>
              <div><dt>Elapsed</dt><dd className="sp-time-v">{scan.started_ms ? formatDuration(elapsedMs) : "—"}</dd>
                <dd className="rs-sub">{scan.state === "paused" ? "Clock stopped while paused" : "Active scanning time"}</dd></div>
              {scan.finished_ms && !ACTIVE.has(scan.state) && scan.state !== "paused" && scan.state !== "stopped"
                ? <div><dt>Finished</dt><dd className="sp-time-v">{formatDateTime(scan.finished_ms)}</dd>
                    <dd className="rs-sub">{scan.state === "failed" ? "Scan failed" : "Detection done"}</dd></div>
                : <div><dt>Estimated Time Left</dt>
                    {/* web W84: the canvas's value and line per state */}
                    <dd className="sp-time-v">{scan.state === "paused" ? "Paused" : scan.state === "stopped" ? "—" : left}</dd>
                    <dd className="rs-sub">{scan.state === "paused" ? "Resume to continue" : scan.state === "stopped" ? "Scan stopped"
                      : scan.state === "pausing" ? "After you resume" : "At the current speed"}</dd></div>}
            </dl>
          </section>

          {/* web W72: Now Scanning as one row, while there is a scan to watch */}
          {ACTIVE.has(scan.state) || scan.state === "paused" ? (
            <section aria-labelledby="now-title" className="card sp-now">
              <h2 id="now-title" className="sp-now-label">{scan.state === "paused" && lastDone ? "Paused after" : "Now scanning"}</h2>
              {current || (scan.state === "paused" && lastDone) ? (() => {
                const f = (current ?? lastDone)!;
                const prog = current ? currentProgress : null;
                return (
                  <>
                    <span className="sp-now-icon" aria-hidden="true"><FileText /></span>
                    <span className="cell-stack sp-now-name">
                      <span className="cell-strong">{f.name}</span>
                      <span className="cell-sub">{[typeOf(f), formatBytes(f.size_bytes), prog?.text].filter(Boolean).join(" · ")}</span>
                    </span>
                    {current && <StatusBadge spec={STAGE[current.stage]} />}
                    {current && <span className="muted sp-small">In progress: its findings are added when it finishes.</span>}
                    {prog && (
                      <span className="sp-now-prog">
                        <span className="bar" role="progressbar" aria-label={`${f.name}: how far through the file`}
                              aria-valuenow={prog.pct} aria-valuemin={0} aria-valuemax={100} aria-valuetext={prog.text}>
                          <div style={{ width: `${prog.pct}%` }} />
                        </span>
                        <span className="num muted">{prog.pct}%</span>
                      </span>
                    )}
                  </>
                );
              })() : <p className="muted" style={{ margin: 0 }}>{nowNote(scan)}</p>}
            </section>
          ) : null}

          <section aria-labelledby="files-title" className="card" style={{ padding: "20px 0 8px", display: "flex", flexDirection: "column", gap: 12 }}>
            <div style={{ padding: "0 20px", display: "flex", flexWrap: "wrap", justifyContent: "space-between", gap: 8 }}>
              <h2 id="files-title" className="section-title">Files</h2>
              <span className="muted" style={{ fontSize: 13 }}>Showing the most recent activity first · {shown.length === files.length
                ? `${files.length} files` : `${shown.length} of ${files.length} files`}</span>
            </div>
            <div className="fd-filters" style={{ padding: "0 20px" }}>
              <Select size="lg" value={typeFilter} aria-label="File type"
                      options={[{ value: "all", label: "All types" }, ...types.map((t) => ({ value: t, label: t }))]}
                      onValueChange={(v: string) => setTypeFilter(v)} />
              <Select size="lg" value={stageFilter} aria-label="Stage" options={[...STAGE_FILTERS]}
                      onValueChange={(v: string) => setStageFilter(v)} />
            </div>
            <Table aria-labelledby="files-title">
              <TableHeader>
                <TableRow>
                  <TableHead style={{ paddingLeft: 20 }}>File</TableHead>
                  <TableHead>Type</TableHead>
                  <TableHead>Size</TableHead>
                  <TableHead>Stage</TableHead>
                  <TableHead style={{ textAlign: "right" }}>Findings</TableHead>
                  <TableHead className="num" style={{ paddingRight: 20 }}>Time Taken</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {shown.length === 0 && (
                  <TableRow><TableCell colSpan={6} className="muted" style={{ paddingLeft: 20 }}>No files match these filters.</TableCell></TableRow>
                )}
                {shown.map((f) => (
                  <Fragment key={f.id}>
                  <TableRow>
                    <TableCell style={{ paddingLeft: 20 }}>
                      <span style={{ fontWeight: 500 }}>{f.name}</span>
                      {f.stage === "failed" && f.error_code && (
                        <span className="sp-fail">{errorCopy(f.error_code).title} {errorCopy(f.error_code).fix}</span>
                      )}
                      {f.stage === "failed" && canRetry && (
                        <Button variant="outline" className="file-retry" aria-label={`Retry ${f.name}`}
                                disabled={retrying !== null} onClick={() => void retry(f)}>
                          <RotateCcw aria-hidden="true" />{retrying === f.id ? "Queuing…" : "Retry"}</Button>
                      )}
                      {IN_FLIGHT.has(f.stage) && fileProgress(f) && (
                        <span className="muted num" style={{ display: "block", fontSize: 12 }}>{fileProgress(f)!.text}</span>
                      )}
                      {f.coverage === "partial" && (
                        <span className="muted" style={{ display: "block", fontSize: 12 }}>Partly scanned: {f.coverage_reasons.length} {f.coverage_reasons.length === 1 ? "part" : "parts"} skipped</span>
                      )}
                      {/* web W19 (PRD U7): an archive's files, one row each */}
                      {f.members && f.members.length > 0 && (
                        <Button variant="ghost" size="sm" className="members-toggle" aria-expanded={open.has(f.id)}
                                onClick={() => toggle(f.id)}>
                          {open.has(f.id) ? <ChevronDown aria-hidden="true" /> : <ChevronRight aria-hidden="true" />}
                          {open.has(f.id) ? "Hide" : "Show"} {f.members.length} {f.members.length === 1 ? "file" : "files"} inside
                        </Button>
                      )}
                    </TableCell>
                    <TableCell className="muted">{typeOf(f)}</TableCell>
                    <TableCell className="num">{formatBytes(f.size_bytes)}</TableCell>
                    <TableCell><StatusBadge spec={STAGE[f.stage]} /></TableCell>
                    <TableCell className="num" style={{ textAlign: "right" }}>
                      {f.stage === "done" ? f.findings_count : IN_FLIGHT.has(f.stage) ? "In progress" : "—"}
                    </TableCell>
                    <TableCell className="num" style={{ paddingRight: 20 }}>
                      {f.started_ms && f.finished_ms ? formatDuration(f.finished_ms - f.started_ms)
                        : f.started_ms && IN_FLIGHT.has(f.stage) ? `${formatDuration(Math.max(0, now - f.started_ms))} so far` : "—"}
                    </TableCell>
                  </TableRow>
                  {open.has(f.id) && (f.members ?? []).map((m) => (
                    <TableRow key={`${f.id}:${m.locus}`} className="member-row">
                      <TableCell style={{ paddingLeft: 44 }}>
                        <span className="mono" style={{ overflowWrap: "anywhere" }}>{m.name}</span>
                        {m.status !== "scanned" && m.code && (
                          <span className="muted" style={{ display: "block", fontSize: 12 }}>{errorCopy(m.code).title}</span>
                        )}
                      </TableCell>
                      <TableCell className="muted">{m.extension ? m.extension.slice(1).toUpperCase() : "—"}</TableCell>
                      <TableCell className="num">{formatBytes(m.size)}</TableCell>
                      <TableCell><span className={`stage stage-${m.status === "scanned" ? "done" : m.status === "failed" ? "failed" : "not_scanned"}`}>
                        {MEMBER_LABEL[m.status]}</span></TableCell>
                      <TableCell className="num" style={{ textAlign: "right" }}>{m.status === "scanned" ? m.findings ?? 0 : "—"}</TableCell>
                      <TableCell style={{ paddingRight: 20 }} />
                    </TableRow>
                  ))}
                  </Fragment>
                ))}
              </TableBody>
            </Table>
          </section>
        </div>

        <aside aria-label="Scan details" className="progress-side">
          <section aria-labelledby="tl-title" className="card section-pad">
            <h2 id="tl-title" className="section-title">Activity</h2>
            <ol className="tl">
              {/* web W84: the canvas's live row while the scan runs */}
              {scan.state === "running" && (
                <li><span className="tl-dot tl-dot--start" aria-hidden="true" /><span><strong>Scanning {scan.files_total.toLocaleString()} {scan.files_total === 1 ? "file" : "files"}</strong>
                  <span className="muted tl-when">System · now</span></span></li>
              )}
              {[...timeline(scan)].reverse().map((item, index) => (
                <li key={index}><span className={`tl-dot tl-dot--${item.tone}`} aria-hidden="true" /><span><strong>{item.what}</strong>
                  <span className="muted tl-when">
                    {item.who ? `${item.who} · ` : ""}{formatDateTime(item.at)}</span></span></li>
              ))}
            </ol>
          </section>
          <ConfigurationUsed scan={scan} catalog={catalog.data} bytes={files.reduce((n, f) => n + f.size_bytes, 0)} />
        </aside>
      </div>

      {/* web W10 (K2): Pause, like Stop, finishes the file in hand first */}
      <AccessibleDialog open={pausing} onClose={() => setPausing(false)}
        title="Pause this scan?"
        description={`We'll finish ${current ? current.name : "the file in progress"}, then pause. Nothing is lost: ` +
          `its findings are kept, and Resume continues with the next file. ${finished.length} of ${scan.files_total} ` +
          `${scan.files_total === 1 ? "file is" : "files are"} done so far.`}
        footer={<>
          <Button variant="outline" data-autofocus onClick={() => setPausing(false)}>Keep Scanning</Button>
          <Button variant="default" onClick={() => { setPausing(false); void control("pause"); }}>Pause After This File</Button>
        </>} />

      <StopDialog scan={stopping ? { ...scan, progress: { files_finished: finished.length, findings, percent: pct } } : null}
                  onClose={() => setStopping(false)}
                  onConfirm={() => { setStopping(false); void control("stop"); }}
                  currentFile={current?.name}
                  notStarted={files.filter((f) => f.stage === "queued").length} />
    </>
  );
}

/** PRD S7, V7: what each recorded action is called on the timeline. */
const EVENT_LABELS: Record<ScanEvent["action"], string> = {
  started: "Scan started", pause_requested: "Pause requested", paused: "Scan paused",
  resumed: "Scan resumed", stop_requested: "Stop requested", stopped: "Scan stopped", cancelled: "Scan cancelled",
  completed: "Scan finished", failed: "Scan failed", rescan: "Scanned again",
  rescan_remaining: "Scanning the remaining files",
  original_viewed: "Original text viewed",  // web W33 (K6): who and when, never the text
  values_viewed: "Page viewed with its values",  // web W95: who and when, never the page
  redaction_style_set: "Redaction style chosen", files_deleted: "Scan files deleted",
  file_retried: "A failed file scanned again",  // web W16 (PRD P9)
  redacted_log_viewed: "Redacted Log viewed",  // web W13: who and when
  redacted_log_exported: "Redacted Log downloaded",
  auto_stopped: "Stopped: paused longer than the limit",  // web W17 (PRD S6)
};

/** The Activity list: created, then every recorded action with who and when. A scan from
 *  before actions were recorded (no events) shows its start and end times instead. */
type Tone = "start" | "pause" | "resume" | "stop" | "fail" | "done" | "other";
type TimelineItem = { what: string; who: string | null; at: number; tone: Tone };
/** web W72: the canvas colours each action's dot: start blue, pause amber, resume green, stop grey. */
const TONES: Partial<Record<ScanEvent["action"], Tone>> = {
  started: "start", rescan: "start", rescan_remaining: "start", file_retried: "start",
  pause_requested: "pause", paused: "pause", resumed: "resume",
  stop_requested: "stop", stopped: "stop", cancelled: "stop", auto_stopped: "stop",
  failed: "fail", completed: "done",
};
export function timeline(scan: Scan): TimelineItem[] {
  const created: TimelineItem = { what: "Scan created", who: scan.created_by, at: scan.created_ms, tone: "start" };
  if (scan.events?.length) {
    return [created, ...scan.events.map((e) => ({ what: EVENT_LABELS[e.action] ?? "Recorded action", who: e.actor,
                                                 at: e.at_ms, tone: TONES[e.action] ?? "other" }))];
  }
  const items: TimelineItem[] = [created];
  if (scan.started_ms) items.push({ what: "Detection started", who: null, at: scan.started_ms, tone: "start" });
  if (scan.finished_ms) {
    items.push({ what: { completed: "Scan finished", stopped: "Scan stopped", failed: "Scan failed" }[
      scan.state as string] ?? "Scan ended", who: null, at: scan.finished_ms,
      tone: scan.state === "failed" ? "fail" : scan.state === "stopped" ? "stop" : "done" });
  }
  return items;
}

/** web W72: the note at the right of the progress card, by state. */
function stateNote(scan: Scan, left: string, notScanned: number, perMinute: number | null): string {
  switch (scan.state) {
    case "running": {
      const time = left === "—" ? "" : left === "Estimating…" ? "Estimating time left…" : `${left} left`;
      return [time, perMinute ? `${Math.round(perMinute)} files per minute` : ""].filter(Boolean).join(" · ");  // web W84
    }
    case "pausing": return "Pausing…";
    case "stopping": return "Stopping…";
    case "paused": {
      const at = [...(scan.events ?? [])].reverse().find((e) => e.action === "paused")?.at_ms;
      return at ? `Paused at ${formatDateTime(at)}` : "Paused";
    }
    case "stopped": return `Stopped${scan.finished_ms ? ` at ${formatDateTime(scan.finished_ms)}` : ""}${notScanned ? ` · ${notScanned} ${notScanned === 1 ? "file" : "files"} not scanned` : ""}`;
    case "completed": return scan.finished_ms ? `Finished ${formatDateTime(scan.finished_ms)}` : "Finished";
    default: return "";
  }
}

/** web W10, W98 (PRD P1): bytes read so far, as bytesPercent counts them: not the files a
 *  stop left unscanned. */
function bytesRead(files: ScanFile[]): number {
  return files.reduce((n, f) => n + (READ.has(f.stage) ? f.size_bytes
    : IN_FLIGHT.has(f.stage) ? f.size_bytes * ((fileProgress(f)?.pct ?? 0) / 100) : 0), 0);
}

function rank(f: ScanFile, next?: ScanFile): number {
  return IN_FLIGHT.has(f.stage) ? 0 : f === next ? 1 : FINISHED.has(f.stage) ? 2 : 3;
}

/** web W84: the canvas's line under the title, by state. */
export function lede(scan: Scan, finished: number): string {
  switch (scan.state) {
    case "queued": return "Waiting for the scan worker to pick this scan up.";
    case "running": return "We're scanning your files. You can leave this page; the scan keeps running.";
    case "pausing": return "Finishing the current file before pausing. This usually takes under a minute.";
    case "stopping": return "Finishing the current file, then stopping.";
    case "paused": return "The scan is paused. Nothing is lost. Resume when you're ready.";
    case "completed": return "Detection finished. Review the findings, then approve redaction.";
    case "stopped": return `This scan was stopped. ${finished.toLocaleString()} of ${scan.files_total.toLocaleString()} files scanned. Results for those files are ready to review.`;
    case "failed": return "The scan couldn't finish.";
    default: return "";
  }
}

function nowNote(scan: Scan): string {
  if (scan.state === "queued") return "Nothing yet: the scan is waiting in the queue.";
  if (scan.state === "paused") return "Nothing is being scanned while the scan is paused.";
  if (scan.state === "pausing") return "Finishing the current file before pausing.";
  if (scan.state === "stopping") return "Finishing the current file before stopping.";
  if (scan.state === "running") return "Starting the next file…";
  return "Nothing is being scanned.";
}

// PRD V7: the configuration used. web W84: one line per part as the canvas, Started By, and the
// full configuration in a dialog (read-only: a started scan's settings are fixed).
export function ConfigurationUsed({ scan, catalog, bytes }: { scan: Scan; catalog: Catalog | null; bytes?: number }) {
  const [full, setFull] = useState(false);
  const config = scan.config;
  const pack = catalog?.packs.find((p) => p.id === config.pack);
  const types = config.data_types ?? (catalog && config.pack ? packTypes(catalog, config.pack) : []);
  const packIds = new Set(pack?.data_type_ids ?? []);
  const chosen = new Set(types);
  const off = [...packIds].filter((t) => !chosen.has(t)).length;
  const on = [...chosen].filter((t) => !packIds.has(t)).length;
  const byCategory = catalog ? catalog.categories.map((c) => ({
    id: c.id, name: c.name, short: CATEGORY_SHORT[c.id] ?? c.name,
    types: catalog.data_types.filter((t) => t.category === c.id && chosen.has(t.id)),
  })).filter((c) => c.types.length > 0) : [];
  const styleOptions = optionsSummary(config.style_options);
  const overrides = Object.entries(config.type_styles ?? {});
  const nameOf = (id: string) => catalog?.data_types.find((t) => t.id === id)?.name ?? id;
  const mode = MODE_NAMES[config.mode ?? "balanced"];
  return (
    <section aria-labelledby="cfg-title" className="card section-pad">
      <h2 id="cfg-title" className="section-title">Configuration Used</h2>
      <dl className="cfg">
        <dt>Source</dt><dd>Upload · {scan.files_total} {scan.files_total === 1 ? "file" : "files"}{bytes ? ` (${formatBytes(bytes)})` : ""}</dd>
        <dt>Detection</dt>
        <dd>{pack?.label ?? config.pack ?? "Your own choice"} · {types.length} data {types.length === 1 ? "type" : "types"}
          {byCategory.length > 0 && ` (${byCategory.map((c) => `${c.short} ${c.types.length}`).join(", ")})`}
          {off + on > 0 && `; modified: ${off} off, ${on} on`}</dd>
        <dt>Confidence</dt><dd>{mode}</dd>
        <dt>Redaction</dt>
        <dd>{config.style ? `${STYLE_NAMES[config.style]} style` : "—"}{overrides.length > 0 && ` · ${overrides.length} ${overrides.length === 1 ? "override" : "overrides"}`}</dd>
        <dt>Started By</dt><dd>{scan.created_by}</dd>
      </dl>
      <div><Button variant="link" onClick={() => setFull(true)}>View Full Configuration</Button></div>
      <AccessibleDialog open={full} onClose={() => setFull(false)} title="Full Configuration"
        description="The settings this scan was started with. They can't be changed once the scan has started."
        footer={<Button variant="outline" data-autofocus onClick={() => setFull(false)}>Close</Button>}>
        <dl className="cfg">
          <dt>Starting point</dt><dd>{pack?.label ?? config.pack ?? "Your own choice"}</dd>
          <dt>Confidence</dt><dd>{mode}</dd>
          {byCategory.map((c) => (
            <Fragment key={c.id}><dt>{c.name}</dt><dd>{c.types.map((t) => t.name).join(", ")}</dd></Fragment>
          ))}
          <dt>Default style</dt><dd>{config.style ? STYLE_NAMES[config.style] : "—"}</dd>
          {styleOptions.length > 0 && (<><dt>Style options</dt><dd>{styleOptions.join("; ")}</dd></>)}
          {overrides.length > 0 && (<><dt>Overrides</dt>
            <dd>{overrides.map(([t, st]) => `${nameOf(t)}: ${STYLE_NAMES[st]}`).join("; ")}</dd></>)}
        </dl>
      </AccessibleDialog>
    </section>
  );
}
