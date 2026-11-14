/**
 * Local proxy guard (eng D5 + outside #9). The proxy adds the API key, so it is
 * the auth boundary: anything that can reach it acts as the signed-in person.
 * Every /api request must therefore come from this app in this browser:
 *
 *  - Host must be one of ours: stops DNS rebinding (evil.example -> 127.0.0.1).
 *  - Sec-Fetch-Site "cross-site" is refused outright.
 *  - Writes (anything but GET/HEAD) need our Origin and the X-PII-CSRF header.
 *    A cross-site page cannot add a custom header without a CORS preflight,
 *    which neither the proxy nor the API answers.
 *
 * Plain GETs stay possible without the header so downloads can be ordinary
 * links; a cross-site page cannot read their responses.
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

export function allowedHostsFor(port: number): string[] {
  return [`127.0.0.1:${port}`, `localhost:${port}`];
}
