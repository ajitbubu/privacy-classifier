/**
 * Browser sign-in against the real API, through a proxy that adds no key
 * (playwright.config.ts, port 5175). The key is the e2e reviewer's (stack.mjs).
 */
import { expect, type Page, test } from "@playwright/test";

import { file, SAMPLE_TXT } from "./fixtures";

const KEY = "e2e-reviewer-key-0123456789abcdef0123456789";
test.use({ baseURL: "http://127.0.0.1:5175" });

// The signed-in person's name in the top bar (web W52). The scans table names who started
// each scan too, so a page-wide text search matches more than once.
const signedInAs = (page: Page) =>
  page.getByRole("banner").getByText("Priya N.");

test("sign in as yourself, work, and sign out", async ({ page }) => {
  await page.goto("/scans");
  const signIn = page.getByRole("heading", { name: "Sign in to AI Data Discovery" });
  await expect(signIn).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Primary" })).toHaveCount(0);  // nothing else
  await page.screenshot({ path: "e2e/screenshots/13-sign-in.png", fullPage: true });

  await page.getByLabel("Your API key").fill("not-the-right-key-0123456789abcdef0123456");
  await page.getByRole("button", { name: "Sign In" }).click();
  await expect(page.getByRole("alert")).toContainText("That key wasn't recognised");

  await page.getByLabel("Your API key").fill(KEY);
  await page.getByRole("button", { name: "Sign In" }).click();
  await expect(page.getByRole("heading", { name: "Discovery Scans", exact: true })).toBeVisible();
  await expect(signedInAs(page)).toBeVisible();

  // The session is a cookie page scripts cannot read; the key is nowhere in the page.
  const cookie = (await page.context().cookies()).find((c) => c.name === "pii_session")!;
  expect(cookie.httpOnly).toBe(true);
  expect(cookie.sameSite).toBe("Strict");
  expect(await page.evaluate(() => document.cookie)).not.toContain("pii_session");
  expect(await page.content()).not.toContain(KEY);
  expect(await page.evaluate(() => JSON.stringify({ ...sessionStorage, ...localStorage }))).not.toContain(KEY);

  // A write works as this person: upload a file to a new scan.
  await page.goto("/scans/new");
  await page.locator("label", { hasText: "Browse Files" }).locator("input")
    .setInputFiles([file("notes.txt", SAMPLE_TXT)]);
  await expect(page.getByText("Uploaded", { exact: true })).toHaveCount(1);

  // A reload keeps the session.
  await page.goto("/scans");
  await page.reload();
  await expect(signedInAs(page)).toBeVisible();
  await expect(signIn).toHaveCount(0);

  await page.getByRole("button", { name: "Sign Out" }).click();
  await expect(signIn).toBeVisible();
  expect((await page.request.get("/api/v1/upload-scans")).status()).toBe(401);  // the cookie is dead
});

test("a write without the session's CSRF value is refused", async ({ page }) => {
  await page.goto("/scans");
  await page.getByLabel("Your API key").fill(KEY);
  await page.getByRole("button", { name: "Sign In" }).click();
  await expect(signedInAs(page)).toBeVisible();
  // What a forged request from another page would look like: the cookie, the
  // static header, but not the value only this app holds.
  const forged = await page.request.post("/api/v1/upload-scans", {
    data: { name: "forged" }, headers: { "X-PII-CSRF": "1", Origin: "http://127.0.0.1:5175" } });
  expect(forged.status()).toBe(403);
  expect((await forged.json()).detail).toBe("session_csrf_required");
});

test("add a custom data type, find it, redact it, delete it", async ({ page }) => {
  // Through the sign-in proxy: adding a custom type needs a named person.
  await page.goto("/scans/new");
  await page.getByLabel("Your API key").fill(KEY);
  await page.getByRole("button", { name: "Sign In" }).click();
  await page.locator("label", { hasText: "Browse Files" }).locator("input")
    .setInputFiles([file("staff.txt", "Staff EMP-123456 joined.\nEmail alex.morgan@example.com\n")]);
  await expect(page.getByText("Uploaded", { exact: true })).toHaveCount(1);
  await page.getByRole("button", { name: /Continue to Configure/ }).first().click();
  await expect(page.getByRole("heading", { name: "Configure Detection" })).toBeVisible();

  await page.locator("summary", { hasText: "Advanced" }).click();  // web W53: custom types are there
  await page.getByRole("button", { name: "Add Custom Data Type" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel(/^Name/).fill("Employee code");
  await dialog.getByLabel(/^Pattern/).fill("EMP-\\d{6}");
  await dialog.getByRole("button", { name: "Add Data Type" }).click();
  await expect(dialog).toHaveCount(0);
  // It appears under Custom, already switched on for this scan.
  await expect(page.getByRole("switch", { name: "Employee code" })).toHaveAttribute("aria-checked", "true");
  await page.screenshot({ path: "e2e/screenshots/16-custom-type.png", fullPage: true });

  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  await page.getByRole("link", { name: "View Results" }).click();
  // web W32 (K19): redaction is its own job, started from the results
  await page.getByRole("link", { name: "Start Redaction Job" }).first().click();
  await expect(page.getByRole("heading", { name: "Redaction Style" })).toBeVisible();
  await page.getByRole("button", { name: /Continue to Review/ }).first().click();
  await expect(page.getByText("[EMPLOYEE CODE]").first()).toBeVisible();
  expect(await page.locator("body").innerText()).not.toContain("EMP-123456");
  await page.getByRole("checkbox").click();
  await page.getByRole("button", { name: /Approve and Redact/ }).click();
  await expect(page.getByText(/From approval at .* by Priya N\./)).toBeVisible();
  await page.getByRole("tab", { name: /^By File/ }).click();  // web W72: files have their own tab
  const href = await page.getByRole("link", { name: "Download redacted staff.txt" }).getAttribute("href");
  expect(await (await page.request.get(href!)).text())
    .toBe("Staff [EMPLOYEE CODE] joined.\nEmail [EMAIL ADDRESS]\n");

  // Clean up, so other tests see no custom type: delete it from a new scan's Configure page.
  await page.goto("/scans/new");
  await page.locator("label", { hasText: "Browse Files" }).locator("input")
    .setInputFiles([file("other.txt", "nothing here\n")]);
  await page.getByRole("button", { name: /Continue to Configure/ }).first().click();
  await page.locator("summary", { hasText: "Advanced" }).click();
  await page.getByRole("button", { name: "Delete custom data type Employee code" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Delete Data Type" }).click();
  await expect(page.getByRole("switch", { name: "Employee code" })).toHaveCount(0);
});
