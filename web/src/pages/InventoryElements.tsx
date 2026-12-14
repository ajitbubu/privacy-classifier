/**
 * One data object's elements (web W115, the Data Ecosystem redesign's elements dialog; web W121,
 * the element review): its columns or field paths with their data types (a file's data types), as
 * Detected / Identified / Confirmed / Tagged. Confirmed means a check passed (a checksum, a nearby
 * label, a column header...) or a reviewer confirmed it; a reviewer's Not Sensitive marks every
 * value of the element and outranks a check. A tag is the policy file's action for a confirmed
 * element (PII_POLICY_PATH): with no file there are no tags, and the figure says so. Counts,
 * paths and type names only; never a value.
 *
 * Laid out as the user's 08d (web W133): the status on the title's line, each figure with what it
 * counts and how far it falls from the one before it in the same unit (Confirmed and Tagged are
 * elements, as Identified is; Detected counts values, so no drop is made up between them), a
 * banner when confirmed elements have no tag because no policy file can be used (Open Policies),
 * and the elements with their data type label, category and values as a bar. Its Summary and
 * Detailed Report (web W134) are in the footer.
 */
import { FileText, Info, Table2 } from "lucide-react";
import { type FormEvent, useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { ElementRow, InventoryCoverage, InventoryRisk, InventoryType, ObjectElements,
  SapReadDetails } from "../api/types";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useAnnounce } from "../components/Announcer";
import { ReportLinks } from "../components/ObjectActions";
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

/** What a figure counts, on hover and keyboard focus; the label reads it out too. */
function InfoTip({ label, text }: { label: string; text: string }) {
  return (
    <button type="button" className="inv-el-info" data-tip={text} aria-label={`About ${label}: ${text}`}>
      <Info aria-hidden="true" />
    </button>
  );
}
/** How far a figure falls from the one before it, both counting elements. */
function drop(n: number, of: number, from: string): string {
  return n >= of ? `All ${from}` : `\u2212${format(of - n)} from ${from}`;
}

function TaggedFigure({ data }: { data: ObjectElements }) {
  if (data.policy.status === "set") {
    const tagged = data.figures.tagged ?? 0;
    return <><Figure n={tagged} />
      <span className={`inv-el-fig-sub${tagged < data.figures.confirmed ? " inv-el-fig-sub--warn" : ""}`}>
        {data.figures.confirmed ? drop(tagged, data.figures.confirmed, "confirmed") : "None confirmed yet"}</span></>;
  }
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
  sap_read?: SapReadDetails | null;
}

/** Confirmed elements with no tag because no policy file can be used: tags come only from it
 *  (web W121), so the way on is the Policies page. Nothing else depends on a tag. */
function UntaggedBanner({ data }: { data: ObjectElements }) {
  const n = data.figures.confirmed;
  if (data.policy.status === "set" || n === 0) return null;
  return (
    <div className="inv-el-banner" role="note">
      <p><strong>{format(n)} confirmed {n === 1 ? "element has" : "elements have"} no tag yet.</strong>{" "}
        {data.policy.status === "not_set"
          ? "A tag is the policy file's action for a data type, and no policy file is set."
          : `A tag is the policy file's action for a data type, and the policy file can't be used (${data.policy.code}).`}</p>
      <Button as={Link} to="/policies" variant="outline" size="sm">Open Policies</Button>
    </div>
  );
}

/** A value count with a bar against the element holding most. */
function Values({ n, most }: { n: number; most: number }) {
  return (
    <span className="inv-el-values">
      <span className="num">{format(n)}</span>
      <span className="es-bar" aria-hidden="true"><span style={{ width: most ? `${(n * 100) / most}%` : 0 }} /></span>
    </span>
  );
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
  const most = data ? Math.max(0, ...data.elements.map((e) => e.values)) : 0;
  const found = data ? data.elements.filter((e) => e.values > 0).length : 0;
  return (
    <AccessibleDialog open onClose={onClose} title={object.name} icon={isFile ? <FileText aria-hidden="true" /> : <Table2 aria-hidden="true" />}
      badge={<DiscoveryStatus coverage={object.coverage} />}
      className="inv-el-dialog"
      description={<span className="inv-el-sub"><span>{facts}</span><RiskCell risk={object.risk} /></span>}
      footer={<>
        <ReportLinks system={system} objectKey={object.key} />
        {to && object.needs_action > 0 && <Button as={Link} to={to} variant="outline">Review in Findings</Button>}
        <Button variant="default" data-autofocus onClick={onClose}>Close</Button>
      </>}>
      {error && !data && <p role="alert" className="inline-error">{errorCopy(error.code).title} {errorCopy(error.code).fix}</p>}
      {!data && !error && <p className="muted" aria-busy="true">Loading the elements…</p>}
      {object.sap_read?.contract_version && (
        <p className="cell-sub" role="note">
          SAP connector contract v{object.sap_read.contract_version} produced this read plan.
        </p>
      )}
      {object.sap_read?.consistency === "best_effort" && (
        <p className="cell-sub" role="note">
          This SAP read spans requests without a shared source snapshot. Changes during the scan may
          be missed, so coverage stays partial and earlier findings remain unverified.
        </p>
      )}
      {object.sap_read?.checkpoint_available && (
        <p className="cell-sub" role="note">
          An encrypted resume checkpoint is stored for this SAP object. The provider cursor is not
          shown here.
        </p>
      )}
      {object.sap_read?.resumable && object.sap_read.resume_key_required &&
        !object.sap_read.checkpoint_available && object.sap_read.consistency === "best_effort" && (
        <p className="cell-sub" role="note">
          Resuming this SAP read requires a configured checkpoint key; no checkpoint is currently
          stored for this object.
        </p>
      )}
      {(object.sap_read?.records_without_identity ?? 0) > 0 && (
        <p className="cell-sub" role="note">
          {format(object.sap_read?.records_without_identity ?? 0)} records could not be linked to a
          stable source key.
        </p>
      )}
      {data && f && (
        <>
          <dl className="inv-el-figures">
            <div><dt>Detected<InfoTip label="Detected" text="Values found and still standing" /></dt><Figure n={f.detected} />
              <span className="inv-el-fig-sub">Values found</span></div>
            <div><dt>Identified<InfoTip label="Identified" text={isFile ? "Data types found in the file" : "Columns or fields with a data type found"} /></dt>
              <Figure n={f.identified} />
              <span className="inv-el-fig-sub">{f.rejected > 0 ? `${format(f.rejected)} marked not sensitive` : isFile ? "Data types" : "Columns or fields"}</span></div>
            <div><dt>Confirmed<InfoTip label="Confirmed" text="A check passed (a checksum, a nearby label, a column header) or a reviewer confirmed it" /></dt>
              <Figure n={f.confirmed} />
              <span className="inv-el-fig-sub">{f.identified ? drop(f.confirmed, f.identified, "identified") : "None identified"}</span>
              {f.confirmed > 0 && <span className="inv-el-fig-sub">{format(f.confirmed_by_check)} by a check · {format(f.confirmed_by_reviewer)} by a reviewer</span>}</div>
            <div><dt>Tagged<InfoTip label="Tagged" text="Confirmed elements with an action from the policy file" /></dt><TaggedFigure data={data} /></div>
          </dl>
          <UntaggedBanner data={data} />
          <h3 className="inv-el-heading">Elements</h3>

          {data.elements.length > 0 ? (
            <div className="inv-el-table">
              <table aria-label={`Elements in ${object.name}`}>
                <thead><tr>
                  <th scope="col">{isFile ? "Data type" : "Column or field"}</th><th scope="col">Category</th>
                  <th scope="col" className="num">Values</th><th scope="col">Confirmed</th><th scope="col">Tag</th>
                </tr></thead>
                <tbody>
                  {data.elements.map((e) => (
                    <tr key={elementId(e)}>
                      <td>{e.path && <Path path={e.path} />}
                        <span className="inv-el-type"><code title="The detector's label">{e.entity}</code><span>{e.name}</span></span>
                        {e.unverified && <span className="cell-sub"> · not seen in the latest read</span>}</td>
                      <td><span className={`cchip cchip--sm cchip--${e.category}`}>{categoryShort(e.category)}</span></td>
                      <td className="num"><Values n={e.values} most={most} /></td>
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
          {data.elements.length > 0 && (
            <p className="cell-sub inv-el-count">{format(found)} {found === 1 ? "element" : "elements"} found
              {f.rejected > 0 ? ` · ${format(f.rejected)} marked not sensitive` : ""}</p>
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
