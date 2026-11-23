/**
 * Scans (RunningScans.dc.html, RunningScansEmpty.dc.html; canvas "AI Data Discovery",
 * 03 Scans): every scan, the pack it follows, how far it has got, and Pause / Resume /
 * Stop; then the scheduled sources and when they run. Counts come from finished files only,
 * so they never go down while a scan runs (ui design 3A).
 */
import { CircleStop, Pause, Play, Plus } from "lucide-react";
import { useMemo, useState } from "react";
import { RoleBanner, useCan } from "../session/SessionGate";
import { Link } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { Scan, ScanState } from "../api/types";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useAnnounce } from "../components/Announcer";
import { ScoreTile } from "../components/ScoreTile";
import { errorCopy } from "../copy/errors";
import { Badge, Button, SearchField, Select, Table, TableBody, TableCell, TableHead,
         TableHeader, TableRow, TabsList, TabsTrigger } from "../ds";
import { formatDateTime, formatDuration } from "../format";
import { activeMs, timeLeft } from "../status/time";
import { useHealth, WORKER_GRACE_MS } from "../hooks/useHealth";
import { usePoll } from "../hooks/usePoll";
import { ScanStateBadge, SCAN_STATES } from "../status/badges";

type Tab = "active" | "completed" | "stopped" | "failed";
// PRD V1: tabs by state
const TABS: { id: Tab; label: string; states: ScanState[] }[] = [
  { id: "active", label: "Active", states: ["draft", "queued", "running", "pausing", "stopping", "paused"] },
  { id: "completed", label: "Completed", states: ["completed"] },
  { id: "stopped", label: "Stopped", states: ["stopped"] },
  { id: "failed", label: "Failed", states: ["failed"] },
];
const EMPTY: Record<Tab, { title: string; description: string }> = {
  active: { title: "No active scans", description: "Scans that are running, paused or waiting " +
            "in the queue show up here. Finished scans are under Completed." },
  completed: { title: "No completed scans", description: "Scans that finished show up here." },
  stopped: { title: "No stopped scans", description: "Scans you stopped show up here." },
  failed: { title: "No failed scans", description: "Scans that couldn't finish show up here." },
};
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

const MONTH_MS = 30 * 86_400_000;
const WEEK_MS = 7 * 86_400_000;

/** web W39: completed scans per week, oldest first; the last entry is the 7 days up to now.
 * A finish stamped ahead of this browser's clock counts in this week, as the tile counts it. */
export function finishedByWeek(scans: Scan[], now: number, weeks = 8): number[] {
  const counts = Array.from({ length: weeks }, () => 0);
  for (const s of scans) {
    if (s.state !== "completed" || !s.finished_ms) continue;
    const back = Math.max(0, Math.floor((now - s.finished_ms) / WEEK_MS));
    if (back < weeks) counts[weeks - 1 - back] += 1;
  }
  return counts;
}
const SOURCE_KINDS: Record<string, string> = {
  fs: "File share", sql: "SQL database", db2i: "DB2 for i", s3: "Amazon S3", sftp: "SFTP",
  sharepoint: "SharePoint",
};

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

export function displayState(scan: Scan, workerOk: boolean, now: number):
    keyof typeof SCAN_STATES {
  if (scan.state === "queued" && !workerOk && now - scan.created_ms > WORKER_GRACE_MS) {
    return "waiting_for_worker";
  }
  return scan.state;
}


export function RunningScans() {
  const announce = useAnnounce();
  const { data, error, refresh } = usePoll(api.listScans, 3000);
  const health = useHealth();
  // PRD S8
  const canRun = useCan()("reviewer");
  const [tab, setTab] = useState<Tab>("active");
  const [startedBy, setStartedBy] = useState<string | undefined>();
  const [period, setPeriod] = useState("7");
  const [search, setSearch] = useState("");
  const [pack, setPack] = useState<string | undefined>();
  const catalog = usePoll(api.catalog, null);
  const sources = usePoll(api.sources, 30_000);
  const packLabel = (id: string | undefined) =>
    id === "EVERYTHING" ? "Everything" : catalog.data?.packs.find((p) => p.id === id)?.label;
  const [stopping, setStopping] = useState<Scan | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const now = Date.now();
  const scans = data?.scans ?? [];
  const workerOk = health.data?.worker === "ok";
  const people = [...new Set(scans.map((s) => s.created_by))].sort();
  // PRD V5: filters (user and date)
  const inPeriod = (s: Scan) => period === "all" ||
    now - s.created_ms <= Number(period) * 86_400_000;
  // A draft whose files were deleted (Cancel on Upload) is gone for the user.
  const visible = scans.filter((s) => !(s.state === "draft" && s.files_state !== "present"));
  const term = search.trim().toLowerCase();
  const filtered = visible.filter((s) => inPeriod(s) && (!startedBy || s.created_by === startedBy)
    && (!pack || s.config?.pack === pack) && (!term || s.name.toLowerCase().includes(term)));
  // Canvas 03 Scans: totals over every scan, whatever the filters.
  const totals = {
    running: visible.filter((s) => ["running", "pausing", "stopping"].includes(s.state)).length,
    waiting: visible.filter((s) => ["paused", "queued"].includes(s.state)).length,
    finished: visible.filter((s) => s.state === "completed" && s.finished_ms && now - s.finished_ms <= MONTH_MS).length,
    failed: visible.filter((s) => s.state === "failed").length,
  };
  const weekly = finishedByWeek(visible, now);
  const weeklyMax = Math.max(...weekly, 1);
  const packsUsed = [...new Set(visible.map((s) => s.config?.pack).filter((p): p is string => Boolean(p)))];
  const counts = Object.fromEntries(TABS.map((t) => [
    t.id, filtered.filter((s) => t.states.includes(s.state)).length])) as Record<Tab, number>;
  const narrowed = Boolean(term || pack || startedBy || period !== "7");
  const clearFilters = () => { setStartedBy(undefined); setPeriod("7"); setSearch(""); setPack(undefined); };
  const rows = useMemo(() => {
    const states = TABS.find((t) => t.id === tab)!.states;
    return filtered.filter((s) => states.includes(s.state));
  }, [filtered, tab]);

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

  return (
    <>
      <header className="page-header">
        <div className="page-header-text">
          <h1 className="page-title">Scans</h1>
          <p className="page-lede">Every scan, the pack it follows, and how far it has got. Pause, resume or stop any of them.</p>
        </div>
        <div className="header-actions">
          <Button variant="outline" as={Link} to="/sources">Add a Source</Button>
          {canRun ? (
            <Button variant="default" as={Link} to="/scans/new"><Plus aria-hidden="true" />New Scan</Button>
          ) : (
            <Button variant="default" disabled><Plus aria-hidden="true" />New Scan</Button>
          )}
        </div>
      </header>

      <RoleBanner need="reviewer" what="Starting, pausing or stopping a scan" />

      <section aria-label="Scan totals" className="kpis" aria-busy={!data}>
        <ScoreTile label="Running Now" value={data ? totals.running : "—"}
                   hint={<span className="kpi-hint">one at a time per worker</span>} />
        <ScoreTile label="Paused or Queued" value={data ? totals.waiting : "—"}
                   hint={<span className="kpi-hint">waiting to go on</span>} />
        <ScoreTile label="Finished This Month" value={data ? totals.finished : "—"} tone="muted"
                   trend={data ? weekly : undefined} trendLabel="Line: finished by week, last 8 weeks"
                   hint={<span className="kpi-hint">last 30 days</span>} />
        <ScoreTile label="Failed" value={data ? totals.failed : "—"}
                   hint={<span className={totals.failed ? "kpi-hint kpi-hint--bad" : "kpi-hint"}>{totals.failed ? "see the Failed tab" : "none"}</span>} />
      </section>

      {error && !data && (
        <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>
      )}
      {actionError && <p role="alert" className="inline-error">{actionError}</p>}
      {data?.truncated && (
        <p className="page-lede">Showing the newest 200 scans. Older scans aren't listed here.</p>
      )}

      {/* Canvas 03 Scans: one panel, its tabs, filters and list together. */}
      <section aria-labelledby="list-title" className="card sc-panel" aria-busy={!data}>
        <h2 id="list-title" className="sr-only">{TABS.find((t) => t.id === tab)!.label} scans</h2>
        <div className="sc-tabs">
          <TabsList variant="line" className="tabs44" aria-label="Scan lists">
            {TABS.map((t) => (
              <TabsTrigger key={t.id} active={tab === t.id} onSelect={() => setTab(t.id)}>
                {t.label} <Badge variant={tab === t.id ? (t.id === "failed" ? "destructive" : "default") : "secondary"}>{counts[t.id]}</Badge>
              </TabsTrigger>
            ))}
          </TabsList>
        </div>
        <div role="group" aria-label="Filters" className="sc-filters">
          <SearchField aria-label="Search scans" placeholder="Search scans" value={search} className="sc-search"
                       onChange={(e: { target: HTMLInputElement }) => setSearch(e.target.value)} />
          <Select size="lg" aria-label="Pack" value={pack ?? "all"}
                  onValueChange={(v: string) => setPack(v === "all" ? undefined : v)}
                  options={[{ value: "all", label: "All packs" },
                            ...packsUsed.map((p) => ({ value: p, label: packLabel(p) ?? p }))]} />
          <Select size="lg" aria-label="Started by" value={startedBy ?? "anyone"}
                  onValueChange={(v: string) => setStartedBy(v === "anyone" ? undefined : v)}
                  options={[{ value: "anyone", label: "Anyone" }, ...people.map((p) => ({ value: p, label: p }))]} />
          <Select size="lg" aria-label="Started" value={period} onValueChange={setPeriod} options={PERIODS} />
        </div>
        {rows.length === 0 && data ? (
          narrowed ? (
            <div className="sc-empty">
              <p className="fd-empty-title">No scans match these filters</p>
              <p className="fd-empty-text">Change the search, pack, person or period, or clear them.</p>
              <Button variant="outline" onClick={clearFilters}>Clear Filters</Button>
            </div>
          ) : (
            <div className="sc-empty">
              <p className="fd-empty-title">{EMPTY[tab].title}</p>
              <p className="fd-empty-text">{EMPTY[tab].description}</p>
              <div className="header-actions">
                {tab === "active" && <Button variant="outline" onClick={() => setTab("completed")}>View Completed Scans</Button>}
                {canRun && <Button variant="default" as={Link} to="/scans/new">Start a New Scan</Button>}
              </div>
            </div>
          )
        ) : (
          <div className="table-scroll">
            <Table aria-label={`${TABS.find((t) => t.id === tab)!.label} scans`}>
              <TableHeader>
                <TableRow>
                  <TableHead className="cell-first">Scan</TableHead>
                  <TableHead>Pack</TableHead>
                  <TableHead>State</TableHead>
                  <TableHead>Progress</TableHead>
                  <TableHead className="num">Findings So Far</TableHead>
                  <TableHead>Time</TableHead>
                  <TableHead className="cell-last"><span className="sr-only">Actions</span></TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {!data && (
                  <TableRow><TableCell colSpan={7} className="cell-first"><span className="muted">Loading scans…</span></TableCell></TableRow>
                )}
                {rows.map((scan) => {
                  const finished = scan.progress?.files_finished ?? 0;
                  // PRD V2: row contents
                  const pct = scan.files_total ? Math.round((finished / scan.files_total) * 100) : 0;
                  const canStop = ["queued", "running", "pausing", "paused"].includes(scan.state);
                  const stopLabel = scan.state === "queued" ? "Cancel" : "Stop";
                  const done = ["completed", "stopped", "failed"].includes(scan.state);
                  // PRD P3: active time, without pauses (web W5)
                  const took = scan.started_ms ? formatDuration(activeMs(scan, now)) : null;
                  const problem = scan.state === "failed" && scan.error_code ? errorCopy(scan.error_code) : null;
                  return (
                    <TableRow key={scan.id}>
                      <TableCell className="cell-first">
                        <span className="cell-stack">
                          <Link className="scan-name" to={scanLink(scan)}>{scan.name}</Link>
                          <span className="cell-sub">Upload · {scan.files_total} {scan.files_total === 1 ? "file" : "files"}</span>
                          <span className="cell-sub">Started by {scan.created_by}</span>
                        </span>
                      </TableCell>
                      <TableCell>
                        {scan.config?.pack ? <span className="reg">{packLabel(scan.config.pack) ?? scan.config.pack}</span>
                          : scan.config?.data_types?.length ? <span className="cell-sub">Chosen data types</span>
                          : <span className="cell-sub">—</span>}
                      </TableCell>
                      <TableCell>
                        <span className="cell-stack sc-state">
                          <ScanStateBadge state={displayState(scan, workerOk, now)} />
                          {problem && <span className="sc-problem">{problem.title}</span>}
                        </span>
                      </TableCell>
                      <TableCell>
                        <div className="sc-progress">
                          <div className={`bar bar--${scan.state}`} role="progressbar" aria-label={`${scan.name} progress`}
                               aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
                            <div style={{ width: `${pct}%` }} />
                          </div>
                          <span className="num sc-pct">{pct}%</span>
                        </div>
                      </TableCell>
                      <TableCell className="num">{(scan.progress?.findings ?? 0).toLocaleString()}</TableCell>
                      <TableCell className="sc-time">
                        {done && scan.finished_ms ? (
                          <span className="cell-stack">
                            <span className="sc-time-main">{formatDateTime(scan.finished_ms)}</span>
                            {took && <span className="cell-sub">Took {took.charAt(0).toLowerCase() + took.slice(1)}</span>}
                          </span>
                        ) : (
                          <span className="cell-stack">
                            <span className="sc-time-main">{timeLeft(scan, finished, now)}</span>
                            <span className="cell-sub">{took ? `${took} elapsed` : "Not started"}</span>
                          </span>
                        )}
                      </TableCell>
                      <TableCell className="cell-last">
                        <div role="group" aria-label={`Controls for ${scan.name}`} className="sc-controls">
                          {scan.state === "running" && (
                            <Button variant="outline" aria-label={`Pause ${scan.name}`}
                                    disabled={!canRun} onClick={() => control(scan, "pause")}>
                              <Pause aria-hidden="true" />Pause
                            </Button>
                          )}
                          {scan.state === "paused" && (
                            <Button variant="outline" aria-label={`Resume ${scan.name}`}
                                    disabled={!canRun} onClick={() => control(scan, "resume")}>
                              <Play aria-hidden="true" />Resume
                            </Button>
                          )}
                          {canStop && (
                            <Button variant="outline" aria-label={`${stopLabel} ${scan.name}`}
                                    disabled={!canRun} onClick={() => setStopping(scan)}>
                              <CircleStop aria-hidden="true" className="sc-stop" />{stopLabel}
                            </Button>
                          )}
                          {done && (
                            <Button variant="outline" as={Link} to={scanLink(scan)} aria-label={`View Results: ${scan.name}`}>
                              View Results
                            </Button>
                          )}
                        </div>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
        )}
        {data && rows.length > 0 && (
          <p className="table-note">
            Showing {rows.length} {rows.length === 1 ? "scan" : "scans"}.
            {tab === "active" ? " Each worker runs one scan at a time; others wait in the queue." : ""}
          </p>
        )}
      </section>

      <div className="score-grid">
      {/* web W39: scans finished by week, beside the scheduled scans */}
      <section aria-labelledby="weekly-title" className="card section-pad">
        <div>
          <h2 id="weekly-title" className="section-title">Scans Finished by Week</h2>
          <p className="page-lede">Upload scans completed in each of the last 8 weeks; the last bar is this week.</p>
        </div>
        {/* Drawn only once the list has loaded: before that, or after a failed load, there are no zeros to show. */}
        {data && (
          <div className="week-bars" role="img"
               aria-label={`Scans finished by week, oldest first: ${weekly.join(", ")}`}>
            {weekly.map((n, i) => (
              <span key={i} className={i === weekly.length - 1 ? "week-col week-col--now" : "week-col"}>
                <span className="week-n num" aria-hidden="true">{n}</span>
                <span className="week-bar" style={{ height: `${(n / weeklyMax) * 100}%` }} />
              </span>
            ))}
          </div>
        )}
      </section>
      <section aria-labelledby="sched-title" className="card section-pad">
        <div className="section-bar">
          <div>
            <h2 id="sched-title" className="section-title">Scheduled Scans</h2>
            <p className="page-lede">Each connected source is scanned by its job. When it runs is set in the job file; <code>privacy-scan serve</code> runs it on its interval.</p>
          </div>
        </div>
        {sources.error && !sources.data && <p role="alert" className="inline-error">{errorCopy(sources.error.code).title}</p>}
        {sources.data && sources.data.sources.length === 0 && (
          <p className="page-lede">No source is scheduled yet. A job file names a source and when to scan it (docs/runbooks).</p>
        )}
        <ul className="sched-list">
          {sources.data?.sources.map((src) => (
            <li key={src.id} className="sched-row">
              <span className="cell-strong">{src.name} <span className="cell-sub">· {SOURCE_KINDS[src.kind] ?? src.kind}</span></span>
              <span className="sched-when">
                {scheduleText(src.schedule)} ·{" "}
                {src.status === "never_run" ? "Not run yet"
                  : src.status === "failing" ? <span className="kpi-hint--bad">Last run failed {formatDateTime(src.latest_run!.started_ms)}</span>
                  : `Last run ${formatDateTime(src.latest_run!.started_ms)}`}
                {src.next_run_ms ? ` · next ${formatDateTime(src.next_run_ms)}` : ""}
              </span>
              <span className="regs">
                {src.packs.slice(0, 4).map((p) => <span key={p} className="reg">{p}</span>)}
                {src.packs.length > 4 && <span className="cell-sub">+{src.packs.length - 4} more</span>}
              </span>
            </li>
          ))}
        </ul>
      </section>
      </div>

      <StopDialog scan={stopping} onClose={() => setStopping(null)}
                  onConfirm={async (scan) => { setStopping(null); await control(scan, "stop"); }} />
    </>
  );
}

// PRD S4: Stop asks for confirmation
export function StopDialog({ scan, onClose, onConfirm, currentFile }: {
  scan: Scan | null; onClose: () => void; onConfirm: (scan: Scan) => void; currentFile?: string;
}) {
  const kept = scan?.progress?.files_finished ?? 0;
  const queued = scan?.state === "queued";
  const remaining = scan ? scan.files_total - kept : 0;
  // web K3 (PRD S4): the file in hand is finished first; only files not yet started are left.
  const inHand = scan?.state === "paused" ? null : (currentFile ?? "the file in progress");
  const affected = inHand
    ? `We'll finish ${inHand}, then stop. Files not yet scanned won't be scanned; you can scan ` +
      "them later with the same settings."
    : `The ${remaining} ${remaining === 1 ? "file" : "files"} not yet scanned won't be scanned; you ` +
      "can scan them later with the same settings.";
  return (
    <AccessibleDialog
      open={scan !== null} onClose={onClose}
      title={queued ? "Cancel this scan?" : "Stop this scan?"}
      description={queued
        ? "Nothing has been scanned yet. The uploaded files stay until you delete them or they expire."
        : `${affected} ${kept} completed ` +
          `${kept === 1 ? "file keeps its" : "files keep their"} results. Nothing is redacted until ` +
          "you approve it."}
      footer={
        <>
          <Button variant="outline" data-autofocus onClick={onClose}>
            {queued ? "Keep Scan" : "Keep Scanning"}
          </Button>
          <Button variant="destructive" onClick={() => scan && onConfirm(scan)}>
            {queued ? "Cancel Scan" : "Stop Scan"}
          </Button>
        </>
      }
    />
  );
}
