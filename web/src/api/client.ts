/**
 * The only way the app talks to the backend: same-origin /api, through the
 * local proxy (ui eng D5). The person is known to the API by their session cookie
 * (session/SessionGate.tsx), or by a key the proxy adds on a one-person
 * machine. Every request carries the CSRF header the proxy and the API require
 * for writes, plus the session's own CSRF value when signed in. Errors surface
 * the API's fixed code, never a message built from data.
 */
import type {
  Catalog, CustomType, CustomTypeEdit, FileDocument, FilePage, FindingDetail, FindingQuery, FindingScope, FindingsPage, FolderListing, Health, Limits, NewCustomType, NewReport, NewSavedSource, Overview, PatternTry, Policy, Notice, Preview, QueuedSource, RedactedLog, RedactedLogQuery, RedactionOverview, Redactions, ReportMeta, Results, SavedSource, Scan, ScanConfig, ScanFile, Session, SignInStarted, SignInStatus, SourceForms, SourceRun, SourceTestResult, SourceView, Style, StyleOptions,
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
  overview: (weeks: number) => request<Overview>("GET", `/v1/overview?weeks=${weeks}`),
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
                                            credentials: Record<string, string> | null; interval_minutes: number | null }) =>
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
  scanSavedSource: (name: string) =>
    request<{ requested: boolean }>("POST", `/v1/saved-sources/${encodeURIComponent(name)}/scan`),
  deleteSavedSource: (name: string) =>
    request<void>("DELETE", `/v1/saved-sources/${encodeURIComponent(name)}`),
  scanFolderSource: (name: string) =>
    request<{ requested: boolean }>("POST", `/v1/folder-sources/${encodeURIComponent(name)}/scan`),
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
  fileDocument: (id: string, fileId: string, original = false, style?: Style) => {
    const query = new URLSearchParams({ ...(original ? { original: "true" } : {}), ...(style ? { style } : {}) });
    const qs = query.toString();
    // Encoded: a file id read from a link must not rewrite the path or its query (review of PR #9).
    return request<FileDocument>("GET",
      `/v1/upload-scans/${encodeURIComponent(id)}/files/${encodeURIComponent(fileId)}/document` +
      (qs ? `?${qs}` : ""));
  },
  // web W40 (K6): one page of an image or PDF, a reviewer's request, recorded by the API
  filePage: (id: string, fileId: string, page: number, style?: Style) =>
    request<FilePage>("GET",
      `/v1/upload-scans/${encodeURIComponent(id)}/files/${encodeURIComponent(fileId)}/pages/${page}` +
      (style ? `?${new URLSearchParams({ style })}` : "")),
  // web W32 (K19): the redaction job chooses the style after detection
  setRedactionStyle: (id: string, style: Style, style_options: StyleOptions,
                      type_styles: Record<string, Style> = {}) =>
    request<Scan>("PUT", `/v1/upload-scans/${id}/redaction-style`, { style, style_options, type_styles }),
  approve: (id: string, style: Style, hashes: Record<string, string>) =>
    request<{ run_id: string; state: string }>("POST", `/v1/upload-scans/${id}/approve`,
                                               { style, hashes, confirm: true }),
  redactions: (id: string) => request<Redactions>("GET", `/v1/upload-scans/${id}/redactions`),
  results: (id: string) => request<Results>("GET", `/v1/upload-scans/${id}/results`),
  rescan: (id: string, mode?: "strict" | "balanced") =>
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

/** Upload one file as a raw body (never multipart), reporting progress. The
 *  name travels URL-encoded in a header, never in the URL. */
/** signal (web W7, PRD U4): aborting cancels the upload; it rejects with upload_cancelled. */
export function uploadFile(scanId: string, file: File,
                           onProgress?: (fraction: number) => void,
                           signal?: AbortSignal): Promise<ScanFile> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new ApiError(0, "upload_cancelled"));
      return;
    }
    const xhr = new XMLHttpRequest();
    signal?.addEventListener("abort", () => xhr.abort(), { once: true });
    xhr.onabort = () => reject(new ApiError(0, "upload_cancelled"));
    xhr.open("PUT", `${API_BASE}/v1/upload-scans/${scanId}/files`);
    for (const [name, value] of Object.entries(baseHeaders())) xhr.setRequestHeader(name, value);
    xhr.setRequestHeader("X-File-Name", encodeURIComponent(file.name));
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress?.(event.loaded / event.total);
    };
    xhr.onerror = () => reject(new ApiError(0, "upload_interrupted"));
    xhr.onload = () => {
      let payload: { detail?: unknown } | null = null;
      try { payload = JSON.parse(xhr.responseText); } catch { /* not JSON */ }
      if (xhr.status === 401) unauthorized?.();
      if (xhr.status >= 200 && xhr.status < 300) resolve(payload as unknown as ScanFile);
      else reject(new ApiError(xhr.status,
        typeof payload?.detail === "string" ? payload.detail : `http_${xhr.status}`));
    };
    xhr.send(file);
  });
}
