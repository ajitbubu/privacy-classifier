import { describe, expect, it } from "vitest";

import { allowedHostsFor, apiPath, checkUiRequest } from "./proxyGuard";

const HOSTS = allowedHostsFor(5173);
const OURS = { host: "127.0.0.1:5173", origin: "http://127.0.0.1:5173" };

const check = (method: string, headers: Record<string, string>) =>
  checkUiRequest({ method, headers }, HOSTS);

describe("checkUiRequest", () => {
  it("allows our app's reads and writes", () => {
    expect(check("GET", { host: OURS.host })).toBeNull();
    expect(check("POST", { ...OURS, "x-pii-csrf": "1" })).toBeNull();
    expect(check("DELETE", { host: "localhost:5173", origin: "http://localhost:5173",
                             "x-pii-csrf": "1" })).toBeNull();
  });

  it("refuses other hosts (DNS rebinding)", () => {
    expect(check("GET", { host: "evil.example:5173" })).toBe("host_not_allowed");
    expect(check("GET", {})).toBe("host_not_allowed");
    expect(check("GET", { host: "127.0.0.1:8000" })).toBe("host_not_allowed");
  });

  it("refuses cross-site and foreign origins", () => {
    expect(check("GET", { host: OURS.host, "sec-fetch-site": "cross-site" }))
      .toBe("cross_site_request");
    expect(check("GET", { host: OURS.host, origin: "https://evil.example" }))
      .toBe("origin_not_allowed");
    expect(check("POST", { host: OURS.host, origin: "http://127.0.0.1:5173.evil.example",
                           "x-pii-csrf": "1" })).toBe("origin_not_allowed");
  });

  it("needs origin and the CSRF header to write", () => {
    expect(check("POST", { host: OURS.host, "x-pii-csrf": "1" })).toBe("origin_required");
    expect(check("PUT", OURS)).toBe("csrf_header_required");
    expect(check("POST", { ...OURS, "x-pii-csrf": "yes" })).toBe("csrf_header_required");
  });
});

// Regression: "/apiv1/..." skipped the guard but was still proxied (PR #1 review).
describe("apiPath", () => {
  it("forwards only /api/...", () => {
    expect(apiPath("/api/v1/upload-scans")).toBe("api");
    expect(apiPath("/api/")).toBe("api");
  });
  it("refuses paths that only start with /api", () => {
    for (const url of ["/apiv1/upload-scans", "/api.v1/x", "/apix", "/api", "/api?x=1"]) {
      expect(apiPath(url), url).toBe("refuse");
    }
  });
  it("leaves the app's own files alone", () => {
    expect(apiPath("/")).toBeNull();
    expect(apiPath("/assets/index.js")).toBeNull();
    expect(apiPath("/scans/1/results")).toBeNull();
  });
});
