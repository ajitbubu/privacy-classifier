/**
 * Overview (canvas "AI Data Discovery", 01 Overview; web W26, PRD V4): where sensitive data
 * lives and how much of it is protected, from one read of /v1/overview.
 *
 * Two kinds of count, never added together (web K15): uploads count items, each redacted,
 * not redacted or awaiting; connected sources count values (one per value and location),
 * which a scan never changes in place. Every figure says which it is. Zero found is never
 * shown as safe: the tiles stay neutral and the copy says what was read.
 *
 * web W72 (the canvas's 00a Overview): the design system's stat cards with icons, Needs Your
 * Attention in four columns, the weekly chart beside the categories, risk hotspots beside the
 * active scans, then Policies in Use: the packs whose data types were found, as tiles. The
 * period is a select (4, 8 or 12 weeks). The canvas's sample hints this app does not record
 * (files this week, unique values, source runs in Active Scans, pack regions) are left out.
 */
import { Database, EyeOff, Plus, Search, ShieldAlert, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type { AttentionItem, InventorySystem, Overview as OverviewData, RedactionOverview, Risk } from "../api/types";
import { CATEGORY_LABELS, CATEGORY_SHORT } from "../categories";
import { CountTile, redactedShare } from "../components/CountTile";
import { niceMax, WeeklyBarChart, WeeklyLegend } from "../components/WeeklyBarChart";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Select, StatCard, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { usePoll } from "../hooks/usePoll";
import { useCan, useSession } from "../session/SessionGate";
import { ScanStateBadge } from "../status/badges";
import { STYLE_NAMES } from "../styleSamples";
import { CoverageCell, kindOf, LastScanned, RiskCell, TypeChips } from "./inventoryParts";
import { NeedsAction } from "./Inventory";
import { PageHeader } from "../components/PageHeader";

const format = (n: number) => n.toLocaleString("en-US");
const PERIODS = ["4", "8", "12"];
// web K16
const RISK: Record<Risk, { label: string; variant: "destructive" | "warning" | "secondary" }> = {
  high: { label: "High", variant: "destructive" },
  medium: { label: "Medium", variant: "warning" },
  low: { label: "Low", variant: "secondary" },
};
const SOURCE_KINDS: Record<string, string> = {
  upload: "Upload", fs: "File share", sql: "SQL database", db2i: "DB2 for i", s3: "Amazon S3",
  sftp: "SFTP", sharepoint: "SharePoint", onedrive: "OneDrive", m365mail: "Microsoft 365 Mail",
  spserver: "SharePoint Server",
};

export function greeting(hour: number): string {
  return hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
}

const plural = (n: number, one: string, many = `${one}s`) => `${format(n)} ${n === 1 ? one : many}`;

/** One card per thing to do, in words a person can act on. */
export function attentionCopy(item: AttentionItem): { title: string; fix: string; cta: string;
                                                      to?: string } {
  switch (item.kind) {
    case "awaiting_review":
      return { title: `${plural(item.count, "item")} awaiting review`,
               fix: item.scans === 1
                 ? `${item.scan_name} needs a decision before these are redacted.`
                 : `In ${plural(item.scans, "scan")}. ${item.scan_name} has the most.`,
               cta: "Review", to: `/scans/${item.scan_id}/results` };
    case "source_failed": {
      const copy = item.error_code ? errorCopy(item.error_code) : null;
      return { title: `${item.source_name} couldn't be scanned`,
               fix: copy ? `${copy.title} ${copy.fix}` : "Its latest run failed. Run it again with privacy-scan.",
               cta: "Fix", to: "/sources" };
    }
    case "scan_failed":
      return { title: `${item.scan_name} failed`, fix: "See which files failed, then scan again.",
               cta: "View", to: `/scans/${item.scan_id}/results` };
    case "secrets":
      return { title: "Passwords or secrets found",
               fix: [item.items ? `${plural(item.items, "item")} in uploads not redacted` : "",
                     item.values ? `${plural(item.values, "value")} in connected sources` : ""]
                 .filter(Boolean).join(", ") + ". Review them and rotate them.",
               cta: "Review",
               to: `/findings?${item.items ? "" : "scope=sources&"}category=cred` };
  }
}

function percent(finished: number, total: number): number {
  return total > 0 ? Math.round((finished / total) * 100) : 0;
}

export function Overview() {
  const [weeks, setWeeks] = useState("8");
  const { data, error } = usePoll(() => api.overview(Number(weeks)), 30_000, [weeks]);
  // web W75 (the canvas's S1 Overview): the riskiest systems and the redaction styles used, real
  const inventory = usePoll(() => api.inventory({}), 60_000, []);
  const redaction = usePoll(api.redaction, 60_000, []);
  const actor = useSession().session?.actor;
  const canRun = useCan()("reviewer");
  const uploads = data?.uploads;
  const bars = (data?.weeks ?? []).map((w, i) => ({ label: `W${i + 1}`, found: w.found, redacted: w.redacted }));
  const open = uploads ? uploads.found - uploads.redacted : 0;

  return (
    <>
      <PageHeader title="Overview"
        crumbs={<span className="breadcrumb">Sentinel › Overview</span>}
        meta={actor ? `${greeting(new Date().getHours())}, ${actor}. Posture and where sensitive data sits across your uploads and sources.` : undefined}
        actions={<div className="header-actions">
          <Select size="lg" value={weeks} aria-label="Period for the weekly chart"
                  options={PERIODS.map((n) => ({ value: n, label: `Last ${n} weeks` }))}
                  onValueChange={(value: string) => setWeeks(value)} />
          {canRun ? (
            <Button variant="default" as={Link} to="/scans/new"><Plus aria-hidden="true" />New Scan</Button>
          ) : (
            <Button variant="default" disabled><Plus aria-hidden="true" />New Scan</Button>
          )}
        </div>} />

      {error && !data && <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>}
      {data?.truncated && (
        <p className="page-lede">Counting the newest 500 upload scans. Older scans aren't included.</p>
      )}

      <section aria-label="Key numbers" className="kpis" aria-busy={!data}>
        <StatCard label="Sources Connected" value={data ? format(data.sources.connected) : "—"} tone="sky"
                  icon={<Database aria-hidden="true" />}
                  hint={data && (data.sources.failing
                    ? <span className="kpi-hint kpi-hint--bad">{plural(data.sources.failing, "needs", "need")} attention</span>
                    : <span className="kpi-hint">Scheduled scan jobs</span>)} />
        <StatCard label="High-Risk Systems" tone="red" icon={<ShieldAlert aria-hidden="true" />}
                  value={inventory.data ? format(inventory.data.counts.high_risk) : "—"}
                  hint={inventory.data && <span className="kpi-hint">of {plural(inventory.data.counts.systems, "system")} in the Data Catalog</span>} />
        <StatCard label="Found in Uploads" tone="violet" icon={<Search aria-hidden="true" />}
                  value={uploads ? format(uploads.found) : "—"}
                  hint={data && <span className="kpi-hint">items · {plural(data.sources.values, "value")} in sources, counted apart · {format(data.uploads.files)} files</span>} />
        <StatCard label="Redacted" tone="blue" icon={<EyeOff aria-hidden="true" />}
                  value={uploads ? redactedShare(uploads.found, uploads.redacted) : "—"}
                  hint={uploads && <span className="kpi-hint">{plural(uploads.redacted, "item")} in uploads</span>} />
      </section>

      {data && (
        <section aria-labelledby="att-title" className="card section-pad ov-attention">
          <div className="section-bar section-bar--center">
            <h2 id="att-title" className="section-title">Needs Your Attention</h2>
            {data.attention.length > 0 && <Badge variant="destructive">{data.attention.length}</Badge>}
          </div>
          {data.attention.length === 0 ? (
            <p className="page-lede">No reviews, failures or secrets are waiting.</p>
          ) : (
            <ul className="ov-attention-list">
              {data.attention.map((item, i) => {
                const copy = attentionCopy(item);
                const body = (
                  <>
                    <span className={`ov-icon ov-icon--${item.tone}`} aria-hidden="true"><TriangleAlert /></span>
                    <span className="ov-attention-text">
                      <span className="ov-attention-title">{copy.title}</span>
                      <span className="ov-attention-fix">{copy.fix}</span>
                    </span>
                    {copy.to && <span className="ov-attention-cta">{copy.cta}</span>}
                  </>
                );
                return (
                  <li key={i}>
                    {copy.to ? <Link className="row-link ov-attention-item" to={copy.to}>{body}</Link>
                      : <div className="row-link ov-attention-item">{body}</div>}
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      )}

      <div className="ov-row">
        <section aria-labelledby="trend-title" className="card section-pad ov-wide">
          <div className="section-bar">
            <div>
              <h2 id="trend-title" className="section-title">Found and Redacted, by Week</h2>
              <p className="page-lede">Items in uploads, last {weeks} weeks.</p>
            </div>
            <WeeklyLegend />
          </div>
          {data && <WeeklyBarChart weeks={bars} max={niceMax(bars)} />}
        </section>
        <section aria-labelledby="cat-title" className="card section-pad ov-cats ov-narrow">
          <div>
            <h2 id="cat-title" className="section-title">Sensitive Data by Category</h2>
            <p className="page-lede">Items in uploads. Light bar is everything found; solid bar is what's redacted.</p>
          </div>
          {data?.categories.map((c) => (
            <CountTile key={c.id} label={CATEGORY_LABELS[c.id]} category={c.id} found={c.found} redacted={c.redacted} />
          ))}
          {uploads && (
            <p className="num ov-total">
              Total: {format(uploads.redacted)} of {format(uploads.found)} redacted. {format(open)} still need action.
            </p>
          )}
        </section>

      </div>

      <div className="ov-row">
        <section aria-labelledby="hot-title" className="card ov-table-card ov-narrow">
          <div className="section-bar section-bar--center section-pad-x">
            <div>
              <h2 id="hot-title" className="section-title">Risk Hotspots</h2>
              <p className="page-lede">Uploads and sources with the most sensitive data not redacted.</p>
            </div>
            <Button variant="link" as={Link} to="/findings">View All</Button>
          </div>
          {data && data.hotspots.length === 0 ? (
            <p className="page-lede section-pad-x">Nothing found is waiting to be redacted.</p>
          ) : (
            <div className="table-scroll">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="cell-first">Upload or Source</TableHead>
                    <TableHead className="num">Not Redacted</TableHead>
                    <TableHead>Top Category</TableHead>
                    <TableHead className="cell-last">Risk</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data?.hotspots.map((h) => (
                    <TableRow key={`${h.kind}:${h.id}`}>
                      <TableCell className="cell-first">
                        <span className="cell-stack">
                          {h.kind === "upload"
                            ? <Link className="scan-name" to={`/scans/${h.id}/results`}>{h.name}</Link>
                            : <Link className="scan-name" to={`/findings?scope=sources&source=${encodeURIComponent(h.id)}`}>{h.name}</Link>}
                          <span className="cell-sub">{SOURCE_KINDS[h.source_kind] ?? h.source_kind}</span>
                        </span>
                      </TableCell>
                      <TableCell className="num">
                        <strong>{format(h.unredacted)}</strong> <span className="cell-sub">{h.unit}</span>
                      </TableCell>
                      <TableCell>
                        {h.top_category && (
                          <span className={`cchip cchip--${h.top_category}`}>
                            <span className="cchip-dot" aria-hidden="true" />{CATEGORY_SHORT[h.top_category]}
                          </span>
                        )}
                      </TableCell>
                      <TableCell className="cell-last"><Badge variant={RISK[h.risk].variant}>{RISK[h.risk].label}</Badge></TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </section>

        <section aria-labelledby="act-title" className="card section-pad ov-active ov-wide">
          <div className="section-bar section-bar--center">
            <h2 id="act-title" className="section-title">Active Scans</h2>
            <Button variant="link" as={Link} to="/scans">
              View All{data && data.active_scans.count > 0 ? ` ${data.active_scans.count}` : ""}
            </Button>
          </div>
          {data && data.active_scans.count === 0 && <p className="page-lede">No scan is running, paused or queued.</p>}
          {data?.active_scans.scans.map((s) => {
            const pct = percent(s.files_finished, s.files_total);
            return (
              <Link key={s.id} className="row-link ov-scan" to={`/scans/${s.id}`}>
                <span className="cell-stack ov-scan-name">
                  <span className="cell-strong">{s.name}</span>
                  <span className="cell-sub">Upload · {plural(s.files_total, "file")}</span>
                </span>
                <ScanStateBadge state={s.state} />
                <span className="ov-progress">
                  <span role="progressbar" aria-label={`${s.name} progress`} aria-valuenow={pct}
                        aria-valuemin={0} aria-valuemax={100} className={`ov-bar ov-bar--${s.state}`}>
                    <span style={{ width: `${pct}%` }} />
                  </span>
                  <span className="num ov-pct">{pct}%</span>
                </span>
              </Link>
            );
          })}
        </section>
      </div>

      <div className="ov-row">
        <StyleMix data={redaction.data} />
        <Assets systems={inventory.data?.systems ?? null} />
      </div>

      <section aria-labelledby="reg-title" className="card section-pad">
        <div>
          <h2 id="reg-title" className="section-title">Policies in Use</h2>
          <p className="page-lede">Regulation packs whose data types your scans found. A pack names data types; it doesn't establish that the regulation applies.</p>
        </div>
        {data && (data.regulations.some((g) => g.upload_scans + g.sources > 0) ? (
          <ul className="ov-regs">
            {data.regulations.filter((g) => g.upload_scans + g.sources > 0).map((g) => (
              <li key={g.id} className="ov-reg">
                <span className="cell-stack">
                  <span className="cell-strong">{g.label}</span>
                  <span className="cell-sub">{g.found > 0 ? `${redactedShare(g.found, g.redacted)} of upload items redacted` : "No upload items"}</span>
                </span>
                <Badge variant="accent">{plural(g.upload_scans, "upload")} · {plural(g.sources, "source")}</Badge>
              </li>
            ))}
          </ul>
        ) : <p className="page-lede">No pack's data types have been found yet.</p>)}
        <div><Button variant="link" as={Link} to="/policies">Manage Policies</Button></div>
      </section>
    </>
  );
}

/** web W75 (the canvas's "Protection technique mix"): how often each redaction style was used on
 *  upload items (GET /v1/redaction styles). Styles the app writes; nothing anonymized. */
function StyleMix({ data }: { data: RedactionOverview | null }) {
  const byStyle = new Map<string, number>();
  for (const c of data?.styles ?? []) for (const s of c.by_style) byStyle.set(s.style, (byStyle.get(s.style) ?? 0) + s.items);
  const rows = [...byStyle.entries()].sort((a, b) => b[1] - a[1]);
  const total = rows.reduce((n, [, v]) => n + v, 0);
  return (
    <section aria-labelledby="mix-title" className="card section-pad ov-narrow">
      <div>
        <h2 id="mix-title" className="section-title">Redaction Style Mix</h2>
        <p className="page-lede">{total ? `${format(total)} upload items redacted, by style.` : "Upload items redacted, by style."}</p>
      </div>
      {!data ? <p className="muted" aria-busy="true">Loading…</p> : total === 0 ? (
        <p className="page-lede">Nothing redacted yet.</p>
      ) : (
        <ul className="ov-mix">
          {rows.map(([style, items], i) => (
            <li key={style}>
              <span className={`ov-mix-sw ov-mix-sw--${i % 5}`} aria-hidden="true" />
              <span>{STYLE_NAMES[style as keyof typeof STYLE_NAMES] ?? style}</span>
              <span className="ov-mix-bar" aria-hidden="true"><span className={`ov-mix-sw--${i % 5}`} style={{ width: `${(items / total) * 100}%` }} /></span>
              <b className="num">{format(items)}</b>
              <span className="num cell-sub">{((items / total) * 100).toFixed(1)}%</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** web W75 (the canvas's "Assets" and "Top riskiest assets"): the scheduled sources' systems, risk
 *  first, as the Data Catalog lists them; values in sources, never added to upload items. */
function Assets({ systems }: { systems: InventorySystem[] | null }) {
  const shown = (systems ?? []).filter((s) => s.state === "scanned").slice(0, 8);
  return (
    <section aria-labelledby="assets-title" className="card ov-table-card ov-wide">
      <div className="section-bar section-bar--center section-pad-x">
        <div>
          <h2 id="assets-title" className="section-title">Riskiest Systems</h2>
          <p className="page-lede">Scheduled sources, highest risk first. Values need action until a reviewer decides them.</p>
        </div>
        <Button variant="link" as={Link} to="/inventory">Open Data Catalog</Button>
      </div>
      {systems === null ? <p className="muted section-pad-x" aria-busy="true">Loading…</p> : shown.length === 0 ? (
        <p className="page-lede section-pad-x">No source scanned yet. Nothing here doesn't mean you hold no personal data.</p>
      ) : (
        <div className="table-scroll">
          <Table aria-labelledby="assets-title">
            <TableHeader><TableRow>
              <TableHead className="cell-first">System</TableHead><TableHead>Owner</TableHead><TableHead>Data Types</TableHead>
              <TableHead className="num">Needs Action</TableHead><TableHead>Risk</TableHead><TableHead>Coverage</TableHead>
              <TableHead className="cell-last">Last Scan</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {shown.map((s) => (
                <TableRow key={s.name}>
                  <TableCell className="cell-first">
                    <span className="cell-stack">
                      <Link className="cell-strong" to={`/inventory/sources/${encodeURIComponent(s.name)}`}>{s.name}</Link>
                      <span className="cell-sub">{kindOf(s.kind).name}</span>
                    </span>
                  </TableCell>
                  <TableCell>{s.owner?.owner ?? <span className="cell-sub">Not set</span>}</TableCell>
                  <TableCell><TypeChips types={s.types} /></TableCell>
                  <TableCell className="num"><NeedsAction count={s.needs_action} sourceId={s.source_id} /></TableCell>
                  <TableCell><RiskCell risk={s.risk} /></TableCell>
                  <TableCell><CoverageCell coverage={s.coverage} /></TableCell>
                  <TableCell className="cell-last"><LastScanned ms={s.newest_ms} /></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </section>
  );
}
