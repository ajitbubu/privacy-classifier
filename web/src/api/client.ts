/**
 * The only way the app talks to the backend: same-origin /api, through the
 * local proxy that adds the API key (eng D5). Every request carries the CSRF
 * header the proxy and the API require for writes. Errors surface the API's
 * fixed code, never a message built from data.
 */
import type {
  Catalog, Health, Limits, Preview, Redactions, Results, Scan, ScanConfig, ScanFile, Style,
} from "./types";

export const API_BASE = "/api";
const HEADERS = { "X-PII-CSRF": "1" };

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
      headers: body === undefined ? HEADERS : { ...HEADERS, "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "api_unreachable");
  }
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = payload?.detail;
    const code = typeof detail === "string" ? detail : detail?.code ?? `http_${response.status}`;
    throw new ApiError(response.status, code, detail);
  }
  return payload as T;
}

export const api = {
  health: () => request<Health>("GET", "/v1/health"),
  catalog: () => request<Catalog>("GET", "/v1/catalog"),
  limits: () => request<Limits>("GET", "/v1/limits"),
  // truncated: the API lists the newest 200 scans only.
  listScans: () => request<{ scans: Scan[]; truncated: boolean }>("GET", "/v1/upload-scans"),
  getScan: (id: string) => request<Scan>("GET", `/v1/upload-scans/${id}`),
  createScan: (name: string) => request<Scan>("POST", "/v1/upload-scans", { name }),
  startScan: (id: string, config: ScanConfig) =>
    request<Scan>("POST", `/v1/upload-scans/${id}/start`, config),
  control: (id: string, action: "pause" | "resume" | "stop") =>
    request<Scan>("POST", `/v1/upload-scans/${id}/control`, { action }),
  deleteFiles: (id: string) => request<Scan>("DELETE", `/v1/upload-scans/${id}/files`),
  removeDraftFile: (id: string, fileId: string) =>
    request<Scan>("DELETE", `/v1/upload-scans/${id}/files/${fileId}`),
  preview: (id: string, page: number, style?: Style) =>
    request<Preview>("GET", `/v1/upload-scans/${id}/preview?page=${page}` +
      (style ? `&style=${style}` : "")),
  setTypeDecision: (id: string, entity: string,
                    body: { decision: "redact" | "keep"; style?: Style | null; reason?: string | null }) =>
    request("PUT", `/v1/upload-scans/${id}/decisions/types/${encodeURIComponent(entity)}`, body),
  clearTypeDecision: (id: string, entity: string) =>
    request("DELETE", `/v1/upload-scans/${id}/decisions/types/${encodeURIComponent(entity)}`),
  setFindingDecision: (id: string, occurrence: string,
                       body: { decision: "redact" | "keep" | null; style?: Style | null; reason?: string | null }) =>
    request("PUT", `/v1/upload-scans/${id}/decisions/findings/${occurrence}`, body),
  approve: (id: string, style: Style, hashes: Record<string, string>) =>
    request<{ run_id: string; state: string }>("POST", `/v1/upload-scans/${id}/approve`,
                                               { style, hashes, confirm: true }),
  redactions: (id: string) => request<Redactions>("GET", `/v1/upload-scans/${id}/redactions`),
  results: (id: string) => request<Results>("GET", `/v1/upload-scans/${id}/results`),
  rescan: (id: string, mode?: "strict" | "balanced") =>
    request<Scan>("POST", `/v1/upload-scans/${id}/rescan`, mode ? { mode } : {}),
  fileDownloadUrl: (id: string, fileId: string) =>
    `${API_BASE}/v1/upload-scans/${id}/redactions/files/${fileId}`,
  archiveUrl: (id: string) => `${API_BASE}/v1/upload-scans/${id}/redactions/archive`,
};

/** Upload one file as a raw body (never multipart), reporting progress. The
 *  name travels URL-encoded in a header, never in the URL. */
export function uploadFile(scanId: string, file: File,
                           onProgress?: (fraction: number) => void): Promise<ScanFile> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", `${API_BASE}/v1/upload-scans/${scanId}/files`);
    xhr.setRequestHeader("X-PII-CSRF", "1");
    xhr.setRequestHeader("X-File-Name", encodeURIComponent(file.name));
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress?.(event.loaded / event.total);
    };
    xhr.onerror = () => reject(new ApiError(0, "upload_interrupted"));
    xhr.onload = () => {
      let payload: { detail?: unknown } | null = null;
      try { payload = JSON.parse(xhr.responseText); } catch { /* not JSON */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(payload as unknown as ScanFile);
      else reject(new ApiError(xhr.status,
        typeof payload?.detail === "string" ? payload.detail : `http_${xhr.status}`));
    };
    xhr.send(file);
  });
}
