/**
 * Sources (canvas "AI Data Discovery", 02a Built Today — Sources and 02b Add Source With a Job
 * File; web W22 part): the connected sources, their state and what they hold, and how to
 * connect another.
 *
 * Only connectors this release has are offered (web K13); the rest are listed as not
 * available. A source is still connected by a job file: the long-term Add Source wizard takes
 * credentials in the browser, which waits for its security review (web W24: encrypted
 * credentials, Test Connection, allowed roots). Until then the panel gives the job file to
 * write, with secrets in files the job names (never typed here), and the commands to test
 * and schedule it. The only thing typed is the source's name.
 */
import { Cloud, Copy, Database, Download, FolderOpen, Info, Lock, Plus, Server } from "lucide-react";
import { type ComponentType, useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type { SourceView } from "../api/types";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useAnnounce } from "../components/Announcer";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Input, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { formatDateTime } from "../format";
import { usePoll } from "../hooks/usePoll";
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
  { kind: "sql", name: "PostgreSQL", group: "databases", icon: Database,
    examples: "One asset per table; sampled, full or column names only",
    auth: "A read-only database user",
    template: JOB("<database-name>", "  kind: sql\n  url_secret: /run/secrets/<database-url-file>   # holds postgresql://...\n  include: [\"public.*\"]") },
  { kind: "s3", name: "Amazon S3 and compatible stores", group: "cloud", icon: Cloud,
    examples: "S3, MinIO, Ceph",
    auth: "A read-only key in a JSON file, or the default credential chain",
    template: JOB("<bucket-name>", "  kind: s3\n  bucket: <bucket>\n  prefix: \"\"\n  region: <region>\n  credentials_secret: /run/secrets/<key-file>.json") },
  { kind: "sharepoint", name: "SharePoint Online", group: "cloud", icon: FolderOpen,
    examples: "A site's document library, through Microsoft Graph",
    auth: "An app registration with read access (client credentials)",
    template: JOB("<site-name>", "  kind: sharepoint\n  tenant_id: <tenant-id>\n  client_id: <client-id>\n  client_secret_secret: /run/secrets/<client-secret-file>\n  site_hostname: <tenant>.sharepoint.com\n  site_path: sites/<site>\n  drive: Documents") },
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

export const NOT_AVAILABLE = ["MySQL", "SQL Server", "Oracle", "SharePoint Server (on-premises)",
                              "OneDrive", "Google Drive", "Microsoft 365 Mail"];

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

function ConnectDrawer({ connector, sourceName, onClose }: {
  connector: Connector | null; sourceName?: string; onClose: () => void;
}) {
  const announce = useAnnounce();
  const [chosen, setChosen] = useState<Connector | null>(connector);
  const [name, setName] = useState(sourceName ?? connector?.name ?? "");
  const existing = sourceName !== undefined;
  const choose = (c: Connector | null) => { setChosen(c); setName(c?.name ?? ""); };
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

function statusBadge(s: SourceView) {
  if (s.status === "failing") return <Badge variant="destructive">Last run failed</Badge>;
  if (s.status === "never_run") return <Badge variant="secondary">Not run yet</Badge>;
  return <Badge variant="success">Working</Badge>;
}

export function Sources() {
  const { data, error } = usePoll(api.sources, 30_000);
  const [drawer, setDrawer] = useState<{ connector: Connector | null; sourceName?: string } | null>(null);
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
        <Button variant="default" onClick={() => setDrawer({ connector: null })}><Plus aria-hidden="true" />Add Source</Button>
      </header>

      <div role="note" className="card src-interim">
        <Info aria-hidden="true" />
        <span><strong>Sources are set up with job files for now.</strong> Each source, its schedule and its packs live in
          a job file on the scanning server. Use Add Source to get the file; scans run on the schedule in it.</span>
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
                          {problem && <span className="src-problem">{problem.title} {problem.fix}</span>}
                        </span>
                      </TableCell>
                      <TableCell className="num">{format(s.assets_scanned)}</TableCell>
                      <TableCell className="num cell-strong">{format(s.values)}</TableCell>
                      <TableCell>
                        <span className="cell-stack">
                          <span>{s.latest_run ? formatDateTime(s.latest_run.started_ms) : "—"}</span>
                          <span className="cell-sub">{scheduleText(s.schedule)} · from job file</span>
                        </span>
                      </TableCell>
                      <TableCell className="cell-last">
                        <span className="src-actions">
                          {connector && (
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
              <button type="button" className="src-card" onClick={() => setDrawer({ connector: c })}>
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

      {drawer && <ConnectDrawer connector={drawer.connector} sourceName={drawer.sourceName} onClose={() => setDrawer(null)} />}
    </>
  );
}
