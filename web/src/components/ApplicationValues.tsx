/**
 * Sensitive values by application (web W120, 08a's DPPM "elements found by application"): each
 * application's connected sources, their values by category as one stacked bar, every bar on
 * the scale of the All row so lengths compare; the sources in no application as their own row.
 * Values are counted in the sources' latest reads, one per value and location; uploads belong to
 * no application and are never in these bars (web K15). 08a's treemap is left out: a bar
 * compares lengths, a treemap areas. "Show as Table" gives the same numbers as a table.
 */
import { LayoutGrid } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import type { ApplicationValues, OverviewCategory } from "../api/types";
import { CATEGORY_SHORT } from "../categories";
import { Button } from "../ds";
import { share } from "./EstateCards";

const format = (n: number) => n.toLocaleString("en-US");
const ORDER: OverviewCategory[] = ["pi", "phi", "pfi", "sens", "oid", "cred", "custom"];
const plural = (n: number, one: string) => `${format(n)} ${n === 1 ? one : `${one}s`}`;

interface Row { key: string; name: string; sub: string; to: string | null; sources: number; values: number;
                counts: Partial<Record<OverviewCategory, number>> }

export function applicationRows(rows: ApplicationValues[]): Row[] {
  const out: Row[] = rows.map((r) => ({
    key: r.id ?? "none", name: r.name ?? "No application",
    sub: r.id ? [r.organization, r.department].filter(Boolean).join(" · ") : "Sources in no application",
    to: `/inventory?application=${encodeURIComponent(r.id ?? "none")}`, sources: r.sources, values: r.values,
    counts: Object.fromEntries(r.categories.map((c) => [c.id, c.count])),
  }));
  if (out.length > 1) {
    const counts: Partial<Record<OverviewCategory, number>> = {};
    for (const r of rows) for (const c of r.categories) counts[c.id] = (counts[c.id] ?? 0) + c.count;
    out.unshift({ key: "all", name: "All", sub: "", to: null,
                  sources: rows.reduce((n, r) => n + r.sources, 0), values: rows.reduce((n, r) => n + r.values, 0),
                  counts });
  }
  return out;
}

export function ApplicationValuesCard({ rows }: { rows: ApplicationValues[] }) {
  const [table, setTable] = useState(false);
  const shown = applicationRows(rows);
  const max = Math.max(1, ...shown.map((r) => r.values));
  const present = ORDER.filter((c) => shown.some((r) => r.counts[c]));
  const onlyNone = rows.length > 0 && rows.every((r) => r.id === null);

  return (
    <section aria-labelledby="apps-title" className="card section-pad app-card">
      <div className="section-bar section-bar--center">
        <div>
          <h2 id="apps-title" className="section-title es-title">
            <span className="es-icon" aria-hidden="true"><LayoutGrid /></span>Sensitive Values by Application</h2>
          <p className="page-lede">Values found in each application's connected sources, by category, on one scale. Uploaded files belong to no application.</p>
        </div>
        {shown.length > 0 && (
          <Button variant="outline" size="sm" aria-pressed={table} onClick={() => setTable(!table)}>
            {table ? "Show as Chart" : "Show as Table"}</Button>
        )}
      </div>

      {shown.length === 0 && <p className="page-lede">No connected source has been read yet.</p>}
      {shown.length > 0 && !table && (
        <>
          <ul className="es-legend-row" aria-label="Categories">
            {present.map((c) => (
              <li key={c}><span className="es-dot" style={{ background: `var(--cat-${c})` }} aria-hidden="true" />{CATEGORY_SHORT[c]}</li>
            ))}
          </ul>
          <ul className="app-bars" aria-label="Sensitive values by application">
            {shown.map((r) => {
              let before = 0;
              const summary = r.values
                ? present.filter((c) => r.counts[c]).map((c) => `${CATEGORY_SHORT[c]} ${format(r.counts[c]!)}`).join(", ")
                : "none found in what was read";
              return (
                <li key={r.key} className={r.key === "all" ? "app-bars-all" : undefined}>
                  <span className="cell-stack app-bars-name">
                    {r.to ? <Link to={r.to} className="cell-strong">{r.name}</Link> : <span className="cell-strong">{r.name}</span>}
                    <span className="cell-sub">{r.sub ? `${r.sub} · ` : ""}{plural(r.sources, "source")}</span>
                  </span>
                  <span className="app-bars-track" role="img"
                        aria-label={`${r.name}: ${plural(r.values, "value")}; ${summary}`}>
                    <span className="es-split" style={{ width: `${(r.values * 100) / max}%` }}>
                      {r.values > 0 && present.filter((c) => r.counts[c]).map((c) => {
                        const start = before;
                        const n = r.counts[c]!;
                        before += n;
                        return (
                          <span key={c} data-tip={`${r.name} · ${CATEGORY_SHORT[c]}: ${format(n)} · ${share(n, r.values)}`}
                                className={(start + (max - r.values)) * 2 < max ? "tip-start" : "tip-end"}
                                style={{ width: `${(n * 100) / r.values}%`, background: `var(--cat-${c})` }} />
                        );
                      })}
                    </span>
                  </span>
                  <span className="num cell-strong app-bars-total">{format(r.values)}</span>
                </li>
              );
            })}
          </ul>
        </>
      )}
      {shown.length > 0 && table && (
        <div className="table-scroll">
          <table className="app-table" aria-label="Sensitive values by application">
            <thead>
              <tr><th scope="col">Application</th>
                {present.map((c) => <th key={c} scope="col" className="num">{CATEGORY_SHORT[c]}</th>)}
                <th scope="col" className="num">Total</th><th scope="col" className="num">Sources</th></tr>
            </thead>
            <tbody>
              {shown.map((r) => (
                <tr key={r.key}>
                  <th scope="row">{r.name}</th>
                  {present.map((c) => <td key={c} className="num">{format(r.counts[c] ?? 0)}</td>)}
                  <td className="num cell-strong">{format(r.values)}</td>
                  <td className="num">{format(r.sources)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {onlyNone && (
        <p className="cell-sub app-bars-hint">No source is in an application yet. Group them on the <Link to="/inventory?tab=applications">Data Ecosystem's Applications tab</Link> to compare them here.</p>
      )}
      <p className="cell-sub app-bars-hint">Values in the sources' latest reads, one per value and place. A scan never redacts a source in place.</p>
    </section>
  );
}
