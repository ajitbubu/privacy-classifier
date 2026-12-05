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
 *
 * web W111 (the user's dashboard picture): four estate cards under the attention list (Data
 * Sources by type, Data Objects by shape, Sensitive Data by Category with an Uploads / Connected
 * Sources tab in place of the old uploads-only card, Discovery Coverage); components/EstateCards.
 *
 * web W117 (the user's 08a, with what the app records): when the last scan finished, Discovery
 * Coverage as a key number, attention in two columns each with its action as a button, a source
 * with no owner among them, the weekly chart beside Risk Hotspots and Active Scans beside Policies
 * in Use, and each pack's sources as a bar.
 *
 * web W120 (08a, with the applications of W119): "Show data for" an organization and department
 * narrows every source figure to the sources of those applications; uploads belong to no
 * application, so they are left out then and the page says so. Risk Hotspots by application, and
 * Sensitive Values by Application (08a's DPPM, components/ApplicationValues). 08a's "elements"
 * figures wait for the element review flow (W121).
 */
import { Database, EyeOff, LayoutGrid, Plus, ScanLine, Search, TriangleAlert, UserSearch } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { api } from "../api/client";
import type { ApplicationValues, AttentionItem, Overview as OverviewData, Risk } from "../api/types";
import { ApplicationValuesCard } from "../components/ApplicationValues";
import { CATEGORY_SHORT } from "../categories";
import { redactedShare } from "../components/CountTile";
import { EstateCards, share } from "../components/EstateCards";
import { niceMax, WeeklyBarChart, WeeklyLegend, weekLabel } from "../components/WeeklyBarChart";
import { errorCopy } from "../copy/errors";
import { formatDateTime } from "../format";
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
export function attentionCopy(item: AttentionItem, admin = false): { title: string; fix: string; cta: string;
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
    case "no_owner":  // web W117: an administrator sets owners; anyone can see who has none
      return { title: item.count === 1 ? `${item.source_name} has no owner` : `${format(item.count)} sources have no owner`,
               fix: (item.count === 1 ? "" : `${item.source_name} and ${plural(item.count - 1, "other")}. `)
                 + "An owner answers for a source's findings and decides what happens to them.",
               cta: admin ? "Assign" : "View", to: "/inventory?view=ownership" };
  }
}

/** web W120: an application's hotspot row: its sources' values, most risk first. */
function byRisk(rows: ApplicationValues[]): ApplicationValues[] {
  const rank = (r: Risk | null) => (r ? ["high", "medium", "low"].indexOf(r) : 3);
  return rows.filter((r) => r.values > 0)
    .sort((a, b) => rank(a.risk) - rank(b.risk) || b.values - a.values || (a.name ?? "~").localeCompare(b.name ?? "~"))
    .slice(0, 5);
}

const scopeLabel = (s: { organization: string | null; department: string | null }) =>
  [s.organization, s.department].filter(Boolean).join(" · ");

export function Overview() {
  const [weeks, setWeeks] = useState("8");
  const [params, setParams] = useSearchParams();  // web W120: the scope lives in the address
  const organization = params.get("organization") || undefined;
  const department = params.get("department") || undefined;
  const setScope = (key: "organization" | "department", value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value); else next.delete(key);
    setParams(next);
  };
  const [hotBy, setHotBy] = useState<"place" | "application">("place");
  const { data, error } = usePoll(() => api.overview(Number(weeks), { organization, department }), 30_000,
                                  [weeks, organization, department]);
  const apps = usePoll(api.applications, null, []);
  const distinct = (key: "organization" | "department") =>
    [...new Set((apps.data?.applications ?? []).map((a) => a[key]).filter((v): v is string => Boolean(v)))].sort();
  const orgs = distinct("organization");
  const depts = distinct("department");
  const scope = data?.scope ?? null;
  const actor = useSession().session?.actor;
  const can = useCan();
  const canRun = can("reviewer");
  const uploads = data?.uploads;
  // web W116: each week named by the day it starts
  const bars = (data?.weeks ?? []).map((w) => ({ label: weekLabel(w.start_ms), found: w.found, redacted: w.redacted }));

  return (
    <>
      <PageHeader title="Overview"
        crumbs={actor ? <span className="breadcrumb">{greeting(new Date().getHours())}, {actor}</span> : undefined}
        meta={<><span>Where sensitive data lives across your sources, and how much of it is protected.</span>
          {/* web W117 */}
          {data && <span className="ov-meta-sub">{data.last_scan_ms ? ` Last scan ${formatDateTime(data.last_scan_ms)}.` : " Nothing has been scanned yet."}</span>}</>}
        actions={<div className="header-actions">
          <Select size="lg" value={weeks} aria-label="Date range"
                  options={PERIODS}
                  onValueChange={(value: string) => setWeeks(value)} />
          {/* web W112: the person flow starts here for an admin */}
          {can("admin") && <Button variant="outline" as={Link} to="/lookup"><UserSearch aria-hidden="true" />Find a Person</Button>}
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
      {/* web W120: 08a's "Show data for", from the applications' organizations and departments */}
      {(orgs.length > 0 || depts.length > 0 || organization || department) && (
        <div className="ov-scope" role="group" aria-label="Show data for">
          <span className="ov-scope-label">Show data for</span>
          <Select size="lg" value={organization ?? ""} aria-label="Organization"
                  options={[{ value: "", label: "All organizations" }, ...orgs.map((o) => ({ value: o, label: o }))]}
                  onValueChange={(v: string) => setScope("organization", v)} />
          <Select size="lg" value={department ?? ""} aria-label="Department"
                  options={[{ value: "", label: "All departments" }, ...depts.map((d) => ({ value: d, label: d }))]}
                  onValueChange={(v: string) => setScope("department", v)} />
          {(organization || department) && (
            <Button variant="ghost" onClick={() => setParams(new URLSearchParams())}>Show All</Button>
          )}
        </div>
      )}
      {scope && (
        <p className="page-lede" role="status">
          Showing the connected sources of {plural(scope.applications, "application")} in {scopeLabel(scope)}:{" "}
          {plural(scope.sources, "source")}. Uploaded files belong to no application, so they're left out.
        </p>
      )}

      <section aria-label="Key numbers" className="kpis" aria-busy={!data}>
        <StatCard label="Sources Connected" value={data ? format(data.sources.connected) : "—"} tone="sky"
                  icon={<Database aria-hidden="true" />}
                  hint={data && (data.sources.failing
                    ? <span className="kpi-hint kpi-hint--bad">{plural(data.sources.failing, "needs", "need")} attention</span>
                    : <span className="kpi-hint">Scheduled scan jobs</span>)} />
        {/* web W117 (08a): how much was read, of everything listed; sampled is not in full */}
        <StatCard label="Discovery Coverage" tone="green" icon={<ScanLine aria-hidden="true" />}
                  value={data && data.discovery.total ? share(data.discovery.read_in_full, data.discovery.total) : "—"}
                  hint={data && <span className="kpi-hint">{data.discovery.total
                    ? `${format(data.discovery.read_in_full)} of ${plural(data.discovery.total, "object")} read in full`
                    : "Nothing read yet"}</span>} />
        {scope ? <>
          {/* web W120: uploads are left out, so the source figures stand alone */}
          <StatCard label="Sensitive Values Found" tone="violet" icon={<Search aria-hidden="true" />}
                    value={format(data!.sources.values)}
                    hint={<span className="kpi-hint">in these applications' connected sources</span>} />
          <StatCard label="Applications" tone="blue" icon={<LayoutGrid aria-hidden="true" />}
                    value={format(scope.applications)}
                    hint={<span className="kpi-hint">{plural(scope.sources, "connected source")} in them</span>} />
        </> : <>
          <StatCard label="Sensitive Items Found" tone="violet" icon={<Search aria-hidden="true" />}
                    value={uploads ? format(uploads.found) : "—"}
                    hint={data && <span className="kpi-hint">items in uploads · {plural(data.sources.values, "value")} in sources, counted apart</span>} />
          <StatCard label="Redacted" tone="blue" icon={<EyeOff aria-hidden="true" />}
                    value={uploads ? redactedShare(uploads.found, uploads.redacted) : "—"}
                    hint={uploads && <span className="kpi-hint">{plural(uploads.redacted, "item")} in uploads</span>} />
        </>}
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
                const copy = attentionCopy(item, can("admin"));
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

      {/* web W111: sources by type, objects by shape, data by category, how far it was read */}
      {data && <EstateCards data={data} />}

      {/* web W117 (08a): the weekly chart beside Risk Hotspots, Active Scans beside Policies */}
      <div className="ov-row">
        <section aria-labelledby="trend-title" className="card section-pad ov-wide">
          <div className="section-bar">
            <div>
              <h2 id="trend-title" className="section-title">Found and Redacted, by Week</h2>
              <p className="page-lede">Items in uploads, {PERIODS.find((p) => p.value === weeks)!.label.toLowerCase()}.</p>
            </div>
            {!scope && <WeeklyLegend />}
          </div>
          {data && (scope
            ? <p className="page-lede">Uploaded files belong to no application, so this chart is empty while showing {scopeLabel(scope)}.</p>
            : <WeeklyBarChart weeks={bars} max={niceMax(bars)} />)}
        </section>
        <section aria-labelledby="hot-title" className="card ov-table-card ov-narrow">
          <div className="section-bar section-bar--center section-pad-x">
            <div>
              <h2 id="hot-title" className="section-title">Risk Hotspots</h2>
              <p className="page-lede">{hotBy === "application"
                ? "Applications whose connected sources hold the most sensitive values."
                : scope ? "Sources with the most sensitive data not redacted." : "Uploads and sources with the most sensitive data not redacted."}</p>
            </div>
            <Button variant="link" as={Link} to={hotBy === "application" ? "/inventory?tab=applications" : "/sources"}>
              {hotBy === "application" ? "All Applications" : "All Sources"}</Button>
          </div>
          <div className="section-pad-x ov-hot-by">
            <Select size="lg" value={hotBy} aria-label="Hotspots by"
                    options={[{ value: "place", label: scope ? "By source" : "By upload or source" },
                              { value: "application", label: "By application" }]}
                    onValueChange={(v: string) => setHotBy(v as "place" | "application")} />
          </div>
          {data && hotBy === "application" ? (byRisk(data.by_application).length === 0 ? (
            <p className="page-lede section-pad-x">No application's sources hold sensitive values{data.by_application.some((r) => r.id) ? "" : ": no source is in an application yet"}.</p>
          ) : (
            <div className="table-scroll">
              <Table aria-label="Risk hotspots by application">
                <TableHeader>
                  <TableRow>
                    <TableHead className="cell-first">Application</TableHead>
                    <TableHead className="num">Not Redacted</TableHead>
                    <TableHead>Top Category</TableHead>
                    <TableHead className="cell-last">Risk</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {byRisk(data.by_application).map((a) => (
                    <TableRow key={a.id ?? "none"}>
                      <TableCell className="cell-first">
                        <span className="cell-stack">
                          <Link className="scan-name" to={`/inventory?application=${encodeURIComponent(a.id ?? "none")}`}>{a.name ?? "No application"}</Link>
                          <span className="cell-sub">{a.id ? scopeLabel(a) || plural(a.sources, "source") : "Sources in no application"}</span>
                        </span>
                      </TableCell>
                      <TableCell className="num"><strong>{format(a.values)}</strong> <span className="cell-sub">values</span></TableCell>
                      <TableCell>
                        {a.top_category && (
                          <span className={`cchip cchip--${a.top_category}`}>
                            <span className="cchip-dot" aria-hidden="true" />{CATEGORY_SHORT[a.top_category]}
                          </span>
                        )}
                      </TableCell>
                      <TableCell className="cell-last">{a.risk && <Badge variant={RISK[a.risk].variant}>{RISK[a.risk].label}</Badge>}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )) : data && data.hotspots.length === 0 ? (
            <p className="page-lede section-pad-x">Nothing found is waiting to be redacted.</p>
          ) : (
            <div className="table-scroll">
              <Table aria-label="Risk hotspots">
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

      </div>

      {/* web W120: 08a's DPPM, values by application on one scale */}
      {data && <ApplicationValuesCard rows={data.by_application} />}

      <div className="ov-row">
        <section aria-labelledby="act-title" className="card section-pad ov-active ov-half">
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
        {/* web W117 (08a): each pack as a bar of the connected sources holding its data types,
            most first; uploads counted apart (web K15) */}
        <section aria-labelledby="reg-title" className="card section-pad ov-half">
          <div className="section-bar section-bar--center">
            <h2 id="reg-title" className="section-title">Policies in Use</h2>
            <Button variant="link" as={Link} to="/policies">Manage Policies</Button>
          </div>
          <p className="page-lede">Regulation packs whose data types your scans found. A pack names data types; it doesn't establish that the regulation applies.</p>
          {data && (data.regulations.some((g) => g.upload_scans + g.sources > 0) ? (
            <ul className="ov-regs" aria-label="Packs by connected sources holding their data types">
              {data.regulations.filter((g) => g.upload_scans + g.sources > 0)
                .sort((a, b) => b.sources - a.sources || b.upload_scans - a.upload_scans).map((g) => (
                <li key={g.id} className="ov-reg"
                    data-tip={`${g.label}: in ${format(g.sources)} of ${plural(data.sources.connected, "connected source")}, ${plural(g.upload_scans, "upload scan")}`}>
                  <span className="cell-stack">
                    <span className="cell-strong">{g.label}</span>
                    <span className="cell-sub">{g.region ?? ""}{g.region ? " · " : ""}{g.found > 0 ? `${redactedShare(g.found, g.redacted)} of upload items redacted` : "No upload items"}</span>
                  </span>
                  <span className="es-bar ov-reg-bar" aria-hidden="true">
                    <span style={{ width: data.sources.connected ? `${(g.sources * 100) / data.sources.connected}%` : 0 }} />
                  </span>
                  <span className="cell-stack ov-reg-count">
                    <span className="num cell-strong">{plural(g.sources, "source")}</span>
                    <span className="num cell-sub">{plural(g.upload_scans, "upload")}</span>
                  </span>
                </li>
              ))}
            </ul>
          ) : <p className="page-lede">No pack's data types have been found yet.</p>)}
        </section>
      </div>
    </>
  );
}
