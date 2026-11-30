/**
 * One system in the Data Inventory (web W63): its owner, candidate regulations and run state in
 * the header, and its objects worst risk first in pages of 200: tables, collections, files,
 * record files, or a mailbox per row for mail. Masked names and counts only; never a value.
 * The first open of a large system waits on its request ("Preparing N objects…"), never polls.
 */
import { ChevronLeft, ChevronRight, RefreshCw } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useParams } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { InventoryObject, InventoryOwner, InventorySystemPage } from "../api/types";
import { useAnnounce } from "../components/Announcer";
import { PageHeader } from "../components/PageHeader";
import { errorCopy } from "../copy/errors";
import { Button, SearchField, Select, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { formatShortDateTime } from "../format";
import { usePoll } from "../hooks/usePoll";
import { useCan } from "../session/SessionGate";
import { INVENTORY, StatusBadge } from "../status/badges";
import { groupLabel, NeedsAction } from "./Inventory";
import {
  counted, CoverageCell, ExportMenu, GROUP_LABEL, kindOf, LastScanned, OwnerCell, RiskCell, SHAPE_LABEL,
  showing, TYPE_LABEL, TypeChips, TypeFilter, useInventoryQuery,
} from "./inventoryParts";

const format = (n: number) => n.toLocaleString("en-US");
const OBJECT_GROUPS = ["shape", "object_type", "regulation"];

function ObjectName({ row }: { row: InventoryObject }) {
  return (
    <span className="cell-stack">
      <span className="mono inv-object" title={row.name}>{row.name}</span>
      <span className="cell-sub">
        {TYPE_LABEL[row.object_type] ?? row.object_type} · {SHAPE_LABEL[row.shape] ?? row.shape}
        {row.messages != null && ` · ${format(row.messages)} messages`}
      </span>
      <span className="cell-sub inv-fold"><CoverageCell coverage={row.coverage} /> <LastScanned ms={row.newest_ms} /></span>
    </span>
  );
}

export function InventorySystem() {
  const { name = "" } = useParams();
  const location = useLocation();
  const expected = (location.state as { objects?: number } | null)?.objects ?? 0;
  const [query, update, key] = useInventoryQuery();
  const canEdit = useCan()("admin");
  const announce = useAnnounce();
  const { data, error, refresh } = usePoll(() => api.inventorySystem(name, query), null, [name, key]);
  const [view, setView] = useState<InventorySystemPage | null>(null);
  const [refreshing, setRefreshing] = useState(false);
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
    if (view) announce(`${showing(offset, Math.min(view.page, view.total - offset), view.total)} objects`);
    requestAnimationFrame(() => tableTitle.current?.focus());
  }
  function setOwner(owner: InventoryOwner) {
    setView((v) => v && { ...v, system: { ...v.system, owner } });
  }

  const notFound = error instanceof ApiError && error.status === 404;
  const system = view?.system;
  const kind = system ? kindOf(system.kind) : null;
  const groups = view?.groups;
  const inGroup = query.group && query.value;
  const crumbs = (
    <nav aria-label="Breadcrumb" className="breadcrumb"><Link to="/inventory">Data Inventory</Link> / <span>{name}</span></nav>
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

  const meta = system && [
    kind?.name, counted(system.objects, "object"),
    system.newest_ms ? `Newest read ${formatShortDateTime(system.newest_ms)}` : null,
    system.oldest_ms ? `oldest ${formatShortDateTime(system.oldest_ms)}` : null,
  ].filter(Boolean).join(" · ");

  return (
    <>
      <PageHeader crumbs={crumbs} title={<span ref={title} tabIndex={-1}>{name}</span>}
        badge={system?.run_state ? <StatusBadge spec={INVENTORY[system.run_state]} /> : undefined}
        meta={meta || undefined}
        actions={
          <div className="header-actions">
            <Button variant="ghost" onClick={() => void onRefresh()} disabled={refreshing} aria-busy={refreshing}>
              <RefreshCw aria-hidden="true" />{refreshing ? "Refreshing…" : "Refresh"}
            </Button>
            <ExportMenu query={query} count={view?.total ?? 0} noun="object" level="objects" system={name}
                        mailNote={canEdit && system?.kind === "m365mail"} />
          </div>}>
        {system && (
          <div className="inv-system-facts">
            <span>Source: <Link to="/sources">{name}</Link></span>
            <span>Owner: <OwnerCell system={name} owner={system.owner} canEdit={canEdit} onSaved={setOwner} /></span>
            {system.owner && <span className="cell-sub">Set by {system.owner.set_by}, {formatShortDateTime(system.owner.set_ms)}</span>}
            <span>Candidate regulations: {system.regulations.length ? system.regulations.join(", ") : "none"}
              <span className="cell-sub"> (candidates without legal review)</span></span>
            <CoverageCell coverage={system.coverage} />
            {system.state === "no_longer_scanned" && system.deleted_ms != null && (
              <StatusBadge spec={{ ...INVENTORY.no_longer_scanned, label: `No longer scanned since ${formatShortDateTime(system.deleted_ms)}` }} />
            )}
          </div>
        )}
      </PageHeader>

      <details className="inv-filters-wrap" open>
        <summary className="inv-filters-toggle">Filters</summary>
        <div className="fd-filters inv-filters">
          <TypeFilter present={(system?.types ?? []).map((t) => ({ entity: t.entity, name: t.name }))}
                      chosen={query.type ?? []} onChange={(type) => update({ type })} />
          <Select size="lg" value={query.group ?? ""} aria-label="Group by"
                  options={[{ value: "", label: "No grouping" },
                            ...OBJECT_GROUPS.map((value) => ({ value, label: `Group by ${GROUP_LABEL[value].toLowerCase()}` }))]}
                  onValueChange={(v: string) => update({ group: v || undefined, value: undefined })} />
          <form role="search" onSubmit={(e) => { e.preventDefault(); update({ q: q.trim() || undefined }); }}>
            <SearchField aria-label="Search objects" value={q} placeholder="Search objects"
                         onChange={(e: { target: HTMLInputElement }) => setQ(e.target.value)} />
          </form>
        </div>
      </details>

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
      {view && system?.state !== "not_scanned_yet" && groups && !inGroup && (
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
      {view && system?.state !== "not_scanned_yet" && (!groups || inGroup) && (
        view.total === 0 ? (
          <div className="fd-empty">
            <p className="fd-empty-title">{query.type?.length || query.q ? "No objects match these filters"
              : "The latest scan listed no objects in this system."}</p>
            <CoverageCell coverage={system?.coverage ?? null} />
          </div>
        ) : (
          <section aria-labelledby="objects-title" className="inv-table">
            <div className="section-bar">
              <h2 id="objects-title" ref={tableTitle} tabIndex={-1} className="section-title">
                {inGroup ? groupLabel(query.group!, query.value!) : "Objects"}
              </h2>
              {inGroup && <Button variant="link" onClick={() => update({ value: undefined })}>All groups</Button>}
            </div>
            <Table aria-label={`Objects in ${name}`}>
              <TableHeader>
                <TableRow>
                  <TableHead className="cell-first">Object</TableHead>
                  <TableHead>Data types</TableHead>
                  <TableHead>Risk</TableHead>
                  <TableHead className="num" title="Findings nobody has marked not sensitive">Needs action</TableHead>
                  <TableHead className="inv-col-wide">Coverage</TableHead>
                  <TableHead className="inv-col-wide cell-last">Last scanned</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {view.objects.map((row) => (
                  <TableRow key={row.key}>
                    <TableCell className="cell-first"><ObjectName row={row} /></TableCell>
                    <TableCell><TypeChips types={row.types} /></TableCell>
                    <TableCell><RiskCell risk={row.risk} /></TableCell>
                    <TableCell className="num"><NeedsAction count={row.needs_action} sourceId={system?.source_id ?? null} /></TableCell>
                    <TableCell className="inv-col-wide"><CoverageCell coverage={row.coverage} /></TableCell>
                    <TableCell className="inv-col-wide cell-last"><LastScanned ms={row.newest_ms} /></TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <div className="fd-pages">
              <p className="num cell-sub">{showing(view.offset, view.objects.length, view.total)} objects</p>
              <nav className="fd-page-btns" aria-label="Pagination">
                <Button variant="ghost" size="icon" aria-label="Previous page" disabled={view.offset === 0}
                        onClick={() => goTo(Math.max(0, view.offset - view.page))}><ChevronLeft aria-hidden="true" /></Button>
                <Button variant="ghost" size="icon" aria-label="Next page" disabled={view.offset + view.page >= view.total}
                        onClick={() => goTo(view.offset + view.page)}><ChevronRight aria-hidden="true" /></Button>
              </nav>
            </div>
          </section>
        )
      )}
      <p className="cell-sub inv-footnote">Candidate regulations are candidates without legal review. Zero findings never means an object holds no personal data.</p>
    </>
  );
}
