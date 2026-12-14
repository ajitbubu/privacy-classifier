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
import { ArrowDown, ArrowLeft, ArrowRight, Info, Play } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { Catalog, Scan, Style, StyleOptions } from "../api/types";
import { useAnnounce } from "../components/Announcer";
import { PageHeader } from "../components/PageHeader";
import { Steps } from "../components/Steps";
import { StyleSamplePage } from "../components/StyleSamplePage";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Input, Select, Switch, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { usePoll } from "../hooks/usePoll";
import { RoleBanner, useCan } from "../session/SessionGate";
import { CATEGORY_SHORT, clearSetup, loadSetup, packTypes, saveSetup, scanConfig, sentOptions, type Setup,
         typeStyles } from "../setup";
import { useUploadsIfAny } from "../upload-queue/UploadQueue";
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
// web W72: the canvas's order (Black Out, Asterisks, Label, Partial Mask), then the others.
const ORDER: Style[] = ["blackout", "asterisks", "label", "partial"];
/** web W72: rows shown in Style by Data Type before Show All. */
const FIRST_ROWS = 7;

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

/** web W86 (the handoff's 4-step wizard): Redaction Style before the scan. The choices made on
 *  Configure Detection (kept per tab, setup.ts) get their style here, and Start Scan sends them
 *  all; the style is the redaction job's starting point, and the preview and approval still
 *  come after the results. A scan that has started has its job's style page instead. */
export function PreScanStyle() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const announce = useAnnounce();
  const can = useCan();
  const uploads = useUploadsIfAny();
  const catalog = usePoll(api.catalog, null);
  const scan = usePoll(() => api.getScan(id), null, [id]);
  const limits = usePoll(api.limits, null);
  const [setup, setSetup] = useState<Setup | null>(null);
  const [starting, setStarting] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => { if (catalog.data && !setup) setSetup(loadSetup(id, catalog.data)); }, [catalog.data, id, setup]);
  useEffect(() => { if (setup) saveSetup(id, setup); }, [id, setup]);

  const error = catalog.error ?? scan.error;
  if (error) return <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>;
  if (!catalog.data || !scan.data || !setup) return <p className="muted" aria-busy="true">Loading…</p>;
  // The old address of the job's style page, from before the wizard had this step
  if (scan.data.state !== "draft") return <Navigate to={`/scans/${id}/redaction`} replace />;
  const uploading = uploads?.scanId === id ? uploads.inFlight : 0;
  const catalogData = catalog.data;

  async function start(chosen: Setup) {
    setStarting(true);
    setProblem(null);
    try {
      await api.startScan(id, scanConfig(catalogData, chosen));
      if (uploads?.scanId === id) uploads.finish();  // web W7: this upload is now a scan
      clearSetup(id);
      announce("Scan started");
      navigate(`/scans/${id}`);
    } catch (caught) {
      const code = caught instanceof ApiError ? caught.code : "unexpected_error";
      const copy = errorCopy(code);
      setProblem(code === "named_actor_required" ? "This needs your own sign-in, not a shared key."
                                                 : `${copy.title} ${copy.fix}`.trim());
      setStarting(false);
    }
  }

  return <StyleForm catalog={catalogData} setup={setup} starting={starting} problem={problem} scanId={id}
                    scanName={scan.data.name} canSave={can("reviewer")} styles={availableStyles(limits.data)}
                    prescan={{ uploading, sampleFileId: scan.data.files?.find((f) => f.size_bytes > 0)?.id }}
                    onChange={setSetup} onBack={() => navigate(`/scans/${id}/configure`)}
                    onStart={() => void start(setup)} />;
}

export function StyleForm({ catalog, setup, starting, problem, onChange, onBack, onStart,
                           styles = availableStyles(null), scanId, scanName = "Scan", canSave = true, prescan }: {
  catalog: Catalog; setup: Setup; starting: boolean; problem: string | null; styles?: Style[];
  scanId?: string; scanName?: string; canSave?: boolean;
  /** web W86: before the scan (the wizard's step 3), with the files still uploading */
  prescan?: { uploading: number; sampleFileId?: string };
  onChange: (next: Setup) => void; onBack: () => void; onStart: () => void;
}) {
  const examples = exampleTypes(catalog.data_types, setup.selected);
  const [allRows, setAllRows] = useState(false);
  const [sampling, setSampling] = useState(false);  // web W102
  const ordered = [...styles].sort((a, b) => (ORDER.indexOf(a) + 1 || 99) - (ORDER.indexOf(b) + 1 || 99));
  // web W72 (the canvas's Style Picker Card): the radio at the left, the name and what it does,
  // then an example box
  const styleCard = (s: Style) => (
    <label key={s} className="scard">
      <input type="radio" name="style" className="scard-radio" value={s}
             checked={setup.style === s} onChange={() => onChange({ ...setup, style: s })} />
      <span className="scard-body">
        <span className="scard-name">{STYLE_NAMES[s]}</span>
        <span className="muted scard-how">{STYLE_HOW[s].short}</span>
        <span className="scard-ex"><span className="scard-ex-label">Example</span>
          <span className="sample">{examples[0] ? sample(s, examples[0], options) : ""}</span></span>
      </span>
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
  const overrideOptions = [{ value: "default", label: `Default (${STYLE_NAMES[setup.style]})` },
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

  const startButton = prescan ? (
    <Button variant="default" size="xl" disabled={starting || !canSave || prescan.uploading > 0} onClick={onStart}>
      <Play aria-hidden="true" />{starting ? "Starting…" : "Start Scan"}
    </Button>
  ) : (
    <Button variant="default" size="xl" disabled={starting || !canSave} onClick={onStart}>
      {starting ? "Saving…" : "Continue to Review"}<ArrowRight aria-hidden="true" />
    </Button>
  );
  return (
    <>
      <PageHeader
        crumbs={prescan ? <nav aria-label="Breadcrumb" className="breadcrumb">
          <Link to="/scans">Scans</Link><span aria-hidden="true"> · </span>New Scan
        </nav> : <nav aria-label="Breadcrumb" className="breadcrumb">
          <Link to="/scans">Scans</Link><span aria-hidden="true"> · </span>
          {scanId ? <Link to={`/scans/${scanId}/results`}>{scanName}</Link> : scanName}
          <span aria-hidden="true"> · </span>Redaction Job
        </nav>}
        title={prescan ? "Choose Redaction Style" : "Redaction Style"}
        meta="Choose how the data we find is masked in your redacted files."
        actions={<div className="header-actions">
          <Button variant="outline" size="xl" onClick={onBack}><ArrowLeft aria-hidden="true" />Back</Button>
          {startButton}
        </div>} />

      {prescan ? <Steps current={3} scanId={scanId} /> : <Steps current={1} scanId={scanId} flow="redaction" />}
      {!canSave && <RoleBanner need="reviewer" what="Choosing the redaction style" />}

      <div className="style-layout">
      <div className="style-main">
      <section aria-labelledby="style-title" className="card section-pad">
        <div className="section-head">
          <h2 id="style-title" className="section-title">Default Style</h2>
          <p className="muted section-lede">Used for every data type unless you set an override below.</p>
        </div>
        <div role="radiogroup" aria-labelledby="style-title" className="style-cards">
          {ordered.map(styleCard)}
        </div>
      </section>
        <section aria-labelledby="opt-title" className="card section-pad">
          <div className="section-head">
            <h2 id="opt-title" className="section-title">{optionsTitle}</h2>
            <p className="muted section-lede">
              {withOptions.length
                ? "Changes show straight away in the live example. They apply wherever the style is used in this job."
                : `${STYLE_NAMES[setup.style]} has no options.`}
            </p>
          </div>
          {withOptions.length === 0 && setup.style === "blackout" && (
            <p className="pack-desc"><Info aria-hidden="true" />
              <span>The original text is removed from the file, not just covered, so it can't be copied or searched
                afterwards.</span></p>
          )}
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
              {/* web W102 (the canvas's 03): button groups and a switch, as drawn */}
              <Segmented label="Brackets" value={options.label_brackets}
                         onChange={(v) => setOption("label_brackets", v as StyleOptions["label_brackets"])}
                         options={[["square", "[ ]"], ["angle", "< >"], ["curly", "{{ }}"]]} />
              <Segmented label="Label case" value={options.label_case}
                         onChange={(v) => setOption("label_case", v as StyleOptions["label_case"])}
                         options={[["upper", "UPPER CASE"], ["title", "Title Case"]]} />
              <label className="style-switch">
                <span className="cell-stack">
                  <span className="cell-strong">Number each label</span>
                  <span className="muted">The same value keeps the same number everywhere in the scan, for
                    example [PERSON 1], [PERSON 2], so a reader can still follow who is who.</span>
                </span>
                <Switch checked={options.label_numbered} aria-label="Number each label"
                        onCheckedChange={(on: boolean) => setOption("label_numbered", on)} />
              </label>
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
              {/* gap T75: the canvas's "Keep the first letter of names" */}
              <label>Names
                <Select className="h44" size="lg" aria-label="Names" value={options.partial_names ? "first" : "same"}
                        onValueChange={(v: string) => setOption("partial_names", v === "first")}
                        options={[{ value: "same", label: "Like other values" },
                                  { value: "first", label: "Keep the first letter of names" }]} /></label>
              <p className="muted">Helps reviewers tell people apart. Names stay partly masked; this is
                not anonymous.</p>
            </fieldset>
            )}
          </div>
          )}
        </section>
        <section aria-labelledby="ovr-title" className="card rs-table-card">
          <div className="section-bar section-pad-x">
            <div className="section-head">
              <h2 id="ovr-title" className="section-title">Style by Data Type</h2>
              <p className="muted section-lede">Override the default for specific data types, or the text of a
                type's label (letters, digits, spaces, _ and -). {Object.keys(setup.overrides).length} of{" "}
                {selectedTypes.length} have an override{ownLabels > 0 ? `; ${ownLabels} with their own label text` : ""}.</p>
            </div>
            {Object.keys(setup.overrides).length > 0 && (
              <Button variant="link" onClick={() => onChange({ ...setup, overrides: {} })}>Reset All to Default</Button>
            )}
          </div>
          <div className="table-scroll">
          <Table aria-label="Style by data type">
            <TableHeader>
              <TableRow>
                <TableHead style={{ paddingLeft: 20 }}>Data Type</TableHead>
                <TableHead>Category</TableHead>
                <TableHead>Style</TableHead>
                <TableHead>Label Text</TableHead>
                <TableHead style={{ paddingRight: 20 }}>Looks Like</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {selectedTypes.filter((t, i) => allRows || i < FIRST_ROWS || setup.overrides[t.id] || options.label_text[t.id]).map((t) => {
                const value = setup.overrides[t.id] ?? "default";
                const effective = setup.overrides[t.id] ?? setup.style;
                return (
                  <TableRow key={t.id}>
                    <TableCell style={{ paddingLeft: 20, fontWeight: 500 }}>{t.name}</TableCell>
                    <TableCell><span className={`cchip cchip--${t.category}`}><span className="cchip-dot" aria-hidden="true" />{CATEGORY_SHORT[t.category] ?? t.category}</span></TableCell>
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
          </div>
          {selectedTypes.length > FIRST_ROWS && (
            <div className="section-pad-x">
              <Button variant="outline" onClick={() => setAllRows((all) => !all)} aria-expanded={allRows}>
                {allRows ? "Show Fewer" : `Show All ${selectedTypes.length} Data Types`}
              </Button>
            </div>
          )}
        </section>
      </div>

      {/* web W9: before and after, live, and every style side by side */}
      {examples.length > 0 && (
        <aside aria-labelledby="live-title" className="card section-pad live-example">
          <div className="live-head">
            <h2 id="live-title" className="section-title">Live Example</h2>
            <Badge variant="info">{STYLE_NAMES[setup.style]} style</Badge>
          </div>
          <div className="live-pair">
            <span className="live-label">Before</span>
            <span className="ex live-box">{examples.map((t) => <mark key={t.id} className={`live-mark cchip--${t.category}`}>{t.masked_example}</mark>)
              .flatMap((m, i) => (i ? [", ", m] : [m]))}</span>
            <ArrowDown aria-hidden="true" className="live-arrow" />
            <span className="live-label">After</span>
            <span className="ex live-box live-box--after" aria-live="polite">{sentence(setup.style)}</span>
          </div>
          <section aria-labelledby="compare-title" className="live-compare">
            <h3 id="compare-title" className="live-label">Compare All Styles</h3>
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

      <div className="card footer-bar">
        <span className="muted">Nothing is redacted until you review a preview and approve it.</span>
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 12 }}>
          {problem && <span role="alert" className="inline-error">{problem}</span>}
          {prescan && prescan.uploading > 0 && (
            <span className="muted" role="status">
              {prescan.uploading === 1 ? "1 file is" : `${prescan.uploading.toLocaleString()} files are`} still
              uploading. The scan can start once {prescan.uploading === 1 ? "it has" : "they have"}.
            </span>
          )}
          {/* web W102: the first uploaded file with these choices, before the scan */}
          {prescan?.sampleFileId && (
            <Button variant="outline" size="xl" onClick={() => setSampling(true)}>Preview on a Sample Page</Button>
          )}
          {startButton}
        </div>
      </div>
      {sampling && prescan?.sampleFileId && scanId && (
        <StyleSamplePage scanId={scanId} fileId={prescan.sampleFileId} setup={setup} catalog={catalog}
                         onClose={() => setSampling(false)} />
      )}
    </>
  );
}

/** web W102: one choice of a few, as a row of buttons (the canvas's 03 Label Options). */
function Segmented({ label, value, options, onChange }: {
  label: string; value: string; options: [string, string][]; onChange: (value: string) => void;
}) {
  const id = useId();  // an id never holds the label's spaces (aria-labelledby splits on them)
  return (
    <div className="seg-field">
      <span className="seg-label" id={id}>{label}</span>
      <div role="group" aria-labelledby={id} className="seg-group">
        {options.map(([v, text]) => (
          <button key={v} type="button" className="seg-btn" aria-pressed={value === v} onClick={() => onChange(v)}>{text}</button>
        ))}
      </div>
    </div>
  );
}
