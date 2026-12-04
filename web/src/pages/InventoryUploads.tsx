/**
 * The uploaded files as one place in the Data Inventory (web W114), laid out as the Data
 * Ecosystem design's Data Source page: back, "Uploaded files" with the shape most of them have,
 * Upload Files (a new scan), four figures (files, their size, findings, how many were scanned),
 * then the files, searchable and in pages, each opening its scan's results. Their findings are
 * items in files and are never added to a source's values (web K15); an upload has no schedule.
 * Masked names and counts only; never a value.
 */
import { ArrowLeft, Boxes, Database, Plus, ScanSearch, ShieldAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type { InventoryUploadsPage } from "../api/types";
import { PageHeader } from "../components/PageHeader";
import { errorCopy } from "../copy/errors";
import { Badge, Button, SearchField, StatCard, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { usePoll } from "../hooks/usePoll";
import { COVERAGE, StatusBadge } from "../status/badges";
import { counted, DEFAULT_LIMIT, LastScanned, Pager, SHAPE_LABEL, sizeText, useInventoryQuery } from "./inventoryParts";

const format = (n: number) => n.toLocaleString("en-US");

export function InventoryUploads() {
  const [query, update] = useInventoryQuery();
  const limit = query.limit ?? DEFAULT_LIMIT;
  const offset = query.offset ?? 0;
  const { data, error } = usePoll(() => api.inventoryUploads({ q: query.q, offset, limit }), null,
                                  [query.q, offset, limit]);
  const [view, setView] = useState<InventoryUploadsPage | null>(null);
  const [q, setQ] = useState(query.q ?? "");
  useEffect(() => { if (data) setView(data); }, [data]);
  useEffect(() => { setQ(query.q ?? ""); }, [query.q]);

  const summary = view?.summary;
  const crumbs = (
    <nav aria-label="Breadcrumb" className="breadcrumb"><Link to="/inventory">Data Inventory</Link> / <span>Uploaded files</span></nav>
  );
  const back = (
    <Button as={Link} to="/inventory" variant="outline" size="icon" aria-label="Back to the Data Inventory" className="inv-back">
      <ArrowLeft aria-hidden="true" /></Button>
  );

  return (
    <>
      <PageHeader crumbs={crumbs} title={<span className="inv-title">{back}<span>Uploaded files</span></span>}
        badge={summary?.shape ? <Badge variant="outline" className="inv-shape">{SHAPE_LABEL[summary.shape] ?? summary.shape}</Badge> : undefined}
        meta={summary ? `Files uploaded from this computer · ${counted(summary.files, "data object")} in ${counted(summary.scans, "scan")}` : undefined}
        actions={<div className="header-actions">
          <Button as={Link} to="/scans/new"><Plus aria-hidden="true" />Upload Files</Button>
        </div>} />

      {summary && (
        <section aria-label="Key numbers" className="kpis">
          <StatCard label="Data Objects" tone="sky" icon={<Boxes aria-hidden="true" />} value={format(summary.files)} />
          <StatCard label="Total Size" tone="blue" icon={<Database aria-hidden="true" />} value={sizeText(summary.size_bytes)} />
          <StatCard label="Findings" tone="violet" icon={<ShieldAlert aria-hidden="true" />} value={format(summary.findings)}
                    hint={<span className="kpi-hint">Items in uploaded files, counted apart from the sources</span>} />
          <StatCard label="Discovery Coverage" tone="green" icon={<ScanSearch aria-hidden="true" />}
                    value={`${format(summary.coverage.scanned)} of ${format(summary.files)}`}
                    hint={<span className="kpi-hint">files scanned in full</span>} />
        </section>
      )}

      {error && <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>}
      {!view && !error && <p className="page-lede" aria-busy="true" role="status">Loading the uploaded files…</p>}

      {view && (
        <div className="card inv-eco">
          <div className="inv-toolbar">
            <form role="search" onSubmit={(e) => { e.preventDefault(); update({ q: q.trim() || undefined }); }}>
              <SearchField aria-label="Search data objects" value={q} placeholder="Search Data Objects"
                           onChange={(e: { target: HTMLInputElement }) => setQ(e.target.value)} />
            </form>
          </div>
          {view.total === 0 ? (
            <div className="fd-empty">
              <p className="fd-empty-title">{query.q ? "No files match this search" : "No files uploaded yet"}</p>
            </div>
          ) : (
            <>
              <div className="inv-table table-scroll">
                <Table aria-label="Uploaded files">
                  <TableHeader><TableRow>
                    <TableHead className="cell-first">Data Object</TableHead>
                    <TableHead className="num">Size</TableHead>
                    <TableHead className="num">Findings</TableHead>
                    <TableHead>Discovery Status</TableHead>
                    <TableHead>Scheduler</TableHead>
                    <TableHead className="cell-last">Last scanned</TableHead>
                  </TableRow></TableHeader>
                  <TableBody>
                    {view.files.map((f) => (
                      <TableRow key={f.file_id}>
                        <TableCell className="cell-first">
                          <span className="cell-stack">
                            <Link className="mono inv-object" title={f.name} to={`/scans/${encodeURIComponent(f.scan_id)}/results`}>{f.name}</Link>
                            <span className="cell-sub">Individual file · {f.scan_name}</span>
                          </span>
                        </TableCell>
                        <TableCell className="num">{sizeText(f.size_bytes)}</TableCell>
                        <TableCell className="num">{f.findings == null ? "—" : format(f.findings)}</TableCell>
                        <TableCell><StatusBadge spec={COVERAGE[f.coverage]} /></TableCell>
                        <TableCell><span className="cell-sub">Not scheduled</span></TableCell>
                        <TableCell className="cell-last"><LastScanned ms={f.scanned_ms} /></TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
              <Pager offset={view.offset} shown={view.files.length} total={view.total} limit={limit} noun="files"
                     onOffset={(n) => update({ offset: n || undefined })}
                     onLimit={(n) => update({ limit: n === DEFAULT_LIMIT ? undefined : n })} />
            </>
          )}
        </div>
      )}
      <p className="cell-sub inv-footnote">Zero findings never means a file holds no personal data.</p>
    </>
  );
}
