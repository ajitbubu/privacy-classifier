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
 * (files this week, unique values, pack regions) are left out. web W100: Active Scans lists a
 * connected source's scan too.
 *
 * web W83 (the handoff): the greeting above the title, the canvas's line under it, its date
 * range (7 days, 30 days, 8 weeks, 90 days: the weekly chart's buckets; the totals are all
 * time, and say so), Files Scanned back in the tiles, the awaiting card opening the redaction
 * preview, Risk Hotspots' All Sources, and each pack's region.
 */
import { Database, EyeOff, FileText, Plus, Search, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type { AttentionItem, Overview as OverviewData, Risk } from "../api/types";
import { CATEGORY_LABELS, CATEGORY_SHORT } from "../categories";
import { CountTile, redactedShare } from "../components/CountTile";
import { niceMax, WeeklyBarChart, WeeklyLegend } from "../components/WeeklyBarChart";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Select, StatCard, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { usePoll } from "../hooks/usePoll";
import { useCan, useSession } from "../session/SessionGate";
import { ScanStateBadge } from "../status/badges";
import { PageHeader } from "../components/PageHeader";
import { assetCount, KIND_NAMES } from "./Sources";

const format = (n: number) => n.toLocaleString("en-US");
// web W83: the canvas's date range, as weeks of the chart (/v1/overview weeks=1..26)
const PERIODS = [{ value: "1", label: "Last 7 days" }, { value: "4", label: "Last 30 days" },
                 { value: "8", label: "Last 8 weeks" }, { value: "13", label: "Last 90 days" }];
// web K16
const RISK: Record<Risk, { label: string; variant: "destructive" | "warning" | "secondary" }> = {
  high: { label: "High", variant: "destructive" },
  medium: { label: "Medium", variant: "warning" },
  low: { label: "Low", variant: "secondary" },
};
// web W98: every connector's name, as the Sources page gives it (ten were listed here; the rest
// showed their kind id)
const SOURCE_KINDS: Record<string, string> = { upload: "Upload", ...KIND_NAMES };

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
               cta: "Review", to: `/scans/${item.scan_id}/preview` };  // web W83: the canvas's Review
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

export function Overview() {
  const [weeks, setWeeks] = useState("8");
  const { data, error } = usePoll(() => api.overview(Number(weeks)), 30_000, [weeks]);
  const actor = useSession().session?.actor;
  const canRun = useCan()("reviewer");
  const uploads = data?.uploads;
  const bars = (data?.weeks ?? []).map((w, i) => ({ label: `W${i + 1}`, found: w.found, redacted: w.redacted }));
  const open = uploads ? uploads.found - uploads.redacted : 0;

  return (
    <>
      <PageHeader title="Overview"
        crumbs={actor ? <span className="breadcrumb">{greeting(new Date().getHours())}, {actor}</span> : undefined}
        meta="Where sensitive data lives across your sources, and how much of it is protected."
        actions={<div className="header-actions">
          <Select size="lg" value={weeks} aria-label="Date range"
                  options={PERIODS}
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
        <StatCard label="Files Scanned" tone="green" icon={<FileText aria-hidden="true" />}
                  value={uploads ? format(uploads.files) : "—"}
                  hint={uploads && <span className="kpi-hint">In uploads, all time</span>} />
        <StatCard label="Sensitive Items Found" tone="violet" icon={<Search aria-hidden="true" />}
                  value={uploads ? format(uploads.found) : "—"}
                  hint={data && <span className="kpi-hint">items in uploads · {plural(data.sources.values, "value")} in sources, counted apart</span>} />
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
              <p className="page-lede">Items in uploads, {PERIODS.find((p) => p.value === weeks)!.label.toLowerCase()}.</p>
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
            <Button variant="link" as={Link} to="/sources">All Sources</Button>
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
            const pct = s.percent;  // web W98: as the scan's page reads
            return (
              <Link key={s.id} className="row-link ov-scan" to={s.kind === "source" ? "/scans" : `/scans/${s.id}`}>
                <span className="cell-stack ov-scan-name">
                  <span className="cell-strong">{s.name}</span>
                  {/* web W100: a connected source's scan, its kind and assets */}
                  <span className="cell-sub">{s.kind === "source"
                    ? `${SOURCE_KINDS[s.source_kind ?? ""] ?? s.source_kind}${s.files_total ? ` · ${assetCount(s.source_kind ?? "", s.files_total)}` : ""}`
                    : `Upload · ${plural(s.files_total, "file")}`}</span>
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
                  <span className="cell-sub">{g.region ?? ""}{g.region ? " · " : ""}{g.found > 0 ? `${redactedShare(g.found, g.redacted)} of upload items redacted` : "No upload items"}</span>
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
