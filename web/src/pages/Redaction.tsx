/**
 * Redaction (canvas "AI Data Discovery", 06 Redaction; web W28): how found data was masked,
 * what waits for approval, and every redaction job with the check of its copies.
 *
 * Upload items only: a connected source is scanned and reported, never changed in place
 * (web K15). Originals are never changed; each job writes copies and scans them again, and a
 * copy in which a value is still found is not kept. A passed check is "every copy checked",
 * never "clean": it found none of what it looked for, which is all it says.
 */
import { CircleAlert, Clock, Download, EyeOff, FileCheck } from "lucide-react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type { OverviewCategory } from "../api/types";
import { CATEGORY_LABELS } from "../categories";
import { errorCopy } from "../copy/errors";
import { reasonCopy } from "../copy/reasons";
import { Badge, Button, StatCard, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { formatDate, formatDateTime } from "../format";
import { usePoll } from "../hooks/usePoll";
import { STYLE_HOW, STYLE_NAMES } from "../styleSamples";

const format = (n: number) => n.toLocaleString("en-US");

function Chip({ category }: { category: OverviewCategory }) {
  return <span className={`cchip cchip--${category}`}><span className="cchip-dot" aria-hidden="true" />{CATEGORY_LABELS[category]}</span>;
}

export function Redaction() {
  const { data, error } = usePoll(api.redaction, 15_000);
  const totals = data?.totals;
  return (
    <>
      <header className="page-header">
        <div className="page-header-text">
          <h1 className="page-title">Redaction</h1>
          <p className="page-lede">How found data was masked, what's waiting for a decision, and the check of every redacted copy. Originals are never changed.</p>
        </div>
        {totals && totals.awaiting > 0 && (
          <Button variant="default" size="xl" as={Link} to="/findings?status=awaiting">Review {format(totals.awaiting)} Items</Button>
        )}
      </header>

      {error && !data && <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>}

      <section aria-label="Redaction totals" className="kpis" aria-busy={!data}>
        <StatCard label="Redacted" tone="blue" icon={<EyeOff aria-hidden="true" />} value={totals ? format(totals.redacted) : "—"}
                  hint={<span className="kpi-hint">items in uploads</span>} />
        <StatCard label="Awaiting Approval" tone="amber" icon={<Clock aria-hidden="true" />} value={totals ? format(totals.awaiting) : "—"}
                  hint={<span className="kpi-hint">no redaction job covers them yet</span>} />
        <StatCard label="Copies Written" tone="green" icon={<FileCheck aria-hidden="true" />} value={totals ? format(totals.files_written) : "—"}
                  hint={<span className="kpi-hint">each scanned again after writing</span>} />
        <StatCard label="Files Not Redacted" icon={<CircleAlert aria-hidden="true" />} iconStyle={{ background: "var(--destructive)" }}
                  value={totals ? format(totals.files_not_redacted) : "—"}
                  hint={<span className={totals?.files_not_redacted ? "kpi-hint kpi-hint--bad" : "kpi-hint"}>each has a reason</span>} />
      </section>

      <section aria-labelledby="mask-title" className="card ov-table-card">
        <div className="section-bar section-pad-x">
          <div>
            <h2 id="mask-title" className="section-title">How Each Category Was Masked</h2>
            <p className="page-lede">The style used most for each category in finished jobs. Each redaction job chooses its own styles, per data type (Redaction Style).</p>
          </div>
        </div>
        {data && data.styles.length === 0 ? (
          <p className="page-lede section-pad-x">Nothing has been redacted yet.</p>
        ) : (
          <div className="table-scroll">
            <Table aria-label="Styles by category">
              <TableHeader>
                <TableRow>
                  <TableHead className="cell-first">Category</TableHead>
                  <TableHead>Most Used Style</TableHead>
                  <TableHead>What It Writes</TableHead>
                  <TableHead className="num cell-last">Items</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {data?.styles.map((s) => (
                  <TableRow key={s.category}>
                    <TableCell className="cell-first"><Chip category={s.category} /></TableCell>
                    <TableCell>
                      <span className="cell-stack">
                        <span className="cell-strong">{STYLE_NAMES[s.style] ?? s.style}</span>
                        {s.by_style.length > 1 && (
                          <span className="cell-sub">Also {s.by_style.slice(1).map((b) => `${STYLE_NAMES[b.style] ?? b.style} (${format(b.items)})`).join(", ")}</span>
                        )}
                      </span>
                    </TableCell>
                    <TableCell className="cell-sub rd-how">{STYLE_HOW[s.style]?.short}</TableCell>
                    <TableCell className="num cell-last">{format(s.items)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </section>

      <section aria-labelledby="wait-title" className="card section-pad">
        <div className="section-bar">
          <div>
            <h2 id="wait-title" className="section-title">Waiting for Approval{totals ? ` · ${format(totals.awaiting)}` : ""}</h2>
            <p className="page-lede">Found in finished scans, with no redaction job covering them yet. Grouped by category.</p>
          </div>
        </div>
        {data && data.waiting.length === 0 && <p className="page-lede">Nothing is waiting.</p>}
        <ul className="sched-list">
          {data?.waiting.map((w) => (
            <li key={w.category} className="row-link rd-wait">
              <span className="num rd-count">{format(w.count)}</span>
              <span className="cell-stack rd-what">
                <Chip category={w.category} />
                <span className="cell-sub">Oldest {formatDate(w.oldest_ms)} · in {w.scans} {w.scans === 1 ? "scan" : "scans"}</span>
              </span>
              <span className="sched-packs">
                {w.packs.slice(0, 3).map((p) => <Badge key={p} variant="outline">{p}</Badge>)}
                {w.packs.length > 3 && <span className="cell-sub">+{w.packs.length - 3} more</span>}
              </span>
              <Button variant="outline" size="xl" as={Link} to={`/findings?status=awaiting&category=${w.category}`}
                      aria-label={`Review ${CATEGORY_LABELS[w.category]} waiting for approval`}>Review</Button>
            </li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="jobs-title" className="card ov-table-card">
        <div className="section-bar section-pad-x">
          <div>
            <h2 id="jobs-title" className="section-title">Recent Redaction Jobs</h2>
            <p className="page-lede">Originals are never changed. Each job writes redacted copies, then scans each copy again for anything left behind.</p>
          </div>
        </div>
        {data && data.jobs.length === 0 ? (
          <p className="page-lede section-pad-x">No redaction job yet. Start one from a finished scan's results.</p>
        ) : (
          <div className="table-scroll">
            <Table aria-label="Redaction jobs">
              <TableHeader>
                <TableRow>
                  <TableHead className="cell-first">Job</TableHead>
                  <TableHead className="num">Redacted</TableHead>
                  <TableHead>Check</TableHead>
                  <TableHead className="cell-last"><span className="sr-only">Actions</span></TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {data?.jobs.map((j) => {
                  const done = j.state === "completed";
                  const first = j.reasons[0] ? reasonCopy(j.reasons[0].reason) : null;
                  return (
                    <TableRow key={j.run_id}>
                      <TableCell className="cell-first">
                        <span className="cell-stack">
                          <Link className="cell-strong" to={`/scans/${j.scan_id}/results`}>{j.scan_name}</Link>
                          <span className="cell-sub">Approved by {j.approved_by} · {formatDateTime(j.finished_ms ?? j.approved_ms)}</span>
                        </span>
                      </TableCell>
                      <TableCell className="num">
                        <span className="cell-stack">
                          <strong>{format(j.items_redacted)} items</strong>
                          <span className="cell-sub">{format(j.files_written)} of {format(j.files_total)} files</span>
                        </span>
                      </TableCell>
                      <TableCell>
                        <span className="cell-stack">
                          {!done ? <Badge variant="info">{j.state === "failed" ? "Failed" : `Writing · ${j.files_done} of ${j.files_total}`}</Badge>
                            : j.files_not_redacted ? <Badge variant="warning">{j.files_not_redacted} {j.files_not_redacted === 1 ? "file" : "files"} not redacted</Badge>
                            : <Badge variant="secondary">Every copy checked</Badge>}
                          {first && <span className="cell-sub">{first.text}. {first.fix}</span>}
                        </span>
                      </TableCell>
                      <TableCell className="cell-last">
                        {j.downloadable && j.files_state === "present" ? (
                          <Button variant="outline" size="xl" as="a" href={api.archiveUrl(j.scan_id)} download
                                  aria-label={`Download redacted copies of ${j.scan_name}`}><Download aria-hidden="true" />Download</Button>
                        ) : (
                          <Button variant="outline" size="xl" as={Link} to={`/scans/${j.scan_id}/results`}
                                  aria-label={`Results of ${j.scan_name}`}>Results</Button>
                        )}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
        )}
      </section>
    </>
  );
}
