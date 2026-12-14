/**
 * Upload Files (Main.dc.html) with ui design 1B / ui DT5: limits and accepted types
 * come from GET /v1/limits; every file row carries a capability badge; files
 * that can't be accepted are not added, with the reason, before any byte is sent.
 *
 * web W7 (PRD U4, U9): the files live in the uploads store (upload-queue/UploadQueue.tsx), so uploads
 * keep running after Continue to Configure. A file can be cancelled while it uploads; a
 * folder is one row with its combined progress; the meter shows the upload's size against
 * its limit; the person names the upload.
 */
import { ArrowDown, ArrowRight, CircleAlert, CircleX, CloudUpload, Database, File as FileIcon, Folder, Plus, RotateCcw, X } from "lucide-react";
import { type ChangeEvent, type DragEvent, useEffect, useRef, useState } from "react";
import { RoleBanner, useCan } from "../session/SessionGate";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { api } from "../api/client";
import type { Limits } from "../api/types";
import { SourceMode } from "../components/SourceMode";
import { Steps } from "../components/Steps";
import { errorCopy } from "../copy/errors";
import { Badge, Button, Input, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { formatBytes } from "../format";
import { usePoll } from "../hooks/usePoll";
import { CAPABILITY, StatusBadge } from "../status/badges";
import { type Item, maxBytesFor, useUploads } from "../upload-queue/UploadQueue";
import { PageHeader } from "../components/PageHeader";

export { capabilityOf, maxBytesFor } from "../upload-queue/UploadQueue";

const TYPE_NAMES: Record<string, string> = {
  ".pdf": "PDF document", ".docx": "Word document", ".txt": "Text file", ".csv": "CSV table",
  ".xlsx": "Excel workbook", ".png": "Image (PNG)", ".jpg": "Image (JPEG)",
  ".jpeg": "Image (JPEG)", ".tif": "Image (TIFF)", ".tiff": "Image (TIFF)", ".json": "JSON",
  ".jsonl": "JSON lines", ".xml": "XML", ".yaml": "YAML", ".yml": "YAML", ".eml": "Email",
  ".log": "Log file", ".parquet": "Parquet table", ".avro": "Avro records",
  ".msg": "Outlook email",
  // web W18
  ".pptx": "PowerPoint deck", ".html": "Web page", ".htm": "Web page", ".rtf": "Rich text",
  ".xls": "Excel 97-2003 workbook", ".bmp": "Image (BMP)", ".gif": "Image (GIF)", ".webp": "Image (WEBP)",
  ".zip": "ZIP archive",  // web W19
  ".heic": "Image (HEIC)", ".heif": "Image (HEIF)",  // web W108
  ".svg": "Drawing (SVG)",  // web W123
  ".dcm": "Medical image (DICOM)",  // web W125
  ".doc": "Word 97-2003 document",  // web W126
  ".ppt": "PowerPoint 97-2003 deck",  // web W127
};
const typeName = (ext: string) => TYPE_NAMES[ext] ?? (ext ? ext.slice(1).toUpperCase() : "Unknown");
/** web W72: the canvas tints a file's icon by its kind. */
const KINDS: Record<string, string> = {
  ".pdf": "pdf", ".xlsx": "sheet", ".xls": "sheet", ".csv": "sheet", ".parquet": "sheet", ".avro": "sheet",
  ".png": "image", ".jpg": "image", ".jpeg": "image", ".tif": "image", ".tiff": "image", ".bmp": "image",
  ".gif": "image", ".webp": "image", ".heic": "image", ".heif": "image", ".svg": "image", ".dcm": "image", ".zip": "archive", ".docx": "doc", ".doc": "doc", ".pptx": "doc", ".ppt": "doc", ".rtf": "doc",
  ".eml": "mail", ".msg": "mail",
};
const kindOf = (ext: string) => KINDS[ext] ?? "text";

function capabilityNote(item: Item, limits: Limits): string | null {
  if (item.capability === "scan_only") {
    return limits.redactable_extensions.includes(item.ext)
      ? `Scanned only: redacted copies are made of files up to ${formatBytes(limits.max_redact_bytes)}.`
      : "Redaction for this type isn't available yet.";
  }
  if (item.capability === "too_large") {
    return `Max ${formatBytes(maxBytesFor(item.ext, limits))} per ${item.ext.slice(1).toUpperCase()} file.`;
  }
  return null;
}

function listTypes(extensions: string[]): string {
  const names = extensions.map((e) => e.slice(1).toUpperCase());
  return names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)}` : names.join("");
}

const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

/** One table row: a file, or every file picked from one folder. */
type Row = { kind: "file"; item: Item } | { kind: "folder"; name: string; items: Item[] };

function rowsOf(items: Item[]): Row[] {
  const rows: Row[] = [];
  const folders = new Map<string, Item[]>();
  for (const item of items) {
    if (!item.folder) { rows.push({ kind: "file", item }); continue; }
    let group = folders.get(item.folder);
    if (!group) {
      group = [];
      folders.set(item.folder, group);
      rows.push({ kind: "folder", name: item.folder, items: group });
    }
    group.push(item);
  }
  return rows;
}

/** Bytes sent so far: stored files whole, the one uploading in part. */
const sentOf = (items: Item[]) => items.reduce((sum, i) =>
  sum + (i.status === "done" ? i.size : i.status === "uploading" ? (i.size * i.pct) / 100 : 0), 0);

/** "2 min left" from the rate so far, once there is one worth trusting. */
function timeLeft(items: Item[], now: number): string | null {
  const started = Math.min(...items.map((i) => i.startedMs ?? Infinity));
  const sent = sentOf(items);
  const total = items.reduce((sum, i) => sum + i.size, 0);
  const elapsed = (now - started) / 1000;
  if (!Number.isFinite(started) || elapsed < 3 || sent <= 0 || sent >= total) return null;
  const seconds = ((total - sent) / sent) * elapsed;
  return seconds < 60 ? "under a minute left" : `${Math.ceil(seconds / 60)} min left`;
}

export function Upload() {
  const navigate = useNavigate();
  // web W87: upload files, or one connected source (?source=name picks it)
  const [params] = useSearchParams();
  const [mode, setMode] = useState<"upload" | "source">(params.has("source") ? "source" : "upload");
  const { data: limits, error: limitsError } = usePoll(api.limits, null);
  const uploads = useUploads();
  const { items, notAdded, scanId, inFlight } = uploads;
  const [dragging, setDragging] = useState(false);  // web W72: the drop area's drag-over state
  const [problem, setProblem] = useState<string | null>(null);
  const canRun = useCan()("reviewer");
  // web W113: in source mode the header's Continue to Configure is the source mode's own
  const [sourceNext, setSourceNext] = useState<{ enabled: boolean; go: () => void } | null>(null);

  // Files dropped before the limits arrive wait here instead of being lost.
  const early = useRef<File[]>([]);
  useEffect(() => {
    if (limits && early.current.length) {
      const waiting = early.current;
      early.current = [];
      uploads.add(waiting, limits);
    }
  }, [limits, uploads]);

  function addFiles(list: FileList | File[]) {
    setProblem(null);
    if (!limits) early.current.push(...list);
    else uploads.add(list, limits);
  }

  async function remove(keys: number[]) {
    setProblem(await uploads.remove(keys));
  }

  async function cancel() {
    await uploads.discard();
    navigate("/scans");
  }

  // PRD U9: the name is saved before leaving for Configure
  async function goNext() {
    if (!scanId) return;
    const failed = await uploads.saveName();
    if (failed) { setProblem(failed); return; }
    navigate(`/scans/${scanId}/configure`);
  }

  // PRD U1: drop files or a folder, or pick them
  function onDrop(event: DragEvent) {
    event.preventDefault();
    if (event.dataTransfer.files.length) addFiles(event.dataTransfer.files);
  }

  // The time left moves with the clock, not only with progress events.
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!inFlight) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [inFlight]);

  const done = items.filter((i) => i.status === "done");
  const redactable = done.filter((i) => i.capability === "scan_and_redact").length;
  // web W7: continue while files finish uploading; Start Detection waits for them
  const canContinue = scanId !== null && items.some((i) => i.status !== "error");
  const used = items.filter((i) => i.status !== "error").reduce((sum, i) => sum + i.size, 0);

  if (!canRun) {
    return (
      <>
        <PageHeader title="Choose What to Scan" />
        <RoleBanner need="reviewer" what="Uploading files and starting a scan" />
      </>
    );
  }

  return (
    <>
      <PageHeader title="Choose What to Scan"
        crumbs={<nav aria-label="Breadcrumb" className="breadcrumb">
          <a href="/scans" onClick={(e) => { e.preventDefault(); navigate("/scans"); }}>Scans</a>
          <span aria-hidden="true"> · </span>New Scan
        </nav>}
        meta="Pick where the data is: files you upload, or a database, app or storage you have connected."
        actions={mode === "upload" ? <Button variant="default" size="xl" disabled={!canContinue} onClick={() => void goNext()}>
          Continue to Configure<ArrowRight aria-hidden="true" />
        </Button> : sourceNext ? <Button variant="default" size="xl" disabled={!sourceNext.enabled} onClick={sourceNext.go}>
          Continue to Configure<ArrowRight aria-hidden="true" />
        </Button> : undefined} />

      <Steps current={1} />

      {/* web W87: the canvas's "Where is the data?" */}
      <section aria-labelledby="where-title" className="card section-pad">
        <div className="section-head">
          <h2 id="where-title" className="section-title">Where is the data?</h2>
          <p className="muted section-lede">A scan looks at one place at a time. You can run another scan for a different place afterwards.</p>
        </div>
        <div role="group" aria-labelledby="where-title" className="where-cards">
          <button type="button" className="where-card" aria-pressed={mode === "upload"} onClick={() => setMode("upload")}>
            <CloudUpload aria-hidden="true" /><b>Upload Files</b>
            <span className="muted">PDF, Word, Excel, CSV, email, images and ZIP files from your computer.</span>
          </button>
          <button type="button" className="where-card" aria-pressed={mode === "source"} onClick={() => setMode("source")}>
            <Database aria-hidden="true" /><b>A Connected Source</b>
            <span className="muted">A database, business app, file storage or mailbox you have already connected: PostgreSQL, Salesforce, Amazon S3, Microsoft 365 and more.</span>
          </button>
          <Link className="where-card where-card--link" to="/sources">
            <Plus aria-hidden="true" /><b>Connect a New Source</b>
            <span className="muted">Not listed yet? Add a database, app or storage in Sources, then come back to scan it.</span>
          </Link>
        </div>
      </section>

      {mode === "source" ? <SourceMode initial={params.get("source") ?? undefined} initialObject={params.get("object") ?? undefined}
                                         onNext={setSourceNext} /> : <>
      {limitsError && <p role="alert" className="inline-error">
        <CircleAlert aria-hidden="true" />{errorCopy(limitsError.code).title}</p>}

      {/* web W72 (the canvas's Upload Drop Area): the whole area picks files; a drag over it says so */}
      <section aria-labelledby="drop-title" className="card"
               style={{ padding: 20, display: "flex", flexDirection: "column", gap: 14 }}>
        <h2 id="drop-title" className="section-title">Add your files</h2>
        <div className={dragging ? "drop drop--over" : "drop"}
             onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
             onDragLeave={() => setDragging(false)}
             onDrop={(e) => { setDragging(false); onDrop(e); }}>
          <span className="drop-icon">{dragging ? <ArrowDown aria-hidden="true" /> : <CloudUpload aria-hidden="true" />}</span>
          <p className="drop-title">{dragging ? "Release to add the files" : <>Drop files or a folder here, or <span className="drop-browse">browse</span></>}</p>
          <p className="muted" style={{ margin: 0, fontSize: 14, maxWidth: 560 }}>
            Files are stored encrypted on this machine and read only when you start the scan, to look for the
            data types you choose next. Nothing is changed until you approve redaction.
          </p>
          <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "center", gap: 12 }}>
            <label className="browse">
              <input type="file" multiple className="sr-only" disabled={!limits}
                     onChange={(e) => { if (e.target.files) addFiles(e.target.files); e.target.value = ""; }} />
              <FileIcon aria-hidden="true" />Browse Files
            </label>
            <label className="browse">
              <input type="file" multiple className="sr-only" disabled={!limits}
                     {...{ webkitdirectory: "" }}
                     onChange={(e) => { if (e.target.files) addFiles(e.target.files); e.target.value = ""; }} />
              <Folder aria-hidden="true" />Browse Folder
            </label>
          </div>
        </div>
        {limits && (
          <div className="up-limits muted">
            <span><strong className="em">Accepted:</strong> {listTypes(limits.accepted_extensions)}.</span>
            <span><strong className="em">Limit:</strong> {formatBytes(limits.max_file_bytes)} per file,
              or {formatBytes(limits.max_large_file_bytes)} for {listTypes(limits.large_file_extensions)};
              {" "}{formatBytes(limits.max_upload_bytes)} and {limits.max_upload_files.toLocaleString("en-US")} files
              per upload.</span>
            <span className="up-limits-note"><strong className="em">Redacted copies:</strong> {listTypes(limits.redactable_extensions)} in
              this release; other types are scanned only.</span>
          </div>
        )}
        <div className="upload-name">
          <label htmlFor="upload-name" className="em">Upload name</label>
          <Input id="upload-name" maxLength={200} value={uploads.name} autoComplete="off"
                 aria-describedby="upload-name-help"
                 onChange={(e: ChangeEvent<HTMLInputElement>) => uploads.setName(e.target.value)}
                 onBlur={() => void uploads.saveName().then(setProblem)} />
          <span id="upload-name-help" className="muted" style={{ fontSize: 13 }}>
            Shown in Scans and reports.</span>
        </div>
      </section>

      {(items.length > 0 || notAdded.length > 0) && limits && (
        <section aria-labelledby="files-title" className="card"
                 style={{ padding: "20px 0 8px", display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="files-head">
            <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
              <h2 id="files-title" style={{ margin: 0, fontSize: 18, fontWeight: 600 }}>Added Files</h2>
              <p className="muted" style={{ margin: 0, fontSize: 13 }}>
                {plural(items.length, "file")}{inFlight > 0 ? " will be scanned once uploads finish" : ""}
                {done.length > 0 && ` · ${redactable} of ${done.length} uploaded files can be redacted in this release`}
              </p>
            </div>
            {/* web W7: the upload's size against its limit */}
            <div className="size-meter">
              <div style={{ display: "flex", justifyContent: "space-between", gap: 12, fontSize: 13 }}>
                <span className="muted">Upload size</span>
                <span className="num">{formatBytes(used)} of {formatBytes(limits.max_upload_bytes)}</span>
              </div>
              <div className="bar" role="progressbar" aria-label="Upload size used"
                   aria-valuenow={Math.min(100, Math.round((used / limits.max_upload_bytes) * 100))}
                   aria-valuemin={0} aria-valuemax={100}>
                <div style={{ width: `${Math.min(100, (used / limits.max_upload_bytes) * 100)}%` }} />
              </div>
            </div>
          </div>
          {problem && <p role="alert" className="inline-error" style={{ padding: "0 20px" }}>{problem}</p>}
          {items.length > 0 && (
            <Table aria-label="Added files">
              <TableHeader>
                <TableRow>
                  <TableHead style={{ paddingLeft: 20 }}>File</TableHead>
                  <TableHead>Detected Type</TableHead>
                  <TableHead>Size</TableHead>
                  <TableHead>Capability</TableHead>
                  <TableHead>Upload</TableHead>
                  <TableHead><span className="sr-only">Actions</span></TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rowsOf(items).map((row) => row.kind === "file"
                  ? <FileRow key={row.item.key} item={row.item} limits={limits} now={now}
                             onRemove={(keys) => void remove(keys)} onRetry={uploads.retry} />
                  : <FolderRow key={`folder-${row.name}`} name={row.name} items={row.items} now={now}
                               onRemove={(keys) => void remove(keys)} onRetry={uploads.retry} />)}
              </TableBody>
            </Table>
          )}
          {notAdded.length > 0 && <NotAddedPanel files={notAdded} onDismiss={uploads.dismissNotAdded} />}
        </section>
      )}

      <div className="card" style={{ padding: "16px 20px", display: "flex", flexWrap: "wrap",
                                     alignItems: "center", justifyContent: "space-between", gap: 16 }}>
        {/* web W80: the Sentinel F1's Summary, real rows only: no time estimate exists, and the
            size is exact (sum of the files kept), so it is not "estimated" */}
        <section aria-labelledby="up-sum-title" className="up-sum">
          <h2 id="up-sum-title" className="section-title">Summary</h2>
          <dl>
            <dt>Source</dt><dd><strong>Upload · {plural(items.filter((i) => i.status !== "error").length, "file")}</strong></dd>
            <dt>Scope</dt><dd>All uploaded files</dd>
            <dt>Size</dt><dd className="num">{formatBytes(used)}</dd>
          </dl>
          <p className="muted">Next you choose a regulation pack and the data types to look for.</p>
        </section>
        <p className="muted" style={{ margin: 0, fontSize: 14, flex: "1 1 360px" }} aria-live="polite">
          {inFlight > 0 ? "You can continue while files finish uploading. Detection starts once they have."
            : items.some((i) => i.status === "error") ? "Failed files can be retried, or removed."
            : done.length === 0 ? "Add at least one file to continue." : "Ready to set up detection."}
        </p>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 12 }}>
          <Button variant="outline" size="xl" onClick={() => void cancel()}>Cancel</Button>
          <Button variant="default" size="xl" disabled={!canContinue} onClick={() => void goNext()}>
            Continue to Configure
          </Button>
        </div>
      </div>
      </>}
    </>
  );
}

interface RowProps { onRemove: (keys: number[]) => void; onRetry: (keys: number[]) => void }

function FileRow({ item, limits, now, onRemove, onRetry }: RowProps & { item: Item; limits: Limits; now: number }) {
  const note = capabilityNote(item, limits);
  const uploading = item.status === "uploading" || item.status === "pending";
  return (
    <TableRow className={item.status === "error" ? "row-error" : ""}>
      <TableCell style={{ paddingLeft: 20 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <span className={`file-icon file-icon--${kindOf(item.ext)}`}><FileIcon aria-hidden="true" /></span>
          {/* web W106 (canvas 01): a second line saying what the row is */}
          <span className="up-file"><span style={{ fontWeight: 500 }}>{item.name}</span>
            <span className="muted up-file-sub">{item.ext === ".zip" ? "Archive" : "1 file"}</span></span>
        </div>
      </TableCell>
      <TableCell>{typeName(item.ext)}</TableCell>
      <TableCell className="num">{formatBytes(item.size)}</TableCell>
      <TableCell style={{ whiteSpace: "normal", minWidth: 200 }}>
        <StatusBadge spec={CAPABILITY[item.capability]} />
        {note && <span className="muted" style={{ display: "block", fontSize: 12, marginTop: 4 }}>{note}</span>}
      </TableCell>
      <TableCell style={{ minWidth: 220, whiteSpace: "normal" }}>
        <UploadCell item={item} now={now} />
      </TableCell>
      <TableCell style={{ textAlign: "right", paddingRight: 16 }}>
        <div style={{ display: "inline-flex", gap: 4 }}>
          {item.status === "error" && (
            <Button variant="outline" className="h44" aria-label={`Retry upload of ${item.name}`}
                    onClick={() => onRetry([item.key])}>
              <RotateCcw aria-hidden="true" />Retry
            </Button>
          )}
          {/* PRD U4: a file can be cancelled while it uploads */}
          <Button variant="ghost" size="icon" className="h44"
                  aria-label={uploading ? `Cancel upload of ${item.name}` : `Remove ${item.name}`}
                  onClick={() => onRemove([item.key])}>
            <X aria-hidden="true" />
          </Button>
        </div>
      </TableCell>
    </TableRow>
  );
}

function FolderRow({ name, items, now, onRemove, onRetry }: RowProps & { name: string; items: Item[]; now: number }) {
  const total = items.reduce((sum, i) => sum + i.size, 0);
  const failed = items.filter((i) => i.status === "error");
  const done = items.filter((i) => i.status === "done").length;
  const busy = items.some((i) => i.status === "pending" || i.status === "uploading");
  const pct = total ? Math.floor((sentOf(items) / total) * 100) : 0;
  const types = [...new Set(items.map((i) => typeName(i.ext)))];
  const redactable = items.filter((i) => i.capability === "scan_and_redact").length;
  const left = busy ? timeLeft(items, now) : null;
  return (
    <TableRow className={failed.length ? "row-error" : ""}>
      <TableCell style={{ paddingLeft: 20 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <span className="file-icon"><Folder aria-hidden="true" /></span>
          <span style={{ display: "flex", flexDirection: "column" }}>
            <span style={{ fontWeight: 500 }}>{name}/</span>
            <span className="muted" style={{ fontSize: 12 }}>Folder · {plural(items.length, "file")}</span>
          </span>
        </div>
      </TableCell>
      <TableCell style={{ whiteSpace: "normal" }}>
        {types.length > 2 ? `${types.slice(0, 2).join(", ")} and ${types.length - 2} more` : types.join(", ")}
      </TableCell>
      <TableCell className="num">{formatBytes(total)}</TableCell>
      <TableCell style={{ whiteSpace: "normal", minWidth: 200 }}>
        {redactable} of {plural(items.length, "file")} can be redacted
      </TableCell>
      <TableCell style={{ minWidth: 220, whiteSpace: "normal" }}>
        {busy ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            <div className="bar" role="progressbar" aria-label={`Upload progress for ${name}`}
                 aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
              <div style={{ width: `${pct}%` }} />
            </div>
            <span className="num" style={{ fontSize: 12 }}>
              {pct}% · {done} of {plural(items.length, "file")}{left ? ` · ${left}` : ""}
            </span>
          </div>
        ) : failed.length ? (
          <>
            <span className="warn-text">{plural(failed.length, "file")} didn't upload</span>
            <span style={{ display: "block", fontSize: 12 }}>{errorCopy(failed[0].code ?? "upload_interrupted").fix}</span>
          </>
        ) : <span className="ok-text">Uploaded</span>}
      </TableCell>
      <TableCell style={{ textAlign: "right", paddingRight: 16 }}>
        <div style={{ display: "inline-flex", gap: 4 }}>
          {failed.length > 0 && !busy && (
            <Button variant="outline" className="h44" aria-label={`Retry the failed files of ${name}`}
                    onClick={() => onRetry(failed.map((i) => i.key))}>
              <RotateCcw aria-hidden="true" />Retry
            </Button>
          )}
          <Button variant="ghost" size="icon" className="h44"
                  aria-label={busy ? `Cancel upload of ${name}` : `Remove ${name}`}
                  onClick={() => onRemove(items.map((i) => i.key))}>
            <X aria-hidden="true" />
          </Button>
        </div>
      </TableCell>
    </TableRow>
  );
}

/** web W7: files that were not added, with the reason and the fix, instead of table rows. */
function NotAddedPanel({ files, onDismiss }: { files: { key: number; name: string; size: number; reason: string }[];
                                              onDismiss: () => void }) {
  const shown = files.slice(0, 5);
  return (
    <div className="not-added" role="group" aria-labelledby="not-added-title">
      <CircleX aria-hidden="true" />
      <div style={{ display: "flex", flexDirection: "column", gap: 6, flex: 1, minWidth: 0 }}>
        <span id="not-added-title" style={{ fontWeight: 600 }}>{plural(files.length, "file")} not added</span>
        <ul style={{ margin: 0, paddingLeft: 18, display: "flex", flexDirection: "column", gap: 4 }}>
          {shown.map((f) => (
            <li key={f.key}><span className="em">{f.name}</span> ({formatBytes(f.size)}): {f.reason}</li>
          ))}
          {files.length > shown.length && <li>and {plural(files.length - shown.length, "more file")}</li>}
        </ul>
      </div>
      <Button variant="ghost" className="h44" onClick={onDismiss}>Dismiss</Button>
    </div>
  );
}

/** web W72 (the canvas's File Row with Stage): a badge with its figure, a thin bar under them. */
function UploadCell({ item, now }: { item: Item; now: number }) {
  // web W106 (canvas 01 "62% · 2 min left"): each file's own time left while it uploads
  const left = item.status === "uploading" ? timeLeft([item], now) : null;
  const copy = item.status === "error" ? errorCopy(item.code ?? "upload_interrupted") : null;
  const [variant, label, figure] =
    item.status === "done" ? ["success", "Uploaded", "100%"]
    : item.status === "pending" ? ["secondary", "Waiting", ""]
    : item.status === "uploading" ? ["info", "Uploading", `${item.pct}%${left ? ` · ${left}` : ""}`]
    : ["destructive", "Upload failed", item.pct > 0 ? `Stopped at ${item.pct}%` : ""];
  return (
    <div className="up-cell">
      <div className="up-cell-top">
        <Badge variant={variant}>{label}</Badge>
        {figure && <span className="num up-cell-figure">{figure}</span>}
      </div>
      <div className={`bar up-bar up-bar--${item.status}`} role="progressbar" aria-label={`Upload progress for ${item.name}`}
           aria-valuenow={item.status === "done" ? 100 : item.pct} aria-valuemin={0} aria-valuemax={100}>
        <div style={{ width: `${item.status === "done" ? 100 : item.pct}%` }} />
      </div>
      {copy && <span className="up-fail">{copy.title} {copy.fix}</span>}
    </div>
  );
}
