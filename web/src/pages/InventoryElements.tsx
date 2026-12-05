/**
 * One data object's data types (web W115, the Data Ecosystem redesign's elements dialog): what
 * its latest read found, as counts per data type with its category, and where to act on them.
 *
 * The design's Detected / Identified / Confirmed / Tagged figures and its Tag Confirmed Elements
 * step have no definition or data behind them in this app, so they are left out: the figures
 * here are the ones the inventory keeps (findings standing, those needing action, data types).
 * Counts and type names only; never a value.
 */
import { FileText, Table2 } from "lucide-react";
import { Link } from "react-router-dom";

import type { InventoryCoverage, InventoryRisk, InventoryType } from "../api/types";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { Button } from "../ds";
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

export interface ElementsObject {
  name: string; object_type: string; coverage: InventoryCoverage; types: InventoryType[];
  needs_action: number; risk: InventoryRisk; records: number | null; messages: number | null;
  size_bytes: number | null; newest_ms: number | null; regulations?: string[];
}

export function ElementsDialog({ object, system, sourceId, onClose }: {
  object: ElementsObject; system: string; sourceId: string | null; onClose: () => void;
}) {
  const found = object.types.filter((t) => !t.from_column_names);
  const byName = object.types.filter((t) => t.from_column_names);
  const standing = found.reduce((n, t) => n + t.count, 0);
  const most = Math.max(1, ...found.map((t) => t.count));
  const records = object.records ?? object.messages;
  const facts = [system, TYPE_LABEL[object.object_type] ?? object.object_type,
    records != null ? `${format(records)} ${recordsNoun(object.object_type).toLowerCase()}` : sizeText(object.size_bytes)]
    .filter((f) => f && f !== "—").join(" · ");
  const to = findingsLink(sourceId);

  return (
    <AccessibleDialog open onClose={onClose} title={object.name} icon={object.object_type === "file" ? <FileText aria-hidden="true" /> : <Table2 aria-hidden="true" />}
      description={<span className="inv-el-sub"><DiscoveryStatus coverage={object.coverage} /><span>{facts}</span></span>}
      footer={<>
        {to && object.needs_action > 0 && <Button as={Link} to={to} variant="outline">Review in Findings</Button>}
        <Button variant="default" data-autofocus onClick={onClose}>Close</Button>
      </>}>
      <dl className="inv-el-figures">
        <div><dt>Data types</dt><Figure n={found.length} /></div>
        <div><dt>Findings</dt><Figure n={standing} /></div>
        <div><dt title="Findings nobody has marked not sensitive">Need action</dt><Figure n={object.needs_action} /></div>
        <div><dt>Risk</dt><dd><RiskCell risk={object.risk} /></dd></div>
      </dl>

      {found.length > 0 ? (
        <div className="inv-el-table">
          <table aria-label={`Data types in ${object.name}`}>
            <thead><tr><th scope="col">Data type</th><th scope="col">Category</th><th scope="col" className="num">Findings</th>
              <th scope="col"><span className="sr-only">Share</span></th></tr></thead>
            <tbody>
              {found.map((t) => (
                <tr key={t.entity}>
                  <td><span className="inv-el-type"><span>{t.name}</span><code>{t.entity}</code></span>
                    {t.unverified && <span className="cell-sub"> · not seen in the latest read</span>}</td>
                  <td><span className={`cchip cchip--sm cchip--${t.category}`}>{categoryShort(t.category)}</span></td>
                  <td className="num">{format(t.count)}</td>
                  <td><span className="inv-bar-host" data-tip={`${t.name}: ${format(t.count)} ${t.count === 1 ? "finding" : "findings"}`}>
                    <span className="inv-bar" aria-hidden="true"><span style={{ width: `${(t.count * 100) / most}%` }} /></span></span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="muted">No data types found in what was read. That doesn't mean this {object.object_type === "file" ? "file" : "object"} holds no personal data.</p>
      )}
      {byName.length > 0 && (
        <p className="cell-sub">Column names suggest {byName.map((t) => t.name).join(", ")}. Values weren't read, so these aren't findings.</p>
      )}
      <p className="cell-sub inv-el-foot">
        {found.length === 1 ? "1 data type found" : `${format(found.length)} data types found`}
        {object.regulations?.length ? ` · Candidate regulations: ${object.regulations.join(", ")} (without legal review)` : ""}
        {" · Last scan "}<LastScanned ms={object.newest_ms} />
      </p>
    </AccessibleDialog>
  );
}
