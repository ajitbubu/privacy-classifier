/**
 * The production entry point (serve S6): the built UI and the API on one origin, over
 * https, from pii_app.server (e2e/stack.mjs, port 8767). No Vite, no proxy: every
 * browser check is the server's own. The certificate is a throwaway self-signed one.
 */
import { expect, type Page, test } from "@playwright/test";

import { file, RAW_VALUES, SAMPLE_TXT } from "./fixtures";

const KEY = "e2e-reviewer-key-0123456789abcdef0123456789";
const ORIGIN = "https://127.0.0.1:8767";
test.use({ baseURL: ORIGIN, ignoreHTTPSErrors: true });

/** Every Content-Security-Policy violation the page reports, from its first script on. */
async function watchCsp(page: Page): Promise<string[]> {
  const violations: string[] = [];
  await page.exposeFunction("reportCspViolation", (v: string) => violations.push(v));
  await page.addInitScript(() => document.addEventListener("securitypolicyviolation", (e) =>
    (window as unknown as { reportCspViolation: (v: string) => void })
      .reportCspViolation(`${e.violatedDirective} ${e.blockedURI}`)));
  return violations;
}

async function signIn(page: Page) {
  await page.getByLabel("Your API key").fill(KEY);
  await page.getByRole("button", { name: "Sign In" }).click();
  await expect(page.getByRole("heading", { name: "Discovery Scans", exact: true })).toBeVisible();
}

test("sign in, upload, scan, approve and download the redacted copy over https", async ({ page }) => {
  const violations = await watchCsp(page);
  const first = await page.goto("/scans");
  const headers = first!.headers();
  expect(headers["content-security-policy"]).toContain("script-src 'self';");
  expect(headers["content-security-policy"]).toContain("frame-ancestors 'none'");
  expect(headers["strict-transport-security"]).toBe("max-age=31536000");
  await expect(page.getByRole("heading", { name: "Sign in to AI Data Discovery" })).toBeVisible();
  await signIn(page);

  const cookie = (await page.context().cookies()).find((c) => c.name === "pii_session")!;
  expect(cookie.secure).toBe(true);
  expect(cookie.httpOnly).toBe(true);

  await page.goto("/scans/new");
  await page.locator("label", { hasText: "Browse Files" }).locator("input")
    .setInputFiles([file("notes.txt", SAMPLE_TXT)]);
  await expect(page.getByText("Uploaded", { exact: true })).toHaveCount(1);
  await page.getByRole("button", { name: /Continue to Configure/ }).first().click();
  await expect(page.getByRole("heading", { name: "Configure Detection" })).toBeVisible();
  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  await page.getByRole("link", { name: "View Results" }).click();
  // web W32 (K19): redaction is its own job, started from the results
  await page.getByRole("link", { name: "Start Redaction Job" }).first().click();
  await expect(page.getByRole("heading", { name: "Redaction Style" })).toBeVisible();
  await page.getByRole("button", { name: /Continue to Review/ }).first().click();
  await expect(page.getByRole("heading", { name: "Redaction Preview" })).toBeVisible();
  const text = await page.locator("body").innerText();
  for (const raw of RAW_VALUES) expect(text).not.toContain(raw);
  await page.getByRole("checkbox").click();
  await page.getByRole("button", { name: /Approve and Redact/ }).click();
  await expect(page.getByText(/From approval at .* by Priya N\./)).toBeVisible();

  await page.getByRole("tab", { name: /^By File/ }).click();  // web W72: files have their own tab
  const href = await page.getByRole("link", { name: "Download redacted notes.txt" }).getAttribute("href");
  expect(href).toMatch(/^\/api\//);
  const copy = await page.request.get(href!);
  expect(copy.headers()["cache-control"]).toBe("no-store");
  expect(await copy.text()).toBe("Name: Alex Morgan\nEmail: [EMAIL ADDRESS]\nPhone: [PHONE NUMBER]\n");

  // A page reload is served index.html for the app's own route, and keeps the session.
  await page.reload();
  await expect(page.getByText(/From approval at .* by Priya N\./)).toBeVisible();
  await page.getByRole("button", { name: "Sign Out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in to AI Data Discovery" })).toBeVisible();
  expect(violations).toEqual([]);  // the CSP blocked nothing the app needs
});

test("the server refuses what the development proxy refuses", async ({ page, request }) => {
  // Another site's write, even with the static header: its Origin is not ours.
  const foreign = await request.post("/api/v1/upload-scans", {
    headers: { Origin: "https://evil.example", "X-PII-CSRF": "1" }, data: { name: "x" } });
  expect(foreign.status()).toBe(403);
  expect((await foreign.json()).detail).toBe("origin_not_allowed");
  // Paths that only start with /api are neither the API nor a page.
  expect((await request.post("/apiv1/upload-scans", {
    headers: { Origin: ORIGIN, "X-PII-CSRF": "1" }, data: { name: "x" } })).status()).toBe(404);
  // On /api a browser is its session: an API key is dropped. Scripts use /v1 with one.
  expect((await request.get("/api/v1/catalog", { headers: { "X-API-Key": KEY } })).status()).toBe(401);
  expect((await request.get("/v1/catalog", { headers: { "X-API-Key": KEY } })).status()).toBe(200);

  // A signed-in session's write still needs the per-session CSRF value.
  await page.goto("/scans");
  await signIn(page);
  const forged = await page.request.post("/api/v1/upload-scans", {
    data: { name: "forged" }, headers: { "X-PII-CSRF": "1", Origin: ORIGIN } });
  expect(forged.status()).toBe(403);
  expect((await forged.json()).detail).toBe("session_csrf_required");
});
