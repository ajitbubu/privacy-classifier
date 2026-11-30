/**
 * Choose Data's source mode (web W87; the Original Design canvas's "A connected source"):
 * pick a connected source, see what it holds and whether it has a problem, and Scan Now.
 *
 * Presentation only (the user's choice: no change to connector logic, forms or saved sources).
 * A source scan reads what the source's own saved settings include: there is no scope to
 * narrow for one scan, and no per-scan "only what changed" switch (file sources already skip
 * files that haven't changed, with a full rescan now and then). Scan Now is an administrator's
 * (as on Sources); the run is followed on Running Scans. Names come masked from the API.
 */
import { Play, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { SourceView } from "../api/types";
import { useAnnounce } from "./Announcer";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { usePoll } from "../hooks/usePoll";
import { CONNECTORS } from "../pages/Sources";
import { useCan } from "../session/SessionGate";

const kindName = (kind: string) => CONNECTORS.find((c) => c.kind === kind)?.name ?? kind;
const STATUS: Record<SourceView["status"], { label: string; variant: "secondary" | "destructive" | "outline" }> = {
  ok: { label: "Connected", variant: "secondary" },
  failing: { label: "Needs attention", variant: "destructive" },
  never_run: { label: "Not scanned yet", variant: "outline" },
};

export function SourceMode({ initial }: { initial?: string }) {
  const navigate = useNavigate();
  const announce = useAnnounce();
  const admin = useCan()("admin");
  const { data, error } = usePoll(api.sources, null);
  const [kind, setKind] = useState<string | null>(null);
  const [picked, setPicked] = useState<string | null>(initial ?? null);
  const [starting, setStarting] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const sources = data?.sources ?? [];
  const kinds = [...new Set(sources.map((s) => s.kind))];
  const shown = sources.filter((s) => !kind || s.kind === kind);
  const source = sources.find((s) => s.name === picked) ?? null;
  const holds = usePoll(() => (source ? api.inventorySystem(source.name, {}) : Promise.resolve(null)), null, [source?.name]);
  const failing = source?.status === "failing";
  const canScan = source !== null && !failing && (source.saved_source || source.folder_source
    || (source.job_file && source.scheduler_running));

  async function scanNow(s: SourceView) {
    setStarting(true);
    setProblem(null);
    try {
      await (s.folder_source ? api.scanFolderSource(s.name)
        : s.saved_source ? api.scanSavedSource(s.name) : api.scanJobSource(s.name));
      announce(`Scan of ${s.name} requested.`);
      navigate("/scans");
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setProblem(`${copy.title} ${copy.fix}`.trim());
      setStarting(false);
    }
  }

  return (
    <>
      <section aria-labelledby="pick-title" className="card section-pad sm-pick">
        <div className="section-head">
          <h2 id="pick-title" className="section-title">Pick a Connected Source</h2>
          <p className="muted section-lede">A scan looks at one place at a time.</p>
        </div>
        {error && <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>}
        {data && sources.length === 0 && (
          <p className="muted" style={{ margin: 0 }}>No source is connected yet. <Link to="/sources">Connect a source</Link>,
            then come back here to scan it.</p>
        )}
        {kinds.length > 1 && (
          <div role="group" aria-label="Kind of source" className="sm-kinds">
            <button type="button" className="sample-pick" aria-pressed={kind === null} onClick={() => setKind(null)}>All</button>
            {kinds.map((k) => (
              <button key={k} type="button" className="sample-pick" aria-pressed={kind === k} onClick={() => setKind(k)}>{kindName(k)}</button>
            ))}
          </div>
        )}
        <ul className="sm-list" aria-label="Connected sources">
          {shown.map((s) => (
            <li key={s.name}>
              <button type="button" className="sm-source" aria-pressed={picked === s.name} onClick={() => setPicked(s.name)}>
                <span className="cell-stack">
                  <span className="cell-strong">{s.name}</span>
                  <span className="cell-sub">{kindName(s.kind)} · {s.assets_scanned.toLocaleString()} {s.assets_scanned === 1 ? "item" : "items"} read last time</span>
                </span>
                <Badge variant={STATUS[s.status].variant}>{STATUS[s.status].label}</Badge>
              </button>
            </li>
          ))}
        </ul>
      </section>

      {source && (
        <section aria-labelledby="scope-title" className="card section-pad sm-scope">
          <div className="section-head">
            <h2 id="scope-title" className="section-title">What a Scan of {source.name} Reads</h2>
            <p className="muted section-lede">Everything its saved settings include. The scope is part of the source's
              settings, so it can't be narrowed for one scan.</p>
          </div>
          {failing && (
            <div role="alert" className="banner banner-stop">
              <TriangleAlert aria-hidden="true" />
              <span><strong>{source.latest_run?.error_code ? errorCopy(source.latest_run.error_code).title : "Its last scan failed."}</strong>{" "}
                {source.latest_run?.error_code ? errorCopy(source.latest_run.error_code).fix : ""}</span>
              {admin && <Button variant="outline" as={Link} to="/sources">Reconnect</Button>}
            </div>
          )}
          {holds.data && holds.data.objects.length > 0 && (
            <div className="table-scroll">
              <Table aria-label={`What ${source.name} held at its last scan`}>
                <TableHeader><TableRow><TableHead className="cell-first">At its last scan</TableHead><TableHead className="cell-last">Kind</TableHead></TableRow></TableHeader>
                <TableBody>
                  {holds.data.objects.slice(0, 10).map((o) => (
                    <TableRow key={o.key}><TableCell className="cell-first">{o.name}</TableCell><TableCell className="cell-last">{o.object_type}</TableCell></TableRow>
                  ))}
                </TableBody>
              </Table>
              {holds.data.total > 10 && <p className="muted" style={{ margin: "8px 0 0" }}>and {(holds.data.total - 10).toLocaleString()} more</p>}
            </div>
          )}
          <p className="muted" style={{ margin: 0 }}>
            {source.schedule.full_rescan_every
              ? `Files that haven't changed since the last scan are skipped; every ${source.schedule.full_rescan_every}th scan reads them all again.`
              : "Each scan reads what its settings include."}
          </p>
        </section>
      )}

      <div className="card footer-bar">
        <span className="muted">{source ? <>We only read. Nothing in <strong>{source.name}</strong> is changed.</> : "Pick a source to scan."}
          {source && !admin && " Only an administrator can start a source scan."}</span>
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 12 }}>
          {problem && <span role="alert" className="inline-error">{problem}</span>}
          <Button variant="default" size="xl" disabled={!canScan || !admin || starting} onClick={() => source && void scanNow(source)}>
            <Play aria-hidden="true" />{starting ? "Asking…" : "Scan Now"}
          </Button>
        </div>
      </div>
    </>
  );
}
