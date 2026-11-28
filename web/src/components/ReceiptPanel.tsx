/**
 * A redacted copy's verification receipt (web W55, redesign E2): what was approved, what was
 * written, what the re-scan of the copy found, who approved it and when, and the versions that did
 * the detection and the verification. Never a value (counts, data types, places and codes only).
 *
 * Reviewers and admins only, as the API requires; it is fetched once when opened, and each fetch
 * (and each PDF download) is recorded by the API as receipt_viewed. The JSON download is the
 * answer already fetched, so it makes no second request. A verified copy's wording says what the
 * re-scan found, never that the copy is clean or safe (CLAUDE.md, K10).
 */
import { Download } from "lucide-react";
import { useEffect, useState } from "react";

import { api, ApiError } from "../api/client";
import type { Receipt, ReceiptVersions } from "../api/types";
import { errorCopy } from "../copy/errors";
import { Button } from "../ds";
import { formatDateTime } from "../format";
import { AccessibleDialog } from "./AccessibleDialog";

const VERSION_NAMES: [keyof ReceiptVersions, string][] = [
  ["policy_version", "Policy"], ["model_reference", "Model"],
  ["normalization_version", "Normalization"], ["extraction_version", "Extraction"],
];

function versions(v: ReceiptVersions | null): string {
  const parts = v ? VERSION_NAMES.filter(([key]) => v[key] != null).map(([key, name]) => `${name} ${v[key]}`) : [];
  return parts.length ? parts.join(" · ") : "Not recorded";
}

function saveJson(receipt: Receipt) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(receipt, null, 2)], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = `receipt-${receipt.file.name}.json`;
  a.click();
  URL.revokeObjectURL(url);
}

export function ReceiptPanel({ scanId, fileId, fileName, onClose }: {
  scanId: string; fileId: string; fileName: string; onClose: () => void;
}) {
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api.receipt(scanId, fileId).then(
      (r) => { if (live) setReceipt(r); },
      (e: unknown) => { if (live) setProblem(errorCopy(e instanceof ApiError ? e.code : "unknown").title); });
    return () => { live = false; };
  }, [scanId, fileId]);
  const run = receipt?.run;
  return (
    <AccessibleDialog open drawer onClose={onClose} title="Verification Receipt" description={fileName}
      footer={<>
        <Button variant="outline" data-autofocus onClick={onClose}>Close</Button>
        {receipt && <Button variant="outline" onClick={() => saveJson(receipt)}>
          <Download aria-hidden="true" />Download JSON</Button>}
        {receipt && <Button variant="outline" as="a" href={api.receiptPdfUrl(scanId, fileId)} download>
          <Download aria-hidden="true" />Download PDF</Button>}
      </>}>
      {problem && <p role="alert" className="inline-error">{problem}</p>}
      {!receipt && !problem && <p className="muted" aria-busy="true">Loading the receipt…</p>}
      {receipt && run && (
        <div className="receipt">
          <p className={`receipt-statement receipt-statement--${receipt.status}`}>{receipt.statement}</p>
          <dl className="dr-facts">
            {receipt.reason && <><dt>Reason</dt><dd>{receipt.reason}</dd></>}
            <dt>Approved</dt><dd>by {run.approved_by}, {formatDateTime(run.approved_ms)}</dd>
            <dt>Finished</dt><dd>{run.finished_ms ? formatDateTime(run.finished_ms) : "Not yet"}</dd>
            <dt>Detection</dt><dd>{versions(receipt.versions.detection)}</dd>
            <dt>Verification</dt><dd>{versions(receipt.versions.verification)}</dd>
            {receipt.files_deleted && <><dt>Files</dt><dd>Deleted; this receipt was kept</dd></>}
          </dl>
          <section aria-labelledby="receipt-counts">
            <h3 id="receipt-counts" className="section-title">
              {receipt.counts_kind === "written" ? "Written, by Data Type" : "Approved for Redaction, by Data Type"}</h3>
            {receipt.counts === null ? <p className="muted">Counts not recorded (this copy was written before receipts kept them).</p>
              : receipt.counts.length === 0 ? <p className="muted">None.</p> : (
              <table className="receipt-table">
                <thead><tr><th scope="col">Data type</th><th scope="col" className="num">Values</th></tr></thead>
                <tbody>{receipt.counts.map((c) => (
                  <tr key={c.entity}><td>{c.name}</td><td className="num">{c.count}</td></tr>))}</tbody>
              </table>
            )}
          </section>
          {receipt.leftovers.length > 0 && (
            <section aria-labelledby="receipt-left">
              <h3 id="receipt-left" className="section-title">Left After Verification</h3>
              <table className="receipt-table">
                <thead><tr><th scope="col">What</th><th scope="col">Data type</th><th scope="col">Place</th>
                  <th scope="col" className="num">Times</th></tr></thead>
                <tbody>{receipt.leftovers.map((r, i) => (
                  <tr key={i}><td>{r.label}</td><td>{r.name ?? "—"}</td><td>{r.place ?? "More places"}</td>
                    <td className="num">{r.count}</td></tr>))}</tbody>
              </table>
            </section>
          )}
          <p className="muted receipt-note">Values are never shown on a receipt. A re-scan can miss values, as
            detection can; this receipt does not make the copy compliant, anonymous or safe to share.</p>
        </div>
      )}
    </AccessibleDialog>
  );
}
