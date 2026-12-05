/**
 * The only way the app talks to the backend: same-origin /api, through the
 * local proxy (ui eng D5). The person is known to the API by their session cookie
 * (session/SessionGate.tsx), or by a key the proxy adds on a one-person
 * machine. Every request carries the CSRF header the proxy and the API require
 * for writes, plus the session's own CSRF value when signed in. Errors surface
 * the API's fixed code, never a message built from data.
 */
import type {
  Application,
  ApplicationBody,
  Catalog,
  CustomType,
  CustomTypeEdit,
  DetectionPreview,
  FileDocument,
  FilePage,
  FindingDetail,
  FindingQuery,
  FindingScope,
  FindingsPage,
  FolderListing,
  Health,
  InventoryObjectsPage,
  ElementReviewBody,
  ObjectElements,
  InventoryOwner,
  InventoryPage,
  InventoryQuery,
  InventoryStatus,
  InventorySystemPage,
  InventoryUploadsPage,
  Limits,
  LookupRecord,
  PersonResult,
  LookupResult,
  NewCustomType,
  NewReport,
  NewSavedSource,
  Notice,
  Overview,
  PatternTry,
  Policy,
  Preview,
  QueuedSource,
  Receipt,
  RedactedLog,
  RedactedLogQuery,
  RedactionOverview,
  Redactions,
  ReportMeta,
  Results,
  SavedSource,
  Scan,
  ScanConfig,
  SourceContext,
  ScanFile,
  ScanChoices,
  ScanObjects,
  ScanScheduleSpec,
  Session,
  SignInStarted,
  SignInStatus,
  SourceForms,
  SourceRun,
  SourceTestResult,
  SourceView,
  Style,
  StyleOptions,
} from "./types";

export const API_BASE = "/api";

// The signed-in session's CSRF value: held in memory only, never in storage.
let sessionCsrf: string | null = null;
let unauthorized: (() => void) | null = null;
export const setSessionCsrf = (value: string | null) => { sessionCsrf = value; };
/** Called on any 401: the session ended, so the sign-in form must come back. */
export const onUnauthorized = (handler: (() => void) | null) => { unauthorized = handler; };
const baseHeaders = (): Record<string, string> =>
  sessionCsrf ? { "X-PII-CSRF": "1", "X-PII-Session-CSRF": sessionCsrf } : { "X-PII-CSRF": "1" };

export class ApiError extends Error {
  constructor(public status: number, public code: string, public detail?: unknown) {
    super(code);
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method,
      headers: body === undefined ? baseHeaders()
        : { ...baseHeaders(), "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "api_unreachable");
  }
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    if (response.status === 401) unauthorized?.();
    const detail = payload?.detail;
    const code = typeof detail === "string" ? detail : detail?.code ?? `http_${response.status}`;
    throw new ApiError(response.status, code, detail);
  }
  return payload as T;
}

/** The query string of a findings (or Redacted Log) request: only the filters that are set. */
export function findingParams(query: FindingQuery | RedactedLogQuery): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== "" && value !== null) params.set(key, String(value));
  }
  return params.toString();
}

/** web W63: an inventory query string; types repeat ("type=EMAIL&type=PHONE"), unset filters
 *  are left out. */
export function inventoryParams(query: InventoryQuery): string {
  const params = new URLSearchParams();
  for (const type of query.type ?? []) params.append("type", type);
  for (const [key, value] of Object.entries(query)) {
    if (key === "type" || value === undefined || value === "" || value === false) continue;
    params.set(key, String(value));
  }
  return params.toString();
}

export const api = {
  session: () => request<Session>("GET", "/v1/session"),
  signIn: (apiKey: string) => request<Session>("POST", "/v1/session", { api_key: apiKey }),
  signOut: () => request<null>("DELETE", "/v1/session"),
  customTypes: () => request<{ custom_types: CustomType[] }>("GET", "/v1/custom-types"),
  addCustomType: (body: NewCustomType) => request<CustomType>("POST", "/v1/custom-types", body),
  deleteCustomType: (id: string) => request<null>("DELETE", `/v1/custom-types/${id}`),
  updateCustomType: (id: string, body: CustomTypeEdit) =>  // web W50
    request<CustomType>("PUT", `/v1/custom-types/${id}`, body),
  tryPattern: (body: Omit<CustomTypeEdit, "description"> & { text: string }) =>  // web W51
    request<PatternTry>("POST", "/v1/custom-types/try", body),
  policies: () => request<{ policies: Policy[] }>("GET", "/v1/policies"),
  savePolicy: (policy: Omit<Policy, "id" | "created_by" | "created_ms" | "updated_by" | "updated_ms">) =>
    request<Policy>("POST", "/v1/policies", policy),
  deletePolicy: (id: string) => request<null>("DELETE", `/v1/policies/${id}`),
  updatePolicy: (id: string, policy: Omit<Policy, "id" | "created_by" | "created_ms" | "updated_by" | "updated_ms">) =>
    request<Policy>("PUT", `/v1/policies/${id}`, policy),  // web W50
  health: () => request<Health>("GET", "/v1/health"),
  // web W26 (PRD V4)
  // web W120: an organization or department narrows the source figures (uploads left out)
  overview: (weeks: number, scope: { organization?: string; department?: string } = {}) =>
    request<Overview>("GET", `/v1/overview?${new URLSearchParams(
      Object.entries({ weeks: String(weeks), ...scope }).filter(([, v]) => v) as [string, string][])}`),
  // web W21
  reports: () => request<{ reports: ReportMeta[] }>("GET", "/v1/reports"),
  createReport: (body: NewReport) => request<ReportMeta>("POST", "/v1/reports", body),
  reportDownloadUrl: (id: string) => `${API_BASE}/v1/reports/${encodeURIComponent(id)}/download`,
  // web W28
  redaction: () => request<RedactionOverview>("GET", "/v1/redaction"),
  // web W22
  sources: () => request<{ sources: SourceView[] }>("GET", "/v1/sources"),
  // gap T59: folders on the scanning machine, scanned in place (admin only)
  folders: (path: string | null) =>
    request<FolderListing>("GET", path === null ? "/v1/folders" : `/v1/folders?${new URLSearchParams({ path })}`),
  // web W24: sources added here with their credentials (admin only; credentials write-only)
  sourceForms: () => request<SourceForms>("GET", "/v1/source-forms"),
  testSource: (body: { kind: string; settings: Record<string, unknown>; credentials: Record<string, string> | null }) =>
    request<SourceTestResult>("POST", "/v1/source-tests", body),
  savedSources: () => request<{ saved_sources: SavedSource[] }>("GET", "/v1/saved-sources"),
  createSavedSource: (body: NewSavedSource) => request<SavedSource>("POST", "/v1/saved-sources", body),
  changeSavedSource: (name: string, body: { settings: Record<string, unknown>;
                                            credentials: Record<string, string> | null; interval_minutes: number | null;
                                            schedule: ScanScheduleSpec | null }) =>
    request<SavedSource>("PUT", `/v1/saved-sources/${encodeURIComponent(name)}`, body),
  // web W43c: signing in to a source in the browser
  startSignIn: (body: { kind: string; settings: Record<string, unknown>; credentials: Record<string, string> | null;
                        redirect_uri: string; name?: string }) =>
    request<SignInStarted>("POST", "/v1/oauth/sign-ins", body),
  finishSignIn: (state: string, body: { code: string | null; error: string | null }) =>
    request<SignInStatus>("POST", `/v1/oauth/sign-ins/${encodeURIComponent(state)}/finish`, body),
  signInStatus: (state: string) =>
    request<SignInStatus>("GET", `/v1/oauth/sign-ins/${encodeURIComponent(state)}`),
  testSavedSource: (name: string, body: { settings: Record<string, unknown> | null; credentials: Record<string, string> | null }) =>
    request<SourceTestResult>("POST", `/v1/saved-sources/${encodeURIComponent(name)}/test`, body),
  // web W113: choices for this scan only (none: the source's own settings)
  scanSavedSource: (name: string, choices?: ScanChoices) =>
    request<{ requested: boolean }>("POST", `/v1/saved-sources/${encodeURIComponent(name)}/scan`, choices),
  // web W92: take a saved source out of the queue before its run starts
  cancelSavedSourceScan: (name: string) =>
    request<void>("DELETE", `/v1/saved-sources/${encodeURIComponent(name)}/scan`),
  deleteSavedSource: (name: string) =>
    request<void>("DELETE", `/v1/saved-sources/${encodeURIComponent(name)}`),
  // web W23: Scan Now for a job file's source; a saved source's schedule switch
  scanJobSource: (name: string) =>
    request<{ requested: boolean }>("POST", `/v1/sources/${encodeURIComponent(name)}/scan`),
  // web W93: a saved source's schedule on its own; the reply says when it is next scanned
  setScanSchedule: (name: string, change: { schedule: ScanScheduleSpec | null; interval_minutes: number | null }) =>
    request<{ schedule: ScanScheduleSpec | null; interval_minutes: number | null; next_scan_ms: number | null }>(
      "PUT", `/v1/saved-sources/${encodeURIComponent(name)}/scan-schedule`, change),
  setSavedSchedule: (name: string, on: boolean) =>
    request<{ on: boolean }>("PUT", `/v1/saved-sources/${encodeURIComponent(name)}/schedule`, { on }),
  scanFolderSource: (name: string, choices?: ScanChoices) =>
    request<{ requested: boolean }>("POST", `/v1/folder-sources/${encodeURIComponent(name)}/scan`, choices),
  // web W113: what one scan of a source may choose from
  scanObjects: (name: string) =>
    request<ScanObjects>("GET", `/v1/inventory/sources/${encodeURIComponent(name)}/objects`),
  // web W25
  findings: (query: FindingQuery) => request<FindingsPage>("GET", `/v1/findings?${findingParams(query)}`),
  finding: (scope: FindingScope, id: string) =>
    request<FindingDetail>("GET", `/v1/findings/${scope}/${encodeURIComponent(id)}`),
  findingsExportUrl: (query: FindingQuery) => `${API_BASE}/v1/findings/export?${findingParams(query)}`,
  markNotSensitive: (id: string, reason: string) =>
    request<unknown>("PUT", `/v1/findings/${encodeURIComponent(id)}/suppression`, { reason }),
  undoNotSensitive: (id: string) =>
    request<null>("DELETE", `/v1/findings/${encodeURIComponent(id)}/suppression`),
  catalog: () => request<Catalog>("GET", "/v1/catalog"),
  // web W63: the Data Inventory
  inventory: (query: InventoryQuery) =>
    request<InventoryPage>("GET", `/v1/inventory?${inventoryParams(query)}`),
  // web W114: every object of the scanned systems, and the uploaded files
  inventoryObjects: (query: { q?: string; offset?: number; limit?: number; status?: InventoryStatus;
                              system?: string; object_type?: string }) =>
    request<InventoryObjectsPage>("GET", `/v1/inventory/objects?${inventoryParams(query)}`),
  inventoryUploads: (query: { q?: string; offset?: number; limit?: number; found?: "yes" | "no" }) =>
    request<InventoryUploadsPage>("GET", `/v1/inventory/uploads?${inventoryParams(query)}`),
  // web W121: an object's elements and a reviewer's decision on one
  objectElements: (name: string, object: string) =>
    request<ObjectElements>("GET", `/v1/inventory/sources/${encodeURIComponent(name)}/elements?object=${encodeURIComponent(object)}`),
  reviewElement: (name: string, body: ElementReviewBody) =>
    request<unknown>("PUT", `/v1/inventory/sources/${encodeURIComponent(name)}/elements/review`, body),
  inventorySystem: (name: string, query: InventoryQuery) =>
    request<InventorySystemPage>("GET", `/v1/inventory/sources/${encodeURIComponent(name)}?${inventoryParams(query)}`),
  setSourceOwner: (name: string, owner: string) =>
    request<InventoryOwner & { source: string }>("PUT", `/v1/sources/${encodeURIComponent(name)}/owner`, { owner }),
  // web W119: applications (groups of sources) and a source's business context
  applications: () => request<{ applications: Application[] }>("GET", "/v1/applications"),
  createApplication: (body: ApplicationBody) => request<Application>("POST", "/v1/applications", body),
  updateApplication: (id: string, body: ApplicationBody) =>
    request<Application>("PUT", `/v1/applications/${encodeURIComponent(id)}`, body),
  deleteApplication: (id: string) => request<null>("DELETE", `/v1/applications/${encodeURIComponent(id)}`),
  setSourceContext: (name: string, body: SourceContext) =>
    request<SourceContext & { source: string; set_by: string; set_ms: number }>(
      "PUT", `/v1/sources/${encodeURIComponent(name)}/context`, body),
  limits: () => request<Limits>("GET", "/v1/limits"),
  // truncated: the API lists the newest 200 scans only.
  listScans: () => request<{ scans: Scan[]; truncated: boolean }>("GET", "/v1/upload-scans"),
  getScan: (id: string) => request<Scan>("GET", `/v1/upload-scans/${id}`),
  createScan: (name: string) => request<Scan>("POST", "/v1/upload-scans", { name }),
  // PRD U9 (web W7): the person names the upload
  renameScan: (id: string, name: string) => request<Scan>("PATCH", `/v1/upload-scans/${id}`, { name }),
  startScan: (id: string, config: ScanConfig) =>
    request<Scan>("POST", `/v1/upload-scans/${id}/start`, config),
  // web W41: source runs on the Scans page, and their controls (a named reviewer)
  sourceRuns: (days = 7) =>
    request<{ runs: SourceRun[]; truncated: boolean; queued?: QueuedSource[] }>("GET", `/v1/source-runs?days=${days}`),
  controlSourceRun: (id: string, action: "pause" | "resume" | "stop") =>
    request<{ state: string }>("POST", `/v1/source-runs/${encodeURIComponent(id)}/control`, { action }),
  control: (id: string, action: "pause" | "resume" | "stop") =>
    request<Scan>("POST", `/v1/upload-scans/${id}/control`, { action }),
  deleteFiles: (id: string) => request<Scan>("DELETE", `/v1/upload-scans/${id}/files`),
  // web W20: a file sent in pieces that will not be finished
  cancelUpload: (id: string, uploadId: string) =>
    request<null>("DELETE", `/v1/upload-scans/${id}/uploads/${uploadId}`),
  removeDraftFile: (id: string, fileId: string) =>
    request<Scan>("DELETE", `/v1/upload-scans/${id}/files/${fileId}`),
  /** web W15: file and place narrow the rows; first gives the first N of every place;
   *  compare adds each row as another default style would write it. */
  preview: (id: string, page: number, style?: Style,
            view: { file?: string; place?: string; first?: number; compare?: Style } = {}) =>
    request<Preview>("GET", `/v1/upload-scans/${id}/preview?` + new URLSearchParams({
      page: String(page), ...(style ? { style } : {}), ...(view.file ? { file: view.file } : {}),
      ...(view.place ? { place: view.place } : {}), ...(view.first ? { first: String(view.first) } : {}),
      ...(view.compare ? { compare: view.compare } : {}) })),
  setTypeDecision: (id: string, entity: string,
                    body: { decision: "redact" | "keep"; style?: Style | null; reason?: string | null }) =>
    request("PUT", `/v1/upload-scans/${id}/decisions/types/${encodeURIComponent(entity)}`, body),
  clearTypeDecision: (id: string, entity: string) =>
    request("DELETE", `/v1/upload-scans/${id}/decisions/types/${encodeURIComponent(entity)}`),
  setFindingDecision: (id: string, occurrence: string,
                       body: { decision: "redact" | "keep" | null; style?: Style | null; reason?: string | null }) =>
    request("PUT", `/v1/upload-scans/${id}/decisions/findings/${occurrence}`, body),
  // web W33 (K6, K20): shapes by default; the original (reviewer, recorded) on request
  // gap T74: one draft file's first place, detected at the Broad level, as shapes
  // web W97: `original`, a reviewer's Show Values / Show Original (recorded)
  /** web W103: `place`, the part of the file (0: its first). */
  detectionPreview: (id: string, fileId: string, original = false, place = 0) => {
    const query = new URLSearchParams({ ...(original ? { original: "true" } : {}), ...(place ? { place: String(place) } : {}) }).toString();
    return request<DetectionPreview>("POST", `/v1/upload-scans/${encodeURIComponent(id)}/files/${encodeURIComponent(fileId)}/detection-preview` +
      (query ? `?${query}` : ""));
  },
  fileDocument: (id: string, fileId: string, original = false, style?: Style) => {
    const query = new URLSearchParams({ ...(original ? { original: "true" } : {}), ...(style ? { style } : {}) });
    const qs = query.toString();
    // Encoded: a file id read from a link must not rewrite the path or its query (review of PR #9).
    return request<FileDocument>("GET",
      `/v1/upload-scans/${encodeURIComponent(id)}/files/${encodeURIComponent(fileId)}/document` +
      (qs ? `?${qs}` : ""));
  },
  // web W40 (K6): one page of an image or PDF, a reviewer's request, recorded by the API
  // web W95: `values`, a reviewer's Show Values: the page with its found values (recorded)
  filePage: (id: string, fileId: string, page: number, style?: Style, values = false) => {
    const query = new URLSearchParams({ ...(style ? { style } : {}), ...(values ? { values: "true" } : {}) }).toString();
    return request<FilePage>("GET",
      `/v1/upload-scans/${encodeURIComponent(id)}/files/${encodeURIComponent(fileId)}/pages/${page}` +
      (query ? `?${query}` : ""));
  },
  // web W32 (K19): the redaction job chooses the style after detection
  setRedactionStyle: (id: string, style: Style, style_options: StyleOptions,
                      type_styles: Record<string, Style> = {}) =>
    request<Scan>("PUT", `/v1/upload-scans/${id}/redaction-style`, { style, style_options, type_styles }),
  approve: (id: string, style: Style, hashes: Record<string, string>) =>
    request<{ run_id: string; state: string }>("POST", `/v1/upload-scans/${id}/approve`,
                                               { style, hashes, confirm: true }),
  redactions: (id: string) => request<Redactions>("GET", `/v1/upload-scans/${id}/redactions`),
  results: (id: string) => request<Results>("GET", `/v1/upload-scans/${id}/results`),
  rescan: (id: string, mode?: "strict" | "balanced" | "broad") =>
    request<Scan>("POST", `/v1/upload-scans/${id}/rescan`, mode ? { mode } : {}),
  // web W30 (PRD C10): the same files with other settings
  rescanWith: (id: string, config: ScanConfig) =>
    request<Scan>("POST", `/v1/upload-scans/${id}/rescan`, { config }),
  rescanNotScanned: (id: string) =>
    request<Scan>("POST", `/v1/upload-scans/${id}/rescan`, { only: "not_scanned" }),
  // web W16 (PRD P9): scan one failed file again
  retryFile: (id: string, fileId: string) =>
    request<Scan>("POST", `/v1/upload-scans/${encodeURIComponent(id)}/files/${encodeURIComponent(fileId)}/retry`),
  fileDownloadUrl: (id: string, fileId: string) =>
    `${API_BASE}/v1/upload-scans/${id}/redactions/files/${fileId}`,
  // web W56: admins; the value goes in the body only, never the address; each lookup is recorded
  lookup: (entity: string, value: string) => request<LookupResult>("POST", "/v1/lookup", { entity, value }),
  lookups: () => request<{ lookups: LookupRecord[] }>("GET", "/v1/lookups?limit=20"),
  // web W112: one person by several identifiers; values in the body only, as lookup
  lookupPerson: (identifiers: { entity: string; value: string }[]) =>
    request<PersonResult>("POST", "/v1/lookup/person", { identifiers }),
  // web W55: a reviewer's; each fetch is recorded by the API (receipt_viewed)
  receipt: (id: string, fileId: string) => request<Receipt>(
    "GET", `/v1/upload-scans/${encodeURIComponent(id)}/redactions/files/${encodeURIComponent(fileId)}/receipt`),
  receiptPdfUrl: (id: string, fileId: string) =>
    `${API_BASE}/v1/upload-scans/${encodeURIComponent(id)}/redactions/files/${encodeURIComponent(fileId)}/receipt.pdf`,
  reportUrl: (id: string) => `${API_BASE}/v1/upload-scans/${id}/report`,
  reportPdfUrl: (id: string) => `${API_BASE}/v1/upload-scans/${id}/report.pdf`,  // web W17 (PRD R8)
  // web W17 (PRD P10): scans that ended since a time
  notices: (sinceMs: number) => request<{ notices: Notice[]; now_ms: number }>("GET", `/v1/notices?since_ms=${sinceMs}`),
  // web W13 (PRD R5): a reviewer's, recorded by the API; filters as on screen
  redactedLog: (id: string, query: RedactedLogQuery) =>
    request<RedactedLog>("GET", `/v1/upload-scans/${encodeURIComponent(id)}/redacted-log?${findingParams(query)}`),
  redactedLogCsvUrl: (id: string, query: RedactedLogQuery) =>
    `${API_BASE}/v1/upload-scans/${encodeURIComponent(id)}/redacted-log.csv?${findingParams({ ...query, offset: undefined })}`,
  archiveUrl: (id: string) => `${API_BASE}/v1/upload-scans/${id}/redactions/archive`,
};

/** One request with a file (or a piece of it) as its raw body, reporting progress through
 *  the body. Resolves with any answer from the server; a request that gets none rejects with
 *  upload_interrupted, or upload_cancelled once the signal aborts. */
function send(method: string, path: string, body: Blob, headers: Record<string, string>,
              onProgress?: (loaded: number) => void,
              signal?: AbortSignal): Promise<{ status: number; payload: unknown }> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new ApiError(0, "upload_cancelled"));
      return;
    }
    const xhr = new XMLHttpRequest();
    signal?.addEventListener("abort", () => xhr.abort(), { once: true });
    xhr.onabort = () => reject(new ApiError(0, "upload_cancelled"));
    xhr.open(method, `${API_BASE}${path}`);
    for (const [name, value] of Object.entries({ ...baseHeaders(), ...headers })) {
      xhr.setRequestHeader(name, value);
    }
    xhr.upload.onprogress = (event) => onProgress?.(event.loaded);
    xhr.onerror = () => reject(new ApiError(0, "upload_interrupted"));
    xhr.onload = () => {
      let payload: unknown = null;
      try { payload = JSON.parse(xhr.responseText); } catch { /* not JSON */ }
      if (xhr.status === 401) unauthorized?.();
      resolve({ status: xhr.status, payload });
    };
    xhr.send(body);
  });
}

function failure(status: number, payload: unknown): ApiError {
  const detail = (payload as { detail?: unknown } | null)?.detail;
  return new ApiError(status, typeof detail === "string" ? detail : `http_${status}`);
}

/** web W20 (PRD U6): a file over this size is sent in pieces of it, and resumed after a
 *  dropped connection. The server keeps whole 64 KiB blocks, so this is a multiple of them. */
export const PIECE_BYTES = 8 * 1024 * 1024;
/** How long to wait before each new try after a dropped connection: about four minutes in
 *  all. The server keeps an unfinished file for an hour, so the person's Retry resumes too. */
export const RESUME_WAITS_MS = [1_000, 2_000, 4_000, 8_000, 15_000, 30_000, 30_000, 30_000,
                                30_000, 30_000, 30_000];

/** Where a file sent in pieces is on the server: kept by the caller between tries, so a
 *  Retry resumes it rather than sending it again from the start. */
export interface PieceUpload { id?: string }

interface UploadState { id: string; offset: number; size: number }

// Answers that mean "ask where to resume, then try again": the connection, or the server busy.
const resumable = (caught: ApiError) => caught.status === 0
  || caught.code === "upload_offset_mismatch" || caught.code === "upload_busy"
  || (caught.status >= 500 && caught.code !== "storage_full");

const wait = (ms: number, signal?: AbortSignal) => new Promise<void>((resolve, reject) => {
  const timer = setTimeout(resolve, ms);
  signal?.addEventListener("abort", () => {
    clearTimeout(timer);
    reject(new ApiError(0, "upload_cancelled"));
  }, { once: true });
});

async function sendInPieces(scanId: string, file: File, onProgress?: (fraction: number) => void,
                            signal?: AbortSignal, place: PieceUpload = {}): Promise<ScanFile> {
  try {
    return await sendPieces(scanId, file, place, onProgress, signal);
  } catch (caught) {
    // Cancelled while sending or while waiting to resume: the server lets go of it too.
    if (caught instanceof ApiError && caught.code === "upload_cancelled" && place.id) {
      void api.cancelUpload(scanId, place.id).catch(() => undefined);
      place.id = undefined;
    }
    throw caught;
  }
}

async function sendPieces(scanId: string, file: File, place: PieceUpload,
                          onProgress?: (fraction: number) => void,
                          signal?: AbortSignal): Promise<ScanFile> {
  const base = `/v1/upload-scans/${scanId}/uploads`;
  let tries = 0;
  for (;;) {
    try {
      let offset = 0;
      if (place.id) {
        offset = (await request<UploadState>("GET", `${base}/${place.id}`)).offset;
      } else {
        place.id = (await request<UploadState>("POST", base, { name: file.name, size: file.size })).id;
      }
      for (;;) {
        const end = Math.min(file.size, offset + PIECE_BYTES);
        const start = offset;
        const answer = await send("PATCH", `${base}/${place.id}`, file.slice(start, end),
                                  { "Upload-Offset": String(start) },
                                  (loaded) => onProgress?.((start + loaded) / file.size), signal);
        if (answer.status === 201) {
          place.id = undefined;
          return answer.payload as ScanFile;
        }
        if (answer.status !== 200) throw failure(answer.status, answer.payload);
        offset = (answer.payload as UploadState).offset;
        tries = 0;  // it moved: the waits start again
      }
    } catch (caught) {
      if (!(caught instanceof ApiError) || caught.code === "upload_cancelled") throw caught;
      if (caught.code === "upload_not_found") place.id = undefined;  // expired: from the start
      else if (!resumable(caught)) throw caught;
      if (tries >= RESUME_WAITS_MS.length) throw new ApiError(0, "upload_interrupted");
      await wait(RESUME_WAITS_MS[tries++], signal);
    }
  }
}

/** Upload one file as a raw body (never multipart), reporting progress. The name travels
 *  URL-encoded in a header, or in a JSON body for a file sent in pieces, never in the URL.
 *  signal (web W7, PRD U4): aborting cancels the upload; it rejects with upload_cancelled.
 *  place (web W20): for a file over PIECE_BYTES, where it got to on the server. */
export async function uploadFile(scanId: string, file: File,
                                 onProgress?: (fraction: number) => void,
                                 signal?: AbortSignal, place?: PieceUpload): Promise<ScanFile> {
  if (file.size > PIECE_BYTES) return sendInPieces(scanId, file, onProgress, signal, place);
  const answer = await send("PUT", `/v1/upload-scans/${scanId}/files`, file,
                            { "X-File-Name": encodeURIComponent(file.name) },
                            (loaded) => onProgress?.(file.size ? loaded / file.size : 1), signal);
  if (answer.status >= 200 && answer.status < 300) return answer.payload as ScanFile;
  throw failure(answer.status, answer.payload);
}

/** web W63: the inventory export as a file, fetched so the page can say it is preparing and show
 *  a failure (a plain link gives neither on a large estate). */
/** web W134: one object's Summary or Detailed Report (CSV), named as the server names it. */
export async function downloadObjectReport(system: string, object: string, level: "summary" | "detailed"
                                           ): Promise<{ blob: Blob; name: string }> {
  const params = new URLSearchParams({ object, level }).toString();
  let response: Response;
  try {
    response = await fetch(`${API_BASE}/v1/inventory/sources/${encodeURIComponent(system)}/report?${params}`,
                           { headers: baseHeaders() });
  } catch {
    throw new ApiError(0, "api_unreachable");
  }
  if (!response.ok) {
    if (response.status === 401) unauthorized?.();
    const payload = await response.json().catch(() => null);
    throw new ApiError(response.status, typeof payload?.detail === "string" ? payload.detail : `http_${response.status}`);
  }
  const named = /filename\*=UTF-8''([^;]+)/.exec(response.headers.get("content-disposition") ?? "");
  return { blob: await response.blob(), name: named ? decodeURIComponent(named[1]) : `${level}.csv` };
}

export async function downloadInventory(query: InventoryQuery, format: "csv" | "xlsx",
                                        level: "systems" | "objects", system?: string): Promise<{ blob: Blob; name: string }> {
  const params = inventoryParams({ ...query, group: undefined, value: undefined, offset: undefined });
  const extra = new URLSearchParams({ format, level, ...(system ? { system } : {}) }).toString();
  let response: Response;
  try {
    response = await fetch(`${API_BASE}/v1/inventory/export?${params ? `${params}&` : ""}${extra}`,
                           { headers: baseHeaders() });
  } catch {
    throw new ApiError(0, "api_unreachable");
  }
  if (!response.ok) {
    if (response.status === 401) unauthorized?.();
    const payload = await response.json().catch(() => null);
    throw new ApiError(response.status, typeof payload?.detail === "string" ? payload.detail : `http_${response.status}`);
  }
  const stem = system ? `data-inventory-${system}` : "data-inventory";
  return { blob: await response.blob(), name: format === "xlsx" ? `${stem}.xlsx` : `${stem}-${system ? "objects" : level}.csv` };
}
