/**
 * Sources (canvas "AI Data Discovery", 02a Built Today — Sources and 02b Add Source With a Job
 * File; web W22 part): the connected sources, their state and what they hold, and how to
 * connect another.
 *
 * Only connectors this release has are offered (web K13); the rest are listed as not
 * available. web W24 (decided 2026-11-22): an administrator connects a source here with its
 * credentials, tests the connection and saves it (SourceForm.tsx); the worker scans it.
 * Credentials are write-only and kept encrypted on the server. The job file stays one click
 * away, and is what other roles see.
 *
 * gap T59: a folder on the scanning machine needs no job file: an administrator picks it
 * (Scan a Folder) and the worker reads it in place, now and optionally on an interval.
 */
import { Cloud, Copy, Database, Download, Folder, FolderOpen, FolderSearch, FolderUp, Info, Lock, Plus,
         Server } from "lucide-react";
import { type ComponentType, useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { FolderListing, SavedSource, SourceForm, SourceForms, SourceView } from "../api/types";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { SourceDialog } from "./SourceForm";
import { useAnnounce } from "../components/Announcer";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Input, Select, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { formatDateTime } from "../format";
import { usePoll } from "../hooks/usePoll";
import { useCan } from "../session/SessionGate";
import { scheduleText } from "./RunningScans";

const format = (n: number) => n.toLocaleString("en-US");

type Group = "files" | "databases" | "cloud";
export interface Connector {
  kind: string; name: string; examples: string; auth: string; template: string; group: Group;
  icon: ComponentType<{ "aria-hidden"?: boolean | "true" }>;
}

const JOB = (name: string, source: string) =>
  `version: 1\nname: ${name}\nsource:\n${source}\ninterval_minutes: 1440   # privacy-scan serve runs it daily\n`;

/** web K13: the connectors this release has, each with the job file that connects it. */
export const CONNECTORS: Connector[] = [
  { kind: "fs", name: "Folder or file share", group: "files", icon: Server,
    examples: "A local folder, or an SMB or NFS share mounted on this server",
    auth: "Read access for the scanner's account",
    template: JOB("<file-share-name>", "  kind: fs\n  root: /mnt/<share>\n  include: [\"**\"]") },
  { kind: "sftp", name: "SFTP", group: "files", icon: Server, examples: "A server's folders over SSH",
    auth: "A key or password file, and the server's pinned host key",
    template: JOB("<sftp-name>", "  kind: sftp\n  host: <host>\n  username: <user>\n  known_hosts_secret: /run/secrets/<known-hosts-file>\n  key_secret: /run/secrets/<private-key-file>\n  root: .") },
  // gap T57: MySQL and MariaDB through the same connector (the `mysql` extra)
  { kind: "sql", name: "PostgreSQL, MySQL or MariaDB", group: "databases", icon: Database,
    examples: "One asset per table; sampled, full or column names only",
    auth: "A read-only database user",
    template: JOB("<database-name>", "  kind: sql\n  url_secret: /run/secrets/<database-url-file>   # holds postgresql://... or mysql://...\n  include: [\"*\"]") },
  { kind: "s3", name: "Amazon S3 and compatible stores", group: "cloud", icon: Cloud,
    examples: "S3, MinIO, Ceph",
    auth: "A read-only key in a JSON file, or the default credential chain",
    template: JOB("<bucket-name>", "  kind: s3\n  bucket: <bucket>\n  prefix: \"\"\n  region: <region>\n  credentials_secret: /run/secrets/<key-file>.json") },
  { kind: "sharepoint", name: "SharePoint Online", group: "cloud", icon: FolderOpen,
    examples: "A site's document library, through Microsoft Graph",
    auth: "An app registration with read access (client credentials)",
    template: JOB("<site-name>", "  kind: sharepoint\n  tenant_id: <tenant-id>\n  client_id: <client-id>\n  client_secret_secret: /run/secrets/<client-secret-file>\n  site_hostname: <tenant>.sharepoint.com\n  site_path: sites/<site>\n  drive: Documents") },
  // gap T56
  { kind: "mongodb", name: "MongoDB", group: "databases", icon: Database,
    examples: "One asset per collection; sampled, full or field names only",
    auth: "A user with the read role, its URL in a file",
    template: JOB("<cluster-name>", "  kind: mongodb\n  url_secret: /run/secrets/<mongodb-url-file>   # holds mongodb://...\n  databases: [<database>]") },
  // gap T55
  { kind: "gdrive", name: "Google Drive", group: "cloud", icon: FolderOpen,
    examples: "A folder or a shared drive; Google Docs, Sheets and Slides are exported to read",
    auth: "A service account with read-only Drive access (its JSON key in a file)",
    template: JOB("<drive-name>", "  kind: gdrive\n  credentials_secret: /run/secrets/<service-account-key>.json\n  folder_id: <folder-id-from-its-url>   # or drive_id: <shared-drive-id>") },
  // gap T54
  { kind: "salesforce", name: "Salesforce", group: "databases", icon: Cloud,
    examples: "One asset per object (Contact, Lead, custom objects); sampled, full or field names only",
    auth: "A Connected App with the client credentials flow, run as a read-only user",
    template: JOB("<org-name>", "  kind: salesforce\n  login_url: https://<my-domain>.my.salesforce.com\n  client_id: <consumer-key>\n  client_secret_secret: /run/secrets/<consumer-secret-file>") },
];

const GROUPS: { id: Group; label: string; desc: string }[] = [
  { id: "files", label: "Files", desc: "Folders and file servers" },
  { id: "databases", label: "Databases", desc: "Tables, read with a read-only user" },
  { id: "cloud", label: "Cloud storage", desc: "Buckets and document libraries" },
];

export const NOT_AVAILABLE = ["SQL Server", "Oracle", "SharePoint Server (on-premises)", "OneDrive",
                              "Microsoft 365 Mail"];

const KIND_NAMES = Object.fromEntries(CONNECTORS.map((c) => [c.kind, c.name]));

/** "Finance Share" -> "finance-share": the job file's name. */
export const slug = (name: string) =>
  name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "source";

/** The connector's template with the source's name in it, quoted so any name is valid YAML. */
export function jobFile(connector: Connector, name: string): string {
  return connector.template.replace(/^name: .*$/m, `name: ${JSON.stringify(name.trim() || connector.name)}`);
}

/** A job file's lines, its comments dimmed as the canvas shows them. */
function JobFile({ text, label }: { text: string; label: string }) {
  return (
    <pre className="src-yaml" aria-label={label}>
      {text.split("\n").map((line, index) => {
        const hash = line.indexOf("#");
        return (
          <span key={index}>
            {hash >= 0 ? <>{line.slice(0, hash)}<span className="src-yaml-c">{line.slice(hash)}</span></> : line}
            {"\n"}
          </span>
        );
      })}
    </pre>
  );
}

function ConnectDrawer({ connector, sourceName, onClose, onPick }: {
  connector: Connector | null; sourceName?: string; onClose: () => void;
  /** web W24: true when the page connects it another way (a form, the folder picker). */
  onPick?: (c: Connector) => boolean;
}) {
  const announce = useAnnounce();
  const [chosen, setChosen] = useState<Connector | null>(connector);
  const [name, setName] = useState(sourceName ?? connector?.name ?? "");
  const existing = sourceName !== undefined;
  const choose = (c: Connector | null) => {
    if (c && onPick?.(c)) return;
    setChosen(c); setName(c?.name ?? "");
  };
  const text = chosen ? jobFile(chosen, name) : "";
  const file = `${slug(name)}.yaml`;
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      announce("Job file copied.");
    } catch {
      announce("Couldn't copy. Select the text and copy it.");
    }
  }
  function download() {
    const url = URL.createObjectURL(new Blob([text], { type: "application/yaml" }));
    const link = Object.assign(document.createElement("a"), { href: url, download: file });
    link.click();
    URL.revokeObjectURL(url);
    announce(`Saved ${file}.`);
  }
  const steps = [{ label: "1 · Choose a Connector", current: !chosen },
                 { label: "2 · Get the Job File", current: !!chosen }];
  return (
    <AccessibleDialog open drawer onClose={onClose}
      eyebrow={existing ? undefined : chosen ? "Step 2 of 2" : "Step 1 of 2"}
      steps={existing ? undefined : steps}
      title={existing ? `Job File for ${sourceName}` : chosen ? `Add ${chosen.name} With a Job File` : "Add a Source"}
      description={existing ? "A template for this kind of source. The file the server runs is the one your admin saved."
        : chosen ? "Give this file to your server admin to add the source."
        : "Choose the system your data lives in. The scanner only reads it."}
      footer={chosen ? (
        <>
          {existing ? <span /> : <Button variant="ghost" onClick={() => choose(null)}>Back</Button>}
          <span className="ad-foot-actions">
            <Button variant="outline" onClick={() => void copy()}><Copy aria-hidden="true" />Copy Job File</Button>
            <Button variant="default" data-autofocus onClick={download}><Download aria-hidden="true" />Download .yaml</Button>
          </span>
        </>
      ) : (
        <>
          <span className="ad-foot-hint">Not available in this release: {NOT_AVAILABLE.join(", ")}.</span>
          <Button variant="outline" data-autofocus onClick={onClose}>Cancel</Button>
        </>
      )}>
      {!chosen ? (
        GROUPS.map((group) => (
          <section key={group.id} aria-labelledby={`src-g-${group.id}`} className="src-group">
            <h3 id={`src-g-${group.id}`} className="src-group-title">{group.label} · <span className="muted">{group.desc}</span></h3>
            <ul className="src-pick">
              {CONNECTORS.filter((c) => c.group === group.id).map((c) => (
                <li key={c.kind} className="src-row">
                  <span className="src-icon" aria-hidden="true"><c.icon aria-hidden="true" /></span>
                  <span className="cell-stack src-row-text">
                    <span className="cell-strong">{c.name}</span>
                    <span className="cell-sub">{c.examples} · {c.auth}</span>
                  </span>
                  <Button variant="outline" aria-label={`Connect ${c.name}`} onClick={() => choose(c)}>Connect</Button>
                </li>
              ))}
            </ul>
          </section>
        ))
      ) : (
        <>
          <div role="note" className="src-note">
            <Lock aria-hidden="true" />
            <span>Access: {chosen.auth}. Secrets stay in files the job names; they are never typed into this page.</span>
          </div>
          {!existing && (
            <div className="field">
              <label htmlFor="src-name" className="field-label">Source name</label>
              <Input id="src-name" value={name} maxLength={100}
                     onChange={(e: { target: { value: string } }) => setName(e.target.value)} />
              <span className="cell-sub">Used for the file name and how the source appears in scans and reports.</span>
            </div>
          )}
          <div className="src-job">
            <div className="src-job-label">
              <span className="field-label">Job file · <span className="mono">{file}</span></span>
              <Button variant="ghost" size="sm" onClick={() => void copy()}>Copy</Button>
            </div>
            <JobFile text={text} label={`Job file for ${chosen.name}`} />
          </div>
          <div className="src-next">
            <span className="cell-strong">What to do next</span>
            <ol className="src-steps">
              <li>Check it connects: <code>privacy-scan sources test --job {file}</code></li>
              <li>Scan it once: <code>privacy-scan run --job {file}</code></li>
              <li>Scan it on its interval: <code>privacy-scan serve --job {file}</code></li>
            </ol>
            <p className="cell-sub">It appears in the list after its first run. The scanner never changes files in a source.</p>
          </div>
        </>
      )}
    </AccessibleDialog>
  );
}

// gap T59: how often a folder source is scanned again (the API takes 15 minutes or more).
export const RESCAN = [
  { value: "none", label: "Only now", minutes: null },
  { value: "60", label: "Every hour", minutes: 60 },
  { value: "1440", label: "Every day", minutes: 1440 },
  { value: "10080", label: "Every week", minutes: 10080 },
];
const SOURCE_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/;  // the API's (a job name)
const baseName = (path: string) => path.split("/").filter(Boolean).pop() ?? "";
const codeOf = (caught: unknown) => (caught instanceof ApiError ? caught.code : "unexpected_error");

/** gap T59: choose a folder on the scanning machine, one level at a time (the server lists
 *  subfolders by name only, never a link), and scan it where it is. */
export function ScanFolderDialog({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const announce = useAnnounce();
  const [path, setPath] = useState<string | null>(null);
  const [listing, setListing] = useState<FolderListing | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [renamed, setRenamed] = useState(false);
  const [rescan, setRescan] = useState("none");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    setListing(null);
    setLoadError(null);
    api.folders(path).then((found) => { if (live) setListing(found); })
      .catch((caught) => { if (live) setLoadError(codeOf(caught)); });
    return () => { live = false; };
  }, [path]);

  function go(next: string | null) {
    setPath(next);
    setError(null);
    if (!renamed) setName(next ? slug(baseName(next)) : "");
  }
  const validName = SOURCE_NAME.test(name.trim());
  async function scan() {
    if (path === null || !validName) return;
    setBusy(true);
    setError(null);
    try {
      await api.createFolderSource({ name: name.trim(), path, scan_now: true,
                                     interval_minutes: RESCAN.find((r) => r.value === rescan)?.minutes ?? null });
      announce(`Scanning ${name.trim()}. It shows in the list when its scan starts.`);
      onCreated();
      onClose();
    } catch (caught) {
      setError(codeOf(caught));
    } finally {
      setBusy(false);
    }
  }
  const problem = loadError ? errorCopy(loadError) : null;
  const failed = error ? errorCopy(error) : null;
  return (
    <AccessibleDialog open drawer onClose={onClose} title="Scan a Folder on This Server"
      description="Choose a folder on the machine the scanner runs on. It is read where it is: nothing is uploaded or copied, and no file is changed."
      footer={
        <>
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button variant="default" data-autofocus disabled={busy || path === null || !validName}
                  onClick={() => void scan()}>Scan This Folder</Button>
        </>
      }>
      <div className="fs-current" aria-live="polite">
        <span className="field-label">Folder</span>
        <span className="mono fs-path">{path ?? "Choose a starting folder"}</span>
        {listing && path !== null && (
          <span className="cell-sub">
            {format(listing.supported_files)} {listing.supported_files === 1 ? "file" : "files"} here of a type the
            scanner reads. Subfolders are scanned too.
          </span>
        )}
      </div>
      <div className="fs-nav">
        <Button variant="outline" size="sm" disabled={path === null}
                onClick={() => go(listing?.parent ?? null)}><FolderUp aria-hidden="true" />Up</Button>
        {path !== null && <Button variant="ghost" size="sm" onClick={() => go(null)}>Starting Folders</Button>}
      </div>
      {problem && <p role="alert" className="inline-error">{problem.title} {problem.fix}</p>}
      {!listing && !problem && <p className="cell-sub" aria-busy="true">Loading folders…</p>}
      {listing && (
        listing.folders.length === 0 ? <p className="cell-sub">No subfolders here.</p> : (
          <ul className="fs-list" aria-label={path === null ? "Starting folders" : "Subfolders"}>
            {listing.folders.map((folder) => (
              <li key={folder.path}>
                <button type="button" className="fs-item" onClick={() => go(folder.path)}>
                  <Folder aria-hidden="true" /><span>{folder.name}</span>
                </button>
              </li>
            ))}
          </ul>
        )
      )}
      {listing?.truncated && <p className="cell-sub">This folder is large: not every subfolder is shown.</p>}
      <div className="field">
        <label htmlFor="fs-name" className="field-label">Source name</label>
        <Input id="fs-name" value={name} maxLength={100} aria-invalid={name !== "" && !validName}
               onChange={(e: { target: { value: string } }) => { setName(e.target.value); setRenamed(true); }} />
        <span className="cell-sub">Letters, digits, dots, dashes and underscores. It names the source in scans and reports.</span>
      </div>
      <div className="field">
        <span id="fs-rescan" className="field-label">Scan again</span>
        <Select size="lg" aria-labelledby="fs-rescan" value={rescan} onValueChange={setRescan}
                options={RESCAN.map((r) => ({ value: r.value, label: r.label }))} />
        <span className="cell-sub">Later scans skip files that haven't changed.</span>
      </div>
      {failed && <p role="alert" className="inline-error">{failed.title} {failed.fix}</p>}
    </AccessibleDialog>
  );
}

function statusBadge(s: SourceView) {
  if (s.status === "failing") return <Badge variant="destructive">Last run failed</Badge>;
  if (s.status === "never_run") return <Badge variant="secondary">Not run yet</Badge>;
  return <Badge variant="success">Working</Badge>;
}

export function Sources() {
  const { data, error, refresh } = usePoll(api.sources, 30_000);
  const announce = useAnnounce();
  const can = useCan();
  const admin = can("admin");
  const [drawer, setDrawer] = useState<{ connector: Connector | null; sourceName?: string; jobFile?: boolean } | null>(null);
  const [picking, setPicking] = useState(false);
  // web W24: an admin's forms and saved sources
  const [forms, setForms] = useState<SourceForms | null>(null);
  const [saved, setSaved] = useState<SavedSource[]>([]);
  const [editing, setEditing] = useState<{ form: SourceForm; existing?: SavedSource } | null>(null);
  const loadSaved = () => { if (admin) api.savedSources().then((r) => setSaved(r.saved_sources)).catch(() => setSaved([])); };
  useEffect(() => {
    if (!admin) return;
    api.sourceForms().then(setForms).catch(() => setForms(null));
    loadSaved();
  }, [admin]);  // eslint-disable-line react-hooks/exhaustive-deps
  const formFor = (kind: string) => forms?.kinds.find((f) => f.kind === kind);
  /** An admin connects with the form (a folder with the picker); anyone else gets the job file. */
  function connect(c: Connector): boolean {
    if (!admin || !forms) return false;
    if (c.kind === "fs") { setDrawer(null); setPicking(true); return true; }
    const form = formFor(c.kind);
    if (!form) return false;
    setDrawer(null);
    setEditing({ form });
    return true;
  }
  function edit(name: string) {
    const existing = saved.find((x) => x.name === name);
    const form = existing && formFor(existing.kind);
    if (existing && form) setEditing({ form, existing });
  }
  const refreshAll = () => { void refresh(); loadSaved(); };
  async function scanNow(s: { name: string }) {
    try {
      await api.scanSavedSource(s.name);
      announce(`Scan of ${s.name} requested.`);
      refreshAll();
    } catch (caught) {
      const copy = errorCopy(codeOf(caught));
      announce(`${copy.title} ${copy.fix}`);
    }
  }
  const [query, setQuery] = useState("");
  const all = data?.sources ?? [];
  const list = all.filter((s) => s.name.toLowerCase().includes(query.trim().toLowerCase()));
  const failing = all.filter((s) => s.status === "failing").length;

  return (
    <>
      <header className="page-header">
        <div className="page-header-text">
          <h1 className="page-title">Sources</h1>
          <p className="page-lede">Connect the places your files and records live, so you can scan them for sensitive data. The scanner only reads them.</p>
        </div>
        <span className="src-header-actions">
          <Button variant="outline" disabled={!can("admin")} aria-describedby={can("admin") ? undefined : "fs-admin"}
                  onClick={() => setPicking(true)}><FolderSearch aria-hidden="true" />Scan a Folder</Button>
          <Button variant="default" onClick={() => setDrawer({ connector: null })}><Plus aria-hidden="true" />Add Source</Button>
        </span>
      </header>
      {!can("admin") && <p id="fs-admin" className="cell-sub">Scanning a folder on this server needs an administrator.</p>}

      <div role="note" className="card src-interim">
        <Info aria-hidden="true" />
        {admin ? (
          <span><strong>Connect a source here with its credentials.</strong> Test the connection, save it, and the scanner reads
            it on the schedule you choose. Credentials are kept encrypted and never shown again. Sources set up in job files on
            the server are listed too.</span>
        ) : (
          <span><strong>Sources are added by an administrator.</strong> Use Add Source to see the job file a source needs; an
            administrator can connect it here with its credentials instead.</span>
        )}
      </div>

      {error && !data && <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>}

      <section aria-labelledby="src-title" className="card ov-table-card src-table-card" aria-busy={!data}>
        <div className="section-bar section-pad-x">
          <div>
            <h2 id="src-title" className="section-title">Connected Sources · {all.length}</h2>
            {data && (
              <p className="page-lede">
                {all.length === 0 ? "None yet. Add one to scan it on a schedule."
                  : `${all.length - failing} working normally.${failing ? ` ${failing} ${failing === 1 ? "needs" : "need"} you to fix a connection problem.` : ""}`}
              </p>
            )}
          </div>
          {all.length > 0 && (
            <Input type="search" aria-label="Search connected sources" placeholder="Search sources" className="src-search"
                   value={query} onChange={(e: { target: { value: string } }) => setQuery(e.target.value)} />
          )}
        </div>
        {all.length > 0 && list.length === 0 && <p className="cell-sub section-pad-x">No source matches “{query.trim()}”.</p>}
        {list.length > 0 && (
          <div className="table-scroll">
            <Table aria-label="Connected sources">
              <TableHeader>
                <TableRow>
                  <TableHead className="cell-first">Source</TableHead>
                  <TableHead>Packs</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead className="num">Files or Tables</TableHead>
                  <TableHead className="num">Values Found</TableHead>
                  <TableHead>Last Scan</TableHead>
                  <TableHead className="cell-last"><span className="sr-only">Actions</span></TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {list.map((s) => {
                  const problem = s.status === "failing" && s.latest_run?.error_code ? errorCopy(s.latest_run.error_code) : null;
                  const connector = CONNECTORS.find((c) => c.kind === s.kind);
                  return (
                    <TableRow key={s.id}>
                      <TableCell className="cell-first">
                        <span className="cell-stack"><span className="cell-strong">{s.name}</span><span className="cell-sub">{KIND_NAMES[s.kind] ?? s.kind}</span></span>
                      </TableCell>
                      <TableCell>
                        <span className="src-packs">
                          {s.packs.slice(0, 3).map((p) => <Badge key={p} variant="outline">{p}</Badge>)}
                          {s.packs.length > 3 && <span className="cell-sub">+{s.packs.length - 3}</span>}
                        </span>
                      </TableCell>
                      <TableCell>
                        <span className="cell-stack src-status">
                          {statusBadge(s)}
                          {s.scan_requested && <Badge variant="outline">Scan requested</Badge>}
                          {problem && <span className="src-problem">{problem.title} {problem.fix}</span>}
                        </span>
                      </TableCell>
                      <TableCell className="num">{format(s.assets_scanned)}</TableCell>
                      <TableCell className="num cell-strong">{format(s.values)}</TableCell>
                      <TableCell>
                        <span className="cell-stack">
                          <span>{s.latest_run ? formatDateTime(s.latest_run.started_ms) : "—"}</span>
                          <span className="cell-sub">{scheduleText(s.schedule)} · {s.saved_source || s.folder_source ? "added in this app" : "from job file"}</span>
                        </span>
                      </TableCell>
                      <TableCell className="cell-last">
                        <span className="src-actions">
                          {(s.saved_source || s.folder_source) && (
                            <Button variant="outline" aria-label={`Scan ${s.name} now`}
                                    disabled={!admin || s.scan_requested} onClick={() => void scanNow(s)}>Scan Now</Button>
                          )}
                          {s.saved_source && admin && saved.some((x) => x.name === s.name) && (
                            <Button variant="outline" aria-label={`Edit ${s.name}`} onClick={() => edit(s.name)}>Edit</Button>
                          )}
                          {connector && !s.folder_source && !s.saved_source && (
                            <Button variant="outline" aria-label={`View job file for ${s.name}`}
                                    onClick={() => setDrawer({ connector, sourceName: s.name })}>View Job File</Button>
                          )}
                          <Button variant="outline" as={Link} to={`/findings?scope=sources&source=${encodeURIComponent(s.id)}`}
                                  aria-label={`Findings in ${s.name}`}>Findings</Button>
                        </span>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
        )}
      </section>

      {admin && saved.some((x) => !all.some((s) => s.name === x.name)) && (
        <section aria-labelledby="waiting-title" className="card section-pad">
          <h2 id="waiting-title" className="section-title">Added, Not Scanned Yet</h2>
          <ul className="src-waiting">
            {saved.filter((x) => !all.some((s) => s.name === x.name)).map((x) => (
              <li key={x.name} className="src-row">
                <span className="cell-stack src-row-text">
                  <span className="cell-strong">{x.name}</span>
                  <span className="cell-sub">{formFor(x.kind)?.label ?? x.kind} · {x.scan_requested ? "scan queued" : "no scan yet"}</span>
                </span>
                <span className="src-actions">
                  <Button variant="outline" aria-label={`Scan ${x.name} now`} disabled={x.scan_requested}
                          onClick={() => void scanNow(x)}>Scan Now</Button>
                  <Button variant="outline" aria-label={`Edit ${x.name}`} onClick={() => edit(x.name)}>Edit</Button>
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section aria-labelledby="conn-title" className="card section-pad src-connect">
        <div className="section-bar">
          <div>
            <h2 id="conn-title" className="section-title">Connect Another Source · {CONNECTORS.length} Connectors</h2>
            <p className="page-lede">Pick the kind of system your data lives in. The scanner only asks for read access.</p>
          </div>
        </div>
        <ul className="src-tiles">
          {CONNECTORS.map((c) => (
            <li key={c.kind}>
              <button type="button" className="src-card" onClick={() => { if (!connect(c)) setDrawer({ connector: c }); }}>
                <span className="src-icon" aria-hidden="true"><c.icon aria-hidden="true" /></span>
                <span className="cell-stack">
                  <span className="cell-strong">{c.name}</span>
                  <span className="cell-sub">{c.examples}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
        <p className="cell-sub">Not available in this release: {NOT_AVAILABLE.join(", ")}.</p>
      </section>

      {drawer && <ConnectDrawer connector={drawer.connector} sourceName={drawer.sourceName} onClose={() => setDrawer(null)}
                                onPick={drawer.jobFile ? undefined : connect} />}
      {picking && <ScanFolderDialog onClose={() => setPicking(false)} onCreated={refreshAll} />}
      {editing && (
        <SourceDialog form={editing.form} existing={editing.existing} keyConfigured={forms?.key_configured ?? false}
                      onClose={() => setEditing(null)} onSaved={refreshAll}
                      onJobFile={editing.existing ? undefined : () => {
                        const connector = CONNECTORS.find((c) => c.kind === editing.form.kind) ?? null;
                        setEditing(null);
                        setDrawer({ connector, jobFile: true });
                      }} />
      )}
    </>
  );
}
