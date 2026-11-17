/**
 * Upload Files (Main.dc.html) with ui design 1B / ui DT5: limits and accepted types
 * come from GET /v1/limits; every file row carries a capability badge; files
 * that can't be accepted are rejected before any byte is sent.
 *
 * Each accepted file goes up as its own request into encrypted storage. The
 * draft scan is created when the first file is added.
 */
import { ArrowRight, CircleAlert, CloudUpload, File as FileIcon, Folder, RotateCcw, X } from "lucide-react";
import { type DragEvent, useEffect, useRef, useState } from "react";
import { RoleBanner, useCan } from "../session/SessionGate";
import { useNavigate } from "react-router-dom";

import { api, ApiError, uploadFile } from "../api/client";
import type { Limits } from "../api/types";
import { Steps } from "../components/Steps";
import { errorCopy } from "../copy/errors";
import { Button, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "../ds";
import { extensionOf, formatBytes, formatDateTime } from "../format";
import { usePoll } from "../hooks/usePoll";
import { CAPABILITY, StatusBadge } from "../status/badges";

type Capability = keyof typeof CAPABILITY;
type Status = "pending" | "uploading" | "done" | "error" | "rejected";

interface Item {
  key: number; file: File; name: string; ext: string; size: number;
  capability: Capability; status: Status; pct: number; serverId?: string; code?: string;
}

const TYPE_NAMES: Record<string, string> = {
  ".pdf": "PDF document", ".docx": "Word document", ".txt": "Text file", ".csv": "CSV table",
  ".xlsx": "Excel workbook", ".png": "Image (PNG)", ".jpg": "Image (JPEG)",
  ".jpeg": "Image (JPEG)", ".tif": "Image (TIFF)", ".tiff": "Image (TIFF)", ".json": "JSON",
  ".jsonl": "JSON lines", ".xml": "XML", ".yaml": "YAML", ".yml": "YAML", ".eml": "Email",
  ".log": "Log file", ".parquet": "Parquet table", ".avro": "Avro records",
  ".msg": "Outlook email",
};
// Errors that won't go away on retry: the file itself is the problem.
const PERMANENT = new Set(["file_size_limit", "unsupported_file_type", "invalid_filename",
                           "empty_file"]);

/** Largest file of this type the backend accepts (per-type, from /v1/limits). */
export function maxBytesFor(ext: string, limits: Limits): number {
  return limits.large_file_extensions.includes(ext) ? limits.max_large_file_bytes
    : limits.max_file_bytes;
}

export function capabilityOf(name: string, size: number, limits: Limits): Capability {
  const ext = extensionOf(name);
  if (!limits.accepted_extensions.includes(ext)) return "not_accepted";
  if (size > maxBytesFor(ext, limits)) return "too_large";
  const redactable = limits.redactable_extensions.includes(ext)
    && (size <= limits.max_redact_bytes || limits.large_redactable_extensions.includes(ext));
  return redactable ? "scan_and_redact" : "scan_only";
}

function capabilityNote(item: Item, limits: Limits): string | null {
  if (item.capability === "scan_only") {
    return limits.redactable_extensions.includes(item.ext)
      ? `Scanned only: redacted copies are made of files up to ${formatBytes(limits.max_redact_bytes)}.`
      : "Redaction for this type isn't available yet.";
  }
  if (item.capability === "too_large") {
    return `Max ${formatBytes(maxBytesFor(item.ext, limits))} per ${item.ext.slice(1).toUpperCase()} file.`;
  }
  if (item.capability === "not_accepted") return "This file type can't be scanned.";
  return null;
}

function listTypes(extensions: string[]): string {
  const names = extensions.map((e) => e.slice(1).toUpperCase());
  return names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)}` : names.join("");
}

export function Upload() {
  const navigate = useNavigate();
  const { data: limits, error: limitsError } = usePoll(api.limits, null);
  const [items, setItems] = useState<Item[]>([]);
  const [scanId, setScanId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const canRun = useCan()("reviewer");
  const scanPromise = useRef<Promise<string> | null>(null);
  const nextKey = useRef(1);

  const update = (key: number, patch: Partial<Item>) =>
    setItems((current) => current.map((i) => (i.key === key ? { ...i, ...patch } : i)));

  function ensureScan(): Promise<string> {
    scanPromise.current ??= api.createScan(`Upload ${formatDateTime(Date.now())}`)
      .then((scan) => { setScanId(scan.id); return scan.id; })
      .catch((caught) => { scanPromise.current = null; throw caught; });
    return scanPromise.current;
  }

  // PRD U4: per-file progress and retry
  async function send(item: Item) {
    update(item.key, { status: "uploading", pct: 0, code: undefined });
    try {
      const id = await ensureScan();
      const stored = await uploadFile(id, item.file, (f) => update(item.key, { pct: Math.round(f * 100) }));
      update(item.key, { status: "done", pct: 100, serverId: stored.id, name: stored.name });
    } catch (caught) {
      const code = caught instanceof ApiError ? caught.code : "upload_interrupted";
      update(item.key, { status: PERMANENT.has(code) ? "rejected" : "error", code });
    }
  }

  // Files dropped before the limits arrive wait here instead of being lost.
  const early = useRef<File[]>([]);
  useEffect(() => {
    if (limits && early.current.length) {
      const waiting = early.current;
      early.current = [];
      void addFiles(waiting);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [limits]);

  async function addFiles(list: FileList | File[]) {
    if (!limits) {
      early.current.push(...list);
      return;
    }
    const added: Item[] = [...list].map((file) => {
      const name = file.name.split(/[\\/]/).pop() || file.name;
      const capability = capabilityOf(name, file.size, limits);
      const rejected = capability === "too_large" || capability === "not_accepted";
      return { key: nextKey.current++, file, name, ext: extensionOf(name), size: file.size,
               capability, status: rejected ? "rejected" : "pending", pct: 0 };
    });
    setItems((current) => [...current, ...added]);
    setBusy(true);
    for (const item of added.filter((i) => i.status === "pending")) await send(item);
    setBusy(false);
  }

  async function remove(item: Item) {
    setProblem(null);
    if (item.status === "done" && scanId && item.serverId) {
      try {
        await api.removeDraftFile(scanId, item.serverId);
      } catch (caught) {
        const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
        setProblem(`${copy.title} ${copy.fix}`);
        return;
      }
    }
    setItems((current) => current.filter((i) => i.key !== item.key));
  }

  async function cancel() {
    if (scanId && items.some((i) => i.status === "done")) {
      await api.deleteFiles(scanId).catch(() => undefined);  // expiry removes them otherwise
    }
    navigate("/scans");
  }

  // PRD U1: drop files or a folder, or pick them
  function onDrop(event: DragEvent) {
    event.preventDefault();
    if (event.dataTransfer.files.length) void addFiles(event.dataTransfer.files);
  }

  const done = items.filter((i) => i.status === "done");
  const rejected = items.filter((i) => i.status === "rejected").length;
  const inFlight = items.some((i) => i.status === "uploading" || i.status === "pending");
  const redactable = done.filter((i) => i.capability === "scan_and_redact").length;
  const canContinue = done.length > 0 && !inFlight && scanId !== null;
  const goNext = () => scanId && navigate(`/scans/${scanId}/configure`);

  if (!canRun) {
    return (
      <>
        <header className="page-header">
          <div className="page-header-text"><h1 className="page-title">Upload Files</h1></div>
        </header>
        <RoleBanner need="reviewer" what="Uploading files and starting a scan" />
      </>
    );
  }

  return (
    <>
      <header className="page-header">
        <div className="page-header-text">
          <nav aria-label="Breadcrumb" className="breadcrumb">
            <a href="/scans" onClick={(e) => { e.preventDefault(); navigate("/scans"); }}>Scans</a>
            <span aria-hidden="true"> / </span>New Scan
          </nav>
          <h1 className="page-title">Upload Files</h1>
          <p className="page-lede">Add the files you want to check for personal, health and
            financial data. Nothing is scanned until you start the scan.</p>
        </div>
        <Button variant="default" size="xl" disabled={!canContinue} onClick={goNext}>
          Continue to Configure<ArrowRight aria-hidden="true" />
        </Button>
      </header>

      <Steps current={1} />

      {limitsError && <p role="alert" className="inline-error">
        <CircleAlert aria-hidden="true" />{errorCopy(limitsError.code).title}</p>}

      <section aria-labelledby="drop-title" className="card"
               style={{ padding: 20, display: "flex", flexDirection: "column", gap: 14 }}>
        <div className="drop" onDragOver={(e) => e.preventDefault()} onDrop={onDrop}>
          <span className="drop-icon"><CloudUpload aria-hidden="true" /></span>
          <h2 id="drop-title" style={{ margin: 0, fontSize: 20, fontWeight: 600 }}>
            Drop files here, or browse
          </h2>
          <p className="muted" style={{ margin: 0, fontSize: 14, maxWidth: 520 }}>
            Files are stored encrypted on this machine and read only when you start the scan.
          </p>
          <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "center", gap: 12 }}>
            <label className="browse">
              <input type="file" multiple className="sr-only" disabled={!limits}
                     onChange={(e) => { if (e.target.files) void addFiles(e.target.files); e.target.value = ""; }} />
              <FileIcon aria-hidden="true" />Browse Files
            </label>
            <label className="browse">
              <input type="file" multiple className="sr-only" disabled={!limits}
                     {...{ webkitdirectory: "" }}
                     onChange={(e) => { if (e.target.files) void addFiles(e.target.files); e.target.value = ""; }} />
              <Folder aria-hidden="true" />Browse Folder
            </label>
          </div>
        </div>
        {limits && (
          <div className="muted" style={{ display: "flex", flexWrap: "wrap", gap: "8px 24px", fontSize: 13 }}>
            <span><strong className="em">Accepted:</strong> {listTypes(limits.accepted_extensions)}.</span>
            <span><strong className="em">Redacted copies:</strong> {listTypes(limits.redactable_extensions)} in
              this release; other types are scanned only.</span>
            <span><strong className="em">Limit:</strong> {formatBytes(limits.max_file_bytes)} per file,
              or {formatBytes(limits.max_large_file_bytes)} for {listTypes(limits.large_file_extensions)};
              {" "}{formatBytes(limits.max_upload_bytes)} per upload.</span>
          </div>
        )}
      </section>

      {items.length > 0 && limits && (
        <section aria-labelledby="files-title" className="card"
                 style={{ padding: "20px 0 8px", display: "flex", flexDirection: "column", gap: 12 }}>
          <div style={{ padding: "0 20px", display: "flex", flexDirection: "column", gap: 2 }}>
            <h2 id="files-title" style={{ margin: 0, fontSize: 18, fontWeight: 600 }}>Added Files</h2>
            <p className="muted" style={{ margin: 0, fontSize: 13 }}>
              {items.length} {items.length === 1 ? "file" : "files"}
              {rejected > 0 && ` · ${rejected} rejected`}
              {done.length > 0 && ` · ${redactable} of ${done.length} uploaded files can be redacted in this release`}
            </p>
          </div>
          {problem && <p role="alert" className="inline-error" style={{ padding: "0 20px" }}>{problem}</p>}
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
              {items.map((item) => (
                <TableRow key={item.key}
                          className={item.status === "rejected" ? "row-rejected" : item.status === "error" ? "row-error" : ""}>
                  <TableCell style={{ paddingLeft: 20 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                      <span className="file-icon"><FileIcon aria-hidden="true" /></span>
                      <span style={{ fontWeight: 500 }}>{item.name}</span>
                    </div>
                  </TableCell>
                  <TableCell>{TYPE_NAMES[item.ext] ?? (item.ext ? item.ext.slice(1).toUpperCase() : "Unknown")}</TableCell>
                  <TableCell className="num">{formatBytes(item.size)}</TableCell>
                  <TableCell style={{ whiteSpace: "normal", minWidth: 200 }}>
                    <StatusBadge spec={CAPABILITY[item.capability]} />
                    {capabilityNote(item, limits) && (
                      <span className="muted" style={{ display: "block", fontSize: 12, marginTop: 4 }}>
                        {capabilityNote(item, limits)}
                      </span>
                    )}
                  </TableCell>
                  <TableCell style={{ minWidth: 220, whiteSpace: "normal" }}>
                    <UploadCell item={item} />
                  </TableCell>
                  <TableCell style={{ textAlign: "right", paddingRight: 16 }}>
                    <div style={{ display: "inline-flex", gap: 4 }}>
                      {item.status === "error" && (
                        <Button variant="outline" className="h44" aria-label={`Retry upload of ${item.name}`}
                                onClick={() => void send(item)}>
                          <RotateCcw aria-hidden="true" />Retry
                        </Button>
                      )}
                      <Button variant="ghost" size="icon" className="h44" aria-label={`Remove ${item.name}`}
                              disabled={item.status === "uploading" || item.status === "pending"}
                              onClick={() => void remove(item)}>
                        <X aria-hidden="true" />
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </section>
      )}

      <div className="card" style={{ padding: "16px 20px", display: "flex", flexWrap: "wrap",
                                     alignItems: "center", justifyContent: "space-between", gap: 16 }}>
        <p className="muted" style={{ margin: 0, fontSize: 14, flex: "1 1 360px" }} aria-live="polite">
          {inFlight || busy ? "Uploads are still running. You can continue when they finish."
            : rejected > 0 ? "Rejected files won't be scanned."
            : done.length === 0 ? "Add at least one file to continue." : "Ready to set up detection."}
        </p>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 12 }}>
          <Button variant="outline" size="xl" onClick={() => void cancel()}>Cancel</Button>
          <Button variant="default" size="xl" disabled={!canContinue} onClick={goNext}>
            Continue to Configure
          </Button>
        </div>
      </div>
    </>
  );
}

function UploadCell({ item }: { item: Item }) {
  if (item.status === "done") {
    return <span className="ok-text">Uploaded</span>;
  }
  if (item.status === "uploading" || item.status === "pending") {
    return (
      <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
        <div className="bar" role="progressbar" aria-label={`Upload progress for ${item.name}`}
             aria-valuenow={item.pct} aria-valuemin={0} aria-valuemax={100}>
          <div style={{ width: `${item.pct}%` }} />
        </div>
        <span className="num" style={{ minWidth: 40, textAlign: "right", fontWeight: 600 }}>
          {item.status === "pending" ? "Waiting" : `${item.pct}%`}
        </span>
      </div>
    );
  }
  if (item.status === "rejected" && !item.code) {
    return <span className="inline-error">Rejected</span>;
  }
  const copy = errorCopy(item.code ?? "upload_interrupted");
  return (
    <>
      <span className={item.status === "rejected" ? "inline-error" : "warn-text"}>{copy.title}</span>
      <span style={{ display: "block", fontSize: 12 }}>{copy.fix}</span>
    </>
  );
}
