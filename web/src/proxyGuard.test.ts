import { describe, expect, it } from "vitest";

import cases from "./proxyGuard.cases.json";
import { allowedHostsFor, apiPath, checkUiRequest, forwardFor } from "./proxyGuard";

// serve S2: the same cases run against pii_app/server.py (tests/integration/test_server.py), so the
// Vite proxy and the production server cannot drift apart.
interface Cases {
  hosts: string[];
  requests: { name: string; method: string; headers: Record<string, string>; expect: string | null }[];
  paths: { path: string; expect: "api" | "refuse" | null }[];
}
const CASES = cases as Cases;

describe("checkUiRequest", () => {
  it("uses the hosts the shared cases assume", () => {
    expect(allowedHostsFor(5173)).toEqual(CASES.hosts);
  });
  for (const c of CASES.requests) {
    it(c.name, () => {
      expect(checkUiRequest({ method: c.method, headers: c.headers }, CASES.hosts)).toBe(c.expect);
    });
  }
});

// Regression: "/apiv1/..." skipped the guard but was still proxied (PR #1 review).
describe("apiPath", () => {
  for (const c of CASES.paths) {
    it(c.path, () => expect(apiPath(c.path)).toBe(c.expect));
  }
  it("refuses a bare /api with a query", () => {
    expect(apiPath("/api?x=1")).toBe("refuse");
  });
});

// TODOS "Sign-in limits behind a proxy": uvicorn trusts X-Forwarded-For from this
// proxy, so a value the browser sent must never reach the API.
describe("forwardFor", () => {
  function outgoing(initial: Record<string, string>) {
    const headers = new Map(Object.entries(initial));
    return {
      headers,
      setHeader: (name: string, value: string) => headers.set(name.toLowerCase(), value),
      removeHeader: (name: string) => headers.delete(name.toLowerCase()),
    };
  }

  it("replaces forwarding headers the browser sent with the address that connected", () => {
    const req = outgoing({
      "x-forwarded-for": "10.0.0.7", "x-forwarded-proto": "https", forwarded: "for=10.0.0.8",
      "x-forwarded-host": "evil.example", "x-forwarded-port": "443", cookie: "kept",
    });
    forwardFor(req, "127.0.0.1");
    expect(Object.fromEntries(req.headers)).toEqual({ cookie: "kept", "x-forwarded-for": "127.0.0.1" });
  });

  it("names no client when the socket has no address", () => {
    const req = outgoing({ "x-forwarded-for": "10.0.0.7" });
    forwardFor(req, undefined);
    expect(req.headers.size).toBe(0);
  });
});
