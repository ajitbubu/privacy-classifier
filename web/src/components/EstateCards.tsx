/**
 * The Overview's estate cards (web W111, after the user's dashboard picture): connected sources by
 * type, objects by shape, sensitive data by category, and how far everything was read.
 *
 * Only what the app records (DESIGN.md): no family the app cannot connect to (no 0 for a data lake
 * or a stream), no "data elements" figure. Upload items and source values stay apart (web K15):
 * the category card shows one or the other, chosen by a tab, never their sum.
 *
 * web W116 (data display): "which is biggest" is answered by bars sorted largest first, not a
 * ring of up to seven slices; how far objects were read is one bar split in its parts, not a
 * gauge. Every bar's length is its share of the card's total, the percent written beside it, so
 * lengths compare across rows. The list holding the numbers is what a screen reader reads.
 */
import { Database, LayoutGrid, ScanLine, ShieldCheck } from "lucide-react";
import { type ReactNode, useState } from "react";
import { Link } from "react-router-dom";

import type { ObjectShape, Overview, OverviewCategory, SourceFamily } from "../api/types";
import { CATEGORY_LABELS } from "../categories";
import { Button, TabsList, TabsTrigger } from "../ds";

const format = (n: number) => n.toLocaleString("en-US");

/** A share as the picture writes it: whole percent, "<1%" for a small part, never 0% for some. */
export function share(part: number, total: number): string {
  if (!total || !part) return "0%";
  const pct = Math.round((part * 100) / total);
  return pct === 0 ? "<1%" : `${pct}%`;
}

export const FAMILY_LABELS: Record<SourceFamily, string> = {
  relational: "Relational Databases", file_storage: "File Storage & Content",
  enterprise_apps: "Enterprise & SaaS Apps", email_chat: "Email & Chat",
  non_relational: "Non-Relational Stores", mainframe_legacy: "Mainframe & Legacy", other: "Other",
};
export const SHAPE_LABELS: Record<ObjectShape, string> = {
  structured: "Structured", semi_structured: "Semi-Structured", unstructured: "Unstructured",
  mixed: "Mixed (archives)", unknown: "Unknown",
};
// the canvas's category colours as a series palette, in order
const SERIES = ["var(--cat-pi)", "var(--cat-phi)", "var(--cat-sens)", "var(--cat-pfi)", "var(--cat-custom)",
                "var(--cat-cred)", "var(--cat-oid)"];
const SHAPE_COLOR: Record<ObjectShape, string> = {
  structured: "var(--cat-pi)", semi_structured: "var(--cat-phi)", unstructured: "var(--cat-pfi)",
  mixed: "var(--cat-sens)", unknown: "var(--uncharted)",
};
const READS = [
  { id: "read_in_full", label: "Read in full", color: "var(--cat-phi)" },
  { id: "sampled", label: "Sampled", color: "var(--cat-pi)" },
  { id: "partly_read", label: "Partly read or column names only", color: "var(--cat-pfi)" },
  { id: "not_read", label: "Not read (failed or not scanned)", color: "var(--uncharted)" },
] as const;

interface Slice { key: string; label: string; count: number; color: string }

/** Sorted largest first; a tie keeps the order it came in (web W116). */
export function bySize<T extends { count: number }>(rows: T[]): T[] {
  return rows.map((row, i) => ({ row, i })).sort((a, b) => b.row.count - a.row.count || a.i - b.i).map((x) => x.row);
}

/** One row per part: name, a bar as long as its share of the total, count, percent. */
function BarList({ slices, label }: { slices: Slice[]; label: string }) {
  const total = slices.reduce((n, s) => n + s.count, 0);
  return (
    <ul className="es-bars" aria-label={label}>
      {slices.map((s) => (
        <li key={s.key}>
          <span className="es-bar-name">{s.label}</span>
          <span className="es-bar" aria-hidden="true">
            <span style={{ width: total ? `${(s.count * 100) / total}%` : 0, background: s.color }} />
          </span>
          <span className="num es-legend-count">{format(s.count)}</span>
          <span className="num es-legend-pct">{share(s.count, total)}</span>
        </li>
      ))}
    </ul>
  );
}

/** One bar split in its parts, in order (what the whole is made of); decorative, the list
 *  beside it carries the numbers. */
function SplitBar({ parts }: { parts: Slice[] }) {
  const total = parts.reduce((n, p) => n + p.count, 0);
  return (
    <span className="es-split" aria-hidden="true">
      {total > 0 && parts.filter((p) => p.count > 0).map((p) => (
        <span key={p.key} style={{ width: `${(p.count * 100) / total}%`, background: p.color }} />
      ))}
    </span>
  );
}

function Legend({ slices, label }: { slices: Slice[]; label: string }) {
  const total = slices.reduce((n, s) => n + s.count, 0);
  return (
    <ul className="es-legend" aria-label={label}>
      {slices.map((s) => (
        <li key={s.key}>
          <span className="es-dot" style={{ background: s.color }} aria-hidden="true" />
          <span className="es-legend-name">{s.label}</span>
          <span className="num es-legend-count">{format(s.count)}</span>
          <span className="num es-legend-pct">{share(s.count, total)}</span>
        </li>
      ))}
    </ul>
  );
}

function Figures({ items }: { items: { value: string; label: string }[] }) {
  return (
    <dl className="es-figures">
      {items.map((f) => (
        <div key={f.label}><dt>{f.label}</dt><dd className="num">{f.value}</dd></div>
      ))}
    </dl>
  );
}

function EstateCard({ id, icon, title, action, children }: {
  id: string; icon: ReactNode; title: string; action?: ReactNode; children: ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="card section-pad es-card">
      <div className="section-bar section-bar--center">
        <h2 id={id} className="section-title es-title"><span className="es-icon" aria-hidden="true">{icon}</span>{title}</h2>
        {action}
      </div>
      {children}
    </section>
  );
}

export function EstateCards({ data }: { data: Overview }) {
  const [scope, setScope] = useState<"uploads" | "sources">("uploads");
  const families: Slice[] = data.source_families.map((f, i) => ({
    key: f.id, label: FAMILY_LABELS[f.id], count: f.count, color: SERIES[i % SERIES.length] }));
  const shapes: Slice[] = bySize(data.objects.shapes.map((s) => ({
    key: s.id, label: SHAPE_LABELS[s.id], count: s.count, color: SHAPE_COLOR[s.id] })));
  const cats = bySize(data.categories.map((c) => ({ id: c.id as OverviewCategory,
                                                    count: scope === "uploads" ? c.found : c.source_values })));
  const catTotal = cats.reduce((n, c) => n + c.count, 0);
  const d = data.discovery;
  const unit = scope === "uploads" ? "items in uploads" : "values in connected sources";

  return (
    <div className="es-grid">
      <EstateCard id="es-sources" icon={<Database />} title="Data Sources"
                  action={<Button variant="link" as={Link} to="/sources">View Data Sources</Button>}>
        <Figures items={[{ value: format(data.sources.connected), label: "Connected Sources" },
                         { value: format(families.length), label: "Source Types" }]} />
        {families.length === 0 ? (
          <p className="page-lede">No source is connected yet. Uploads are counted in the other cards.</p>
        ) : (
          <BarList slices={bySize(families)} label="Connected sources by type" />
        )}
      </EstateCard>

      <EstateCard id="es-objects" icon={<LayoutGrid />} title="Data Objects"
                  action={<Button variant="link" as={Link} to="/inventory">View Data Sources</Button>}>
        <Figures items={[{ value: format(data.objects.total), label: "Objects" },
                         { value: format(shapes.length), label: shapes.length === 1 ? "Shape" : "Shapes" }]} />
        {shapes.length === 0 ? (
          <p className="page-lede">No table, collection or file has been read yet.</p>
        ) : (
          <BarList slices={shapes} label="Objects by shape" />
        )}
        <p className="es-note">
          {format(data.objects.from_sources)} in connected sources (tables, collections, files, mailboxes),{" "}
          {format(data.objects.upload_files)} uploaded {data.objects.upload_files === 1 ? "file" : "files"}.
        </p>
      </EstateCard>

      <EstateCard id="es-cats" icon={<ShieldCheck />} title="Sensitive Data by Category"
                  action={<Button variant="link" as={Link} to={`/findings${scope === "sources" ? "?scope=sources" : ""}`}>View All Types</Button>}>
        <TabsList variant="line" className="tabs44" aria-label="Count found in">
          <TabsTrigger active={scope === "uploads"} onSelect={() => setScope("uploads")}>Uploads</TabsTrigger>
          <TabsTrigger active={scope === "sources"} onSelect={() => setScope("sources")}>Connected Sources</TabsTrigger>
        </TabsList>
        <Figures items={[{ value: format(catTotal), label: scope === "uploads" ? "Items Found" : "Values Found" },
                         { value: format(cats.filter((c) => c.count > 0).length), label: "Categories Found" },
                         scope === "uploads" ? { value: format(data.uploads.files), label: "Files Scanned" }
                           : { value: format(data.sources.connected), label: "Data Sources" }]} />
        <BarList label={`Found by category, ${unit}`}
                 slices={cats.map((c) => ({ key: c.id, label: CATEGORY_LABELS[c.id], count: c.count, color: `var(--cat-${c.id})` }))} />
        <p className="es-note">
          {scope === "uploads"
            ? `Items in uploads: each place a value was found. ${format(data.uploads.redacted)} of ${format(data.uploads.found)} redacted.`
            : "Values in connected sources: one per value and place, as their latest read found them. A scan never changes a source."}
          {" "}Counted apart from {scope === "uploads" ? "connected sources" : "uploads"}.
        </p>
      </EstateCard>

      <EstateCard id="es-discovery" icon={<ScanLine />} title="Discovery Coverage">
        <Figures items={[{ value: share(d.read_in_full, d.total), label: "Read in Full" },
                         { value: format(d.total), label: "Objects" },
                         { value: format(d.total - d.read_in_full), label: "Not Read in Full" }]} />
        {d.total === 0 ? (
          <p className="page-lede">Nothing has been read yet.</p>
        ) : (
          <>
            <SplitBar parts={READS.map((r) => ({ key: r.id, label: r.label, count: d[r.id], color: r.color }))} />
            <Legend slices={READS.map((r) => ({ key: r.id, label: r.label, count: d[r.id], color: r.color }))}
                    label="Objects by how far they were read" />
          </>
        )}
        <p className="es-note">A sampled table is read in part. Not read in full is never "no personal data".</p>
      </EstateCard>
    </div>
  );
}
