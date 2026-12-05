/**
 * The Data Ecosystem's four key numbers as the user's 08 draws them (web W130), for the sources
 * shown (the uploaded files are never among them, web K15):
 *
 * - Data Elements Processed: the tables' columns read of those listed (a data element is a column,
 *   the user's choice 2026-12-05); Sort by this orders the table by columns read.
 * - Confidential Findings: findings needing action in the latest reads, with the three sources
 *   holding most; findings are values, so no share "of elements" is made up.
 * - Discovery Coverage: objects read (complete or sampled) of those listed, how many sources are at
 *   100%, and one square per source by band (95% and up, 80-94%, under 80%, the design's target);
 *   Lowest first orders the table by coverage.
 * - Need Attention: sources whose status needs attention, by reason; Show them filters to them.
 *
 * Squares and bars are decorative; each figure is written beside them.
 */
import { ScanLine, ScanSearch, ShieldAlert, TriangleAlert } from "lucide-react";

import type { InventorySystem, SourceSort } from "../api/types";
import { compact } from "../format";
import {
  COVERAGE_TARGET, coverageShare, discovered, percent, sourceHealth, sortDir,
} from "../pages/inventoryParts";
import { KpiCard, KpiLegend, KpiSplit } from "./KpiCard";

const format = (n: number) => n.toLocaleString("en-US");
const plural = (n: number, one: string, many = `${one}s`) => `${format(n)} ${n === 1 ? one : many}`;

const BANDS = [
  { id: "full", label: "95%+", color: "var(--success)", test: (s: number) => s >= 0.95 },
  { id: "mid", label: `${COVERAGE_TARGET}-94%`, color: "var(--cat-pi)", test: (s: number) => s >= COVERAGE_TARGET / 100 && s < 0.95 },
  { id: "low", label: `Under ${COVERAGE_TARGET}%`, color: "var(--warning)", test: (s: number) => s < COVERAGE_TARGET / 100 },
] as const;

function SortAction({ label, active, onClick }: { label: string; active: boolean; onClick: () => void }) {
  return (
    <button type="button" className="kpi-action" aria-pressed={active} onClick={active ? undefined : onClick}>
      {active ? "Sorted" : label}
    </button>
  );
}

export function EcosystemKpis({ rows, sort, dir, onSort, onShowAttention }: {
  rows: InventorySystem[]; sort: SourceSort; dir?: "asc" | "desc";
  onSort: (sort: SourceSort, dir: "asc" | "desc") => void; onShowAttention: () => void;
}) {
  const scanned = rows.filter((r) => r.state === "scanned" && r.coverage);
  // data elements: the tables' columns
  const tables = scanned.filter((r) => r.elements);
  const listed = tables.reduce((n, r) => n + r.elements!.listed, 0);
  const read = tables.reduce((n, r) => n + r.elements!.read, 0);
  // confidential findings
  const findings = scanned.reduce((n, r) => n + r.needs_action, 0);
  const tops = [...scanned].filter((r) => r.needs_action > 0)
    .sort((a, b) => b.needs_action - a.needs_action || a.name.localeCompare(b.name)).slice(0, 3);
  // discovery coverage: objects read of listed, and each source's band
  let objRead = 0;
  let objTotal = 0;
  for (const r of scanned) { const d = discovered(r.coverage!); objRead += d.read; objTotal += d.total; }
  const shares = scanned.map((r) => ({ name: r.name, share: coverageShare(r) }))
    .filter((s): s is { name: string; share: number } => s.share !== null);
  const whole = shares.filter((s) => s.share >= 1).length;
  // need attention, by reason
  const health = scanned.map((r) => ({ row: r, ...sourceHealth(r) }));
  const attention = health.filter((h) => h.health === "attention");
  const reason = (match: (text: string) => boolean) => attention.filter((h) => h.reasons.some(match)).length;
  const reasons = [
    { key: "coverage", label: `Coverage under ${COVERAGE_TARGET}%`, count: reason((t) => t.startsWith("Coverage ")), color: "var(--warning)" },
    { key: "owner", label: "No owner", count: reason((t) => t === "No owner"), color: "var(--destructive)" },
    { key: "failed", label: "A read failed", count: reason((t) => t.includes("failed")), color: "var(--destructive)" },
    { key: "partly", label: "Partly read", count: health.filter((h) => h.health === "partly").length, color: "var(--cat-pi)" },
  ];
  const active = (s: SourceSort, d: "asc" | "desc") => sort === s && sortDir(sort, dir) === d;

  return (
    <section aria-label="Key numbers" className="kpis kpi-row">
      <KpiCard id="kpi-eco-elements" icon={<ScanLine />} tone="blue" title="Data Elements Processed"
               value={listed ? format(read) : "—"} active={active("elements", "desc")}
               action={listed ? <SortAction label="Sort by this" active={active("elements", "desc")} onClick={() => onSort("elements", "desc")} /> : undefined}
               chip={listed ? { text: `${percent(read, listed)} of listed`, tone: "blue" } : null}>
        {listed === 0 ? (
          <p className="kpi-sub">No table has been read in these sources. Collections, files and mailboxes are counted as objects.</p>
        ) : (
          <>
            <KpiSplit parts={[{ key: "read", count: read, color: "var(--cat-pi)", tip: `Read: ${plural(read, "column")}` },
                              { key: "left", count: listed - read, color: "var(--uncharted)", tip: `Not read: ${plural(listed - read, "column")}` }]} />
            <KpiLegend label="Data elements, columns in tables"
                       items={[{ key: "read", label: "Columns read", value: compact(read), color: "var(--cat-pi)" },
                               { key: "left", label: "Still to read", value: compact(listed - read), color: "var(--uncharted)" }]} />
            <p className="kpi-note">An element is a column, in {plural(tables.length, "source")} with tables.</p>
          </>
        )}
      </KpiCard>

      <KpiCard id="kpi-eco-findings" icon={<ShieldAlert />} tone="violet" title="Confidential Findings"
               value={format(findings)} active={active("confidential", "desc")}
               action={<SortAction label="Sort by this" active={active("confidential", "desc")} onClick={() => onSort("confidential", "desc")} />}>
        {tops.length === 0 ? (
          <p className="kpi-sub">None need action in the latest reads. That doesn't mean none are held.</p>
        ) : (
          <ul className="kpi-tops" aria-label="Sources with the most findings needing action">
            {tops.map((r) => (
              <li key={r.name}>
                <span className="kpi-tops-name">{r.name}</span>
                <span className="es-bar" aria-hidden="true">
                  <span style={{ width: `${(r.needs_action * 100) / tops[0].needs_action}%`, background: "var(--cat-sens)" }} />
                </span>
                <span className="num cell-strong">{format(r.needs_action)}</span>
              </li>
            ))}
          </ul>
        )}
      </KpiCard>

      <KpiCard id="kpi-eco-coverage" icon={<ScanSearch />} tone="green" title="Discovery Coverage"
               value={objTotal ? percent(objRead, objTotal) : "—"} active={active("coverage", "asc")}
               action={shares.length ? <SortAction label="Lowest first" active={active("coverage", "asc")} onClick={() => onSort("coverage", "asc")} /> : undefined}
               chip={shares.length ? { text: `${format(whole)} of ${format(shares.length)} at 100%`, tone: "green" } : null}>
        {shares.length === 0 ? <p className="kpi-sub">Nothing has been listed yet.</p> : (
          <>
            <span className="kpi-squares" aria-hidden="true">
              {shares.map((s) => {
                const band = BANDS.find((b) => b.test(s.share))!;
                return <span key={s.name} className="kpi-square" data-tip={`${s.name}: ${Math.floor(s.share * 100)}%`}
                             style={{ background: band.color }} />;
              })}
            </span>
            <KpiLegend label="Sources by discovery coverage"
                       items={BANDS.map((b) => ({ key: b.id, label: b.label, color: b.color,
                                                   value: format(shares.filter((s) => b.test(s.share)).length) }))} />
          </>
        )}
      </KpiCard>

      <KpiCard id="kpi-eco-attention" icon={<TriangleAlert />} tone="warning" title="Need Attention"
               value={format(attention.length)}
               action={attention.length ? <button type="button" className="kpi-action" onClick={onShowAttention}>Show them</button> : undefined}
               chip={scanned.length ? { text: `of ${plural(scanned.length, "source")}`, tone: "warning" } : null}>
        <ul className="kpi-reasons" aria-label="Sources by reason">
          {reasons.map((r) => (
            <li key={r.key}><span className="es-dot" style={{ background: r.color, width: 8, height: 8 }} aria-hidden="true" />
              {r.label}<span className="num">{format(r.count)}</span></li>
          ))}
        </ul>
      </KpiCard>
    </section>
  );
}
