/**
 * Choose Data's source mode (web W87; web W113: the canvas's "01c Choose Data"): pick a connected
 * source on the left, choose what this scan reads on the right, then Continue to Configure.
 *
 * Left: the sources by family (All, Databases, Business Apps, File Storage, Email and Chat: only
 * families in use), each with its kind, what its last scan read and a status in words (Connected,
 * Sign-in expired, Can't reach...). Right, for the picked one: a red banner with Reconnect when it
 * has a problem (the choices are kept), its objects as a checklist (all chosen at first; a mail
 * source is chosen by mailbox in its settings, and one listing too many is read whole), "Only what
 * changed since the last scan" for sources that skip unchanged files, and "Include attached files"
 * for the kinds that have them. The choices are for this scan only (jobs.ScanOptions); the source's
 * saved settings stay as they are. A job file's source is read as its file says: Scan Now only.
 *
 * We only read: nothing in a source is changed. Starting a source scan is an administrator's (as
 * on Sources). Names come masked from the API.
 */
import { Building2, Cloud, Database, Folder, Info, Mail, Play, TriangleAlert } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { SourceView } from "../api/types";
import { useAnnounce } from "./Announcer";
import { errorCopy } from "../copy/errors";
import { Button, Checkbox, Switch } from "../ds";
import { formatAgo } from "../format";
import { usePoll } from "../hooks/usePoll";
import { CONNECTORS } from "../pages/Sources";
import { useCan } from "../session/SessionGate";

export const kindName = (kind: string) => CONNECTORS.find((c) => c.kind === kind)?.name ?? kind;

/** api/dashboard.FAMILIES, as Choose Data's tabs name them. */
type Family = "databases" | "apps" | "files" | "mail";
const FAMILY_OF: Record<string, Family> = {
  sql: "databases", mongodb: "databases", firebase: "databases", db2i: "databases",
  salesforce: "apps", hubspot: "apps", outreach: "apps", s4hana: "apps", successfactors: "apps", sap_rfc: "apps",
  fs: "files", sftp: "files", s3: "files", sharepoint: "files", onedrive: "files", spserver: "files",
  gdrive: "files", highspot: "files",
  m365mail: "mail", slack: "mail",
};
const FAMILIES: { id: Family; label: string; noun: [string, string]; icon: typeof Database }[] = [
  { id: "databases", label: "Databases", noun: ["table", "tables"], icon: Database },
  { id: "apps", label: "Business Apps", noun: ["object", "objects"], icon: Cloud },
  { id: "files", label: "File Storage", noun: ["file", "files"], icon: Folder },
  { id: "mail", label: "Email and Chat", noun: ["item", "items"], icon: Mail },
];
const familyOf = (kind: string) => FAMILIES.find((f) => f.id === FAMILY_OF[kind])
  ?? { id: "apps" as Family, label: "Other", noun: ["object", "objects"] as [string, string], icon: Building2 };

/** Kinds whose settings can read attached files as well (gap T54b, T99). */
const HAS_FILES = new Set(["salesforce", "slack"]);
/** Kinds that read again what they sample (databases, records): "only what changed" is for files. */
const SKIPS_UNCHANGED = new Set<Family>(["files", "mail"]);

type Health = { label: string; tone: "ok" | "bad" | "plain"; signIn: boolean };

/** A source's state in words, from its last run's error code (web W113, the canvas's badges). */
export function healthOf(source: SourceView): Health {
  if (source.status === "ok") return { label: "Connected", tone: "ok", signIn: false };
  if (source.status === "never_run") return { label: "Not scanned yet", tone: "plain", signIn: false };
  const code = source.latest_run?.error_code ?? "";
  if (/grant_unusable|no_refresh_token|expired/.test(code)) return { label: "Sign-in expired", tone: "bad", signIn: true };
  if (/auth_failed|credentials_invalid|credentials_missing|credentials_required|secret_unreadable|credentials_unreadable/.test(code)) {
    return { label: "Sign-in failed", tone: "bad", signIn: true };
  }
  if (/unreachable|connect_failed|tls_failed/.test(code)) return { label: "Can't reach", tone: "bad", signIn: false };
  if (/forbidden|access_denied|missing_scope/.test(code)) return { label: "No access", tone: "bad", signIn: false };
  return { label: "Needs attention", tone: "bad", signIn: false };
}

const count = (n: number, [one, many]: [string, string]) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

/** What Continue to Configure carries to the next steps (pages/SourceScan.tsx). */
export interface SourcePick {
  source: string; kind: string; folder: boolean;
  /** null: every object (none listed, too many, or all chosen) */
  objects: string[] | null; listed: number;
  fullRead: boolean; files: boolean | null;
}

export function SourceMode({ initial, initialObject, onNext }: {
  initial?: string;
  /** web W134: a data object's Rescan or Retry: this object alone chosen, read again changed or not */
  initialObject?: string;
  /** web W113: the page header's Continue to Configure follows the footer's. */
  onNext?: (next: { enabled: boolean; go: () => void } | null) => void;
}) {
  const navigate = useNavigate();
  const announce = useAnnounce();
  const admin = useCan()("admin");
  const { data, error } = usePoll(api.sources, null);
  const saved = usePoll(() => (admin ? api.savedSources() : Promise.resolve(null)), null, [admin]);
  const [family, setFamily] = useState<Family | null>(null);
  const [picked, setPicked] = useState<string | null>(initial ?? null);
  const sources = data?.sources ?? [];
  const families = FAMILIES.filter((f) => sources.some((s) => FAMILY_OF[s.kind] === f.id));
  const shown = sources.filter((s) => !family || FAMILY_OF[s.kind] === family);
  const source = sources.find((s) => s.name === picked) ?? null;
  const listed = usePoll(() => (source && !source.job_file ? api.scanObjects(source.name) : Promise.resolve(null)),
                         null, [source?.name, source?.job_file]);
  // The choices, kept per source while the person moves between them (and while they reconnect)
  const [unchosen, setUnchosen] = useState<Record<string, Set<string>>>({});
  const [changedOnly, setChangedOnly] = useState<Record<string, boolean>>(
    initial && initialObject ? { [initial]: false } : {});
  const [files, setFiles] = useState<Record<string, boolean>>({});
  const [starting, setStarting] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const health = source ? healthOf(source) : null;
  const fam = source ? familyOf(source.kind) : null;
  const objects = listed.data?.choosable ? listed.data.objects : [];
  const off = (source && unchosen[source.name]) || new Set<string>();
  const chosen = objects.filter((o) => !off.has(o.name));
  const savedFiles = source ? (saved.data?.saved_sources.find((s) => s.name === source.name)?.settings.files) : undefined;
  const filesOn = source ? (files[source.name] ?? savedFiles === true) : false;
  const onlyChanged = source ? (changedOnly[source.name] ?? true) : true;
  const showChanged = source !== null && fam !== null && SKIPS_UNCHANGED.has(fam.id);
  const showFiles = source !== null && HAS_FILES.has(source.kind);
  const fromFile = source?.job_file === true;
  const runnable = source !== null && (source.saved_source || source.folder_source || source.scheduler_running);
  const blocked = health?.tone === "bad";
  // web W134: once the initial source's objects are listed, choose the one object asked for
  const [seeded, setSeeded] = useState(!initialObject);
  const objectMissing = Boolean(initialObject) && source?.name === initial && listed.data !== null
    && !objects.some((o) => o.name === initialObject);
  useEffect(() => {
    if (seeded || !source || source.name !== initial || !objects.some((o) => o.name === initialObject)) return;
    setUnchosen((all) => ({ ...all, [source.name]: new Set(objects.filter((o) => o.name !== initialObject).map((o) => o.name)) }));
    setSeeded(true);
  }, [seeded, source, initial, initialObject, objects]);
  const ready = source !== null && admin && runnable && !blocked && !starting
    && (objects.length === 0 || chosen.length > 0);

  function setOff(names: string[], on: boolean) {
    if (!source) return;
    setUnchosen((all) => {
      const next = new Set(all[source.name] ?? []);
      for (const n of names) { if (on) next.delete(n); else next.add(n); }
      return { ...all, [source.name]: next };
    });
  }

  async function scanNow(s: SourceView) {  // a job file's source: as its file says
    setStarting(true);
    setProblem(null);
    try {
      await api.scanJobSource(s.name);
      announce(`Scan of ${s.name} requested.`);
      navigate("/scans");
    } catch (caught) {
      const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
      setProblem(`${copy.title} ${copy.fix}`.trim());
      setStarting(false);
    }
  }

  function next() {
    if (!source || !ready) return;
    if (fromFile) { void scanNow(source); return; }
    const pick: SourcePick = {
      source: source.name, kind: source.kind, folder: source.folder_source,
      objects: objects.length && chosen.length < objects.length ? chosen.map((o) => o.name) : null,
      listed: objects.length, fullRead: showChanged && !onlyChanged, files: showFiles ? filesOn : null,
    };
    navigate("/scans/new/source", { state: pick });
  }

  // The header's button calls the current `next` (it closes over the choices); the header
  // changes only when the button turns on or off.
  const nextRef = useRef(next);
  nextRef.current = next;
  useEffect(() => { onNext?.(fromFile ? null : { enabled: ready, go: () => nextRef.current() }); },
            [onNext, ready, fromFile]);
  useEffect(() => () => onNext?.(null), [onNext]);

  const footerNote = !source ? "Pick a source to scan."
    : !admin ? "Only an administrator can start a source scan."
    : blocked ? "Fix the connection problem above to continue."
    : !runnable ? "Its scheduler isn't running, so it can't be scanned from here now."
    : objects.length > 0 && chosen.length === 0 ? "Choose at least one object to continue."
    : fromFile ? "Scanned as its job file says." : "Next, choose what to look for.";

  return (
    <>
      <div className="sm-columns">
        <section aria-labelledby="pick-title" className="card section-pad sm-pick">
          <div className="section-head">
            <h2 id="pick-title" className="section-title">Pick a Connected Source</h2>
            <p className="muted section-lede">
              {count(sources.length, ["source is", "sources are"])} connected. Manage them in <Link to="/sources">Sources</Link>.</p>
          </div>
          {error && <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>}
          {data && sources.length === 0 && (
            <p className="muted" style={{ margin: 0 }}>No source is connected yet. <Link to="/sources">Connect a source</Link>,
              then come back here to scan it.</p>
          )}
          {families.length > 1 && (
            <div role="group" aria-label="Kind of source" className="sm-kinds">
              <button type="button" className="sm-tab" aria-pressed={family === null} onClick={() => setFamily(null)}>All</button>
              {families.map((f) => (
                <button key={f.id} type="button" className="sm-tab" aria-pressed={family === f.id}
                        onClick={() => setFamily(f.id)}>{f.label}</button>
              ))}
            </div>
          )}
          <ul className="sm-list" aria-label="Connected sources">
            {shown.map((s) => {
              const f = familyOf(s.kind);
              const h = healthOf(s);
              const Icon = f.icon;
              return (
                <li key={s.name}>
                  <button type="button" className="sm-source" aria-pressed={picked === s.name} onClick={() => setPicked(s.name)}>
                    <span className={`sm-icon sm-icon--${f.id}`}><Icon aria-hidden="true" /></span>
                    <span className="cell-stack">
                      <span className="cell-strong">{s.name}</span>
                      <span className="cell-sub">{kindName(s.kind)}{s.status === "never_run" ? "" : ` · ${count(s.assets_scanned, f.noun)}`}</span>
                    </span>
                    <span className={`sm-status sm-status--${h.tone}`}>{h.label}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        </section>

        <section aria-labelledby="scope-title" className="card section-pad sm-scope">
          {!source || !fam || !health ? (
            <p className="muted" style={{ margin: 0 }}>Pick a source on the left to choose what to scan in it.</p>
          ) : <>
            <div className="section-head">
              <h2 id="scope-title" className="section-title">Choose What to Scan in {source.name}</h2>
              <p className="muted section-lede">{fromFile
                ? "It is defined in a job file, so a scan reads what the file includes."
                : `Pick the ${fam.noun[1]} to read. The choices are for this scan only; the source's settings stay as they are.`}</p>
            </div>
            {blocked && (
              <div role="alert" className="sm-alert">
                <TriangleAlert aria-hidden="true" />
                <span className="cell-stack">
                  <strong>{health.signIn ? `${kindName(source.kind)} needs you to sign in again` : errorCopy(source.latest_run?.error_code ?? "unexpected_error").title}</strong>
                  <span>{errorCopy(source.latest_run?.error_code ?? "unexpected_error").fix} Your choices here are kept.</span>
                </span>
                {admin && <Button variant="default" as={Link} to="/sources">
                  {health.signIn ? `Reconnect ${kindName(source.kind)}` : "Open in Sources"}</Button>}
              </div>
            )}

            {!fromFile && listed.data && (listed.data.choosable ? (
              <div className="sm-objects">
                <div className="sm-objects-head">
                  <h3 className="sm-objects-title">{fam.noun[1][0].toUpperCase() + fam.noun[1].slice(1)}</h3>
                  <span className="sm-objects-actions">
                    <button type="button" className="link-button" onClick={() => setOff(objects.map((o) => o.name), true)}>Select All</button>
                    <button type="button" className="link-button" onClick={() => setOff(objects.map((o) => o.name), false)}>Clear</button>
                  </span>
                </div>
                <ul className="sm-object-list" aria-label={`${fam.noun[1]} to scan`}>
                  {objects.map((o) => (
                    <li key={o.name}>
                      <label className="sm-object">
                        <Checkbox checked={!off.has(o.name)} aria-label={o.name}
                                  onCheckedChange={(v: boolean) => setOff([o.name], v)} />
                        <span className="cell-stack">
                          <span className="cell-strong">{o.name}</span>
                          <span className="cell-sub">{o.object_type}</span>
                        </span>
                        {o.rows !== null && <span className="sm-object-count num">{count(o.rows, ["record", "records"])}</span>}
                      </label>
                    </li>
                  ))}
                </ul>
              </div>
            ) : (
              <p className="muted" style={{ margin: 0 }}>
                {listed.data.reason === "mail" ? "Every mailbox its settings list is read. Change the mailboxes in Sources."
                  : listed.data.reason === "too_many" ? `It listed ${listed.data.total.toLocaleString()} ${fam.noun[1]} last time, too many to choose one by one: everything its settings include is read.`
                  : "Not read yet: the first scan reads everything its settings include."}
              </p>
            ))}

            {!fromFile && (showChanged || showFiles) && (
              <div className="sm-toggles">
                {showChanged && (
                  <label className="sm-toggle">
                    <span className="cell-stack">
                      <span className="cell-strong">Only what changed since the last scan</span>
                      <span className="cell-sub">{source.latest_run?.finished_ms ? `Last scanned ${formatAgo(source.latest_run.finished_ms).toLowerCase()}` : "Not scanned yet"}</span>
                    </span>
                    <Switch checked={onlyChanged} aria-label="Only what changed since the last scan"
                            onCheckedChange={(v: boolean) => setChangedOnly((all) => ({ ...all, [source.name]: v }))} />
                  </label>
                )}
                {showFiles && (
                  <label className="sm-toggle">
                    <span className="cell-stack">
                      <span className="cell-strong">Include attached files</span>
                      <span className="cell-sub">PDFs, images and documents attached to {source.kind === "slack" ? "messages" : "records"}.</span>
                    </span>
                    <Switch checked={filesOn} aria-label="Include attached files"
                            onCheckedChange={(v: boolean) => setFiles((all) => ({ ...all, [source.name]: v }))} />
                  </label>
                )}
              </div>
            )}

            {!fromFile && (
              <p role="status" className="sm-info">
                <Info aria-hidden="true" />
                <span>{blocked ? `This scan can't start until ${source.name} is fixed. ` : ""}
                  {objectMissing ? `${initialObject} can't be chosen on its own here, so the scan reads what the source's settings include. ` : ""}
                  {objects.length ? `${count(chosen.length, [fam.noun[0], fam.noun[1]])} of ${objects.length.toLocaleString()} chosen.`
                    : "Everything its settings include is read."}</span>
              </p>
            )}
            <p className="muted sm-readonly">We only read. Nothing in {source.name} is changed; a source scan finds and reports,
              and redacted copies are made only of uploaded files.</p>
          </>}
        </section>
      </div>

      <div className="card footer-bar">
        <span className="muted">{footerNote}</span>
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 12 }}>
          {problem && <span role="alert" className="inline-error">{problem}</span>}
          <Button variant="outline" size="xl" onClick={() => navigate("/scans")}>Cancel</Button>
          {fromFile ? (
            <Button variant="default" size="xl" disabled={!ready} onClick={next}>
              <Play aria-hidden="true" />{starting ? "Asking…" : "Scan Now"}
            </Button>
          ) : (
            <Button variant="default" size="xl" disabled={!ready} onClick={next}>Continue to Configure</Button>
          )}
        </div>
      </div>
    </>
  );
}
