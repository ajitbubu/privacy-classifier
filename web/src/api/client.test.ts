import { afterEach, describe, expect, it, vi } from "vitest";

import { api, ApiError } from "./client";

function respond(status: number, body: unknown) {
  return vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status }));
}

afterEach(() => vi.unstubAllGlobals());

describe("api client", () => {
  it("calls the proxy path with the CSRF header", async () => {
    const fetchMock = respond(200, { scans: [] });
    vi.stubGlobal("fetch", fetchMock);
    await api.listScans();
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/v1/upload-scans");
    expect(init.headers["X-PII-CSRF"]).toBe("1");
    expect(JSON.stringify(init.headers)).not.toMatch(/api-key/i);
  });

  it("surfaces the API's error code", async () => {
    vi.stubGlobal("fetch", respond(409, { detail: "scan_busy" }));
    await expect(api.deleteFiles("s1")).rejects.toMatchObject({ status: 409, code: "scan_busy" });
  });

  it("keeps structured details such as what changed", async () => {
    vi.stubGlobal("fetch", respond(409, {
      detail: { code: "approval_stale", changed: ["style"] } }));
    const error = (await api.approve("s1", "label", {}).catch((e: ApiError) => e)) as ApiError;
    expect(error.code).toBe("approval_stale");
    expect(error.detail).toEqual({ code: "approval_stale", changed: ["style"] });
  });

  it("reports an unreachable API as a code", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    await expect(api.health()).rejects.toMatchObject({ status: 0, code: "api_unreachable" });
  });
});
