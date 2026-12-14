/**
 * A key number as the user's 08a and 08 designs draw it (web W129): an icon and a title that opens
 * where the number comes from, the number with a chip beside it, then a small picture of what it is
 * made of and the figures that picture shows, in words. The picture is decorative (aria-hidden);
 * the words carry every number, so a screen reader and a phone read the same.
 */
import { ChevronRight } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

export type KpiTone = "blue" | "green" | "violet" | "warning" | "destructive" | "muted";

export function KpiCard({ id, icon, tone, title, to, action, value, chip, active, children }: {
  id: string; icon: ReactNode; tone: KpiTone; title: string; to?: string; value: string;
  /** web W130: an action at the title's end in place of the link (Sort by this, Show them) */
  action?: ReactNode; active?: boolean;
  chip?: { text: string; tone: KpiTone } | null; children?: ReactNode;
}) {
  return (
    <section aria-labelledby={id} className={active ? "card kpi-card kpi-card--active" : "card kpi-card"}>
      <div className="kpi-head">
        <h2 id={id} className="kpi-title">
          <span className={`kpi-icon kpi-tone--${tone}`} aria-hidden="true">{icon}</span>
          {to ? (
            <Link to={to} className="kpi-link">{title}<ChevronRight aria-hidden="true" /></Link>
          ) : <span className="kpi-link">{title}</span>}
        </h2>
        {action}
      </div>
      <p className="kpi-value">
        <span className="num kpi-number">{value}</span>
        {chip && <span className={`kpi-chip kpi-tone--${chip.tone}`}>{chip.text}</span>}
      </p>
      {children}
    </section>
  );
}

/** One bar split in its parts (what the whole is made of); a part with nothing in it is left out. */
export function KpiSplit({ parts }: { parts: { key: string; count: number; color: string; tip: string }[] }) {
  const total = parts.reduce((n, p) => n + p.count, 0);
  return (
    <span className="kpi-split" aria-hidden="true">
      {total > 0 && parts.filter((p) => p.count > 0).map((p) => (
        <span key={p.key} data-tip={p.tip} style={{ width: `${(p.count * 100) / total}%`, background: p.color }} />
      ))}
    </span>
  );
}

/** The figures under a picture: a dot of the part's colour, its name and its count. */
export function KpiLegend({ items, label }: {
  items: { key: string; label: string; value: string; color?: string }[]; label: string;
}) {
  return (
    <ul className="kpi-legend" aria-label={label}>
      {items.map((i) => (
        <li key={i.key}>
          {i.color && <span className="es-dot" style={{ background: i.color }} aria-hidden="true" />}
          <span>{i.label}</span>
          <span className="num cell-strong">{i.value}</span>
        </li>
      ))}
    </ul>
  );
}
