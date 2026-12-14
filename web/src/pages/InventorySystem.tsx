/**
 * One system in the Data Inventory (web W63), laid out as the Data Ecosystem design's Data
 * Source page (web W114) and its redesign (web W115, one page for tables, objects, collections
 * and files): back, its name with its connector, its state in a word and its shape, Run Discovery
 * (an administrator's: Choose Data for this source, W113) and Download Report (the export); a
 * strip of facts (category, owner, schedule, last discovery, candidate regulations); four figures
 * named for what the source holds ("Tables 6"); then its objects, searchable, by discovery
 * status, in pages: records, size, findings needing action with their categories, discovery
 * status and the last scan. A name or the eye opens its data types (ElementsDialog).
 *
 * The facts also say its application (with the organization and department it serves), hosting and
 * residency (web W119); an administrator edits them (ContextDialog). The design's ids,
 * "configured" counts, job ids and Add Tables have no definition or data behind them yet, so they
 * are left out.
 * Masked names and counts only; never a value. The first open of a large system waits on its
 * request ("Preparing N objects…"), never polls.
 */
import { ArrowLeft, Play, RefreshCw, SlidersHorizontal } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useParams } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { InventoryObject, InventoryOwner, InventoryStatus, InventorySystemPage, OverviewCategory } from "../api/types";
import { CATEGORY_LABELS } from "../categories";
import { useAnnounce } from "../components/Announcer";
import { PageHeader } from "../components/PageHeader";
import { ObjectActions } from "../components/ObjectActions";
import { SourceKpis } from "../components/SourceKpis";
import { errorCopy } from "../copy/errors";
import {
  Badge, Button, SearchField, Select, Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from "../ds";
import { formatShortDateTime } from "../format";
import { usePoll } from "../hooks/usePoll";
import { useCan } from "../session/SessionGate";
import { INVENTORY, StatusBadge } from "../status/badges";
import { Confidential, ConnectorChip, groupLabel, runnable } from "./Inventory";
import { ContextDialog, HOSTING_LABEL } from "./InventoryApplications";
import { ElementsDialog } from "./InventoryElements";
import {
  capital, CategoryCounts, counted, CoverageCell, DEFAULT_LIMIT, discovered, DiscoveryStatus, ExportMenu,
  FAMILY_LABEL, fileKind, GROUP_LABEL, HealthBadge, LastScanned, objectNoun, OwnerCell, Pager, percent, plural,
  recordsNoun, scheduleOf, SHAPE_LABEL, sizeText, sourceHealth, STATUS_LABEL, STATUSES, TYPE_LABEL, TypeFilter,
  useInventoryQuery,
} from "./inventoryParts";

const format = (n: number) => n.toLocaleString("en-US");
const CATEGORY_ORDER: OverviewCategory[] = ["pi", "phi", "pfi", "sens", "oid", "cred", "custom"];
const OBJECT_GROUPS = ["shape", "object_type", "regulation"];

/** What the objects of a source are, said for its kind (the design's lede under "Tables · 6"). */
function lede(kind: string, noun: string): string {
  if (noun === "table") return "Tables in this source that discovery reads. Every column is checked; values are read to find personal data and never stored.";
  if (noun === "collection") return "Collections discovery samples documents from. Nested fields are read as paths, for example address.city.";
  if (noun === "mailbox") return "Mailboxes discovery reads: each message with its attachments.";
  if (noun === "file") return "Every file in this source and what discovery found in it.";
  if (kind === "salesforce") return "Salesforce objects discovery reads. Each record's fields are checked, and attached files where they're included.";
  return "Every object in this source and what discovery found in it.";
}

function ObjectName({ row, onOpen }: { row: InventoryObject; onOpen: () => void }) {
  const file = row.object_type === "file" ? fileKind(row.name) : null;
  return (
    <span className="inv-objname">
      {file && <span className={`inv-filetag inv-filetag--${file.tag.toLowerCase()}`} aria-hidden="true">{file.tag}</span>}
      <span className="cell-stack">
        <button type="button" className="inv-link mono inv-object" title={row.name} onClick={onOpen}>{row.name}</button>
        <span className="cell-sub">
          {file ? file.words : TYPE_LABEL[row.object_type] ?? row.object_type} · {SHAPE_LABEL[row.shape] ?? row.shape}
        </span>
      </span>
    </span>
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
  const sources = usePoll(api.sources, null, []);  // the schedule, and whether it can run now
  const [view, setView] = useState<InventorySystemPage | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [contextOpen, setContextOpen] = useState(false);  // web W119
  const contextButton = useRef<HTMLButtonElement>(null);
  const [filtersOpen, setFiltersOpen] = useState(() => Boolean(query.type?.length || query.group));
  const [opened, setOpened] = useState<InventoryObject | null>(null);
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
  async function contextSaved() {  // web W119: the page reads the saved context back
    setContextOpen(false);
    await refresh();
    announce(`Business context of ${name} saved.`);
    requestAnimationFrame(() => contextButton.current?.focus());
  }

  const notFound = error instanceof ApiError && error.status === 404;
  const system = view?.system;
  const source = sources.data?.sources.find((s) => s.name === name);
  const schedule = scheduleOf(source);
  const groups = view?.groups;
  const inGroup = query.group && query.value;
  const crumbs = (
    <nav aria-label="Breadcrumb" className="breadcrumb"><Link to="/inventory">Data Ecosystem</Link> / <span>{name}</span></nav>
  );
  const back = (
    <Button as={Link} to="/inventory" variant="outline" size="icon" aria-label="Back to the Data Ecosystem" className="inv-back">
      <ArrowLeft aria-hidden="true" /></Button>
  );

  if (notFound) {
    return (
      <>
        <PageHeader crumbs={crumbs} title={<span ref={title} tabIndex={-1}>{name}</span>} />
        <div className="fd-empty">
          <p className="fd-empty-title">This source isn't in the Data Ecosystem</p>
          <p className="fd-empty-text">It may have been renamed or removed. Its findings stay in Findings.</p>
          <Button as={Link} to="/inventory" variant="outline">Back to the Data Ecosystem</Button>
        </div>
      </>
    );
  }

  const noun = system ? objectNoun(system.kind, system.family) : "object";
  const nouns = capital(plural(noun));
  const reach = system?.coverage ? discovered(system.coverage) : null;
  const health = system ? sourceHealth(system) : null;
  const statuses = view?.statuses;
  const found = view?.found_counts;  // web W132
  const extensions = view?.extensions ?? [];
  const categories = CATEGORY_ORDER.filter((c) => system?.types.some((t) => t.category === c && t.count > 0 && !t.from_column_names));
  const hasElements = Boolean(view?.objects.some((o) => o.elements));
  const rowsHave = view?.objects.find((o) => o.records != null || o.messages != null);
  const recordsHead = rowsHave ? recordsNoun(rowsHave.object_type) : null;
  const totalSize = system?.size_bytes != null ? ` ${sizeText(system.size_bytes)} in total.` : "";

  return (
    <>
      <PageHeader crumbs={crumbs}
        title={<span className="inv-title">{back}<span ref={title} tabIndex={-1}>{name}</span></span>}
        badge={<>
          {system && <ConnectorChip kind={system.kind} />}
          {health && <HealthBadge health={health.health} />}
          {system?.shape && <Badge variant="outline" className="inv-shape">{SHAPE_LABEL[system.shape] ?? system.shape}</Badge>}
          {system?.run_state && <StatusBadge spec={INVENTORY[system.run_state]} />}
        </>}
        meta={health ? health.reasons.join(" · ") : undefined}
        actions={
          <div className="header-actions">
            <Button variant="ghost" onClick={() => void onRefresh()} disabled={refreshing} aria-busy={refreshing}>
              <RefreshCw aria-hidden="true" />{refreshing ? "Refreshing…" : "Refresh"}
            </Button>
            {canEdit && runnable(source) && (
              <Button as={Link} to={`/scans/new?source=${encodeURIComponent(name)}`} variant="outline">
                <Play aria-hidden="true" />Run Discovery</Button>
            )}
            <ExportMenu query={query} count={view?.total ?? 0} noun="object" level="objects" system={name}
                        label="Download Report" mailNote={canEdit && system?.kind === "m365mail"} />
          </div>}>
        {system && (
          <dl className="inv-facts">
            <div><dt>Category</dt><dd>{FAMILY_LABEL[system.family] ?? system.family}</dd></div>
            <div><dt>Owner</dt><dd><OwnerCell system={name} owner={system.owner} canEdit={canEdit} onSaved={setOwner} /></dd></div>
            <div><dt>Schedule</dt><dd>{schedule}{canEdit && source && <> · <Link to="/sources">Set Schedule</Link></>}</dd></div>
            <div><dt>Last discovery</dt><dd>{system.newest_ms ? formatShortDateTime(system.newest_ms) : "Not yet"}</dd></div>
            <div><dt>Application</dt><dd>{system.application ? <>
              {system.application.name}
              {(system.application.organization || system.application.department) && (
                <span className="cell-sub"> ({[system.application.organization, system.application.department].filter(Boolean).join(" · ")})</span>
              )}</> : "None"}</dd></div>
            <div><dt>Hosting</dt><dd>{system.hosting ? HOSTING_LABEL[system.hosting] : "Not set"}
              {system.hosting_derived && <span className="cell-sub"> (from its connector)</span>}</dd></div>
            <div><dt>Data residency</dt><dd>{system.residency ?? "Not set"}
              {canEdit && <> · <button ref={contextButton} type="button" className="inv-link"
                                       onClick={() => setContextOpen(true)}>Edit Context</button></>}</dd></div>
            <div><dt>Candidate regulations</dt><dd>{system.regulations.length ? system.regulations.join(", ") : "None"}
              <span className="cell-sub"> (without legal review)</span></dd></div>
            {system.state === "no_longer_scanned" && system.deleted_ms != null && (
              <div><dt>State</dt><dd>No longer scanned since {formatShortDateTime(system.deleted_ms)}</dd></div>
            )}
          </dl>
        )}
      </PageHeader>

      {system && system.state !== "not_scanned_yet" && (
        <SourceKpis system={system} noun={noun} found={query.found} onFound={(found) => update({ found })} />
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
          <p className="fd-empty-text">This source's {plural(noun)} appear after its first scan.</p>
          {canEdit && runnable(source) && (
            <Button as={Link} to={`/scans/new?source=${encodeURIComponent(name)}`}><Play aria-hidden="true" />Run Discovery</Button>
          )}
        </div>
      )}

      {view && system && system.state !== "not_scanned_yet" && (
        <div className="card inv-eco">
          <div className="inv-eco-head">
            <h2 id="objects-title" ref={tableTitle} tabIndex={-1} className="section-title">
              {inGroup ? groupLabel(query.group!, query.value!) : `${nouns} · ${format(system.objects)}`}
            </h2>
            <p className="muted section-lede">{lede(system.kind, noun)}{noun === "file" ? totalSize : ""}</p>
            {inGroup && <Button variant="link" onClick={() => update({ value: undefined })}>All groups</Button>}
          </div>
          <div className="inv-toolbar">
            <form role="search" onSubmit={(e) => { e.preventDefault(); update({ q: q.trim() || undefined }); }}>
              <SearchField aria-label={`Search ${plural(noun)}`} value={q} placeholder={`Search ${plural(noun)}`}
                           onChange={(e: { target: HTMLInputElement }) => setQ(e.target.value)} />
            </form>
            {found && (
              <div className="inv-chipbar" role="group" aria-label="Findings">
                <button type="button" aria-pressed={!query.found} onClick={() => update({ found: undefined })}>
                  All {plural(noun)} <span className="num">· {format(found.yes + found.no)}</span></button>
                <button type="button" aria-pressed={query.found === "yes"} onClick={() => update({ found: "yes" })}>
                  Confidential found <span className="num">· {format(found.yes)}</span></button>
                <button type="button" aria-pressed={query.found === "no"} onClick={() => update({ found: "no" })}>
                  None found <span className="num">· {format(found.no)}</span></button>
              </div>
            )}
            <div className="inv-selects" role="group" aria-label="Narrow the list">
              {statuses && (
                <Select size="lg" value={query.status ?? ""} aria-label="Discovery status"
                        options={[{ value: "", label: "Any status" },
                                  ...STATUSES.map((st) => ({ value: st, label: `${STATUS_LABEL[st]} · ${format(statuses[st])}` }))]}
                        onValueChange={(v: string) => update({ status: (v || undefined) as InventoryStatus | undefined })} />
              )}
              {extensions.length > 0 && (
                <Select size="lg" value={query.ext ?? ""} aria-label="File type"
                        options={[{ value: "", label: "All file types" },
                                  ...extensions.map((x) => ({ value: x.extension,
                                    label: `${fileKind(`f${x.extension}`)?.words ?? x.extension.slice(1).toUpperCase()} (${x.extension}) · ${format(x.count)}` }))]}
                        onValueChange={(v: string) => update({ ext: v || undefined })} />
              )}
              {categories.length > 0 && (
                <Select size="lg" value={query.category ?? ""} aria-label="Category found"
                        options={[{ value: "", label: "Any category found" },
                                  ...categories.map((c) => ({ value: c, label: CATEGORY_LABELS[c] }))]}
                        onValueChange={(v: string) => update({ category: (v || undefined) as OverviewCategory | undefined })} />
              )}
            </div>
            <div className="inv-toolbar-right">
              <Button variant="outline" aria-expanded={filtersOpen} aria-controls="inv-filters"
                      onClick={() => setFiltersOpen(!filtersOpen)}>
                <SlidersHorizontal aria-hidden="true" />Filters</Button>
            </div>
          </div>
          {filtersOpen && (
            <div id="inv-filters" className="fd-filters inv-filters" role="group" aria-label="Filters">
              <TypeFilter present={system.types.map((t) => ({ entity: t.entity, name: t.name }))}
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
              <p className="fd-empty-title">{query.type?.length || query.q || query.status || query.found || query.ext || query.category
                ? `No ${plural(noun)} match these filters`
                : `The latest scan listed no ${plural(noun)} in this source.`}</p>
              <CoverageCell coverage={system.coverage} />
            </div>
          ) : (
            <section aria-labelledby="objects-title" className="inv-objects">
              <div className="inv-table table-scroll">
                <Table aria-label={`${nouns} in ${name}`}>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="cell-first">{capital(noun)}</TableHead>
                      {recordsHead && <TableHead className="num">{recordsHead}</TableHead>}
                      <TableHead className="num">Size</TableHead>
                      {hasElements && <TableHead title="Columns read of those listed">Data Elements</TableHead>}
                      <TableHead title="Findings in the latest read nobody has marked not sensitive">Confidential</TableHead>
                      <TableHead>Discovery Status</TableHead>
                      <TableHead>Last Scan</TableHead>
                      <TableHead className="cell-last">Actions</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {view.objects.map((row) => {
                      const records = row.records ?? row.messages;
                      return (
                        <TableRow key={row.key}>
                          <TableCell className="cell-first"><ObjectName row={row} onOpen={() => setOpened(row)} /></TableCell>
                          {recordsHead && <TableCell data-label={recordsHead} className="num">{records == null ? "—" : format(records)}</TableCell>}
                          <TableCell data-label="Size" className="num">{sizeText(row.size_bytes)}</TableCell>
                          {hasElements && (
                            <TableCell data-label="Data Elements">{row.elements
                              ? <span className="cell-stack"><span><span className="cell-strong num">{format(row.elements.read)}</span> of {format(row.elements.listed)}</span>
                                  <span className="cell-sub">columns read</span></span>
                              : <span className="cell-sub">—</span>}</TableCell>
                          )}
                          <TableCell data-label="Confidential">
                            <span className="inv-conf">
                              <Confidential count={row.needs_action} worst={row.coverage.worst} />
                              <CategoryCounts types={row.types} />
                            </span>
                          </TableCell>
                          <TableCell data-label="Discovery Status"><DiscoveryStatus coverage={row.coverage}
                                                      noun={noun === "collection" ? "document" : "row"} detail /></TableCell>
                          <TableCell data-label="Last Scan"><LastScanned ms={row.newest_ms} /></TableCell>
                          <TableCell className="cell-last">
                            <ObjectActions system={name} object={row} failed={row.coverage.worst === "failed"}
                                           canRescan={canEdit && runnable(source)} openLabel={`Data types in ${row.name}`}
                                           onOpen={() => setOpened(row)} />
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </div>
              <Pager offset={view.offset} shown={view.objects.length} total={view.total} limit={limit} noun={plural(noun)}
                     onOffset={goTo} onLimit={(n) => update({ limit: n === DEFAULT_LIMIT ? undefined : n })} />
            </section>
          ))}
        </div>
      )}
      {opened && <ElementsDialog object={opened} system={name} sourceId={system?.source_id ?? null}
                                 onClose={() => setOpened(null)} />}
      {contextOpen && system && (
        <ContextDialog system={system} onSaved={() => void contextSaved()}
                       onClose={() => { setContextOpen(false); requestAnimationFrame(() => contextButton.current?.focus()); }} />
      )}
      <p className="cell-sub inv-footnote">Candidate regulations are candidates without legal review. Zero findings never means an object holds no personal data.</p>
    </>
  );
}
