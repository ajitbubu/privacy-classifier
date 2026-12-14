/**
 * web W13 (PRD R5, R9, X10): the Redacted Log, one row per redacted value: its data type,
 * what the copy holds in its place, its shape, file and place, the style, when and who
 * approved. Never a value: the shape (web K1, K8), and the output only when the style
 * says nothing more (black out, asterisks, label). A reviewer's; the API records each view
 * and download on the scan's timeline.
 *
 * The filters are in the address (?entity=, ?file=, ?style=, ?q=), so a count on the Summary tab
 * opens the log filtered to exactly those values (R9).
 *
 * web W101 (the canvas's 06b): "What Was Redacted", Export at the top, a search by file or
 * place, each type with its category's dot, the copy's text with "was <shape>" under it, the
 * place in words, the style as a badge, the approver with initials, numbered pages.
 */
import { ChevronLeft, ChevronRight, Download, Search } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { RedactedLog as Log, RedactedLogQuery, RedactedLogRow, Results, Style } from "../api/types";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Input, Select, Table, TableBody, TableCell, TableHead, TableHeader, TableRow, UserPill } from "../ds";
import { formatShortDateTime } from "../format";
import { STYLE_NAMES } from "../styleSamples";

export const LOG_PAGE = 50;

function Output({ row }: { row: RedactedLogRow }) {
  if (row.drawn === "boxes") return <span className="muted">Black box</span>;
  if (row.drawn === "removed") return <span className="muted">Left out of the copy</span>;
  if (row.masked_output === null) return <span className="muted">Not shown for this style</span>;
  return <span className="mono log-out">{row.masked_output}</span>;
}

/** web W101: page numbers to show, "…" where some are skipped: 1 2 3 4 … 2150. */
export function pageList(page: number, pages: number): (number | "…")[] {
  if (pages <= 7) return Array.from({ length: pages }, (_, i) => i + 1);
  const shown = new Set([1, pages, page - 1, page, page + 1]);
  if (page <= 3) [2, 3, 4].forEach((n) => shown.add(n));
  if (page >= pages - 2) [pages - 3, pages - 2, pages - 1].forEach((n) => shown.add(n));
  const list = [...shown].filter((n) => n >= 1 && n <= pages).sort((a, b) => a - b);
  return list.flatMap((n, i) => (i > 0 && n - list[i - 1] > 1 ? ["…" as const, n] : [n]));
}

export function RedactedLog({ scanId, results, typeName, categoryOf }: {
  scanId: string; results: Results; typeName: (entity: string) => string;
  /** web W101: an entity's category, for its dot. */
  categoryOf?: (entity: string) => string;
}) {
  const [params, setParams] = useSearchParams();
  const entity = params.get("entity") ?? undefined;
  const file = params.get("file") ?? undefined;
  const style = (params.get("style") ?? undefined) as Style | undefined;
  const q = params.get("q") ?? undefined;
  // web W101: the search box, sent once typing pauses
  const [typed, setTyped] = useState(q ?? "");
  const wait = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [offset, setOffset] = useState(0);
  const [log, setLog] = useState<Log | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const query: RedactedLogQuery = { entity, file_id: file, style, q, offset };
  const key = JSON.stringify(query);

  useEffect(() => { setOffset(0); }, [entity, file, style, q]);  // a new filter starts at page 1
  useEffect(() => () => { if (wait.current) clearTimeout(wait.current); }, []);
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
  const filtered = Boolean(entity || file || style || q);
  const fileName = (id: string) => results.files.find((f) => f.file_id === id)?.name ?? id;
  const note = [entity && typeName(entity), file && fileName(file), style && STYLE_NAMES[style], q && `“${q}”`]
    .filter(Boolean).join(" · ");
  const search = (value: string) => {
    setTyped(value);
    if (wait.current) clearTimeout(wait.current);
    wait.current = setTimeout(() => filter("q", value.trim() ? value.trim() : undefined), 300);
  };

  if (problem) return <p role="alert" className="card section-pad inline-error" style={{ margin: 0 }}>{problem}</p>;
  return (
    <section aria-labelledby="log-title" className="card" aria-busy={!log}
             style={{ padding: "20px 0 8px", display: "flex", flexDirection: "column", gap: 12 }}>
      <div className="section-bar" style={{ padding: "0 20px" }}>
        <div className="section-head">
          <h2 id="log-title" className="section-title">What Was Redacted</h2>
          <p className="muted section-lede">Every masked item, where it was, and who approved it. Its shape, never the
            value. {filtered ? `Filtered by ${note}.` : ""}</p>
        </div>
        {total > 0 && (
          <Button variant="outline" as="a" href={api.redactedLogCsvUrl(scanId, query)} download>
            <Download aria-hidden="true" />Export
          </Button>
        )}
      </div>
      <div className="fd-filters" style={{ padding: "0 20px" }}>
        <span className="log-search">
          <Search aria-hidden="true" />
          <Input type="search" aria-label="Search by file or location" placeholder="Search by file or location"
                 value={typed} onChange={(e: { target: { value: string } }) => search(e.target.value)} />
        </span>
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
        {filtered && <Button variant="ghost" onClick={() => {
          setTyped("");
          setParams((now) => {
            const next = new URLSearchParams(now);
            for (const name of ["entity", "file", "style", "q"]) next.delete(name);
            return next;
          }, { replace: true });
        }}>Clear Filters</Button>}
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
                <TableHead style={{ paddingLeft: 20 }}>Data Type</TableHead><TableHead>Masked Preview</TableHead>
                <TableHead>File and Location</TableHead><TableHead>Style Used</TableHead>
                <TableHead>Time</TableHead><TableHead style={{ paddingRight: 20 }}>Approved By</TableHead>
              </TableRow></TableHeader>
              <TableBody>
                {rows.map((r) => (
                  <TableRow key={r.id}>
                    <TableCell style={{ paddingLeft: 20, fontWeight: 500 }}>
                      <span className="log-type">
                        <span aria-hidden="true" className={`log-dot cat-${categoryOf?.(r.entity) ?? "pi"}`} />
                        {typeName(r.entity)}
                      </span>
                    </TableCell>
                    <TableCell><span className="cell-stack"><Output row={r} />
                      {r.shape && <span className="cell-sub mono">was {r.shape}</span>}</span></TableCell>
                    <TableCell><span className="cell-stack"><span>{r.file}</span>
                      <span className="cell-sub" title={r.locus}>{r.place ?? r.locus}</span></span></TableCell>
                    <TableCell>{r.style ? <Badge variant="secondary">{STYLE_NAMES[r.style]}</Badge> : "—"}</TableCell>
                    <TableCell>{r.redacted_ms ? formatShortDateTime(r.redacted_ms) : "—"}</TableCell>
                    <TableCell style={{ paddingRight: 20 }}><UserPill name={r.approved_by} /></TableCell>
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
                  {/* web W101: numbered pages */}
                  {pageList(page, pages).map((n, i) => n === "…"
                    ? <span key={`gap${i}`} className="cell-sub" aria-hidden="true">…</span>
                    : <Button key={n} variant={n === page ? "default" : "ghost"} size="icon" aria-label={`Page ${n}`}
                              aria-current={n === page ? "page" : undefined}
                              onClick={() => setOffset((n - 1) * LOG_PAGE)}>{n}</Button>)}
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
