/**
 * Reports (canvas "AI Data Discovery", 07 Reports and 07b Create a Report; web W21): start a
 * report from a template, see the ones made, and what the next would say per pack.
 *
 * Reports hold counts, masked names and data types, never a value. They are not compliance
 * certifications: the canvas's "Compliance Summary" and "Redaction Certificate" are named
 * Regulation Summary and Redaction Record here, and every report says what it is not.
 * Formats are CSV and one static HTML page (print it to PDF); no PDF writer yet.
 */
import { Database, Download, EyeOff, Plus, ShieldCheck, TriangleAlert } from "lucide-react";
import { type ReactNode, useState } from "react";

import { api, ApiError } from "../api/client";
import type { NewReport, ReportKind, ReportMeta } from "../api/types";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useAnnounce } from "../components/Announcer";
import { redactedShare } from "../components/CountTile";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Checkbox, SearchField, Select, Table, TableBody, TableCell, TableHead, TableHeader,
         TableRow } from "../ds";
import { formatBytes, formatDate, formatDateTime } from "../format";
import { usePoll } from "../hooks/usePoll";
import { RoleBanner, useCan } from "../session/SessionGate";

const format = (n: number) => n.toLocaleString("en-US");

export const TEMPLATES: { kind: ReportKind; name: string; description: string; icon: ReactNode }[] = [
  { kind: "summary", name: "Regulation Summary", icon: <ShieldCheck aria-hidden="true" />,
    description: "What a pack's data types hold, per upload and per source, and how much is redacted. Pick the pack when you generate it." },
  { kind: "inventory", name: "Records of Processing", icon: <Database aria-hidden="true" />,
    description: "Every upload and source with the data types it holds and how many. A starting point for a GDPR Article 30 record or a data map." },
  { kind: "record", name: "Redaction Record", icon: <EyeOff aria-hidden="true" />,
    description: "One scan's redaction, file by file: what was masked, who approved it, and how each copy was checked." },
  { kind: "risk", name: "Risk by Source", icon: <TriangleAlert aria-hidden="true" />,
    description: "Uploads and sources with sensitive data not redacted, highest risk first, so you know what to fix first." },
];
const KIND_NAMES = Object.fromEntries(TEMPLATES.map((t) => [t.kind, t.name])) as Record<ReportKind, string>;

function covers(report: ReportMeta, packLabel: (id: string) => string, scanName: (id: string) => string): string {
  if (report.kind === "summary" && report.params.pack) return packLabel(report.params.pack);
  if (report.kind === "record" && report.params.scan_id) return scanName(report.params.scan_id);
  return "All uploads and sources";
}

function CreateReport({ open, initialKind, onClose, onMade }: {
  open: boolean; initialKind: ReportKind; onClose: () => void; onMade: (report: ReportMeta) => void;
}) {
  const catalog = usePoll(api.catalog, null);
  const scans = usePoll(api.listScans, null);
  const [kind, setKind] = useState<ReportKind>(initialKind);
  const [pack, setPack] = useState<string | undefined>();
  const [scanId, setScanId] = useState<string | undefined>();
  const [fmt, setFmt] = useState<"html" | "csv">("html");
  const [examples, setExamples] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const packs = (catalog.data?.packs ?? []).filter((p) => p.id !== "EVERYTHING");
  const finished = (scans.data?.scans ?? []).filter((s) => ["completed", "stopped"].includes(s.state));
  const missing = kind === "summary" && !pack ? "Choose a pack." : kind === "record" && !scanId ? "Choose a scan." : null;

  async function generate() {
    if (missing) { setError(missing); return; }
    setBusy(true);
    setError(null);
    const body: NewReport = { kind, format: fmt, examples,
                              ...(kind === "summary" ? { pack } : {}), ...(kind === "record" ? { scan_id: scanId } : {}) };
    try {
      onMade(await api.createReport(body));
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setError(`${copy.title} ${copy.fix}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <AccessibleDialog open={open} onClose={onClose} title="Create a Report"
      description="Choose what it covers. It's ready to download as soon as it's made."
      footer={
        <>
          <Button variant="outline" data-autofocus onClick={onClose}>Cancel</Button>
          <Button variant="default" disabled={busy} onClick={() => void generate()}>Generate Report</Button>
        </>
      }>
      <div className="rp-form">
        <div className="field">
          <span id="r-kind" className="field-label">Report type</span>
          <Select size="lg" aria-labelledby="r-kind" value={kind} onValueChange={(v: string) => setKind(v as ReportKind)}
                  options={TEMPLATES.map((t) => ({ value: t.kind, label: t.name }))} />
        </div>
        {kind === "summary" && (
          <div className="field">
            <span id="r-pack" className="field-label">Pack</span>
            <Select size="lg" aria-labelledby="r-pack" value={pack} placeholder="Choose a pack"
                    onValueChange={setPack} options={packs.map((p) => ({ value: p.id, label: p.label }))} />
          </div>
        )}
        {kind === "record" && (
          <div className="field">
            <span id="r-scan" className="field-label">Scan</span>
            <Select size="lg" aria-labelledby="r-scan" value={scanId} placeholder="Choose a finished scan"
                    onValueChange={setScanId} options={finished.map((s) => ({ value: s.id, label: s.name }))} />
          </div>
        )}
        <fieldset className="rp-fmt">
          <legend className="field-label">Format</legend>
          <span className="rp-seg" role="group" aria-label="Format">
            {(["html", "csv"] as const).map((f) => (
              <button key={f} type="button" aria-pressed={fmt === f} className="rp-seg-btn" onClick={() => setFmt(f)}>
                {f === "html" ? "Printable Page" : "CSV"}
              </button>
            ))}
          </span>
        </fieldset>
        <label className="approve-check">
          <Checkbox checked={examples} onCheckedChange={setExamples} aria-describedby="r-examples" />
          <span className="cell-stack">
            <span className="cell-strong">Include masked examples</span>
            <span id="r-examples" className="rp-check-sub">One example shape per data type, every character masked, such as XXXX XXXX XXXX XXXX for a card number. Real values are never included.</span>
          </span>
        </label>
        {error && <p role="alert" className="inline-error">{error}</p>}
      </div>
    </AccessibleDialog>
  );
}

export function Reports() {
  const reports = usePoll(api.reports, null);
  const overview = usePoll(() => api.overview(1), null);
  const catalog = usePoll(api.catalog, null);
  const scans = usePoll(api.listScans, null);
  const canMake = useCan()("reviewer");
  const announce = useAnnounce();
  const [dialog, setDialog] = useState<ReportKind | null>(null);
  const [kindFilter, setKindFilter] = useState<ReportKind | "all">("all");
  const [term, setTerm] = useState("");
  const all = reports.data?.reports ?? [];
  const listed = all.filter((r) => (kindFilter === "all" || r.kind === kindFilter)
    && (!term.trim() || r.title.toLowerCase().includes(term.trim().toLowerCase())));
  const lastOf = (kind: ReportKind) => all.filter((r) => r.kind === kind)
    .reduce<ReportMeta | null>((a, r) => (!a || r.created_ms > a.created_ms ? r : a), null);
  const lastSummary = (pack: string) => all.filter((r) => r.kind === "summary" && r.params.pack === pack)
    .reduce<ReportMeta | null>((a, r) => (!a || r.created_ms > a.created_ms ? r : a), null);
  const packLabel = (id: string) => catalog.data?.packs.find((p) => p.id === id)?.label ?? id;
  const scanName = (id: string) => scans.data?.scans.find((s) => s.id === id)?.name ?? "A scan";

  return (
    <>
      <header className="page-header">
        <div className="page-header-text">
          <h1 className="page-title">Reports</h1>
          <p className="page-lede">Records for auditors and regulators: what you hold, where it lives, and what was redacted. Every value in them is masked; none is a compliance certification.</p>
        </div>
        <Button variant="default" disabled={!canMake} onClick={() => setDialog("summary")}>
          <Plus aria-hidden="true" />Create Report
        </Button>
      </header>

      <RoleBanner need="reviewer" what="Making a report" />

      <section aria-labelledby="tpl-title" className="rp-tpl-section">
        <h2 id="tpl-title" className="section-title">Start From a Template</h2>
        <ul className="rp-templates">
          {TEMPLATES.map((t) => {
            const last = lastOf(t.kind);
            return (
              <li key={t.kind} className="rp-template">
                <span className={`rp-icon rp-icon--${t.kind}`}>{t.icon}</span>
                <span className="rp-tpl-text">
                  <h3 className="rp-tpl-name">{t.name}</h3>
                  <p className="rp-tpl-desc">{t.description}</p>
                </span>
                <span className="rp-formats"><span className="rp-fmtchip">CSV</span><span className="rp-fmtchip">Printable page</span></span>
                <span className="rp-last">{last ? `Last made ${formatDate(last.created_ms)}` : "Not made yet"}</span>
                <Button variant="outline" disabled={!canMake} aria-label={`Generate ${t.name}`}
                        onClick={() => setDialog(t.kind)}>Generate</Button>
              </li>
            );
          })}
        </ul>
      </section>

      <section aria-labelledby="gen-title" className="card ov-table-card">
        <div className="section-bar section-pad-x">
          <div>
            <h2 id="gen-title" className="section-title">Generated Reports</h2>
            <p className="page-lede">Each report is kept as it was made, with who made it. Every value inside is masked.</p>
          </div>
          {all.length > 0 && (
            <span className="rp-filters">
              <SearchField aria-label="Search reports" placeholder="Search reports" value={term}
                           onChange={(e: { target: HTMLInputElement }) => setTerm(e.target.value)} />
              <Select size="lg" aria-label="Report type" value={kindFilter} onValueChange={(v: string) => setKindFilter(v as ReportKind | "all")}
                      options={[{ value: "all", label: "All report types" }, ...TEMPLATES.map((t) => ({ value: t.kind, label: t.name }))]} />
            </span>
          )}
        </div>
        {reports.error && !reports.data && <p role="alert" className="inline-error section-pad-x">{errorCopy(reports.error.code).title}</p>}
        {reports.data && all.length === 0 ? (
          <p className="page-lede section-pad-x">No report yet. Start one from a template above.</p>
        ) : reports.data && listed.length === 0 ? (
          <p className="page-lede section-pad-x">No report matches. Change the search or the report type.</p>
        ) : (
          <div className="table-scroll">
            <Table aria-label="Generated reports">
              <TableHeader>
                <TableRow>
                  <TableHead className="cell-first">Report</TableHead>
                  <TableHead>Covers</TableHead>
                  <TableHead>Created</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead className="cell-last rp-actions-head">Actions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {listed.map((r) => (
                  <TableRow key={r.id}>
                    <TableCell className="cell-first">
                      <span className="cell-stack">
                        <span className="cell-strong">{r.title}</span>
                        <span className="cell-sub">{KIND_NAMES[r.kind]} · {r.format === "html" ? "Printable page" : "CSV"} · {formatBytes(r.size_bytes)} · {format(r.rows)} rows</span>
                      </span>
                    </TableCell>
                    <TableCell>
                      <span className="cell-stack">
                        <span>{covers(r, packLabel, scanName)}</span>
                        <span className="cell-sub">As of {formatDate(r.created_ms)}</span>
                        {r.kind === "summary" && r.params.pack && <span className="regs"><span className="reg">{packLabel(r.params.pack)}</span></span>}
                      </span>
                    </TableCell>
                    <TableCell>
                      <span className="cell-stack"><span>{formatDateTime(r.created_ms)}</span><span className="cell-sub">{r.created_by}</span></span>
                    </TableCell>
                    <TableCell><Badge variant="success">Ready</Badge></TableCell>
                    <TableCell className="cell-last rp-actions">
                      <Button variant="outline" as="a" href={api.reportDownloadUrl(r.id)} download
                              aria-label={`Download ${r.title}`}>
                        <Download aria-hidden="true" />Download
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </section>

      <section aria-labelledby="next-title" className="card ov-table-card">
        <div className="section-bar section-pad-x">
          <div>
            <h2 id="next-title" className="section-title">Regulations at a Glance</h2>
            <p className="page-lede">Figures as of now for each pack. Upload items and source values are counted apart, and one upload or source can count under several packs, so rows don't add up.</p>
          </div>
        </div>
        <div className="table-scroll">
          <Table aria-label="Figures per pack">
            <TableHeader>
              <TableRow>
                <TableHead className="cell-first">Pack</TableHead>
                <TableHead>Holds It</TableHead>
                <TableHead>Upload Items Redacted</TableHead>
                <TableHead className="num">Needing Action</TableHead>
                <TableHead className="cell-last">Last Report</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {overview.data?.regulations.map((g) => (
                <TableRow key={g.id}>
                  <TableCell className="cell-first cell-strong">{g.label}</TableCell>
                  <TableCell>{format(g.upload_scans)} {g.upload_scans === 1 ? "upload" : "uploads"} · {format(g.sources)} {g.sources === 1 ? "source" : "sources"}</TableCell>
                  <TableCell>
                    <span className="ov-progress rp-progress">
                      <span className="ov-bar" aria-hidden="true"><span style={{ width: `${g.found ? Math.min(100, (g.redacted / g.found) * 100) : 0}%` }} /></span>
                      <span className="num ov-pct">{redactedShare(g.found, g.redacted)}</span>
                    </span>
                  </TableCell>
                  <TableCell className="num">{format(g.found - g.redacted)}</TableCell>
                  <TableCell className="cell-last">{(() => { const last = lastSummary(g.id); return last ? formatDate(last.created_ms) : <span className="cell-sub">Never</span>; })()}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </section>

      {dialog && (
        <CreateReport key={dialog} open initialKind={dialog} onClose={() => setDialog(null)}
                      onMade={(report) => { setDialog(null); announce(`${report.title} is ready to download.`); void reports.refresh(); }} />
      )}
    </>
  );
}
