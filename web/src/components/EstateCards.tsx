/**
 * The Overview's estate cards (web W111, after the user's dashboard picture): connected sources by
 * type, objects by shape, sensitive data by category, and how far everything was read.
 *
 * Only what the app records (DESIGN.md): no family the app cannot connect to (no 0 for a data lake
 * or a stream), no "data elements" figure. Upload items and source values stay apart (web K15):
 * the category card shows one or the other, chosen by a tab, never their sum. Every ring and gauge
 * is drawn beside a list holding the same numbers, which is what a screen reader reads.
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
const FAMILY_SHORT: Record<SourceFamily, string> = {
  relational: "Relational", file_storage: "File Storage", enterprise_apps: "Enterprise Apps",
  email_chat: "Email & Chat", non_relational: "Non-Relational", mainframe_legacy: "Mainframe",
  other: "Other",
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

/** A ring of slices; decorative, the legend beside it carries the numbers. */
export function Ring({ slices, center, sub }: { slices: Slice[]; center: string; sub: string }) {
  const r = 48;
  const c = 2 * Math.PI * r;
  const total = slices.reduce((n, s) => n + s.count, 0);
  let offset = 0;
  return (
    <div className="es-ring">
      <svg viewBox="0 0 120 120" aria-hidden="true" focusable="false">
        <circle cx="60" cy="60" r={r} className="es-ring-track" />
        {total > 0 && slices.map((s) => {
          const len = (s.count / total) * c;
          const arc = (
            <circle key={s.key} cx="60" cy="60" r={r} stroke={s.color} className="es-ring-slice"
                    strokeDasharray={`${len} ${c - len}`} strokeDashoffset={-offset}
                    transform="rotate(-90 60 60)" />
          );
          offset += len;
          return arc;
        })}
      </svg>
      <span className="es-ring-label"><strong>{center}</strong><span>{sub}</span></span>
    </div>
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
  const shapes: Slice[] = data.objects.shapes.map((s) => ({
    key: s.id, label: SHAPE_LABELS[s.id], count: s.count, color: SHAPE_COLOR[s.id] }));
  const topFamily = data.source_families[0];
  const topShape = data.objects.shapes.reduce<Overview["objects"]["shapes"][number] | undefined>(
    (best, s) => (!best || s.count > best.count ? s : best), undefined);
  const cats = data.categories.map((c) => ({ id: c.id as OverviewCategory,
                                             count: scope === "uploads" ? c.found : c.source_values,
                                             redacted: c.redacted }));
  const catTotal = cats.reduce((n, c) => n + c.count, 0);
  const catMax = Math.max(1, ...cats.map((c) => c.count));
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
          <div className="es-body">
            <Ring slices={families} center={share(topFamily.count, data.sources.connected)}
                  sub={FAMILY_SHORT[topFamily.id]} />
            <Legend slices={families} label="Connected sources by type" />
          </div>
        )}
      </EstateCard>

      <EstateCard id="es-objects" icon={<LayoutGrid />} title="Data Objects"
                  action={<Button variant="link" as={Link} to="/inventory">View Data Inventory</Button>}>
        <Figures items={[{ value: format(data.objects.total), label: "Objects" },
                         { value: format(shapes.length), label: shapes.length === 1 ? "Shape" : "Shapes" }]} />
        {!topShape ? (
          <p className="page-lede">No table, collection or file has been read yet.</p>
        ) : (
          <div className="es-body">
            <Ring slices={shapes} center={share(topShape.count, data.objects.total)} sub={SHAPE_LABELS[topShape.id]} />
            <Legend slices={shapes} label="Objects by shape" />
          </div>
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
        <ul className="es-bars" aria-label={`Found by category, ${unit}`}>
          {cats.map((c) => (
            <li key={c.id}>
              <span className="es-bar-name">{CATEGORY_LABELS[c.id]}</span>
              <span className="es-bar" aria-hidden="true">
                <span className={`sw-${c.id}`} style={{ width: `${(c.count * 100) / catMax}%` }} />
              </span>
              <span className="num es-legend-count">{format(c.count)}</span>
              <span className="num es-legend-pct">{share(c.count, catTotal)}</span>
            </li>
          ))}
        </ul>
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
            <Gauge parts={READS.map((r) => ({ key: r.id, label: r.label, count: d[r.id], color: r.color }))}
                   center={share(d.read_in_full, d.total)} sub="Read in full" />
            <Legend slices={READS.map((r) => ({ key: r.id, label: r.label, count: d[r.id], color: r.color }))}
                    label="Objects by how far they were read" />
          </>
        )}
        <p className="es-note">A sampled table is read in part. Not read in full is never "no personal data".</p>
      </EstateCard>
    </div>
  );
}

/** A half ring, its parts in order from the left; decorative like Ring. */
function Gauge({ parts, center, sub }: { parts: Slice[]; center: string; sub: string }) {
  const total = parts.reduce((n, p) => n + p.count, 0);
  let offset = 0;
  return (
    <div className="es-gauge">
      <svg viewBox="0 0 220 120" aria-hidden="true" focusable="false">
        <path d="M 20 110 A 90 90 0 0 1 200 110" pathLength={100} className="es-gauge-track" />
        {total > 0 && parts.map((p) => {
          const len = (p.count / total) * 100;
          const arc = (
            <path key={p.key} d="M 20 110 A 90 90 0 0 1 200 110" pathLength={100} stroke={p.color}
                  className="es-gauge-part" strokeDasharray={`${len} ${100 - len}`} strokeDashoffset={-offset} />
          );
          offset += len;
          return arc;
        })}
      </svg>
      <span className="es-gauge-label"><strong>{center}</strong><span>{sub}</span></span>
    </div>
  );
}
