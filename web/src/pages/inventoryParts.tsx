/**
 * Pieces the two Data Inventory screens share (web W63): the query kept in the address (read on
 * every render and on Back, written on every change, so a pasted link keeps the view), data-type
 * chips, risk, coverage and age cells, the inline owner edit for admins and the export menu.
 *
 * Rules carried here (docs/designs/data-inventory.md): nothing found is "None found" text, never
 * a risk badge; badges come only from status/badges.tsx; types seen only in an earlier read or
 * suggested by column names are marked as such; the export says what it holds.
 */
import { ChevronLeft, ChevronRight, Download, Pencil, X } from "lucide-react";
import { type FormEvent, type KeyboardEvent, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { api, ApiError, downloadInventory, inventoryParams } from "../api/client";
import type {
  InventoryCoverage, InventoryCoverageClass, InventoryOwner, InventoryQuery, InventoryRisk, InventoryStatus,
  InventorySystem, InventoryType, OverviewCategory, SourceFamily, SourceSort, SourceView,
} from "../api/types";
import { CATEGORY_SHORT } from "../categories";
import { useAnnounce } from "../components/Announcer";
import { describeSchedule } from "../components/ScheduleEditor";
import { errorCopy } from "../copy/errors";
import { Button, Select } from "../ds";
import { formatBytes, formatShortDateTime } from "../format";
import { type BadgeSpec, COVERAGE, INVENTORY, StatusBadge, TIER } from "../status/badges";
import { CoverageTexture } from "../status/CoverageTexture";
import { scheduleText } from "./RunningScans";
import { CONNECTORS } from "./Sources";

export const SHAPE_LABEL: Record<string, string> = {
  structured: "Structured", semi_structured: "Semi-structured", unstructured: "Unstructured",
  mixed: "Mixed (archive)", unknown: "Unknown shape",
};
export const TYPE_LABEL: Record<string, string> = {
  table: "Table", collection: "Collection", message: "Message", record_file: "Record file",
  file: "File", mailbox: "Mailbox",
};
export const GROUP_LABEL: Record<string, string> = {
  kind: "Kind", shape: "Shape", object_type: "Object type", regulation: "Candidate regulation",
};
export const OLD_AFTER_DAYS = 30;  // a read older than this is marked (design DD12)
const DAY_MS = 86_400_000;
const format = (n: number) => n.toLocaleString("en-US");
/** "1 system", "2 systems": a count with its noun. */
export const counted = (n: number, noun: string) => `${format(n)} ${n === 1 ? noun : `${noun}s`}`;

/** A source kind's plain name and logo, from the Sources page's own list (never a copy). */
export function kindOf(kind: string) {
  const connector = CONNECTORS.find((c) => c.kind === kind);
  return { name: connector?.name ?? kind, Icon: connector?.icon ?? null };
}

/** The inventory query in the address. `update` writes a change; any change but paging starts
 *  again at the first page. */
export function useInventoryQuery(): [InventoryQuery, (patch: Partial<InventoryQuery>) => void, string] {
  const [params, setParams] = useSearchParams();
  const get = (key: string) => params.get(key) ?? undefined;
  const query: InventoryQuery = {
    type: params.getAll("type"), kind: get("kind"), shape: get("shape"),
    object_type: get("object_type"), regulation: get("regulation"), q: get("q"),
    high_risk: params.get("high_risk") === "true", not_fully_read: params.get("not_fully_read") === "true",
    group: get("group"), value: get("value"), offset: Number(params.get("offset") ?? 0) || undefined,
    limit: LIMITS.includes(Number(params.get("limit"))) ? Number(params.get("limit")) : undefined,
    tab: params.get("tab") === "objects" || params.get("tab") === "applications" ? params.get("tab") as "objects" | "applications" : undefined,
    // web W115
    status: (STATUSES as string[]).includes(params.get("status") ?? "") ? params.get("status") as InventoryStatus : undefined,
    system: get("system"), family: get("family"), health: get("health"),
    view: params.get("view") === "ownership" || params.get("view") === "all" ? params.get("view") as "ownership" | "all" : undefined,
    // web W119: the API refuses an unknown application or hosting (inventory_unknown_*)
    application: get("application"), organization: get("organization"), department: get("department"),
    hosting: get("hosting") as InventoryQuery["hosting"],
    // web W130: the Data Sources tab's order (confidential, most first, when unset)
    sort: ["coverage", "elements"].includes(params.get("sort") ?? "") ? params.get("sort") as SourceSort : undefined,
    dir: params.get("dir") === "asc" || params.get("dir") === "desc" ? params.get("dir") as "asc" | "desc" : undefined,
    // web W132: a source's own filters; the API refuses an unknown category or extension
    found: params.get("found") === "yes" || params.get("found") === "no" ? params.get("found") as "yes" | "no" : undefined,
    category: get("category") as InventoryQuery["category"], ext: get("ext"),
  };
  const update = (patch: Partial<InventoryQuery>) => {
    const next = { ...query, ...("offset" in patch && !("limit" in patch) ? {} : { offset: undefined }), ...patch };
    setParams(new URLSearchParams(inventoryParams(next)));
  };
  return [query, update, inventoryParams(query)];
}

export const isFiltered = (q: InventoryQuery) =>
  Boolean(q.type?.length || q.kind || q.shape || q.object_type || q.regulation || q.q
          || q.high_risk || q.not_fully_read || q.application || q.organization || q.department || q.hosting);

/** Up to three type names (risk tier, then most findings), then "+N" opening the rest. */
export function TypeChips({ types }: { types: InventoryType[] }) {
  const [open, setOpen] = useState(false);
  if (types.length === 0) return null;
  const shown = types.slice(0, 3);
  const rest = types.length - shown.length;
  const describe = (t: InventoryType) =>
    t.unverified ? `${t.name} (not seen in the latest read)`
      : t.from_column_names ? `${t.name} (from column names)` : t.name;
  return (
    <span className="inv-chips">
      {shown.map((t) => <TypeChip key={t.entity} type={t} />)}
      {rest > 0 && (
        <button type="button" className="inv-more" aria-expanded={open}
                aria-label={`All ${types.length} data types: ${types.map(describe).join(", ")}`}
                onClick={() => setOpen(!open)}>+{rest}</button>
      )}
      {open && (
        <ul className="inv-more-list">
          {types.map((t) => <li key={t.entity}><TypeChip type={t} /></li>)}
        </ul>
      )}
    </span>
  );
}

function TypeChip({ type }: { type: InventoryType }) {
  const note = type.unverified ? "not seen in the latest read"
    : type.from_column_names ? "from column names" : null;
  return (
    <span className={`cchip cchip--${type.category}${note ? " cchip--marked" : ""}`} title={note ?? undefined}>
      <span className="cchip-dot" aria-hidden="true" />{type.name}
      {note && <span className="sr-only"> ({note})</span>}
    </span>
  );
}

/** Risk: a badge for a found tier or column names only; "None found" text otherwise. */
export function RiskCell({ risk }: { risk: InventoryRisk | null }) {
  if (risk === "RESTRICTED" || risk === "CONFIDENTIAL") return <StatusBadge spec={TIER[risk]} />;
  if (risk === "column_names_only") return <StatusBadge spec={INVENTORY.column_names_only} />;
  if (risk === "none_found") return <span className="cell-sub">None found</span>;
  return <span className="cell-sub">—</span>;
}

/** Coverage: the worst state, with counts when several objects stand behind it; the texture
 *  (web W64) sits beside the badge that names it. */
export function CoverageCell({ coverage }: { coverage: InventoryCoverage | null }) {
  if (!coverage) return <span className="cell-sub">—</span>;
  const { worst, counts, sample } = coverage;
  if (worst === "none_listed") return <StatusBadge spec={INVENTORY.none_listed} />;  // web W65
  const total = Object.values(counts).reduce((a, b) => a + b, 0);
  const textured = (spec: BadgeSpec) => (
    <span className="cov-badge"><CoverageTexture kind={worst} /><StatusBadge spec={spec} /></span>);
  if (worst === "sampled") {
    const label = sample ? `Sampled · ${sample.read} of ${sample.total} rows` : "Sampled";
    return textured({ ...INVENTORY.sampled, label });
  }
  if (worst === "metadata_only") return textured(INVENTORY.column_names_only);
  if (worst === "complete") return textured(COVERAGE.scanned);
  const spec = worst === "failed" ? COVERAGE.failed : COVERAGE.partial;
  return (
    <span className="cell-stack">
      {textured(spec)}
      {total > 1 && <span className="cell-sub">{format(counts.failed)} failed, {format(counts.partial)} partly read of {format(total)}</span>}
    </span>
  );
}

/** When it was last read; a warning badge with its age past OLD_AFTER_DAYS. */
export function LastScanned({ ms, now = Date.now() }: { ms: number | null; now?: number }) {
  if (ms == null) return <span className="cell-sub">—</span>;
  const days = Math.floor((now - ms) / DAY_MS);
  if (days > OLD_AFTER_DAYS) return <StatusBadge spec={{ ...INVENTORY.old, label: `${days} days ago` }} />;
  return <span className="cell-sub">{formatShortDateTime(ms, now)}</span>;
}

/** The owner, with an inline edit for admins: Enter or Save sends it and waits for the server
 *  (the write is audited); Escape cancels and returns focus to the button. */
export function OwnerCell({ system, owner, canEdit, onSaved, className = "" }: {
  system: string; owner: InventoryOwner | null; canEdit: boolean;
  onSaved: (owner: InventoryOwner) => void; className?: string;
}) {
  const announce = useAnnounce();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(owner?.owner ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => { if (editing) input.current?.focus(); }, [editing]);

  function cancel() {
    setEditing(false);
    setError(null);
    setText(owner?.owner ?? "");
    requestAnimationFrame(() => button.current?.focus());
  }
  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const saved = await api.setSourceOwner(system, text);
      announce(`Owner of ${system} set.`);
      setEditing(false);
      onSaved({ owner: saved.owner, set_by: saved.set_by, set_ms: saved.set_ms });
      requestAnimationFrame(() => button.current?.focus());
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setError(`${copy.title} ${copy.fix}`);
    } finally {
      setBusy(false);
    }
  }
  const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") { event.preventDefault(); cancel(); } };

  if (editing) {
    return (
      <form className={`inv-owner-form ${className}`.trim()} onSubmit={save} onKeyDown={onKey}>
        {/* a plain input in the DS style: the DS Input does not pass a ref through */}
        <input ref={input} className="dsg-input" aria-label={`Owner of ${system}`} value={text}
               maxLength={200} autoComplete="off" disabled={busy}
               onChange={(e) => setText(e.target.value)} />
        <span className="cell-sub num" aria-live="polite">{text.length}/200</span>
        <Button type="submit" size="sm" disabled={busy}>{busy ? "Saving…" : "Save"}</Button>
        <Button type="button" size="sm" variant="ghost" onClick={cancel} aria-label="Cancel"><X aria-hidden="true" /></Button>
        {error && <p role="alert" className="inline-error">{error}</p>}
      </form>
    );
  }
  return (
    <span className={`inv-owner ${className}`.trim()}>
      {owner ? <span>{owner.owner}</span>
        : <span className="cell-sub">{canEdit ? "Not set" : "No owner · an admin can set this"}</span>}
      {canEdit && (
        <button ref={button} type="button" className="inv-owner-edit"
                aria-label={owner ? `Change owner of ${system}` : `Set owner of ${system}`}
                onClick={() => { setText(owner?.owner ?? ""); setEditing(true); }}>
          <Pencil aria-hidden="true" />{owner ? null : <span>Set owner</span>}
        </button>
      )}
    </span>
  );
}

/** The data-type filter: the chosen types (any of them) as removable chips, and a list to add
 *  one more from the types present. */
export function TypeFilter({ present, chosen, onChange }: {
  present: { entity: string; name: string }[]; chosen: string[]; onChange: (types: string[]) => void;
}) {
  const name = (entity: string) => present.find((p) => p.entity === entity)?.name ?? entity;
  const options = present.filter((p) => !chosen.includes(p.entity))
    .map((p) => ({ value: p.entity, label: p.name }));
  return (
    <span className="inv-typefilter">
      {chosen.map((entity) => (
        <button key={entity} type="button" className="inv-typechip" aria-label={`Remove ${name(entity)} from the filter`}
                onClick={() => onChange(chosen.filter((e) => e !== entity))}>
          {name(entity)} <X aria-hidden="true" />
        </button>
      ))}
      <Select size="lg" value="" aria-label="Data type"
              options={[{ value: "", label: chosen.length ? "Or another data type" : "Any data type" }, ...options]}
              onValueChange={(v: string) => v && onChange([...chosen, v])} />
    </span>
  );
}

/** "Export N systems" (or objects): a menu of XLSX and CSV, fetched so it can say "Preparing…"
 *  and show a failure. Admins are told their file carries mailbox addresses. */
export function ExportMenu({ query, count, noun, level, system, mailNote, label }: {
  query: InventoryQuery; count: number; noun: string; level: "systems" | "objects";
  system?: string; mailNote: boolean;
  /** web W114: the design's "Download Report", the same export */
  label?: string;
}) {
  const announce = useAnnounce();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const filtered = isFiltered(query);
  async function run(formatName: "csv" | "xlsx") {
    setBusy(true);
    setError(null);
    try {
      const { blob, name } = await downloadInventory(query, formatName, level, system);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = name;
      link.click();
      URL.revokeObjectURL(url);
      announce(`Export ready: ${name}.`);
    } catch (caught) {
      setError(errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error").title);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="inv-export">
      <details className="inv-export-menu">
        <summary className={`dsg-btn ${label ? "dsg-btn--default" : "dsg-btn--outline"}`} aria-busy={busy}>
          <Download aria-hidden="true" />
          {busy ? "Preparing…" : label ?? `Export ${counted(count, noun)}${filtered ? " (filtered)" : ""}`}
        </summary>
        <div className="inv-export-items">
          <button type="button" disabled={busy} onClick={() => void run("xlsx")}>XLSX (systems, objects, notes)</button>
          <button type="button" disabled={busy} onClick={() => void run("csv")}>CSV (this list)</button>
        </div>
      </details>
      {mailNote && <span className="cell-sub">Includes mailbox addresses</span>}
      {error && <p role="alert" className="inline-error">{error}</p>}
    </div>
  );
}

export const showing = (offset: number, shown: number, total: number) =>
  `Showing ${format(total ? offset + 1 : 0)}–${format(offset + shown)} of ${format(total)}`;


// --- web W114: the Data Ecosystem design's pieces ------------------------------------------

/** Rows per page the inventory offers (inventory.LIMITS on the server, but 200). */
export const LIMITS = [10, 25, 50, 100];
export const DEFAULT_LIMIT = 10;

/** A source's family, one source at a time (the Overview's card names them in the plural). */
export const FAMILY_LABEL: Record<SourceFamily, string> = {
  relational: "Relational Database", file_storage: "File Storage & Content",
  enterprise_apps: "Enterprise & SaaS Apps", email_chat: "Email & Chat",
  non_relational: "Non-Relational Store", mainframe_legacy: "Mainframe & Legacy", other: "Other",
};

/** What a source's objects are called, for "4 of 6 tables". */
export function objectNoun(kind: string, family: SourceFamily): string {
  if (kind === "m365mail") return "mailbox";
  if (kind === "mongodb") return "collection";
  if (family === "relational" || kind === "db2i") return "table";
  if (family === "file_storage") return "file";
  return "object";
}
const nouns = (n: number, noun: string) => (n === 1 ? noun : noun === "mailbox" ? "mailboxes" : `${noun}s`);

/** A size the connector recorded, or a dash: a table's size is never guessed. */
export const sizeText = (bytes: number | null) => (bytes == null ? "—" : formatBytes(bytes));

/** Discovered = read in full or sampled as set up; partly read, column names only and failed
 *  reads are not. */
export function discovered(coverage: InventoryCoverage): { read: number; total: number } {
  const total = Object.values(coverage.counts).reduce((a, b) => a + b, 0);
  return { read: coverage.counts.complete + coverage.counts.sampled, total };
}
export function percent(part: number, total: number): string {
  if (!total) return "0%";
  const pct = Math.floor((part * 100) / total);  // never rounded up to 100% with one left
  return part > 0 && pct === 0 ? "<1%" : `${pct}%`;
}

/** Discovery Coverage: the share discovered, then "4 of 6 tables". */
export function CoverageShare({ coverage, noun }: { coverage: InventoryCoverage | null; noun: string }) {
  if (!coverage) return <span className="cell-sub">—</span>;
  if (coverage.worst === "none_listed") return <StatusBadge spec={INVENTORY.none_listed} />;
  const { read, total } = discovered(coverage);
  return (
    <span className="cell-stack">
      <span className="cell-strong num">{percent(read, total)}</span>
      <span className="cell-sub">{format(read)} of {format(total)} {nouns(total, noun)}</span>
    </span>
  );
}

/** One object's latest read as a status, with what it means underneath. Never success-coloured:
 *  being read is a fact, not a clean bill (ui design 2A). web W115: the design's words,
 *  "Discovered" for a full read; "Partly read", not "In progress": the inventory knows how far
 *  the latest read got, not whether a scan is running now. */
export function DiscoveryStatus({ coverage, noun = "row", detail = false }: {
  coverage: InventoryCoverage; noun?: string; detail?: boolean;
}) {
  const { worst, sample, counts } = coverage;
  const reads = Object.values(counts).reduce((a, b) => a + b, 0);
  const spec = worst === "complete" ? INVENTORY.discovered : worst === "sampled" ? INVENTORY.sampled
    : worst === "metadata_only" ? INVENTORY.column_names_only : worst === "failed" ? COVERAGE.failed
    : worst === "none_listed" ? INVENTORY.none_listed : INVENTORY.partly_read;
  const note = !detail ? null
    : worst === "sampled" ? (sample?.total ? `${sample.read} of ${sample.total} ${noun}s read` : "A sample was read")
    : worst === "metadata_only" ? "Column names read; no values"
    : (worst === "partial" || worst === "failed") && reads > 1
      ? `${format(counts.failed)} failed, ${format(counts.partial)} partly read of ${format(reads)}`
    : worst === "partial" ? "Part of it could not be read"
    : worst === "failed" ? "The latest read failed. Run Discovery to try again."
    : null;
  return (
    <span className="cell-stack">
      <span><StatusBadge spec={spec} /></span>
      {note && <span className="cell-sub">{note}</span>}
    </span>
  );
}

// --- web W115: the Data Ecosystem redesign's pieces ----------------------------------------

export const STATUSES: InventoryStatus[] = ["discovered", "partly_read", "failed"];
export const STATUS_LABEL: Record<InventoryStatus, string> = {
  discovered: "Discovered", partly_read: "Partly read", failed: "Failed",
};

/** Plural of an object noun: "tables", "mailboxes". */
export const plural = (noun: string) => (noun === "mailbox" ? "mailboxes" : `${noun}s`);
export const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** A source's state in a word, and why (the design's Status column). Needs attention: a read
 *  failed or nobody owns it; partly discovered: some objects not read in full or sampled. */
export type SourceHealth = "attention" | "partly" | "discovered" | "not_scanned" | "nothing_listed";
export const HEALTH_LABEL: Record<SourceHealth, string> = {
  attention: "Needs attention", partly: "Partly discovered", discovered: "Discovered",
  not_scanned: "Not scanned yet", nothing_listed: "Nothing listed",
};
/** web W130 (08's Need Attention): a source whose objects are read less than this is flagged. */
export const COVERAGE_TARGET = 80;

/** web W130: a source's share of objects read (complete or sampled), null before a listing. */
export function coverageShare(row: InventorySystem): number | null {
  if (!row.coverage || row.coverage.worst === "none_listed") return null;
  const { read, total } = discovered(row.coverage);
  return total ? read / total : null;
}

const SORT_DEFAULT_DIR: Record<SourceSort, "asc" | "desc"> = { confidential: "desc", coverage: "asc", elements: "desc" };
export const sortDir = (sort: SourceSort, dir?: "asc" | "desc") => dir ?? SORT_DEFAULT_DIR[sort];

/** web W130: the Data Sources order: scanned first (not yet, then no longer scanned, last), then
 *  the chosen column (a source with no value for it after those with one), then the name. */
export function sourceOrder(sort: SourceSort = "confidential", dir?: "asc" | "desc") {
  const rank = { scanned: 0, not_scanned_yet: 1, no_longer_scanned: 2 } as const;
  const value = (r: InventorySystem): number | null =>
    sort === "confidential" ? r.needs_action : sort === "coverage" ? coverageShare(r) : r.elements?.read ?? null;
  const sign = sortDir(sort, dir) === "asc" ? 1 : -1;
  return (a: InventorySystem, b: InventorySystem) => {
    const va = value(a), vb = value(b);
    return rank[a.state] - rank[b.state]
      || (va === null ? 1 : 0) - (vb === null ? 1 : 0)
      || (va !== null && vb !== null ? (va - vb) * sign : 0)
      || a.name.localeCompare(b.name);
  };
}

export function sourceHealth(row: InventorySystem): { health: SourceHealth; reasons: string[] } {
  if (row.state === "not_scanned_yet" || !row.coverage) {
    return { health: "not_scanned", reasons: ["Its objects appear after the first scan"] };
  }
  if (row.coverage.worst === "none_listed") return { health: "nothing_listed", reasons: ["The latest scan listed nothing"] };
  const noun = objectNoun(row.kind, row.family);
  const { read, total } = discovered(row.coverage);
  const failed = row.coverage.counts.failed;
  const reasons = [
    failed ? `${format(failed)} ${failed === 1 ? noun : plural(noun)} failed to read` : null,
    row.run_state === "failed" ? "The last run failed" : null,
    // web W130 (08): the design's coverage target
    total && read * 100 < COVERAGE_TARGET * total ? `Coverage ${percent(read, total)}, below the ${COVERAGE_TARGET}% target` : null,
    row.owner ? null : "No owner",
  ].filter((r): r is string => Boolean(r));
  if (reasons.length) return { health: "attention", reasons };
  if (read < total) {
    const left = total - read;
    return { health: "partly", reasons: [`${format(left)} ${left === 1 ? noun : plural(noun)} not read in full`] };
  }
  return { health: "discovered", reasons: [`All ${format(total)} ${total === 1 ? noun : plural(noun)} read`] };
}
export function HealthBadge({ health }: { health: SourceHealth }) {
  const spec = health === "attention" ? INVENTORY.needs_attention : health === "partly" ? INVENTORY.partly_discovered
    : health === "discovered" ? INVENTORY.discovered : health === "nothing_listed" ? INVENTORY.none_listed
    : INVENTORY.not_scanned_yet;
  return <StatusBadge spec={spec} />;
}

/** A share as a bar beside its figure (the design's Discovery Coverage). Decorative: the
 *  figure and "4 of 6 tables" are the text. */
export function ShareBar({ part, total }: { part: number; total: number }) {
  const width = total ? Math.min(100, (part * 100) / total) : 0;
  // web W118: the figures on hover too; they are written beside the bar
  return <span className="inv-bar-host" data-tip={`${part.toLocaleString("en-US")} of ${total.toLocaleString("en-US")}`}>
    <span className="inv-bar" aria-hidden="true"><span style={{ width: `${width}%` }} /></span></span>;
}

/** Findings by category, as the design's chips: "PI 41", "PFI 18" (standing findings, column
 *  names never counted). */
export function CategoryCounts({ types }: { types: InventoryType[] }) {
  const tally = new Map<string, number>();
  for (const t of types) if (!t.from_column_names && t.count) tally.set(t.category, (tally.get(t.category) ?? 0) + t.count);
  const items = [...tally.entries()].sort((a, b) => b[1] - a[1]);
  if (!items.length) return null;
  return (
    <span className="inv-chips" aria-label={`By category: ${items.map(([c, n]) => `${categoryShort(c)} ${format(n)}`).join(", ")}`}>
      {items.map(([c, n]) => (
        <span key={c} className={`cchip cchip--sm cchip--${c}`} aria-hidden="true">{categoryShort(c)} <span className="num">{format(n)}</span></span>
      ))}
    </span>
  );
}
export const categoryShort = (c: string) => CATEGORY_SHORT[c as OverviewCategory] ?? c;

/** A file's kind from its name's extension: the short tag and the words (the design's XLS chip,
 *  "Excel workbook"). */
const FILE_KINDS: [string[], string, string][] = [
  [[".xlsx", ".xls"], "XLS", "Excel workbook"], [[".csv"], "CSV", "CSV file"], [[".pdf"], "PDF", "PDF document"],
  [[".docx", ".doc"], "DOC", "Word document"], [[".pptx", ".ppt"], "PPT", "PowerPoint deck"], [[".eml", ".msg"], "EML", "Email"],
  [[".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp", ".heic", ".heif", ".svg"], "IMG", "Image"], [[".dcm"], "DCM", "Medical image"],
  [[".txt", ".md", ".log", ".rtf"], "TXT", "Text file"], [[".json", ".jsonl", ".xml", ".yaml", ".yml"], "DATA", "Data file"],
  [[".html", ".htm"], "HTML", "Web page"], [[".zip"], "ZIP", "ZIP archive"], [[".parquet", ".avro"], "DATA", "Columnar data"],
];
export function fileKind(name: string): { tag: string; words: string } | null {
  const lower = name.toLowerCase();
  const dot = lower.lastIndexOf(".");
  if (dot < 0) return null;
  const ext = lower.slice(dot);
  const found = FILE_KINDS.find(([exts]) => exts.includes(ext));
  return found ? { tag: found[1], words: found[2] } : null;
}

/** What a column of records is called for a source's objects. */
export function recordsNoun(objectType: string): string {
  if (objectType === "table") return "Rows";
  if (objectType === "collection") return "Documents";
  if (objectType === "mailbox") return "Messages";
  return "Records";
}

/** When a source runs, as the Sources page says it. */
export function scheduleOf(source: SourceView | undefined): string {
  if (!source) return "—";
  if (source.schedule_on === false) return "Schedule off";
  if (source.schedule.at) return describeSchedule(source.schedule.at);
  // added in this app with no schedule: it runs when someone asks (Scan Now)
  if ((source.saved_source || source.folder_source) && source.schedule.interval_minutes == null) return "Not scheduled";
  return scheduleText(source.schedule);
}

/** Page numbers to offer: the first, the last, and the current one with its neighbours. */
export function pageNumbers(current: number, count: number): (number | null)[] {
  const wanted = new Set([1, count, current - 1, current, current + 1].filter((n) => n >= 1 && n <= count));
  const out: (number | null)[] = [];
  let last = 0;
  for (const n of [...wanted].sort((a, b) => a - b)) {
    if (n - last > 1) out.push(null);
    out.push(n);
    last = n;
  }
  return out;
}

/** "Showing 1–10 of 71", rows per page, and the pages. */
export function Pager({ offset, shown, total, limit, onOffset, onLimit, noun }: {
  offset: number; shown: number; total: number; limit: number; noun: string;
  onOffset: (offset: number) => void; onLimit: (limit: number) => void;
}) {
  const count = Math.max(1, Math.ceil(total / limit));
  const current = Math.floor(offset / limit) + 1;
  return (
    <div className="fd-pages inv-pager">
      <p className="num cell-sub">{showing(offset, shown, total)} {noun}</p>
      <div className="inv-pager-right">
        <label className="inv-rows"><span className="cell-sub">Rows per page</span>
          <Select aria-label="Rows per page" value={String(limit)}
                  options={LIMITS.map((n) => ({ value: String(n), label: String(n) }))}
                  onValueChange={(v: string) => onLimit(Number(v))} /></label>
        <nav className="fd-page-btns" aria-label="Pagination">
          <Button variant="ghost" size="icon" aria-label="Previous page" disabled={current <= 1}
                  onClick={() => onOffset((current - 2) * limit)}><ChevronLeft aria-hidden="true" /></Button>
          {pageNumbers(current, count).map((n, i) => n === null
            ? <span key={`gap${i}`} className="inv-page-gap" aria-hidden="true">…</span>
            : <button key={n} type="button" className="inv-page" aria-current={n === current ? "page" : undefined}
                      aria-label={`Page ${n}`} onClick={() => onOffset((n - 1) * limit)}>{n}</button>)}
          <Button variant="ghost" size="icon" aria-label="Next page" disabled={current >= count}
                  onClick={() => onOffset(current * limit)}><ChevronRight aria-hidden="true" /></Button>
        </nav>
      </div>
    </div>
  );
}
