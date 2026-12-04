/**
 * One system in the Data Inventory (web W63), laid out as the Data Ecosystem design's Data
 * Source page (web W114): back, its name with the shape most of its objects have, Run Discovery
 * (an administrator's: Choose Data for this source, W113) and Download Report (the export);
 * four figures (objects, the size its connector recorded, findings needing action, how many
 * objects discovery read); then its objects, searchable and in pages, each with its size,
 * records, discovery status and the source's schedule. A row's menu opens its data types, risk
 * and last read. Owner and candidate regulations stay in the header.
 * Masked names and counts only; never a value. The first open of a large system waits on its
 * request ("Preparing N objects…"), never polls.
 */
import { ArrowLeft, Boxes, Database, MoreHorizontal, Play, RefreshCw, ScanSearch, ShieldAlert, SlidersHorizontal } from "lucide-react";
import { Fragment, useEffect, useRef, useState } from "react";
import { Link, useLocation, useParams } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { InventoryObject, InventoryOwner, InventorySystemPage } from "../api/types";
import { useAnnounce } from "../components/Announcer";
import { PageHeader } from "../components/PageHeader";
import { errorCopy } from "../copy/errors";
import {
  Badge, Button, SearchField, Select, StatCard, Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from "../ds";
import { formatShortDateTime } from "../format";
import { usePoll } from "../hooks/usePoll";
import { useCan } from "../session/SessionGate";
import { INVENTORY, StatusBadge } from "../status/badges";
import { groupLabel, NeedsAction } from "./Inventory";
import {
  counted, CoverageCell, DEFAULT_LIMIT, discovered, DiscoveryStatus, ExportMenu, GROUP_LABEL, kindOf,
  LastScanned, objectNoun, OwnerCell, Pager, RiskCell, scheduleOf, SHAPE_LABEL, sizeText, TYPE_LABEL, TypeChips,
  TypeFilter, useInventoryQuery,
} from "./inventoryParts";

const format = (n: number) => n.toLocaleString("en-US");
const OBJECT_GROUPS = ["shape", "object_type", "regulation"];
const COLUMNS = 6;

function ObjectName({ row }: { row: InventoryObject }) {
  return (
    <span className="cell-stack">
      <span className="mono inv-object" title={row.name}>{row.name}</span>
      <span className="cell-sub">
        {TYPE_LABEL[row.object_type] ?? row.object_type} · {SHAPE_LABEL[row.shape] ?? row.shape}
        {row.messages != null && ` · ${format(row.messages)} messages`}
      </span>
    </span>
  );
}

/** What a row's menu opens: the object's data types, risk, findings and its latest read. */
function ObjectDetails({ row, sourceId }: { row: InventoryObject; sourceId: string | null }) {
  return (
    <dl className="inv-object-more">
      <div><dt>Data types</dt><dd>{row.types.length ? <TypeChips types={row.types} />
        : <span className="cell-sub">None found in what was read</span>}</dd></div>
      <div><dt>Risk</dt><dd><RiskCell risk={row.risk} /></dd></div>
      <div><dt>Needs action</dt><dd><NeedsAction count={row.needs_action} sourceId={sourceId} /></dd></div>
      <div><dt>Coverage</dt><dd><CoverageCell coverage={row.coverage} /></dd></div>
      <div><dt>Last scanned</dt><dd><LastScanned ms={row.newest_ms} /></dd></div>
      {row.regulations.length > 0 && <div><dt>Candidate regulations</dt><dd>{row.regulations.join(", ")}</dd></div>}
    </dl>
  );
}

export function InventorySystem() {
  const { name = "" } = useParams();
  const location = useLocation();
  const expected = (location.state as { objects?: number } | null)?.objects ?? 0;
  const [query, update, key] = useInventoryQuery();
  const limit = query.limit ?? DEFAULT_LIMIT;
  const canEdit = useCan()("admin");
  const announce = useAnnounce();
  const { data, error, refresh } = usePoll(() => api.inventorySystem(name, { ...query, limit }), null, [name, key]);
  const sources = usePoll(api.sources, null, []);  // the Scheduler column, and whether it can run now
  const [view, setView] = useState<InventorySystemPage | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(() => Boolean(query.type?.length || query.group));
  const [opened, setOpened] = useState<string | null>(null);
  const [q, setQ] = useState(query.q ?? "");
  const title = useRef<HTMLHeadingElement>(null);
  const tableTitle = useRef<HTMLHeadingElement>(null);
  useEffect(() => { if (data) setView(data); }, [data]);
  useEffect(() => { setQ(query.q ?? ""); }, [query.q]);
  useEffect(() => { title.current?.focus(); }, [name]);  // design DD18: focus moves to the page

  async function onRefresh() {
    setRefreshing(true);
    await refresh();
    setRefreshing(false);
    announce("Inventory refreshed.");
  }
  function goTo(offset: number) {
    update({ offset: offset || undefined });
    if (view) announce(`Objects from ${format(offset + 1)}`);
    requestAnimationFrame(() => tableTitle.current?.focus());
  }
  function setOwner(owner: InventoryOwner) {
    setView((v) => v && { ...v, system: { ...v.system, owner } });
  }

  const notFound = error instanceof ApiError && error.status === 404;
  const system = view?.system;
  const kind = system ? kindOf(system.kind) : null;
  const source = sources.data?.sources.find((s) => s.name === name);
  const runnable = Boolean(source && (source.saved_source || source.folder_source
                                      || (source.job_file && source.scheduler_running)));
  const schedule = scheduleOf(source);
  const groups = view?.groups;
  const inGroup = query.group && query.value;
  const crumbs = (
    <nav aria-label="Breadcrumb" className="breadcrumb"><Link to="/inventory">Data Inventory</Link> / <span>{name}</span></nav>
  );
  const back = (
    <Button as={Link} to="/inventory" variant="outline" size="icon" aria-label="Back to the Data Inventory" className="inv-back">
      <ArrowLeft aria-hidden="true" /></Button>
  );

  if (notFound) {
    return (
      <>
        <PageHeader crumbs={crumbs} title={<span ref={title} tabIndex={-1}>{name}</span>} />
        <div className="fd-empty">
          <p className="fd-empty-title">This system isn't in the inventory</p>
          <Button as={Link} to="/inventory" variant="outline">Back to the Inventory</Button>
        </div>
      </>
    );
  }

  const meta = system && [kind?.name, counted(system.objects, "data object"),
    system.newest_ms ? `Newest read ${formatShortDateTime(system.newest_ms)}` : null].filter(Boolean).join(" · ");
  const reach = system?.coverage ? discovered(system.coverage) : null;
  const noun = system ? objectNoun(system.kind, system.family) : "object";

  return (
    <>
      <PageHeader crumbs={crumbs}
        title={<span className="inv-title">{back}<span ref={title} tabIndex={-1}>{name}</span></span>}
        badge={<>
          {system?.shape && <Badge variant="outline" className="inv-shape">{SHAPE_LABEL[system.shape] ?? system.shape}</Badge>}
          {system?.run_state && <StatusBadge spec={INVENTORY[system.run_state]} />}
        </>}
        meta={meta || undefined}
        actions={
          <div className="header-actions">
            <Button variant="ghost" onClick={() => void onRefresh()} disabled={refreshing} aria-busy={refreshing}>
              <RefreshCw aria-hidden="true" />{refreshing ? "Refreshing…" : "Refresh"}
            </Button>
            {canEdit && runnable && (
              <Button as={Link} to={`/scans/new?source=${encodeURIComponent(name)}`} variant="outline">
                <Play aria-hidden="true" />Run Discovery</Button>
            )}
            <ExportMenu query={query} count={view?.total ?? 0} noun="object" level="objects" system={name}
                        label="Download Report" mailNote={canEdit && system?.kind === "m365mail"} />
          </div>}>
        {system && (
          <div className="inv-system-facts">
            <span>Owner: <OwnerCell system={name} owner={system.owner} canEdit={canEdit} onSaved={setOwner} /></span>
            {system.owner && <span className="cell-sub">Set by {system.owner.set_by}, {formatShortDateTime(system.owner.set_ms)}</span>}
            <span>Candidate regulations: {system.regulations.length ? system.regulations.join(", ") : "none"}
              <span className="cell-sub"> (candidates without legal review)</span></span>
            <span>Source: <Link to="/sources">{name}</Link></span>
            {system.state === "no_longer_scanned" && system.deleted_ms != null && (
              <StatusBadge spec={{ ...INVENTORY.no_longer_scanned, label: `No longer scanned since ${formatShortDateTime(system.deleted_ms)}` }} />
            )}
          </div>
        )}
      </PageHeader>

      {system && system.state !== "not_scanned_yet" && (
        <section aria-label="Key numbers" className="kpis">
          <StatCard label="Data Objects" tone="sky" icon={<Boxes aria-hidden="true" />} value={format(system.objects)} />
          <StatCard label="Total Size" tone="blue" icon={<Database aria-hidden="true" />} value={sizeText(system.size_bytes)}
                    hint={<span className="kpi-hint">{system.size_bytes == null ? "Not recorded for these objects"
                      : system.sized < system.objects ? `Recorded for ${format(system.sized)} of ${format(system.objects)}`
                      : "As the source reported it"}</span>} />
          <StatCard label="Confidential Findings" tone="violet" icon={<ShieldAlert aria-hidden="true" />}
                    value={format(system.needs_action)}
                    hint={<span className="kpi-hint">Need action, in the latest read</span>} />
          <StatCard label="Discovery Coverage" tone="green" icon={<ScanSearch aria-hidden="true" />}
                    value={reach ? `${format(reach.read)} of ${format(reach.total)}` : "—"}
                    hint={<span className="kpi-hint">{counted(reach?.total ?? 0, noun).replace(/^[\d,]+ /, "")} read in full or sampled</span>} />
        </section>
      )}

      {error && !notFound && (
        <div className="inline-error" role="alert">
          {errorCopy(error instanceof ApiError ? error.code : "unexpected_error").title}{" "}
          <Button variant="outline" size="sm" onClick={() => void refresh()}>Retry</Button>
        </div>
      )}
      {!view && !error && (
        <p className="page-lede" aria-busy="true" role="status">
          {expected > 0 ? `Preparing ${format(expected)} objects…` : "Preparing objects…"}
        </p>
      )}

      {system?.state === "not_scanned_yet" && (
        <div className="fd-empty">
          <p className="fd-empty-title">Not scanned yet</p>
          <p className="fd-empty-text">This system's objects appear after its first scan.</p>
        </div>
      )}

      {view && system?.state !== "not_scanned_yet" && (
        <div className="card inv-eco">
          <div className="inv-toolbar">
            <form role="search" onSubmit={(e) => { e.preventDefault(); update({ q: q.trim() || undefined }); }}>
              <SearchField aria-label="Search data objects" value={q} placeholder="Search Data Objects"
                           onChange={(e: { target: HTMLInputElement }) => setQ(e.target.value)} />
            </form>
            <div className="inv-toolbar-right">
              <Button variant="outline" aria-expanded={filtersOpen} aria-controls="inv-filters"
                      onClick={() => setFiltersOpen(!filtersOpen)}>
                <SlidersHorizontal aria-hidden="true" />Filters</Button>
            </div>
          </div>
          {filtersOpen && (
            <div id="inv-filters" className="fd-filters inv-filters" role="group" aria-label="Filters">
              <TypeFilter present={(system?.types ?? []).map((t) => ({ entity: t.entity, name: t.name }))}
                          chosen={query.type ?? []} onChange={(type) => update({ type })} />
              <Select size="lg" value={query.group ?? ""} aria-label="Group by"
                      options={[{ value: "", label: "No grouping" },
                                ...OBJECT_GROUPS.map((value) => ({ value, label: `Group by ${GROUP_LABEL[value].toLowerCase()}` }))]}
                      onValueChange={(v: string) => update({ group: v || undefined, value: undefined })} />
            </div>
          )}

          {groups && !inGroup && (
            <section aria-label={`Objects by ${GROUP_LABEL[groups.by].toLowerCase()}`} className="inv-groups">
              {groups.overlap && <p className="page-lede">An object can count under several, so groups don't add up.</p>}
              {groups.items.map((g) => (
                <div key={g.id} className="inv-group">
                  <button type="button" className="inv-group-btn" aria-expanded={false}
                          aria-label={`${g.id}: ${format(g.count)} objects`} onClick={() => update({ value: g.id })}>
                    <span>{groupLabel(groups.by, g.id)}</span><span className="num cell-sub">{counted(g.count, "object")}</span>
                  </button>
                </div>
              ))}
            </section>
          )}
          {(!groups || inGroup) && (view.total === 0 ? (
            <div className="fd-empty">
              <p className="fd-empty-title">{query.type?.length || query.q ? "No objects match these filters"
                : "The latest scan listed no objects in this system."}</p>
              <CoverageCell coverage={system?.coverage ?? null} />
            </div>
          ) : (
            <section aria-labelledby="objects-title" className={inGroup ? "inv-objects inv-objects--titled" : "inv-objects"}>
              <div className={inGroup ? "section-bar" : "sr-only"}>
                <h2 id="objects-title" ref={tableTitle} tabIndex={-1} className="section-title">
                  {inGroup ? groupLabel(query.group!, query.value!) : "Data Objects"}
                </h2>
                {inGroup && <Button variant="link" onClick={() => update({ value: undefined })}>All groups</Button>}
              </div>
              <div className="inv-table table-scroll">
                <Table aria-label={`Objects in ${name}`}>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="cell-first">Data Object</TableHead>
                      <TableHead className="num">Size</TableHead>
                      <TableHead className="num">Records</TableHead>
                      <TableHead>Discovery Status</TableHead>
                      <TableHead>Scheduler</TableHead>
                      <TableHead className="cell-last"><span className="sr-only">More</span></TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {view.objects.map((row) => {
                      const open = opened === row.key;
                      return (
                        <Fragment key={row.key}>
                          <TableRow>
                            <TableCell className="cell-first"><ObjectName row={row} /></TableCell>
                            <TableCell className="num">{sizeText(row.size_bytes)}</TableCell>
                            <TableCell className="num">{row.records == null ? "—" : format(row.records)}</TableCell>
                            <TableCell><DiscoveryStatus worst={row.coverage.worst} /></TableCell>
                            <TableCell>{schedule}</TableCell>
                            <TableCell className="cell-last">
                              <Button variant="outline" size="icon" aria-expanded={open}
                                      aria-label={`More about ${row.name}`}
                                      onClick={() => setOpened(open ? null : row.key)}><MoreHorizontal aria-hidden="true" /></Button>
                            </TableCell>
                          </TableRow>
                          {open && (
                            <TableRow className="inv-row--more">
                              <TableCell colSpan={COLUMNS}><ObjectDetails row={row} sourceId={system?.source_id ?? null} /></TableCell>
                            </TableRow>
                          )}
                        </Fragment>
                      );
                    })}
                  </TableBody>
                </Table>
              </div>
              <Pager offset={view.offset} shown={view.objects.length} total={view.total} limit={limit} noun="objects"
                     onOffset={goTo} onLimit={(n) => update({ limit: n === DEFAULT_LIMIT ? undefined : n })} />
            </section>
          ))}
        </div>
      )}
      <p className="cell-sub inv-footnote">Candidate regulations are candidates without legal review. Zero findings never means an object holds no personal data.</p>
    </>
  );
}
