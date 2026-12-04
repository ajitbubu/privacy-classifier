/**
 * The Data Inventory (web W63), laid out as the Data Ecosystem design (web W114): two tabs, Data
 * Sources and Data Objects, each searchable and in pages. A source's row says its family,
 * connector, the shape most of its objects have, how many objects, the findings needing action,
 * how far discovery got, the size its connector recorded and its owner; risk, data types and the
 * other filters sit behind Filters. Opening a source shows its objects (InventorySystem).
 * Counts, data types and masked names only; never a value.
 *
 * Uploaded files are a row of their own (InventoryUploads), never counted among the sources nor
 * added into a source's numbers (web K15). The design's data element counts, applications and
 * "configured" counts have no definition or data behind them yet, so they are left out.
 *
 * The view lives in the address (tab, filters, group, page), so Back and a pasted link keep it.
 * It loads when opened and on Refresh; it never polls (the data changes when a scan finishes).
 */
import { RefreshCw, SlidersHorizontal } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { InventoryAnyObject, InventoryPage, InventorySystem, InventoryOwner, InventoryUploadsPage } from "../api/types";
import { useAnnounce } from "../components/Announcer";
import { PageHeader } from "../components/PageHeader";
import { errorCopy } from "../copy/errors";
import {
  Badge, Button, SearchField, Select, Table, TableBody, TableCell, TableHead, TableHeader, TableRow, TabsList,
  TabsTrigger,
} from "../ds";
import { formatShortDateTime } from "../format";
import { usePoll } from "../hooks/usePoll";
import { useCan } from "../session/SessionGate";
import { INVENTORY, StatusBadge } from "../status/badges";
import {
  counted, CoverageShare, DEFAULT_LIMIT, DiscoveryStatus, ExportMenu, FAMILY_LABEL, GROUP_LABEL, isFiltered,
  kindOf, objectNoun, OwnerCell, Pager, percent, SHAPE_LABEL, sizeText, TYPE_LABEL, TypeFilter, useInventoryQuery,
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

/** A connector's name as a chip (the design's blue tag), its logo beside it. */
export function ConnectorChip({ kind }: { kind: string }) {
  const { name, Icon } = kindOf(kind);
  return <span className="inv-connector">{Icon && <Icon aria-hidden="true" />}{name}</span>;
}

function SystemName({ row, types }: { row: InventorySystem; types: string[] }) {
  // the chosen data types carry over, so the system opens on the objects holding them
  const carried = types.length ? `?${new URLSearchParams(types.map((t) => ["type", t]))}` : "";
  return (
    <span className="cell-stack">
      <span className="inv-name">
        <Link to={`/inventory/sources/${encodeURIComponent(row.name)}${carried}`} data-system-link={row.name}
              state={{ objects: row.objects }} onClick={() => { lastOpened = row.name; }}>{row.name}</Link>
        {row.run_state && <StatusBadge spec={INVENTORY[row.run_state]} />}
      </span>
      {row.state === "not_scanned_yet" && <span><StatusBadge spec={INVENTORY.not_scanned_yet} /></span>}
      {row.state === "no_longer_scanned" && (
        <span className="cell-sub">{row.deleted_ms != null ? `No longer scanned since ${formatShortDateTime(row.deleted_ms)}`
          : "No longer scanned"}</span>
      )}
    </span>
  );
}

/** The uploaded files as one row (web K15): its numbers are its own, never in the sources'. */
function UploadsRow({ uploads }: { uploads: InventoryUploadsPage["summary"] }) {
  const scanned = uploads.coverage.scanned;
  return (
    <TableRow className="inv-row--uploads">
      <TableCell className="cell-first">
        <span className="cell-stack">
          <span className="inv-name"><Link to="/inventory/uploads">Uploaded files</Link></span>
          <span className="cell-sub">Counted apart from the sources</span>
        </span>
      </TableCell>
      <TableCell>Files from this computer</TableCell>
      <TableCell><span className="inv-connector">Upload</span></TableCell>
      <TableCell>{uploads.shape ? SHAPE_LABEL[uploads.shape] ?? uploads.shape : "—"}</TableCell>
      <TableCell className="num">{format(uploads.files)}</TableCell>
      <TableCell className="num" title="Items found in uploaded files, counted apart from the sources' values">{format(uploads.findings)}</TableCell>
      <TableCell>
        <span className="cell-stack">
          <span className="cell-strong num">{percent(scanned, uploads.files)}</span>
          <span className="cell-sub">{format(scanned)} of {counted(uploads.files, "file")}</span>
        </span>
      </TableCell>
      <TableCell className="num">{sizeText(uploads.size_bytes)}</TableCell>
      <TableCell className="cell-last"><span className="cell-sub">—</span></TableCell>
    </TableRow>
  );
}

function SystemsTable({ rows, label, canEdit, onOwner, types, uploads }: {
  rows: InventorySystem[]; label: string; canEdit: boolean; types: string[];
  onOwner: (name: string, owner: InventoryOwner) => void;
  uploads?: InventoryUploadsPage["summary"] | null;
}) {
  return (
    <div className="inv-table table-scroll">
      <Table aria-label={label}>
        <TableHeader>
          <TableRow>
            <TableHead className="cell-first">Data Source</TableHead>
            <TableHead>Category</TableHead>
            <TableHead>Connector</TableHead>
            <TableHead>Data Object Category</TableHead>
            <TableHead className="num">Data Objects</TableHead>
            <TableHead className="num" title="Findings in the latest read nobody has marked not sensitive">Confidential Findings</TableHead>
            <TableHead>Discovery Coverage</TableHead>
            <TableHead className="num">Total Size</TableHead>
            <TableHead className="cell-last">Owner</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {uploads && <UploadsRow uploads={uploads} />}
          {rows.map((row) => {
            const scanned = row.state !== "not_scanned_yet";
            return (
              <TableRow key={row.name} className={row.state === "no_longer_scanned" ? "inv-row--muted" : undefined}>
                <TableCell className="cell-first"><SystemName row={row} types={types} /></TableCell>
                <TableCell>{FAMILY_LABEL[row.family] ?? row.family}</TableCell>
                <TableCell><ConnectorChip kind={row.kind} /></TableCell>
                <TableCell>{row.shape ? SHAPE_LABEL[row.shape] ?? row.shape : "—"}</TableCell>
                <TableCell className="num">{scanned ? format(row.objects) : "—"}</TableCell>
                <TableCell className="num">{scanned ? <NeedsAction count={row.needs_action} sourceId={row.source_id} /> : "—"}</TableCell>
                <TableCell><CoverageShare coverage={row.coverage} noun={objectNoun(row.kind, row.family)} /></TableCell>
                <TableCell className="num">
                  <span className="cell-stack">
                    <span>{sizeText(row.size_bytes)}</span>
                    {row.size_bytes != null && row.sized < row.objects && (
                      <span className="cell-sub">{format(row.sized)} of {format(row.objects)} sized</span>
                    )}
                  </span>
                </TableCell>
                <TableCell className="cell-last">
                  <OwnerCell system={row.name} owner={row.owner} canEdit={canEdit} className="inv-owner--list"
                             onSaved={(owner) => onOwner(row.name, owner)} />
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}

/** web W114: the Data Objects tab, every object of the scanned systems, by system then name. */
function ObjectsTab({ q, offset, limit, onOffset, onLimit }: {
  q: string; offset: number; limit: number; onOffset: (n: number) => void; onLimit: (n: number) => void;
}) {
  const { data, error } = usePoll(() => api.inventoryObjects({ q: q || undefined, offset, limit }), null, [q, offset, limit]);
  if (error) return <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>;
  if (!data) return <Skeleton />;
  if (data.total === 0) {
    return (
      <div className="fd-empty">
        <p className="fd-empty-title">{q ? "No objects match this search" : "No objects listed yet"}</p>
        <p className="fd-empty-text">A source's objects appear after its first scan.</p>
      </div>
    );
  }
  return (
    <>
      <div className="inv-table table-scroll">
        <Table aria-label="Data objects">
          <TableHeader><TableRow>
            <TableHead className="cell-first">Data Object</TableHead>
            <TableHead>Data Source</TableHead>
            <TableHead>Connector</TableHead>
            <TableHead>Data Object Category</TableHead>
            <TableHead className="num">Size</TableHead>
            <TableHead className="num">Records</TableHead>
            <TableHead className="cell-last">Discovery Status</TableHead>
          </TableRow></TableHeader>
          <TableBody>
            {data.objects.map((o: InventoryAnyObject) => (
              <TableRow key={`${o.system}/${o.key}`}>
                <TableCell className="cell-first">
                  <span className="cell-stack">
                    <span className="mono inv-object" title={o.name}>{o.name}</span>
                    <span className="cell-sub">{TYPE_LABEL[o.object_type] ?? o.object_type}
                      {o.messages != null && ` · ${counted(o.messages, "message")}`}</span>
                  </span>
                </TableCell>
                <TableCell><Link to={`/inventory/sources/${encodeURIComponent(o.system)}`}>{o.system}</Link></TableCell>
                <TableCell><ConnectorChip kind={o.kind} /></TableCell>
                <TableCell>{SHAPE_LABEL[o.shape] ?? o.shape}</TableCell>
                <TableCell className="num">{sizeText(o.size_bytes)}</TableCell>
                <TableCell className="num">{o.records == null ? "—" : format(o.records)}</TableCell>
                <TableCell className="cell-last"><DiscoveryStatus worst={o.coverage.worst} /></TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <Pager offset={data.offset} shown={data.objects.length} total={data.total} limit={limit} noun="objects"
             onOffset={onOffset} onLimit={onLimit} />
    </>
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
  const [query, update] = useInventoryQuery();
  const canEdit = useCan()("admin");
  const announce = useAnnounce();
  const tab = query.tab === "objects" ? "objects" : "sources";
  const limit = query.limit ?? DEFAULT_LIMIT;
  const offset = query.offset ?? 0;
  // the systems list is paged here: its own request ignores the tab, page and page size
  const listQuery = { ...query, tab: undefined, offset: undefined, limit: undefined };
  const listKey = JSON.stringify(listQuery);
  const { data, error, refresh } = usePoll(() => api.inventory(listQuery), null, [listKey]);
  // web K15: the uploaded files' own row, and the Data Objects tab's count; neither is added in
  const uploads = usePoll(() => api.inventoryUploads({ limit: 10 }), null, []);
  const objectsCount = usePoll(() => api.inventoryObjects({ limit: 10 }), null, []);
  const [view, setView] = useState<InventoryPage | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(() => isFiltered({ ...query, q: undefined }) || Boolean(query.group));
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
    await Promise.all([refresh(), uploads.refresh(), objectsCount.refresh()]);
    setRefreshing(false);
    announce("Inventory refreshed.");
  }
  function setOwner(name: string, owner: InventoryOwner) {
    setView((v) => v && { ...v, systems: v.systems.map((s) => (s.name === name ? { ...s, owner } : s)) });
  }
  const clear = () => update({ type: [], kind: undefined, q: undefined, high_risk: false, not_fully_read: false,
                               group: undefined, value: undefined });

  const range = view?.range;
  const chosen = query.type ?? [];
  const typeNames = chosen.map((e) => view?.types_present.find((t) => t.entity === e)?.name ?? e);
  const filtered = isFiltered(query);
  const meta = [
    view ? counted(view.counts.systems, "source") : null,
    range?.newest_ms ? `Newest scan ${formatShortDateTime(range.newest_ms)}` : null,
    range?.oldest_ms ? `oldest ${formatShortDateTime(range.oldest_ms)}` : null,
    typeNames.length ? `Filtered by ${typeNames.join(" or ")}` : null,
  ].filter(Boolean).join(" · ");
  const hasMail = Boolean(view?.systems.some((s) => s.kind === "m365mail"));
  const groups = view?.groups;
  const upload = uploads.data?.summary;
  const showUploads = Boolean(upload && upload.files > 0 && !filtered && offset === 0 && tab === "sources");
  const page = view?.systems.slice(offset, offset + limit) ?? [];
  const activeFilters = chosen.length + (query.kind ? 1 : 0) + (query.high_risk ? 1 : 0)
    + (query.not_fully_read ? 1 : 0) + (query.group ? 1 : 0);

  return (
    <>
      <PageHeader title="Data Inventory" meta={meta || undefined} actions={
        <div className="header-actions">
          <Button variant="ghost" onClick={() => void onRefresh()} disabled={refreshing} aria-busy={refreshing}>
            <RefreshCw aria-hidden="true" />{refreshing ? "Refreshing…" : "Refresh"}
          </Button>
          <ExportMenu query={listQuery} count={view?.counts.systems ?? 0} noun="system" level="systems"
                      mailNote={canEdit && hasMail} />
        </div>} />

      <div className="card inv-eco">
        <TabsList variant="line" className="tabs44 inv-tabs" aria-label="Data Inventory">
          <TabsTrigger active={tab === "sources"} onSelect={() => update({ tab: undefined, q: undefined })}>
            Data Sources <Badge variant="secondary">{view ? format(view.counts.systems) : "—"}</Badge>
          </TabsTrigger>
          <TabsTrigger active={tab === "objects"} onSelect={() => update({ tab: "objects", q: undefined })}>
            Data Objects <Badge variant="secondary">{objectsCount.data ? format(objectsCount.data.total) : "—"}</Badge>
          </TabsTrigger>
        </TabsList>

        <div className="inv-eco-head">
          <h2 className="section-title">{tab === "sources" ? "Data Sources" : "Data Objects"}</h2>
          <p className="muted section-lede">{tab === "sources"
            ? "Every connected source with its discovery coverage and the findings that need action. Uploaded files are a row of their own, never counted among the sources."
            : "Every table, collection, file and mailbox the connected sources list now. Uploaded files are listed under Uploaded files."}</p>
        </div>

        <div className="inv-toolbar">
          <form role="search" onSubmit={(e) => { e.preventDefault(); update({ q: q.trim() || undefined }); }}>
            <SearchField aria-label={tab === "sources" ? "Search data sources" : "Search data objects"} value={q}
                         placeholder={tab === "sources" ? "Search Data Sources" : "Search Data Objects"}
                         onChange={(e: { target: HTMLInputElement }) => setQ(e.target.value)} />
          </form>
          {tab === "sources" && (
            <div className="inv-toolbar-right">
              {filtered && <Button variant="ghost" onClick={clear}>Clear Filters</Button>}
              <Button variant="outline" aria-expanded={filtersOpen} aria-controls="inv-filters"
                      onClick={() => setFiltersOpen(!filtersOpen)}>
                <SlidersHorizontal aria-hidden="true" />Filters{activeFilters ? ` (${activeFilters})` : ""}
              </Button>
            </div>
          )}
        </div>

        {tab === "sources" && filtersOpen && (
          <div id="inv-filters" className="fd-filters inv-filters" role="group" aria-label="Filters">
            <TypeFilter present={view?.types_present ?? []} chosen={chosen} onChange={(type) => update({ type })} />
            <Select size="lg" value={query.kind ?? ""} aria-label="Connector"
                    options={[{ value: "", label: "Every connector" },
                              ...CONNECTORS.map((c) => ({ value: c.kind, label: c.name }))]}
                    onValueChange={(v: string) => update({ kind: v || undefined })} />
            <Select size="lg" value={query.group ?? ""} aria-label="Group by"
                    options={[{ value: "", label: "No grouping" },
                              ...Object.entries(GROUP_LABEL).map(([value, label]) => ({ value, label: `Group by ${label.toLowerCase()}` }))]}
                    onValueChange={(v: string) => update({ group: v || undefined, value: undefined })} />
            <button type="button" className="inv-toggle" aria-pressed={Boolean(query.high_risk)}
                    onClick={() => update({ high_risk: !query.high_risk })}>
              High risk <span className="num">{view ? format(view.counts.high_risk) : "—"}</span>
            </button>
            <button type="button" className="inv-toggle" aria-pressed={Boolean(query.not_fully_read)}
                    onClick={() => update({ not_fully_read: !query.not_fully_read })}>
              Not fully read <span className="num">{view ? format(view.counts.not_fully_read) : "—"}</span>
            </button>
          </div>
        )}

        {tab === "objects" && (
          <ObjectsTab q={query.q ?? ""} offset={offset} limit={limit}
                      onOffset={(n) => update({ offset: n || undefined })}
                      onLimit={(n) => update({ limit: n === DEFAULT_LIMIT ? undefined : n })} />
        )}

        {tab === "sources" && error && (
          <div className="inline-error" role="alert">
            {errorCopy(error instanceof ApiError ? error.code : "unexpected_error").title}{" "}
            <Button variant="outline" size="sm" onClick={() => void refresh()}>Retry</Button>
          </div>
        )}

        {tab === "sources" && !view && !error && <Skeleton />}
        {tab === "sources" && view && view.systems.length === 0 && !showUploads && (
          <div className="fd-empty">
            {filtered ? (
              <>
                <p className="fd-empty-title">No sources match these filters</p>
                <Button variant="outline" onClick={clear}>Clear Filters</Button>
              </>
            ) : (
              <>
                <p className="fd-empty-title">No sources connected yet</p>
                <p className="fd-empty-text">Nothing here doesn't mean you hold no personal data.</p>
                {canEdit ? <Button as={Link} to="/sources">Add a Source</Button>
                  : <p className="fd-empty-text">Ask an admin to add one.</p>}
              </>
            )}
          </div>
        )}

        {tab === "sources" && view && (view.systems.length > 0 || showUploads) && !groups && (
          <>
            <SystemsTable rows={page} label="Data sources" canEdit={canEdit} onOwner={setOwner} types={chosen}
                          uploads={showUploads ? upload : null} />
            <Pager offset={offset} shown={page.length} total={view.systems.length} limit={limit} noun="sources"
                   onOffset={(n) => update({ offset: n || undefined })}
                   onLimit={(n) => update({ limit: n === DEFAULT_LIMIT ? undefined : n })} />
          </>
        )}
        {tab === "sources" && view && view.systems.length > 0 && groups && (
          <section aria-label={`Sources by ${GROUP_LABEL[groups.by].toLowerCase()}`} className="inv-groups">
            {groups.overlap && <p className="page-lede">A source can count under several, so groups don't add up.</p>}
            {groups.items.map((g) => {
              const open = query.value === g.id;
              const rows = view.systems.filter((s) => g.systems?.includes(s.name));
              return (
                <div key={g.id} className="inv-group">
                  <button type="button" className="inv-group-btn" aria-expanded={open}
                          aria-label={`${g.id}: ${format(g.count)} sources`}
                          onClick={() => update({ value: open ? undefined : g.id })}>
                    <span>{groupLabel(groups.by, g.id)}</span><span className="num cell-sub">{counted(g.count, "source")}</span>
                  </button>
                  {open && <SystemsTable rows={rows} label={`Sources: ${groupLabel(groups.by, g.id)}`}
                                         canEdit={canEdit} onOwner={setOwner} types={chosen} />}
                </div>
              );
            })}
          </section>
        )}
      </div>

      <p className="cell-sub inv-footnote">Candidate regulations are candidates without legal review. Zero findings never means a source holds no personal data.</p>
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
