import type { Page } from "@playwright/test";
// Invented sample values only.
export const SAMPLE_TXT = "Name: Alex Morgan\nEmail: alex.morgan@example.com\nPhone: +91 98765 43210\n";
export const SAMPLE_CSV = "Name,Email,Phone\r\nSam Lee,sam.lee@example.org,+91 91234 56789\r\n";
export const RAW_VALUES = ["alex.morgan@example.com", "sam.lee@example.org", "98765 43210", "91234 56789"];

export const file = (name: string, text: string) =>
  ({ name, mimeType: "text/plain", buffer: Buffer.from(text) });

/** web W86: the canvas's 4-step wizard: Configure's Continue, then Start Scan on Redaction Style. */
export async function startScan(page: Page) {
  await page.getByRole("button", { name: /^Continue/ }).first().click();
  await page.getByRole("heading", { name: "Choose Redaction Style", level: 1 }).waitFor();
  await page.getByRole("button", { name: /Start Scan/ }).first().click();
}
