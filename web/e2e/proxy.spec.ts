// Regression: /apiv1/... skipped the proxy guard (connect mounts "/api" only before
// "/" or ".", the proxy matched any "/api" prefix) and Vite answered CORS
// preflights for other localhost origins, so a page on another local port could
// act as the signed-in person. Found by /review + /qa on 2026-11-14 (PR #1).
import { expect, test } from "@playwright/test";

const FOREIGN = "http://localhost:3000";

test("paths that only start with /api never reach the API", async ({ request }) => {
  for (const path of ["/apiv1/upload-scans", "/api.v1/upload-scans", "/apix"]) {
    const write = await request.post(path, {
      headers: { Origin: FOREIGN, "x-pii-csrf": "1", "content-type": "application/json" },
      data: { name: "should not exist" },
    });
    expect(write.status(), path).toBe(404);
    expect((await request.get(path)).status(), path).toBe(404);
  }
});

test("the guard still covers /api/ itself", async ({ request }) => {
  const write = await request.post("/api/v1/upload-scans", {
    headers: { Origin: FOREIGN, "x-pii-csrf": "1", "content-type": "application/json" },
    data: { name: "should not exist" },
  });
  expect(write.status()).toBe(403);
});

test("the proxy answers no CORS preflight for other origins", async ({ request }) => {
  for (const path of ["/api/v1/upload-scans", "/apiv1/upload-scans"]) {
    const preflight = await request.fetch(path, {
      method: "OPTIONS",
      headers: { Origin: FOREIGN, "Access-Control-Request-Method": "POST",
                 "Access-Control-Request-Headers": "x-pii-csrf,content-type" },
    });
    expect(preflight.headers()["access-control-allow-origin"], path).toBeUndefined();
  }
});
