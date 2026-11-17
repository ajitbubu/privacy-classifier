/**
 * Local proxy guard (ui eng D5 + outside #9). Requests through the proxy act as a
 * person: the one whose session cookie the browser sends, or, when the proxy
 * adds a key (PII_UI_API_KEY), that key's owner for anything that can reach it.
 * Every /api request must therefore come from this app in this browser:
 *
 *  - Host must be one of ours: stops DNS rebinding (evil.example -> 127.0.0.1).
 *  - Sec-Fetch-Site "cross-site" is refused outright.
 *  - Writes (anything but GET/HEAD) need our Origin and the X-PII-CSRF header.
 *    A cross-site page cannot add a custom header without a CORS preflight,
 *    which neither the proxy nor the API answers.
 *
 * Plain GETs stay possible without the header so downloads can be ordinary
 * links; a cross-site page cannot read their responses. The dev and preview
 * servers run with cors: false, so no preflight is ever answered.
 *
 * The guard and the proxy must agree on which paths are the API: only "/api/..."
 * is. Anything else that merely starts with "/api" ("/apiv1", "/api.x") gets
 * 404, never the proxy (apiPath below).
 */

export const CSRF_HEADER = "x-pii-csrf";

export interface GuardRequest {
  method: string;
  headers: Record<string, string | string[] | undefined>;
}

const SAFE = new Set(["GET", "HEAD"]);

function header(req: GuardRequest, name: string): string | undefined {
  const value = req.headers[name];
  return Array.isArray(value) ? value[0] : value;
}

/** Returns a fixed error code, or null when the request may be proxied. */
export function checkUiRequest(req: GuardRequest, allowedHosts: string[]): string | null {
  const host = header(req, "host");
  if (!host || !allowedHosts.includes(host)) return "host_not_allowed";
  if (header(req, "sec-fetch-site") === "cross-site") return "cross_site_request";

  const origin = header(req, "origin");
  if (origin !== undefined && !allowedHosts.some((h) => origin === `http://${h}`)) {
    return "origin_not_allowed";
  }
  if (SAFE.has(req.method.toUpperCase())) return null;
  if (origin === undefined) return "origin_required";
  if (header(req, CSRF_HEADER) !== "1") return "csrf_header_required";
  return null;
}

const API_PREFIX = /^\/api\//;

/** "api" for a path the proxy forwards, "refuse" for one that only looks like
 * it, null for everything else (the app's own files). */
export function apiPath(url: string): "api" | "refuse" | null {
  if (!url.startsWith("/api")) return null;
  return API_PREFIX.test(url) ? "api" : "refuse";
}

export function allowedHostsFor(port: number): string[] {
  return [`127.0.0.1:${port}`, `localhost:${port}`];
}

/** The X-Forwarded-* headers that could name a client or scheme. */
const FORWARDING_HEADERS = ["forwarded", "x-forwarded-for", "x-forwarded-host",
  "x-forwarded-port", "x-forwarded-proto"];

interface OutgoingRequest {
  setHeader(name: string, value: string): unknown;
  removeHeader(name: string): unknown;
}

/** uvicorn trusts X-Forwarded-For from 127.0.0.1, which is this proxy, and the
 * API counts wrong sign-in keys per client address. So the values the browser
 * sent are dropped and the proxy names the address that actually connected:
 * otherwise a caller could pick a new "address" for every guess. */
export function forwardFor(proxyReq: OutgoingRequest, remoteAddress: string | undefined): void {
  for (const name of FORWARDING_HEADERS) proxyReq.removeHeader(name);
  if (remoteAddress) proxyReq.setHeader("X-Forwarded-For", remoteAddress);
}
