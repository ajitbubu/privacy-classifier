/**
 * Findings (canvas "AI Data Discovery", 04 Findings; web W25): every sensitive item found,
 * filtered by category, status, pack, upload or source, with a detail panel.
 *
 * Uploads and connected sources are two scopes, never one list (web K15): an upload counts
 * items, each awaiting, not redacted or redacted; a source counts values, which a scan
 * reports and never changes in place, open until a reviewer marks one Not Sensitive.
 * Values are shown as shapes, every character masked (web K1).
 */
import { ChevronLeft, ChevronRight, Download, Plus } from "lucide-react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type {
  FindingDetail, FindingQuery, FindingRow, FindingScope, FindingsPage, FindingStatus, FindingTab, OverviewCategory,
} from "../api/types";
import { CATEGORY_SHORT } from "../categories";
import { useAnnounce } from "../components/Announcer";
import { ScoreTile } from "../components/ScoreTile";
import { PageHeader } from "../components/PageHeader";
import { errorCopy } from "../copy/errors";
import { reasonCopy } from "../copy/reasons";
import { confidence, foundBy } from "../detections";
import { CATEGORY_LABELS } from "../categories";
import { Badge, Button, Input, SearchField, Select, Table, TableBody, TableCell, TableHead,
         TableHeader, TableRow, TabsList, TabsTrigger } from "../ds";
import { formatDateTime, formatShortDateTime } from "../format";
import { usePoll } from "../hooks/usePoll";
import { RoleBanner, useCan } from "../session/SessionGate";

const PAGE = 50;
const format = (n: number) => n.toLocaleString("en-US");

export const STATUS_LABEL: Record<FindingStatus, string> = {
  awaiting: "Awaiting review", not_redacted: "Not redacted", redacted: "Redacted",
  open: "Not redacted", not_sensitive: "Marked not sensitive",
};
const TABS: Record<FindingScope, { id: FindingTab; label: string }[]> = {
  uploads: [
    { id: "needs_action", label: "Needs Action" }, { id: "not_redacted", label: "Not Redacted" },
    { id: "awaiting", label: "Awaiting Review" }, { id: "redacted", label: "Redacted" },
    { id: "all", label: "All" },
  ],
  sources: [
    { id: "needs_action", label: "Needs Action" }, { id: "not_sensitive", label: "Not Sensitive" },
    { id: "all", label: "All" },
  ],
};
const NEEDS: Record<FindingScope, FindingStatus[]> = {
  uploads: ["awaiting", "not_redacted"], sources: ["open"],
};
const HISTORY: Record<string, string> = {
  found: "Found", decision_redact: "Set to Redact", decision_keep: "Set to Keep",
  decision_cleared: "Decision cleared", marked_not_sensitive: "Marked not sensitive",
  mark_lifted: "Not-sensitive mark removed",
};

export function tabCount(scope: FindingScope, tab: FindingTab,
                         counts: Partial<Record<FindingStatus, number>>): number {
  const sum = (list: FindingStatus[]) => list.reduce((n, s) => n + (counts[s] ?? 0), 0);
  if (tab === "needs_action") return sum(NEEDS[scope]);
  if (tab === "all") return sum(Object.keys(counts) as FindingStatus[]);
  return counts[tab] ?? 0;
}

function Shape({ row }: { row: FindingRow }) {
  return (
    <span className="mono" title={row.shape_is_example ? "Example shape of this data type. Source values aren't kept." : undefined}>
      {row.shape ?? "—"}
      {row.shape_is_example && <span className="sr-only"> (example shape of the data type)</span>}
    </span>
  );
}

/** Category order as the canvas lists them. */
const CATEGORY_ORDER = Object.keys(CATEGORY_LABELS);
const pct = (part: number, whole: number) => (whole ? `${((part / whole) * 100).toFixed(1)}%` : "0%");

function Chip({ category }: { category: OverviewCategory }) {
  return <span className={`cchip cchip--${category}`}><span className="cchip-dot" aria-hidden="true" />{CATEGORY_SHORT[category]}</span>;
}

function NotSensitiveForm({ finding, onDone }: { finding: FindingDetail; onDone: () => void }) {
  const announce = useAnnounce();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const reason = String(new FormData(event.currentTarget).get("reason") ?? "").trim();
    if (!reason) { setError("Say why it isn't personal data."); return; }
    setBusy(true);
    try {
      await api.markNotSensitive(finding.id, reason);
      announce("Marked not sensitive.");
      onDone();
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setError(`${copy.title} ${copy.fix}`);
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="fd-form" onSubmit={submit}>
      <label className="field-label" htmlFor="ns-reason">Why it isn't personal data</label>
      <Input id="ns-reason" name="reason" maxLength={500} autoComplete="off" />
      {error && <p role="alert" className="inline-error">{error}</p>}
      <Button type="submit" variant="outline" disabled={busy}>Mark Not Sensitive</Button>
    </form>
  );
}

function Detail({ scope, id, onChanged }: { scope: FindingScope; id: string; onChanged: () => void }) {
  const { data, error, refresh } = usePoll(() => api.finding(scope, id), null, [scope, id]);
  const canReview = useCan()("reviewer");
  const announce = useAnnounce();
  const [undoError, setUndoError] = useState<string | null>(null);
  if (error && !data) {
    return <aside className="card fd-detail" aria-label="Finding detail"><p role="alert" className="inline-error">{errorCopy(error.code).title}</p></aside>;
  }
  if (!data) return <aside className="card fd-detail" aria-label="Finding detail" aria-busy="true" />;
  const reason = data.reason ? reasonCopy(data.reason)
    : data.status === "awaiting" ? reasonCopy("awaiting_approval") : null;
  const score = confidence(data.score);
  async function undo() {
    try {
      await api.undoNotSensitive(data!.id);
      announce("Not-sensitive mark removed.");
      onChanged();
      void refresh();
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setUndoError(`${copy.title} ${copy.fix}`);
    }
  }
  return (
    <aside className="card fd-detail" aria-labelledby="det-title">
      <div className="fd-head">
        <span className="cell-sub">Finding detail</span>
        <h2 id="det-title" className="fd-shape"><Shape row={data} /></h2>
        <div className="fd-tags">
          <Chip category={data.category} />
          <span className="fd-type">{data.type_name}</span>
          <span className={`st st--${data.status}`}>{STATUS_LABEL[data.status]}</span>
        </div>
      </div>
      {reason && (
        <div className={`fd-reason${data.status === "awaiting" ? " fd-reason--await" : ""}`}>
          <span className="cell-strong">{reason.text}</span>
          <span className="fd-reason-fix">{reason.fix}</span>
        </div>
      )}
      <dl className="fd-facts">
        <dt>{data.kind === "upload" ? "Upload" : "Source"}</dt><dd className="fd-source">{data.source_name}</dd>
        <dt>Location</dt><dd>{data.location}{data.locus ? <span className="cell-sub"> · {data.locus}</span> : null}</dd>
        <dt>Confidence</dt>
        <dd>{score ? <>{score}<span className="cell-sub"> · a model score, not calibrated</span></> : "Rule match"}</dd>
        <dt>Packs</dt>
        <dd>{data.packs.length ? data.packs.map((p) => <span key={p} className="reg">{p}</span>) : "None"}</dd>
        <dt>Found</dt><dd>{formatShortDateTime(data.found_ms)} by {foundBy(data.detectors)}</dd>
      </dl>
      <div className="fd-actions">
        {data.kind === "upload" && data.status === "awaiting" && (
          <>
            <Button variant="default" as={Link} to={`/scans/${data.source_id}/redaction`}>Review and Redact</Button>
            <Button variant="outline" as={Link}
                    to={`/scans/${data.source_id}/detections${data.file_id ? `?file=${encodeURIComponent(data.file_id)}` : ""}`}>
              Review in File
            </Button>
          </>
        )}
        {data.kind === "upload" && data.status === "not_redacted" && (
          <>
            <Button variant="default" as={Link}
                    to={`/scans/${data.source_id}/detections${data.file_id ? `?file=${encodeURIComponent(data.file_id)}` : ""}`}>
              Review in File
            </Button>
            <Button variant="outline" as={Link} to={`/scans/${data.source_id}/results`}>Scan Results</Button>
          </>
        )}
        {data.kind === "upload" && data.status === "redacted" && (
          <Button variant="outline" as={Link} to={`/scans/${data.source_id}/results`}>View Redacted File</Button>
        )}
        {data.kind === "source" && canReview && data.status === "open" && (
          <NotSensitiveForm finding={data} onDone={() => { onChanged(); void refresh(); }} />
        )}
        {data.kind === "source" && canReview && data.status === "not_sensitive" && (
          <Button variant="outline" onClick={() => void undo()}>Undo Not Sensitive</Button>
        )}
        {undoError && <p role="alert" className="inline-error">{undoError}</p>}
      </div>
      {data.suppression && (
        <p className="cell-sub">Marked by {data.suppression.actor}: “{data.suppression.reason}”</p>
      )}
      <div className="fd-history-wrap">
        <span className="fd-history-label">History</span>
        <ol className="fd-history">
          {data.history.map((e, i) => (
            <li key={i}>
              <span className="cell-stack">
                <span>{HISTORY[e.what] ?? e.what}</span>
                <span className="fd-history-time">{formatDateTime(e.at_ms)}{e.actor ? ` · ${e.actor}` : ""}</span>
              </span>
            </li>
          ))}
        </ol>
      </div>
    </aside>
  );
}

export function Findings() {
  // A link may open the page filtered: /findings?scope=sources&category=cred (Overview).
  const [params] = useSearchParams();
  const [scope, setScope] = useState<FindingScope>(params.get("scope") === "sources" ? "sources" : "uploads");
  const linkedStatus = params.get("status");
  const [tab, setTab] = useState<FindingTab>(
    TABS.uploads.concat(TABS.sources).some((t) => t.id === linkedStatus) ? linkedStatus as FindingTab : "needs_action");
  const [category, setCategory] = useState<string | undefined>(params.get("category") ?? undefined);
  const [pack, setPack] = useState<string | undefined>();
  const [source, setSource] = useState<string | undefined>(params.get("source") ?? undefined);
  const [q, setQ] = useState("");
  // gap T132 (infra T10): pages by row, not offset: each page asks for the rows after the last
  // row of the page before it, so a row marked meanwhile shifts no page. cursors[i] is page i+1's.
  const [cursors, setCursors] = useState<(string | undefined)[]>([undefined]);
  // Set when a page's place was gone and the list started again (review fix, gap T132).
  const [restarted, setRestarted] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  // web W74 (the canvas's S2 Findings): the review queue, the breakdown, the redaction log
  const [view, setView] = useState<"queue" | "breakdown" | "log">("queue");
  const query: FindingQuery = { scope, status: tab, category, pack, source, q: q.trim() || undefined,
                               after: cursors[cursors.length - 1] };
  const { data, error, refresh } = usePoll(() => api.findings(query), 30_000, [JSON.stringify(query)]);

  // A filter change starts again at the first page.
  useEffect(() => { setCursors([undefined]); setRestarted(false); }, [scope, tab, category, pack, source, q]);
  // A row that is gone (its files deleted) cannot mark a place: start again at the first page.
  // Said so, not done silently (review fix, gap T132).
  useEffect(() => {
    if (error?.code === "after_not_found") { setCursors([undefined]); setRestarted(true); }
  }, [error]);
  const firstScope = useRef(scope);
  useEffect(() => {
    if (scope === firstScope.current) return;  // not on the first render: keep a linked filter
    firstScope.current = scope;
    setSelected(null); setTab("needs_action"); setSource(undefined); setCategory(undefined);
  }, [scope]);

  const counts = data?.status_counts ?? {};
  const unit = scope === "uploads" ? "items" : "values";
  const found = Object.values(counts).reduce((n, c) => n + (c ?? 0), 0);
  const rows = data?.rows ?? [];
  const filtered = Boolean(category || pack || source || q.trim());
  // The canvas keeps a finding open: the chosen one while it is listed, else the first.
  const current = rows.some((r) => r.id === selected) ? selected : rows[0]?.id ?? null;
  function choose(id: string) {
    setSelected(id);
    // A phone shows the detail below the list: bring it into view.
    if (window.matchMedia?.("(max-width: 900px)").matches) {
      requestAnimationFrame(() => document.getElementById("det-title")?.scrollIntoView?.({ block: "start" }));
    }
  }
  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE)) : 1;
  const page = cursors.length;
  const offset = (page - 1) * PAGE;
  const previous = () => { setRestarted(false); setCursors((c) => (c.length > 1 ? c.slice(0, -1) : c)); };
  const next = () => {
    if (data?.next_after) { setRestarted(false); setCursors((c) => [...c, data.next_after ?? undefined]); }
  };
  const pageWindow = [page - 1, page, page + 1]
    .filter((n) => n >= 1 && n <= pages && (n <= page || Boolean(data?.next_after)));
  const catLabel = category ? CATEGORY_SHORT[category as OverviewCategory] ?? category : null;
  const sourceLabel = source ? data?.sources.find((x) => x.id === source)?.name : null;
  const packLabel = pack ? data?.packs.find((x) => x.id === pack)?.label : null;
  const filterNote = [catLabel, packLabel, sourceLabel, q.trim() ? `“${q.trim()}”` : null].filter(Boolean).join(" · ");
  const clear = () => { setCategory(undefined); setPack(undefined); setSource(undefined); setQ(""); setTab("all"); };

  return (
    <>
      <PageHeader title="Findings"
        meta="Confirm or reject each finding. Values are shown masked; a reviewer can open an original, and that view is recorded."
        actions={<div className="header-actions">
          <Button variant="outline" as="a" href={api.findingsExportUrl({ ...query, after: undefined })} download>
            <Download aria-hidden="true" />Export CSV
          </Button>
          <Button variant="outline" as={Link} to="/reports"><Plus aria-hidden="true" />Create Report</Button>
          {/* web W74: the canvas's Review Next Finding: the newest finding that needs action */}
          <Button variant="default" onClick={() => { setView("queue"); setTab("needs_action"); setSelected(null); }}>
            Review Next Finding
          </Button>
        </div>} />

      <RoleBanner need="reviewer" what="Marking a finding not sensitive" />

      <TabsList variant="line" className="tabs44" aria-label="Where the findings are">
        <TabsTrigger active={scope === "uploads"} onSelect={() => setScope("uploads")}>Uploads</TabsTrigger>
        <TabsTrigger active={scope === "sources"} onSelect={() => setScope("sources")}>Connected Sources</TabsTrigger>
      </TabsList>

      {error && !data && <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>}
      {data?.truncated && <p className="page-lede">Too many findings to list them all here; the newest are shown. Narrow the filters, or export a report.</p>}

      <section aria-label="Totals" className="kpis" aria-busy={!data}>
        <ScoreTile label="Found" value={data ? format(found) : "—"}
                  hint={<span className="kpi-hint">{unit}{filtered ? " matching the filters" : ""}</span>} />
        {scope === "uploads" ? (
          <>
            <ScoreTile label="Redacted" value={data ? format(counts.redacted ?? 0) : "—"}
                      hint={<span className="kpi-hint">{pct(counts.redacted ?? 0, found)} of everything found</span>} />
            <ScoreTile label="Not Redacted"
                      value={data ? format(counts.not_redacted ?? 0) : "—"}
                      hint={<span className="kpi-hint">{pct(counts.not_redacted ?? 0, found)} · each has a reason</span>} />
            <ScoreTile label="Awaiting Review" value={data ? format(counts.awaiting ?? 0) : "—"}
                      hint={<span className="kpi-hint">{pct(counts.awaiting ?? 0, found)} · needs your approval</span>} />
          </>
        ) : (
          <>
            <ScoreTile label="Not Redacted"
                      value={data ? format(counts.open ?? 0) : "—"} hint={<span className="kpi-hint">sources are never changed in place</span>} />
            <ScoreTile label="Not Sensitive" value={data ? format(counts.not_sensitive ?? 0) : "—"}
                      hint={<span className="kpi-hint">marked by a reviewer</span>} />
          </>
        )}
      </section>

      <TabsList variant="pill" className="fd-views" aria-label="View">
        <TabsTrigger active={view === "queue"} onSelect={() => setView("queue")}>Review Queue</TabsTrigger>
        <TabsTrigger active={view === "breakdown"} onSelect={() => setView("breakdown")}>Breakdown</TabsTrigger>
        <TabsTrigger active={view === "log"} onSelect={() => setView("log")}>Redaction Log</TabsTrigger>
      </TabsList>

      {view === "breakdown" && <Breakdown scope={scope} data={data} />}
      {view === "log" && <RedactionLog scope={scope} />}

      {view === "queue" && data && data.category_counts.length > 0 && (
        <div className="score-grid">
        <section aria-labelledby="cat-title"
                 className="card section-pad fd-cats-card score-span">
          <div className="section-bar">
            <h2 id="cat-title" className="section-title">Needs action by category</h2>
            <p className="num fd-eq">
              {scope === "uploads"
                ? `${format(found)} found = ${format(counts.redacted ?? 0)} redacted + ${format(counts.not_redacted ?? 0)} not redacted + ${format(counts.awaiting ?? 0)} awaiting review`
                : `${format(found)} found = ${format(counts.open ?? 0)} not redacted + ${format(counts.not_sensitive ?? 0)} not sensitive`}
            </p>
          </div>
          <div className="fd-cats">
            {[...data.category_counts].sort((x, y) => CATEGORY_ORDER.indexOf(x.id) - CATEGORY_ORDER.indexOf(y.id)).map((c) => {
              const open = NEEDS[scope].reduce((n, s) => n + (c[s] ?? 0), 0);
              return (
                <button key={c.id} type="button" className="fd-cat" aria-pressed={category === c.id}
                        aria-label={`${CATEGORY_LABELS[c.id] ?? c.id}: ${format(open)} need action. Show only this category.`}
                        onClick={() => setCategory(category === c.id ? undefined : c.id)}>
                  <Chip category={c.id} />
                  <span className="num fd-cat-count">{format(open)}</span>
                  <span className="num cell-sub">
                    {scope === "uploads"
                      ? `${format(c.not_redacted ?? 0)} not redacted · ${format(c.awaiting ?? 0)} awaiting`
                      : `${format(c.not_sensitive ?? 0)} marked not sensitive`}
                  </span>
                </button>
              );
            })}
          </div>
        </section>
        </div>
      )}

      {view === "queue" && <>
      <div className="fd-bar">
        <TabsList variant="line" className="tabs44" aria-label="Finding status">
          {TABS[scope].map((t) => (
            <TabsTrigger key={t.id} active={tab === t.id} onSelect={() => setTab(t.id)}>
              {t.label} <Badge variant={tab === t.id ? "default" : "secondary"}>{format(tabCount(scope, t.id, counts))}</Badge>
            </TabsTrigger>
          ))}
        </TabsList>
        <div className="fd-filters">
          <SearchField aria-label="Search findings" value={q} placeholder="Search file, source or data type"
                       onChange={(e: { target: HTMLInputElement }) => setQ(e.target.value)} />
          <Select size="lg" value={pack ?? "all"} aria-label="Pack"
                  options={[{ value: "all", label: "All packs" }, ...(data?.packs ?? []).map((p) => ({ value: p.id, label: p.label }))]}
                  onValueChange={(v: string) => setPack(v === "all" ? undefined : v)} />
          <Select size="lg" value={source ?? "all"} aria-label={scope === "uploads" ? "Upload" : "Source"}
                  options={[{ value: "all", label: scope === "uploads" ? "All uploads" : "All sources" },
                            ...(data?.sources ?? []).map((s) => ({ value: s.id, label: s.name }))]}
                  onValueChange={(v: string) => setSource(v === "all" ? undefined : v)} />
        </div>
      </div>

      <div className="fd-split">
        <section aria-labelledby="list-title" className="card fd-list" aria-busy={!data}>
          <div className="section-bar section-pad-x">
            <h2 id="list-title" className="section-title">{TABS[scope].find((t) => t.id === tab)?.label}</h2>
            <span className="fd-list-note">{filterNote ? `Filtered by ${filterNote}` : "Newest first"}</span>
          </div>
          {restarted && <p role="status" className="fd-list-note section-pad-x">
            The rows that page started after are gone, so the list starts again at the first page.</p>}
          {data && rows.length === 0 && page > 1 ? (
            // review fix (gap T132): a later page emptied meanwhile is not a dead end
            <div className="fd-empty">
              <p className="fd-empty-title">No more findings</p>
              <p className="fd-empty-text">The findings after the last page you saw were marked or removed meanwhile.</p>
              <Button variant="outline" onClick={previous}>Previous Page</Button>
            </div>
          ) : data && rows.length === 0 ? (
            <div className="fd-empty">
              <p className="fd-empty-title">{found === 0 && !filtered ? "Nothing found yet" : "No findings match these filters"}</p>
              <p className="fd-empty-text">{found === 0 && !filtered
                ? (scope === "uploads" ? "No upload scan has found anything yet. Zero found doesn't mean the files hold no personal data: check each scan's coverage."
                                       : "No connected source has reported anything yet. Zero found doesn't mean a source holds no personal data: check its coverage in the report.")
                : "Choose another category, pack or source, or show all statuses."}</p>
              {(filtered || tab !== "all") && <Button variant="outline" onClick={clear}>Clear Filters</Button>}
            </div>
          ) : (
            <>
              <div className="table-scroll">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="cell-first">Value and Data Type</TableHead>
                      <TableHead>Where</TableHead>
                      <TableHead className="num">Score</TableHead>
                      <TableHead className="cell-last">Status and Found</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {rows.map((r) => (
                      <TableRow key={r.id} className={current === r.id ? "fd-row--current" : undefined}>
                        <TableCell className="cell-first">
                          <button type="button" className="fd-row-btn" aria-current={current === r.id || undefined}
                                  aria-label={`Open finding: ${r.type_name} in ${r.location}`} onClick={() => choose(r.id)}>
                            <Shape row={r} />
                            <span className="cell-sub"><span className={`cchip-dot cchip--${r.category}`} aria-hidden="true" /> {r.type_name} · {CATEGORY_SHORT[r.category]}</span>
                          </button>
                        </TableCell>
                        <TableCell>
                          <span className="cell-stack"><span className="fd-where">{r.source_name}</span><span className="cell-sub fd-loc" title={r.location}>{r.location}</span></span>
                        </TableCell>
                        <TableCell className="num">{confidence(r.score) ?? <span className="cell-sub">Rule</span>}</TableCell>
                        <TableCell className="cell-last">
                          <span className="cell-stack">
                            <span className={`st st--${r.status}`}>{STATUS_LABEL[r.status]}</span>
                            <span className="cell-sub">{formatShortDateTime(r.found_ms)}</span>
                          </span>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
              {data && (
                <div className="fd-pages section-pad-x">
                  <p className="num cell-sub">
                    Showing <strong>{format(data.total && rows.length ? offset + 1 : 0)}–{format(offset + rows.length)}</strong> of <strong>{format(data.total)}</strong> {unit}
                  </p>
                  <nav className="fd-page-btns" aria-label="Pagination">
                    <Button variant="ghost" size="icon" aria-label="Previous page" disabled={page === 1}
                            onClick={previous}><ChevronLeft aria-hidden="true" /></Button>
                    {pageWindow.map((n) => (
                      <Button key={n} variant={n === page ? "default" : "ghost"} size="icon" aria-label={`Page ${n}`}
                              aria-current={n === page ? "page" : undefined}
                              onClick={n < page ? previous : n > page ? next : undefined}>{n}</Button>
                    ))}
                    <Button variant="ghost" size="icon" aria-label="Next page" disabled={!data.next_after}
                            onClick={next}><ChevronRight aria-hidden="true" /></Button>
                  </nav>
                </div>
              )}
            </>
          )}
        </section>
        {current ? (
          <Detail key={`${scope}:${current}`} scope={scope} id={current} onChanged={() => void refresh()} />
        ) : (
          <aside className="card fd-detail fd-detail--empty" aria-label="Finding detail">
            <p className="page-lede">{data ? "Nothing to show here." : "Loading…"}</p>
          </aside>
        )}
      </div>
      </>}
    </>
  );
}

/** web W74 (the canvas's Breakdown): each category's findings, how many are redacted (uploads) or
 *  marked not sensitive (sources), and the data types needing the most action. Uploads and
 *  sources stay apart; sources are never changed in place, so they have nothing "protected". */
function Breakdown({ scope, data }: { scope: FindingScope; data: FindingsPage | null }) {
  if (!data) return <p className="muted" aria-busy="true">Loading…</p>;
  const cats = [...data.category_counts].sort((x, y) => CATEGORY_ORDER.indexOf(x.id) - CATEGORY_ORDER.indexOf(y.id));
  return (
    <>
      <section aria-label="By category" className="fd-breakdown">
        {cats.map((c) => {
          const total = scope === "uploads"
            ? (c.redacted ?? 0) + (c.not_redacted ?? 0) + (c.awaiting ?? 0)
            : (c.open ?? 0) + (c.not_sensitive ?? 0);
          const done = scope === "uploads" ? (c.redacted ?? 0) : (c.not_sensitive ?? 0);
          const types = (data.type_counts ?? []).filter((t) => t.category === c.id).map((t) => t.name);
          return (
            <div key={c.id} className="card fd-bd-card">
              <Chip category={c.id} />
              <span className="fd-bd-name">{CATEGORY_LABELS[c.id] ?? c.id}</span>
              <span className="fd-bd-total num">{format(total)}</span>
              <span className="cell-sub">{scope === "uploads"
                ? `${format(done)} redacted · ${format(total - done)} open`
                : `${format(total - done)} open · ${format(done)} marked not sensitive`}</span>
              <span className="fd-bd-bar" role="img" aria-label={`${CATEGORY_LABELS[c.id] ?? c.id}: ${format(done)} of ${format(total)} ${scope === "uploads" ? "redacted" : "marked not sensitive"}`}>
                <span style={{ width: `${total ? (done / total) * 100 : 0}%`, background: `var(--cat-${c.id})` }} />
              </span>
              {types.length > 0 && <span className="cell-sub">Most to act on: {types.join(", ")}</span>}
            </div>
          );
        })}
      </section>
      {/* web W39: the data types needing the most action, under the same filters. Only when the
          server sends them: an older server's silence is not "nothing needs action". */}
      {data.type_counts && (
      <section aria-labelledby="types-title" className="card section-pad fd-cats-card">
        <h2 id="types-title" className="section-title">Top Data Types</h2>
        {data.type_counts.length === 0
          ? <p className="page-lede">No data type in this view needs action.</p>
          : (
            <ul className="type-bars">
              {data.type_counts.map((t) => (
                <li key={t.entity}>
                  <span>{t.name}</span>
                  <span className="ov-bar" aria-hidden="true">
                    <span className="type-fill"
                          style={{ width: `${(t.count / Math.max(...data.type_counts!.map((x) => x.count), 1)) * 100}%`,
                                   background: `var(--cat-${t.category})` }} />
                  </span>
                  <span className="num">{format(t.count)}</span>
                </li>
              ))}
            </ul>
          )}
        <p className="num fd-eq">{scope === "uploads" ? "Items" : "Values"} that need action, most first.</p>
      </section>
      )}
    </>
  );
}

/** web W74 (the canvas's Redaction log): every redaction job, newest first (GET /v1/redaction).
 *  Each job's per-value log is in its scan's results, for a reviewer. Sources are never redacted
 *  in place, so they have no log here. */
function RedactionLog({ scope }: { scope: FindingScope }) {
  const { data, error } = usePoll(api.redaction, scope === "uploads" ? 30_000 : null, [scope]);
  if (scope === "sources") {
    return <p className="card section-pad muted" style={{ margin: 0 }}>Connected sources are never changed in place, so
      nothing is redacted from here. A source's redacted copy is made with the transform or redact commands.</p>;
  }
  if (error && !data) return <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>;
  if (!data) return <p className="muted" aria-busy="true">Loading…</p>;
  return (
    <section aria-labelledby="log-title" className="card fd-log">
      <div className="section-head section-pad-x">
        <h2 id="log-title" className="section-title">Redaction Log</h2>
        <p className="muted section-lede">Every redaction job, newest first. Values are never in the log; each job's
          per-value log is in its scan's results.</p>
      </div>
      {data.jobs.length === 0 ? <p className="page-lede section-pad-x">No redaction job yet.</p> : (
        <div className="table-scroll">
          <Table aria-labelledby="log-title">
            <TableHeader><TableRow>
              <TableHead className="cell-first">Approved</TableHead><TableHead>Scan</TableHead>
              <TableHead className="num">Items Redacted</TableHead><TableHead className="num">Files Written</TableHead>
              <TableHead>By</TableHead><TableHead className="cell-last"><span className="sr-only">Open</span></TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {data.jobs.map((j) => (
                <TableRow key={j.run_id}>
                  <TableCell className="cell-first">{formatShortDateTime(j.approved_ms)}</TableCell>
                  <TableCell className="cell-strong">{j.scan_name}</TableCell>
                  <TableCell className="num">{format(j.items_redacted)}</TableCell>
                  <TableCell className="num">{format(j.files_written)} of {format(j.files_total)}</TableCell>
                  <TableCell>{j.approved_by}</TableCell>
                  <TableCell className="cell-last"><Link to={`/scans/${j.scan_id}/results?tab=redacted`}>Open Log</Link></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </section>
  );
}
