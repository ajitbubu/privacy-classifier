/**
 * Running Scans (mockup 05 Running Scans; web W41; PRD V1-V5): every scan in one list, the
 * upload scans and the runs of sources (folder sources and scheduled jobs), how far each has
 * got, and Pause / Resume / Stop / Cancel. Counts come from finished files only, so they never
 * go down while a scan runs (ui design 3A).
 *
 * A source run is paused or stopped between files: the files read keep their results, and
 * those not reached keep their earlier state. Only a source the worker runs can be resumed
 * from here (it is asked for again, and goes on from the files not read); a job run from the
 * command line goes on at its next scheduled run.
 *
 * web W11 (PRD V5, V6, P7, S8): sorted by start time or time left; several scans selected and
 * paused, resumed or stopped together; refreshed every 2 seconds; a reviewer controls only the
 * scans they started, an admin any (K18), as the API enforces.
 */
import { CircleStop, Clock, Pause, Play, Plus, RotateCw, ScanSearch, X } from "lucide-react";
import { useState } from "react";
import { RoleBanner, useCan, useMayControl } from "../session/SessionGate";
import { Link } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { QueuedSource, Scan, ScanState, SourceRun } from "../api/types";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useAnnounce } from "../components/Announcer";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Checkbox, SearchField, Select, Table, TableBody, TableCell, TableHead,
         TableHeader, TableRow, TabsList, TabsTrigger, UserPill } from "../ds";
import { formatDateTime, formatDuration } from "../format";
import { aboutLeft, activeMs, leftMs, timeLeft } from "../status/time";
import { useHealth, WORKER_GRACE_MS } from "../hooks/useHealth";
import { usePoll } from "../hooks/usePoll";
import { ScanStateBadge, SCAN_STATES } from "../status/badges";
import { PageHeader } from "../components/PageHeader";

type Tab = "active" | "completed" | "stopped" | "failed";
type DisplayState = keyof typeof SCAN_STATES;
// PRD V1: tabs by state
const TABS: { id: Tab; label: string; states: ScanState[] }[] = [
  { id: "active", label: "Active", states: ["draft", "queued", "running", "pausing", "stopping", "paused"] },
  { id: "completed", label: "Completed", states: ["completed"] },
  { id: "stopped", label: "Stopped", states: ["stopped"] },
  { id: "failed", label: "Failed", states: ["failed"] },
];
const EMPTY: Record<Tab, { title: string; description: string }> = {
  active: { title: "No active scans",
            description: "When you start a scan, you can follow its progress and pause or stop it here." },
  completed: { title: "No completed scans", description: "Scans that finished show up here." },
  stopped: { title: "No stopped scans", description: "Scans you stopped show up here." },
  failed: { title: "No failed scans", description: "Scans that couldn't finish show up here." },
};
// PRD V5 (web W11): sort by start time or time left
const SORTS = [
  { value: "newest", label: "Newest first" }, { value: "oldest", label: "Oldest first" },
  { value: "left", label: "Least time left" },
];
const REFRESH_MS = 2000;  // PRD P7: changes reach the screen within 2 seconds
const PERIODS = [
  { value: "1", label: "Last 24 hours" }, { value: "7", label: "Last 7 days" },
  { value: "30", label: "Last 30 days" }, { value: "all", label: "Any time" },
];

export function scanLink(scan: Scan): string {
  if (scan.state === "draft") return `/scans/${scan.id}/configure`;
  if (scan.state === "completed" || scan.state === "stopped" || scan.state === "failed") {
    return `/scans/${scan.id}/results`;
  }
  return `/scans/${scan.id}`;
}

/** web W46: a finished source run's results: the Findings page narrowed to its source (a
 *  source's findings are its current ones across runs). null while it is still going. */
export function runLink(run: SourceRun): string | null {
  return runState(run).tab === "active" ? null
    : `/findings?scope=sources&source=${encodeURIComponent(run.source_id)}`;
}

const SOURCE_KINDS: Record<string, string> = {
  fs: "Folder", sql: "SQL database", db2i: "DB2 for i", s3: "Amazon S3", sftp: "SFTP",
  sharepoint: "SharePoint", gdrive: "Google Drive", salesforce: "Salesforce", mongodb: "MongoDB",
  onedrive: "OneDrive", m365mail: "Microsoft 365 Mail", spserver: "SharePoint Server",
  hubspot: "HubSpot",  // gap T97
  outreach: "Outreach",  // gap T98
  slack: "Slack",  // gap T99
  highspot: "Highspot",  // gap T100
  firebase: "Firebase",  // gap T101
  s4hana: "SAP S/4HANA",  // gap T102
  successfactors: "SAP SuccessFactors",  // gap T103
  sap_rfc: "SAP ECC / S/4 tables (RFC)",  // gap T105
};
const kindName = (kind: string) => SOURCE_KINDS[kind] ?? kind;

function sapTelemetryText(run: SourceRun): string | null {
  const metrics = run.sap_telemetry;
  if (!metrics) return null;
  const parts: string[] = [];
  if (metrics.http_requests != null) parts.push(`HTTP requests: ${metrics.http_requests}`);
  if (metrics.http_failures) parts.push(`HTTP failures: ${metrics.http_failures}`);
  if (metrics.throttled_retries) parts.push(`Throttle retries: ${metrics.throttled_retries}`);
  if (metrics.auth_renewals) parts.push(`Auth renewals: ${metrics.auth_renewals}`);
  if (metrics.cursor_expired_restarts) parts.push(`Cursor restarts: ${metrics.cursor_expired_restarts}`);
  if (metrics.provider_budget_wait_ms) {
    parts.push(`Provider wait: ${(metrics.provider_budget_wait_ms / 1000).toFixed(1)}s`);
  }
  if (metrics.throttle_retry_wait_ms) {
    parts.push(`Retry-After wait: ${(metrics.throttle_retry_wait_ms / 1000).toFixed(1)}s`);
  }
  if (metrics.provider_budget_deferrals) {
    parts.push(`Deferred waits: ${metrics.provider_budget_deferrals}`);
  }
  return parts.length ? parts.join(" · ") : null;
}

function sapAssetRateText(run: SourceRun, now: number): string | null {
  const isSap = ["s4hana", "successfactors", "sap_rfc", "hana"].includes(run.kind)
    || Boolean(run.sap_telemetry);
  const elapsed = (run.finished_ms ?? now) - run.started_ms;
  if (!isSap || !run.assets_done || elapsed <= 0) return null;
  return `Average run rate: ${(run.assets_done * 1000 / elapsed).toFixed(2)} objects/s`;
}

/** web W22: when a scheduled source runs, in words. Only `serve` repeats a job. */
export function scheduleText(schedule: { interval_minutes: number | null; hint: string | null;
                                         watch: boolean }): string {
  const every = schedule.interval_minutes;
  const base = schedule.hint ? schedule.hint
    : every == null ? "Run by hand or by your own scheduler"
    : every % 1440 === 0 ? `Every ${every / 1440 === 1 ? "day" : `${every / 1440} days`}`
    : every % 60 === 0 ? `Every ${every / 60 === 1 ? "hour" : `${every / 60} hours`}`
    : `Every ${every} minutes`;
  return schedule.watch ? `${base}, and as files change` : base;
}

export function displayState(scan: Scan, workerOk: boolean, now: number): DisplayState {
  if (scan.state === "queued" && !workerOk && now - scan.created_ms > WORKER_GRACE_MS) {
    return "waiting_for_worker";
  }
  return scan.state;
}

/** web W41: a source run's state as the badges name it, and the tab it is under. */
export function runState(run: SourceRun): { state: DisplayState; tab: Tab } {
  switch (run.status) {
    case "running":
      return { state: run.control === "pause" ? "pausing" : run.control === "stop" ? "stopping" : "running",
               tab: "active" };
    case "paused": return { state: "paused", tab: "active" };
    case "resumed": return { state: "queued", tab: "active" };  // waiting for the worker to go on
    case "stopped": return { state: "stopped", tab: "stopped" };
    case "completed": return { state: "completed", tab: "completed" };
    case "partial": return { state: "completed_with_exceptions", tab: "completed" };
    default: return { state: "failed", tab: "failed" };
  }
}

/** web W41: "About 12 min" once a file is done, from the run's pace so far. */
export function runTimeLeft(run: SourceRun, now: number): string {
  const done = run.assets_done ?? 0;
  const total = run.assets_total;
  if (!total) return "Listing files…";
  if (!done) return "Estimating…";
  return aboutLeft(runLeftMs(run, now)!);
}

/** web W11: a running source run's estimate in ms, once a file is done; null otherwise. */
function runLeftMs(run: SourceRun, now: number): number | null {
  const done = run.assets_done ?? 0;
  if (run.status !== "running" || !run.assets_total || !done) return null;
  return ((now - run.started_ms) / done) * (run.assets_total - done);
}

type Action = "pause" | "resume" | "stop";
/** web W11 (PRD V6): what can be done to a row now, by its state. */
export function rowActions(row: { scan?: Scan; run?: SourceRun }): Action[] {
  if (row.scan) {
    const st = row.scan.state;
    return [...(st === "running" ? ["pause" as const] : []), ...(st === "paused" ? ["resume" as const] : []),
            ...(["queued", "running", "pausing", "paused"].includes(st) ? ["stop" as const] : [])];
  }
  const run = row.run;
  if (!run) return [];
  const asked = run.status === "running" && run.control !== null;
  // web W92: a pause on its way can still become a stop, and a run whose worker is gone stops at
  // once; only a stop already on its way to a live worker is not offered again
  const stopOnItsWay = run.status === "running" && run.control === "stop" && !run.stale;
  return [...(run.status === "running" && run.resumable && !asked && !run.stale ? ["pause" as const] : []),
          ...(run.status === "paused" && run.resumable ? ["resume" as const] : []),
          ...(run.status === "paused" || (run.status === "running" && !stopOnItsWay) ? ["stop" as const] : [])];
}

/** web W92: a run that has ended, after which its source can be scanned again. */
const ENDED: SourceRun["status"][] = ["stopped", "completed", "partial", "failed", "abandoned", "superseded"];

/** web W84: the canvas's "Starts after 1 scan": upload scans the worker takes first (one at a time,
 *  oldest first). */
export function startsAfter(scan: Scan, scans: Scan[]): string {
  const ahead = scans.filter((s) => s.id !== scan.id && (["running", "pausing", "stopping"].includes(s.state)
    || (s.state === "queued" && s.created_ms < scan.created_ms))).length;
  return ahead === 0 ? "Starts next" : `Starts after ${ahead} ${ahead === 1 ? "scan" : "scans"}`;
}

type Row = {
  key: string; tab: Tab; name: string; link: string | null; sub: string; source: string;
  state: DisplayState; note: string | null; pct: number | null; findings: number | null;
  timeMain: string; timeSub: string; startedBy: string | null; startedMs: number;
  left: number | null;
  scan?: Scan; run?: SourceRun; queued?: QueuedSource;
};

export function RunningScans() {
  const announce = useAnnounce();
  const { data, error, refresh } = usePoll(api.listScans, REFRESH_MS);
  const [period, setPeriod] = useState("7");
  const runs = usePoll(() => api.sourceRuns(period === "all" ? 3650 : Number(period)), REFRESH_MS, [period]);
  const health = useHealth();
  // PRD S8
  const canAct = useCan()("reviewer");
  const canScanSources = useCan()("admin");  // web W92: Scan Again is a saved source's Scan Now
  const mayControl = useMayControl();  // web W11 (K18): whose scans this person may control
  const [sort, setSort] = useState("newest");
  const [selected, setSelected] = useState<Set<string>>(() => new Set());
  const [bulkStop, setBulkStop] = useState(false);
  const [tab, setTab] = useState<Tab>("active");
  const [startedBy, setStartedBy] = useState<string | undefined>();
  const [search, setSearch] = useState("");
  const [stateFilter, setStateFilter] = useState<string | undefined>();
  const [sourceFilter, setSourceFilter] = useState<string | undefined>();
  const catalog = usePoll(api.catalog, null);
  const packLabel = (id: string | undefined) =>
    id === "EVERYTHING" ? "Everything" : catalog.data?.packs.find((p) => p.id === id)?.label;
  const [stopping, setStopping] = useState<Scan | null>(null);
  const [stoppingRun, setStoppingRun] = useState<SourceRun | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const now = Date.now();
  const workerOk = health.data?.worker === "ok";
  // PRD V5: filters (user and date)
  const inPeriod = (ms: number) => period === "all" || now - ms <= Number(period) * 86_400_000;
  // A draft whose files were deleted (Cancel on Upload) is gone for the user.
  const scans = (data?.scans ?? []).filter((s) => !(s.state === "draft" && s.files_state !== "present"));

  // The source the worker is scanning now: what a queued source waits for (one at a time)
  const going = (runs.data?.runs ?? []).find((r) => r.status === "running")?.source;
  const all: Row[] = [
    ...scans.map((scan): Row => {
      const finished = scan.progress?.files_finished ?? 0;
      const done = ["completed", "stopped", "failed"].includes(scan.state);
      // PRD P3: active time, without pauses (web W5)
      const took = scan.started_ms ? formatDuration(activeMs(scan, now)) : null;
      const pack = scan.config?.pack ? packLabel(scan.config.pack) ?? scan.config.pack : null;
      return {
        key: `scan:${scan.id}`, tab: TABS.find((t) => t.states.includes(scan.state))?.id ?? "active",
        name: scan.name, link: scanLink(scan),
        sub: [`Upload`, `${scan.files_total.toLocaleString()} ${scan.files_total === 1 ? "file" : "files"}`, pack]
          .filter(Boolean).join(" · "),
        source: "upload", state: displayState(scan, workerOk, now),
        note: scan.state === "failed" && scan.error_code ? errorCopy(scan.error_code).title : null,
        pct: scan.progress?.percent ?? 0,  // web W98: as the scan's page reads
        findings: scan.state === "queued" || scan.state === "draft" ? null : scan.progress?.findings ?? 0,
        timeMain: done && scan.finished_ms ? formatDateTime(scan.finished_ms)
          : scan.state === "queued" ? (took ? timeLeft(scan, finished, now) : startsAfter(scan, scans))
          : scan.state === "paused" ? "Paused" : timeLeft(scan, finished, now),
        timeSub: done ? (took ? `Took ${took.charAt(0).toLowerCase() + took.slice(1)}` : "")
          : took ? `${took} elapsed` : "Not started",
        startedBy: scan.created_by, startedMs: scan.created_ms, scan,
        left: leftMs(scan, finished, now),
      };
    }),
    ...(runs.data?.runs ?? []).map((run): Row => {
      const { state, tab: under } = runState(run);
      const total = run.assets_total;
      const ended = run.finished_ms ?? now;
      const elapsed = formatDuration(ended - run.started_ms);
      return {
        key: `run:${run.id}`, tab: under, name: run.source, link: runLink(run),
        sub: [kindName(run.kind), total != null ? `${total.toLocaleString()} ${total === 1 ? "file" : "files"}` : null,
          sapAssetRateText(run, now), sapTelemetryText(run)]
          .filter(Boolean).join(" · "),
        source: run.kind, state,
        note: run.stale ? "The worker is not running this scan; Stop ends it"  // web W92
          : run.reason === "uploads_first" && run.status === "paused" ? "Gave way to an upload; goes on after it"
          // sap R18: a run stopped for a reason (its source deleted or revoked) says why, as a
          // failed run does; one a person stopped has no code
          : (under === "failed" || under === "stopped") && run.error_code ? errorCopy(run.error_code).title : null,
        pct: total ? Math.round(((run.assets_done ?? 0) / total) * 100) : 0,
        findings: run.findings_found,
        timeMain: run.stale ? "Not running" : run.status === "running" ? runTimeLeft(run, now)
          : run.status === "paused" ? "Paused" : run.status === "resumed" ? "Goes on next"
          : run.finished_ms ? formatDateTime(run.finished_ms) : "—",
        timeSub: run.status === "running" || run.status === "paused" ? `${elapsed} elapsed`
          : run.status === "resumed" ? "From the files not yet read"
          : `Took ${elapsed.charAt(0).toLowerCase() + elapsed.slice(1)}`,
        startedBy: run.started_by, startedMs: run.started_ms, run, left: runLeftMs(run, now),
      };
    }),
    // web W48: sources asked to scan that wait for the worker, under Active, saying for what
    ...(runs.data?.queued ?? []).map((q): Row => ({
      key: `queued:${q.source}`, tab: "active", name: q.source, link: null, sub: kindName(q.kind),
      source: q.kind, state: "queued",
      note: going ? `Waits for ${going} to finish` : "Starts when the worker is free",
      pct: null, findings: null, timeMain: "Waiting in the queue", timeSub: `Asked ${formatDateTime(q.requested_ms)}`,
      startedBy: q.requested_by, startedMs: q.requested_ms, left: null, queued: q,
    })),
  ];

  const people = [...new Set(all.map((r) => r.startedBy).filter((p): p is string => Boolean(p)))].sort();
  const term = search.trim().toLowerCase();
  const filtered = all.filter((r) => inPeriod(r.startedMs)
    && (!startedBy || r.startedBy === startedBy) && (!sourceFilter || r.source === sourceFilter)
    && (!term || r.name.toLowerCase().includes(term)));
  const counts = Object.fromEntries(TABS.map((t) => [
    t.id, filtered.filter((r) => r.tab === t.id).length])) as Record<Tab, number>;
  const inTab = filtered.filter((r) => r.tab === tab);
  const rows = inTab.filter((r) => !stateFilter || r.state === stateFilter)
    .sort((a, b) => sort === "oldest" ? a.startedMs - b.startedMs
      : sort === "left" ? (a.left ?? Infinity) - (b.left ?? Infinity) || b.startedMs - a.startedMs
      : b.startedMs - a.startedMs);
  // web W11 (PRD V6): the rows a person may act on, and those chosen among them
  const actionable = rows.filter((r) => rowActions(r).length > 0 && mayControl(r.startedBy));
  const chosen = actionable.filter((r) => selected.has(r.key));
  const able = (action: Action) => chosen.filter((r) => rowActions(r).includes(action));
  const statesHere = [...new Set(inTab.map((r) => r.state))];
  const sourcesSeen = [...new Set(all.map((r) => r.source))];
  const narrowed = Boolean(term || stateFilter || sourceFilter || startedBy || period !== "7");
  const clearFilters = () => {
    setStartedBy(undefined); setPeriod("7"); setSearch(""); setStateFilter(undefined); setSourceFilter(undefined);
  };
  const chooseTab = (next: Tab) => { setTab(next); setStateFilter(undefined); setSelected(new Set()); };
  const pick = (key: string, on: boolean) => setSelected((now) => {
    const next = new Set(now);
    if (on) next.add(key); else next.delete(key);
    return next;
  });

  // web W11 (PRD V6): one action on every chosen row that allows it, one after another; what
  // happened is said once, and what failed is named
  async function bulk(action: Action) {
    setActionError(null);
    const targets = able(action);
    const failed: string[] = [];
    for (const row of targets) {
      try {
        if (row.scan) await api.control(row.scan.id, action);
        else if (row.run) await api.controlSourceRun(row.run.id, action);
      } catch (caught) {
        failed.push(`${row.name}: ${errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error").title}`);
      }
    }
    const verb = { pause: "Pausing", resume: "Resumed", stop: "Stopping" }[action];
    const ok = targets.length - failed.length;
    announce(`${verb} ${ok} ${ok === 1 ? "scan" : "scans"}${failed.length ? `; ${failed.length} not changed` : ""}`);
    if (failed.length) setActionError(`Not changed: ${failed.join("; ")}`);
    setSelected(new Set());
    await Promise.all([refresh(), runs.refresh()]);
  }

  // PRD V3: controls on each row
  async function control(scan: Scan, action: "pause" | "resume" | "stop") {
    setActionError(null);
    try {
      const after = await api.control(scan.id, action);
      // Say what happened: a queued scan is cancelled and a paused one stops at once; only a
      // running one is still stopping (review of PR #9).
      announce(action === "stop"
        ? { stopped: scan.state === "queued" ? "Scan cancelled" : "Scan stopped" }[after.state as string]
          ?? "Scan stopping"
        : { pause: "Scan pausing", resume: "Scan resumed" }[action]);
      await refresh();
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setActionError(`${copy.title} ${copy.fix}`);
    }
  }

  // web W41: a source run's controls
  async function controlRun(run: SourceRun, action: "pause" | "resume" | "stop") {
    setActionError(null);
    try {
      const after = await api.controlSourceRun(run.id, action);
      announce({ pause_requested: "Pausing after the file in hand", stop_requested: "Stopping after the file in hand",
                 stopped: "Scan stopped", resumed: "Scan resumed" }[after.state] ?? "Done");
      await runs.refresh();
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setActionError(`${copy.title} ${copy.fix}`);
    }
  }

  // web W92: take a queued source out of the queue
  async function cancelQueued(queued: QueuedSource) {
    setActionError(null);
    try {
      await api.cancelSavedSourceScan(queued.source);
      announce(`${queued.source} taken out of the queue`);
      await runs.refresh();
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setActionError(`${copy.title} ${copy.fix}`);
    }
  }

  // web W92: Scan Again on a run that ended: the saved source's Scan Now
  async function scanAgain(run: SourceRun) {
    setActionError(null);
    try {
      await api.scanSavedSource(run.source);
      announce(`Scan of ${run.source} asked for`);
      await runs.refresh();
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setActionError(`${copy.title} ${copy.fix}`);
    }
  }

  // web W92: sources with a run going or a request waiting are not offered Scan Again
  const busySources = new Set([
    ...(runs.data?.queued ?? []).map((q) => q.source),
    ...(runs.data?.runs ?? []).filter((r) => ["running", "paused", "resumed"].includes(r.status)).map((r) => r.source),
  ]);

  const controls = (row: Row) => {
    const { scan, run, queued } = row;
    // web W11 (K18): a reviewer controls only the scans they started
    const mine = mayControl(row.startedBy);
    const canRun = canAct && mine;
    if (scan) {
      const canStop = ["queued", "running", "pausing", "paused"].includes(scan.state);
      const stopLabel = scan.state === "queued" ? "Cancel" : "Stop";
      return (
        <>
          {scan.state === "running" && (
            <Button variant="outline" aria-label={`Pause ${scan.name}`} disabled={!canRun}
                    onClick={() => control(scan, "pause")}><Pause aria-hidden="true" />Pause</Button>
          )}
          {scan.state === "paused" && (
            <Button variant="outline" aria-label={`Resume ${scan.name}`} disabled={!canRun}
                    onClick={() => control(scan, "resume")}><Play aria-hidden="true" />Resume</Button>
          )}
          {canStop && (
            <Button variant="outline" aria-label={`${stopLabel} ${scan.name}`} disabled={!canRun}
                    onClick={() => setStopping(scan)}>
              <CircleStop aria-hidden="true" className="sc-stop" />
              {stopLabel}
            </Button>
          )}
          {scan.state === "draft" && (  // web W98: a scan set up but never started goes on from where it was
            <Button variant="outline" as={Link} to={scanLink(scan)} aria-label={`Continue Setup: ${scan.name}`}>
              Continue Setup
            </Button>
          )}
          {["completed", "stopped", "failed"].includes(scan.state) && (
            <Button variant="outline" as={Link} to={scanLink(scan)} aria-label={`View Results: ${scan.name}`}>
              View Results
            </Button>
          )}
        </>
      );
    }
    if (queued) {  // web W92
      return (
        <Button variant="outline" aria-label={`Cancel ${queued.source}`} disabled={!canRun}
                onClick={() => cancelQueued(queued)}><X aria-hidden="true" />Cancel</Button>
      );
    }
    if (!run) return null;
    const actions = rowActions(row);
    return (
      <>
        {actions.includes("pause") && (
          <Button variant="outline" aria-label={`Pause ${run.source}`} disabled={!canRun}
                  onClick={() => controlRun(run, "pause")}><Pause aria-hidden="true" />Pause</Button>
        )}
        {actions.includes("resume") && (
          <Button variant="outline" aria-label={`Resume ${run.source}`} disabled={!canRun}
                  onClick={() => controlRun(run, "resume")}><Play aria-hidden="true" />Resume</Button>
        )}
        {actions.includes("stop") && (
          <Button variant="outline" aria-label={`Stop ${run.source}`} disabled={!canRun}
                  onClick={() => setStoppingRun(run)}><CircleStop aria-hidden="true" className="sc-stop" />Stop</Button>
        )}
        {ENDED.includes(run.status) && run.resumable && canScanSources && !busySources.has(run.source) && (
          <Button variant="outline" aria-label={`Scan Again ${run.source}`}
                  onClick={() => scanAgain(run)}><RotateCw aria-hidden="true" />Scan Again</Button>
        )}
        {runLink(run) && (
          <Button variant="outline" as={Link} to={runLink(run)!} aria-label={`View Results: ${run.source}`}>
            View Results
          </Button>
        )}
      </>
    );
  };

  const loading = !data || !runs.data;
  const picking = !loading && actionable.length > 0;  // web W106: no empty select column
  return (
    <>
      <PageHeader title="Running Scans" meta="See every scan, how far it has got, and pause, resume or stop it."
        actions={<div className="header-actions">
          {canAct ? (
            <Button variant="default" as={Link} to="/scans/new"><Plus aria-hidden="true" />New Scan</Button>
          ) : (
            <Button variant="default" disabled><Plus aria-hidden="true" />New Scan</Button>
          )}
        </div>} />

      <RoleBanner need="reviewer" what="Starting, pausing or stopping a scan" />

      {error && !data && (
        <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>
      )}
      {runs.error && !runs.data && (
        <p role="alert" className="inline-error">{errorCopy(runs.error.code).title}</p>
      )}
      {actionError && <p role="alert" className="inline-error">{actionError}</p>}
      {(data?.truncated || runs.data?.truncated) && (
        <p className="page-lede">Showing the newest 200 scans of each kind. Older ones aren't listed here.</p>
      )}

      {/* Mockup 05: one panel, its tabs, filters and list together. */}
      <section aria-labelledby="list-title" className="card sc-panel" aria-busy={loading}>
        <h2 id="list-title" className="sr-only">{TABS.find((t) => t.id === tab)!.label} scans</h2>
        <div className="sc-tabs">
          <TabsList variant="line" className="tabs44" aria-label="Scan lists">
            {TABS.map((t) => (
              <TabsTrigger key={t.id} active={tab === t.id} onSelect={() => chooseTab(t.id)}>
                {t.label}{" "}{/* web W98: no count until the lists have loaded (a "0" read as none) */}
                {!loading && <Badge variant={tab === t.id ? (t.id === "failed" ? "destructive" : "default") : "secondary"}>{counts[t.id]}</Badge>}
              </TabsTrigger>
            ))}
          </TabsList>
        </div>
        <div role="group" aria-label="Filters" className="sc-filters">
          <SearchField aria-label="Search scans" placeholder="Search scans" value={search} className="sc-search"
                       onChange={(e: { target: HTMLInputElement }) => setSearch(e.target.value)} />
          <Select size="lg" aria-label="State" value={stateFilter ?? "all"}
                  onValueChange={(v: string) => setStateFilter(v === "all" ? undefined : v)}
                  options={[{ value: "all", label: "All states" },
                            ...statesHere.map((st) => ({ value: st, label: SCAN_STATES[st].label }))]} />
          <Select size="lg" aria-label="Source" value={sourceFilter ?? "all"}
                  onValueChange={(v: string) => setSourceFilter(v === "all" ? undefined : v)}
                  options={[{ value: "all", label: "All sources" },
                            ...sourcesSeen.map((k) => ({ value: k, label: k === "upload" ? "Uploads" : kindName(k) }))]} />
          <Select size="lg" aria-label="Started by" value={startedBy ?? "anyone"}
                  onValueChange={(v: string) => setStartedBy(v === "anyone" ? undefined : v)}
                  options={[{ value: "anyone", label: "Anyone" }, ...people.map((p) => ({ value: p, label: p }))]} />
          <Select size="lg" aria-label="Started" value={period} onValueChange={setPeriod} options={PERIODS} />
          <Select size="lg" aria-label="Sort" value={sort} onValueChange={setSort} options={SORTS} />
          {/* web W84: always there, as the canvas; off while nothing is narrowed */}
          <Button variant="ghost" className="h44" disabled={!narrowed} onClick={clearFilters}>Clear Filters</Button>
        </div>
        {/* web W11 (PRD V6): act on several scans at once */}
        {chosen.length > 0 && (
          <div role="group" aria-label="Selected scans" className="sc-bulk">
            <span className="num"><strong>{chosen.length}</strong> selected</span>
            {able("pause").length > 0 && <Button variant="outline" onClick={() => void bulk("pause")}>
              <Pause aria-hidden="true" />Pause {able("pause").length}</Button>}
            {able("resume").length > 0 && <Button variant="outline" onClick={() => void bulk("resume")}>
              <Play aria-hidden="true" />Resume {able("resume").length}</Button>}
            {able("stop").length > 0 && <Button variant="outline" onClick={() => setBulkStop(true)}>
              <CircleStop aria-hidden="true" className="sc-stop" />Stop {able("stop").length}</Button>}
            <Button variant="ghost" onClick={() => setSelected(new Set())}>Clear Selection</Button>
          </div>
        )}
        {rows.length === 0 && !loading ? (
          narrowed ? (
            <div className="sc-empty">
              <p className="fd-empty-title">No scans match these filters</p>
              <p className="fd-empty-text">Change the search, state, source, person or period, or clear them.</p>
              <Button variant="outline" onClick={clearFilters}>Clear Filters</Button>
            </div>
          ) : (
            <div className="sc-empty">
              <span className="sc-empty-icon" aria-hidden="true"><ScanSearch /></span>
              <p className="fd-empty-title">{EMPTY[tab].title}</p>
              <p className="fd-empty-text">{EMPTY[tab].description}</p>
              {canAct && <Button variant="default" as={Link} to="/scans/new">Start a New Scan</Button>}
            </div>
          )
        ) : (
          <div className="table-scroll">
            <Table aria-label={`${TABS.find((t) => t.id === tab)!.label} scans`}>
              <TableHeader>
                <TableRow>
                  {/* web W106 (canvas 05): the select column only when a scan here can be selected */}
                  {picking && (
                    <TableHead className="sc-pick">
                      <Checkbox aria-label="Select every scan you can control"
                                checked={chosen.length > 0 && chosen.length === actionable.length}
                                indeterminate={chosen.length > 0 && chosen.length < actionable.length}
                                onCheckedChange={(on: boolean) => setSelected(new Set(on ? actionable.map((r) => r.key) : []))} />
                    </TableHead>
                  )}
                  <TableHead className="cell-first">Scan</TableHead>
                  <TableHead>State</TableHead>
                  <TableHead>Progress</TableHead>
                  <TableHead className="num">Findings So Far</TableHead>
                  <TableHead>Time</TableHead>
                  <TableHead>Started By</TableHead>
                  <TableHead className="cell-last"><span className="sr-only">Actions</span></TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {loading && (
                  <TableRow><TableCell colSpan={picking ? 8 : 7} className="cell-first"><span className="muted">Loading scans…</span></TableCell></TableRow>
                )}
                {!loading && rows.map((row) => (
                  <TableRow key={row.key}>
                    {picking && (
                      <TableCell className="sc-pick">
                        {actionable.includes(row) && (
                          <Checkbox aria-label={`Select ${row.name}`} checked={selected.has(row.key)}
                                    onCheckedChange={(on: boolean) => pick(row.key, on)} />
                        )}
                      </TableCell>
                    )}
                    <TableCell className="cell-first">
                      <span className="cell-stack">
                        {row.link ? <Link className="scan-name" to={row.link}>{row.name}</Link>
                          : <span className="scan-name">{row.name}</span>}
                        <span className="cell-sub">{row.sub}</span>
                      </span>
                    </TableCell>
                    <TableCell>
                      <span className="cell-stack sc-state">
                        <ScanStateBadge state={row.state} />
                        {row.note && <span className="sc-problem">{row.note}</span>}
                      </span>
                    </TableCell>
                    <TableCell>
                      <div className="sc-progress">
                        <div className={`bar bar--${row.state}`} role="progressbar" aria-label={`${row.name} progress`}
                             aria-valuenow={row.pct ?? 0} aria-valuemin={0} aria-valuemax={100}>
                          <div style={{ width: `${row.pct ?? 0}%` }} />
                        </div>
                        <span className="num sc-pct">{row.pct ?? 0}%</span>
                      </div>
                    </TableCell>
                    <TableCell className="num">{row.findings == null ? "—" : row.findings.toLocaleString()}</TableCell>
                    <TableCell className="sc-time">
                      <span className="cell-stack">
                        <span className="sc-time-main">{row.timeMain}</span>
                        {row.timeSub && <span className="cell-sub">{row.timeSub}</span>}
                      </span>
                    </TableCell>
                    <TableCell>
                      {row.startedBy ? (
                        <span className="sc-person">
                          <UserPill name={row.startedBy} />
                        </span>
                      ) : (
                        <span className="sc-person muted"><Clock aria-hidden="true" className="sc-sched" />Schedule</span>
                      )}
                    </TableCell>
                    <TableCell className="cell-last">
                      <div role="group" aria-label={`Controls for ${row.name}`} className="sc-controls">
                        {controls(row)}
                      </div>
                      {canAct && !mayControl(row.startedBy) && rowActions(row).length > 0 && (
                        <span className="cell-sub">Only {row.startedBy ?? "an administrator"}{row.startedBy ? " or an administrator" : ""} can change it</span>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
        {!loading && rows.length > 0 && (
          <p className="table-note">
            Showing {rows.length} {rows.length === 1 ? "scan" : "scans"}.
            {tab === "active" ? " Each worker runs one scan at a time; others wait in the queue, and uploads go first." : ""}
          </p>
        )}
      </section>

      <AccessibleDialog
        open={bulkStop} onClose={() => setBulkStop(false)}
        title={`Stop ${able("stop").length} ${able("stop").length === 1 ? "scan" : "scans"}?`}
        description={"Each running scan finishes the file in hand first, then stops; a paused one stops at once " +
          "and a queued one is cancelled. Files read so far keep their results; the others aren't scanned, " +
          "and you can scan them later with the same settings."}
        footer={<>
          <Button variant="outline" data-autofocus onClick={() => setBulkStop(false)}>Keep Scanning</Button>
          <Button variant="destructive" onClick={() => { setBulkStop(false); void bulk("stop"); }}>Stop Scans</Button>
        </>} />
      <StopDialog row scan={stopping} onClose={() => setStopping(null)}
                  onConfirm={async (scan) => { setStopping(null); await control(scan, "stop"); }} />
      <AccessibleDialog
        open={stoppingRun !== null} onClose={() => setStoppingRun(null)}
        title={`Stop this scan of ${stoppingRun?.source ?? "the source"}?`}
        description={stoppingRun?.stale
          // web W92: no worker is left to finish a file, so the stop is at once
          ? "No worker is running this scan, so it stops at once. Files read so far keep their results; " +
            "nothing that wasn't reached is taken to be gone."
          : "The file in hand is finished first. Files read so far keep their results; the " +
            "rest aren't read this time, and nothing that wasn't reached is taken to be gone."}
        footer={
          <>
            <Button variant="outline" data-autofocus onClick={() => setStoppingRun(null)}>Keep Scanning</Button>
            <Button variant="destructive" onClick={async () => {
              const run = stoppingRun; setStoppingRun(null); if (run) await controlRun(run, "stop");
            }}>Stop Scan</Button>
          </>
        }
      />
    </>
  );
}

// PRD S4: Stop asks for confirmation
export function StopDialog({ scan, onClose, onConfirm, currentFile, notStarted, row }: {
  scan: Scan | null; onClose: () => void; onConfirm: (scan: Scan) => void; currentFile?: string;
  /** web W84: files not yet started, when the page knows them (the canvas's "The other 688 files") */
  notStarted?: number;
  /** web W84: from a row of the list: the canvas's short "Stop {name}?" dialog */
  row?: boolean;
}) {
  const kept = scan?.progress?.files_finished ?? 0;
  const queued = scan?.state === "queued";
  const remaining = scan ? scan.files_total - kept : 0;
  // web K3 (PRD S4): the file in hand is finished first; only files not yet started are left.
  const inHand = scan?.state === "paused" ? null : (currentFile ?? "the file in progress");
  const files = (n: number) => `${n} ${n === 1 ? "file" : "files"}`;
  if (row) {
    return (
      <AccessibleDialog
        open={scan !== null} onClose={onClose} icon={<CircleStop />}
        title={`${queued ? "Cancel" : "Stop"} ${scan?.name ?? "this scan"}?`}
        description={queued
          ? "This scan hasn't started. It will be removed from the queue; you can start it again later."
          : "We'll finish the file in progress, then stop. You keep results for the files already scanned, and nothing is redacted until you approve it."}
        footer={<>
          <Button variant="outline" data-autofocus onClick={onClose}>{queued ? "Keep in Queue" : "Keep Scanning"}</Button>
          <Button variant="destructive" onClick={() => scan && onConfirm(scan)}>{queued ? "Cancel Scan" : "Stop Scan"}</Button>
        </>} />
    );
  }
  // web W72: the canvas's dialog: an icon, a title-case title, one line, then what happens as points
  return (
    <AccessibleDialog
      open={scan !== null} onClose={onClose} icon={<CircleStop />}
      title={queued ? "Cancel This Scan?" : "Stop This Scan?"}
      description={queued
        ? "This scan hasn't started. Nothing has been scanned yet; the uploaded files stay until you delete them or they expire."
        : inHand ? `We'll finish ${inHand}, then stop.` : "The scan is paused; stopping ends it here."}
      footer={
        <>
          <Button variant="outline" data-autofocus onClick={onClose}>
            {queued ? "Keep in Queue" : "Keep Scanning"}
          </Button>
          <Button variant="destructive" onClick={() => scan && onConfirm(scan)}>
            {queued ? "Cancel Scan" : "Stop Scan"}
          </Button>
        </>
      }
    >
      {!queued && (
        <ul className="ad-points">
          <li>You keep results for the <strong>{files(kept)}</strong> already scanned.</li>
          {notStarted !== 0 && (
          <li>{inHand ? <>The other <strong>{notStarted !== undefined ? files(notStarted) : "files not yet started"}</strong></>
            : <>The <strong>{files(remaining)}</strong></>}
            {" "}won't be scanned. You can scan them later with the same settings.</li>
          )}
          <li>Nothing is redacted until you approve it.</li>
        </ul>
      )}
    </AccessibleDialog>
  );
}
