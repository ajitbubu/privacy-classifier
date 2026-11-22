/**
 * Scans (RunningScans.dc.html, RunningScansEmpty.dc.html): every scan, how far
 * it has got, and Pause / Resume / Stop. Counts come from finished files only,
 * so they never go down while a scan runs (ui design 3A).
 */
import { CirclePause, CirclePlay, Plus, Square } from "lucide-react";
import { useMemo, useState } from "react";
import { RoleBanner, useCan } from "../session/SessionGate";
import { Link } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { Scan, ScanState } from "../api/types";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useAnnounce } from "../components/Announcer";
import { errorCopy } from "../copy/errors";
import { Button, EmptyState, Select, Table, TableBody, TableCell, TableHead, TableHeader,
         TableRow, TabsList, TabsTrigger } from "../ds";
import { formatDuration } from "../format";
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
  const filtered = visible.filter((s) => inPeriod(s) && (!startedBy || s.created_by === startedBy));
  const counts = Object.fromEntries(TABS.map((t) => [
    t.id, filtered.filter((s) => t.states.includes(s.state)).length])) as Record<Tab, number>;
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
          <p className="page-lede">See every scan, how far it has got, and pause or stop it.</p>
        </div>
        {canRun ? (
          <Button variant="default" size="xl" as={Link} to="/scans/new">
            <Plus aria-hidden="true" />New Scan
          </Button>
        ) : (
          <Button variant="default" size="xl" disabled><Plus aria-hidden="true" />New Scan</Button>
        )}
      </header>

      <RoleBanner need="reviewer" what="Starting, pausing or stopping a scan" />

      <TabsList variant="line" className="tabs44" aria-label="Scan lists">
        {TABS.map((t) => (
          <TabsTrigger key={t.id} active={tab === t.id} onSelect={() => setTab(t.id)}>
            {t.label} <span className="cnt">{counts[t.id]}</span>
          </TabsTrigger>
        ))}
      </TabsList>

      {error && !data && (
        <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>
      )}
      {actionError && <p role="alert" className="inline-error">{actionError}</p>}
      {data?.truncated && (
        <p className="page-lede">Showing the newest 200 scans. Older scans aren't listed here.</p>
      )}

      {rows.length === 0 && data ? (
        <section aria-label={`${TABS.find((t) => t.id === tab)!.label} scans`} className="card"
                 style={{ padding: "48px 24px", display: "flex", flexDirection: "column",
                          alignItems: "center", gap: 20 }}>
          <EmptyState title={EMPTY[tab].title} description={EMPTY[tab].description} />
          <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "center", gap: 12 }}>
            {tab === "active" && (
              <Button variant="outline" size="xl" onClick={() => setTab("completed")}>
                View Completed Scans
              </Button>
            )}
            {canRun && <Button variant="default" size="xl" as={Link} to="/scans/new">Start a New Scan</Button>}
          </div>
        </section>
      ) : (
        <section aria-labelledby="list-title" className="card"
                 style={{ padding: "20px 0 8px", display: "flex", flexDirection: "column", gap: 14 }}
                 aria-busy={!data}>
          <h2 id="list-title" className="sr-only">{TABS.find((t) => t.id === tab)!.label} scans</h2>
          <div role="group" aria-label="Filters"
               style={{ padding: "0 20px", display: "flex", flexWrap: "wrap",
                        alignItems: "flex-end", gap: 12 }}>
            <div className="field">
              <span id="f-user" className="field-label">Started by</span>
              <Select className="h44" size="lg" aria-labelledby="f-user" placeholder="Anyone"
                      value={startedBy} onValueChange={setStartedBy}
                      options={people.map((p) => ({ value: p, label: p }))} />
            </div>
            <div className="field">
              <span id="f-date" className="field-label">Started</span>
              <Select className="h44" size="lg" aria-labelledby="f-date" value={period}
                      onValueChange={setPeriod} options={PERIODS} />
            </div>
            <Button variant="ghost" className="h44"
                    onClick={() => { setStartedBy(undefined); setPeriod("7"); }}>
              Clear Filters
            </Button>
          </div>
          <Table aria-label={`${TABS.find((t) => t.id === tab)!.label} scans`}>
            <TableHeader>
              <TableRow>
                <TableHead style={{ paddingLeft: 20 }}>Scan</TableHead>
                <TableHead>State</TableHead>
                <TableHead>Progress</TableHead>
                <TableHead style={{ textAlign: "right" }}>Findings So Far</TableHead>
                <TableHead>Elapsed</TableHead>
                <TableHead>Time Left</TableHead>
                <TableHead>Started By</TableHead>
                <TableHead style={{ paddingRight: 20 }}>Controls</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {!data && (
                <TableRow><TableCell colSpan={8} style={{ paddingLeft: 20 }}>
                  <span className="muted">Loading scans…</span>
                </TableCell></TableRow>
              )}
              {rows.map((scan) => {
                const finished = scan.progress?.files_finished ?? 0;
                // PRD V2: row contents
                const pct = scan.files_total ? Math.round((finished / scan.files_total) * 100) : 0;
                const canStop = ["queued", "running", "pausing", "paused"].includes(scan.state);
                const stopLabel = scan.state === "queued" ? "Cancel" : "Stop";
                // PRD P3: active time, without pauses (web W5)
                const elapsed = scan.started_ms ? formatDuration(activeMs(scan, now)) : "—";
                return (
                  <TableRow key={scan.id}>
                    <TableCell style={{ paddingLeft: 20 }}>
                      <Link className="scan-name" to={scanLink(scan)}>{scan.name}</Link>
                      <span className="muted" style={{ display: "block", marginTop: 2, fontSize: 12 }}>
                        Upload · {scan.files_total} {scan.files_total === 1 ? "file" : "files"}
                      </span>
                    </TableCell>
                    <TableCell><ScanStateBadge state={displayState(scan, workerOk, now)} /></TableCell>
                    <TableCell>
                      <div style={{ display: "flex", alignItems: "center", gap: 10, minWidth: 160 }}>
                        <div className={`bar ${scan.state === "paused" ? "bar--paused" : ""}`}
                             role="progressbar" aria-label={`${scan.name} progress`}
                             aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
                          <div style={{ width: `${pct}%` }} />
                        </div>
                        <span className="num" style={{ minWidth: 36, textAlign: "right", fontWeight: 600 }}>
                          {pct}%
                        </span>
                      </div>
                    </TableCell>
                    <TableCell className="num" style={{ textAlign: "right" }}>
                      {(scan.progress?.findings ?? 0).toLocaleString()}
                    </TableCell>
                    <TableCell>{elapsed}</TableCell>
                    <TableCell style={{ whiteSpace: "normal", minWidth: 120 }}>{timeLeft(scan, finished, now)}</TableCell>
                    <TableCell>{scan.created_by}</TableCell>
                    <TableCell style={{ paddingRight: 20 }}>
                      <div role="group" aria-label={`Controls for ${scan.name}`}
                           style={{ display: "flex", gap: 6 }}>
                        {scan.state === "running" && (
                          <Button variant="outline" className="h44" aria-label={`Pause ${scan.name}`}
                                  disabled={!canRun} onClick={() => control(scan, "pause")}>
                            <CirclePause aria-hidden="true" />Pause
                          </Button>
                        )}
                        {scan.state === "paused" && (
                          <Button variant="default" className="h44" aria-label={`Resume ${scan.name}`}
                                  disabled={!canRun} onClick={() => control(scan, "resume")}>
                            <CirclePlay aria-hidden="true" />Resume
                          </Button>
                        )}
                        {canStop && (
                          <Button variant="destructive" className="h44"
                                  aria-label={`${stopLabel} ${scan.name}`}
                                  disabled={!canRun} onClick={() => setStopping(scan)}>
                            <Square aria-hidden="true" />{stopLabel}
                          </Button>
                        )}
                      </div>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
          {data && (
            <p className="table-note">
              Showing {rows.length} {rows.length === 1 ? "scan" : "scans"}. Each worker runs one
              scan at a time; others wait in the queue.
            </p>
          )}
        </section>
      )}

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
