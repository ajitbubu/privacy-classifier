/**
 * Configure Detection (Configure.dc.html) with design 4A, 7A, 7B, 7C:
 * packs are radio choices that replace the selection (Undo offered); any
 * change shows "<Pack> · Modified" with Reset to Pack; categories are flat
 * sections; examples come from the catalog; confidence is Strict / Balanced.
 * No saved policies: the backend has none yet.
 */
import { ArrowLeft, ArrowRight, Info, RotateCcw, Undo2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api } from "../api/client";
import type { Catalog } from "../api/types";
import { Steps } from "../components/Steps";
import { errorCopy } from "../copy/errors";
import { Button, Switch } from "../ds";
import { usePoll } from "../hooks/usePoll";
import { CATEGORY_SHORT, loadSetup, modification, packTypes, saveSetup, type Setup } from "../setup";

export const CONFIDENCE = [
  { id: "balanced", label: "Balanced", recommended: true,
    description: "Flags everything the scanner finds. You'll review more." },
  { id: "strict", label: "Strict", recommended: false,
    description: "Only flags findings confirmed by a checksum or a nearby label. Fewer to " +
                 "review, but some personal data may be missed." },
] as const;

export function Configure() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const catalog = usePoll(api.catalog, null);
  const scan = usePoll(() => api.getScan(id), null, [id]);
  const [setup, setSetup] = useState<Setup | null>(null);
  const [undo, setUndo] = useState<Setup | null>(null);

  useEffect(() => {
    if (catalog.data && !setup) setSetup(loadSetup(id, catalog.data));
  }, [catalog.data, id, setup]);
  useEffect(() => { if (setup) saveSetup(id, setup); }, [id, setup]);

  const error = catalog.error ?? scan.error;
  if (error) return <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>;
  if (!catalog.data || !setup || !scan.data) return <p className="muted" aria-busy="true">Loading…</p>;
  if (scan.data.state !== "draft") {
    return (
      <p role="alert">This scan has already started. <Link to={`/scans/${id}`}>See its progress</Link>.</p>
    );
  }
  return <ConfigureForm catalog={catalog.data} setup={setup} files={scan.data.files_total}
                        undo={undo} onChange={(next, previous) => { setUndo(previous ?? null); setSetup(next); }}
                        onBack={() => navigate("/scans/new")}
                        onContinue={() => navigate(`/scans/${id}/style`)} />;
}

export function ConfigureForm({ catalog, setup, files, undo, onChange, onBack, onContinue }: {
  catalog: Catalog; setup: Setup; files: number; undo: Setup | null;
  onChange: (next: Setup, undoTo?: Setup) => void; onBack: () => void; onContinue: () => void;
}) {
  const chosen = useMemo(() => new Set(setup.selected), [setup.selected]);
  const { off, on } = modification(catalog, setup);
  const modified = off + on > 0;
  const packLabel = catalog.packs.find((p) => p.id === setup.pack)?.label ?? setup.pack;
  const groups = catalog.categories.map((c) => ({
    ...c, short: CATEGORY_SHORT[c.id] ?? c.name,
    types: catalog.data_types.filter((t) => t.category === c.id),
  })).filter((g) => g.types.length > 0);

  const set = (patch: Partial<Setup>) => onChange({ ...setup, ...patch });
  const toggle = (ids: string[], value: boolean) => {
    const next = new Set(chosen);
    for (const t of ids) { if (value) next.add(t); else next.delete(t); }
    set({ selected: catalog.data_types.map((t) => t.id).filter((t) => next.has(t)) });
  };
  const pickPack = (pack: string) => {
    if (pack === setup.pack && !modified) return;
    // Choosing a pack replaces the whole selection (7C); offer Undo if that
    // threw away changes.
    onChange({ ...setup, pack, selected: packTypes(catalog, pack) }, modified ? setup : undefined);
  };

  const summary = `${chosen.size} of ${catalog.data_types.length} data types on`;
  return (
    <>
      <header className="page-header">
        <div className="page-header-text">
          <nav aria-label="Breadcrumb" className="breadcrumb">
            <Link to="/scans">Scans</Link><span aria-hidden="true"> / </span>New Scan
          </nav>
          <h1 className="page-title">Configure Detection</h1>
          <p className="page-lede">Choose what sensitive data to look for in your {files}{" "}
            {files === 1 ? "file" : "files"}.</p>
        </div>
        <Button variant="default" size="xl" disabled={chosen.size === 0} onClick={onContinue}>
          Continue<ArrowRight aria-hidden="true" />
        </Button>
      </header>

      <Steps current={2} />

      <section aria-labelledby="start-title" className="card section-pad">
        <div className="section-head">
          <h2 id="start-title" className="section-title">Choose a Starting Point</h2>
          <p className="muted section-lede">Pick a regulation pack. You can change any data type below.</p>
        </div>
        <div role="radiogroup" aria-labelledby="start-title" className="pack-list">
          {catalog.packs.map((p) => (
            <label key={p.id} className="pack">
              {/* click, not change: choosing the already-selected pack must still
                  reset a modified selection, and change doesn't fire for it. */}
              <input type="radio" name="pack" className="sr-only" value={p.id}
                     checked={setup.pack === p.id} onChange={() => undefined}
                     onClick={() => pickPack(p.id)} />
              <span className="pack-name">{p.label}</span>
              <span className="pack-count">{p.data_type_ids.length} types</span>
            </label>
          ))}
        </div>
        <p className="muted notice"><Info aria-hidden="true" />{catalog.notice}</p>
        {modified && <p className="muted" style={{ margin: 0, fontSize: 13 }}>Choosing a pack replaces your current selection.</p>}
      </section>

      <div role="status" aria-live="polite" className="card status-row">
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "8px 16px" }}>
          <strong>{packLabel}{modified && " · Modified"}</strong>
          <span>{summary}</span>
          <span className="chips">
            {groups.map((g) => {
              const count = g.types.filter((t) => chosen.has(t.id)).length;
              return count > 0 && (
                <span key={g.id} className="chip"><span className={`sw sw-${g.id}`} aria-hidden="true" />{g.short} {count}</span>
              );
            })}
          </span>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          {undo && (
            <Button variant="outline" className="h44" onClick={() => onChange(undo)}>
              <Undo2 aria-hidden="true" />Undo
            </Button>
          )}
          {modified && (
            <Button variant="outline" className="h44" onClick={() => pickPack(setup.pack)}>
              <RotateCcw aria-hidden="true" />Reset to Pack
            </Button>
          )}
        </div>
      </div>

      <section aria-labelledby="types-title" className="card section-pad">
        <h2 id="types-title" className="section-title">Data Types</h2>
        {groups.map((g) => {
          const ids = g.types.map((t) => t.id);
          const count = ids.filter((t) => chosen.has(t)).length;
          return (
            <section key={g.id} aria-labelledby={`grp-${g.id}`} className="cat">
              <div className="cat-head">
                <span className={`cat-chip sw-${g.id}`} aria-hidden="true" />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <h3 id={`grp-${g.id}`} className="cat-title">{g.name} <span className="muted">({g.short})</span></h3>
                  <span className="muted" style={{ fontSize: 13 }}>{count} of {ids.length} on</span>
                </div>
                <label className="all-switch">
                  <Switch checked={count === ids.length} onCheckedChange={(v: boolean) => toggle(ids, v)}
                          aria-label={`Turn on all ${g.name} data types`} />
                  All {g.short}
                </label>
              </div>
              <div className="trows">
                {g.types.map((t) => (
                  <div key={t.id} className="trow">
                    <Switch checked={chosen.has(t.id)} onCheckedChange={(v: boolean) => toggle([t.id], v)}
                            aria-label={t.name} />
                    <span className="trow-text">
                      <span className="trow-name">{t.name}</span>
                      <span className="muted">{t.description}</span>
                      <span className="muted trow-ex">Example: <span className="ex">{t.masked_example}</span></span>
                    </span>
                  </div>
                ))}
              </div>
            </section>
          );
        })}
      </section>

      <section aria-labelledby="conf-title" className="card section-pad">
        <div className="section-head">
          <h2 id="conf-title" className="section-title">How Sure Should We Be?</h2>
          <p className="muted section-lede">This sets how much evidence we need before we flag something.</p>
        </div>
        <div role="radiogroup" aria-labelledby="conf-title" className="seg seg--wide">
          {CONFIDENCE.map((c) => (
            <label key={c.id}>
              <input type="radio" name="confidence" className="sr-only" value={c.id}
                     checked={setup.mode === c.id} onChange={() => set({ mode: c.id })} />
              {c.label}{c.recommended && " (recommended)"}
            </label>
          ))}
        </div>
        <p className="muted" style={{ margin: 0 }} id="conf-hint">
          {CONFIDENCE.find((c) => c.id === setup.mode)!.description}
        </p>
      </section>

      <div className="card footer-bar">
        <Button variant="ghost" size="xl" onClick={onBack}><ArrowLeft aria-hidden="true" />Back to Upload</Button>
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 12 }}>
          {chosen.size === 0 && <span className="inline-error" role="alert">Turn on at least one data type.</span>}
          <Button variant="default" size="xl" disabled={chosen.size === 0} onClick={onContinue}>Continue</Button>
        </div>
      </div>
    </>
  );
}
