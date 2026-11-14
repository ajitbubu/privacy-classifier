/**
 * Redaction Style (RedactionStyle.dc.html) with design 1A and 7B: four styles
 * with examples from the catalog, a per-type override table, and "Start
 * Detection" — redaction itself happens later, after Preview and approval.
 *
 * The backend writes four fixed styles; the canvas's extra options (asterisk
 * length and character, bracket style, case, numbering, partial counts) are
 * not offered because nothing would honour them.
 */
import { ArrowLeft, Check, Play } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { Catalog, Style } from "../api/types";
import { useAnnounce } from "../components/Announcer";
import { Steps } from "../components/Steps";
import { errorCopy } from "../copy/errors";
import { Button, Select, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { usePoll } from "../hooks/usePoll";
import { clearSetup, loadSetup, saveSetup, scanConfig, type Setup } from "../setup";
import { exampleTypes, sample, STYLE_HOW, STYLE_NAMES } from "../styleSamples";

const STYLES: Style[] = ["blackout", "asterisks", "label", "partial"];

export function RedactionStyle() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const announce = useAnnounce();
  const catalog = usePoll(api.catalog, null);
  const scan = usePoll(() => api.getScan(id), null, [id]);
  const [setup, setSetup] = useState<Setup | null>(null);
  const [starting, setStarting] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    if (catalog.data && !setup) setSetup(loadSetup(id, catalog.data));
  }, [catalog.data, id, setup]);
  useEffect(() => { if (setup) saveSetup(id, setup); }, [id, setup]);

  const error = catalog.error ?? scan.error;
  if (error) return <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>;
  if (!catalog.data || !setup || !scan.data) return <p className="muted" aria-busy="true">Loading…</p>;
  if (scan.data.state !== "draft") {
    return <p role="alert">This scan has already started. <Link to={`/scans/${id}`}>See its progress</Link>.</p>;
  }

  async function start(catalogData: Catalog, current: Setup) {
    setStarting(true);
    setProblem(null);
    try {
      for (const [entity, style] of Object.entries(current.overrides)) {
        if (current.selected.includes(entity)) {
          await api.setTypeDecision(id, entity, { decision: "redact", style });
        }
      }
      await api.startScan(id, scanConfig(catalogData, current));
      clearSetup(id);
      announce("Detection started");
      navigate(`/scans/${id}`);
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setProblem(`${copy.title} ${copy.fix}`);
      setStarting(false);
    }
  }

  return <StyleForm catalog={catalog.data} setup={setup} starting={starting} problem={problem}
                    onChange={setSetup} onBack={() => navigate(`/scans/${id}/configure`)}
                    onStart={() => void start(catalog.data!, setup)} />;
}

export function StyleForm({ catalog, setup, starting, problem, onChange, onBack, onStart }: {
  catalog: Catalog; setup: Setup; starting: boolean; problem: string | null;
  onChange: (next: Setup) => void; onBack: () => void; onStart: () => void;
}) {
  const examples = exampleTypes(catalog.data_types, setup.selected);
  const selectedTypes = catalog.data_types.filter((t) => setup.selected.includes(t.id));
  const sentence = (style: Style) => examples.map((t) => sample(style, t)).join(", ");
  const overrideOptions = [{ value: "default", label: "Use default" },
                           ...STYLES.map((s) => ({ value: s, label: STYLE_NAMES[s] }))];
  const setOverride = (entity: string, value: string) => {
    const overrides = { ...setup.overrides };
    if (value === "default") delete overrides[entity];
    else overrides[entity] = value as Style;
    onChange({ ...setup, overrides });
  };

  const startButton = (
    <Button variant="default" size="xl" disabled={starting} onClick={onStart}>
      <Play aria-hidden="true" />{starting ? "Starting…" : "Start Detection"}
    </Button>
  );
  return (
    <>
      <header className="page-header">
        <div className="page-header-text">
          <nav aria-label="Breadcrumb" className="breadcrumb">
            <Link to="/scans">Scans</Link><span aria-hidden="true"> / </span>New Scan
          </nav>
          <h1 className="page-title">Redaction Style</h1>
          <p className="page-lede">Choose how found data is hidden in your redacted files. Detection
            runs first; you'll review the findings and approve before anything is redacted.</p>
        </div>
        {startButton}
      </header>

      <Steps current={3} />

      <section aria-labelledby="style-title" className="card section-pad">
        <div className="section-head">
          <h2 id="style-title" className="section-title">Default Style</h2>
          <p className="muted section-lede">Used for every data type unless you change it below.</p>
        </div>
        <div role="radiogroup" aria-labelledby="style-title" className="style-cards">
          {STYLES.map((s) => (
            <label key={s} className="scard">
              <input type="radio" name="style" className="sr-only" value={s}
                     checked={setup.style === s} onChange={() => onChange({ ...setup, style: s })} />
              <span className="scard-head">
                <span className="scard-name">{STYLE_NAMES[s]}</span>
                {setup.style === s && <Check aria-hidden="true" className="scard-check" />}
              </span>
              <span className="sample">{examples[0] ? sample(s, examples[0]) : ""}</span>
              <span className="muted" style={{ fontSize: 13 }}>{STYLE_HOW[s].short}</span>
            </label>
          ))}
        </div>
        <p className="muted" style={{ margin: 0 }}>{STYLE_HOW[setup.style].how}</p>
      </section>

      {examples.length > 0 && (
        <section aria-labelledby="compare-title" className="card section-pad">
          <div className="section-head">
            <h2 id="compare-title" className="section-title">How Each Style Looks</h2>
            <p className="muted section-lede">Built from masked examples of {examples.map((t) => t.name.toLowerCase()).join(", ")}.
              {setup.style === "partial" && " · marks a character that stays visible."}</p>
          </div>
          <dl className="compare">
            {STYLES.map((s) => (
              <div key={s} className={s === setup.style ? "compare-row compare-row--on" : "compare-row"}>
                <dt>{STYLE_NAMES[s]}{s === setup.style && <span className="sr-only"> (selected)</span>}</dt>
                <dd className="ex">{sentence(s)}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}

      <section aria-labelledby="ovr-title" className="card" style={{ padding: "20px 0 8px", display: "flex",
                                                                   flexDirection: "column", gap: 12 }}>
        <div className="section-head" style={{ padding: "0 20px" }}>
          <h2 id="ovr-title" className="section-title">Style by Data Type</h2>
          <p className="muted section-lede">Change the style for specific data types. You can still change
            any decision when you review the findings.</p>
        </div>
        <details className="ovr" open={Object.keys(setup.overrides).length > 0 || undefined}>
          <summary>
            {Object.keys(setup.overrides).length
              ? `${Object.keys(setup.overrides).length} of ${selectedTypes.length} data types use their own style`
              : `All ${selectedTypes.length} data types use the default style`}
            <span className="ovr-action">Change per type</span>
          </summary>
        <Table aria-label="Style by data type">
          <TableHeader>
            <TableRow>
              <TableHead style={{ paddingLeft: 20 }}>Data Type</TableHead>
              <TableHead>Style</TableHead>
              <TableHead style={{ paddingRight: 20 }}>Looks Like</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {selectedTypes.map((t) => {
              const value = setup.overrides[t.id] ?? "default";
              const effective = setup.overrides[t.id] ?? setup.style;
              return (
                <TableRow key={t.id}>
                  <TableCell style={{ paddingLeft: 20 }}>
                    <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
                      <span className={`sw sw-${t.category}`} aria-hidden="true" />{t.name}
                    </span>
                  </TableCell>
                  <TableCell>
                    <Select className="h44" size="lg" aria-label={`Style for ${t.name}`} value={value}
                            onValueChange={(v: string) => setOverride(t.id, v)} options={overrideOptions} />
                  </TableCell>
                  <TableCell className="ex" style={{ paddingRight: 20 }}>{sample(effective, t)}</TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
        </details>
      </section>

      <div className="card footer-bar">
        <Button variant="ghost" size="xl" onClick={onBack}><ArrowLeft aria-hidden="true" />Back to Configure</Button>
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 12 }}>
          {problem && <span role="alert" className="inline-error">{problem}</span>}
          {startButton}
        </div>
      </div>
    </>
  );
}
