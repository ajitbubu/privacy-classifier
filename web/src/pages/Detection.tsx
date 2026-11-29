/**
 * The Detection page (web W65, DESIGN.md "detection is a map"): where personal data lives across
 * the scheduled sources, from GET /v1/inventory's `estate` and its systems, so it counts exactly
 * as the Inventory does. Scheduled sources only: upload scans count items, sources count
 * values, and the two never share a figure (web K15); a link leads to Scans for uploads.
 *
 * Coverage stands next to every count: an unread object never passes for clean, and nothing
 * found is never "safe". Counts, data type names and masked system names only; never a value.
 */
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { InventoryCoverageClass, InventoryEstate, InventoryPage } from "../api/types";
import { PageHeader } from "../components/PageHeader";
import { errorCopy } from "../copy/errors";
import { Button, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { formatShortDateTime } from "../format";
import { usePoll } from "../hooks/usePoll";
import { useCan } from "../session/SessionGate";
import { CoverageTexture } from "../status/CoverageTexture";
import { NeedsAction } from "./Inventory";
import { counted, CoverageCell, kindOf, RiskCell } from "./inventoryParts";

const format = (n: number) => n.toLocaleString("en-US");
/** Systems shown on the map before "every system in the Inventory". */
export const TOP_SYSTEMS = 8;
/** The bar's order: read in full first, the least read last. */
const BAR_ORDER: InventoryCoverageClass[] = ["complete", "sampled", "partial", "failed", "metadata_only"];

export function Detection() {
  const canEdit = useCan()("admin");
  const { data, error, refresh } = usePoll(() => api.inventory({}), null, []);
  const [view, setView] = useState<InventoryPage | null>(null);
  useEffect(() => { if (data) setView(data); }, [data]);

  const estate = view?.estate;
  const newest = view?.range.newest_ms;
  return (
    <>
      <PageHeader title="Detection"
                  meta={["Scheduled sources", newest ? `newest scan ${formatShortDateTime(newest)}` : null]
                    .filter(Boolean).join(" · ")}
                  actions={<Button as={Link} variant="outline" to="/inventory">Open Data Catalog</Button>} />

      {error && (
        <div className="inline-error" role="alert">
          {errorCopy(error instanceof ApiError ? error.code : "unexpected_error").title}{" "}
          <Button variant="outline" size="sm" onClick={() => void refresh()}>Retry</Button>
        </div>
      )}
      {!view && !error && <div className="inv-skeleton-row" aria-busy="true" aria-label="Loading detection" />}

      {estate && estate.systems_scanned === 0 && (
        <div className="fd-empty">
          <p className="fd-empty-title">No source scanned yet</p>
          <p className="fd-empty-text">Nothing here doesn't mean you hold no personal data.</p>
          {canEdit ? <Button as={Link} to="/sources">Add a Source</Button>
            : <p className="fd-empty-text">Ask an admin to add one.</p>}
        </div>
      )}

      {view && estate && estate.systems_scanned > 0 && (
        <>
          <Figures estate={estate} />
          <CoverageBar estate={estate} />
          <div className="det-grid">
            <WhereItLives view={view} />
            <TypesFound estate={estate} />
          </div>
        </>
      )}
      <p className="cell-sub inv-footnote">
        Upload scans are counted apart, in <Link to="/scans">Discovery Scans</Link>. Zero findings never means a
        system holds no personal data.
      </p>
    </>
  );
}

function Figures({ estate }: { estate: InventoryEstate }) {
  return (
    <dl className="figures det-figures" aria-label="Key numbers">
      <div><dt>Systems scanned</dt><dd>{format(estate.systems_scanned)}</dd></div>
      <div><dt>Objects</dt><dd>{format(estate.objects)}</dd></div>
      <div>
        <dt>Not fully read</dt>
        <dd className="det-figure-textured"><CoverageTexture kind="partial" />{format(estate.not_fully_read)}</dd>
        <dd className="note cell-sub">systems with a failed, partial or column-names-only read</dd>
      </div>
      <div><dt>High risk</dt><dd className={estate.high_risk ? "det-figure-high" : undefined}>{format(estate.high_risk)}</dd></div>
    </dl>
  );
}

function CoverageBar({ estate }: { estate: InventoryEstate }) {
  const total = BAR_ORDER.reduce((sum, c) => sum + estate.coverage[c], 0);
  return (
    <section className="card det-section" aria-labelledby="det-coverage-title">
      <h2 className="section-title" id="det-coverage-title">Coverage across every system</h2>
      <p className="cell-sub">{counted(total, "object")}, by how much of each was read.</p>
      {total > 0 && (
        <div className="det-bar" aria-hidden="true">
          {BAR_ORDER.filter((c) => estate.coverage[c] > 0).map((c) => (
            <span key={c} className={`det-bar-seg cov--${c}`} style={{ flexGrow: estate.coverage[c] }} />
          ))}
        </div>
      )}
      <ul className="det-legend">
        {BAR_ORDER.map((c) => (
          <li key={c}><CoverageTexture kind={c} label /><span className="num">{format(estate.coverage[c])}</span></li>
        ))}
      </ul>
      {estate.none_listed > 0 && (
        <p className="cell-sub">{counted(estate.none_listed, "system")} listed nothing in their latest run: not read at all.</p>
      )}
    </section>
  );
}

function WhereItLives({ view }: { view: InventoryPage }) {
  const scanned = view.systems.filter((s) => s.state === "scanned");  // risk first, as the Inventory
  const shown = scanned.slice(0, TOP_SYSTEMS);
  return (
    <section className="card det-section" aria-labelledby="det-where-title">
      <h2 className="section-title" id="det-where-title">Where personal data lives</h2>
      <div className="table-scroll">
        <Table aria-labelledby="det-where-title">
          <TableHeader>
            <TableRow>
              <TableHead className="cell-first">System</TableHead>
              <TableHead>Risk</TableHead>
              <TableHead className="num">Needs action</TableHead>
              <TableHead className="cell-last">Coverage</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {shown.map((s) => (
              <TableRow key={s.name}>
                <TableCell className="cell-first">
                  <span className="cell-stack">
                    <Link to={`/inventory/sources/${encodeURIComponent(s.name)}`}>{s.name}</Link>
                    <span className="cell-sub">{kindOf(s.kind).name}</span>
                  </span>
                </TableCell>
                <TableCell><RiskCell risk={s.risk} /></TableCell>
                <TableCell className="num"><NeedsAction count={s.needs_action} sourceId={s.source_id} /></TableCell>
                <TableCell className="cell-last"><CoverageCell coverage={s.coverage} /></TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      {scanned.length > shown.length && (
        <p><Link to="/inventory">All {format(scanned.length)} systems in the Inventory</Link></p>
      )}
    </section>
  );
}

function TypesFound({ estate }: { estate: InventoryEstate }) {
  const most = Math.max(1, ...estate.types.map((t) => t.systems + t.column_name_systems));
  return (
    <section className="card det-section" aria-labelledby="det-types-title">
      <h2 className="section-title" id="det-types-title">Data types found</h2>
      <p className="cell-sub">Systems holding each type.</p>
      {estate.types.length === 0 ? (
        <p className="cell-sub">No data type found in what was read.</p>
      ) : (
        <ul className="det-types">
          {estate.types.map((t) => (
            <li key={t.entity}>
              <Link className={`cchip cchip--${t.category}`} to={`/inventory?type=${encodeURIComponent(t.entity)}`}>
                <span className="cchip-dot" aria-hidden="true" />{t.name}
              </Link>
              <span className="det-type-bar" aria-hidden="true">
                <span style={{ width: `${(100 * t.systems) / most}%` }} />
              </span>
              <span className="cell-sub num">
                {counted(t.systems, "system")}
                {t.column_name_systems > 0 && ` + ${format(t.column_name_systems)} by column name`}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

