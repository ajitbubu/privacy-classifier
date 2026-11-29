/**
 * Pieces the two Data Inventory screens share (web W63): the query kept in the address (read on
 * every render and on Back, written on every change, so a pasted link keeps the view), data-type
 * chips, risk, coverage and age cells, the inline owner edit for admins and the export menu.
 *
 * Rules carried here (docs/designs/data-inventory.md): nothing found is "None found" text, never
 * a risk badge; badges come only from status/badges.tsx; types seen only in an earlier read or
 * suggested by column names are marked as such; the export says what it holds.
 */
import { Download, Pencil, X } from "lucide-react";
import { type FormEvent, type KeyboardEvent, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { api, ApiError, downloadInventory, inventoryParams } from "../api/client";
import type {
  InventoryCoverage, InventoryOwner, InventoryQuery, InventoryRisk, InventoryType,
} from "../api/types";
import { useAnnounce } from "../components/Announcer";
import { errorCopy } from "../copy/errors";
import { Button, Select } from "../ds";
import { formatShortDateTime } from "../format";
import { type BadgeSpec, COVERAGE, INVENTORY, StatusBadge, TIER } from "../status/badges";
import { CoverageTexture } from "../status/CoverageTexture";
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
  };
  const update = (patch: Partial<InventoryQuery>) => {
    const next = { ...query, ...("offset" in patch ? {} : { offset: undefined }), ...patch };
    setParams(new URLSearchParams(inventoryParams(next)));
  };
  return [query, update, inventoryParams(query)];
}

export const isFiltered = (q: InventoryQuery) =>
  Boolean(q.type?.length || q.kind || q.shape || q.object_type || q.regulation || q.q
          || q.high_risk || q.not_fully_read);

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
export function ExportMenu({ query, count, noun, level, system, mailNote }: {
  query: InventoryQuery; count: number; noun: string; level: "systems" | "objects";
  system?: string; mailNote: boolean;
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
        <summary className="dsg-btn dsg-btn--outline" aria-busy={busy}>
          <Download aria-hidden="true" />
          {busy ? "Preparing…" : `Export ${counted(count, noun)}${filtered ? " (filtered)" : ""}`}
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
