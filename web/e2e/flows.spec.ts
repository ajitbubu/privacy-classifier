/**
 * The three end-to-end flows of ui eng D12, against the real API, worker and
 * proxy. Each flow saves screenshots of the screens it passes through
 * (e2e/screenshots/, not committed) for visual review against the canvas.
 */
import { expect, type Locator, type Page, test } from "@playwright/test";

import { file, RAW_VALUES, SAMPLE_CSV, SAMPLE_TXT } from "./fixtures";

const shot = (page: Page, name: string) =>
  page.screenshot({ path: `e2e/screenshots/${name}.png`, fullPage: true });

async function noRawValues(page: Page) {
  const text = await page.locator("body").innerText();
  for (const raw of RAW_VALUES) expect(text).not.toContain(raw);
}

/** web W53: what a page folds under Advanced (the redaction job's options). web W72: Configure
 *  folds nothing, so there is nothing to open there. */
async function openAdvanced(page: Page) {
  const advanced = page.locator("summary", { hasText: "Advanced" });
  if (await advanced.count()) await advanced.click();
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

// PRD U1, S1
test("1. upload → configure → start detection", async ({ page }) => {
  await uploadAndConfigure(page, [file("notes.txt", SAMPLE_TXT), file("people.csv", SAMPLE_CSV),
                                  file("scan.pdf", "not really a pdf")]);
  // web W53 (redesign R5), W72: every built-in data type to start; the packs on the page, none chosen
  await expect(page.getByRole("status").filter({ hasText: "Every built-in data type" })).toBeVisible();
  await expect(page.getByRole("radio", { name: /^GDPR/ })).not.toBeChecked();
  await shot(page, "2-configure");
  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Upload");
  await expect(page.getByRole("link", { name: "View Results" })).toBeVisible();
  await shot(page, "4-progress-done");
  await noRawValues(page);
});

// web W7 (PRD U4, U9): the upload is named, the person continues while a file still uploads,
// and Start Detection waits for it.
test("1b. name the upload and continue while a file uploads", async ({ page }) => {
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/api/v1/upload-scans/*/files", async (route) => {
    if (route.request().method() === "PUT" && route.request().headers()["x-file-name"] === "late.txt") {
      await held;  // the browser is still sending this file
    }
    await route.continue();
  });
  await page.goto("/scans/new");
  await page.getByLabel("Upload name").fill("W7 branch files");
  await page.locator("label", { hasText: "Browse Files" }).locator("input")
    .setInputFiles([file("notes.txt", SAMPLE_TXT), file("late.txt", SAMPLE_TXT)]);
  await expect(page.getByText("Uploaded", { exact: true })).toHaveCount(1);
  await page.getByRole("button", { name: /Continue to Configure/ }).first().click();
  await expect(page.getByRole("heading", { name: "Configure Detection" })).toBeVisible();
  await expect(page.getByText("1 file is still uploading. Detection can start once it has.")).toBeVisible();
  await expect(page.getByRole("button", { name: /Start Detection/ }).first()).toBeDisabled();

  release();
  await expect(page.getByRole("button", { name: /Start Detection/ }).first()).toBeEnabled();
  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("W7 branch files");
  await expect(page.getByRole("link", { name: "View Results" })).toBeVisible();
  await page.goto("/scans");
  await page.getByRole("tab", { name: /^Completed/ }).click();
  await expect(page.getByRole("link", { name: "W7 branch files", exact: true })).toBeVisible();
  // web W17 (PRD P10): the scan that finished meanwhile is a notice on every page
  await expect(page.getByRole("region", { name: "Notices" })).toContainText("W7 branch files finished.");
});

// web W20 (PRD U6): a file over 8 MiB goes in pieces; a piece lost to a dropped connection is
// sent again from where the server got to, and the file arrives whole.
test("1c. a large file goes in pieces and resumes after a dropped connection", async ({ page }) => {
  const offsets: string[] = [];
  let dropped = false;
  await page.route("**/api/v1/upload-scans/*/uploads/*", async (route) => {
    if (route.request().method() !== "PATCH") return route.continue();
    offsets.push(route.request().headers()["upload-offset"]);
    if (!dropped && offsets.length === 2) {
      dropped = true;
      return route.abort("connectionreset");  // the second piece never reaches the server
    }
    return route.continue();
  });
  const big = SAMPLE_TXT + "Nothing personal on this line.\n".repeat(300_000);  // about 9.3 MB
  await page.goto("/scans/new");
  await page.locator("label", { hasText: "Browse Files" }).locator("input")
    .setInputFiles([file("large-notes.txt", big)]);
  await expect(page.getByText("Uploaded", { exact: true })).toHaveCount(1, { timeout: 30_000 });
  const piece = String(8 * 1024 * 1024);
  expect(offsets).toEqual(["0", piece, piece]);
  await expect(page.getByRole("table", { name: "Added files" })).toContainText("large-notes.txt");
});

async function startMany(page: Page, count: number) {
  const many = Array.from({ length: count }, (_, i) => file(`batch-${i}.txt`, SAMPLE_TXT));
  await uploadAndConfigure(page, many);
  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  const pause = page.getByRole("button", { name: "Pause", exact: true });
  await expect(pause).toBeVisible();
  await pause.click();
  // web W10 (K2): Pause says first that the file in hand is finished
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("then pause. Nothing is lost");
  await dialog.getByRole("button", { name: "Pause After This File" }).click();
  // web K2: the file in hand finishes, then the scan pauses.
  await expect(page.getByText(/Resume continues with the next file/)).toBeVisible();
}

test("2a. pause → pausing → paused → resume", async ({ page }) => {
  await startMany(page, 40);  // enough that the scan can't finish before Pause is confirmed
  await shot(page, "5-paused");
  await page.getByRole("button", { name: "Resume" }).click();
  // the scan's own control: a notice that the scan ended can carry a View Results link too
  await expect(page.getByRole("group", { name: "Scan controls" }).getByRole("link", { name: "View Results" }))
    .toBeVisible({ timeout: 60_000 });
});

// PRD S4, S9
test("2b. stop with confirmation keeps partial results", async ({ page }) => {
  await startMany(page, 40);
  await page.getByRole("button", { name: "Stop" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("won't be scanned");  // web K3
  await shot(page, "6-stop-dialog");
  await dialog.getByRole("button", { name: "Stop Scan" }).click();
  await expect(page.getByText(/Stopped with partial results/)).toBeVisible();
  await shot(page, "7-stopped");

  // The files the stop left unscanned can be scanned later; the rest keep their results.
  await page.getByRole("button", { name: /^Scan Remaining \d+ Files?$/ }).click();
  await expect(page.getByRole("link", { name: "View Results" })).toBeVisible({ timeout: 90_000 });
  await expect(page.getByText(/Stopped with partial results/)).toHaveCount(0);
  await expect(page.getByRole("button", { name: /Scan Remaining/ })).toHaveCount(0);
  await page.goto("/scans");
  await expect(page.getByRole("heading", { name: "Discovery Scans", exact: true })).toBeVisible();
  await shot(page, "8-running-scans");
});

test("3. preview → approve → run → download", async ({ page }) => {
  await uploadAndConfigure(page, [file("notes.txt", SAMPLE_TXT), file("people.csv", SAMPLE_CSV)]);
  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  await page.getByRole("link", { name: "View Results" }).click();
  await expect(page.getByText(/awaiting review\./)).toBeVisible();
  await shot(page, "9-results-before");
  // web W32 (K19): redaction is its own job, started from the results
  await page.getByRole("link", { name: "Start Redaction Job" }).first().click();
  await expect(page.getByRole("heading", { name: "Redaction Style" })).toBeVisible();
  await shot(page, "3-style");
  await page.getByRole("button", { name: /Continue to Review/ }).first().click();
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

  // web W15: samples by page or message, a second style to compare, the approval in words
  const samples = page.locator("section", { has: page.getByRole("heading", { name: "Samples" }) });
  await expect(samples.getByRole("button", { name: "First from each place" })).toHaveAttribute("aria-pressed", "true");
  await samples.getByRole("button", { name: /^people\.csv, Rows 1–1,000: / }).click();
  const findings = page.getByRole("table", { name: "Findings" });
  await expect(findings.getByRole("cell", { name: /^Row \d+/ }).first()).toBeVisible();
  await expect(findings).not.toContainText("notes.txt");
  await samples.getByRole("button", { name: "First from each place" }).click();
  await page.getByRole("checkbox").click();
  const compare = page.getByRole("group", { name: "Compare with" });
  await compare.getByRole("button").click();
  await compare.getByRole("option", { name: "Compare with Asterisks" }).click();
  await expect(findings.getByRole("columnheader", { name: "With Asterisks" })).toBeVisible();
  await expect(page.getByRole("checkbox")).toHaveAttribute("aria-checked", "true");  // comparing changes nothing
  await expect(page.locator("#approve-text")).toContainText(/Redact \d+ findings? in 2 files with Label \(1 data type set otherwise\)/);
  await expect(page.locator("#approve-text")).toContainText("You have looked at 2 of 2 pages and messages");
  await noRawValues(page);
  await shot(page, "10b-preview-compare");

  await page.getByRole("button", { name: /Approve and Redact/ }).click();
  await expect(page.getByText(/From approval at .* by Priya N\./)).toBeVisible();
  await shot(page, "11-results-after");
  await noRawValues(page);

  await page.getByRole("tab", { name: /^By File/ }).click();  // web W72: files have their own tab
  const href = await page.getByRole("link", { name: "Download redacted notes.txt" }).getAttribute("href");
  const body = await (await page.request.get(href!, { headers: { "X-PII-CSRF": "1" } })).text();
  expect(body).not.toContain("alex.morgan@example.com");
  expect(body).toContain("[EMAIL ADDRESS]");
  expect(body).toContain("+91 98765 43210");  // kept by the reviewer's rule

  // web W55 (redesign E2): the copy's verification receipt, counts frozen when written, no value
  await page.getByRole("button", { name: "Receipt for notes.txt" }).click();
  const receipt = page.getByRole("dialog", { name: "Verification Receipt" });
  await expect(receipt).toContainText("The re-scan of the copy found no approved value left and no new detection.");
  await expect(receipt.getByRole("heading", { name: "Written, by Data Type" })).toBeVisible();
  await expect(receipt.getByRole("row", { name: /Email address/ })).toBeVisible();
  await expect(receipt).toContainText("by Priya N.");
  await noRawValues(page);
  const receiptPdf = await receipt.getByRole("link", { name: /Download PDF/ }).getAttribute("href");
  const pdf = await page.request.get(receiptPdf!, { headers: { "X-PII-CSRF": "1" } });
  expect(pdf.headers()["content-type"]).toContain("application/pdf");
  await shot(page, "11b-receipt");
  await page.keyboard.press("Escape");
  await expect(receipt).toHaveCount(0);

  // web W13 (PRD R5): What Was Redacted is the Redacted Log, a row per value: what the copy
  // holds, the value's shape, file and place, style and approver; never the value.
  await page.getByRole("tab", { name: /^Redacted Log/ }).click();  // web W12, W72: its own tab
  const log = page.locator("section", { has: page.getByRole("heading", { name: "Redacted Log" }) });
  const email = log.getByRole("row", { name: /Email address.*\[EMAIL ADDRESS\].*XXXX\.XXXXXX@XXXXXXX\.XXX.*notes\.txt.*Label/ });
  await expect(email).toBeVisible();
  await expect(email).toContainText("Approved by Priya N.");
  await expect(log).not.toContainText("Phone number");  // kept, so not in the log
  await expect(log).not.toContainText("Company helpline");  // the reviewer's reason is not in the log
  await noRawValues(page);
  const logCsv = await log.getByRole("link", { name: /Export CSV/ }).getAttribute("href");
  const logText = await (await page.request.get(logCsv!, { headers: { "X-PII-CSRF": "1" } })).text();
  expect(logText.split("\n")[0].trim()).toBe(
    "data_type,masked_output,shape,file,location,style,drawn,redacted_ms,approved_by");
  expect(logText).toContain("EMAIL,[EMAIL ADDRESS],XXXX.XXXXXX@XXXXXXX.XXX,notes.txt,");
  for (const raw of RAW_VALUES) expect(logText).not.toContain(raw);
  // PRD R9: the kept phone number's count opens the Not Redacted tab filtered to it
  await page.getByRole("tab", { name: /^Breakdown/ }).click();
  await page.getByRole("link", { name: "2 Phone number not redacted: show them" }).click();
  const kept = page.locator("section", { has: page.getByRole("heading", { name: "Not Redacted: Phone number" }) });
  await expect(kept.getByRole("row", { name: /notes\.txt.*Phone number.*1.*Report only/ })).toBeVisible();

  // Download Report: the counts as CSV, no detected values.
  const report = await page.getByRole("link", { name: "Download Report" }).getAttribute("href");
  const csv = await page.request.get(report!, { headers: { "X-PII-CSRF": "1" } });
  expect(csv.headers()["content-type"]).toContain("text/csv");
  const text = await csv.text();
  expect(text.split("\n")[0].trim()).toBe(
    "section,name,coverage,coverage_reason,detected,redacted,not_redacted,awaiting,redaction,redaction_reason");
  expect(text).toContain("file,notes.txt,scanned,");
  for (const raw of RAW_VALUES) expect(text).not.toContain(raw);
});

test("4. style options: chosen in the redaction job, shown in Preview, written to the copy", async ({ page }) => {
  await uploadAndConfigure(page, [file("notes.txt", SAMPLE_TXT)]);
  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  await page.getByRole("link", { name: "View Results" }).click();
  // web W32 (K19): redaction is its own job, started from the results
  await page.getByRole("link", { name: "Start Redaction Job" }).first().click();
  await expect(page.getByRole("heading", { name: "Redaction Style" })).toBeVisible();

  const choose = async (group: string, option: string | RegExp) => {
    const select = page.getByRole("group", { name: group });
    await select.getByRole("button").first().click();
    await select.getByRole("option", { name: option }).click();
  };
  await openAdvanced(page);  // web W54 (redesign R3): Asterisks and the options are under Advanced
  await page.getByRole("radio", { name: /^Asterisks/ }).check({ force: true });
  await choose("Asterisk character", /^#/);
  await choose("Asterisk length", "Fixed (8 characters)");  // web K17, W9
  // The live examples follow the options (PRD X8).
  const compare = page.locator("section", { has: page.getByRole("heading", { name: "How Each Style Looks" }) });
  await expect(compare.locator(".compare-row--on dd")).toHaveText(/^########(, ########)*$/);
  await shot(page, "12-style-options");

  await page.getByRole("button", { name: /Continue to Review/ }).first().click();
  await expect(page.getByRole("heading", { name: "Redaction Preview" })).toBeVisible();
  await expect(page.getByText("########").first()).toBeVisible();
  await noRawValues(page);
  await page.getByRole("checkbox").click();
  await page.getByRole("button", { name: /Approve and Redact/ }).click();
  await expect(page.getByText(/From approval at .* by Priya N\./)).toBeVisible();

  await page.getByRole("tab", { name: /^By File/ }).click();  // web W72: files have their own tab
  const href = await page.getByRole("link", { name: "Download redacted notes.txt" }).getAttribute("href");
  const body = await (await page.request.get(href!, { headers: { "X-PII-CSRF": "1" } })).text();
  expect(body).toBe("Name: Alex Morgan\nEmail: ########\nPhone: ########\n");
});

test("5. save the choices as a policy, start another scan from it, delete it", async ({ page }) => {
  await uploadAndConfigure(page, [file("notes.txt", SAMPLE_TXT)]);
  await openAdvanced(page);
  // web W8: the category groups start closed
  await page.getByRole("button", { name: "Show Personal Information data types" }).click();
  const phone = page.getByRole("switch", { name: "Phone number" });
  await expect(phone).toHaveAttribute("aria-checked", "true");
  await phone.click();
  await page.getByRole("radio", { name: /^Strict/ }).check({ force: true });
  await page.getByRole("button", { name: "Save as Policy" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Policy name").fill("Support desk");
  await dialog.getByRole("button", { name: "Save Policy" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Use policy Support desk" })).toBeVisible();
  await shot(page, "14-configure-policy");

  // A new scan starts from the pack; the saved policy brings the choices back.
  await uploadAndConfigure(page, [file("other.txt", SAMPLE_TXT)]);
  await openAdvanced(page);
  await page.getByRole("button", { name: "Show Personal Information data types" }).click();
  await expect(page.getByRole("switch", { name: "Phone number" })).toHaveAttribute("aria-checked", "true");
  await page.getByRole("button", { name: "Use policy Support desk" }).click();
  await expect(page.getByRole("switch", { name: "Phone number" })).toHaveAttribute("aria-checked", "false");
  await expect(page.getByRole("radio", { name: /^Strict/ })).toBeChecked();
  await expect(page.getByRole("status").filter({ hasText: "Modified" })).toBeVisible();

  // The same name cannot be saved twice.
  await page.getByRole("button", { name: "Save as Policy" }).click();
  await dialog.getByLabel("Policy name").fill("Support desk");
  await dialog.getByRole("button", { name: "Save Policy" }).click();
  await expect(dialog.getByRole("alert")).toContainText("already exists");
  await dialog.getByRole("button", { name: "Cancel" }).click();

  await page.getByRole("button", { name: "Delete policy Support desk" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Delete Policy" }).click();
  await expect(page.getByRole("button", { name: "Use policy Support desk" })).toHaveCount(0);
});

test("6. a data type's own label text is written to the copy", async ({ page }) => {
  await uploadAndConfigure(page, [file("notes.txt", SAMPLE_TXT)]);
  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  await page.getByRole("link", { name: "View Results" }).click();
  // web W32 (K19): redaction is its own job, started from the results
  await page.getByRole("link", { name: "Start Redaction Job" }).first().click();
  await expect(page.getByRole("heading", { name: "Redaction Style" })).toBeVisible();
  await openAdvanced(page);  // web W54: label text is under Advanced
  await page.getByText("Change per type").click();
  await page.getByRole("textbox", { name: "Label text for Email address" }).fill("WORK EMAIL");
  await shot(page, "15-label-text");

  await page.getByRole("button", { name: /Continue to Review/ }).first().click();
  await expect(page.getByText("[WORK EMAIL]").first()).toBeVisible();
  await page.getByRole("checkbox").click();
  await page.getByRole("button", { name: /Approve and Redact/ }).click();
  await expect(page.getByText(/From approval at .* by Priya N\./)).toBeVisible();
  await page.getByRole("tab", { name: /^By File/ }).click();  // web W72: files have their own tab
  const href = await page.getByRole("link", { name: "Download redacted notes.txt" }).getAttribute("href");
  const body = await (await page.request.get(href!, { headers: { "X-PII-CSRF": "1" } })).text();
  expect(body).toBe("Name: Alex Morgan\nEmail: [WORK EMAIL]\nPhone: [PHONE NUMBER]\n");
});

test("7. numbered labels: one value, one number, in every file", async ({ page }) => {
  await uploadAndConfigure(page, [file("notes.txt", SAMPLE_TXT),
                                  file("other.txt", "Cc: sam.lee@example.org, alex.morgan@example.com\n")]);
  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  await page.getByRole("link", { name: "View Results" }).click();
  // web W32 (K19): redaction is its own job, started from the results
  await page.getByRole("link", { name: "Start Redaction Job" }).first().click();
  await expect(page.getByRole("heading", { name: "Redaction Style" })).toBeVisible();
  await openAdvanced(page);  // web W54: label options are under Advanced
  const numbering = page.getByRole("group", { name: "Label numbering" });
  await numbering.getByRole("button").first().click();
  await numbering.getByRole("option", { name: "Number each value" }).click();
  const compare = page.locator("section", { has: page.getByRole("heading", { name: "How Each Style Looks" }) });
  await expect(compare.locator(".compare-row--on dd")).toContainText("[EMAIL ADDRESS 1]");

  await page.getByRole("button", { name: /Continue to Review/ }).first().click();
  await expect(page.getByRole("heading", { name: "Redaction Preview" })).toBeVisible();
  await noRawValues(page);
  await page.getByRole("checkbox").click();
  await page.getByRole("button", { name: /Approve and Redact/ }).click();
  await expect(page.getByText(/From approval at .* by Priya N\./)).toBeVisible();

  await page.getByRole("tab", { name: /^By File/ }).click();  // web W72: files have their own tab
  const text = async (name: string) => {
    const href = await page.getByRole("link", { name: `Download redacted ${name}` }).getAttribute("href");
    return (await page.request.get(href!, { headers: { "X-PII-CSRF": "1" } })).text();
  };
  expect(await text("notes.txt")).toBe("Name: Alex Morgan\nEmail: [EMAIL ADDRESS 1]\nPhone: [PHONE NUMBER 1]\n");
  // The second file's new address is number 2; the one seen before keeps number 1.
  expect(await text("other.txt")).toBe("Cc: [EMAIL ADDRESS 2], [EMAIL ADDRESS 1]\n");
});

// web W38: a value on one side and what stands for it on the other are on the same line.
async function level(a: Locator, b: Locator) {
  const [one, two] = [await a.boundingBox(), await b.boundingBox()];
  expect(one && two).toBeTruthy();
  expect(Math.abs(one!.y - two!.y)).toBeLessThan(2);
}

// web W33, W54 (K6, K20; redesign E1): the detection viewer, one column, shapes first, the
// original on a reviewer's request (recorded); j and k step through the detections
test("8. review detections in the document viewer", async ({ page }) => {
  await uploadAndConfigure(page, [file("notes.txt", SAMPLE_TXT)]);
  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  await page.getByRole("link", { name: "View Results" }).click();
  await page.getByRole("link", { name: "Review Detections", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Detection Review" })).toBeVisible();
  const viewer = page.getByRole("region", { name: "Detections", exact: true });
  const email = viewer.getByRole("button", { name: /^Email address, \d+ of \d+$/ });
  await expect(email).toBeVisible();
  await expect(page.getByRole("region", { name: "Original", exact: true })).toHaveCount(0);  // one column
  await expect(page.locator(".dv-strip .dv-mark").first()).toBeAttached();
  await noRawValues(page);
  await shot(page, "16-detections");

  const inspector = page.getByRole("complementary", { name: "Selected Detection" });
  const total = await viewer.locator("button.dv-hit").count();
  for (let i = 0; i < total; i++) await page.keyboard.press("j");
  await expect(viewer.locator("button.dv-hit").last()).toHaveAttribute("aria-pressed", "true");
  await page.keyboard.press("k");
  await expect(viewer.locator("button.dv-hit").nth(Math.max(total - 2, 0))).toHaveAttribute("aria-pressed", "true");
  await expect(inspector).toContainText(/uncalibrated|found by a rule/);
  await noRawValues(page);  // no key shows the original

  await page.getByRole("button", { name: /Show Original/ }).click();
  await expect(viewer).toContainText("alex.morgan@example.com");
  await expect(viewer).toContainText("recorded on the scan's activity");
  await shot(page, "17-detections-original");
});

// web W38, W54: a long file is shown whole: wrapped lines never run over the next one (a grid
// with a max-height kept rows one line tall), and a detection picked in the table is brought
// into view.
test("8b. a long file in the viewer, whole", async ({ page }) => {
  const filler = "the quarterly figures were reviewed and nothing in this line is personal, it only wraps";
  const text = Array.from({ length: 150 }, (_, n) =>
    n === 120 ? `Line ${n}: contact jordan.lee@example.org about ${filler} ${filler}`
    : n === 140 ? `Line ${n}: call +91 98111 22334 today`
    : `Line ${n}: ${n % 7 === 0 ? `${filler} ${filler}` : "short line"}`).join("\n") + "\n";
  await uploadAndConfigure(page, [file("long.txt", text)]);
  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  await page.getByRole("link", { name: "View Results" }).click();
  await page.getByRole("link", { name: "Review Detections", exact: true }).click();
  await page.getByRole("button", { name: /Show Original/ }).click();
  const viewer = page.getByRole("region", { name: "Detections", exact: true });
  await expect(viewer).toContainText("Line 149: short line");
  expect(await page.evaluate(() => {
    const cells = [...document.querySelectorAll<HTMLElement>(".sbs-col .sbs-line")];
    return cells.flatMap((cell, i) => {
      const next = cells[i + 1];
      return [...(cell.scrollHeight > cell.clientHeight + 1 ? [`clipped ${i}`] : []),
              ...(next && next.getBoundingClientRect().top < cell.getBoundingClientRect().bottom - 1 ? [`overlap ${i}`] : [])];
    });
  })).toEqual([]);
  expect(await viewer.locator(".sbs-line").count()).toBe(151);  // 150 lines and the empty one after the last newline
  await page.getByRole("table").getByRole("button", { name: "Phone number" }).click();
  const phone = viewer.getByRole("button", { name: /^Phone number/ });
  await expect(phone).toBeInViewport({ ratio: 1 });
  await expect(phone).toContainText("98111");
  await shot(page, "17b-detections-long");
  await page.setViewportSize({ width: 375, height: 800 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
});

// web W37: the screen-reader text after each value is absolutely positioned; inside a viewer
// that scrolls without being positioned it escaped the box and made the page as tall as the
// whole document, a blank area below the card. The page ends with the layout.
async function pageEndsWithLayout(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollHeight
    - (document.querySelector<HTMLElement>(".app-shell")?.offsetHeight ?? 0))).toBeLessThanOrEqual(1);
}

test("8a. a long file's viewers do not stretch the page", async ({ page }) => {
  const long = Array.from({ length: 400 }, (_, n) => `Line ${n + 1} of the meeting notes.`).join("\n")
    + "\nWrite to alex.morgan@example.com about the minutes.\n";
  await uploadAndConfigure(page, [file("long-notes.txt", long)]);
  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  await page.getByRole("link", { name: "View Results" }).click();
  await page.getByRole("link", { name: "Review Detections", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Detection Review" })).toBeVisible();
  await expect(page.locator(".dv-hit").first()).toBeAttached();
  await pageEndsWithLayout(page);

  await page.goBack();
  await page.getByRole("link", { name: "Start Redaction Job" }).first().click();
  await page.getByRole("button", { name: /Continue to Review/ }).first().click();
  await expect(page.getByRole("region", { name: "Redacted", exact: true })).toContainText("[EMAIL ADDRESS]");
  await pageEndsWithLayout(page);
});

// web W34 (K21): the redaction job's review, original next to what the copy will contain
test("9. redaction job: original next to redacted, with the detection's detail", async ({ page }) => {
  await uploadAndConfigure(page, [file("notes.txt", SAMPLE_TXT)]);
  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  await page.getByRole("link", { name: "View Results" }).click();
  await page.getByRole("link", { name: "Start Redaction Job" }).first().click();
  await page.getByRole("button", { name: /Continue to Review/ }).first().click();
  const redacted = page.getByRole("region", { name: "Redacted", exact: true });
  await expect(redacted).toContainText("[EMAIL ADDRESS]");
  await noRawValues(page);
  await redacted.getByRole("button", { name: /Email address, written as/ }).click();
  const detail = page.getByRole("complementary", { name: "Email address" });
  await expect(detail).toContainText("[EMAIL ADDRESS]");
  await expect(detail).toContainText("Rule match");

  await page.getByRole("button", { name: /Show Original/ }).click();
  const original = page.getByRole("region", { name: "Original", exact: true });
  await expect(original).toContainText("alex.morgan@example.com");
  await expect(redacted).not.toContainText("alex.morgan@example.com");
  await level(original.getByRole("button", { name: /alex\.morgan@example\.com/ }),
              redacted.getByRole("button", { name: /Email address, written as/ }));
  await shot(page, "18-redaction-side-by-side");
});

// Canvas "AI Data Discovery" (web W21, W22, W25-W28): every rail section opens its page, against
// the real API, and none shows a value.
test("10. every section from the sidebar: Overview, Sources, Scans, Findings, Policies, Redaction, Reports, Lookup", async ({ page }) => {
  await uploadAndConfigure(page, [file("notes.txt", SAMPLE_TXT)]);
  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  await page.getByRole("link", { name: "View Results" }).click();
  await page.goto("/overview");  // web W67: "/" opens the persona's home
  await expect(page.getByRole("heading", { name: "Overview", level: 1 })).toBeVisible();
  await expect(page.getByRole("region", { name: "Key numbers" })).toContainText("Found in Uploads");
  await noRawValues(page);
  await shot(page, "19-overview");
  const rail = page.getByRole("navigation", { name: "Primary" });  // web W68: the design system's rail
  // web W70: the canvas's section names
  for (const [link, heading, name] of [["Sources", "Sources", "20-sources"], ["Discovery Scans", "Discovery Scans", "21-scans"],
                                       ["Findings & Review", "Findings & Review", "22-findings"], ["Policies", "Policies", "23-policies"],
                                       ["Protection Studio", "Protection Studio", "24-redaction"],
                                       ["Audit & Compliance", "Audit & Compliance", "25-reports"],
                                       ["Lookup", "Person Lookup", "26-lookup"]]) {  // web W56: an admin's
    await rail.getByRole("link", { name: new RegExp(`^${link}`) }).click();
    await expect(page.getByRole("heading", { name: heading, level: 1 })).toBeVisible();
    await noRawValues(page);
    await shot(page, name);
  }
  // Each connector's dialog stays inside the panel: a job file's long lines scroll, never widen
  // it (the dialog grid's column grew to the longest line and the content spilled out). For an
  // administrator a connector opens its form (web W24; a folder too, web W44); the job file is
  // one click away.
  await rail.getByRole("link", { name: /^Sources/ }).click();
  const fits = (dialog: Locator) => dialog.evaluate((d) => [...d.querySelectorAll("*")].filter((el) =>
    el.getBoundingClientRect().right > d.getBoundingClientRect().right + 1 && !el.closest("pre")).length);
  for (const connector of ["Folder or file share", "SQL database", "Amazon S3", "SFTP", "SharePoint Online"]) {
    // web W42: from the catalog's card
    await page.getByRole("region", { name: "Available Connectors" })
      .getByRole("button", { name: new RegExp(`^Set up ${connector}`) }).click();
    if (connector === "Folder or file share") {  // web W44: the same panel, the folder picker in it
      const panel = page.getByRole("dialog", { name: "Folder on this server configuration" });
      await expect(panel.getByRole("group", { name: "Folder" })).toBeVisible();
    }
    const form = page.getByRole("dialog", { name: / configuration$/ });
    await expect(form.getByRole("button", { name: "Test Connection" })).toBeEnabled();
    expect(await fits(form)).toBe(0);
    await form.getByRole("button", { name: "Use a Job File Instead" }).click();
    const jobFile = page.getByRole("dialog", { name: /With a Job File/ });
    await expect(jobFile.locator("pre")).toBeVisible();
    expect(await fits(jobFile)).toBe(0);
    await jobFile.getByRole("button", { name: "Close" }).click();
  }
  // Findings lists the scan's items as shapes.
  await rail.getByRole("link", { name: "Findings & Review" }).click();
  await expect(page.getByRole("table")).toContainText("Email address");
  await noRawValues(page);
  // A report made through the dialog is listed for download.
  await rail.getByRole("link", { name: "Audit & Compliance" }).click();
  await page.getByRole("button", { name: "Generate Risk by Source" }).click();
  await page.getByRole("dialog", { name: "Create a Report" }).getByRole("button", { name: "Generate Report" }).click();
  await expect(page.getByRole("table", { name: "Generated reports" })).toContainText("Risk by Source");
  // On a phone no section scrolls sideways (the Scans tabs once did, at 461px in 375).
  await page.setViewportSize({ width: 375, height: 812 });
  for (const path of ["/", "/sources", "/scans", "/findings", "/policies", "/redaction", "/reports", "/lookup"]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth), path).toBeLessThanOrEqual(375);
  }
});

// web W56 (redesign E3, R6): the person lookup over scheduled sources and upload scans still
// holding their files (TODOS.md); the value goes in the request body only and is gone from the
// page afterwards; each lookup is listed (never the value)
test("10b. person lookup: an upload found, no value kept, the lookup recorded", async ({ page }) => {
  const value = "lookup.person@example.org";
  await uploadAndConfigure(page, [file("person.txt", `Write to ${value} about the claim.\n`)]);
  await page.getByRole("button", { name: /Start Detection/ }).first().click();
  await page.getByRole("link", { name: "View Results" }).click();
  await expect(page).toHaveURL(/\/scans\/[^/]+\/results/);
  const scanId = page.url().split("/scans/")[1].split("/")[0];
  await page.goto("/lookup");
  await expect(page.getByRole("heading", { name: "Person Lookup", level: 1 })).toBeVisible();
  await expect(page.getByText(/Searches scheduled sources and upload scans still holding their files/)).toBeVisible();
  const type = page.getByRole("group", { name: "Data type" });
  await type.getByRole("button").first().click();
  await type.getByRole("option", { name: "Email address" }).click();
  const field = page.getByRole("textbox", { name: "Value" });
  await expect(field).toHaveAttribute("autocomplete", "off");
  await field.fill(value);
  const sent = page.waitForRequest((r) => r.url().endsWith("/v1/lookup") && r.method() === "POST");
  await page.getByRole("main").getByRole("button", { name: "Search", exact: true }).click();
  const request = await sent;
  expect(request.url()).not.toContain("example");
  expect(request.postDataJSON()).toEqual({ entity: "EMAIL", value });
  const where = page.getByRole("region", { name: "Where It Was Found" });
  await expect(where).toContainText("Email address:");
  await expect(where).toContainText("Found in 1 file in 1 upload scan still holding their files.");
  await expect(where.getByRole("link", { name: "person.txt" })).toHaveAttribute(
    "href", new RegExp(`^/scans/${scanId}/detections\\?file=`));
  await expect(field).toHaveValue("");
  expect(await page.content()).not.toContain(value);
  expect(page.url()).not.toContain("example");
  expect(await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }))).not.toContain(value);
  await expect(page.getByRole("region", { name: "Past Lookups" }).getByRole("row").nth(1)).toContainText("Email address");
  await shot(page, "26b-lookup");
});

// web W63: the Data Inventory end to end: a folder scanned in place (invented files), its
// system with risk and owner, its objects, Back to the same view, the export (no value in it),
// and no sideways scroll on a phone.
test("11. data inventory: a folder's system, its objects, back, export", async ({ page }) => {
  const { mkdtempSync, realpathSync, writeFileSync } = await import("node:fs");
  const { join } = await import("node:path");
  const { tmpdir } = await import("node:os");
  // the real path: folder sources refuse links, and macOS keeps temp folders behind /var -> /private/var
  const dir = realpathSync(mkdtempSync(join(tmpdir(), "pii-e2e-inventory-")));
  writeFileSync(join(dir, "people.csv"), SAMPLE_CSV);
  writeFileSync(join(dir, "notes.txt"), "Nothing personal here.");
  const created = await page.request.post("/api/v1/folder-sources", {
    headers: { "X-PII-CSRF": "1", Origin: "http://127.0.0.1:5174" },  // the proxy guard: a write needs our Origin
    data: { name: "e2e-share", path: dir, scan_now: true } });
  expect(created.status(), await created.text()).toBe(201);

  await page.goto("/inventory");
  await expect(page.getByRole("heading", { name: "Data Catalog", level: 1 })).toBeVisible();
  const row = page.getByRole("table", { name: "Systems" }).getByRole("row", { name: /e2e-share/ });
  await expect(async () => {  // the worker scans it when idle; Refresh, never a poll
    await page.getByRole("button", { name: /Refresh/ }).click();
    await expect(row.getByText("Medium")).toBeVisible({ timeout: 2_000 });
  }).toPass({ timeout: 60_000 });
  await noRawValues(page);
  await shot(page, "27-inventory");

  await page.getByRole("button", { name: "Set owner of e2e-share" }).click();
  await page.getByRole("textbox", { name: "Owner of e2e-share" }).fill("People team");
  await page.keyboard.press("Enter");
  await expect(row.getByText("People team")).toBeVisible();

  await page.goto("/inventory?type=EMAIL");
  await row.getByRole("link", { name: "e2e-share" }).click();
  await expect(page.getByRole("heading", { name: "e2e-share", level: 1 })).toBeVisible();
  const objects = page.getByRole("table", { name: "Objects in e2e-share" });
  await expect(objects.getByRole("row")).toHaveCount(2);  // people.csv only: the filter carries over
  await expect(objects).toContainText("people.csv");
  await noRawValues(page);
  await shot(page, "28-inventory-system");
  await page.goBack();
  await expect(page).toHaveURL(/\/inventory\?type=EMAIL$/);
  await expect(page.getByText(/Filtered by Email address/)).toBeVisible();

  const exported = await page.request.get("/api/v1/inventory/export?format=csv&level=objects",
                                          { headers: { "X-PII-CSRF": "1" } });
  const text = await exported.text();
  expect(text).toContain("not legal advice");
  expect(text).toContain("people.csv");
  for (const raw of RAW_VALUES) expect(text).not.toContain(raw);

  await page.setViewportSize({ width: 375, height: 812 });
  for (const path of ["/inventory", "/inventory/sources/e2e-share"]) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth), path).toBeLessThanOrEqual(375);
  }
});

// web W65-W71: personas. "/" opens the Overview with no persona, the chosen persona's home after
// a choice (kept across a reload, this browser only), with its flow above the page; the
// dashboards show no value.
test("12. personas: Viewing as opens the persona's home and flow; the dashboards", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/overview$/);
  await expect(page.getByRole("navigation", { name: /^Your flow/ })).toHaveCount(0);  // no persona, no flow
  const viewingAs = page.getByRole("group", { name: "Viewing as" });
  const rail = page.getByRole("navigation", { name: "Primary" });

  await viewingAs.getByRole("button").click();
  await page.getByRole("option", { name: "DPO / Privacy Analyst" }).click();
  await expect(page).toHaveURL(/\/findings$/);
  await expect(page.getByRole("heading", { name: "Findings & Review", level: 1 })).toBeVisible();
  const flow = page.getByRole("navigation", { name: /^Your flow/ });
  await expect(flow).toContainText("Step 1 of 4");
  await expect(rail.getByRole("link").first()).toHaveAccessibleName("Findings & Review , your home");
  await page.goto("/");
  await expect(page).toHaveURL(/\/findings$/);  // kept across a reload

  await rail.getByRole("link", { name: "Detection" }).click();
  await expect(page.getByRole("heading", { name: "Detection", level: 1 })).toBeVisible();
  await expect(flow).toContainText("Not part of your flow");
  await noRawValues(page);
  await shot(page, "29-detection");

  await rail.getByRole("link", { name: /^Protection Studio/ }).click();
  await expect(page.getByRole("region", { name: "Redaction totals" })).toContainText("Verified Copies");
  await expect(flow).toContainText("Step 3 of 4");
  await noRawValues(page);
  await shot(page, "30-redaction-dashboard");

  // a persona hides no section: Lookup is still in the rail for this admin key
  await expect(rail.getByRole("link", { name: "Lookup" })).toBeVisible();
  await viewingAs.getByRole("button").click();
  await page.getByRole("option", { name: "Everyone (Overview)" }).click();
  await page.goto("/");
  await expect(page).toHaveURL(/\/overview$/);
});
