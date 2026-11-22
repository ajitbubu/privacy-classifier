/**
 * Policies (canvas "AI Data Discovery", 05 Policies; web W27 part): the regulation packs
 * this release has and the policies people saved from Configure Detection, what each looks
 * for, and which categories each pack covers.
 *
 * A pack names data types; it does not establish that a regulation applies (catalog notice).
 * Only built packs are listed (web K12). One reviewer approves each redaction job (web K14).
 * Not here yet: editing and versioning a policy, and a policy per source (after web W23).
 */
import { Copy, Plus, ScanSearch } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { Catalog, OverviewCategory, Policy, Style } from "../api/types";
import { CATEGORY_LABELS } from "../categories";
import { useAnnounce } from "../components/Announcer";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { formatDate } from "../format";
import { usePoll } from "../hooks/usePoll";
import { RoleBanner, useCan } from "../session/SessionGate";
import { sample, STYLE_NAMES } from "../styleSamples";

/** One row of the list: a built pack or a saved policy, in the same shape. */
export interface PolicyRow {
  id: string; name: string; kind: "pack" | "saved"; about: string; dataTypes: string[];
  mode: "strict" | "balanced" | null; style: Style | null; by: string | null; when: number | null;
  saved?: Policy;
}

export function policyRows(catalog: Catalog, saved: Policy[]): PolicyRow[] {
  const packs = catalog.packs.filter((p) => p.id !== "EVERYTHING").map((p): PolicyRow => ({
    id: `pack:${p.id}`, name: p.label, kind: "pack", dataTypes: p.data_type_ids, mode: null, style: null,
    by: null, when: null,
    about: `The data types this release maps to ${p.label}. ${catalog.notice}`,
  }));
  const own = saved.map((p): PolicyRow => ({
    id: `saved:${p.id}`, name: p.name, kind: "saved", dataTypes: p.data_types, mode: p.mode, style: p.style,
    by: p.created_by, when: p.created_ms, saved: p,
    about: `Saved from Configure Detection${p.pack && p.pack !== "EVERYTHING" ? `, starting from ${catalog.packs.find((k) => k.id === p.pack)?.label ?? p.pack}` : ""}.`,
  }));
  return [...packs, ...own];
}

/** Data types per category: [category, ids] in catalog category order. */
export function byCategory(catalog: Catalog, ids: string[]): [OverviewCategory, string[]][] {
  const wanted = new Set(ids);
  const order = [...catalog.categories.map((c) => c.id), "custom"] as OverviewCategory[];
  return order.map((c) => [c, catalog.data_types.filter((t) => t.category === c && wanted.has(t.id)).map((t) => t.id)] as
    [OverviewCategory, string[]]).filter(([, list]) => list.length > 0);
}

function Detail({ row, catalog, onDuplicated }: { row: PolicyRow; catalog: Catalog; onDuplicated: () => void }) {
  const canSave = useCan()("admin");
  const canScan = useCan()("reviewer");
  const announce = useAnnounce();
  const [error, setError] = useState<string | null>(null);
  const types = new Map(catalog.data_types.map((t) => [t.id, t]));
  const first = types.get(row.dataTypes[0]);
  async function duplicate() {
    const p = row.saved!;
    try {
      await api.savePolicy({ name: `Copy of ${p.name}`.slice(0, 100), pack: p.pack, data_types: p.data_types,
                             mode: p.mode, style: p.style, style_options: p.style_options, overrides: p.overrides });
      announce(`Saved Copy of ${p.name}.`);
      onDuplicated();
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setError(`${copy.title} ${copy.fix}`);
    }
  }
  return (
    <aside className="card fd-detail" aria-labelledby="pol-title">
      <div className="fd-head">
        <span className="cell-sub">{row.kind === "pack" ? "Regulation pack" : "Your policy"}</span>
        <h2 id="pol-title" className="fd-shape">{row.name}</h2>
        <p className="cell-sub pol-about">{row.about}</p>
      </div>
      <div>
        <span className="field-label">Data types it looks for · {row.dataTypes.length}</span>
        <ul className="pol-cats">
          {byCategory(catalog, row.dataTypes).map(([category, ids]) => (
            <li key={category}>
              <span className={`cchip cchip--${category}`}><span className="cchip-dot" aria-hidden="true" />{CATEGORY_LABELS[category]} · {ids.length}</span>
              <span className="cell-sub">{ids.slice(0, 4).map((id) => types.get(id)?.name ?? id).join(", ")}{ids.length > 4 ? `, and ${ids.length - 4} more` : ""}</span>
            </li>
          ))}
        </ul>
      </div>
      <dl className="fd-facts">
        <dt>Match level</dt><dd>{row.mode ? (row.mode === "strict" ? "Strict" : "Balanced") : "Chosen when a scan starts (Balanced by default)"}</dd>
        <dt>Mask with</dt>
        <dd>{row.style ? <>{STYLE_NAMES[row.style]}{first && <span className="cell-sub mono"> · e.g. {sample(row.style, first, row.saved?.style_options)}</span>}</>
          : "Chosen in each redaction job"}</dd>
        <dt>Approval</dt><dd>One reviewer approves each redaction job</dd>
        <dt>Applies to</dt><dd>The scans started with it</dd>
        {row.when && <><dt>Saved</dt><dd>{formatDate(row.when)} by {row.by}</dd></>}
      </dl>
      <div className="fd-actions">
        {canScan && <Button variant="default" size="xl" as={Link} to="/scans/new"><ScanSearch aria-hidden="true" />Scan With a Policy</Button>}
        {row.kind === "saved" && canSave && (
          <Button variant="outline" size="xl" onClick={() => void duplicate()}><Copy aria-hidden="true" />Duplicate</Button>
        )}
      </div>
      {row.kind === "saved" && <p className="cell-sub">Choose it under Saved Policies in Configure Detection.</p>}
      {error && <p role="alert" className="inline-error">{error}</p>}
    </aside>
  );
}

export function Policies() {
  const catalog = usePoll(api.catalog, null);
  const saved = usePoll(api.policies, null);
  const [selected, setSelected] = useState<string | null>(null);
  const rows = catalog.data && saved.data ? policyRows(catalog.data, saved.data.policies) : [];
  const current = rows.find((r) => r.id === selected) ?? rows[0];
  const packs = catalog.data?.packs.filter((p) => p.id !== "EVERYTHING") ?? [];
  const categories = catalog.data ? catalog.data.categories : [];
  const total = (c: string) => catalog.data?.data_types.filter((t) => t.category === c).length ?? 0;
  const failed = catalog.error ?? saved.error;
  // Saving a policy is an admin's write (POST /v1/policies); it starts in Configure Detection.
  const canCreate = useCan()("admin");

  return (
    <>
      <header className="page-header">
        <div className="page-header-text">
          <h1 className="page-title">Policies</h1>
          <p className="page-lede">Each policy sets what to look for, how sure a match must be, and how to mask it. Packs come with the product; your own are saved from Configure Detection.</p>
        </div>
        {canCreate ? (
          <Button variant="default" size="xl" as={Link} to="/scans/new"><Plus aria-hidden="true" />Create Policy</Button>
        ) : (
          <Button variant="default" size="xl" disabled><Plus aria-hidden="true" />Create Policy</Button>
        )}
      </header>

      <RoleBanner need="admin" what="Saving or duplicating a policy" />
      {failed && !rows.length && <p role="alert" className="inline-error">{errorCopy(failed.code).title}</p>}

      <div className="fd-split">
        <section aria-labelledby="pol-list" className="card fd-list" aria-busy={!rows.length}>
          <div className="section-bar section-pad-x">
            <div>
              <h2 id="pol-list" className="section-title">Your Policies</h2>
              <p className="page-lede">{packs.length} regulation packs and {saved.data?.policies.length ?? 0} of your own. Select one to see what it looks for.</p>
            </div>
          </div>
          <div className="table-scroll">
            <Table aria-label="Policies">
              <TableHeader>
                <TableRow>
                  <TableHead className="cell-first">Policy</TableHead>
                  <TableHead className="num">Looks For</TableHead>
                  <TableHead className="cell-last">Match and Mask</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((r) => (
                  <TableRow key={r.id} className={current?.id === r.id ? "fd-row--current" : undefined}>
                    <TableCell className="cell-first">
                      <button type="button" className="fd-row-btn" aria-current={current?.id === r.id || undefined}
                              onClick={() => setSelected(r.id)}>
                        <span className="cell-strong">{r.name}</span>
                        <span className="cell-sub">{r.kind === "pack" ? "Regulation pack" : `Saved by ${r.by}`}</span>
                      </button>
                    </TableCell>
                    <TableCell className="num">{r.dataTypes.length} data types</TableCell>
                    <TableCell className="cell-last">
                      {r.mode ? `${r.mode === "strict" ? "Strict" : "Balanced"} · ${r.style ? STYLE_NAMES[r.style] : ""}`
                        : <span className="cell-sub">Chosen per scan</span>}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </section>
        {current && catalog.data && (
          <Detail key={current.id} row={current} catalog={catalog.data} onDuplicated={() => void saved.refresh()} />
        )}
      </div>

      <section aria-labelledby="matrix-title" className="card ov-table-card">
        <div className="section-bar section-pad-x">
          <div>
            <h2 id="matrix-title" className="section-title">What Each Pack Looks For</h2>
            <p className="page-lede">How many of each category's data types a pack switches on. A pack names data types; it doesn't establish that the regulation applies to your files.</p>
          </div>
        </div>
        <div className="table-scroll">
          <Table aria-label="Data types per pack and category">
            <TableHeader>
              <TableRow>
                <TableHead className="cell-first">Pack</TableHead>
                {categories.map((c) => <TableHead key={c.id} className="num">{CATEGORY_LABELS[c.id as OverviewCategory] ?? c.name}</TableHead>)}
              </TableRow>
            </TableHeader>
            <TableBody>
              {packs.map((p) => (
                <TableRow key={p.id}>
                  <TableCell className="cell-first cell-strong">{p.label}</TableCell>
                  {categories.map((c) => {
                    const ids = new Set(p.data_type_ids);
                    const n = catalog.data!.data_types.filter((t) => t.category === c.id && ids.has(t.id)).length;
                    return (
                      <TableCell key={c.id} className="num">
                        {n ? <Badge variant={n === total(c.id) ? "default" : "outline"}>{n} of {total(c.id)}</Badge>
                          : <span className="cell-sub"><span aria-hidden="true">—</span><span className="sr-only">none</span></span>}
                      </TableCell>
                    );
                  })}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </section>
    </>
  );
}
