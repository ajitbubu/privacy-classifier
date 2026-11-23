/**
 * web W13 (PRD R5, R9, X10): the Redacted Log, one row per redacted value: its data type,
 * what the copy holds in its place, its shape, file and place, the style, when and who
 * approved. Never a value: the shape (web K1, K8), and the output only when the style
 * says nothing more (black out, asterisks, label). A reviewer's; the API records each view
 * and download on the scan's timeline.
 *
 * The filters are in the address (?entity=, ?file=, ?style=), so a count on the Summary tab
 * opens the log filtered to exactly those values (R9).
 */
import { ChevronLeft, ChevronRight, Download } from "lucide-react";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { RedactedLog as Log, RedactedLogQuery, RedactedLogRow, Results, Style } from "../api/types";
import { errorCopy } from "../copy/errors";
import { Button, Select, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { formatShortDateTime } from "../format";
import { STYLE_NAMES } from "../styleSamples";

export const LOG_PAGE = 50;

function Output({ row }: { row: RedactedLogRow }) {
  if (row.drawn === "boxes") return <span className="muted">Black box</span>;
  if (row.drawn === "removed") return <span className="muted">Left out of the copy</span>;
  if (row.masked_output === null) return <span className="muted">Not shown for this style</span>;
  return <span className="mono">{row.masked_output}</span>;
}

export function RedactedLog({ scanId, results, typeName }: {
  scanId: string; results: Results; typeName: (entity: string) => string;
}) {
  const [params, setParams] = useSearchParams();
  const entity = params.get("entity") ?? undefined;
  const file = params.get("file") ?? undefined;
  const style = (params.get("style") ?? undefined) as Style | undefined;
  const [offset, setOffset] = useState(0);
  const [log, setLog] = useState<Log | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const query: RedactedLogQuery = { entity, file_id: file, style, offset };
  const key = JSON.stringify(query);

  useEffect(() => { setOffset(0); }, [entity, file, style]);  // a new filter starts at page 1
  useEffect(() => {
    let live = true;
    setProblem(null);
    api.redactedLog(scanId, query).then((page) => { if (live) setLog(page); }).catch((caught) => {
      if (!live) return;
      const code = caught instanceof ApiError ? caught.code : "unexpected_error";
      setProblem(code === "role_required" ? "Only a reviewer or an administrator can see the Redacted Log."
                                          : `${errorCopy(code).title} ${errorCopy(code).fix}`);
    });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `key` is the query
  }, [scanId, key, results.run?.id, results.run?.state]);

  const filter = (name: string, value: string | undefined) => setParams((now) => {
    const next = new URLSearchParams(now);
    if (value === undefined) next.delete(name); else next.set(name, value);
    return next;
  }, { replace: true });
  const styles = [...new Set((results.redaction_log ?? []).map((e) => e.style).filter((s): s is Style => s !== null))];
  const rows = log?.rows ?? [];
  const total = log?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / LOG_PAGE));
  const page = Math.floor(offset / LOG_PAGE) + 1;
  const filtered = Boolean(entity || file || style);
  const fileName = (id: string) => results.files.find((f) => f.file_id === id)?.name ?? id;
  const note = [entity && typeName(entity), file && fileName(file), style && STYLE_NAMES[style]].filter(Boolean).join(" · ");

  if (problem) return <p role="alert" className="card section-pad inline-error" style={{ margin: 0 }}>{problem}</p>;
  return (
    <section aria-labelledby="log-title" className="card" aria-busy={!log}
             style={{ padding: "20px 0 8px", display: "flex", flexDirection: "column", gap: 12 }}>
      <div className="section-head" style={{ padding: "0 20px" }}>
        <h2 id="log-title" className="section-title">Redacted Log</h2>
        <p className="muted section-lede">Every redacted value from the latest approval: its shape and what your copy
          holds instead, never the value. {filtered ? `Filtered by ${note}.` : ""}</p>
      </div>
      <div className="fd-filters" style={{ padding: "0 20px" }}>
        <Select size="lg" value={entity ?? "all"} aria-label="Data type"
                options={[{ value: "all", label: "All data types" },
                          ...results.by_type.filter((t) => t.redacted > 0).map((t) => ({ value: t.entity, label: typeName(t.entity) }))]}
                onValueChange={(v: string) => filter("entity", v === "all" ? undefined : v)} />
        <Select size="lg" value={file ?? "all"} aria-label="File"
                options={[{ value: "all", label: "All files" },
                          ...results.files.filter((f) => f.redacted > 0).map((f) => ({ value: f.file_id, label: f.name }))]}
                onValueChange={(v: string) => filter("file", v === "all" ? undefined : v)} />
        <Select size="lg" value={style ?? "all"} aria-label="Style"
                options={[{ value: "all", label: "All styles" }, ...styles.map((s) => ({ value: s, label: STYLE_NAMES[s] }))]}
                onValueChange={(v: string) => filter("style", v === "all" ? undefined : v)} />
        {filtered && <Button variant="ghost" onClick={() => setParams((now) => {
          const next = new URLSearchParams(now);
          for (const name of ["entity", "file", "style"]) next.delete(name);
          return next;
        }, { replace: true })}>Clear Filters</Button>}
        {total > 0 && (
          <Button variant="outline" as="a" href={api.redactedLogCsvUrl(scanId, query)} download>
            <Download aria-hidden="true" />Export CSV
          </Button>
        )}
      </div>
      {log && rows.length === 0 ? (
        <p className="muted" style={{ margin: 0, padding: "0 20px 12px" }}>
          {filtered ? "No redacted values match these filters."
            : log.files_state && log.files_state !== "present"
              ? "The scan's files were deleted, and the per-value log with them. The counts stay on the Summary tab."
              : "Nothing is redacted yet: a redaction job's results appear here once it finishes."}</p>
      ) : (
        <>
          <div className="table-scroll">
            <Table aria-labelledby="log-title">
              <TableHeader><TableRow>
                <TableHead style={{ paddingLeft: 20 }}>Data Type</TableHead><TableHead>In Your Copy</TableHead>
                <TableHead>Shape</TableHead><TableHead>File and Location</TableHead><TableHead>Style</TableHead>
                <TableHead style={{ paddingRight: 20 }}>Redacted</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {rows.map((r) => (
                  <TableRow key={r.id}>
                    <TableCell style={{ paddingLeft: 20, fontWeight: 500 }}>{typeName(r.entity)}</TableCell>
                    <TableCell><Output row={r} /></TableCell>
                    <TableCell><span className="mono">{r.shape ?? "—"}</span></TableCell>
                    <TableCell><span className="cell-stack"><span>{r.file}</span>
                      <span className="cell-sub mono">{r.locus}</span></span></TableCell>
                    <TableCell>{r.style ? STYLE_NAMES[r.style] : "—"}</TableCell>
                    <TableCell style={{ paddingRight: 20 }}><span className="cell-stack">
                      <span>{r.redacted_ms ? formatShortDateTime(r.redacted_ms) : "—"}</span>
                      <span className="cell-sub">Approved by {r.approved_by}</span></span></TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          {log && (
            <div className="fd-pages" style={{ padding: "0 20px" }}>
              <p className="num cell-sub">Showing <strong>{total ? offset + 1 : 0}–{offset + rows.length}</strong> of{" "}
                <strong>{total}</strong> redacted {total === 1 ? "value" : "values"}</p>
              {pages > 1 && (
                <nav className="fd-page-btns" aria-label="Pagination">
                  <Button variant="ghost" size="icon" aria-label="Previous page" disabled={offset === 0}
                          onClick={() => setOffset(Math.max(0, offset - LOG_PAGE))}><ChevronLeft aria-hidden="true" /></Button>
                  <span className="num cell-sub">Page {page} of {pages}</span>
                  <Button variant="ghost" size="icon" aria-label="Next page" disabled={offset + LOG_PAGE >= total}
                          onClick={() => setOffset(offset + LOG_PAGE)}><ChevronRight aria-hidden="true" /></Button>
                </nav>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}
