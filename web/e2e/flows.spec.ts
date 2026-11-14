/**
 * The three end-to-end flows of eng D12, against the real API, worker and
 * proxy. Each flow saves screenshots of the screens it passes through
 * (e2e/screenshots/, not committed) for visual review against the canvas.
 */
import { expect, type Page, test } from "@playwright/test";

import { file, RAW_VALUES, SAMPLE_CSV, SAMPLE_TXT } from "./fixtures";

const shot = (page: Page, name: string) =>
  page.screenshot({ path: `e2e/screenshots/${name}.png`, fullPage: true });

async function noRawValues(page: Page) {
  const text = await page.locator("body").innerText();
  for (const raw of RAW_VALUES) expect(text).not.toContain(raw);
}

async function uploadAndConfigure(page: Page, files: { name: string; mimeType: string; buffer: Buffer }[]) {
  await page.goto("/scans/new");
  await page.locator("label", { hasText: "Browse Files" }).locator("input").setInputFiles(files);
  await expect(page.getByText("Uploaded", { exact: true })).toHaveCount(files.length);
  await expect(page.getByRole("button", { name: /Continue to Configure/ }).first()).toBeEnabled();
  await shot(page, "1-upload");
  await page.getByRole("button", { name: /Continue to Configure/ }).first().click();
  await expect(page.getByRole("heading", { name: "Configure Detection" })).toBeVisible();
}

test("1. upload → configure → style → start", async ({ page }) => {
  await uploadAndConfigure(page, [file("notes.txt", SAMPLE_TXT), file("people.csv", SAMPLE_CSV),
                                  file("scan.pdf", "not really a pdf")]);
  await expect(page.getByRole("radio", { name: /^GDPR/ })).toBeChecked();
  await shot(page, "2-configure");
  await page.getByRole("button", { name: /^Continue/ }).first().click();
  await expect(page.getByRole("heading", { name: "Redaction Style" })).toBeVisible();
  await shot(page, "3-style");
  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Upload");
  await expect(page.getByRole("link", { name: "View Results" })).toBeVisible();
  await shot(page, "4-progress-done");
  await noRawValues(page);
});

async function startMany(page: Page, count: number) {
  const many = Array.from({ length: count }, (_, i) => file(`batch-${i}.txt`, SAMPLE_TXT));
  await uploadAndConfigure(page, many);
  await page.getByRole("button", { name: /^Continue/ }).first().click();
  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  const pause = page.getByRole("button", { name: "Pause", exact: true });
  await expect(pause).toBeVisible();
  await pause.click();
  await expect(page.getByText(/Resume will restart .* from the beginning/)).toBeVisible();
}

test("2a. pause → pausing → paused → resume", async ({ page }) => {
  await startMany(page, 12);
  await shot(page, "5-paused");
  await page.getByRole("button", { name: "Resume" }).click();
  await expect(page.getByRole("link", { name: "View Results" })).toBeVisible({ timeout: 60_000 });
});

test("2b. stop with confirmation keeps partial results", async ({ page }) => {
  await startMany(page, 40);
  await page.getByRole("button", { name: "Stop" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("will be marked Not Scanned");
  await shot(page, "6-stop-dialog");
  await dialog.getByRole("button", { name: "Stop Scan" }).click();
  await expect(page.getByText(/Stopped with partial results/)).toBeVisible();
  await shot(page, "7-stopped");
  await page.goto("/scans");
  await expect(page.getByRole("heading", { name: "Scans", exact: true })).toBeVisible();
  await shot(page, "8-running-scans");
});

test("3. preview → approve → run → download", async ({ page }) => {
  await uploadAndConfigure(page, [file("notes.txt", SAMPLE_TXT), file("people.csv", SAMPLE_CSV)]);
  await page.getByRole("button", { name: /^Continue/ }).first().click();
  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  await page.getByRole("link", { name: "View Results" }).click();
  await expect(page.getByText(/awaiting review\./)).toBeVisible();
  await shot(page, "9-results-before");
  await page.getByRole("link", { name: "Review and Approve" }).first().click();
  await expect(page.getByRole("heading", { name: "Redaction Preview" })).toBeVisible();
  await noRawValues(page);
  await shot(page, "10-preview");

  // Keep every phone number, with a reason (type rule).
  const phone = page.getByRole("group", { name: "Decision for Phone number" });
  await phone.getByRole("button").first().click();
  await phone.getByRole("option", { name: "Keep" }).click();
  await page.getByLabel(/Reason for keeping every Phone number/).fill("Company helpline");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Reason: Company helpline")).toBeVisible();

  await page.getByRole("checkbox").click();
  await page.getByRole("button", { name: /Approve and Redact/ }).click();
  await expect(page.getByText(/From approval at .* by Priya N\./)).toBeVisible();
  await shot(page, "11-results-after");
  await noRawValues(page);

  const href = await page.getByRole("link", { name: "Download redacted notes.txt" }).getAttribute("href");
  const body = await (await page.request.get(href!, { headers: { "X-PII-CSRF": "1" } })).text();
  expect(body).not.toContain("alex.morgan@example.com");
  expect(body).toContain("[EMAIL ADDRESS]");
  expect(body).toContain("+91 98765 43210");  // kept by the reviewer's rule
});
