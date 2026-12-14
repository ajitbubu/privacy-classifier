/**
 * The Overview's four key numbers as the user's 08a draws them (web W129), each from what the app
 * records:
 *
 * - Connected Sources: the applications holding them (web W119) and one bar split by hosting, as
 *   the Data Ecosystem says it (an admin's value, else one the connector makes certain, else Not
 *   set; never a guess).
 * - Data Elements Scanned: a data element is a column (the user's choice 2026-12-05, as in W121),
 *   so this is the tables' columns read of those listed; a column-names-only table and a skipped
 *   binary column are listed, not read. Collections, files and mailboxes are counted as objects,
 *   never as elements, and the card says so. Rounded down: never 100% while one is left.
 * - Sensitive Values: values in connected sources (web K15), with the standing ones by the week
 *   their first read found them, over the page's period.
 * - Redacted: items in uploads, which a scan can redact (a source is never changed): redacted, not
 *   redacted and awaiting review, rounded down as everywhere (redactedPct).
 *
 * The pictures are decorative; the figures beside them are written out (data display).
 */
import { Database, EyeOff, ScanLine, ShieldAlert } from "lucide-react";

import type { Overview } from "../api/types";
import { CATEGORY_SHORT } from "../categories";
import { compact } from "../format";
import { redactedPct, share } from "./EstateCards";
import { KpiCard, KpiLegend, KpiSplit } from "./KpiCard";
import { weekLabel } from "./WeeklyBarChart";

const format = (n: number) => n.toLocaleString("en-US");
const plural = (n: number, one: string, many = `${one}s`) => `${format(n)} ${n === 1 ? one : many}`;

export const HOSTING_PARTS = [
  { id: "on_prem", label: "On-prem", color: "var(--cat-pi)" },
  { id: "cloud", label: "Cloud & SaaS", color: "var(--cat-phi)" },
  { id: "this_computer", label: "This computer", color: "var(--cat-sens)" },
  { id: "not_set", label: "Hosting not set", color: "var(--uncharted)" },
] as const;

/** New values per week as small bars, the latest in full colour; one image with its summary. */
function WeekBars({ counts, starts }: { counts: number[]; starts: number[] }) {
  const top = Math.max(0, ...counts);
  const summary = counts.map((n, i) => `week of ${weekLabel(starts[i])}: ${format(n)}`).join(", ");
  return (
    <span className="kpi-weeks" role="img" aria-label={`New values by week, ${summary}`}>
      {counts.map((n, i) => (
        <span key={starts[i]} data-tip={`Week of ${weekLabel(starts[i])}: ${format(n)} new`}
              className={`${i === counts.length - 1 ? "kpi-week kpi-week--now" : "kpi-week"} ${i * 2 < counts.length ? "tip-start" : "tip-end"}`}
              style={{ height: top ? `${Math.max(8, (n * 100) / top)}%` : "8%" }} />
      ))}
    </span>
  );
}

export function OverviewKpis({ data, period }: { data: Overview; period: string }) {
  const s = data.sources;
  const e = data.elements;
  const u = data.uploads;
  const left = e.listed - e.read;
  const thisWeek = s.new_by_week[s.new_by_week.length - 1] ?? 0;
  const top = [...data.categories].sort((a, b) => b.source_values - a.source_values)[0];
  return (
    <section aria-label="Key numbers" className="kpis kpi-row">
      <KpiCard id="kpi-sources" icon={<Database />} tone="blue" title="Connected Sources" to="/inventory"
               value={format(s.connected)}
               chip={s.applications > 0 ? { text: plural(s.applications, "application"), tone: "blue" } : null}>
        {s.connected === 0 ? <p className="kpi-sub">No source is connected yet.</p> : (
          <>
            <KpiSplit parts={HOSTING_PARTS.map((h) => ({ key: h.id, count: s.hosting[h.id], color: h.color,
                                                         tip: `${h.label}: ${plural(s.hosting[h.id], "source")}` }))} />
            <KpiLegend label="Connected sources by hosting"
                       items={HOSTING_PARTS.filter((h) => s.hosting[h.id] > 0)
                         .map((h) => ({ key: h.id, label: h.label, value: format(s.hosting[h.id]), color: h.color }))} />
          </>
        )}
      </KpiCard>

      <KpiCard id="kpi-elements" icon={<ScanLine />} tone="green" title="Data Elements Scanned" to="/inventory?tab=objects"
               value={e.listed ? redactedPct(e.listed, e.read) : "—"}
               chip={left > 0 ? { text: `${compact(left)} left`, tone: "warning" } : null}>
        {e.listed === 0 ? (
          <p className="kpi-sub">No table has been read yet. Collections, files and mailboxes are counted as objects.</p>
        ) : (
          <>
            <KpiSplit parts={[{ key: "read", count: e.read, color: "var(--success)", tip: `Read: ${plural(e.read, "column")}` },
                              { key: "left", count: left, color: "var(--warning)", tip: `Not read: ${plural(left, "column")}` }]} />
            <KpiLegend label="Data elements, columns in tables"
                       items={[{ key: "read", label: "Read", value: compact(e.read), color: "var(--success)" },
                               { key: "listed", label: `Columns in ${plural(e.tables, "table")}`, value: compact(e.listed) }]} />
            <p className="kpi-note">An element is a column. Collections, files and mailboxes are counted as objects.</p>
          </>
        )}
      </KpiCard>

      <KpiCard id="kpi-values" icon={<ShieldAlert />} tone="violet" title="Sensitive Values" to="/findings?scope=sources"
               value={format(s.values)}
               chip={thisWeek > 0 ? { text: `+${compact(thisWeek)} this week`, tone: "violet" } : null}>
        <p className="kpi-sub">In connected sources, as their latest reads found them</p>
        <WeekBars counts={s.new_by_week} starts={data.weeks.map((w) => w.start_ms)} />
        <KpiLegend label="Sensitive values in connected sources"
                   items={[{ key: "weeks", label: `New per week, ${period.toLowerCase()}`, value: format(s.new_by_week.reduce((n, c) => n + c, 0)) },
                           ...(top && top.source_values > 0
                             ? [{ key: "top", label: `${CATEGORY_SHORT[top.id]} of all`, value: share(top.source_values, s.values) }] : [])]} />
      </KpiCard>

      <KpiCard id="kpi-redacted" icon={<EyeOff />} tone="blue" title="Redacted" to="/redaction"
               value={data.scope ? "—" : redactedPct(u.found, u.redacted)}
               chip={!data.scope && u.awaiting > 0 ? { text: `${compact(u.awaiting)} awaiting review`, tone: "warning" } : null}>
        {data.scope ? (
          <p className="kpi-sub">Uploads belong to no application, so they're left out here.</p>
        ) : u.found === 0 ? (
          <p className="kpi-sub">Items in uploads. Nothing found in an upload yet.</p>
        ) : (
          <>
            <p className="kpi-sub">Items in uploads; a scan never changes a source</p>
            <KpiSplit parts={[
              { key: "redacted", count: u.redacted, color: "var(--res-redacted)", tip: `Redacted: ${plural(u.redacted, "item")}` },
              { key: "not", count: u.not_redacted, color: "var(--res-not)", tip: `Not redacted: ${plural(u.not_redacted, "item")}` },
              { key: "awaiting", count: u.awaiting, color: "var(--res-awaiting)", tip: `Awaiting review: ${plural(u.awaiting, "item")}` },
            ]} />
            <KpiLegend label="Items in uploads"
                       items={[{ key: "redacted", label: "Redacted", value: compact(u.redacted), color: "var(--res-redacted)" },
                               { key: "not", label: "Not redacted", value: compact(u.not_redacted), color: "var(--res-not)" },
                               ...(u.awaiting ? [{ key: "awaiting", label: "Awaiting", value: compact(u.awaiting), color: "var(--warning)" }] : [])]} />
          </>
        )}
      </KpiCard>
    </section>
  );
}
