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
 * gap T59, web W44: a folder on the scanning machine needs no job file: an administrator sets it
 * up in the same panel, picking the folder there (FolderPicker.tsx), and the worker reads it in
 * place, now and optionally on an interval.
 *
 * web W23: a source a job file defines is listed read-only, with the schedule its scheduler
 * recorded; Scan Now asks that scheduler to run it, offered only while it is running. A source
 * added here has an on/off switch for its schedule (off: Scan Now still runs it).
 */
import { CalendarClock, ChevronLeft, CircleCheck, Copy, Database, Download, Folder, FolderOpen, Lock, Plus, Server, X } from "lucide-react";
import { type ComponentType, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { api, ApiError } from "../api/client";
import type { SavedSource, SourceForm, SourceForms, SourceView } from "../api/types";
import { AccessibleDialog } from "../components/AccessibleDialog";
import { ActionMenu, type MenuAction } from "../components/ActionMenu";
import { describeSchedule, ScheduleEditor, scheduleBody, type ScheduleValue, scheduleValueOf } from "../components/ScheduleEditor";
import { SourceDialog } from "./SourceForm";
import { useAnnounce } from "../components/Announcer";
import { PageHeader } from "../components/PageHeader";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Input, Select, Switch, Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
         TabsList, TabsTrigger } from "../ds";
import { formatAgo, formatDateTime } from "../format";
import { usePoll } from "../hooks/usePoll";
import { useCan } from "../session/SessionGate";
import { scheduleText } from "./RunningScans";
import firebaseLogo from "../assets/connectors/firebase.png";
import gdriveLogo from "../assets/connectors/gdrive.png";
import highspotLogo from "../assets/connectors/highspot.png";
import hubspotLogo from "../assets/connectors/hubspot.png";
import m365mailLogo from "../assets/connectors/m365mail.png";
import mongodbLogo from "../assets/connectors/mongodb.png";
import outreachLogo from "../assets/connectors/outreach.png";
import s3Logo from "../assets/connectors/s3.png";
import salesforceLogo from "../assets/connectors/salesforce.png";
import sapLogo from "../assets/connectors/sap.png";
import slackLogo from "../assets/connectors/slack.png";

const format = (n: number) => n.toLocaleString("en-US");

type Group = "files" | "databases" | "cloud";
/** web W42: the catalog's category chip. */
export type Category = "Files" | "Database" | "Storage" | "Content" | "CRM" | "Email" | "Chat" | "HR";
export interface Connector {
  kind: string; name: string; examples: string; auth: string; template: string; group: Group;
  icon: ComponentType<{ "aria-hidden"?: boolean | "true" }>;
  /** web W42: the category. How it signs in and what to set up first come with the server's
   *  form (web W43a). */
  category: Category;
  /** gap T104: a card of its own for one setting of another kind's form (SAP HANA: the SQL form
   *  with engine hana): its id, and the settings it fills in. A saved source with those settings
   *  is this card's connection. */
  id?: string;
  preset?: Record<string, unknown>;
}

/** web W49: a connector's own logo where we have one, in place of a generic icon. Decorative:
 *  the connector's name is always next to it. */
const logo = (src: string) => function Logo(props: { "aria-hidden"?: boolean | "true" }) {
  return <img src={src} alt="" className="src-logo" {...props} />;
};

const JOB = (name: string, source: string) =>
  `version: 1\nname: ${name}\nsource:\n${source}\ninterval_minutes: 1440   # privacy-scan serve runs it daily\n`;

/** web K13: the connectors this release has, each with the job file that connects it. */
export const CONNECTORS: Connector[] = [
  { kind: "fs", category: "Files",
    name: "Folder or file share", group: "files", icon: Server,
    examples: "A local folder, or an SMB or NFS share mounted on this server",
    auth: "Read access for the scanner's account",
    template: JOB("<file-share-name>", "  kind: fs\n  root: /mnt/<share>\n  include: [\"**\"]") },
  { kind: "sftp", category: "Files",
    name: "SFTP", group: "files", icon: Server, examples: "A server's folders over SSH",
    auth: "A key or password file, and the server's pinned host key",
    template: JOB("<sftp-name>", "  kind: sftp\n  host: <host>\n  username: <user>\n  known_hosts_secret: /run/secrets/<known-hosts-file>\n  key_secret: /run/secrets/<private-key-file>\n  root: .") },
  // gap T57, T61, T62, T104: MySQL, MariaDB, Oracle, SQL Server and SAP HANA through the same
  // connector (the `mysql`, `oracle`, `mssql` and `hana` extras). SAP HANA also has its own card
  // with the SAP logo (below), the same form with its engine chosen.
  { kind: "sql", category: "Database",
    name: "SQL database", group: "databases", icon: Database,
    examples: "PostgreSQL, MySQL, MariaDB, Oracle or SQL Server: one asset per table; sampled, full or column names only",
    auth: "A read-only database user",
    template: JOB("<database-name>", "  kind: sql\n  url_secret: /run/secrets/<database-url-file>   # holds postgresql://, mysql://, oracle:// or mssql://...\n  include: [\"*\"]") },
  // gap T104: SAP HANA's own card, the SQL form with engine hana (the user asked for it 2026-12-01)
  { kind: "sql", id: "sql:hana", preset: { engine: "hana" }, category: "Database",
    name: "SAP HANA", group: "databases", icon: logo(sapLogo),
    examples: "SAP HANA or HANA Cloud tables: one asset per table; sampled, full or column names only",
    auth: "A read-only database user (the `hana` extra: SAP's hdbcli driver)",
    template: JOB("<hana-name>", "  kind: sql\n  url_secret: /run/secrets/<database-url-file>   # holds hana://user:password@host:30015\n  include: [\"*\"]") },
  { kind: "s3", category: "Storage",
    name: "Amazon S3 and compatible stores", group: "cloud", icon: logo(s3Logo),
    examples: "S3, MinIO, Ceph",
    auth: "A read-only key in a JSON file, or the default credential chain",
    template: JOB("<bucket-name>", "  kind: s3\n  bucket: <bucket>\n  prefix: \"\"\n  region: <region>\n  credentials_secret: /run/secrets/<key-file>.json") },
  { kind: "sharepoint", category: "Content",
    name: "SharePoint Online", group: "cloud", icon: FolderOpen,
    examples: "A site's document library, through Microsoft Graph",
    auth: "An app registration with read access (client credentials)",
    template: JOB("<site-name>", "  kind: sharepoint\n  tenant_id: <tenant-id>\n  client_id: <client-id>\n  client_secret_secret: /run/secrets/<client-secret-file>\n  site_hostname: <tenant>.sharepoint.com\n  site_path: sites/<site>\n  drive: Documents") },
  // gap T60
  { kind: "onedrive", category: "Content",
    name: "OneDrive", group: "cloud", icon: FolderOpen,
    examples: "One user's OneDrive for Business, through Microsoft Graph",
    auth: "An app registration with read access (client credentials)",
    template: JOB("<user>-onedrive", "  kind: onedrive\n  tenant_id: <tenant-id>\n  client_id: <client-id>\n  client_secret_secret: /run/secrets/<client-secret-file>\n  user: <user>@<tenant>.com") },
  // gap T64
  { kind: "spserver", category: "Content", name: "SharePoint Server (on-premises)", group: "files",
    icon: Server, examples: "A site's document library on your own farm, through its REST API",
    auth: "A service account with Read on the library (NTLM, over https)",
    template: JOB("<site-name>", "  kind: spserver\n  site_url: https://<sharepoint-host>/sites/<site>\n  username: '<DOMAIN>\\<service-account>'\n  password_secret: /run/secrets/<password-file>\n  library: Shared Documents") },
  // gap T63
  { kind: "m365mail", category: "Email", name: "Microsoft 365 Mail", group: "cloud", icon: logo(m365mailLogo),
    examples: "The mailboxes you list: each message, its bodies and its attachments",
    auth: "An app registration with Mail.Read, narrowed to those mailboxes",
    template: JOB("<mailboxes-name>", "  kind: m365mail\n  tenant_id: <tenant-id>\n  client_id: <client-id>\n  client_secret_secret: /run/secrets/<client-secret-file>\n  mailboxes: [<hr>@<tenant>.com]") },
  // gap T105
  { kind: "sap_rfc", category: "Database",
    name: "SAP ECC / S/4 tables (RFC)", group: "databases", icon: logo(sapLogo),
    examples: "ABAP tables (KNA1, LFA1, ADRC, BUT000, PA0002...) through RFC_READ_TABLE over https; sampled, full or field names only",
    auth: "An RFC user with display access to the tables (Basic, over https)",
    template: JOB("<system-name>", "  kind: sap_rfc\n  base_url: https://<sap-host>:<https-port>\n  sap_client: \"100\"\n  user: <rfc-user>\n  password_secret: /run/secrets/<password-file>") },
  // gap T56
  { kind: "mongodb", category: "Database",
    name: "MongoDB", group: "databases", icon: logo(mongodbLogo),
    examples: "One asset per collection; sampled, full or field names only",
    auth: "A user with the read role, its URL in a file",
    template: JOB("<cluster-name>", "  kind: mongodb\n  url_secret: /run/secrets/<mongodb-url-file>   # holds mongodb://...\n  databases: [<database>]") },
  // gap T55
  { kind: "gdrive", category: "Content",
    name: "Google Drive", group: "cloud", icon: logo(gdriveLogo),
    examples: "A folder or a shared drive; Google Docs, Sheets and Slides are exported to read",
    auth: "A service account with read-only Drive access (its JSON key in a file)",
    template: JOB("<drive-name>", "  kind: gdrive\n  credentials_secret: /run/secrets/<service-account-key>.json\n  folder_id: <folder-id-from-its-url>   # or drive_id: <shared-drive-id>") },
  // gap T54
  { kind: "salesforce", category: "CRM",
    name: "Salesforce", group: "databases", icon: logo(salesforceLogo),
    examples: "One asset per object (Contact, Lead, custom objects); sampled, full or field names only",
    auth: "A Connected App with the client credentials flow, run as a read-only user",
    template: JOB("<org-name>", "  kind: salesforce\n  login_url: https://<my-domain>.my.salesforce.com\n  client_id: <consumer-key>\n  client_secret_secret: /run/secrets/<consumer-secret-file>") },
  // gap T102
  { kind: "s4hana", category: "Database",
    name: "SAP S/4HANA", group: "databases", icon: logo(sapLogo),
    examples: "Business partners, customers and suppliers through SAP's OData APIs: one asset per entity set; sampled, full or property names only",
    auth: "A communication user (Basic) or OAuth 2.0 client credentials, over https",
    template: JOB("<system-name>", "  kind: s4hana\n  base_url: https://<s4-host>\n  # sap_client: \"100\"\n  username: <communication-user>\n  password_secret: /run/secrets/<password-file>") },
  // gap T103
  { kind: "successfactors", category: "HR",
    name: "SAP SuccessFactors", group: "databases", icon: logo(sapLogo),
    examples: "Employee data (User, PerPerson, PerEmail, PerNationalId, EmpJob...) through the OData API; sampled, full or property names only",
    auth: "OAuth 2.0 SAML bearer: the API key and the X.509 private key, which signs here and is never sent",
    template: JOB("<company-name>", "  kind: successfactors\n  api_url: https://<api-host>.successfactors.com\n  company_id: <company-id>\n  client_id: <api-key>\n  user_id: <api-user-id>\n  private_key_secret: /run/secrets/<private-key-file>") },
  // gap T101
  { kind: "firebase", category: "Database",
    name: "Firebase", group: "databases", icon: logo(firebaseLogo),
    examples: "Firestore collections, Authentication users, Storage files and Realtime Database keys; sampled, full or field names only",
    auth: "A service account with viewer roles only (its JSON key)",
    template: JOB("<project-name>", "  kind: firebase\n  project_id: <project-id>\n  credentials_secret: /run/secrets/<service-account-key-file>") },
  // gap T100
  { kind: "highspot", category: "Content",
    name: "Highspot", group: "cloud", icon: logo(highspotLogo),
    examples: "The files in the spots the API user may view: decks, documents, PDFs",
    auth: "The instance's API key and secret (API access enabled by Highspot)",
    template: JOB("<instance-name>", "  kind: highspot\n  api_url: https://api-su2.highspot.com/v1.0\n  client_key: <api-key>\n  client_secret_secret: /run/secrets/<api-secret-file>") },
  // gap T99
  { kind: "slack", category: "Chat",
    name: "Slack", group: "cloud", icon: logo(slackLogo),
    examples: "The channels your internal Slack app was added to: messages by month, and shared files",
    auth: "Your own internal app's bot token, read scopes only (direct messages are never read)",
    template: JOB("<workspace-name>", "  kind: slack\n  bot_token_secret: /run/secrets/<bot-token-file>\n  months: 12") },
  // gap T98
  { kind: "outreach", category: "CRM",
    name: "Outreach", group: "databases", icon: logo(outreachLogo),
    examples: "One asset per record type (prospects, accounts, mailings, calls); sampled, full or attribute names only",
    auth: "Sign in with Outreach in the panel: scans read as that person",
    template: JOB("<org-name>", "  kind: outreach\n  client_id: <client-id>\n  client_secret_secret: /run/secrets/<client-secret-file>\n  refresh_token_secret: /run/secrets/<refresh-token-file>   # from a sign-in; used once: prefer the web UI\n  redirect_uri: https://<this-app>/oauth/callback") },
  // gap T97
  { kind: "hubspot", category: "CRM",
    name: "HubSpot", group: "databases", icon: logo(hubspotLogo),
    examples: "One asset per object (contacts, companies, deals, notes, custom objects); sampled, full or property names only",
    auth: "A private app with read scopes only (its access token in a file)",
    template: JOB("<account-name>", "  kind: hubspot\n  access_token_secret: /run/secrets/<access-token-file>") },
];

// gap T64: every connector the catalog named is now built; the line shows only if one is not
export const NOT_AVAILABLE: string[] = [];

export const KIND_NAMES: Record<string, string> = Object.fromEntries(CONNECTORS.filter((c) => !c.preset).map((c) => [c.kind, c.name]));
/** gap T104: a card's id: its own, or its kind's. */
const cardId = (c: Connector) => c.id ?? c.kind;
/** gap T104: the card a saved source belongs to: the card whose preset its settings match, else
 *  its kind's card. */
function connectorFor(kind: string, settings?: Record<string, unknown>): Connector | undefined {
  return CONNECTORS.find((c) => c.kind === kind && c.preset
    && Object.entries(c.preset).every(([key, value]) => settings?.[key] === value))
    ?? CONNECTORS.find((c) => c.kind === kind && !c.preset);
}
/** web W88: the kinds of connector, in catalog order. */
const CATEGORIES = [...new Set(CONNECTORS.map((c) => c.category))];

/** web W105 (canvas 00c, 00d): Add a Source's two steps, the first done once a connector is chosen. */
export const ADD_STEPS = (step: 1 | 2) => [
  { label: "1 · Choose a Connector", current: step === 1, done: step > 1 },
  { label: "2 · Connect and Schedule", current: step === 2 },
];

/** web W105: what each kind of connector reaches, under its heading in Add a Source. */
const CATEGORY_LINES: Record<Category, string> = {
  Files: "Folders and file servers", Database: "Tables and collections", Storage: "Buckets and containers",
  Content: "Sites, drives and shared folders", CRM: "Records in business apps", Email: "Mailboxes",
  Chat: "Channels and messages", HR: "People records",
};

/** web W105 (canvas 00c): Add a Source, step 1: every connector by kind, searchable, each with how it
 *  signs in and how many of its sources are connected. Choosing one opens its form as step 2 (an
 *  administrator's), or its job file. The catalog on the page stays (web W91). */
function AddSourceDrawer({ admin, countOf, onPick, onClose }: {
  admin: boolean; countOf: (c: Connector) => number; onPick: (c: Connector) => void; onClose: () => void;
}) {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState<Category | null>(null);
  const words = query.trim().toLowerCase();
  const shown = CONNECTORS.filter((c) => (!category || c.category === category)
    && `${c.name} ${c.examples} ${c.category}`.toLowerCase().includes(words));
  return (
    <AccessibleDialog open drawer onClose={onClose} eyebrow="Step 1 of 2" title="Add a Source"
      description="Choose the system your data lives in." steps={ADD_STEPS(1)}
      footer={<>
        <span className="muted as-foot-note">Can't find your system? If it can export to a folder, {KIND_NAMES.fs ?? "a folder"} scans that.</span>
        <Button variant="outline" onClick={onClose}>Cancel</Button>
      </>}>
      <Input type="search" aria-label="Search connectors" placeholder={`Search ${CONNECTORS.length} connectors`}
             value={query} data-autofocus onChange={(e: { target: { value: string } }) => setQuery(e.target.value)} />
      <TabsList variant="line" className="tabs44 as-kinds" aria-label="Kind of connector">
        <TabsTrigger active={category === null} onSelect={() => setCategory(null)}>All · {CONNECTORS.length}</TabsTrigger>
        {CATEGORIES.map((c) => (
          <TabsTrigger key={c} active={category === c} onSelect={() => setCategory(c)}>
            {c} · {CONNECTORS.filter((x) => x.category === c).length}</TabsTrigger>
        ))}
      </TabsList>
      {shown.length === 0 && <p role="status" className="muted">No connector matches "{query.trim()}".</p>}
      {CATEGORIES.filter((c) => shown.some((x) => x.category === c)).map((c) => (
        <section key={c} className="as-group" aria-labelledby={`as-${c}`}>
          <h3 id={`as-${c}`} className="as-group-title"><strong>{c}</strong> · {CATEGORY_LINES[c]}</h3>
          <ul className="as-list">
            {shown.filter((x) => x.category === c).map((x) => {
              const count = countOf(x);
              return (
                <li key={cardId(x)} className="as-row">
                  <span className={`src-cat-icon src-cat-icon--${x.category.toLowerCase()}`} aria-hidden="true"><x.icon aria-hidden="true" /></span>
                  <span className="as-text"><span className="cell-strong">{x.name}</span>
                    <span className="cell-sub">{x.examples} · {x.auth}</span></span>
                  {count > 0 && <Badge variant="success">{count} connected</Badge>}
                  <Button variant="outline" aria-label={admin ? `Connect ${x.name}` : `View job file for ${x.name}`}
                          onClick={() => onPick(x)}>{admin ? "Connect" : "View Job File"}</Button>
                </li>
              );
            })}
          </ul>
        </section>
      ))}
    </AccessibleDialog>
  );
}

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

/** The job file that connects a source, for whoever adds it on the server: anyone not an
 *  administrator, or an administrator who would rather (web W24). */
function JobFileDrawer({ connector, sourceName, onClose, onBack }: {
  connector: Connector; sourceName?: string; onClose: () => void;
  /** web W105: opened from Add a Source's step 1. */
  onBack?: () => void;
}) {
  const announce = useAnnounce();
  const [name, setName] = useState(sourceName ?? connector.name);
  const existing = sourceName !== undefined;
  const text = jobFile(connector, name);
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
  return (
    <AccessibleDialog open drawer onClose={onClose} icon={<connector.icon aria-hidden="true" />}
      eyebrow={onBack ? "Step 2 of 2" : `${connector.category} connector`} steps={onBack ? ADD_STEPS(2) : undefined}
      title={existing ? `Job File for ${sourceName}` : `Add ${connector.name} With a Job File`}
      description={existing ? "A template for this kind of source. The file the server runs is the one your admin saved."
        : "Give this file to your server admin to add the source."}
      footer={
        <>
          {onBack ? <Button variant="ghost" onClick={onBack}><ChevronLeft aria-hidden="true" />Back</Button> : <span />}
          <span className="ad-foot-actions">
            <Button variant="outline" onClick={() => void copy()}><Copy aria-hidden="true" />Copy Job File</Button>
            <Button variant="default" data-autofocus onClick={download}><Download aria-hidden="true" />Download .yaml</Button>
          </span>
        </>
      }>
      <div role="note" className="src-note">
        <Lock aria-hidden="true" />
        <span>Access: {connector.auth}. Secrets stay in files the job names; they are never typed into this page.</span>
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
        <JobFile text={text} label={`Job file for ${connector.name}`} />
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
    </AccessibleDialog>
  );
}

const codeOf = (caught: unknown) => (caught instanceof ApiError ? caught.code : "unexpected_error");

/** web W99 (canvas 00b): why a run failed, as the person fixing it sees it. A sign-in the source
 *  refused needs Reconnect; a source that can't be reached needs a Retry once it's back. */
export function problemOf(code: string | null | undefined): "signin" | "unreachable" | "other" {
  if (!code) return "other";
  if (code.endsWith("_auth_failed") || ["token_expired", "oauth_no_refresh_token", "oauth_grant_unusable",
      "oauth_exchange_failed", "source_credentials_invalid", "source_credentials_missing"].includes(code)) return "signin";
  if (code.endsWith("_unreachable") || code.endsWith("_connect_failed")
      || ["connect_timeout", "login_timeout", "api_unreachable"].includes(code)) return "unreachable";
  return "other";
}

type SourceStateKey = "scanning" | "queued" | "signin" | "unreachable" | "failed" | "partial" | "never" | "connected";
/** web W99 (canvas 00b): a source's state in words, scanning and queued first. */
export function sourceState(s: SourceView, going?: string): { key: SourceStateKey; label: string;
                                                              variant: string; bad: boolean } {
  if (going === s.name) return { key: "scanning", label: "Scanning now", variant: "info", bad: false };
  if (s.scan_requested) return { key: "queued", label: "Queued", variant: "secondary", bad: false };
  if (s.status === "failing") {
    const problem = problemOf(s.latest_run?.error_code);
    return problem === "signin" ? { key: "signin", label: "Sign-in failed", variant: "destructive", bad: true }
      : problem === "unreachable" ? { key: "unreachable", label: "Can't reach", variant: "destructive", bad: true }
      : { key: "failed", label: "Last run failed", variant: "destructive", bad: true };
  }
  if (s.status === "never_run") return { key: "never", label: "Not scanned yet", variant: "secondary", bad: false };
  if (s.status === "partial") return { key: "partial", label: "Partial scan", variant: "secondary", bad: false };
  return { key: "connected", label: "Connected", variant: "success", bad: false };
}

/** web W99 (canvas 00b "12,480 files"): what one of a source's assets is. */
const ASSET_UNITS: Record<string, [string, string]> = {
  fs: ["file", "files"], sftp: ["file", "files"], s3: ["file", "files"], sharepoint: ["file", "files"],
  onedrive: ["file", "files"], spserver: ["file", "files"], gdrive: ["file", "files"], highspot: ["file", "files"],
  sql: ["table", "tables"], db2i: ["table", "tables"], sap_rfc: ["table", "tables"],
  salesforce: ["object", "objects"], hubspot: ["object", "objects"], outreach: ["object", "objects"],
  s4hana: ["object", "objects"], successfactors: ["object", "objects"],
  mongodb: ["collection", "collections"], m365mail: ["message", "messages"],
};
export const assetCount = (kind: string, n: number) => {
  const [one, many] = ASSET_UNITS[kind] ?? ["item", "items"];
  return `${format(n)} ${n === 1 ? one : many}`;
};

/** web W48: a queued scan says what it waits for: the worker scans one source at a time. */
export function queuedText(name: string, going: string | undefined): string {
  return going && going !== name ? `Scan queued · waits for ${going} to finish` : "Scan queued";
}

/** web W42: a connection's state in a catalog card's footer (web W99: the row's words). */
function stateOf(s: SourceView, going?: string): { text: string; bad: boolean } {
  const state = sourceState(s, going);
  return { text: state.key === "queued" ? queuedText(s.name, going) : state.label, bad: state.bad };
}


export function Sources() {
  const { data, error, refresh } = usePoll(api.sources, 30_000);
  // web W48: the source being scanned now, which a queued one waits for
  const going = usePoll(() => api.sourceRuns(1), 10_000).data?.runs.find((r) => r.status === "running")?.source;
  const announce = useAnnounce();
  const can = useCan();
  const admin = can("admin");
  // web W91 (asked 2026-11-30): the catalog is on the page, full width, and a connector's set-up or
  // configuration opens in the side panel; web W105: Add Source opens Add a Source over the page
  const [catalogCategory, setCatalogCategory] = useState<string | null>(null);
  const [catalogQuery, setCatalogQuery] = useState("");
  const tableRef = useRef<HTMLElement>(null);
  const [jobFor, setJobFor] = useState<{ connector: Connector; sourceName?: string; back?: boolean } | null>(null);
  // web W105 (canvas 00c): Add Source opens Add a Source; a connector chosen there is its step 2
  const [adding, setAdding] = useState(false);
  // web W24: an admin's forms and saved sources
  const [forms, setForms] = useState<SourceForms | null>(null);
  const [saved, setSaved] = useState<SavedSource[]>([]);
  const [editing, setEditing] = useState<{ form: SourceForm; connector: Connector; existing?: SavedSource; back?: boolean } | null>(null);
  const loadSaved = () => { if (admin) api.savedSources().then((r) => setSaved(r.saved_sources)).catch(() => setSaved([])); };
  useEffect(() => {
    if (!admin) return;
    api.sourceForms().then(setForms).catch(() => setForms(null));
    loadSaved();
  }, [admin]);  // eslint-disable-line react-hooks/exhaustive-deps
  const formFor = (kind: string) => forms?.kinds.find((f) => f.kind === kind);
  /** An admin sets a source up with its form (web W44: a folder too, the picker in its panel);
   *  anyone else, or an admin without the forms, gets the job file. */
  function setUp(c: Connector, back = false) {
    const form = formFor(c.kind);
    if (admin && form) setEditing({ form, connector: c, back });
    else setJobFor({ connector: c, back });
  }
  function edit(name: string) {
    const existing = saved.find((x) => x.name === name);
    const form = existing && formFor(existing.kind);
    const connector = existing && connectorFor(existing.kind, existing.settings);
    if (existing && form && connector) setEditing({ form, connector, existing });
  }
  const refreshAll = () => { void refresh(); loadSaved(); };
  async function scanNow(s: { name: string; job_file?: boolean }) {
    try {
      await (s.job_file ? api.scanJobSource(s.name) : api.scanSavedSource(s.name));  // web W23
      announce(`Scan of ${s.name} requested.`);
      refreshAll();
    } catch (caught) {
      const copy = errorCopy(codeOf(caught));
      announce(`${copy.title} ${copy.fix}`);
    }
  }
  // web W93: Schedule on a saved source's row: date, time, how often, which days
  const [scheduling, setScheduling] = useState<{ source: SourceView; value: ScheduleValue } | null>(null);
  async function saveSchedule() {
    if (!scheduling) return;
    const { source, value } = scheduling;
    try {
      const after = await api.setScanSchedule(source.name, scheduleBody(value));
      setScheduling(null);
      announce(after.next_scan_ms ? `Schedule saved for ${source.name}. Next scan ${formatDateTime(after.next_scan_ms)}.`
        : `Schedule saved for ${source.name}. It is scanned only when asked.`);
      refreshAll();
    } catch (caught) {
      const copy = errorCopy(codeOf(caught));
      announce(`${copy.title} ${copy.fix}`);
    }
  }
  // web W23: the on/off switch for a saved source's schedule
  async function switchSchedule(s: SourceView, on: boolean) {
    try {
      await api.setSavedSchedule(s.name, on);
      announce(on ? `${s.name} runs on its schedule again.` : `${s.name} won't run on its schedule. Scan Now still runs it.`);
      refreshAll();
    } catch (caught) {
      const copy = errorCopy(codeOf(caught));
      announce(`${copy.title} ${copy.fix}`);
    }
  }
  const [query, setQuery] = useState("");
  // web W42: My Connections narrowed to one connector, from its card
  const [kindFilter, setKindFilter] = useState<string | null>(null);
  const all = data?.sources ?? [];
  const list = all.filter((s) => s.name.toLowerCase().includes(query.trim().toLowerCase())
    && (!kindFilter || s.kind === kindFilter));
  const failing = all.filter((s) => s.status === "failing").length;
  const waiting = admin ? saved.filter((x) => !all.some((s) => s.name === x.name)) : [];
  const connections = all.length + waiting.length;
  /** web W42: a connector's connections, as its card's footer says them. */
  const settingsOf = (name: string) => saved.find((x) => x.name === name)?.settings;
  const onCard = (c: Connector, kind: string, name: string) =>
    kind === c.kind && connectorFor(kind, settingsOf(name)) === c;  // gap T104
  const connectionsOf = (c: Connector) => [
    ...all.filter((s) => onCard(c, s.kind, s.name)).map((s) => ({ name: s.name, ...stateOf(s, going) })),
    ...waiting.filter((x) => onCard(c, x.kind, x.name))
      .map((x) => ({ name: x.name, text: x.scan_requested ? queuedText(x.name, going) : "Not scanned yet", bad: false })),
  ];

  return (
    <>
      {/* web W88 (the canvas's Sources): connected sources first, then the connectors; web W91: the
          catalog is on the page (it was cramped in a drawer), a connector's form in the side panel. */}
      <PageHeader title="Sources" meta="Connect the places your files and records live, so you can scan them for sensitive data."
        actions={<Button variant="default" size="xl" onClick={() => setAdding(true)}><Plus aria-hidden="true" />Add Source</Button>} />

      {error && !data && <p role="alert" className="inline-error">{errorCopy(error.code).title}</p>}


      {(
        <>
          <section ref={tableRef} aria-labelledby="src-title" className="card ov-table-card src-table-card" aria-busy={!data}>
            <div className="section-bar section-pad-x">
              <div>
                <h2 id="src-title" className="section-title">Connected Sources · {all.length}</h2>
                {data && (
                  <p className="page-lede">
                    {all.length === 0 ? "None yet. Set one up from Available Connectors below."
                      : `${all.length - failing} working normally.${failing ? ` ${failing} ${failing === 1 ? "needs" : "need"} you to fix a connection problem.` : ""}`}
                  </p>
                )}
              </div>
              {all.length > 0 && (
                <Input type="search" aria-label="Search connected sources" placeholder="Search sources" className="src-search"
                       value={query} onChange={(e: { target: { value: string } }) => setQuery(e.target.value)} />
              )}
            </div>
            {kindFilter && (
              <p className="section-pad-x src-kind-filter">
                <span className="src-cat-chip">Showing {KIND_NAMES[kindFilter] ?? kindFilter} only</span>
                <Button variant="ghost" size="sm" onClick={() => setKindFilter(null)}><X aria-hidden="true" />Show All</Button>
              </p>
            )}
            {all.length === 0 && data && (
              <p className="section-pad-x"><Button variant="outline" onClick={() => setAdding(true)}>Add Source</Button></p>
            )}
            {all.length > 0 && list.length === 0 && <p className="cell-sub section-pad-x">No source matches “{query.trim()}”.</p>}
            {list.length > 0 && (
              <div className="table-scroll">
                <Table aria-label="Connected sources">
                  <TableHeader>
                    <TableRow>
                      <TableHead className="cell-first">Source</TableHead>
                      <TableHead className="src-type-col">Connector Type</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead className="num">Files or Records</TableHead>
                      <TableHead className="num">Sensitive Found</TableHead>
                      <TableHead>Last Scan</TableHead>
                      <TableHead className="cell-last"><span className="sr-only">Actions</span></TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {list.map((s) => {
                      const problem = s.status === "failing" && s.latest_run?.error_code ? errorCopy(s.latest_run.error_code) : null;
                      const connector = connectorFor(s.kind, settingsOf(s.name));  // gap T104
                      const state = sourceState(s, going);  // web W99
                      const editable = s.saved_source && admin && saved.some((x) => x.name === s.name);
                      const scannable = !!(s.saved_source || s.folder_source || (s.job_file && s.scheduler_running));
                      const more: MenuAction[] = [
                        ...(scannable && admin && state.key === "signin" && editable
                          ? [{ label: "Scan Now", onSelect: () => void scanNow(s) }] : []),
                        ...(s.saved_source && admin ? [{ label: "Schedule", onSelect: () => setScheduling({ source: s,
                          value: scheduleValueOf({ schedule: s.schedule.at, interval_minutes: s.schedule.interval_minutes }) }) }] : []),
                        ...(editable && state.key !== "signin" ? [{ label: "Configure", onSelect: () => edit(s.name) }] : []),
                        ...(connector && !s.folder_source && !s.saved_source
                          ? [{ label: "View Job File", onSelect: () => setJobFor({ connector, sourceName: s.name }) }] : []),
                        { label: "Findings", to: `/findings?scope=sources&source=${encodeURIComponent(s.id)}` },
                      ];
                      return (
                        <TableRow key={s.id}>
                          <TableCell className="cell-first">
                            <span className="cell-stack"><span className="cell-strong">{s.name}</span><span className="cell-sub">{KIND_NAMES[s.kind] ?? s.kind}</span></span>
                          </TableCell>
                          <TableCell className="src-type-col">{connector?.category ?? "—"}</TableCell>
                          <TableCell>
                            <span className="cell-stack src-status">
                              <Badge variant={state.variant}>{state.label}</Badge>
                              {problem && <span className="src-problem">{problem.title} {problem.fix}</span>}
                            </span>
                          </TableCell>
                          <TableCell className="num">{assetCount(s.kind, s.assets_scanned)}</TableCell>
                          <TableCell className="num cell-strong">{format(s.values)}</TableCell>
                          <TableCell className="src-scan-cell">
                            <span className="cell-stack">
                              {/* web W99: how long ago, the date and time on hover; scanning and queued in words */}
                              <span>{state.key === "scanning" ? "Scanning now"
                                : state.key === "queued" ? queuedText(s.name, going)
                                : s.latest_run ? <time dateTime={new Date(s.latest_run.started_ms).toISOString()}
                                                       title={formatDateTime(s.latest_run.started_ms)}>
                                    {formatAgo(s.latest_run.started_ms)}</time> : "—"}</span>
                              <span className="cell-sub">{s.schedule_on === false ? "Schedule off"
                                : s.schedule.at ? describeSchedule(s.schedule.at)  // web W93
                                : scheduleText(s.schedule)} · {s.saved_source || s.folder_source ? "added in this app" : "from job file"}</span>
                              {s.schedule_on !== false && s.saved_source && s.next_run_ms !== null && (
                                <span className="cell-sub">next {formatDateTime(s.next_run_ms)}</span>
                              )}
                              {s.latest_test && <span className="cell-sub" title={formatDateTime(s.latest_test.created_ms)}>
                                Connection test {s.latest_test.ok ? "passed" : "failed"} · {formatAgo(s.latest_test.created_ms)}
                              </span>}
                              {s.latest_run && s.latest_run.status !== "completed" && s.last_completed_ms !== null && (
                                <span className="cell-sub" title={formatDateTime(s.last_completed_ms)}>
                                  Last completed scan · {formatAgo(s.last_completed_ms)}
                                </span>
                              )}
                              {s.saved_source && (s.schedule.interval_minutes !== null || s.schedule.at) && (
                                <label className="src-schedule-switch cell-sub">
                                  <Switch checked={s.schedule_on !== false} disabled={!admin}
                                          onCheckedChange={(on: boolean) => void switchSchedule(s, on)}
                                          aria-label={`Run ${s.name} on its schedule`} />
                                  On schedule
                                </label>
                              )}
                            </span>
                          </TableCell>
                          <TableCell className="cell-last src-actions-cell">
                            {/* web W99 (canvas 00b): one action for the state, the rest under "⋯" */}
                            <span className="src-actions">
                              {state.key === "scanning" || state.key === "queued"
                                ? <Button variant="outline" as={Link} to="/scans" aria-label={`View scan of ${s.name}`}>View Scan</Button>
                                : state.key === "signin" && editable
                                ? <Button variant="default" aria-label={`Reconnect ${s.name}`} onClick={() => edit(s.name)}>Reconnect</Button>
                                : scannable && (state.bad
                                  ? <Button variant="outline" aria-label={`Retry ${s.name}`} disabled={!admin}
                                            onClick={() => void scanNow(s)}>Retry</Button>
                                  : <Button variant="outline" aria-label={`Scan ${s.name} now`} disabled={!admin}
                                            onClick={() => void scanNow(s)}>Scan Now</Button>)}
                              <ActionMenu label={`More actions for ${s.name}`} actions={more} />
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

          {waiting.length > 0 && (
            <section aria-labelledby="waiting-title" className="card section-pad">
              <h2 id="waiting-title" className="section-title">Added, Not Scanned Yet</h2>
              <ul className="src-waiting">
                {waiting.map((x) => (
                  <li key={x.name} className="src-row">
                    <span className="cell-stack src-row-text">
                      <span className="cell-strong">{x.name}</span>
                      <span className="cell-sub">{formFor(x.kind)?.label ?? x.kind} · {x.scan_requested
                        ? queuedText(x.name, going).replace(/^Scan/, "scan") : "no scan yet"}</span>
                    </span>
                    <span className="src-actions">
                      <Button variant="outline" aria-label={`Scan ${x.name} now`} disabled={x.scan_requested}
                              onClick={() => void scanNow(x)}>Scan Now</Button>
                      <Button variant="outline" aria-label={`Configure ${x.name}`} onClick={() => edit(x.name)}>Configure</Button>
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}

      {/* web W91: every connector on the page, full width, searchable and by kind; Set Up and
          Configure open the connector's own form in the side panel (unchanged) */}
      <section aria-labelledby="conn-title" className="card section-pad src-catalog">
        <div>
          <h2 id="conn-title" className="src-catalog-title">Available Connectors</h2>
          <p className="page-lede">
            {admin ? "Set a source up with its credentials, test the connection and save it. Credentials are kept encrypted and never shown again; the scanner only asks for read access."
              : "Sources are added by an administrator. View Job File shows what a source needs; an administrator can set it up here with its credentials."}
          </p>
        </div>
        <div className="src-catalog-tools">
          <Input type="search" aria-label="Search connectors" placeholder="Search connectors" value={catalogQuery}
                 onChange={(e: { target: { value: string } }) => setCatalogQuery(e.target.value)} />
          <TabsList variant="line" className="tabs44" aria-label="Kind of connector">
            <TabsTrigger active={catalogCategory === null} onSelect={() => setCatalogCategory(null)}>All {CONNECTORS.length}</TabsTrigger>
            {CATEGORIES.map((c) => (
              <TabsTrigger key={c} active={catalogCategory === c} onSelect={() => setCatalogCategory(c)}>
                {c} {CONNECTORS.filter((x) => x.category === c).length}</TabsTrigger>
            ))}
          </TabsList>
        </div>
        <ul className="src-cat-grid">
          {/* Connected connectors first, each marked, with its connections named (web W42) */}
          {[...CONNECTORS].filter((c) => (!catalogCategory || c.category === catalogCategory)
            && `${c.name} ${c.examples}`.toLowerCase().includes(catalogQuery.trim().toLowerCase())).sort((a, b) => Number(connectionsOf(b).length > 0) - Number(connectionsOf(a).length > 0))
            .map((c) => {
            const mine = connectionsOf(c);
            const one = mine.length === 1 ? mine[0] : null;
            const configurable = admin && one !== null && c.kind !== "fs" && saved.some((x) => x.name === one.name);
            const shown = all.some((s) => onCard(c, s.kind, s.name));  // in the My Connections table
            return (
              <li key={cardId(c)} className={mine.length ? "card src-cat-card src-cat-card--connected" : "card src-cat-card"}>
                <div className="src-cat-top">
                  <span className={`src-cat-icon src-cat-icon--${c.category.toLowerCase()}`} aria-hidden="true"><c.icon aria-hidden="true" /></span>
                  <span className="src-cat-chips">
                    {mine.length > 0 && (
                      <span className="src-cat-connected"><CircleCheck aria-hidden="true" />
                        Connected{mine.length > 1 ? ` · ${mine.length}` : ""}</span>
                    )}
                    <span className="src-cat-chip">{c.category}</span>
                  </span>
                </div>
                <h3 className="src-cat-name">{c.name}</h3>
                <p className="src-cat-desc">{c.examples}</p>
                {mine.length > 1 && (
                  <ul className="src-cat-conns" aria-label={`Connections to ${c.name}`}>
                    {mine.slice(0, 3).map((m) => (
                      <li key={m.name}><span className="cell-strong">{m.name}</span>
                        <span className={m.bad ? "src-cat-state--bad" : "muted"}> · {m.text}</span></li>
                    ))}
                    {mine.length > 3 && <li className="muted">and {mine.length - 3} more</li>}
                  </ul>
                )}
                <div className="src-cat-foot">
                  {mine.length === 0 ? <span className="src-cat-state">Available</span>
                    : one && !shown ? <span className={one.bad ? "src-cat-state src-cat-state--bad" : "src-cat-state"}>{one.name} · {one.text}</span>
                    : (
                      <button type="button" className="src-cat-view"
                              onClick={() => { setKindFilter(c.kind); setQuery(""); tableRef.current?.scrollIntoView?.({ behavior: "smooth" }); }}>
                        {one ? <>{one.name} · <span className={one.bad ? "src-cat-state--bad" : undefined}>{one.text}</span></>
                          : `View ${mine.length} connections`}
                      </button>
                    )}
                  {configurable && one ? (
                    <Button variant="outline" aria-label={`Configure ${one.name}`} onClick={() => edit(one.name)}>Configure</Button>
                  ) : admin ? (
                    <Button variant="outline" aria-label={`Set up ${c.name}`} onClick={() => setUp(c)}>Set Up</Button>
                  ) : (
                    <Button variant="outline" aria-label={`View job file for ${c.name}`} onClick={() => setUp(c)}>View Job File</Button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
        {NOT_AVAILABLE.length > 0 && (
          <p className="cell-sub">Not available in this release: {NOT_AVAILABLE.join(", ")}.</p>
        )}
        <p className="cell-sub">We never change files in your source. Redacted copies of a source are made from the command
          line (privacy-scan redact or transform).</p>
      </section>

      {scheduling && (  // web W93
        <AccessibleDialog open onClose={() => setScheduling(null)} title={`Schedule for ${scheduling.source.name}`}
          description="When this source is scanned on its own. Scan Now still scans it at any time."
          footer={<>
            <Button variant="outline" data-autofocus onClick={() => setScheduling(null)}>Cancel</Button>
            <Button variant="default" onClick={() => void saveSchedule()}>Save Schedule</Button>
          </>}>
          <ScheduleEditor value={scheduling.value} idPrefix="src-sched"
                          onChange={(value) => setScheduling({ ...scheduling, value })} />
        </AccessibleDialog>
      )}
      {adding && <AddSourceDrawer admin={admin} countOf={(c) => connectionsOf(c).length} onClose={() => setAdding(false)}
                                  onPick={(c) => { setAdding(false); setUp(c, true); }} />}
      {jobFor && <JobFileDrawer connector={jobFor.connector} sourceName={jobFor.sourceName} onClose={() => setJobFor(null)}
                                onBack={jobFor.back ? () => { setJobFor(null); setAdding(true); } : undefined} />}
      {editing && (
        <SourceDialog form={editing.form} connector={editing.connector} existing={editing.existing}
                      keyConfigured={forms?.key_configured ?? false} refLimits={forms?.secret_refs}
                      onClose={() => setEditing(null)} onSaved={refreshAll}
                      onBack={editing.back ? () => { setEditing(null); setAdding(true); } : undefined}
                      onJobFile={editing.existing ? undefined : () => {
                        const connector = editing.connector;
                        setEditing(null);
                        setJobFor({ connector, back: editing.back });
                      }} />
      )}
    </>
  );
}
