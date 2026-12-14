/**
 * A source scan's Configure Detection and Scan steps (web W113; the canvas's 4-step new scan, from
 * Choose Data's source mode). Step 3, Redaction Style, is not used: a source scan finds and
 * reports; it never writes to the source, and redacted copies are made of uploaded files only.
 *
 * Configure: what to look for. A regulation pack switches its data types on (all of them at
 * first); any can be switched off. Findings of the types left out are kept as the last scan found
 * them, never marked gone (store.record_asset looked_for). Custom data types and the strictness
 * level belong to upload scans; a source is scanned with the scanner's own detectors.
 *
 * Scan: what this scan does, in words, then Start Scan (an administrator's): the choices go with
 * the request (POST .../scan with jobs.ScanOptions) and the run is followed on Running Scans. The
 * choices arrive in the router's state; without them (a reload) the page goes back to Choose Data.
 */
import { ArrowLeft, ArrowRight, ChevronDown, Play, ShieldCheck } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { ScanChoices } from "../api/types";
import { useAnnounce } from "../components/Announcer";
import { PageHeader } from "../components/PageHeader";
import { kindName, type SourcePick } from "../components/SourceMode";
import { Steps } from "../components/Steps";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Select, Switch } from "../ds";
import { usePoll } from "../hooks/usePoll";
import { RoleBanner, useCan } from "../session/SessionGate";
import { EVERYTHING, packTypes } from "../setup";

const SKIPPED = { step: 3, why: "Not used for a source scan" };

export function SourceScan() {
  const pick = useLocation().state as SourcePick | null;
  const navigate = useNavigate();
  const announce = useAnnounce();
  const admin = useCan()("admin");
  const catalog = usePoll(api.catalog, null);
  const [step, setStep] = useState<2 | 4>(2);
  const [pack, setPack] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string> | null>(null);
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  const [starting, setStarting] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  // Built-in types only: a custom type's pattern is an upload scan's
  const types = useMemo(() => (catalog.data?.data_types ?? []).filter((t) => !t.custom_type_id), [catalog.data]);
  const builtIn = useMemo(() => new Set(types.map((t) => t.id)), [types]);
  if (!pick) return <Navigate replace to="/scans/new" />;
  if (catalog.error) return <p role="alert" className="inline-error">{errorCopy(catalog.error.code).title}</p>;
  if (!catalog.data) return <p className="muted" aria-busy="true">Loading…</p>;
  const cat = catalog.data;
  const packId = pack ?? (cat.packs.some((p) => p.id === EVERYTHING) ? EVERYTHING : cat.packs[0]?.id ?? "");
  const chosen = selected ?? new Set(packTypes(cat, packId).filter((t) => builtIn.has(t)));
  const everything = chosen.size === builtIn.size;
  const packLabel = cat.packs.find((p) => p.id === packId)?.label ?? packId;
  const back = `/scans/new?source=${encodeURIComponent(pick.source)}`;
  const hrefs = [back, () => setStep(2), undefined, undefined];
  const name = (id: string) => types.find((t) => t.id === id)?.name ?? id;

  function toggle(ids: string[], on: boolean) {
    const next = new Set(chosen);
    for (const id of ids) { if (on) next.add(id); else next.delete(id); }
    setSelected(next);
  }

  const choices: ScanChoices = {
    ...(pick.objects ? { objects: pick.objects } : {}),
    ...(pick.fullRead ? { full_read: true } : {}),
    ...(pick.files !== null ? { files: pick.files } : {}),
    ...(everything ? {} : { data_types: [...chosen].sort() }),
  };

  async function start() {
    if (!pick) return;
    setStarting(true);
    setProblem(null);
    try {
      await (pick.folder ? api.scanFolderSource(pick.source, choices) : api.scanSavedSource(pick.source, choices));
      announce(`Scan of ${pick.source} requested.`);
      navigate("/scans");
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setProblem(`${copy.title} ${copy.fix}`.trim());
      setStarting(false);
    }
  }

  const crumbs = (
    <nav aria-label="Breadcrumb" className="breadcrumb">
      <Link to="/scans">Scans</Link><span aria-hidden="true"> · </span>
      <Link to={back}>New Scan</Link><span aria-hidden="true"> · </span>{pick.source}
    </nav>
  );

  if (step === 4) {
    const objects = pick.objects ? `${pick.objects.length.toLocaleString()} of ${pick.listed.toLocaleString()} chosen`
      : pick.listed ? `All ${pick.listed.toLocaleString()}` : "Everything its settings include";
    return (
      <>
        <PageHeader title="Scan" crumbs={crumbs}
          meta={`Check what this scan of ${pick.source} does, then start it.`}
          actions={<Button variant="default" size="xl" disabled={!admin || starting} onClick={() => void start()}>
            <Play aria-hidden="true" />{starting ? "Asking…" : "Start Scan"}</Button>} />
        <Steps current={4} skipped={SKIPPED} hrefs={hrefs} />
        {!admin && <RoleBanner need="admin" what="Starting a source scan" />}
        <section aria-labelledby="sum-title" className="card section-pad">
          <h2 id="sum-title" className="section-title">This Scan</h2>
          <dl className="ss-summary">
            <div><dt>Source</dt><dd>{pick.source} · {kindName(pick.kind)}</dd></div>
            <div><dt>What is read</dt><dd>{objects}</dd></div>
            <div><dt>Unchanged since the last scan</dt><dd>{pick.fullRead ? "Read again" : "Skipped where the source can tell"}</dd></div>
            {pick.files !== null && <div><dt>Attached files</dt><dd>{pick.files ? "Included" : "Left out"}</dd></div>}
            <div><dt>Looking for</dt><dd>{everything ? `Every data type (${builtIn.size})`
              : `${chosen.size} data types: ${[...chosen].map(name).sort().join(", ")}`}</dd></div>
          </dl>
          {!everything && <p className="muted" style={{ margin: 0 }}>What the last scan found of the other data types is
            kept as it was; this scan doesn't look at it.</p>}
          {pick.objects && <p className="muted" style={{ margin: 0 }}>The objects not chosen keep what their last scan
            found, and are read again by the next scan of everything.</p>}
          <p className="muted" style={{ margin: 0 }}>We only read. Nothing in {pick.source} is changed.</p>
        </section>
        <div className="card footer-bar">
          <Button variant="outline" size="xl" onClick={() => setStep(2)}><ArrowLeft aria-hidden="true" />Back</Button>
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 12 }}>
            {problem && <span role="alert" className="inline-error">{problem}</span>}
            <Button variant="default" size="xl" disabled={!admin || starting} onClick={() => void start()}>
              <Play aria-hidden="true" />{starting ? "Asking…" : "Start Scan"}</Button>
          </div>
        </div>
      </>
    );
  }

  return (
    <>
      <PageHeader title="Configure Detection" crumbs={crumbs}
        meta={`Choose what to look for in ${pick.source}.`}
        actions={<Button variant="default" size="xl" disabled={chosen.size === 0} onClick={() => setStep(4)}>
          Continue to Scan<ArrowRight aria-hidden="true" /></Button>} />
      <Steps current={2} skipped={SKIPPED} hrefs={hrefs} />

      <section aria-labelledby="look-title" className="card section-pad ss-look">
        <div className="section-head">
          <h2 id="look-title" className="section-title">What to Look For</h2>
          <p className="muted section-lede">Pick a regulation pack, then switch off any data type you don't need this time.</p>
        </div>
        <div className="cf-start"><label className="cf-start-field"><span className="field-label">Regulation pack</span>
          <Select size="lg" aria-label="Regulation pack" value={packId}
                  options={cat.packs.map((p) => ({ value: p.id, label: `${p.label} (${p.data_type_ids.length} types)` }))}
                  onValueChange={(v: string) => { setPack(v); setSelected(new Set(packTypes(cat, v).filter((t) => builtIn.has(t)))); }} /></label></div>
        <p className="pack-desc"><ShieldCheck aria-hidden="true" />
          <span><strong>{packLabel}</strong> · {chosen.size} of {builtIn.size} data types on. Findings of the types left
            off stay as the last scan found them.</span></p>
        <ul className="ss-cats" aria-label="Data types by category">
          {cat.categories.map((c) => {
            const ids = types.filter((t) => t.category === c.id).map((t) => t.id);
            if (!ids.length) return null;
            const on = ids.filter((id) => chosen.has(id)).length;
            const isOpen = open.has(c.id);
            return (
              <li key={c.id} className="ss-cat">
                <div className="ss-cat-head">
                  <button type="button" className="ss-cat-toggle" aria-expanded={isOpen}
                          onClick={() => setOpen((all) => { const n = new Set(all); if (isOpen) n.delete(c.id); else n.add(c.id); return n; })}>
                    <ChevronDown aria-hidden="true" /><span className="cell-strong">{c.name}</span>
                    <Badge variant="secondary">{on} of {ids.length}</Badge>
                  </button>
                  <Switch checked={on === ids.length} aria-label={`All of ${c.name}`}
                          onCheckedChange={(v: boolean) => toggle(ids, v)} />
                </div>
                {isOpen && (
                  <ul className="ss-types">
                    {ids.map((id) => (
                      <li key={id}><label className="ss-type">
                        <span>{name(id)}</span>
                        <Switch checked={chosen.has(id)} aria-label={name(id)} onCheckedChange={(v: boolean) => toggle([id], v)} />
                      </label></li>
                    ))}
                  </ul>
                )}
              </li>
            );
          })}
        </ul>
        <p className="muted" style={{ margin: 0 }}>Custom data types and the strictness level are for uploaded files: a
          source is scanned with the scanner's own detectors.</p>
      </section>

      <div className="card footer-bar">
        <Button variant="outline" size="xl" onClick={() => navigate(back)}><ArrowLeft aria-hidden="true" />Back</Button>
        <span className="muted">{chosen.size === 0 ? "Switch on at least one data type." : "Next, check the scan and start it."}</span>
        <Button variant="default" size="xl" disabled={chosen.size === 0} onClick={() => setStep(4)}>
          Continue to Scan<ArrowRight aria-hidden="true" /></Button>
      </div>
    </>
  );
}
