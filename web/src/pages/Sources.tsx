/**
 * Sources (canvas "AI Data Discovery", 02 Sources; web W22 part): the connected sources,
 * their state and what they hold, and how to connect another.
 *
 * Only connectors this release has are offered (web K13); the rest are listed as not
 * available. A source is still connected by a job file: the canvas's Add Source wizard takes
 * credentials in the browser, which waits for its security review (web W24: encrypted
 * credentials, Test Connection, allowed roots). Until then the drawer gives the job file to
 * write, with secrets in files the job names (never typed here), and the commands to test
 * and schedule it.
 */
import { Copy, Plus } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { useAnnounce } from "../components/Announcer";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { formatDateTime } from "../format";
import { usePoll } from "../hooks/usePoll";
import { scheduleText } from "./RunningScans";

const format = (n: number) => n.toLocaleString("en-US");

export interface Connector { kind: string; name: string; examples: string; auth: string; template: string }

const JOB = (name: string, source: string) =>
  `version: 1\nname: ${name}\nsource:\n${source}\ninterval_minutes: 1440   # privacy-scan serve runs it daily\n`;

/** web K13: the connectors this release has, each with the job file that connects it. */
export const CONNECTORS: Connector[] = [
  { kind: "fs", name: "Folder or file share", examples: "A local folder, or an SMB or NFS share mounted on this server",
    auth: "Read access for the scanner's account",
    template: JOB("<file-share-name>", "  kind: fs\n  root: /mnt/<share>\n  include: [\"**\"]") },
  { kind: "sql", name: "PostgreSQL", examples: "One asset per table; sampled, full or column names only",
    auth: "A read-only database user",
    template: JOB("<database-name>", "  kind: sql\n  url_secret: /run/secrets/<database-url-file>   # holds postgresql://...\n  include: [\"public.*\"]") },
  { kind: "s3", name: "Amazon S3 and compatible stores", examples: "S3, MinIO, Ceph",
    auth: "A read-only key in a JSON file, or the default credential chain",
    template: JOB("<bucket-name>", "  kind: s3\n  bucket: <bucket>\n  prefix: \"\"\n  region: <region>\n  credentials_secret: /run/secrets/<key-file>.json") },
  { kind: "sftp", name: "SFTP", examples: "A server's folders over SSH",
    auth: "A key or password file, and the server's pinned host key",
    template: JOB("<sftp-name>", "  kind: sftp\n  host: <host>\n  username: <user>\n  known_hosts_secret: /run/secrets/<known-hosts-file>\n  key_secret: /run/secrets/<private-key-file>\n  root: .") },
  { kind: "sharepoint", name: "SharePoint Online", examples: "A site's document library, through Microsoft Graph",
    auth: "An app registration with read access (client credentials)",
    template: JOB("<site-name>", "  kind: sharepoint\n  tenant_id: <tenant-id>\n  client_id: <client-id>\n  client_secret_secret: /run/secrets/<client-secret-file>\n  site_hostname: <tenant>.sharepoint.com\n  site_path: sites/<site>\n  drive: Documents") },
];

export const NOT_AVAILABLE = ["MySQL", "SQL Server", "Oracle", "SharePoint Server (on-premises)",
                              "OneDrive", "Google Drive", "Microsoft 365 Mail", "Salesforce"];

const KIND_NAMES = Object.fromEntries(CONNECTORS.map((c) => [c.kind, c.name]));

function ConnectDrawer({ connector, onClose }: { connector: Connector | null; onClose: () => void }) {
  const announce = useAnnounce();
  const [chosen, setChosen] = useState<Connector | null>(connector);
  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      announce("Job file copied.");
    } catch {
      announce("Couldn't copy. Select the text and copy it.");
    }
  }
  return (
    <AccessibleDialog open onClose={onClose}
      title={chosen ? `Connect ${chosen.name}` : "Connect a Source"}
      description={chosen ? "Save this as a job file on the scanning server, fill in the parts in angle brackets, then test and schedule it."
                          : "Choose the kind of system your data lives in. The scanner only reads it."}
      footer={
        <>
          {chosen && <Button variant="outline" onClick={() => setChosen(null)}>Back</Button>}
          <Button variant="outline" data-autofocus onClick={onClose}>Close</Button>
        </>
      }>
      {!chosen ? (
        <ul className="src-pick">
          {CONNECTORS.map((c) => (
            <li key={c.kind}>
              <button type="button" className="src-card" onClick={() => setChosen(c)}>
                <span className="cell-strong">{c.name}</span>
                <span className="cell-sub">{c.examples}</span>
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <div className="rp-form">
          <p className="cell-sub">Access: {chosen.auth}. Secrets stay in files the job names; they are never typed into this page.</p>
          <pre className="src-yaml" aria-label={`Job file for ${chosen.name}`}>{chosen.template}</pre>
          <Button variant="outline" onClick={() => void copy(chosen.template)}><Copy aria-hidden="true" />Copy Job File</Button>
          <ol className="src-steps">
            <li>Check it connects: <code>privacy-scan sources test --job job.yaml</code></li>
            <li>Scan it once: <code>privacy-scan run --job job.yaml</code></li>
            <li>Scan it on its interval: <code>privacy-scan serve --job job.yaml</code></li>
          </ol>
          <p className="cell-sub">It appears in the list after its first run. The scanner never changes files in a source; redacted copies of a folder go to a separate target (<code>privacy-scan redact</code>).</p>
        </div>
      )}
    </AccessibleDialog>
  );
}

export function Sources() {
  const { data, error } = usePoll(api.sources, 30_000);
  const [drawer, setDrawer] = useState<{ connector: Connector | null } | null>(null);
  const list = data?.sources ?? [];
  const failing = list.filter((s) => s.status === "failing").length;

  return (
    <>
      <header className="page-header">
        <div className="page-header-text">
          <h1 className="page-title">Sources</h1>
          <p className="page-lede">The places your files and records live, scanned on a schedule for sensitive data. The scanner only reads them.</p>
        </div>
        <Button variant="default" size="xl" onClick={() => setDrawer({ connector: null })}><Plus aria-hidden="true" />Add Source</Button>
      </header>

      {error && !data && <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>}

      <section aria-labelledby="src-title" className="card ov-table-card" aria-busy={!data}>
        <div className="section-bar section-pad-x">
          <div>
            <h2 id="src-title" className="section-title">Connected Sources · {list.length}</h2>
            {data && (
              <p className="page-lede">
                {list.length === 0 ? "None yet. Add one to scan it on a schedule."
                  : `${list.length - failing} working normally.${failing ? ` ${failing} ${failing === 1 ? "needs" : "need"} you to fix a connection problem.` : ""}`}
              </p>
            )}
          </div>
        </div>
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
                  return (
                    <TableRow key={s.id}>
                      <TableCell className="cell-first">
                        <span className="cell-stack"><span className="cell-strong">{s.name}</span><span className="cell-sub">{KIND_NAMES[s.kind] ?? s.kind}</span></span>
                      </TableCell>
                      <TableCell>
                        <span className="sched-packs">
                          {s.packs.slice(0, 3).map((p) => <Badge key={p} variant="outline">{p}</Badge>)}
                          {s.packs.length > 3 && <span className="cell-sub">+{s.packs.length - 3}</span>}
                        </span>
                      </TableCell>
                      <TableCell>
                        <span className="cell-stack">
                          {s.status === "failing" ? <Badge variant="destructive">Last run failed</Badge>
                            : s.status === "never_run" ? <Badge variant="secondary">Not run yet</Badge>
                            : <Badge variant="secondary">Working</Badge>}
                          {problem && <span className="cell-sub src-problem">{problem.title} {problem.fix}</span>}
                        </span>
                      </TableCell>
                      <TableCell className="num">{format(s.assets_scanned)}</TableCell>
                      <TableCell className="num">{format(s.values)}</TableCell>
                      <TableCell>
                        <span className="cell-stack">
                          <span>{s.latest_run ? formatDateTime(s.latest_run.started_ms) : "—"}</span>
                          <span className="cell-sub">{scheduleText(s.schedule)}</span>
                        </span>
                      </TableCell>
                      <TableCell className="cell-last">
                        <Button variant="outline" size="xl" as={Link} to={`/findings?scope=sources&source=${encodeURIComponent(s.id)}`}
                                aria-label={`Findings in ${s.name}`}>Findings</Button>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
        )}
      </section>

      <section aria-labelledby="conn-title" className="card section-pad">
        <div className="section-bar">
          <div>
            <h2 id="conn-title" className="section-title">Connect Another Source · {CONNECTORS.length} Connectors</h2>
            <p className="page-lede">Pick the kind of system your data lives in. The scanner only asks for read access.</p>
          </div>
        </div>
        <ul className="rp-templates">
          {CONNECTORS.map((c) => (
            <li key={c.kind}>
              <button type="button" className="src-card" onClick={() => setDrawer({ connector: c })}>
                <span className="cell-strong">{c.name}</span>
                <span className="cell-sub">{c.examples}</span>
                <span className="cell-sub">{c.auth}</span>
              </button>
            </li>
          ))}
        </ul>
        <p className="cell-sub">Not available in this release: {NOT_AVAILABLE.join(", ")}.</p>
      </section>

      {drawer && <ConnectDrawer connector={drawer.connector} onClose={() => setDrawer(null)} />}
    </>
  );
}
