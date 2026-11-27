/**
 * The files of the scan being set up, uploading (web W7; PRD U4, U9). They live here, above the
 * pages, so uploads keep running while the person goes on to Configure; Start Detection waits
 * for them (the server refuses a start while one is live: uploads_in_progress).
 *
 * One file uploads at a time, in the order added. A file can be cancelled while it uploads,
 * retried after an interruption, and removed once stored. Files the server cannot take are
 * not added, with the reason.
 */
import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useRef,
         useState } from "react";

import { api, ApiError, type PieceUpload, uploadFile } from "../api/client";
import type { Limits } from "../api/types";
import { errorCopy } from "../copy/errors";
import { extensionOf, formatBytes, formatDateTime } from "../format";

export type Capability = "scan_and_redact" | "scan_only" | "too_large" | "not_accepted";
export type Status = "pending" | "uploading" | "done" | "error";

export interface Item {
  key: number; file: File; name: string; ext: string; size: number; capability: Capability;
  status: Status; pct: number; serverId?: string; code?: string;
  /** The folder it was picked from (its top-level name), shown as one row with the rest. */
  folder?: string;
  startedMs?: number;
}

export interface NotAdded { key: number; name: string; size: number; reason: string }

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

/** web W20 (PRD U5): why a file past the upload's file limit was not added. */
export const tooManyFiles = (limits: Limits) =>
  `This upload has ${limits.max_upload_files.toLocaleString("en-US")} files, as many as it can take. `
  + "Start a second scan for the rest.";

/** Why a file was not added, as a sentence with its fix. */
function rejection(ext: string, capability: Capability, limits: Limits): string {
  if (capability === "too_large") {
    return `It's over the ${formatBytes(maxBytesFor(ext, limits))} limit for ${ext.slice(1).toUpperCase()} files. `
      + "Split it into smaller files, then add the parts.";
  }
  return "This file type can't be scanned. Save it as one of the accepted types, then add it again.";
}

interface Uploads {
  scanId: string | null;
  name: string;
  items: Item[];
  notAdded: NotAdded[];
  /** Files still to send or sending. */
  inFlight: number;
  add(files: FileList | File[], limits: Limits): void;
  remove(keys: number[]): Promise<string | null>;
  retry(keys: number[]): void;
  setName(name: string): void;
  saveName(): Promise<string | null>;
  dismissNotAdded(): void;
  /** Cancel everything and forget this upload (its stored files are deleted). */
  discard(): Promise<void>;
  /** The scan started: forget this upload, keep its files. */
  finish(): void;
}

const UploadsContext = createContext<Uploads | null>(null);

export function useUploads(): Uploads {
  const value = useContext(UploadsContext);
  if (!value) throw new Error("useUploads needs an UploadsProvider");
  return value;
}

/** For a page that works without uploads in hand (Configure opened on its own). */
export function useUploadsIfAny(): Uploads | null {
  return useContext(UploadsContext);
}

const problemOf = (caught: unknown) => {
  const copy = errorCopy(caught instanceof ApiError ? caught.code : "unexpected_error");
  return `${copy.title} ${copy.fix}`.trim();
};

export function UploadsProvider({ children }: { children: ReactNode }) {
  const [scanId, setScanId] = useState<string | null>(null);
  const [name, setNameState] = useState(() => `Upload ${formatDateTime(Date.now())}`);
  const [items, setItems] = useState<Item[]>([]);
  const [notAdded, setNotAdded] = useState<NotAdded[]>([]);
  // The queue reads the latest values, not the ones of the render that started it.
  const itemsRef = useRef<Item[]>([]);
  itemsRef.current = items;
  const nameRef = useRef(name);
  nameRef.current = name;
  const savedName = useRef<string | null>(null);
  const scanPromise = useRef<Promise<string> | null>(null);
  const controllers = useRef(new Map<number, AbortController>());
  // web W20: where each file sent in pieces got to on the server, so Retry resumes it
  const places = useRef(new Map<number, PieceUpload>());
  const running = useRef(false);
  const nextKey = useRef(1);
  const generation = useRef(0);  // bumped by discard/finish: a queue from before stops

  const update = (key: number, patch: Partial<Item>) => {
    itemsRef.current = itemsRef.current.map((i) => (i.key === key ? { ...i, ...patch } : i));
    setItems(itemsRef.current);
  };
  const drop = (keys: number[]) => {
    itemsRef.current = itemsRef.current.filter((i) => !keys.includes(i.key));
    setItems(itemsRef.current);
  };

  const ensureScan = useCallback((): Promise<string> => {
    scanPromise.current ??= api.createScan(nameRef.current.trim() || "Upload")
      .then((scan) => { setScanId(scan.id); savedName.current = nameRef.current; return scan.id; })
      .catch((caught) => { scanPromise.current = null; throw caught; });
    return scanPromise.current;
  }, []);

  const pump = useCallback(async () => {
    if (running.current) return;
    running.current = true;
    const mine = generation.current;
    try {
      for (;;) {
        const item = itemsRef.current.find((i) => i.status === "pending");
        if (!item || mine !== generation.current) return;
        const controller = new AbortController();
        controllers.current.set(item.key, controller);
        update(item.key, { status: "uploading", pct: 0, code: undefined, startedMs: Date.now() });
        try {
          const id = await ensureScan();
          const place = places.current.get(item.key) ?? {};
          places.current.set(item.key, place);
          const stored = await uploadFile(id, item.file,
            (f) => update(item.key, { pct: Math.round(f * 100) }), controller.signal, place);
          places.current.delete(item.key);
          update(item.key, { status: "done", pct: 100, serverId: stored.id });
        } catch (caught) {
          const code = caught instanceof ApiError ? caught.code : "upload_interrupted";
          if (code === "upload_cancelled") continue;  // removed by the person: already gone
          if (PERMANENT.has(code)) {  // the server cannot take it: not added, with the reason
            drop([item.key]);
            const copy = errorCopy(code);
            setNotAdded((current) => [...current, { key: item.key, name: item.name, size: item.size,
                                                    reason: `${copy.title} ${copy.fix}` }]);
          } else {
            update(item.key, { status: "error", code });
          }
        } finally {
          controllers.current.delete(item.key);
        }
      }
    } finally {
      running.current = false;
    }
  }, [ensureScan]);

  const add = useCallback((files: FileList | File[], limits: Limits) => {
    const accepted: Item[] = [];
    const refused: NotAdded[] = [];
    for (const file of [...files]) {
      const parts = (file.webkitRelativePath || "").split("/").filter(Boolean);
      const name = file.name.split(/[\\/]/).pop() || file.name;
      const ext = extensionOf(name);
      const capability = capabilityOf(name, file.size, limits);
      const key = nextKey.current++;
      if (capability === "too_large" || capability === "not_accepted") {
        refused.push({ key, name, size: file.size, reason: rejection(ext, capability, limits) });
      } else if (itemsRef.current.length + accepted.length >= limits.max_upload_files) {
        refused.push({ key, name, size: file.size, reason: tooManyFiles(limits) });  // PRD U5
      } else {
        accepted.push({ key, file, name, ext, size: file.size, capability, status: "pending", pct: 0,
                        folder: parts.length > 1 ? parts[0] : undefined });
      }
    }
    if (refused.length) setNotAdded((current) => [...current, ...refused]);
    itemsRef.current = [...itemsRef.current, ...accepted];
    setItems(itemsRef.current);
    void pump();
  }, [pump]);

  // PRD U4: cancel while uploading, or remove once stored
  const remove = useCallback(async (keys: number[]): Promise<string | null> => {
    let problem: string | null = null;
    const gone: number[] = [];
    for (const key of keys) {
      const item = itemsRef.current.find((i) => i.key === key);
      if (!item) continue;
      const place = places.current.get(key);
      places.current.delete(key);
      if (item.status === "uploading") {
        controllers.current.get(key)?.abort();  // a file sent in pieces is cancelled on the server
      } else if (place?.id && scanPromise.current) {  // web W20: stopped partway
        void api.cancelUpload(await scanPromise.current, place.id).catch(() => undefined);
      } else if (item.status === "done" && item.serverId && scanPromise.current) {
        try {
          await api.removeDraftFile(await scanPromise.current, item.serverId);
        } catch (caught) {
          problem = problemOf(caught);
          continue;
        }
      }
      gone.push(key);
    }
    drop(gone);
    return problem;
  }, []);

  const retry = useCallback((keys: number[]) => {
    for (const key of keys) update(key, { status: "pending", pct: 0, code: undefined });
    void pump();
  }, [pump]);

  const setName = useCallback((value: string) => setNameState(value), []);

  // PRD U9: saved once the upload exists; before that it is the name it is created with
  const saveName = useCallback(async (): Promise<string | null> => {
    const wanted = nameRef.current.trim();
    if (!scanPromise.current || !wanted || wanted === savedName.current) return null;
    try {
      await api.renameScan(await scanPromise.current, wanted);
      savedName.current = wanted;
      return null;
    } catch (caught) {
      return problemOf(caught);
    }
  }, []);

  const forget = () => {
    generation.current += 1;
    for (const controller of controllers.current.values()) controller.abort();
    controllers.current.clear();
    places.current.clear();
    itemsRef.current = [];
    setItems([]);
    setNotAdded([]);
    setScanId(null);
    scanPromise.current = null;
    savedName.current = null;
    setNameState(`Upload ${formatDateTime(Date.now())}`);
  };

  const discard = useCallback(async () => {
    const pending = scanPromise.current;
    const stored = itemsRef.current.some((i) => i.status === "done");
    forget();
    if (pending && stored) {
      await api.deleteFiles(await pending).catch(() => undefined);  // expiry removes them otherwise
    }
  }, []);

  const finish = useCallback(() => forget(), []);

  const inFlight = items.filter((i) => i.status === "pending" || i.status === "uploading").length;

  // Leaving the page (not just the screen) would end the uploads: say so first.
  useEffect(() => {
    if (!inFlight) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [inFlight]);

  const value = useMemo<Uploads>(() => ({
    scanId, name, items, notAdded, inFlight, add, remove, retry, setName, saveName,
    dismissNotAdded: () => setNotAdded([]), discard, finish,
  }), [scanId, name, items, notAdded, inFlight, add, remove, retry, setName, saveName, discard,
       finish]);
  return <UploadsContext.Provider value={value}>{children}</UploadsContext.Provider>;
}
