/**
 * Policies (canvas "AI Data Discovery", 05 Policies; web W27 part): the regulation packs
 * this release has and the policies people saved from Configure Detection, what each looks
 * for, and which categories each pack covers.
 *
 * A pack names data types; it does not establish that a regulation applies (catalog notice).
 * Only built packs are listed (web K12). One reviewer approves each redaction job (web K14).
 * Not here yet: editing and versioning a policy, and a policy per source (after web W23).
 */
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { Catalog, OverviewCategory, Policy, Style } from "../api/types";
import { CATEGORY_LABELS, CATEGORY_SHORT } from "../categories";
import { useAnnounce } from "../components/Announcer";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Select, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { formatDate } from "../format";
import { usePoll } from "../hooks/usePoll";
import { RoleBanner, useCan } from "../session/SessionGate";
import { DEFAULT_STYLE_OPTIONS, sample, STYLE_NAMES } from "../styleSamples";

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

function Detail({ row, catalog, usedIn, onDuplicated }: {
  row: PolicyRow; catalog: Catalog; usedIn: number | null; onDuplicated: () => void;
}) {
  const canSave = useCan()("admin");
  const canScan = useCan()("reviewer");
  const announce = useAnnounce();
  const [error, setError] = useState<string | null>(null);
  const types = new Map(catalog.data_types.map((t) => [t.id, t]));
  const first = types.get(row.dataTypes[0]);
  const total = (c: string) => catalog.data_types.filter((t) => t.category === c).length;
  async function duplicate() {
    // A pack copies with Configure Detection's defaults (Balanced, Label); a saved policy copies as it is.
    const p = row.saved ?? { name: row.name, pack: row.id.replace(/^pack:/, ""), data_types: row.dataTypes,
                             mode: "balanced" as const, style: "label" as const, style_options: DEFAULT_STYLE_OPTIONS, overrides: {} };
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
      <div className="pol-head">
        <div className="fd-head">
          <span className="cell-sub">{row.kind === "pack" ? "Regulation pack" : "Your policy"}</span>
          <h2 id="pol-title" className="fd-shape">{row.name}</h2>
        </div>
        <Badge variant="success">Active</Badge>
      </div>
      <p className="pol-about">{row.about}</p>
      <div>
        <span className="pol-label">Data types it looks for · {row.dataTypes.length} on</span>
        <ul className="pol-cats">
          {byCategory(catalog, row.dataTypes).map(([category, ids]) => (
            <li key={category}>
              <span className={`cchip cchip--${category}`}><span className="cchip-dot" aria-hidden="true" />{CATEGORY_SHORT[category]}</span>
              <span className="pol-examples" title={ids.map((id) => types.get(id)?.name ?? id).join(", ")}>
                {ids.map((id) => types.get(id)?.name ?? id).join(", ")}
              </span>
              <span className="num pol-count">{ids.length} of {total(category)}</span>
            </li>
          ))}
        </ul>
      </div>
      <dl className="fd-facts pol-facts">
        <dt>Match level</dt><dd>{row.mode ? (row.mode === "strict" ? "Strict" : "Balanced") : "Chosen when a scan starts (Balanced by default)"}</dd>
        <dt>Mask with</dt>
        <dd>{row.style ? <>{STYLE_NAMES[row.style]}{first && <span className="cell-sub mono"> · e.g. {sample(row.style, first, row.saved?.style_options)}</span>}</>
          : "Chosen in each redaction job"}</dd>
        <dt>Approval</dt><dd>One reviewer approves each redaction job</dd>
        <dt>Used by</dt><dd>Chosen when each scan starts{usedIn !== null ? ` · used in ${usedIn} ${usedIn === 1 ? "scan" : "scans"}` : ""}</dd>
        {row.when && <><dt>Saved</dt><dd>{formatDate(row.when)} by {row.by}</dd></>}
      </dl>
      <div className="fd-actions">
        {canSave && <Button variant="default" onClick={() => void duplicate()}>Duplicate</Button>}
        {canScan && <Button variant="outline" as={Link} to="/scans/new">Scan With This Policy</Button>}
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
  const scans = usePoll(api.listScans, null);
  const [show, setShow] = useState<"all" | "pack" | "saved">("all");
  // Used in: upload scans started with a pack. A scan records its pack, not a saved policy's id.
  const usedIn = (r: PolicyRow): number | null => {
    if (r.kind !== "pack" || !scans.data) return null;
    const id = r.id.replace(/^pack:/, "");
    return scans.data.scans.filter((x) => x.state !== "draft" && x.config?.pack === id).length;
  };
  const listed = rows.filter((r) => show === "all" || r.kind === show);

  return (
    <>
      <header className="page-header">
        <div className="page-header-text">
          <h1 className="page-title">Policies</h1>
          <p className="page-lede">Each policy sets what to look for, how sure a match must be, and how to mask it. Packs come with the product; your own are saved from Configure Detection.</p>
        </div>
      </header>

      <RoleBanner need="admin" what="Saving or duplicating a policy" />
      {failed && !rows.length && <p role="alert" className="inline-error">{errorCopy(failed.code).title}</p>}

      <div className="fd-split">
        <section aria-labelledby="pol-list" className="card fd-list pol-list" aria-busy={!rows.length}>
          <div className="section-bar section-bar--center section-pad-x">
            <div>
              <h2 id="pol-list" className="section-title">Your Policies</h2>
              <p className="pol-note">{packs.length} regulation packs and {saved.data?.policies.length ?? 0} of your own. Select one to see its rules, or duplicate it to make your own copy.</p>
            </div>
            <Select size="lg" aria-label="Show" value={show} onValueChange={(v: string) => setShow(v as typeof show)}
                    options={[{ value: "all", label: "All policies" }, { value: "pack", label: "Regulation packs" },
                              { value: "saved", label: "Your policies" }]} />
          </div>
          <div className="table-scroll">
            <Table aria-label="Policies">
              <TableHeader>
                <TableRow>
                  <TableHead className="cell-first">Policy</TableHead>
                  <TableHead>Looks For</TableHead>
                  <TableHead>Match and Mask</TableHead>
                  <TableHead className="cell-last">Used In</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {listed.map((r) => {
                  const n = usedIn(r);
                  return (
                    <TableRow key={r.id} className={current?.id === r.id ? "fd-row--current pol-row" : "pol-row"}
                              onClick={() => setSelected(r.id)}>
                      <TableCell className="cell-first">
                        <button type="button" className="fd-row-btn" aria-current={current?.id === r.id || undefined}
                                onClick={() => setSelected(r.id)}>
                          <span className="cell-strong">{r.name}</span>
                          <span className="cell-sub">{r.kind === "pack" ? "Regulation pack" : `Saved by ${r.by}`}</span>
                        </button>
                      </TableCell>
                      <TableCell>
                        <span className="cell-stack">
                          <span>{r.dataTypes.length} data types</span>
                          {catalog.data && (
                            <span className="regs pol-chips">
                              {byCategory(catalog.data, r.dataTypes).map(([c, ids]) => (
                                <span key={c} className={`cchip cchip--${c} cchip--sm`}>{CATEGORY_SHORT[c]} {ids.length}</span>
                              ))}
                            </span>
                          )}
                        </span>
                      </TableCell>
                      <TableCell>
                        {r.mode ? `${r.mode === "strict" ? "Strict" : "Balanced"} · ${r.style ? STYLE_NAMES[r.style] : ""}`
                          : <span className="cell-sub">Chosen per scan</span>}
                      </TableCell>
                      <TableCell className="cell-last">{n === null ? <span className="cell-sub">—</span> : `${n} ${n === 1 ? "scan" : "scans"}`}</TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
        </section>
        {current && catalog.data && (
          <Detail key={current.id} row={current} catalog={catalog.data} usedIn={usedIn(current)}
                  onDuplicated={() => void saved.refresh()} />
        )}
      </div>

      <section aria-labelledby="matrix-title" className="card ov-table-card">
        <div className="section-bar section-pad-x">
          <div>
            <h2 id="matrix-title" className="section-title">What Each Pack Looks For</h2>
            <p className="page-lede">How many of each category's data types a pack switches on. A pack names data types; it doesn't establish that the regulation applies to your files.</p>
          </div>
          <span className="cell-sub">Bold · all of the category&nbsp;&nbsp;·&nbsp;&nbsp;— none</span>
        </div>
        <div className="table-scroll">
          <Table aria-label="Data types per pack and category">
            <TableHeader>
              <TableRow>
                <TableHead className="cell-first">Pack</TableHead>
                {categories.map((c) => (
                  <TableHead key={c.id}>
                    <span className={`cchip cchip--${c.id}`} title={CATEGORY_LABELS[c.id as OverviewCategory] ?? c.name}>
                      <span className="cchip-dot" aria-hidden="true" />{CATEGORY_SHORT[c.id as OverviewCategory] ?? c.name}
                    </span>
                  </TableHead>
                ))}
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
                      <TableCell key={c.id} className="num pol-cell">
                        {n ? <span className={n === total(c.id) ? "cell-strong" : "muted"}>{n} of {total(c.id)}</span>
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
