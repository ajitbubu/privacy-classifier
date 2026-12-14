/**
 * The uploaded files as one place in the Data Inventory (web W114), laid out as the Data
 * Ecosystem design's Data Source page: back, "Uploaded files" with the shape most of them have,
 * Upload Files (a new scan), four figures (files, their size, findings, how many were scanned),
 * then the files, searchable and in pages, each opening its scan's results. Their findings are
 * items in files and are never added to a source's values (web K15); an upload has no schedule.
 * Masked names and counts only; never a value.
 *
 * web W132 (08b, Desktop): the key numbers as the design draws them (UploadKpis), All files /
 * Confidential found / None found, and each file's kind and its items by category.
 */
import { ArrowLeft, Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type { InventoryUploadFile, InventoryUploadsPage } from "../api/types";
import { PageHeader } from "../components/PageHeader";
import { UploadKpis } from "../components/SourceKpis";
import { errorCopy } from "../copy/errors";
import { Badge, Button, SearchField, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { usePoll } from "../hooks/usePoll";
import { COVERAGE, StatusBadge } from "../status/badges";
import { categoryShort, counted, DEFAULT_LIMIT, fileKind, LastScanned, Pager, SHAPE_LABEL, sizeText, useInventoryQuery } from "./inventoryParts";

const format = (n: number) => n.toLocaleString("en-US");

/** web W132: a file's items found, with their categories; "None found" only for a file scanned. */
function UploadFound({ file }: { file: InventoryUploadFile }) {
  if (file.findings == null) return <span className="cell-sub">Not scanned yet</span>;
  if (file.findings === 0) return <span className="cell-sub">None found</span>;
  const tally = new Map<string, number>();
  for (const t of file.types) tally.set(t.category, (tally.get(t.category) ?? 0) + t.count);
  const items = [...tally.entries()].sort((a, b) => b[1] - a[1]);
  return (
    <span className="inv-conf">
      <span className="cell-strong num">{format(file.findings)}</span>
      {items.length > 0 && (
        <span className="inv-chips" aria-label={`By category: ${items.map(([c, n]) => `${categoryShort(c)} ${format(n)}`).join(", ")}`}>
          {items.map(([c, n]) => (
            <span key={c} className={`cchip cchip--sm cchip--${c}`} aria-hidden="true">{categoryShort(c)} <span className="num">{format(n)}</span></span>
          ))}
        </span>
      )}
    </span>
  );
}

export function InventoryUploads() {
  const [query, update] = useInventoryQuery();
  const limit = query.limit ?? DEFAULT_LIMIT;
  const offset = query.offset ?? 0;
  const { data, error } = usePoll(() => api.inventoryUploads({ q: query.q, offset, limit, found: query.found }), null,
                                  [query.q, offset, limit, query.found]);
  const [view, setView] = useState<InventoryUploadsPage | null>(null);
  const [q, setQ] = useState(query.q ?? "");
  useEffect(() => { if (data) setView(data); }, [data]);
  useEffect(() => { setQ(query.q ?? ""); }, [query.q]);

  const summary = view?.summary;
  const crumbs = (
    <nav aria-label="Breadcrumb" className="breadcrumb"><Link to="/inventory">Data Ecosystem</Link> / <span>Uploaded files</span></nav>
  );
  const back = (
    <Button as={Link} to="/inventory" variant="outline" size="icon" aria-label="Back to the Data Ecosystem" className="inv-back">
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

      {summary && <UploadKpis summary={summary} found={query.found} onFound={(found) => update({ found })} />}

      {error && <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>}
      {!view && !error && <p className="page-lede" aria-busy="true" role="status">Loading the uploaded files…</p>}

      {view && (
        <div className="card inv-eco">
          <div className="inv-eco-head">
            <h2 className="section-title">Data Objects</h2>
            <p className="muted section-lede">Every file uploaded from this computer and what its scan found in it.
              {summary ? ` ${sizeText(summary.size_bytes)} in total.` : ""}</p>
          </div>
          <div className="inv-toolbar">
            <form role="search" onSubmit={(e) => { e.preventDefault(); update({ q: q.trim() || undefined }); }}>
              <SearchField aria-label="Search data objects" value={q} placeholder="Search file names"
                           onChange={(e: { target: HTMLInputElement }) => setQ(e.target.value)} />
            </form>
            <div className="inv-chipbar" role="group" aria-label="Findings">
              <button type="button" aria-pressed={!query.found} onClick={() => update({ found: undefined })}>
                All files <span className="num">· {format(view.searched)}</span></button>
              <button type="button" aria-pressed={query.found === "yes"} onClick={() => update({ found: "yes" })}>
                Confidential found <span className="num">· {format(view.found_counts.yes)}</span></button>
              <button type="button" aria-pressed={query.found === "no"} onClick={() => update({ found: "no" })}>
                None found <span className="num">· {format(view.found_counts.no)}</span></button>
            </div>
          </div>
          {view.total === 0 ? (
            <div className="fd-empty">
              <p className="fd-empty-title">{query.q || query.found ? "No files match these filters" : "No files uploaded yet"}</p>
            </div>
          ) : (
            <>
              <div className="inv-table table-scroll">
                <Table aria-label="Uploaded files">
                  <TableHeader><TableRow>
                    <TableHead className="cell-first">Data Object</TableHead>
                    <TableHead className="num">Size</TableHead>
                    <TableHead>Confidential Found</TableHead>
                    <TableHead>Discovery Status</TableHead>
                    <TableHead className="cell-last">Scanned</TableHead>
                  </TableRow></TableHeader>
                  <TableBody>
                    {view.files.map((f) => {
                      const kind = fileKind(f.name);
                      return (
                        <TableRow key={f.file_id}>
                          <TableCell className="cell-first">
                            <span className="inv-objname">
                              {kind && <span className={`inv-filetag inv-filetag--${kind.tag.toLowerCase()}`} aria-hidden="true">{kind.tag}</span>}
                              <span className="cell-stack">
                                <Link className="mono inv-object" title={f.name} to={`/scans/${encodeURIComponent(f.scan_id)}/results`}>{f.name}</Link>
                                <span className="cell-sub">{kind ? kind.words : "Individual file"} · {f.scan_name}</span>
                              </span>
                            </span>
                          </TableCell>
                          <TableCell data-label="Size" className="num">{sizeText(f.size_bytes)}</TableCell>
                          <TableCell data-label="Confidential Found"><UploadFound file={f} /></TableCell>
                          <TableCell data-label="Discovery Status"><StatusBadge spec={COVERAGE[f.coverage]} /></TableCell>
                          <TableCell data-label="Scanned" className="cell-last"><LastScanned ms={f.scanned_ms} /></TableCell>
                        </TableRow>
                      );
                    })}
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
