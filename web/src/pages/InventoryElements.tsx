/**
 * One data object's elements (web W115, the Data Ecosystem redesign's elements dialog; web W121,
 * the element review): its columns or field paths with their data types (a file's data types), as
 * Detected / Identified / Confirmed / Tagged. Confirmed means a check passed (a checksum, a nearby
 * label, a column header...) or a reviewer confirmed it; a reviewer's Not Sensitive marks every
 * value of the element and outranks a check. A tag is the policy file's action for a confirmed
 * element (PII_POLICY_PATH): with no file there are no tags, and the figure says so. Counts,
 * paths and type names only; never a value.
 */
import { FileText, Table2 } from "lucide-react";
import { type FormEvent, useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { ElementRow, InventoryCoverage, InventoryRisk, InventoryType, ObjectElements } from "../api/types";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useAnnounce } from "../components/Announcer";
import { errorCopy } from "../copy/errors";
import { Button, Input } from "../ds";
import { usePoll } from "../hooks/usePoll";
import { useCan } from "../session/SessionGate";
import { findingsLink } from "./Inventory";
import {
  categoryShort, DiscoveryStatus, LastScanned, recordsNoun, RiskCell, sizeText, TYPE_LABEL,
} from "./inventoryParts";

const format = (n: number) => n.toLocaleString("en-US");
/** A figure rounded down to what fits a tile (370.3k, 17.4M), never up; the exact number is
 *  read out and shown on hover. */
export function shortCount(n: number): string {
  if (n >= 1_000_000) return `${Math.floor(n / 100_000) / 10}M`;
  if (n >= 100_000) return `${Math.floor(n / 100) / 10}k`;
  return format(n);
}
function Figure({ n }: { n: number }) {
  const short = shortCount(n);
  return short === format(n) ? <dd className="num">{short}</dd>
    : <dd className="num" title={format(n)}><span aria-hidden="true">{short}</span><span className="sr-only">{format(n)}</span></dd>;
}

/** The policy file's actions (policy/engine.py ACTIONS) as a tag reads. */
const ACTION_LABEL: Record<string, string> = {
  redact: "Redact", mask: "Mask", hash: "Hash", pseudonymize: "Pseudonymize", tokenize: "Tokenize",
  generalize: "Generalize", allow: "Allow", fpe: "Format-preserving encryption",
};
const elementId = (e: ElementRow) => `${e.path}\u0000${e.entity}`;
const elementName = (e: ElementRow) => (e.path ? `${e.path} (${e.name})` : e.name);
/** A path that breaks only after a "/", never inside a column name. */
function Path({ path }: { path: string }) {
  const parts = path.split("/");
  return <code className="inv-el-path">{parts.map((part, i) => <span key={i}>{part}{i < parts.length - 1 && <>/<wbr /></>}</span>)}</code>;
}

function TaggedFigure({ data }: { data: ObjectElements }) {
  if (data.policy.status === "set") return <Figure n={data.figures.tagged ?? 0} />;
  if (data.policy.status === "not_set") {
    return <dd><span aria-hidden="true">—</span><span className="inv-el-fig-sub">No policy file set</span></dd>;
  }
  return <dd><span aria-hidden="true">—</span><span className="inv-el-fig-sub inv-el-fig-sub--error">Policy file can't be used ({data.policy.code})</span></dd>;
}

function Confirmed({ row }: { row: ElementRow }) {
  if (row.review?.decision === "rejected") {
    return <><span className="cell-strong">Not sensitive</span>
      <span className="cell-sub"> · by {row.review.by}{row.review.reason ? `: “${row.review.reason}”` : ""}</span>
      {row.new_since_rejected && <span className="inv-el-new">New values since rejected</span>}</>;
  }
  if (row.confirmed === "reviewer") return <>By a reviewer<span className="cell-sub"> · {row.review?.by}</span></>;
  if (row.confirmed === "check") return <>By a check</>;
  return <span className="muted">Not yet</span>;
}

function RejectForm({ row, onCancel, onSubmit }: {
  row: ElementRow; onCancel: () => void; onSubmit: (reason: string) => Promise<string | null>;
}) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const reason = String(new FormData(event.currentTarget).get("reason") ?? "").trim();
    if (!reason) { setError("Say why it isn't personal data."); return; }
    setBusy(true);
    setError(await onSubmit(reason));
    setBusy(false);
  }
  return (
    <form className="inv-el-reject" onSubmit={submit} aria-label={`Mark ${elementName(row)} not sensitive`}>
      <label className="field-label" htmlFor="el-reason">Why {elementName(row)} isn't personal data</label>
      <Input id="el-reason" name="reason" maxLength={500} autoComplete="off" autoFocus />
      <p className="cell-sub">Every value of it in this object is marked not sensitive. Values found later show again.</p>
      {error && <p role="alert" className="inline-error">{error}</p>}
      <div className="inv-el-reject-actions">
        <Button type="button" variant="ghost" onClick={onCancel}>Cancel</Button>
        <Button type="submit" variant="outline" disabled={busy}>Mark Not Sensitive</Button>
      </div>
    </form>
  );
}

export interface ElementsObject {
  key: string; name: string; object_type: string; coverage: InventoryCoverage; types: InventoryType[];
  needs_action: number; risk: InventoryRisk; records: number | null; messages: number | null;
  size_bytes: number | null; newest_ms: number | null; regulations?: string[];
}

export function ElementsDialog({ object, system, sourceId, onClose }: {
  object: ElementsObject; system: string; sourceId: string | null; onClose: () => void;
}) {
  const { data, error, refresh } = usePoll(() => api.objectElements(system, object.key), null, [system, object.key]);
  const canReview = useCan()("reviewer");
  const announce = useAnnounce();
  const [rejecting, setRejecting] = useState<ElementRow | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const byName = object.types.filter((t) => t.from_column_names);
  const isFile = object.object_type === "file";
  const records = object.records ?? object.messages;
  const facts = [system, TYPE_LABEL[object.object_type] ?? object.object_type,
    records != null ? `${format(records)} ${recordsNoun(object.object_type).toLowerCase()}` : sizeText(object.size_bytes)]
    .filter((f) => f && f !== "—").join(" · ");
  const to = findingsLink(sourceId);

  /** One review; the error text to show, or null when it was recorded. */
  async function review(row: ElementRow, decision: "confirmed" | "rejected" | "none", reason?: string,
                        done?: string): Promise<string | null> {
    setActionError(null);
    try {
      await api.reviewElement(system, { object: object.key, path: row.path, entity: row.entity, decision, reason });
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      return `${copy.title} ${copy.fix}`;
    }
    announce(done ?? "Review recorded.");
    setRejecting(null);
    void refresh();
    return null;
  }
  async function act(row: ElementRow, decision: "confirmed" | "none", done: string) {
    const failed = await review(row, decision, undefined, done);
    if (failed) setActionError(failed);
  }

  const f = data?.figures;
  return (
    <AccessibleDialog open onClose={onClose} title={object.name} icon={isFile ? <FileText aria-hidden="true" /> : <Table2 aria-hidden="true" />}
      description={<span className="inv-el-sub"><DiscoveryStatus coverage={object.coverage} /><RiskCell risk={object.risk} /><span>{facts}</span></span>}
      footer={<>
        {to && object.needs_action > 0 && <Button as={Link} to={to} variant="outline">Review in Findings</Button>}
        <Button variant="default" data-autofocus onClick={onClose}>Close</Button>
      </>}>
      {error && !data && <p role="alert" className="inline-error">{errorCopy(error.code).title} {errorCopy(error.code).fix}</p>}
      {!data && !error && <p className="muted" aria-busy="true">Loading the elements…</p>}
      {data && f && (
        <>
          <dl className="inv-el-figures">
            <div><dt title="Values found and still standing">Detected</dt><Figure n={f.detected} /></div>
            <div><dt title={isFile ? "Data types found in the file" : "Columns or fields with a data type found"}>Identified</dt><Figure n={f.identified} />
              {f.rejected > 0 && <span className="inv-el-fig-sub">{format(f.rejected)} marked not sensitive</span>}</div>
            <div><dt title="A check passed or a reviewer confirmed it">Confirmed</dt><Figure n={f.confirmed} />
              <span className="inv-el-fig-sub">{format(f.confirmed_by_check)} by a check · {format(f.confirmed_by_reviewer)} by a reviewer</span></div>
            <div><dt title="Confirmed elements with an action from the policy file">Tagged</dt><TaggedFigure data={data} /></div>
          </dl>

          {data.elements.length > 0 ? (
            <div className="inv-el-table">
              <table aria-label={`Elements in ${object.name}`}>
                <thead><tr>
                  <th scope="col">{isFile ? "Data type" : "Column or field"}</th>
                  <th scope="col" className="num">Values</th><th scope="col">Confirmed</th><th scope="col">Tag</th>
                </tr></thead>
                <tbody>
                  {data.elements.map((e) => (
                    <tr key={elementId(e)}>
                      <td>{e.path && <Path path={e.path} />}
                        <span className="inv-el-type"><span>{e.name}</span>
                        <span className={`cchip cchip--sm cchip--${e.category}`}>{categoryShort(e.category)}</span></span>
                        {e.unverified && <span className="cell-sub"> · not seen in the latest read</span>}</td>
                      <td className="num">{format(e.values)}</td>
                      <td><Confirmed row={e} />
                      {canReview && (
                        <span className="inv-el-actions">
                          {!e.review && e.confirmed === null && e.values > 0 && (
                            <Button size="sm" variant="outline" aria-label={`Confirm ${elementName(e)}`}
                                    onClick={() => void act(e, "confirmed", "Element confirmed.")}>Confirm</Button>)}
                          {(e.review?.decision !== "rejected" || e.new_since_rejected) && e.values > 0 && (
                            <Button size="sm" variant="ghost" aria-label={`Mark ${elementName(e)} not sensitive`}
                                    onClick={() => { setActionError(null); setRejecting(e); }}>Not Sensitive</Button>)}
                          {e.review && (
                            <Button size="sm" variant="ghost" aria-label={`Undo the review of ${elementName(e)}`}
                                    onClick={() => void act(e, "none", "Review undone.")}>Undo</Button>)}
                        </span>
                      )}</td>
                      <td>{e.tag ? <span className="inv-el-tag">{ACTION_LABEL[e.tag] ?? e.tag}</span> : <span className="muted" aria-label="No tag">—</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="muted">No data types found in what was read. That doesn't mean this {isFile ? "file" : "object"} holds no personal data.</p>
          )}
          {actionError && <p role="alert" className="inline-error">{actionError}</p>}
          {rejecting && (
            <RejectForm key={elementId(rejecting)} row={rejecting} onCancel={() => setRejecting(null)}
                        onSubmit={(reason) => review(rejecting, "rejected", reason, "Marked not sensitive.")} />
          )}
        </>
      )}
      {byName.length > 0 && (
        <p className="cell-sub">Column names suggest {byName.map((t) => t.name).join(", ")}. Values weren't read, so these aren't findings.</p>
      )}
      <p className="cell-sub inv-el-foot">
        {"Confirmed by a check: a checksum, a nearby label or a column header passed, not a pattern alone"}
        {object.regulations?.length ? ` · Candidate regulations: ${object.regulations.join(", ")} (without legal review)` : ""}
        {" · Last scan "}<LastScanned ms={object.newest_ms} />
      </p>
    </AccessibleDialog>
  );
}
