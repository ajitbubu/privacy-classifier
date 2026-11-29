/**
 * Redaction Style (RedactionStyle.dc.html) with ui design 1A and 7B: the styles
 * the server can write (gap T26b adds Generalize, Pseudonymize and Hash)
 * with examples from the catalog and a per-type override table.
 *
 * web W32 (K19): detection and redaction are separate. This is the first step
 * of a finished scan's redaction job: the style is saved with the scan, then
 * Review and Approve (Preview) shows exactly what will be written.
 *
 * Style Options (PRD X3, X5, X7): asterisk character and length, label
 * brackets and case, partial-mask count and side. One set per scan; every
 * example on the page is built with them (X8).
 * A data type's label can have its own text (X4), in the Style by Data Type
 * table. Labels can be numbered per value (X6): the same value has the same
 * number everywhere in the scan, so a reader can still follow who is who.
 * web W9: only the options of the styles in use are shown (the default and any per-type style);
 * a live example beside them shows before and after, and how each style looks; a fixed-length
 * mask is 8 characters (K17).
 * web W54 (redesign R3): Label and Black Out (and Pseudonymize and Tokenize when the server can
 * write them) are on the main path; the other styles, the options, label text and styles by data
 * type are under Advanced, open when the scan's style or per-type styles live there.
 */
import { ArrowLeft, ArrowRight, Check } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { Catalog, Scan, Style, StyleOptions } from "../api/types";
import { useAnnounce } from "../components/Announcer";
import { PageHeader } from "../components/PageHeader";
import { Steps } from "../components/Steps";
import { errorCopy } from "../copy/errors";
import { Button, Input, Select, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { usePoll } from "../hooks/usePoll";
import { RoleBanner, useCan } from "../session/SessionGate";
import { packTypes, sentOptions, type Setup, typeStyles } from "../setup";
import { availableStyles, cleanLabelText, DEFAULT_STYLE_OPTIONS, exampleTypes, sample, STYLE_HOW,
         STYLE_NAMES } from "../styleSamples";

/** The job starts from the style the scan carries (the default, or a policy's), for the
 *  data types the scan found: those are the only ones the job can redact. */
export function setupFromScan(catalog: Catalog, scan: Scan, found?: string[]): Setup {
  const config = scan.config;
  const pack = config.pack ?? catalog.packs[0]?.id ?? "";
  const selected = found?.length ? found : config.data_types ?? packTypes(catalog, pack);
  // The job's per-type styles so far (review of PR #9: they were not shown, then kept).
  const overrides = Object.fromEntries(Object.entries(config.type_styles ?? {})
    .filter(([entity]) => selected.includes(entity))) as Record<string, Style>;
  return { pack, selected, mode: config.mode ?? "balanced",
           style: config.style ?? "label", overrides,
           options: { ...DEFAULT_STYLE_OPTIONS, ...config.style_options } };
}

/** web W54 (redesign R3): the styles on the main path; the rest are under Advanced. */
const MAIN_STYLES: Style[] = ["label", "blackout", "pseudonymize", "tokenize"];

/** Whether the setup already uses something that lives under Advanced, so it starts open. */
function usesAdvanced(setup: Setup): boolean {
  const o = setup.options, d = DEFAULT_STYLE_OPTIONS;
  return !MAIN_STYLES.includes(setup.style) || Object.keys(setup.overrides).length > 0
    || Object.keys(o.label_text).length > 0 || o.label_numbered !== d.label_numbered
    || o.label_brackets !== d.label_brackets || o.label_case !== d.label_case;
}

// PRD X1, X8: default style and live example
export function RedactionStyle() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const announce = useAnnounce();
  const can = useCan();
  const catalog = usePoll(api.catalog, null);
  const scan = usePoll(() => api.getScan(id), null, [id]);
  const results = usePoll(() => api.results(id), null, [id]);
  // gap T26b: hash and pseudonymize only where the server has their key.
  const limits = usePoll(api.limits, null);
  const [setup, setSetup] = useState<Setup | null>(null);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    if (catalog.data && scan.data && results.data && !setup) {
      const found = results.data.by_type.filter((t) => t.detected > 0).map((t) => t.entity);
      setSetup(setupFromScan(catalog.data, scan.data, found));
    }
  }, [catalog.data, scan.data, results.data, setup]);

  const error = catalog.error ?? scan.error ?? results.error;
  if (error) return <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>;
  if (!catalog.data || !scan.data || !setup) return <p className="muted" aria-busy="true">Loading…</p>;
  const finished = ["completed", "stopped"].includes(scan.data.state) && scan.data.files_state === "present";
  if (!finished) {
    return <p role="alert">A redaction job starts once detection has finished and the files are still
      kept. <Link to={`/scans/${id}`}>See the scan</Link>.</p>;
  }

  async function save(current: Setup) {
    setSaving(true);
    setProblem(null);
    try {
      // One call: the style, its options and each type's style, stored together. A type's
      // style never redacts a kept or needs-review finding (review of PR #9).
      await api.setRedactionStyle(id, current.style, sentOptions(current), typeStyles(current));
      announce("Redaction style saved");
      navigate(`/scans/${id}/preview`);
    } catch (caught) {
      const code = caught instanceof ApiError ? caught.code : "unexpected_error";
      const copy = errorCopy(code);
      setProblem(code === "named_actor_required" ? "This needs your own sign-in, not a shared key."
                                                 : `${copy.title} ${copy.fix}`.trim());
      setSaving(false);
    }
  }

  return <StyleForm catalog={catalog.data} setup={setup} starting={saving} problem={problem} scanId={id}
                    scanName={scan.data.name} canSave={can("reviewer")}
                    styles={availableStyles(limits.data)}
                    onChange={setSetup} onBack={() => navigate(`/scans/${id}/results`)}
                    onStart={() => void save(setup)} />;
}

export function StyleForm({ catalog, setup, starting, problem, onChange, onBack, onStart,
                           styles = availableStyles(null), scanId, scanName = "Scan", canSave = true }: {
  catalog: Catalog; setup: Setup; starting: boolean; problem: string | null; styles?: Style[];
  scanId?: string; scanName?: string; canSave?: boolean;
  onChange: (next: Setup) => void; onBack: () => void; onStart: () => void;
}) {
  const examples = exampleTypes(catalog.data_types, setup.selected);
  const [advancedOpen, setAdvancedOpen] = useState(() => usesAdvanced(setup));
  const mainStyles = styles.filter((s) => MAIN_STYLES.includes(s));
  const moreStyles = styles.filter((s) => !MAIN_STYLES.includes(s));
  const styleCard = (s: Style) => (
    <label key={s} className="scard">
      <input type="radio" name="style" className="sr-only" value={s}
             checked={setup.style === s} onChange={() => onChange({ ...setup, style: s })} />
      <span className="scard-head">
        <span className="scard-name">{STYLE_NAMES[s]}</span>
        {setup.style === s && <Check aria-hidden="true" className="scard-check" />}
      </span>
      <span className="sample">{examples[0] ? sample(s, examples[0], options) : ""}</span>
      <span className="muted" style={{ fontSize: 13 }}>{STYLE_HOW[s].short}</span>
    </label>
  );
  const selectedTypes = catalog.data_types.filter((t) => setup.selected.includes(t.id));
  const options = setup.options;
  const setOption = <K extends keyof StyleOptions>(key: K, value: StyleOptions[K]) =>
    onChange({ ...setup, options: { ...options, [key]: value } });
  const setLabelText = (entity: string, text: string) => {
    const label_text = { ...options.label_text };
    const cleaned = cleanLabelText(text);
    if (cleaned === "") delete label_text[entity];
    else label_text[entity] = cleaned;
    setOption("label_text", label_text);
  };
  const ownLabels = selectedTypes.filter((t) => options.label_text[t.id]).length;
  const sentence = (style: Style) => examples.map((t) => sample(style, t, options)).join(", ");
  const overrideOptions = [{ value: "default", label: "Use default" },
                           ...styles.map((s) => ({ value: s, label: STYLE_NAMES[s] }))];
  // PRD X2: per-type override
  const setOverride = (entity: string, value: string) => {
    const overrides = { ...setup.overrides };
    if (value === "default") delete overrides[entity];
    else overrides[entity] = value as Style;
    onChange({ ...setup, overrides });
  };

  // web W9: the options of the styles in use, the default first
  const inUse = [setup.style, ...Object.values(setup.overrides)];
  const withOptions = (["asterisks", "label", "partial"] as Style[])
    .filter((style) => inUse.includes(style))
    .sort((a, b) => Number(b === setup.style) - Number(a === setup.style));
  const optionsTitle = withOptions.length === 1 ? `${STYLE_NAMES[withOptions[0]]} Options` : "Style Options";

  const startButton = (
    <Button variant="default" size="xl" disabled={starting || !canSave} onClick={onStart}>
      {starting ? "Saving…" : "Continue to Review"}<ArrowRight aria-hidden="true" />
    </Button>
  );
  return (
    <>
      <PageHeader
        crumbs={<nav aria-label="Breadcrumb" className="breadcrumb">
          <Link to="/scans">Discovery Scans</Link><span aria-hidden="true"> / </span>
          {scanId ? <Link to={`/scans/${scanId}/results`}>{scanName}</Link> : scanName}
          <span aria-hidden="true"> / </span>Redaction Job
        </nav>}
        title="Redaction Style"
        meta="Nothing is redacted until you review the findings and approve."
        actions={startButton} />

      <Steps current={1} scanId={scanId} flow="redaction" />
      {!canSave && <RoleBanner need="reviewer" what="Choosing the redaction style" />}

      <div className="style-layout">
      <div className="style-main">
      <section aria-labelledby="style-title" className="card section-pad">
        <div className="section-head">
          <h2 id="style-title" className="section-title">Default Style</h2>
          <p className="muted section-lede">Used for every data type unless you change it below.</p>
        </div>
        <div role="radiogroup" aria-labelledby="style-title" className="style-cards">
          {mainStyles.map(styleCard)}
        </div>
        <p className="muted" style={{ margin: 0 }}>{STYLE_HOW[setup.style].how}</p>
      </section>

      </div>

      {/* web W9: before and after, live, and every style side by side */}
      {examples.length > 0 && (
        <aside aria-labelledby="live-title" className="card section-pad live-example">
          <div className="live-head">
            <h2 id="live-title" className="section-title">Live Example</h2>
            <span className="style-badge">{STYLE_NAMES[setup.style]}</span>
          </div>
          <div className="live-pair">
            <span className="muted live-label">Before</span>
            <span className="ex">{examples.map((t) => t.masked_example).join(", ")}</span>
            <span className="muted live-label">After</span>
            <span className="ex" aria-live="polite">{sentence(setup.style)}</span>
          </div>
          <section aria-labelledby="compare-title" className="live-compare">
            <h3 id="compare-title" className="cat-title">How Each Style Looks</h3>
            <dl className="compare">
              {styles.map((s) => (
                <div key={s} className={s === setup.style ? "compare-row compare-row--on" : "compare-row"}>
                  <dt>{STYLE_NAMES[s]}{s === setup.style && <span className="sr-only"> (selected)</span>}</dt>
                  <dd className="ex">{sentence(s)}</dd>
                </div>
              ))}
            </dl>
          </section>
          <p className="muted" style={{ margin: 0, fontSize: 13 }}>
            Built from masked examples of {examples.map((t) => t.name.toLowerCase()).join(", ")}: your
            files are not shown here.{setup.style === "partial" && " · marks a character that stays visible."}</p>
        </aside>
      )}
      </div>

      {/* web W54 (redesign R3): what no regulation requires stays here, folded; open when the
          scan's style, options or per-type styles already live here, so no choice is hidden. */}
      <details className="card advanced" open={advancedOpen}
               onToggle={(e) => setAdvancedOpen((e.currentTarget as HTMLDetailsElement).open)}>
        <summary className="advanced-summary"><span className="advanced-title">Advanced</span>
          <span className="muted">More styles, style options, label text, styles by data type</span></summary>
        {moreStyles.length > 0 && (
          <section aria-labelledby="more-title" className="adv-section">
            <div className="section-head">
              <h3 id="more-title" className="section-title">More Styles</h3>
            </div>
            <div role="radiogroup" aria-labelledby="more-title" className="style-cards">
              {moreStyles.map(styleCard)}
            </div>
          </section>
        )}
        <section aria-labelledby="opt-title" className="adv-section">
          <div className="section-head">
            <h3 id="opt-title" className="section-title">{optionsTitle}</h3>
            <p className="muted section-lede">
              {withOptions.length
                ? "These apply wherever the style is used in this redaction job. The live example updates as you change them."
                : `${STYLE_NAMES[setup.style]} has no options.`}
            </p>
          </div>
          {withOptions.length > 0 && (
          <div className="style-opts">
            {withOptions.includes("asterisks") && (
            <fieldset>
              <legend>Asterisks</legend>
              <label>Character
                <Select className="h44" size="lg" aria-label="Asterisk character" value={options.asterisk_char}
                        onValueChange={(v: string) => setOption("asterisk_char", v as StyleOptions["asterisk_char"])}
                        options={[{ value: "*", label: "* (asterisk)" }, { value: "X", label: "X" },
                                  { value: "#", label: "# (hash)" }]} /></label>
              <label>Length
                <Select className="h44" size="lg" aria-label="Asterisk length"
                        value={options.asterisk_fixed ? "fixed" : "same"}
                        onValueChange={(v: string) => setOption("asterisk_fixed", v === "fixed")}
                        options={[{ value: "same", label: "Same as the value" },
                                  { value: "fixed", label: "Fixed (8 characters)" }]} /></label>
              <p className="muted">A fixed length doesn't reveal how long the value was.</p>
            </fieldset>
            )}
            {withOptions.includes("label") && (
            <fieldset>
              <legend>Label</legend>
              <label>Brackets
                <Select className="h44" size="lg" aria-label="Label brackets" value={options.label_brackets}
                        onValueChange={(v: string) => setOption("label_brackets", v as StyleOptions["label_brackets"])}
                        options={[{ value: "square", label: "[ ]" }, { value: "angle", label: "< >" },
                                  { value: "curly", label: "{{ }}" }]} /></label>
              <label>Case
                <Select className="h44" size="lg" aria-label="Label case" value={options.label_case}
                        onValueChange={(v: string) => setOption("label_case", v as StyleOptions["label_case"])}
                        options={[{ value: "upper", label: "UPPER CASE" },
                                  { value: "title", label: "Title Case" }]} /></label>
              <label>Numbering
                <Select className="h44" size="lg" aria-label="Label numbering"
                        value={options.label_numbered ? "numbered" : "none"}
                        onValueChange={(v: string) => setOption("label_numbered", v === "numbered")}
                        options={[{ value: "none", label: "No numbers" },
                                  { value: "numbered", label: "Number each value" }]} /></label>
              <p className="muted">Numbered: the same value gets the same number everywhere in the
                scan, so a reader can still follow who is who.</p>
            </fieldset>
            )}
            {withOptions.includes("partial") && (
            <fieldset>
              <legend>Partial Mask</legend>
              <label>Characters kept
                <Select className="h44" size="lg" aria-label="Characters kept" value={String(options.partial_keep)}
                        onValueChange={(v: string) => setOption("partial_keep", Number(v))}
                        options={[1, 2, 3, 4, 5, 6].map((n) => ({ value: String(n), label: String(n) }))} /></label>
              <label>Kept at
                <Select className="h44" size="lg" aria-label="Kept at" value={options.partial_side}
                        onValueChange={(v: string) => setOption("partial_side", v as StyleOptions["partial_side"])}
                        options={[{ value: "end", label: "The end" }, { value: "start", label: "The start" }]} /></label>
              <p className="muted">Kept only when at least as many characters are masked.</p>
            </fieldset>
            )}
          </div>
          )}
        </section>
        <section aria-labelledby="ovr-title" className="adv-section adv-section--table">
          <div className="section-head" style={{ padding: "0 18px" }}>
            <h3 id="ovr-title" className="section-title">Style by Data Type</h3>
            <p className="muted section-lede">Change the style for specific data types, or the text of a
              type's label (letters, digits, spaces, _ and -). You can still change any decision when
              you review the findings.</p>
          </div>
          <details className="ovr" open={Object.keys(setup.overrides).length + ownLabels > 0 || undefined}>
            <summary>
              {Object.keys(setup.overrides).length
                ? `${Object.keys(setup.overrides).length} of ${selectedTypes.length} data types use their own style`
                : `All ${selectedTypes.length} data types use the default style`}
              {ownLabels > 0 && ` · ${ownLabels} with their own label text`}
              <span className="ovr-action">Change per type</span>
            </summary>
          <Table aria-label="Style by data type">
            <TableHeader>
              <TableRow>
                <TableHead style={{ paddingLeft: 20 }}>Data Type</TableHead>
                <TableHead>Style</TableHead>
                <TableHead>Label Text</TableHead>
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
                    <TableCell>
                      <Input className="h44" aria-label={`Label text for ${t.name}`} maxLength={40}
                             placeholder={t.label} value={options.label_text[t.id] ?? ""}
                             onChange={(event: { target: { value: string } }) => setLabelText(t.id, event.target.value)} />
                    </TableCell>
                    <TableCell className="ex" style={{ paddingRight: 20 }}>{sample(effective, t, options)}</TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
          </details>
        </section>
      </details>

      <div className="card footer-bar">
        <Button variant="ghost" size="xl" onClick={onBack}><ArrowLeft aria-hidden="true" />Back to Results</Button>
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 12 }}>
          {problem && <span role="alert" className="inline-error">{problem}</span>}
          {startButton}
        </div>
      </div>
    </>
  );
}
