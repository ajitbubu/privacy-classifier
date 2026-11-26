<!-- /autoplan restore point: "/Users/ajit/Code-base/All AI CODE/privacy-classifier/.gstack/tmp/autoplan/feat-w44-mail-signin-folder-panel-autoplan-restore-20261124-235006.md" -->
# web W15: Redaction Preview, samples by page or message, style comparison, approval copy

Plan item: docs/plans/2026-11-21-web-design-completion-plan.md, W15 ("Preview: samples by page or
message, compare styles without changing the approval, page context for reviewers (K6), approval
copy"). Decisions it builds on: web K1 and K8 (values are shapes; no character of a value is shown),
K6 (page context for reviewers and admins only, on request, never stored, audit-logged), K21 (the
redaction job's side by side), ui eng D17 (Approve and Redact runs exactly the previewed snapshot,
409 approval_stale otherwise).

## Implementation plan

### What exists today

- `GET /v1/upload-scans/{id}/preview?page=&style=` (api/routes.py get_preview, transform/preview.py
  build_preview): 25 findings per page across all files, in the store's order, each with its shape
  (`masked`) and what the copy will hold (`after`), the effective decision and style; the per-type
  Decisions table; the "Will also be removed" list; and `hashes`, the snapshot the approval sends
  back. Values are read from the stored upload, masked, and dropped; nothing is stored.
- A row says its file but not where in the file (no page, message, sheet or row).
- web/src/pages/RedactionPreview.tsx: a "Default style" tab bar sets the style the preview shows
  AND the style the approval sends; switching it unticks the approval box. The side by side
  (RedactionSideBySide, web W34) and the page view (PageView, web W40) already show a file's
  original next to the copy, for reviewers and admins who ask (K6, recorded as `original_viewed`).
- The approval checkbox reads "I've checked these samples. Redact the N findings ... as the default
  style, and remove the parts listed."

### 1. Samples by page or message

- Each preview row gains `place`: where in the file it is, from its locus, using one shared rule on
  the server (a `place_of(locus)` helper next to `section_output` in transform/preview.py):
  PDF page N (page text or form fields), picture page N, CSV row N, email headers, email body N or
  attachment, ZIP member N (with the member's place inside it), sheet and row for XLSX, line for
  text and logs. The web's `sectionTitle` (web/src/detections.ts) is replaced by the server's
  words so both views name a place the same way.
- `GET /preview` gains `file=` and `place=` filters, and the answer gains `places`: for each file,
  its places in document order with the number of findings, redact and keep. Built from the
  resolved findings the endpoint already loads (one pass, no extra file read).
- The Preview page gets a "Samples" panel: files, then their pages or messages with counts. Picking
  one shows that place's findings. A "First from each place" view (the default) shows up to 3
  findings from every page or message in order, so a reviewer sees every part of every file once
  without paging through 25-row pages of one long file.
- Places a reviewer has opened are counted in the browser for this visit only (not stored):
  "You have looked at 12 of 40 pages and messages".

### 2. Compare styles without changing the approval

- Split the two jobs of today's tab bar: "Style to apply" (what the approval sends, as today) and
  "Compare with" (a second style, or none). Changing "Compare with" never changes the approval or
  unticks the box; changing "Style to apply" still unticks it (the snapshot changes).
- `GET /preview` accepts `compare=<style>` and returns `after_compare` on each row, worked out the
  same way as `after` (after_text with the effective style for that finding when it follows the
  default; a per-type override or Keep shows the same in both). Hash and pseudonymize are offered
  for comparison only where their key is set (`_check_style`, as today).
- The findings table shows a third column "With <style>" when a comparison is on. The approval's
  `hashes` are computed for the style to apply only; `compare` is not part of them.

### 3. Page context for reviewers (K6)

- Each preview row gets "Show in context", for reviewers and admins: it scrolls the side by side
  (web W34) to that file and detection, and for a page format opens PageView at that page (web
  W40). Showing the original goes through the existing `/document?original=true` or page route,
  so it is recorded as `original_viewed` as today. Viewers do not get the link (K6); they keep the
  table with shapes.
- No new route and no new data: this part is navigation between views that exist.

### 4. Approval copy

- The approval box names what is being approved, from the preview answer:
  "Redact N findings in M files with <style> (K data types set otherwise), keep P findings
  (Q of them still need review), and remove the parts listed. You have looked at X of Y pages and
  messages." Files that can't be previewed are named with their reason, and the box says their
  findings are redacted all the same.
- The button stays "Approve and Redact". Looking at every place is not required to approve
  (it is shown, not enforced).

### Files

- src/pii_app/transform/preview.py: place_of, places summary, file and place filters, compare.
- src/pii_app/api/routes.py: get_preview's new query parameters (validated: file must belong to the
  scan, place from the summary, compare a known and available style).
- web/src/api/types.ts, web/src/api/client.ts: the new fields and parameters.
- web/src/pages/RedactionPreview.tsx: Samples panel, Compare with, Show in context, approval copy.
- web/src/pages/RedactionSideBySide.tsx: accept a requested file, detection and page.
- web/src/detections.ts: sectionTitle replaced by the server's place.
- Tests: tests/unit/test_preview*.py (place_of for every locus kind, places summary, filters,
  compare never in the hashes, compare refused for an unavailable style, viewer gets no context
  link), web/src/pages/RedactionPreview.test.tsx, web/e2e/flows.spec.ts flow 3 (preview, compare,
  approve).
- docs: the web plan's W15 entry ticked with what was built; PRD row for Preview if one applies.

### Security and privacy

- No value is stored or logged: `after_compare` is computed like `after` and dropped; logs keep
  scan id, page and row counts only.
- `place` is a position (page, row, member index), never a name from inside the file; ZIP member
  and attachment names stay on their own rows as today (web W19).
- The original stays behind the existing K6 routes and their audit.

### Not in this plan

- Storing which places a reviewer looked at, or requiring every place before approval.
- A preview of formats that can't be previewed today.
- Changing how the redacted copy is written.

## Review record

Built 2026-11-26 on feat/w15-preview (PR #57), one piece per commit. Where the build departs from
the plan above:

- Rows of a table (CSV, Parquet, Avro, XLSX/XLS sheets), JSON Lines and COBOL records are grouped
  into places of 1,000 (`PLACE_ROWS`; "Sheet 2 · Rows 1–1,000"), not one place per row: a long
  table would otherwise have as many places as rows. Each row still says its own row ("Row 14").
- Text and logs are one place each ("Text", "Log"), not one per line: the places are built from
  the findings alone (no extra file read), and a finding's line is not known without the text.
- JSON, YAML and XML are one place ("Fields"): their loci hold key names from inside the file.
- A file's unavailability is listed in `places` when it is known without reading the file
  (files deleted, a type or size Preview can't read); "the file couldn't be read" is still found
  only when a page of rows reads it.
- `first=N` (1 to 10) is a query parameter; the page asks for 3. `rows_total` is the number the
  pages are cut from; `total` stays every finding.
