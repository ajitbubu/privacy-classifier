/**
 * The Data Inventory (web W63), laid out as the Data Ecosystem design (web W114) and its
 * redesign (web W115): two tabs, Data Sources and Data Objects, each searchable and in pages.
 *
 * Data Sources: four key numbers for the sources shown, as the user's 08 draws them (web W130,
 * EcosystemKpis: data elements processed, confidential findings, discovery coverage, how many need
 * attention), then one row per source, most confidential findings first unless a header or a
 * card sorts it otherwise: its connector, family and shape, its state in a word and why (needs
 * attention: a read failed, nobody owns it or coverage is under the 80% target), objects, data
 * elements (a table's columns read of those listed; a source without tables has none), findings
 * needing action, how far discovery got, the size its connector recorded, and Run Discovery.
 * Discovery, Ownership and All Columns choose the columns. Opening a source shows its objects
 * (InventorySystem).
 *
 * Data Objects: every object by discovery status (cards that filter), source and type, each with
 * its findings; a name opens its data types (ElementsDialog).
 *
 * Applications (web W119): groups of sources an administrator names, with the organization and
 * department each serves (InventoryApplications); the Ownership columns show a source's
 * application, hosting and residency, and More Filters narrows by them.
 *
 * Uploaded files are a row of their own (InventoryUploads), never counted among the sources nor
 * added into a source's numbers (web K15). The design's ids and "configured" counts have no
 * definition or data behind them yet, so they are left out. Counts, data types and
 * masked names only; never a value.
 *
 * The view lives in the address (tab, filters, columns, page), so Back and a pasted link keep it.
 * It loads when opened and on Refresh; it never polls (the data changes when a scan finishes).
 */
import { ArrowDown, ArrowUp, List, Play, Plus, RefreshCw, SlidersHorizontal } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type {
  InventoryAnyObject, InventoryOwner, InventoryPage, InventoryStatus, InventorySystem, InventoryUploadsPage, SourceSort,
  SourceView,
} from "../api/types";
import { EcosystemKpis } from "../components/EcosystemKpis";
import { ObjectActions } from "../components/ObjectActions";
import { useAnnounce } from "../components/Announcer";
import { PageHeader } from "../components/PageHeader";
import { errorCopy } from "../copy/errors";
import {
  Badge, Button, SearchField, Select, StatCard, Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
  TabsList, TabsTrigger,
} from "../ds";
import { formatShortDateTime } from "../format";
import { usePoll } from "../hooks/usePoll";
import { useCan } from "../session/SessionGate";
import { INVENTORY, StatusBadge } from "../status/badges";
import { ApplicationCell, ApplicationsTab, HOSTING_LABEL, HOSTINGS, HostingCell } from "./InventoryApplications";
import { ElementsDialog } from "./InventoryElements";
import {
  capital, counted, DEFAULT_LIMIT, discovered, DiscoveryStatus, ExportMenu, FAMILY_LABEL, GROUP_LABEL, HEALTH_LABEL,
  HealthBadge, isFiltered, kindOf, LastScanned, objectNoun, OwnerCell, Pager, percent, plural, recordsNoun,
  SHAPE_LABEL, ShareBar, type SourceHealth, sourceHealth, sizeText, sortDir, sourceOrder, STATUS_LABEL, STATUSES,
  TYPE_LABEL, TypeFilter, useInventoryQuery,
} from "./inventoryParts";
import { CONNECTORS } from "./Sources";

const format = (n: number) => n.toLocaleString("en-US");
/** The system link last opened, so Back can return focus to it (design DD18). */
let lastOpened: string | null = null;
type Columns = "discovery" | "ownership" | "all";
const COLUMN_LABEL: Record<Columns, string> = { discovery: "Discovery", ownership: "Ownership", all: "All Columns" };
const HEALTHS: SourceHealth[] = ["attention", "partly", "discovered", "not_scanned", "nothing_listed"];
// web W130: the order in words, and in the address (unset for each column's own direction)
const SORT_TEXT: Record<string, string> = {
  "confidential:desc": "Sorted by confidential findings, most first.", "confidential:asc": "Sorted by confidential findings, fewest first.",
  "coverage:asc": "Sorted by discovery coverage, lowest first.", "coverage:desc": "Sorted by discovery coverage, highest first.",
  "elements:desc": "Sorted by data elements read, most first.", "elements:asc": "Sorted by data elements read, fewest first.",
};
const sortParams = (sort: SourceSort, dir: "asc" | "desc") =>
  ({ sort: sort === "confidential" ? undefined : sort, dir: dir === sortDir(sort) ? undefined : dir });
/** Every filter of the Data Sources tab unset (web W119 adds the business context). */
const NO_FILTERS = { type: [], kind: undefined, q: undefined, high_risk: false, not_fully_read: false,
                     group: undefined, value: undefined, family: undefined, health: undefined,
                     application: undefined, organization: undefined, department: undefined, hosting: undefined };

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

/** Whether a source can run now from this app (a saved or folder source, or a job file the
 *  scheduler runs): Run Discovery is offered only then. */
export const runnable = (source: SourceView | undefined) =>
  Boolean(source && (source.saved_source || source.folder_source || (source.job_file && source.scheduler_running)));

function SystemName({ row, types }: { row: InventorySystem; types: string[] }) {
  // the chosen data types carry over, so the system opens on the objects holding them
  const carried = types.length ? `?${new URLSearchParams(types.map((t) => ["type", t]))}` : "";
  const shape = row.shape ? SHAPE_LABEL[row.shape] ?? row.shape : null;
  return (
    <span className="cell-stack">
      <span className="inv-name">
        <Link to={`/inventory/sources/${encodeURIComponent(row.name)}${carried}`} data-system-link={row.name}
              state={{ objects: row.objects }} onClick={() => { lastOpened = row.name; }}>{row.name}</Link>
        {row.run_state && <StatusBadge spec={INVENTORY[row.run_state]} />}
      </span>
      <span><ConnectorChip kind={row.kind} /></span>
      <span className="cell-sub">{[FAMILY_LABEL[row.family] ?? row.family, shape].filter(Boolean).join(" · ")}</span>
      {row.state === "no_longer_scanned" && (
        <span className="cell-sub">{row.deleted_ms != null ? `No longer scanned since ${formatShortDateTime(row.deleted_ms)}`
          : "No longer scanned"}</span>
      )}
    </span>
  );
}

function Health({ row }: { row: InventorySystem }) {
  const { health, reasons } = sourceHealth(row);
  return (
    <span className="cell-stack">
      <span><HealthBadge health={health} /></span>
      <span className="cell-sub">{reasons.join(" · ")}</span>
    </span>
  );
}

function Coverage({ row }: { row: InventorySystem }) {
  if (!row.coverage || row.coverage.worst === "none_listed") return <span className="cell-sub">—</span>;
  const { read, total } = discovered(row.coverage);
  const noun = objectNoun(row.kind, row.family);
  return (
    <span className="cell-stack inv-cov">
      <span className="inv-cov-top"><ShareBar part={read} total={total} /><span className="cell-strong num">{percent(read, total)}</span></span>
      <span className="cell-sub">{format(read)} of {format(total)} {total === 1 ? noun : plural(noun)}</span>
    </span>
  );
}

/** The uploaded files as one row (web K15): its numbers are its own, never in the sources'. */
function UploadsRow({ uploads, columns }: { uploads: InventoryUploadsPage["summary"]; columns: Columns }) {
  const scanned = uploads.coverage.scanned;
  const discovery = columns !== "ownership";
  return (
    <TableRow className="inv-row--uploads">
      <TableCell className="cell-first">
        <span className="cell-stack">
          <span className="inv-name"><Link to="/inventory/uploads">Uploaded files</Link></span>
          <span><span className="inv-connector">Upload</span></span>
          <span className="cell-sub">Files from this computer{uploads.shape ? ` · ${SHAPE_LABEL[uploads.shape] ?? uploads.shape}` : ""}</span>
        </span>
      </TableCell>
      <TableCell data-label="Status"><span className="cell-sub">Counted apart from the sources</span></TableCell>
      {discovery && <>
        <TableCell data-label="Data Objects" className="num">{format(uploads.files)}</TableCell>
        <TableCell data-label="Data Elements"><span className="cell-stack"><span aria-hidden="true">—</span><span className="cell-sub">Files are objects</span></span></TableCell>
        <TableCell data-label="Confidential" className="num" title="Items found in uploaded files, counted apart from the sources' values">{format(uploads.findings)}</TableCell>
        <TableCell data-label="Discovery Coverage">
          <span className="cell-stack inv-cov">
            <span className="inv-cov-top"><ShareBar part={scanned} total={uploads.files} /><span className="cell-strong num">{percent(scanned, uploads.files)}</span></span>
            <span className="cell-sub">{format(scanned)} of {counted(uploads.files, "file")}</span>
          </span>
        </TableCell>
        <TableCell data-label="Size" className="num">{sizeText(uploads.size_bytes)}</TableCell>
      </>}
      {columns !== "discovery" && <>
        <TableCell data-label="Owner"><span className="cell-sub">—</span></TableCell>
        <TableCell data-label="Application"><span className="cell-sub">Never in an application</span></TableCell>
        <TableCell data-label="Hosting"><span className="cell-sub">This app's storage</span></TableCell>
        <TableCell data-label="Last Scan"><span className="cell-sub">—</span></TableCell>
      </>}
      <TableCell className="cell-last">
        <Button as={Link} to="/inventory/uploads" variant="outline" size="icon" aria-label="Open the uploaded files">
          <List aria-hidden="true" /></Button>
      </TableCell>
    </TableRow>
  );
}

/** web W130: a column header that sorts: its direction announced (aria-sort), a click flips it. */
function SortHead({ id, label, sort, dir, onSort, className, title }: {
  id: SourceSort; label: string; sort?: SourceSort; dir?: "asc" | "desc"; className?: string; title?: string;
  onSort?: (sort: SourceSort, dir: "asc" | "desc") => void;
}) {
  if (!onSort || !sort) return <TableHead className={className} title={title}>{label}</TableHead>;
  const on = sort === id;
  const current = sortDir(id, on ? dir : undefined);
  const next = on ? (current === "asc" ? "desc" : "asc") : current;
  return (
    <TableHead className={className} title={title}
               aria-sort={on ? (current === "asc" ? "ascending" : "descending") : undefined}>
      <button type="button" className="inv-sort" onClick={() => onSort(id, next)}>
        {label}{on && (current === "asc" ? <ArrowUp aria-hidden="true" /> : <ArrowDown aria-hidden="true" />)}
      </button>
    </TableHead>
  );
}

/** web W130: a source's data elements (its tables' columns), or why it has none. */
function Elements({ row }: { row: InventorySystem }) {
  if (row.state === "not_scanned_yet") return <span className="cell-sub">—</span>;
  if (!row.elements) return <span className="cell-stack"><span aria-hidden="true">—</span><span className="cell-sub">No tables</span></span>;
  const { read, listed } = row.elements;
  return (
    <span className="cell-stack inv-cov">
      <span className="inv-cov-top"><span className="num"><strong>{format(read)}</strong> of {format(listed)}</span></span>
      <ShareBar part={read} total={listed} />
      <span className="cell-sub">columns in {counted(row.elements.tables, "table")}</span>
    </span>
  );
}

function SystemsTable({ rows, label, canEdit, onOwner, types, uploads, columns, sources, sort, dir, onSort }: {
  rows: InventorySystem[]; label: string; canEdit: boolean; types: string[]; columns: Columns;
  onOwner: (name: string, owner: InventoryOwner) => void;
  uploads?: InventoryUploadsPage["summary"] | null; sources: SourceView[];
  sort?: SourceSort; dir?: "asc" | "desc"; onSort?: (sort: SourceSort, dir: "asc" | "desc") => void;
}) {
  const discovery = columns !== "ownership";
  const ownership = columns !== "discovery";
  const sorting = { sort, dir, onSort };
  return (
    <div className="inv-table table-scroll">
      <Table aria-label={label}>
        <TableHeader>
          <TableRow>
            <TableHead className="cell-first">Data Source</TableHead>
            <TableHead>Status</TableHead>
            {discovery && <>
              <TableHead className="num">Data Objects</TableHead>
              <SortHead id="elements" label="Data Elements" {...sorting} title="Columns read of those listed, in tables" />
              <SortHead id="confidential" label="Confidential" className="num" {...sorting}
                        title="Findings in the latest read nobody has marked not sensitive" />
              <SortHead id="coverage" label="Discovery Coverage" {...sorting} />
              <TableHead className="num">Size</TableHead>
            </>}
            {ownership && <><TableHead>Owner</TableHead><TableHead>Application</TableHead><TableHead>Hosting</TableHead>
              <TableHead>Last Scan</TableHead></>}
            <TableHead className="cell-last">Actions</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {uploads && <UploadsRow uploads={uploads} columns={columns} />}
          {rows.map((row) => {
            const scanned = row.state !== "not_scanned_yet";
            const source = sources.find((s) => s.name === row.name);
            return (
              <TableRow key={row.name} className={row.state === "no_longer_scanned" ? "inv-row--muted" : undefined}>
                <TableCell className="cell-first"><SystemName row={row} types={types} /></TableCell>
                <TableCell data-label="Status"><Health row={row} /></TableCell>
                {discovery && <>
                  <TableCell data-label="Data Objects" className="num">{scanned ? format(row.objects) : "—"}</TableCell>
                  <TableCell data-label="Data Elements"><Elements row={row} /></TableCell>
                  <TableCell data-label="Confidential" className="num">
                    {scanned ? (
                      <span className="cell-stack">
                        <NeedsAction count={row.needs_action} sourceId={row.source_id} />
                        {row.types.length > 0 && <span className="cell-sub">{counted(row.types.length, "data type")}</span>}
                      </span>
                    ) : "—"}
                  </TableCell>
                  <TableCell data-label="Discovery Coverage"><Coverage row={row} /></TableCell>
                  <TableCell data-label="Size" className="num">
                    <span className="cell-stack">
                      <span>{sizeText(row.size_bytes)}</span>
                      {row.size_bytes != null && row.sized < row.objects && (
                        <span className="cell-sub">{format(row.sized)} of {format(row.objects)} sized</span>
                      )}
                    </span>
                  </TableCell>
                </>}
                {ownership && <>
                  <TableCell data-label="Owner">
                    <OwnerCell system={row.name} owner={row.owner} canEdit={canEdit} className="inv-owner--list"
                               onSaved={(owner) => onOwner(row.name, owner)} />
                  </TableCell>
                  <TableCell data-label="Application"><ApplicationCell row={row} /></TableCell>
                  <TableCell data-label="Hosting"><HostingCell row={row} /></TableCell>
                  <TableCell data-label="Last Scan"><LastScanned ms={row.newest_ms} /></TableCell>
                </>}
                <TableCell className="cell-last">
                  <span className="inv-actions">
                    {canEdit && runnable(source) && (
                      <Button as={Link} to={`/scans/new?source=${encodeURIComponent(row.name)}`} variant="outline" size="icon"
                              aria-label={`Run Discovery on ${row.name}`} title="Run Discovery"><Play aria-hidden="true" /></Button>
                    )}
                    <Button as={Link} to={`/inventory/sources/${encodeURIComponent(row.name)}`} variant="outline" size="icon"
                            aria-label={`Open ${row.name}'s data objects`} title="Open data objects"><List aria-hidden="true" /></Button>
                  </span>
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}

/** web W131 (08c): one discovery status as the design draws it: its dot, the count, its share of
 *  every object as a chip and a bar (decorative; the chip says it), and what it means. Filters. */
function StatusCard({ status, label, value, all, hint, pressed, onPress }: {
  status: InventoryStatus | "all"; label: string; value: number | null; all: number | null; hint: string;
  pressed: boolean; onPress: () => void;
}) {
  const share = value != null && all ? (value * 100) / all : 0;
  return (
    <button type="button" className={`inv-statcard inv-statcard--${status}`} aria-pressed={pressed} onClick={onPress}>
      <span className="inv-statcard-label"><span className="inv-statcard-dot" aria-hidden="true"><span /></span>{label}</span>
      <span className="inv-statcard-value">
        <span className="num inv-statcard-number">{value == null ? "—" : format(value)}</span>
        {value != null && all != null && <span className="inv-statcard-chip num">{all ? percent(value, all) : "0%"}</span>}
      </span>
      <span className="inv-statcard-bar" aria-hidden="true"><span style={{ width: `${share}%` }} /></span>
      <span className="cell-sub">{hint}</span>
    </button>
  );
}

/** web W131 (08c): the run that read an object last (its short id; the whole id on hover) and when. */
export function LastJob({ run, ms }: { run: string | null; ms: number | null }) {
  if (ms == null) return <span className="cell-sub">Not read yet</span>;
  return (
    <span className="cell-stack">
      {run && <span className="mono cell-sub inv-run" title={`Run ${run}`}><span className="sr-only">Run </span>{run.slice(0, 6)}</span>}
      <LastScanned ms={ms} />
    </span>
  );
}

/** web W115: the Data Objects tab: cards by discovery status that filter, then every object of
 *  the scanned systems with its findings; a name opens its data types. web W131 (08c): the cards
 *  as the design draws them, Discovery / Ownership / All Columns (an object's owner, application
 *  and hosting are its source's) and Last Job. */
function ObjectsTab({ query, update, systems, limit, canRescan }: {
  query: ReturnType<typeof useInventoryQuery>[0]; update: ReturnType<typeof useInventoryQuery>[1];
  systems: InventorySystem[]; limit: number;
  /** web W134: whether this person may rescan an object of this source from here */
  canRescan: (system: string) => boolean;
}) {
  const offset = query.offset ?? 0;
  const columns: Columns = query.view ?? "discovery";
  const ask = { q: query.q || undefined, offset, limit, status: query.status, system: query.system,
                object_type: query.object_type };
  const { data, error } = usePoll(() => api.inventoryObjects(ask), null, [JSON.stringify(ask)]);
  const [opened, setOpened] = useState<InventoryAnyObject | null>(null);
  const [q, setQ] = useState(query.q ?? "");
  useEffect(() => { setQ(query.q ?? ""); }, [query.q]);
  const counts = data?.statuses;
  const all = counts ? counts.discovered + counts.partly_read + counts.failed : null;
  const scanned = systems.filter((s) => s.state === "scanned").length;
  const bySource = new Map(systems.map((s) => [s.name, s]));
  const discovery = columns !== "ownership";
  const ownership = columns !== "discovery";
  const filtered = Boolean(query.q || query.status || query.system || query.object_type);
  return (
    <>
      <section aria-label="Data objects by discovery status" className="inv-statcards">
        <StatusCard status="all" label="All objects" value={all} all={all} pressed={!query.status}
                    hint={`In ${counted(scanned, "scanned source")}`} onPress={() => update({ status: undefined })} />
        <StatusCard status="discovered" label="Discovered" value={counts?.discovered ?? null} all={all}
                    pressed={query.status === "discovered"} hint="Read in full or sampled"
                    onPress={() => update({ status: "discovered" })} />
        <StatusCard status="partly_read" label="Partly read" value={counts?.partly_read ?? null} all={all}
                    pressed={query.status === "partly_read"} hint="Part read, or column names only"
                    onPress={() => update({ status: "partly_read" })} />
        <StatusCard status="failed" label="Failed" value={counts?.failed ?? null} all={all}
                    pressed={query.status === "failed"} hint="Need a retry" onPress={() => update({ status: "failed" })} />
      </section>
      <div className="card inv-eco">
      <div className="inv-eco-head inv-eco-head--bar">
        <div>
          <h2 className="section-title">Data Objects</h2>
          <p className="muted section-lede">Every table, file, collection and mailbox the sources list now, with how far
            discovery got. Select a name to see its elements. Uploaded files are under Uploaded files.</p>
        </div>
        <div className="inv-seg" role="group" aria-label="Columns">
          {(Object.keys(COLUMN_LABEL) as Columns[]).map((c) => (
            <button key={c} type="button" aria-pressed={columns === c}
                    onClick={() => update({ view: c === "discovery" ? undefined : c, offset: offset || undefined })}>
              {COLUMN_LABEL[c]}</button>
          ))}
        </div>
      </div>
      <div className="inv-toolbar">
        <form role="search" onSubmit={(e) => { e.preventDefault(); update({ q: q.trim() || undefined }); }}>
          <SearchField aria-label="Search data objects" value={q} placeholder="Search by name or source"
                       onChange={(e: { target: HTMLInputElement }) => setQ(e.target.value)} />
        </form>
        <Select size="lg" value={query.system ?? ""} aria-label="Data source"
                options={[{ value: "", label: "All sources" },
                          ...systems.filter((s) => s.source_id).map((s) => ({ value: s.name, label: s.name }))]}
                onValueChange={(v: string) => update({ system: v || undefined })} />
        <Select size="lg" value={query.object_type ?? ""} aria-label="Object type"
                options={[{ value: "", label: "All types" },
                          ...Object.entries(TYPE_LABEL).map(([value, label]) => ({ value, label: capital(plural(label.toLowerCase())) }))]}
                onValueChange={(v: string) => update({ object_type: v || undefined })} />
      </div>
      {error ? <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>
        : !data ? <Skeleton /> : data.total === 0 ? (
        <div className="fd-empty">
          <p className="fd-empty-title">{filtered ? "No objects match these filters" : "No objects listed yet"}</p>
          <p className="fd-empty-text">{filtered ? "Change the search or the filters above." : "A source's objects appear after its first scan."}</p>
        </div>
      ) : (
        <>
          <div className="inv-table table-scroll">
            <Table aria-label="Data objects">
              <TableHeader><TableRow>
                <TableHead className="cell-first">Data Object</TableHead>
                {discovery && <TableHead>Discovery Status</TableHead>}
                <TableHead>Data Source</TableHead>
                {ownership && <><TableHead>Owner</TableHead><TableHead>Application</TableHead><TableHead>Hosting</TableHead></>}
                {discovery && <>
                  <TableHead className="num">Size</TableHead>
                  <TableHead className="num" title="Findings in the latest read nobody has marked not sensitive">Confidential</TableHead>
                  <TableHead title="The run that read it last">Last Job</TableHead>
                </>}
                <TableHead className="cell-last">Actions</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {data.objects.map((o) => {
                  const records = o.records ?? o.messages;
                  const source = bySource.get(o.system);
                  return (
                    <TableRow key={`${o.system}/${o.key}`}>
                      <TableCell className="cell-first">
                        <span className="cell-stack">
                          <button type="button" className="inv-link mono inv-object" title={o.name}
                                  onClick={() => setOpened(o)}>{o.name}</button>
                          <span className="cell-sub">{TYPE_LABEL[o.object_type] ?? o.object_type} · {SHAPE_LABEL[o.shape] ?? o.shape}</span>
                        </span>
                      </TableCell>
                      {discovery && <TableCell data-label="Discovery Status"><DiscoveryStatus coverage={o.coverage} detail /></TableCell>}
                      <TableCell data-label="Data Source">
                        <span className="cell-stack">
                          <Link to={`/inventory/sources/${encodeURIComponent(o.system)}`}>{o.system}</Link>
                          <span><ConnectorChip kind={o.kind} /></span>
                        </span>
                      </TableCell>
                      {ownership && <>
                        <TableCell data-label="Owner">{source?.owner?.owner ?? <span className="cell-sub">No owner</span>}</TableCell>
                        <TableCell data-label="Application">{source?.application?.name ?? <span className="cell-sub">None</span>}</TableCell>
                        <TableCell data-label="Hosting">{source?.hosting ? HOSTING_LABEL[source.hosting] : <span className="cell-sub">Not set</span>}</TableCell>
                      </>}
                      {discovery && <>
                        <TableCell data-label="Size" className="num">
                          {records != null ? `${format(records)} ${recordsNoun(o.object_type).toLowerCase()}` : sizeText(o.size_bytes)}
                        </TableCell>
                        <TableCell data-label="Confidential" className="num"><Confidential count={o.needs_action} worst={o.coverage.worst} /></TableCell>
                        <TableCell data-label="Last Job"><LastJob run={o.last_run} ms={o.newest_ms} /></TableCell>
                      </>}
                      <TableCell className="cell-last">
                        <ObjectActions system={o.system} object={o} failed={o.coverage.worst === "failed"}
                                       canRescan={canRescan(o.system)} openLabel={`Elements in ${o.name}`}
                                       onOpen={() => setOpened(o)} />
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
          <Pager offset={data.offset} shown={data.objects.length} total={data.total} limit={limit} noun="objects"
                 onOffset={(n) => update({ offset: n || undefined })}
                 onLimit={(n) => update({ limit: n === DEFAULT_LIMIT ? undefined : n })} />
        </>
      )}
      </div>
      {opened && <ElementsDialog object={opened} system={opened.system} sourceId={opened.source_id}
                                 onClose={() => setOpened(null)} />}
    </>
  );
}

/** An object's findings needing action, or what nothing found means for it. */
export function Confidential({ count, worst }: { count: number; worst: string }) {
  if (count > 0) {
    return <span className="cell-stack"><span className="cell-strong">{format(count)}</span><span className="cell-sub">need action</span></span>;
  }
  const read = worst === "complete" || worst === "sampled";
  return <span className="cell-sub">{read ? "None found" : "None found so far"}</span>;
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
  const tab = query.tab ?? "sources";
  const limit = query.limit ?? DEFAULT_LIMIT;
  const offset = query.offset ?? 0;
  const columns: Columns = query.view ?? "discovery";
  // the systems list is paged and narrowed by family and state here: its own request ignores them
  const listQuery = { ...query, tab: undefined, offset: undefined, limit: undefined, status: undefined,
                      system: undefined, family: undefined, health: undefined, view: undefined,
                      sort: undefined, dir: undefined,
                      ...(tab === "objects" ? { q: undefined, object_type: undefined } : {}),
                      ...(tab === "applications" ? NO_FILTERS : {}) };
  const listKey = JSON.stringify(listQuery);
  const { data, error, refresh } = usePoll(() => api.inventory(listQuery), null, [listKey]);
  // web K15: the uploaded files' own row, and the Data Objects tab's count; neither is added in
  const uploads = usePoll(() => api.inventoryUploads({ limit: 10 }), null, []);
  const objectsCount = usePoll(() => api.inventoryObjects({ limit: 10 }), null, []);
  const sources = usePoll(api.sources, null, []);  // Run Discovery: whether a source can run now
  const [view, setView] = useState<InventoryPage | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(() => Boolean(query.type?.length || query.kind || query.group
                                                               || query.high_risk || query.not_fully_read
                                                               || query.application || query.organization
                                                               || query.department || query.hosting));
  const apps = usePoll(api.applications, null, []);  // web W119: More Filters' choices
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
    await Promise.all([refresh(), uploads.refresh(), objectsCount.refresh(), sources.refresh(), apps.refresh()]);
    setRefreshing(false);
    announce("Inventory refreshed.");
  }
  function setOwner(name: string, owner: InventoryOwner) {
    setView((v) => v && { ...v, systems: v.systems.map((s) => (s.name === name ? { ...s, owner } : s)) });
  }
  const clear = () => update(NO_FILTERS);
  function openApplication(id: string) {  // web W119: an application's sources
    update({ ...NO_FILTERS, tab: undefined, application: id });
    setFiltersOpen(true);
  }

  const chosen = query.type ?? [];
  const shown = useMemo(() => (view?.systems ?? [])
    .filter((s) => (!query.family || s.family === query.family) && (!query.health || sourceHealth(s).health === query.health))
    .sort(sourceOrder(query.sort, query.dir)), [view, query.family, query.health, query.sort, query.dir]);
  const families = useMemo(() => [...new Set((view?.systems ?? []).map((s) => s.family))], [view]);
  const filtered = isFiltered(query) || Boolean(query.family || query.health);
  const hasMail = Boolean(view?.systems.some((s) => s.kind === "m365mail"));
  const groups = view?.groups;
  const upload = uploads.data?.summary;
  const showUploads = Boolean(upload && upload.files > 0 && !filtered && offset === 0 && tab === "sources");
  const page = shown.slice(offset, offset + limit);
  const activeFilters = chosen.length + (query.kind ? 1 : 0) + (query.high_risk ? 1 : 0)
    + (query.not_fully_read ? 1 : 0) + (query.group ? 1 : 0) + (query.application ? 1 : 0)
    + (query.organization ? 1 : 0) + (query.department ? 1 : 0) + (query.hosting ? 1 : 0);
  const appList = apps.data?.applications ?? [];
  const distinct = (key: "organization" | "department") =>
    [...new Set(appList.map((a) => a[key]).filter((v): v is string => Boolean(v)))].sort();
  const sourceList = sources.data?.sources ?? [];
  const objectsTotal = objectsCount.data?.total;

  return (
    <>
      <PageHeader title="Data Ecosystem"
        meta="Every connected source, how much of it has been discovered, and the confidential data found in it."
        actions={
          <div className="header-actions">
            <Button variant="outline" onClick={() => void onRefresh()} disabled={refreshing} aria-busy={refreshing}>
              <RefreshCw aria-hidden="true" />{refreshing ? "Refreshing…" : "Refresh"}
            </Button>
            <ExportMenu query={listQuery} count={view?.counts.systems ?? 0} noun="source" level="systems"
                        mailNote={canEdit && hasMail} />
            {canEdit && <Button as={Link} to="/sources"><Plus aria-hidden="true" />Add Data Source</Button>}
          </div>}>
        <TabsList variant="line" className="tabs44 inv-tabs" aria-label="Data Ecosystem">
          <TabsTrigger active={tab === "sources"} onSelect={() => update({ tab: undefined, q: undefined, status: undefined, system: undefined, object_type: undefined })}>
            Data Sources <Badge variant="secondary">{view ? format(view.counts.systems) : "—"}</Badge>
          </TabsTrigger>
          <TabsTrigger active={tab === "objects"} onSelect={() => update({ tab: "objects", q: undefined, family: undefined, health: undefined })}>
            Data Objects <Badge variant="secondary">{objectsTotal != null ? format(objectsTotal) : "—"}</Badge>
          </TabsTrigger>
          <TabsTrigger active={tab === "applications"} onSelect={() => update({ ...NO_FILTERS, tab: "applications", status: undefined, system: undefined, object_type: undefined })}>
            Applications <Badge variant="secondary">{apps.data ? format(appList.length) : "—"}</Badge>
          </TabsTrigger>
        </TabsList>
      </PageHeader>

      {/* web W130 (08): the four key numbers for the sources shown */}
      {tab === "sources" && view && (
        <EcosystemKpis rows={shown} sort={query.sort ?? "confidential"} dir={query.dir}
                       onSort={(sort, dir) => update({ ...sortParams(sort, dir), offset: undefined })}
                       onShowAttention={() => update({ health: "attention" })} />
      )}
      {tab === "sources" && !view && !error && (
        <section aria-label="Key numbers" className="kpis kpi-row" aria-busy="true">
          {[0, 1, 2, 3].map((i) => <div key={i} className="card kpi-card kpi-card--loading" />)}
        </section>
      )}
      {tab === "objects" && view && (
        <ObjectsTab query={query} update={update} systems={view.systems} limit={limit}
                    canRescan={(system) => canEdit && runnable(sources.data?.sources.find((s) => s.name === system))} />
      )}
      {tab === "applications" && view && (
        <ApplicationsTab systems={view.systems} canEdit={canEdit} onOpen={openApplication}
                         onChanged={() => void Promise.all([refresh(), apps.refresh()])} />
      )}

      {tab === "sources" && (
        <div className="card inv-eco">
          <div className="inv-eco-head inv-eco-head--bar">
            <div>
              <h2 className="section-title">Data Sources</h2>
              <p className="muted section-lede">
                {counted(shown.length, "source")}{view ? ` · ${counted(shown.reduce((n, s) => n + s.objects, 0), "data object")}` : ""}.
                {" "}{SORT_TEXT[`${query.sort ?? "confidential"}:${sortDir(query.sort ?? "confidential", query.dir)}`]} Uploaded files are a row of their own, never counted among the sources.
              </p>
            </div>
            <div className="inv-seg" role="group" aria-label="Columns">
              {(Object.keys(COLUMN_LABEL) as Columns[]).map((c) => (
                <button key={c} type="button" aria-pressed={columns === c}
                        onClick={() => update({ view: c === "discovery" ? undefined : c, offset: offset || undefined })}>
                  {COLUMN_LABEL[c]}</button>
              ))}
            </div>
          </div>

          <div className="inv-toolbar">
            <form role="search" onSubmit={(e) => { e.preventDefault(); update({ q: q.trim() || undefined }); }}>
              <SearchField aria-label="Search data sources" value={q} placeholder="Search by source name"
                           onChange={(e: { target: HTMLInputElement }) => setQ(e.target.value)} />
            </form>
            <Select size="lg" value={query.family ?? ""} aria-label="Category"
                    options={[{ value: "", label: "All categories" },
                              ...families.map((f) => ({ value: f, label: FAMILY_LABEL[f] ?? f }))]}
                    onValueChange={(v: string) => update({ family: v || undefined })} />
            <Select size="lg" value={query.health ?? ""} aria-label="Status"
                    options={[{ value: "", label: "Any status" }, ...HEALTHS.map((h) => ({ value: h, label: HEALTH_LABEL[h] }))]}
                    onValueChange={(v: string) => update({ health: v || undefined })} />
            <div className="inv-toolbar-right">
              {filtered && <Button variant="ghost" onClick={clear}>Clear Filters</Button>}
              <Button variant="outline" aria-expanded={filtersOpen} aria-controls="inv-filters"
                      onClick={() => setFiltersOpen(!filtersOpen)}>
                <SlidersHorizontal aria-hidden="true" />More Filters{activeFilters ? ` (${activeFilters})` : ""}
              </Button>
            </div>
          </div>

          {filtersOpen && (
            <div id="inv-filters" className="fd-filters inv-filters" role="group" aria-label="More filters">
              <TypeFilter present={view?.types_present ?? []} chosen={chosen} onChange={(type) => update({ type })} />
              <Select size="lg" value={query.kind ?? ""} aria-label="Connector"
                      options={[{ value: "", label: "Every connector" },
                                ...CONNECTORS.map((c) => ({ value: c.kind, label: c.name }))]}
                      onValueChange={(v: string) => update({ kind: v || undefined })} />
              <Select size="lg" value={query.group ?? ""} aria-label="Group by"
                      options={[{ value: "", label: "No grouping" },
                                ...Object.entries(GROUP_LABEL).map(([value, label]) => ({ value, label: `Group by ${label.toLowerCase()}` }))]}
                      onValueChange={(v: string) => update({ group: v || undefined, value: undefined })} />
              <Select size="lg" value={query.application ?? ""} aria-label="Application"
                      options={[{ value: "", label: "Any application" }, { value: "none", label: "No application" },
                                ...appList.map((a) => ({ value: a.id, label: a.name }))]}
                      onValueChange={(v: string) => update({ application: v || undefined })} />
              {distinct("organization").length > 0 && (
                <Select size="lg" value={query.organization ?? ""} aria-label="Organization"
                        options={[{ value: "", label: "Any organization" },
                                  ...distinct("organization").map((o) => ({ value: o, label: o }))]}
                        onValueChange={(v: string) => update({ organization: v || undefined })} />
              )}
              {distinct("department").length > 0 && (
                <Select size="lg" value={query.department ?? ""} aria-label="Department"
                        options={[{ value: "", label: "Any department" },
                                  ...distinct("department").map((d) => ({ value: d, label: d }))]}
                        onValueChange={(v: string) => update({ department: v || undefined })} />
              )}
              <Select size="lg" value={query.hosting ?? ""} aria-label="Hosting"
                      options={[{ value: "", label: "Any hosting" },
                                ...HOSTINGS.map((h) => ({ value: h, label: HOSTING_LABEL[h] })),
                                { value: "not_set", label: "Hosting not set" }]}
                      onValueChange={(v: string) => update({ hosting: (v || undefined) as typeof query.hosting })} />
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

          {error && (
            <div className="inline-error" role="alert">
              {errorCopy(error instanceof ApiError ? error.code : "unexpected_error").title}{" "}
              <Button variant="outline" size="sm" onClick={() => void refresh()}>Retry</Button>
            </div>
          )}

          {!view && !error && <Skeleton />}
          {view && shown.length === 0 && !showUploads && (
            <div className="fd-empty">
              {filtered ? (
                <>
                  <p className="fd-empty-title">No sources match these filters</p>
                  <Button variant="outline" onClick={clear}>Clear Filters</Button>
                </>
              ) : (
                <>
                  <p className="fd-empty-title">No sources connected yet</p>
                  <p className="fd-empty-text">Connect a source to see where personal data lives. An empty list doesn't mean you hold none.</p>
                  {canEdit ? <Button as={Link} to="/sources"><Plus aria-hidden="true" />Add Data Source</Button>
                    : <p className="fd-empty-text">Ask an admin to add one.</p>}
                </>
              )}
            </div>
          )}

          {view && (shown.length > 0 || showUploads) && !groups && (
            <>
              <SystemsTable rows={page} label="Data sources" canEdit={canEdit} onOwner={setOwner} types={chosen}
                            uploads={showUploads ? upload : null} columns={columns} sources={sourceList}
                            sort={query.sort ?? "confidential"} dir={query.dir}
                            onSort={(sort, dir) => update({ ...sortParams(sort, dir), offset: undefined })} />
              <Pager offset={offset} shown={page.length} total={shown.length} limit={limit} noun="sources"
                     onOffset={(n) => update({ offset: n || undefined })}
                     onLimit={(n) => update({ limit: n === DEFAULT_LIMIT ? undefined : n })} />
            </>
          )}
          {view && shown.length > 0 && groups && (
            <section aria-label={`Sources by ${GROUP_LABEL[groups.by].toLowerCase()}`} className="inv-groups">
              {groups.overlap && <p className="page-lede">A source can count under several, so groups don't add up.</p>}
              {groups.items.map((g) => {
                const open = query.value === g.id;
                const rows = shown.filter((s) => g.systems?.includes(s.name));
                return (
                  <div key={g.id} className="inv-group">
                    <button type="button" className="inv-group-btn" aria-expanded={open}
                            aria-label={`${g.id}: ${format(g.count)} sources`}
                            onClick={() => update({ value: open ? undefined : g.id })}>
                      <span>{groupLabel(groups.by, g.id)}</span><span className="num cell-sub">{counted(g.count, "source")}</span>
                    </button>
                    {open && <SystemsTable rows={rows} label={`Sources: ${groupLabel(groups.by, g.id)}`} columns={columns}
                                           canEdit={canEdit} onOwner={setOwner} types={chosen} sources={sourceList} />}
                  </div>
                );
              })}
            </section>
          )}
        </div>
      )}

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

