/**
 * The key numbers of one source's page and of the uploaded files (Desktop) as the user's 08b
 * draws them (web W132), each the W129 card:
 *
 * - its objects, split by findings needing action and none (every object of the source);
 * - Discovery Coverage: objects read (complete or sampled) of those listed;
 * - Data Elements Processed for a source with tables: columns read of listed (a data element is a
 *   column, the user's choice 1A, kept for 08b 2026-12-05); any other source shows its total size;
 * - Confidential Findings with their categories, and Show them (only the objects holding some).
 *
 * The uploaded files' findings are items in files, counted apart from the sources (web K15). The
 * pictures are decorative; the figures beside them are written out.
 */
import { Boxes, Database, ScanLine, ScanSearch, ShieldAlert } from "lucide-react";

import type { InventorySystem, InventoryUploadsPage, OverviewCategory } from "../api/types";
import { CATEGORY_SHORT } from "../categories";
import { compact } from "../format";
import { capital, discovered, percent, plural, sizeText } from "../pages/inventoryParts";
import { KpiCard, KpiLegend, KpiSplit } from "./KpiCard";

const format = (n: number) => n.toLocaleString("en-US");
const counted = (n: number, one: string) => `${format(n)} ${n === 1 ? one : plural(one)}`;
const CATEGORY_ORDER: OverviewCategory[] = ["pi", "phi", "pfi", "sens", "oid", "cred", "custom"];

/** Findings by category as one split bar and its legend, most first. */
function ByCategory({ counts, label }: { counts: Partial<Record<OverviewCategory, number>>; label: string }) {
  const parts = CATEGORY_ORDER.filter((c) => (counts[c] ?? 0) > 0)
    .sort((a, b) => (counts[b] ?? 0) - (counts[a] ?? 0));
  if (!parts.length) return null;
  return (
    <>
      <KpiSplit parts={parts.map((c) => ({ key: c, count: counts[c]!, color: `var(--cat-${c})`,
                                           tip: `${CATEGORY_SHORT[c]}: ${format(counts[c]!)}` }))} />
      <KpiLegend label={label} items={parts.slice(0, 3).map((c) => (
        { key: c, label: CATEGORY_SHORT[c], value: compact(counts[c]!), color: `var(--cat-${c})` }))} />
    </>
  );
}

function ShowAction({ nouns, active, onClick }: { nouns: string; active: boolean; onClick: () => void }) {
  return (
    <button type="button" className="kpi-action" aria-pressed={active} onClick={onClick}>
      {active ? "Showing" : `Show ${nouns.toLowerCase()}`}
    </button>
  );
}

function FoundSplit({ yes, no, nouns }: { yes: number; no: number; nouns: string }) {
  return (
    <>
      <KpiSplit parts={[{ key: "yes", count: yes, color: "var(--cat-sens)", tip: `Confidential found: ${format(yes)}` },
                        { key: "no", count: no, color: "var(--uncharted)", tip: `None found: ${format(no)}` }]} />
      <KpiLegend label={`${nouns} by findings`}
                 items={[{ key: "yes", label: "Confidential found", value: compact(yes), color: "var(--cat-sens)" },
                         { key: "no", label: "None found", value: compact(no), color: "var(--uncharted)" }]} />
    </>
  );
}

export function SourceKpis({ system, noun, found, onFound }: {
  system: InventorySystem; noun: string; found: "yes" | "no" | undefined; onFound: (found: "yes" | undefined) => void;
}) {
  const nouns = capital(plural(noun));
  const reach = system.coverage ? discovered(system.coverage) : null;
  const e = system.elements;
  const byCategory: Partial<Record<OverviewCategory, number>> = {};
  for (const t of system.types) {
    const c = t.category as OverviewCategory;
    if (!t.from_column_names && t.count) byCategory[c] = (byCategory[c] ?? 0) + t.count;
  }
  return (
    <section aria-label="Key numbers" className="kpis kpi-row">
      <KpiCard id="kpi-src-objects" icon={<Boxes />} tone="blue" title={nouns} value={format(system.objects)}>
        {system.found ? <FoundSplit yes={system.found.yes} no={system.found.no} nouns={nouns} />
          : <p className="kpi-sub">Listed in the latest scan</p>}
      </KpiCard>

      <KpiCard id="kpi-src-coverage" icon={<ScanSearch />} tone="green" title="Discovery Coverage"
               value={reach && reach.total ? percent(reach.read, reach.total) : "—"}
               chip={reach && reach.total ? { text: `${format(reach.read)} of ${counted(reach.total, noun)}`, tone: "green" } : null}>
        {reach && reach.total ? (
          <>
            <KpiSplit parts={[{ key: "read", count: reach.read, color: "var(--success)", tip: `Discovered: ${format(reach.read)}` },
                              { key: "left", count: reach.total - reach.read, color: "var(--warning)",
                                tip: `Not read in full: ${format(reach.total - reach.read)}` }]} />
            <KpiLegend label="Objects by discovery"
                       items={[{ key: "read", label: "Discovered", value: compact(reach.read), color: "var(--success)" },
                               { key: "left", label: "Not read in full", value: compact(reach.total - reach.read), color: "var(--warning)" }]} />
          </>
        ) : <p className="kpi-sub">Nothing listed yet.</p>}
      </KpiCard>

      {e ? (
        <KpiCard id="kpi-src-elements" icon={<ScanLine />} tone="blue" title="Data Elements Processed"
                 value={format(e.read)} chip={e.listed ? { text: `${percent(e.read, e.listed)} of listed`, tone: "blue" } : null}>
          <KpiSplit parts={[{ key: "read", count: e.read, color: "var(--cat-pi)", tip: `Read: ${counted(e.read, "column")}` },
                            { key: "left", count: e.listed - e.read, color: "var(--uncharted)", tip: `Not read: ${counted(e.listed - e.read, "column")}` }]} />
          <KpiLegend label="Data elements, columns in tables"
                     items={[{ key: "read", label: "Columns read", value: compact(e.read), color: "var(--cat-pi)" },
                             { key: "left", label: "Still to read", value: compact(e.listed - e.read), color: "var(--uncharted)" }]} />
        </KpiCard>
      ) : (
        <KpiCard id="kpi-src-size" icon={<Database />} tone="blue" title="Total Size" value={sizeText(system.size_bytes)}>
          <p className="kpi-sub">{system.size_bytes == null ? `Not recorded for ${plural(noun)}`
            : system.sized < system.objects ? `Recorded for ${format(system.sized)} of ${format(system.objects)}`
            : `Sum of the ${counted(system.objects, noun)}`}</p>
        </KpiCard>
      )}

      <KpiCard id="kpi-src-findings" icon={<ShieldAlert />} tone="violet" title="Confidential Findings"
               value={format(system.needs_action)} active={found === "yes"}
               action={system.needs_action > 0
                 ? <ShowAction nouns={nouns} active={found === "yes"} onClick={() => onFound(found === "yes" ? undefined : "yes")} /> : undefined}>
        {system.needs_action === 0 ? <p className="kpi-sub">None need action in the latest reads. That doesn't mean none are held.</p>
          : <ByCategory counts={byCategory} label="Findings by category" />}
      </KpiCard>
    </section>
  );
}

export function UploadKpis({ summary, found, onFound }: {
  summary: InventoryUploadsPage["summary"]; found: "yes" | "no" | undefined; onFound: (found: "yes" | undefined) => void;
}) {
  const c = summary.coverage;
  const scannedFiles = summary.found.yes + summary.found.no;  // a file whose scan finished
  return (
    <section aria-label="Key numbers" className="kpis kpi-row">
      <KpiCard id="kpi-up-files" icon={<Boxes />} tone="blue" title="Files" value={format(summary.files)}
               chip={summary.scans ? { text: `in ${counted(summary.scans, "scan")}`, tone: "blue" } : null}>
        <FoundSplit yes={summary.found.yes} no={summary.found.no} nouns="Files" />
      </KpiCard>

      <KpiCard id="kpi-up-coverage" icon={<ScanSearch />} tone="green" title="Discovery Coverage"
               value={summary.files ? percent(c.scanned, summary.files) : "—"}
               chip={summary.files ? { text: `${format(c.scanned)} of ${counted(summary.files, "file")}`, tone: "green" } : null}>
        {summary.files ? (
          <>
            <KpiSplit parts={[{ key: "scanned", count: c.scanned, color: "var(--success)", tip: `Scanned in full: ${format(c.scanned)}` },
                              { key: "partial", count: c.partial, color: "var(--warning)", tip: `Partly scanned: ${format(c.partial)}` },
                              { key: "failed", count: c.failed, color: "var(--destructive)", tip: `Failed: ${format(c.failed)}` },
                              { key: "not", count: c.not_scanned, color: "var(--uncharted)", tip: `Not scanned yet: ${format(c.not_scanned)}` }]} />
            <KpiLegend label="Files by discovery"
                       items={[{ key: "scanned", label: "Scanned", value: compact(c.scanned), color: "var(--success)" },
                               { key: "rest", label: "Not in full", value: compact(summary.files - c.scanned), color: "var(--warning)" }]} />
          </>
        ) : <p className="kpi-sub">No files uploaded yet.</p>}
      </KpiCard>

      <KpiCard id="kpi-up-size" icon={<Database />} tone="blue" title="Total Size" value={sizeText(summary.size_bytes)}>
        <p className="kpi-sub">{summary.files ? `Sum of the ${counted(summary.files, "file")}` : "No files uploaded yet."}</p>
      </KpiCard>

      <KpiCard id="kpi-up-findings" icon={<ShieldAlert />} tone="violet" title="Findings" value={format(summary.findings)}
               active={found === "yes"}
               action={summary.findings > 0
                 ? <ShowAction nouns="files" active={found === "yes"} onClick={() => onFound(found === "yes" ? undefined : "yes")} /> : undefined}>
        <p className="kpi-sub">Items in {counted(scannedFiles, "scanned file")}, counted apart from the sources</p>
        <ByCategory counts={summary.by_category} label="Items by category" />
      </KpiCard>
    </section>
  );
}
