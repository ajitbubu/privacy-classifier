/**
 * The Data Inventory (web W63): the privacy officer's live replacement for the spreadsheet of
 * where personal data lives, one row per system (scheduled source), worst risk first, then the
 * systems not scanned yet, then those no longer scanned. Opening a system shows its objects
 * (InventorySystem). Counts, data types and masked names only; never a value.
 *
 * The view lives in the address (filters, group, open group), so Back and a pasted link keep it.
 * It loads when opened and on Refresh; it never polls (the data changes when a scan finishes).
 */
import { RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { InventoryPage, InventorySystem, InventoryOwner } from "../api/types";
import { useAnnounce } from "../components/Announcer";
import { PageHeader } from "../components/PageHeader";
import { errorCopy } from "../copy/errors";
import { Button, SearchField, Select, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { formatShortDateTime } from "../format";
import { usePoll } from "../hooks/usePoll";
import { useCan } from "../session/SessionGate";
import { INVENTORY, StatusBadge } from "../status/badges";
import {
  counted, CoverageCell, ExportMenu, GROUP_LABEL, isFiltered, kindOf, LastScanned, OwnerCell, RiskCell,
  TYPE_LABEL, TypeChips, TypeFilter, useInventoryQuery,
} from "./inventoryParts";
import { CONNECTORS } from "./Sources";

const format = (n: number) => n.toLocaleString("en-US");
/** The system link last opened, so Back can return focus to it (design DD18). */
let lastOpened: string | null = null;

export function findingsLink(sourceId: string | null) {
  return sourceId ? `/findings?scope=sources&status=needs_action&source=${encodeURIComponent(sourceId)}` : null;
}

export function NeedsAction({ count, sourceId }: { count: number; sourceId: string | null }) {
  const to = findingsLink(sourceId);
  if (!to || count === 0) return <span className="num">{format(count)}</span>;
  return <Link className="num" to={to} aria-label={`${format(count)} findings need action: open them in Findings`}>{format(count)}</Link>;
}

function SystemName({ row, types }: { row: InventorySystem; types: string[] }) {
  const { name: kindName, Icon } = kindOf(row.kind);
  // the chosen data types carry over, so the system opens on the objects holding them
  const carried = types.length ? `?${new URLSearchParams(types.map((t) => ["type", t]))}` : "";
  return (
    <span className="cell-stack">
      <span className="inv-name">
        <Link to={`/inventory/sources/${encodeURIComponent(row.name)}${carried}`} data-system-link={row.name}
              state={{ objects: row.objects }} onClick={() => { lastOpened = row.name; }}>{row.name}</Link>
        {row.run_state && <StatusBadge spec={INVENTORY[row.run_state]} />}
      </span>
      <span className="cell-sub inv-kind">{Icon && <Icon aria-hidden="true" />}{kindName}</span>
      {row.state === "no_longer_scanned" && row.deleted_ms != null && (
        <span className="cell-sub">No longer scanned since {formatShortDateTime(row.deleted_ms)}</span>
      )}
      {/* 768-1199 px: coverage and last scanned fold in here (design DD17) */}
      <span className="cell-sub inv-fold"><CoverageCell coverage={row.coverage} /> <LastScanned ms={row.newest_ms} /></span>
    </span>
  );
}

function SystemsTable({ rows, label, canEdit, onOwner, types, picked, onPick }: {
  rows: InventorySystem[]; label: string; canEdit: boolean; types: string[];
  onOwner: (name: string, owner: InventoryOwner) => void;
  /** web W76: the system shown in the detail panel, and how to choose another */
  picked?: string | null; onPick?: (name: string) => void;
}) {
  return (
    <div className="inv-table">
      <Table aria-label={label}>
        <TableHeader>
          <TableRow>
            <TableHead className="cell-first">System</TableHead>
            <TableHead>Data types</TableHead>
            <TableHead>Risk</TableHead>
            <TableHead className="num" title="Findings nobody has marked not sensitive">Needs action</TableHead>
            <TableHead>Owner</TableHead>
            <TableHead className="inv-col-wide">Coverage</TableHead>
            <TableHead className="inv-col-wide cell-last">Last scanned</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row) => (
            <TableRow key={row.name} className={[row.state === "no_longer_scanned" ? "inv-row--muted" : "",
                                                 picked === row.name ? "inv-row--picked" : ""].join(" ").trim() || undefined}>
              <TableCell className="cell-first">
                <SystemName row={row} types={types} />
                {onPick && row.state === "scanned" && (
                  <button type="button" className="inv-pick" aria-pressed={picked === row.name}
                          aria-label={`Show ${row.name}'s objects`} onClick={() => onPick(row.name)}>Details</button>
                )}
              </TableCell>
              <TableCell>
                {row.state === "not_scanned_yet" ? <StatusBadge spec={INVENTORY.not_scanned_yet} />
                  : <TypeChips types={row.types} />}
                {row.state === "no_longer_scanned" && <StatusBadge spec={INVENTORY.no_longer_scanned} />}
              </TableCell>
              <TableCell><RiskCell risk={row.risk} /></TableCell>
              <TableCell className="num"><NeedsAction count={row.needs_action} sourceId={row.source_id} /></TableCell>
              <TableCell>
                <OwnerCell system={row.name} owner={row.owner} canEdit={canEdit} className="inv-owner--list"
                           onSaved={(owner) => onOwner(row.name, owner)} />
              </TableCell>
              <TableCell className="inv-col-wide"><CoverageCell coverage={row.coverage} /></TableCell>
              <TableCell className="inv-col-wide cell-last"><LastScanned ms={row.newest_ms} /></TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

/** web W76 (the canvas's asset detail): one system's numbers and its objects holding personal
 *  data, risk first (GET /v1/inventory/sources/{name}). The canvas's columns, owner SLA,
 *  lineage and recommended technique have no data behind them yet; nothing is made up. */
function SystemPanel({ system }: { system: InventorySystem }) {
  const { data, error } = usePoll(() => api.inventorySystem(system.name, {}), null, [system.name]);
  const objects = (data?.objects ?? []).filter((o) => o.types.length > 0).slice(0, 8);
  const { name: kindName } = kindOf(system.kind);
  return (
    <aside className="card inv-panel" aria-labelledby="inv-panel-title">
      <div className="section-bar">
        <div className="cell-stack">
          <h2 id="inv-panel-title" className="section-title">{system.name}</h2>
          <span className="cell-sub">{kindName} · owner {system.owner?.owner ?? "not set"}</span>
        </div>
        <Button variant="outline" as={Link} to={`/inventory/sources/${encodeURIComponent(system.name)}`}>Open System</Button>
      </div>
      <dl className="inv-panel-figs">
        <div><dt>Objects</dt><dd className="num">{format(system.objects)}</dd></div>
        <div><dt>Needs action</dt><dd className="num">{format(system.needs_action)}</dd></div>
        <div><dt>Risk</dt><dd><RiskCell risk={system.risk} /></dd></div>
        <div><dt>Coverage</dt><dd><CoverageCell coverage={system.coverage} /></dd></div>
      </dl>
      <h3 className="inv-panel-sub">Objects with personal data</h3>
      {/* not an alert: the page's own error says it louder; this panel is a preview */}
      {error && <p className="muted">Its objects couldn't be loaded: {errorCopy(error.code).title}</p>}
      {!data && !error && <p className="muted" aria-busy="true">Loading…</p>}
      {data && objects.length === 0 && <p className="page-lede">No data type found in what was read. That doesn't mean it holds none.</p>}
      {objects.length > 0 && (
        <div className="table-scroll">
          <Table aria-label={`Objects in ${system.name} with personal data`}>
            <TableHeader><TableRow>
              <TableHead className="cell-first">Object</TableHead><TableHead>Data types</TableHead>
              <TableHead className="num">Needs action</TableHead><TableHead className="cell-last">Risk</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {objects.map((o) => (
                <TableRow key={o.key}>
                  <TableCell className="cell-first"><span className="cell-stack"><span className="mono">{o.name}</span>
                    <span className="cell-sub">{TYPE_LABEL[o.object_type] ?? o.object_type}</span></span></TableCell>
                  <TableCell><TypeChips types={o.types} /></TableCell>
                  <TableCell className="num">{format(o.needs_action)}</TableCell>
                  <TableCell className="cell-last"><RiskCell risk={o.risk} /></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {data && data.total > objects.length && (
        <Link to={`/inventory/sources/${encodeURIComponent(system.name)}`}>All {format(data.total)} objects</Link>
      )}
    </aside>
  );
}

function Skeleton() {
  return (
    <div className="inv-table" aria-busy="true" aria-label="Loading the inventory">
      {Array.from({ length: 6 }, (_, i) => <div key={i} className="inv-skeleton-row" />)}
    </div>
  );
}

export function Inventory() {
  const [query, update, key] = useInventoryQuery();
  const canEdit = useCan()("admin");
  const announce = useAnnounce();
  const { data, error, refresh } = usePoll(() => api.inventory(query), null, [key]);
  const [view, setView] = useState<InventoryPage | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [q, setQ] = useState(query.q ?? "");
  useEffect(() => { if (data) setView(data); }, [data]);
  useEffect(() => { setQ(query.q ?? ""); }, [query.q]);
  useEffect(() => {  // design DD18: Back returns focus to the system link used
    if (view && lastOpened) {
      document.querySelector<HTMLElement>(`[data-system-link="${CSS.escape(lastOpened)}"]`)?.focus();
      lastOpened = null;
    }
  }, [view]);

  async function onRefresh() {
    setRefreshing(true);
    await refresh();
    setRefreshing(false);
    announce("Inventory refreshed.");
  }
  function setOwner(name: string, owner: InventoryOwner) {
    setView((v) => v && { ...v, systems: v.systems.map((s) => (s.name === name ? { ...s, owner } : s)) });
  }

  const range = view?.range;
  const chosen = query.type ?? [];
  const typeNames = chosen.map((e) => view?.types_present.find((t) => t.entity === e)?.name ?? e);
  const filtered = isFiltered(query);
  const meta = [
    view ? counted(view.counts.systems, "system") : null,
    range?.newest_ms ? `Newest scan ${formatShortDateTime(range.newest_ms)}` : null,
    range?.oldest_ms ? `oldest ${formatShortDateTime(range.oldest_ms)}` : null,
    typeNames.length ? `Filtered by ${typeNames.join(" or ")}` : null,
  ].filter(Boolean).join(" · ");
  const hasMail = Boolean(view?.systems.some((s) => s.kind === "m365mail"));
  const groups = view?.groups;

  return (
    <>
      <PageHeader title="Data Inventory" meta={meta || undefined} actions={
        <div className="header-actions">
          <Button variant="ghost" onClick={() => void onRefresh()} disabled={refreshing} aria-busy={refreshing}>
            <RefreshCw aria-hidden="true" />{refreshing ? "Refreshing…" : "Refresh"}
          </Button>
          <ExportMenu query={query} count={view?.counts.systems ?? 0} noun="system" level="systems"
                      mailNote={canEdit && hasMail} />
        </div>} />

      <section aria-label="Summary" className="inv-counts">
        <button type="button" className="fd-cat" aria-pressed={!query.high_risk && !query.not_fully_read}
                onClick={() => update({ high_risk: false, not_fully_read: false })}>
          <span className="cell-sub">Systems</span><span className="num fd-cat-count">{view ? format(view.counts.systems) : "—"}</span>
        </button>
        <button type="button" className="fd-cat" aria-pressed={Boolean(query.high_risk)}
                onClick={() => update({ high_risk: !query.high_risk })}>
          <span className="cell-sub">High risk</span><span className="num fd-cat-count">{view ? format(view.counts.high_risk) : "—"}</span>
        </button>
        <button type="button" className="fd-cat" aria-pressed={Boolean(query.not_fully_read)}
                onClick={() => update({ not_fully_read: !query.not_fully_read })}>
          <span className="cell-sub">Not fully read</span><span className="num fd-cat-count">{view ? format(view.counts.not_fully_read) : "—"}</span>
        </button>
      </section>

      <details className="inv-filters-wrap" open>
        <summary className="inv-filters-toggle">Filters</summary>
        <div className="fd-filters inv-filters">
          <TypeFilter present={view?.types_present ?? []} chosen={chosen} onChange={(type) => update({ type })} />
          <Select size="lg" value={query.kind ?? ""} aria-label="Kind"
                  options={[{ value: "", label: "Every kind" },
                            ...CONNECTORS.map((c) => ({ value: c.kind, label: c.name }))]}
                  onValueChange={(v: string) => update({ kind: v || undefined })} />
          <Select size="lg" value={query.group ?? ""} aria-label="Group by"
                  options={[{ value: "", label: "No grouping" },
                            ...Object.entries(GROUP_LABEL).map(([value, label]) => ({ value, label: `Group by ${label.toLowerCase()}` }))]}
                  onValueChange={(v: string) => update({ group: v || undefined, value: undefined })} />
          <form role="search" onSubmit={(e) => { e.preventDefault(); update({ q: q.trim() || undefined }); }}>
            <SearchField aria-label="Search systems" value={q} placeholder="Search systems"
                         onChange={(e: { target: HTMLInputElement }) => setQ(e.target.value)} />
          </form>
          {filtered && <Button variant="ghost" onClick={() => update({ type: [], kind: undefined, q: undefined, high_risk: false, not_fully_read: false })}>Clear Filters</Button>}
        </div>
      </details>

      {error && (
        <div className="inline-error" role="alert">
          {errorCopy(error instanceof ApiError ? error.code : "unexpected_error").title}{" "}
          <Button variant="outline" size="sm" onClick={() => void refresh()}>Retry</Button>
        </div>
      )}

      {!view && !error && <Skeleton />}
      {view && view.systems.length === 0 && (
        <div className="fd-empty">
          {filtered ? (
            <>
              <p className="fd-empty-title">No systems match these filters</p>
              <Button variant="outline" onClick={() => update({ type: [], kind: undefined, q: undefined, high_risk: false, not_fully_read: false })}>Clear Filters</Button>
            </>
          ) : (
            <>
              <p className="fd-empty-title">No systems connected yet</p>
              <p className="fd-empty-text">Nothing here doesn't mean you hold no personal data.</p>
              {canEdit ? <Button as={Link} to="/sources">Add a Source</Button>
                : <p className="fd-empty-text">Ask an admin to add one.</p>}
            </>
          )}
        </div>
      )}

      {view && view.systems.length > 0 && !groups && (() => {
        // web W76 (the canvas's S3 Data Inventory): the systems, and beside them the chosen one's objects
        const scanned = view.systems.filter((s) => s.state === "scanned");
        const shown = scanned.find((s) => s.name === picked) ?? scanned[0];
        return (
          <div className="inv-split">
            <SystemsTable rows={view.systems} label="Systems" canEdit={canEdit} onOwner={setOwner} types={chosen}
                          picked={shown?.name ?? null} onPick={setPicked} />
            {shown && <SystemPanel key={shown.name} system={shown} />}
          </div>
        );
      })()}
      {view && view.systems.length > 0 && groups && (
        <section aria-label={`Systems by ${GROUP_LABEL[groups.by].toLowerCase()}`} className="inv-groups">
          {groups.overlap && <p className="page-lede">A system can count under several, so groups don't add up.</p>}
          {groups.items.map((g) => {
            const open = query.value === g.id;
            const rows = view.systems.filter((s) => g.systems?.includes(s.name));
            return (
              <div key={g.id} className="inv-group">
                <button type="button" className="inv-group-btn" aria-expanded={open}
                        aria-label={`${g.id}: ${format(g.count)} systems`}
                        onClick={() => update({ value: open ? undefined : g.id })}>
                  <span>{groupLabel(groups.by, g.id)}</span><span className="num cell-sub">{counted(g.count, "system")}</span>
                </button>
                {open && <SystemsTable rows={rows} label={`Systems: ${groupLabel(groups.by, g.id)}`}
                                       canEdit={canEdit} onOwner={setOwner} types={chosen} />}
              </div>
            );
          })}
        </section>
      )}

      <p className="cell-sub inv-footnote">Candidate regulations are candidates without legal review. Zero findings never means a system holds no personal data.</p>
    </>
  );
}

export function groupLabel(by: string, id: string): string {
  if (by === "kind") return kindOf(id).name;
  const labels: Record<string, Record<string, string>> = {
    shape: { structured: "Structured", semi_structured: "Semi-structured", unstructured: "Unstructured",
             mixed: "Mixed (archive)", unknown: "Unknown shape" },
    object_type: { table: "Tables", collection: "Collections", message: "Messages", record_file: "Record files",
                   file: "Files", mailbox: "Mailboxes" },
  };
  return labels[by]?.[id] ?? id;
}
