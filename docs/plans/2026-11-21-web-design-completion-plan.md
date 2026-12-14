# Web UI design completion plan

**Date:** 2026-11-21. **Branch:** `feat/ui-design-completion`. **Cite as:** `web K<n>` (decisions),
`web W<n>` (tasks) — see docs/specs/README.md.

The web UI was built from the 14 Nov "Upload to Redaction" canvas as adjusted by the upload/UI
eng and design review (docs/plans/2026-11-14-upload-ui-eng-review.md, cited `ui`). The handed-over
designs below were never implemented. This plan implements them, and closes every PRD requirement
that is Partial (27) or Not built (10) in docs/specs/prd-upload-scan-redaction.md, except where a
decision below keeps a deliberate departure.

## Sources

| Canvas | Link | Version read | Boards used |
|---|---|---|---|
| AI Data Discovery — Upload to Redaction (current) | https://claude.ai/artifact/1kckusjZYSFaDbV8yTHiT7 | 1795291993-4007 | 00a Overview, 00b Sources, 00c/00d Add Source drawer, 01 Upload, 02 Configure, 03 Redaction Style, 04 Scan in Progress + 04b-e states, 05 Running Scans, 06 Scan Results, 06b Redacted Log, 07 Redaction Preview, Components, StateBadge |
| AI Data Discovery — Product Design | https://claude.ai/artifact/VuwiRUSvfW7r2oNXp9fBt7 | 1795292014-61a9 | 3 Findings, 4 Policy Editor, 5 Redaction Job (its Overview and Sources are superseded by the canvas above) |
| AI Data Discovery — Upload to Redaction (as built) | https://claude.ai/artifact/MWm3LUbMM6vQjXi44enSc2 | 1795292016-40d7 | what the current pages follow; reference only |

Reports has no canvas; its page reuses the Results layout (web W21).

## Decisions

Decided by the user on 2026-11-21:

- **K1 — Masked shape everywhere.** The UI never shows a character of a value. Where a value is
  represented, it is its *shape*: every letter and digit replaced with `X`, separators kept, capped at
  64 characters (`XXXX XXXX XXXX XXXX`, `XXXXX XXXXX`). This applies to Results, the Redacted Log,
  Findings, Preview and the Configure examples. It supersedes ui eng D4 (partial reveal: last 4 digits,
  first letters) and sets PRD R5's "masked preview".
  *Departure, 2026-12-03 (W95):* the user chose that in the redaction job's page view a reviewer
  may click Show Values to see the page with its found values as the file has them (pictures only,
  never as text; never by default; recorded as values_viewed). Viewers never.
- **K2 — Pause finishes the file in hand.** The state shows Pausing until that file is done; nothing is
  thrown away (PRD S2 as written). Supersedes ui eng D16. The worker keeps its lease by heartbeat while
  it finishes.
- **K3 — Stop also finishes the file in hand.** A Stopping state is shown meanwhile; the file's results
  are kept and the scan is then Stopped (PRD S4). The remaining files can be scanned with the same
  settings (`Scan Remaining N Files`, the existing re-queue).
- **K4 — Uploads: the design's set.** ZIP (unpacked in the isolated child, with depth, member-count,
  total-size and compression-ratio limits), PPTX, HTML, RTF, XLS, BMP/GIF/WEBP; resumable chunked upload;
  2 GB per file and 20 GB per upload where the format streams. Legacy DOC/PPT, PST and DICOM are
  refused with a reason.
- **K5 — Sources are added from the UI** for the five connectors that exist (folder, PostgreSQL, S3,
  SFTP, SharePoint). Credentials are entered in the browser, stored encrypted under their own key
  (never the storage or HMAC key), write-only (the browser only learns "set, by whom, when"),
  admin-only, and every change is audited without values. A security review gates the release.
- **K6 — Preview shows the page in context** for reviewers and admins only, computed on request,
  never stored, each view audit-logged without values. Viewers keep the findings table.
- **K7 — Allow and deny lists hold keyed fingerprints only** (the HMAC already used for findings), per
  data type. The value is never stored or shown; entries list by data type, who added them and when.

Defaults taken in this plan (each keeps an approved review decision; the user may override):

- **K8 — Shapes are computed at scan time** where the fingerprint is made and stored in
  `occurrences.shape`; never in the public scan result, logs or the results snapshot. A test fails if
  a stored shape contains a letter or digit other than `X`. (The Redacted Log pages through every value
  with filters; computing shapes on request would mean re-extracting each file on every page.)
- **K9 — Broad stays not offered** (ui eng D9; docs/eval/broad-level.md). PRD C7 stays Partial.
- **K10 — Completed stays grey, not green** (ui design 2A: a finished scan must not look safe).
- **K11 — Built review decisions the canvas leaves out are kept:** the capability badge ("can be
  redacted", ui design 1B), the Label Text column (PRD X4), "Start Detection" (ui design 1A),
  Undo / Modified / Reset to Pack (ui design 7C), the retention card, File Coverage and the
  redaction-progress banner on Results (ui design 1C, 2D), and the Decisions table, Keep with a
  reason and the "something changed" dialog in Preview (ui eng D17, D27; ui design 3B).
- **K12 — PCI DSS and GLBA packs wait for legal-reviewed rules** (PRD C1 stays Partial until then).
  The Overview lists only packs that exist. *Departure, 2026-11-29:* the user chose to build them
  now (gap T72), as candidates without legal review like every other pack (gap T70: no sign-off).
- **K13 — Connectors that do not exist are shown as not available,** never as connected. SharePoint
  stays client credentials (no delegated sign-in); there is no scanning agent.
- **K14 — One approver.** The Redaction Job design's second approver and Send Back are a later task.
- **K15 — Overview never adds counts of different units.** Upload scans count occurrences; scheduled
  sources count values per location. The Overview shows each with its own label.
- **K16 — Hotspot risk:** High when a source has unredacted findings of a RESTRICTED type, Medium
  for CONFIDENTIAL, Low otherwise.
- **K17 — "Keep the first letter of names" is not adopted** (it writes real characters into the
  redacted copy). The fixed asterisk length becomes 8, as drawn (PRD X3).
- **K18 — Roles (PRD S8):** the PRD's "analyst" is the reviewer role. Reviewers and admins control
  scans; viewers only view. Added: a reviewer controls only scans they started, an admin any.

Asked by the user later on 2026-11-21 (after testing a filled PDF form):

- **K19 — Detection and redaction are separate.** A scan only detects: Upload, Configure Detection,
  Scan, then the results. Redaction is its own job, started from a finished scan's results: choose the
  style, preview, approve, run. The New Scan stepper has three steps; the Redaction Style step moves
  into the redaction job. The style a scan already carries stays its starting point.
- **K20 — Detection viewer, side by side:** each file's extracted text with every detection marked
  by its label (type, confidence, decision) on one side, and the original text on the other. The
  original is K6's page context: reviewers and admins only, on request, never stored, audit-logged
  without values. Viewers see the labelled side, with values as shapes (K1). *Departure,
  2026-12-03 (W96):* as in the redaction job (W94), a reviewer's PDF or image opens as its page
  without asking first; each page shown is recorded; viewers keep the shapes.
- **K21 — Redaction job, side by side:** the original next to the redacted output (the output is
  what the writer will produce, built from the approved decisions), with the detection detail of
  each finding beside it (type, confidence, validation, decision, style). The original side follows
  K20's rule. *Departure, 2026-12-03 (W94):* the user chose that a reviewer's PDF or image opens
  as its page here without asking first; each page shown is still recorded, and viewers keep the shapes.

Decided by the user in the review of PR #9 (2026-11-21):

- **K22 — A per-type style is how a type is written, never whether it is redacted.** It lives in
  the scan configuration (`type_styles`, beside the default style and its options), set at Start
  Detection from a saved policy and by the redaction job. A finding's style is its own decision's,
  else its type's, else the default (store.effective_style). A kept or needs-review finding stays
  kept. (It used to save a 'redact' type rule, which redacted needs-review findings.)
- **K23 — A system stop ends the file in hand at once.** A person's Pause and Stop still finish
  it (K2, K3), but the retention sweep's stop (`stop_now`) interrupts it, so originals never
  outlive their retention while a large file finishes; that file is then not scanned.

## Tasks

Each task cites the PRD rows it closes; its code and tests cite `web W<n>` and those rows.

### Phase 0 — foundations

- [x] **W1** Spec: this plan, the `web` prefix, PRD notes for K1-K3 and K18, ui plan ledger notes that
  D4 and D16 are superseded. (done 2026-11-21)
- [x] **W2** Value-free shapes (K1, K8): `shape()`, migration `occurrences.shape`, Preview and catalog
  examples switched to shapes, tests. (R5, part) Done 2026-11-21: audit/shape.py masks every
  character except whitespace and the separators `-./:@_,+()#'` (an allowlist, so combining marks
  and other scripts' digits are masked too), secrets as a fixed 8 dots, cut at 64. Set where the
  value is fingerprinted, on StoredFinding only; migration 0017 `occurrences.shape`. Preview's Before
  column is the shape, and its After column is built from the shape: hash, pseudonymize and generalize
  show their label (their output comes from the value), partial shows kept positions as "·" in the
  style samples. Preview no longer needs the pseudonym key. All 79 catalog examples are shapes.
- [x] **W3** Pause and Stop finish the file (K2, K3): worker, store, Stopping state, tests. (S2, S4)
  Done 2026-11-21: the worker's control tick only heartbeats, so the child is never cut off; the
  checkpoint before the next file releases the scan as paused or stopped. Stop on a running or
  pausing scan sets `stopping` (store IN_FLIGHT = running, pausing, stopping: takeover, delete and
  retention treat it as in flight). The web shows a Stopping badge and button, "Finishing the
  current file" banners, Resume "continues with the next file", and the stop dialog's new copy.
  PRD S2 is Built.
- [x] **W4** Scan events: migration `scan_events`, the actor and time of every start, pause, resume,
  stop, rescan and finish; returned with the scan. (S7, V7) Done 2026-11-21: migration 0018; the
  start, control and rescan routes pass the signed-in actor; the worker's release records paused,
  stopped, completed or failed with no actor; a stop of a queued scan is `cancelled`, of a paused one
  `stopped` at once. GET scan returns `events`; Scan in Progress lists them (scans from before keep
  their start and end lines). PRD S7 Built.
- [x] **W5** Active time: `scans.active_ms`; paused time not counted; "Estimating" until 5% or 30 s.
  (P3, P4, P8) Done 2026-11-21: migration 0019 `active_ms`, `segment_started_ms` (set when a worker
  takes the scan, added in at release; a dead worker's segment is not counted; a full rescan restarts
  at 0, the remaining files add on). web/src/status/time.ts: active time, the estimate, files per
  minute, shared by Scan in Progress and Running Scans. Also: scan events now order by an
  auto-increment id, so two in the same millisecond keep their order (migration 0018, unreleased).
  PRD P3, P4, P8 Built.

### Phase 1 — the current screens, redrawn

- [x] **W6** Shared shell: "Step N of 4" stepper with links on finished steps, sidebar. Done
  2026-11-21: the stepper is a card (32px dots: primary current, accent done, muted to come;
  finished steps link to their page); every page header is a card with a 24px title, on the
  canvas's muted background with 16px gaps. The rail already is the design system's Sidebar; its
  sections are enabled as their pages land (W21-W28).
- [x] **W7** Upload: cancel and remove while uploading, folder rows with combined progress, upload-size
  meter, Not Added panel, name the upload, continue while uploading (`/start` refuses incomplete files).
  (U4, U9) Done 2026-11-22: the files live in an uploads store above the pages
  (web/src/upload-queue/UploadQueue.tsx), so uploads keep running on Configure, whose Start Detection waits
  for them; the server holds a reservation per file still streaming (migration 0024, renewed every
  30 s, given up after 120 s), refuses `/start` while one is live (`uploads_in_progress`) and counts
  them in the upload's size limit; `PATCH /v1/upload-scans/{id}` renames the upload. Files the
  server cannot take go to the Not Added panel with the reason and the fix. PRD U4 Built; U9 stays
  Partial (no scan groups).
- [x] **W8** Configure: pack descriptions, collapsible category groups with counts, custom group always
  shown, search and filter data types, sticky summary bar. (C5) Done 2026-11-22: the catalog gives
  each pack a description built from the types it switches on (region, count, categories; never
  that its law applies) and each category its line; groups start closed, as drawn, and open on
  request or on a search; Custom is always a group (the catalog still lists the category only once
  a custom type exists, so the Policies page and policy files are unchanged) and points to Custom
  Data Types below rather than repeating its Add button; the summary bar is sticky. PRD C5 Built.
- [x] **W9** Redaction Style: options for the chosen style only, live example, fixed length 8. (X3 note)
  Done 2026-11-22: the options shown are those of the styles in use (the default and any per-type
  style), titled after the style when there is one, and a style without options says so; a Live
  Example beside them (sticky on a wide screen) gives before and after, from the catalog's masked
  examples, never a value (K1), and how each style looks; a fixed-length mask is 8 characters in
  the writer (redact.FIXED_LENGTH) and in its mirror (styleSamples.ts), so approved scans and
  policies that use it now write 8.
- [x] **W10** Scan in Progress: stat cards, time block, stopped panel, files table with type and stage
  filter, timeline, configuration used, finish-the-file dialogs, percent by bytes. (P1, V7) Built
  2026-11-23: the percent is of the bytes read (bytesPercent: finished files whole, the file in hand
  by its progress); a Type column and type and stage filters; Pause asks first and says the file in
  hand is finished (K2), as Stop does (K3); the stopped panel names the files not scanned and the
  findings kept; the time block says when the scan finished. The figures, timeline and
  configuration were already there (W4, W5, W16). No API change.
- [x] **W11** Running Scans: search, state filter, sort, bulk pause/stop, one time cell, cancel dialog,
  2-second refresh, owner rule (K18). (V5, V6, P7, S8) Built 2026-11-23: search, filters, one time
  cell and the cancel dialog came with W41; added a sort (newest, oldest, least time left), a
  checkbox per scan the person may control with Pause / Resume / Stop for the selection (Stop asks
  first), a 2 s refresh, and the owner rule in the API (POST .../control and source-run control:
  403 owner_required for a reviewer who didn't start it; an admin any; a scheduled run an
  admin's) and in the UI (Running Scans and the scan page say who can).
- [x] **W12** Results: tabs, unique values next to occurrences, "% masked", partial label, file type
  column. (R2, R4, R10) Built 2026-11-23: tabs Summary, What Was Redacted and Not Redacted (the tab
  is ?tab= in the address, for W13's links); unique values from store.outcome_values (distinct
  keyed digests) beside every count; % masked (redacted of detected occurrences) for the totals,
  each type and each file; each file's type; a Partial results banner with its reason. PRD R2,
  R4, R10 Built.
- [x] **W13** Redacted Log tab: one row per value (type, masked output, shape, file and location,
  style, time, approver), filters, CSV export, any count opens the log filtered; reviewer+ and
  audited. (R5, R9, X10) Built 2026-11-23: GET /v1/upload-scans/{id}/redacted-log (entity, file_id,
  style, offset, limit) and redacted-log.csv, a named reviewer's (role_required otherwise); the
  first page of a view and each download are events (redacted_log_viewed, redacted_log_exported).
  Rows are the current run's verified Redact items (store.redacted_values); the output comes from
  the shape for black out, asterisks and label only; images and PDF pages say "black box", PDF
  form fields "left out of the copy" (X9). A viewer keeps the counts by file and type. Every
  Redacted and Not Redacted count links to its tab filtered (?entity=, ?file=). No migration.
- [x] **W14** Not Redacted reasons "report only" and "dismissed"; what remained after verification,
  every residual by type and location. (R6, R7) Built 2026-11-23: the reason comes from where the
  approved Keep came from (store.kept_because): a reviewer on that finding is "dismissed", a type
  rule "report_only", an unconfirmed finding "kept_needs_review"; no new decision value was needed.
  The re-scan of a copy collects every leftover (redact.Masked collect=True) instead of stopping
  at the first; the refused file's row keeps {code, entity, locus, count} (migration 0028,
  redaction_files.residuals; at most 200 places, then one entry counts the rest). The Not
  Redacted tab lists them under Left After Verification. Images and PDF pages: code only.
- [x] **W15** Preview: samples by page or message, compare styles without changing the approval, page
  context for reviewers (K6), approval copy. Built 2026-11-26 (docs/plans/2026-11-24-w15-preview-plan.md):
  - **Samples:** each preview row names its place and its position there from one server rule
    (transform/preview.place_of), which the detection viewer now uses too (its own wording is gone).
    A place is a position, never a key or name from inside the file. GET /preview takes file=,
    place= and first=N and lists every file's places with counts; the Samples panel shows the
    first 3 findings of every place by default, or one file's or place's, and counts the places
    this visit has shown (in the browser only).
  - **Compare:** "Style to apply" (what the approval sends) and "Compare with" (a With column,
    compare=<style>, after_compare per row); comparing never unticks the box or enters the hashes.
  - **Context (K6):** "Show in context" for reviewers and admins moves the side by side to the
    finding, and opens a PDF's or image's page; the original only through the recorded routes.
  - **Approval copy:** names the findings, files, style, types set otherwise, kept and still to
    review, the places looked at, and the files that can't be previewed (redacted all the same).
- [x] **W16** Per-file progress and the OCR stage; retry a failed file. (P5, P6, P9) Built 2026-11-23:
  - **The OCR stage (P5):** the isolated child says when it reads a page with OCR. The file's stage
    is "Reading image (OCR)" while scanned pages are read, Detecting while their text is detected,
    and Extracting otherwise.
  - **Progress within a file (P6):** extraction reports the page or frame it reads; a large
    streamed text file reports its bytes. The worker saves this at most once a second (migration
    0026). Now Scanning shows "Page 3 of 40" with a bar, and the files table says it too.
  - **Retry (P9):** a failed file of a finished scan has Retry. It scans that file again with the
    scan's settings, and the other files keep their results. A reviewer may retry; it is refused
    while a redaction is queued or running, and recorded on the timeline.
- [x] **W17** Auto-stop a scan paused 7 days, with a notice; in-app notice when a scan ends; PDF
  summary report. (S6, P10, R8) Built 2026-11-23: retention.stop_long_paused in the worker's sweep
  (PII_PAUSE_LIMIT_DAYS, default 7; actor "pause limit" and an auto_stopped event); GET /v1/notices
  (completed, failed, auto_stopped since a time) shown on every page, seen time kept in the browser;
  GET /v1/upload-scans/{id}/report.pdf, written with the standard Helvetica fonts, no new dependency
  (decided by the user 2026-11-23: non-WinAnsi characters print as "?"). Also decided 2026-11-23:
  the owner rule (K18) covers Rescan, Retry and Scan the Other Files too. No migration.

### Phase 2 — ingestion

- [x] **W18** New formats: PPTX, HTML, RTF, XLS, BMP/GIF/WEBP; type read from content. (U2, U3)
  Built 2026-11-23 (extract/formats.py): PowerPoint slides in the deck's order with tables and
  speaker notes (embedded objects listed as not scanned, macros refused); HTML's visible text and
  its alt, title, placeholder and value attributes (UTF-8 or the declared charset); RTF through a
  small parser of groups and control words (code pages, \uN, skipped destinations); XLS through
  xlrd (BSD); BMP, GIF and WEBP through OCR. A file's first bytes must match its extension (PRD
  U3 Built). All scan only: no redaction writer yet.
- [x] **W19** ZIP archives, unpacked in the isolated child with limits; member rows. (U7)
  Built 2026-11-23 (extract/archive.py, migration 0027 scan_files.members): each member read as
  its own type, one document per member, from bytes or the seekable upload (an archive up to
  2 GiB); places by index (zip/<n>/...), names only on the member's row; limits from K4: 5,000
  members, 2 GiB unpacked, 250:1 per member, 2 levels of nesting, encrypted members skipped;
  folder metadata (__MACOSX, .DS_Store) left out with a note. Each member's row: name, type,
  size, scanned, skipped or failed with its reason, findings. Scan only (no redacted archive).
- [x] **W20** Resumable chunked upload; 2 GB / 20 GB where the format streams; file-count limit.
  (U5, U6)
  Built 2026-11-27 (U6 Built; U5 stays Partial: constants, not admin settings). Design: a file over 8 MiB is sent in 8 MiB pieces to an upload opened for it
  (POST .../uploads with its name and size; PATCH .../uploads/{id} with Upload-Offset; GET
  says how far the server got; DELETE cancels). Each 64 KiB block is sealed as it arrives in
  the same streaming AEAD as every object, so no plaintext reaches the disk; a piece cut off
  keeps only its whole sealed blocks and the browser resends from the offset the server
  gives. The last piece finishes the file: read back once for its SHA-256, then added as a
  PUT's file is. An open upload is an upload reservation with the object's key and the masked
  name (migration 0030): it holds its room while it sends (2 minutes, as W7), and can be
  resumed for an hour, rechecking the room. 5,000 files per upload (stored and sending),
  shown in /v1/limits. Smaller files keep the single PUT. 2 GB / 20 GB were already built.

### Phase 3 — new sections

- [x] **W21** Reports page: inventory reports of sources and uploads, downloads. Done 2026-11-21
  (canvas 6NRRUQq91XS6ZETLhCWQZL, 07 Reports and 07b Create a Report): POST/GET /v1/reports and
  /v1/reports/{id}/download (api/reports.py; migration 0020 keeps each report with who made it).
  Four templates: Regulation Summary (one pack), Records of Processing (every upload and source
  with its data types), Redaction Record (one scan, file by file) and Risk by Source (K16). The
  canvas's "Compliance Summary" and "Redaction Certificate" are renamed: the product makes no
  compliance or certification claim, and every report says so. Uploads count items and sources
  values (K15). CSV or one static HTML page (print to PDF; there is no PDF writer); downloads are
  attachments with a sandbox CSP. Masked examples are each type's example shape (K1). Making a
  report is a reviewer's write. Left: scheduled reports (no mail sender for reports) and the
  canvas's Period filter (a report is as of when it is made).
- [x] **W22** Sources list from stored sources and runs; Run Now through a run-request queue.
  Partly done 2026-11-21: the Sources page (canvas 02 Sources) and GET /v1/sources (api/sources.py),
  read-only: each scheduled source with
  its latest run, assets read, open values (K15), risk (K16) and packs; the schedule is read from
  the job the latest run used, timing fields only (store.SCHEDULE_FIELDS: never a path, host or
  secret-file name). Shown as the Scans page's Scheduled Scans card (canvas 03 Scans, which
  also adds the totals, search, pack filter and Pack column to Scans). Left: Run Now (the
  run-request queue) and the canvas's on/off switch (schedules live in job files until W23).
  For folder sources, Run Now and sources kept in the database come with requirements-gap plan
  T59 (2026-11-22): a folder on the scanning machine chosen in the UI, run by the upload worker.
  2026-11-23: Run Now exists for every source saved in the UI (W24: POST
  /v1/saved-sources/{name}/scan, the upload worker runs it); sources in job files still wait for
  W23 (the scheduler's registry), so this stays partly done. Done 2026-11-27 with W23: Scan Now
  for a job file's source (its scheduler runs it) and the on/off switch.
- [x] **W23** Source registry: jobs stored in the database, the scheduler reloads them; file-based
  jobs listed read-only.
  Built 2026-11-27. Scope (user, 2026-11-27): sources saved in the UI are already stored in the database and run
  by the worker when due (T59, W24). What is left: (1) `serve` records its job files' sources
  (migration 0031 `job_sources`: the schedule's timing fields only, store.SCHEDULE_FIELDS, and
  when the scheduler last looked), so Sources lists them read-only, "from a job file", with their
  schedule before any run; (2) Scan Now for them (POST /v1/sources/{name}/scan, admin, as a saved
  source's): the scheduler runs a requested job at its next look (within a minute), with the
  requester as the run's owner; offered only while a scheduler has looked in the last few
  minutes (a job run from cron has none); (3) the canvas's on/off switch for a source saved in
  the UI (PUT /v1/saved-sources/{name}/schedule, admin, recorded as a source event): off, it is
  not run on its schedule, but Scan Now still runs it. A job file's schedule stays the file's.
- [x] **W24** Add Source wizard (K5): credentials key, encrypted credentials, Test Connection, audit,
  allowed folder roots, PostgreSQL-only URLs built server-side, host-key pinning. Security review
  before release.
  Until then (2026-11-21): the Sources page's Add Source drawer offers only the connectors that
  exist (K13: folder or share, PostgreSQL, S3, SFTP, SharePoint Online) and gives each one's job
  file, secrets as file paths the job names, never typed into the page, with the commands to test,
  run and serve it; the templates are valid jobs. The other connectors are named as not available.
  Decided 2026-11-22 (user): build it now, for every connector, in steps.
  - Every connector: folder, PostgreSQL / MySQL / MariaDB, MongoDB, S3, SFTP, SharePoint Online,
    Salesforce, Google Drive, DB2 for i. Job-file sources stay, listed read-only.
  - Databases are entered as separate fields (host, port, database, user, password, TLS); the
    server builds the URL, so no URL option (`sslmode=disable`) or `sqlite:///` path can be
    slipped in.
  - Any host the server can reach, admins only; PII_SOURCE_HOSTS (optional, comma-separated)
    limits the hosts a form may name, as PII_SCAN_ROOTS limits folders. W24c (/cso of W24,
    2026-11-22): its entries are IP ranges (CIDR or an address) or host name patterns. An
    IP literal must be inside a range; a name must match a name pattern, or resolve only to
    addresses inside the ranges; an IP-looking wildcard (10.0.4.*) is refused at start-up,
    because as a name pattern it also matched names such as 10.0.4.x.attacker.example.
    DNS rebinding between the check and the connector's own lookup is not covered.
  - Saved sources are run by the upload worker, uploads first, as folder sources are (T59).
  Rules:
  - Credentials are encrypted (AES-GCM) under their own key, PII_SOURCE_KEY_FILE (never the
    storage, fingerprint, pseudonym or vault key), bound to the source's name and kind.
    Write-only: no route returns them; the browser learns only "set, by whom, when".
  - Decrypted only in memory for a test or a run, handed to the connector as an in-memory
    secret reference (connectors/base.read_secret); never written to disk or logged.
  - Changing where a source connects (host, port, user, endpoint, login URL, tenant, client id)
    needs the credentials entered again, so a stored password is never sent to a new host.
  - SFTP: Test Connection shows the server's host-key fingerprint; it is pinned only when the
    admin confirms it.
  - Test Connection lists the source and reads one item; it returns counts and fixed codes,
    never names, values or the server's own error text.
  - Every create, change, credential set, test, run request and delete is recorded in
    source_events (who, when, kind, outcome code), never a value.
  Steps: W24a backend (key, saved sources of every kind in the folder_sources table, the
  routes, Test Connection, the worker); W24b the panel's forms; W24c the security review
  before release.
  W24b built 2026-11-22 (web/src/pages/SourceForm.tsx): for an admin, Add Source opens the
  connector's form (a folder opens the folder picker), with Test Connection, a trust step for
  an SFTP host key, the schedule and Save; Edit with credentials left blank to keep them;
  sources added but not yet scanned are listed. Other roles get the job file, as before.
  Built 2026-11-22: W24a (#24), W24b (#25) and W24c, the /cso review's fixes (#28: the host
  allowlist above). The panel was then rebuilt as the connector catalog's (W42) and organised
  around how each connector signs in (W43).
- [~] **W25** Findings page: findings across sources and uploads, status, Not Sensitive, allow list by
  fingerprint (K7), export. Partly done 2026-11-21 (canvas 6NRRUQq91XS6ZETLhCWQZL, 04 Findings):
  GET /v1/findings (api/findings.py), /v1/findings/export (CSV, formulas neutralised) and
  /v1/findings/{scope}/{id} (with history). Uploads and connected sources are two scopes, never
  one list or count (K15): upload items are awaiting, not redacted (with the Scan Results reason)
  or redacted (results.outcome_of, shared); source values are open (scans never change a source)
  or marked Not Sensitive (the existing suppression). Shapes only (K1); a source value has no
  stored shape, so its row shows the type's example shape and says so. Filters: category, status,
  pack, upload or source, search. Left: the allow list by fingerprint (K7), the canvas's Owner
  field (no assignment model) and its "In context" text (the detail links to the detection
  viewer, which shows it with the K6 rules).
- [x] **W26** Overview: one aggregate endpoint replacing the mock; active-scan count. (V4)
  Done 2026-11-21 from canvas "AI Data Discovery — Overview, Sources, Findings, Reports"
  (https://claude.ai/artifact/6NRRUQq91XS6ZETLhCWQZL, 01 Overview): GET /v1/overview?weeks=N
  (api/overview.py; store.scheduled_sources). Uploads count items and sources count values, each
  labelled and never summed (K15): "Found in Uploads" with "N values more in sources"; the weekly
  chart, categories and regulation tiles are upload items. Hotspots rank uploads and sources by
  K16 risk, each with its unit. Attention: items awaiting review, sources whose latest run failed,
  failed scans, secrets not redacted. The greeting uses the signed-in name; the period select
  offers 4, 8 or 12 weeks (the canvas's 7 days does not fill a weekly chart); links go only to
  pages that exist (Sources, Findings and Policies come with W22, W25, W27).
- [~] **W27** Policies: saved policies listed, edited and versioned; allow and deny lists (K7);
  per-source policy (after W23). Partly done 2026-11-21 (canvas 6NRRUQq91XS6ZETLhCWQZL, 05
  Policies): the Policies page lists the built packs (K12) and the saved policies, shows what
  each looks for by category, its match level and style (with an example from the style
  samples), and a pack x category table; an admin can duplicate a saved policy (POST
  /v1/policies). Left: editing and versioning, allow and deny lists (K7), a policy per source.
- [x] **W28** Redaction jobs across scans. Done 2026-11-21 (canvas 6NRRUQq91XS6ZETLhCWQZL,
  06 Redaction): GET /v1/redaction (api/redaction_overview.py, from each scan's results): every
  scan's current redaction job with items redacted, copies written and files not redacted with
  their reasons; upload items waiting for approval by category (Review opens Findings filtered);
  the style each category was masked with most. A passed check reads "Every copy checked", never
  "verified clean". Not drawn: the canvas's global masking rules and regulation overrides (styles
  are chosen per job and per type, K22) and the second approver (K14).
- [x] **W29** PCI DSS and GLBA packs (K12, departed from: built as gap T72, candidates without legal review). (C1)
- [x] **W30** Scan again with a different configuration, without uploading again. (C10) Built
  2026-11-23: POST .../rescan takes `config` (a ScanConfig, checked and with custom-type definitions
  copied in as at start; not with `mode` or `only`); the scan's style, style options and per-type
  styles are kept (K19). Configure Detection's ?again=1 mode starts from the scan's settings, has no
  steps, and says "Scan Again"; Scan Results links to it. No migration.

### Phase 4 — detection and redaction apart (K19-K21)

- [x] **W31** PDF form values are scanned: each page's filled-in text and choice fields become a
  segment `pdf/page/N/form` of "Label: value" lines (the labels are context, never findings); check
  boxes and radio buttons hold no text. Pages read with OCR already include the drawn values. The
  redacted PDF already leaves form fields out. Done 2026-11-21: extract/core.py `pdf_form_lines`
  (tooltip name, else the dotted full name), both the whole-file and streaming paths.
- [x] **W32** The scan flow detects only (K19): three steps; Results offers "Start Redaction Job";
  the redaction job page holds the style, preview, approval and run. Done 2026-11-21: Configure starts
  detection; `PUT /v1/upload-scans/{id}/redaction-style` (reviewer, finished scans with files, not
  while a redaction runs) stores the style and options in the scan's configuration, so an approval
  previewed before a change is stale ("config"). `/scans/:id/redaction` is the job's first step (the
  types the scan found, starting from the scan's style); Preview is step 2 and Results' redaction
  section step 3; `/scans/:id/style` redirects there. Design pass: one primary action at each end of
  Results, the detection configuration no longer names a style, steppers size to their steps and
  wrap at 375 px, and no page scrolls sideways on a phone (hidden text in scrollers, the type grid,
  tab rows).
- [x] **W33** Detection viewer (K20): API for a file's text with detections (shapes for viewers, the
  original on request for reviewers, audited); side-by-side page from Results. Done 2026-11-21:
  `GET /v1/upload-scans/{id}/files/{file}/document` (transform/document.py) reads the text again in
  Preview's isolated child (the redaction source maps; a PDF's page text and form fields through the
  scanner's extraction, OCR pages not shown); by default the whole text as its shape
  (`shape_text`, one character for one), `?original=true` for a named reviewer or admin, recorded
  as the scan event `original_viewed` (who and when). Each detection: offsets, type, category,
  detectors, score, validation, resolved decision, needs review; a detection whose place is not
  found is listed, never dropped. `/scans/:id/detections` (DetectionReview.tsx): file tabs, Original
  (hidden until a reviewer asks) next to Detections (labels with confidence), and the table; a
  selection is lit on both sides and in the table. Linked from Results (header, file names).
  Design canvas: https://claude.ai/artifact/9c5vzvQ78TvbzxuRdeiurJ
- [x] **W34** Redaction job viewer (K21): original next to redacted text, built on request from the
  approved decisions, never stored; detection detail per finding. Done 2026-11-21: the document
  endpoint takes the job's `style` and gives each detection its effective style and `after` (the
  same output as Preview's After column, `preview.after_text`, built from the shape), and each
  section its `output`: "text", or for a PDF "boxes" (pages become images, every style a black
  box) and "removed" (form fields are not drawn). Review and Approve gains "Side by Side"
  (RedactionSideBySide.tsx): file tabs, Original | Redacted | Detection detail (category, where,
  found by, confidence, why, style, what the copy writes) with Redact / Keep (reason). The
  original is fetched once per file when a reviewer asks and kept while decisions change, so a
  decision does not record another view.
- [x] **W35** Found testing a filled bank form: the model scored "Debit card" (a product on the
  form) as a card number above its threshold, so it was redacted by default. A model span of an
  entity written with digits (card, bank account, routing number, card security code and expiry,
  phone) that has no digit is now `model_candidate_no_digits_needs_review` (resolve.NO_DIGITS): no
  resolution step settles it (the RESTRICTED policy would have), and it starts as Keep, needs
  review (store: resolve.NEEDS_PERSON). Kept, never dropped. GLiNER2Detector 2.2.0. Done 2026-11-21.
- [x] **W36** Preview reads PDFs (it said "isn't available for this file type" while the side-by-side
  view showed them): its own child path (`kind="pdf"`, preview.pdf_texts; span_values for tokens
  is unchanged), and each row says how the copy writes it (`output`): a PDF page value is a black
  box whatever the style, a form field is left out. Done 2026-11-21.
- [x] **W37** Fixes from the review of PR #9 (2026-11-21):
  - **Form fields:** a /Parent chain that loops fails the file (`pdf_form_invalid`, depth 32) instead of hanging. Only text and choice fields are read, so a signature's binary value is skipped. Values are read on OCR pages too.
  - **Rescans:** `EXTRACTION_VERSION` is in the scheduled-scan hash, so sources rescan.
  - **Viewers:**
    - Preview and the document view keep only text whose segment digest matches the scan; any other is unavailable or unplaced.
    - The document gives each section the writer's merged redactions, and After is full length.
    - The web slices by code point.
    - Hide Original never shows a stale answer, and usePoll keeps only the latest.
    - A link's file id is checked and encoded.
    - Unplaced findings are listed in the job.
  - **Styles:** per-type styles live in the configuration (K22).
  - **Retention:** the sweep's stop interrupts the file (K23), and a second Stop is a no-op.
  - **Queries:** a file's findings come from one joined query.
  - **Timeline:** the style choice and file deletion are recorded, and retention is named as the actor.
  - **Smaller fixes:** queued-rescan elapsed time, category colours and legend, screen-reader text, the PDF box drawn solid, long tab names wrap, valid description lists, stop announcements, stale comments, and PRD V1.
  - **After a re-review of the fixes:**
    - The worker stops a scan that expires while it runs, because with one worker the sweep runs only between scans (K23).
    - Byte-string and stream form values are decoded, not dropped.
    - A failed Show Original goes back to the shapes.
    - A repeated system stop or a retried delete records once (files_deleted is recorded when the objects are gone).
    - original_viewed is recorded only when original text was shown.
- [x] **W38** The whole document side by side, line for line (asked 2026-11-22; extends W33 and W34). Each
  section used to be its own box that stopped at 560 px and scrolled alone, and the two sides
  scrolled apart. Now:
  - **One grid for both screens** (components/SideBySide.tsx, used by Detection Review and the redaction job's
    side by side). The whole text is in one scroll, and each line sits in a row with the same line of
    the other side, so the taller of the two sets its height.
  - **Detections over a line break** (detections.lines) are drawn on every line they cover. Their label, or
    what the copy writes, appears once, where they start.
  - **Removed form fields:** in a PDF copy, the "left out" note spans all of the section's lines.
  - **Picking from the table** brings the detection into view.
  - **On a phone**, the two sides stack, each one whole.
  - **No change to what is shown:** shapes stay shapes until a reviewer asks for the original. The text
    view still can't show scanned pages, and images aren't shown either.
- [x] **W39** Scorecard layout for Overview, Scans and Findings (asked 2026-11-22: "improve the
  entire design"; direction B "Scorecard" chosen from three mockups, then carried to Scans and
  Findings and approved; mockups in the gstack design folder, overview-dashboard-20261122 and
  scans-findings-scorecard-20261122). The design system stays (rail, colours, Inter, cards).
  - **Number tiles** (components/ScoreTile.tsx): label, a large number, its note, and a weekly trend
    line only where a weekly series exists (Overview found and redacted, over the chosen period;
    Scans finished, over 8 weeks); a tile
    never draws a trend it has no data for. A visible caption says what the line plots and over
    which weeks (it can differ from the number: Redacted is a share, its line is items); line
    colours match the weekly chart. Redaction's totals use the same tiles, with no trend.
  - **Overview:** the period as a 4 / 8 / 12 weeks switch; Needs Your Attention kept (a built
    feature the mockup left out) as a compact list under the tiles; the weekly chart across the
    full width (12 weeks need it), categories beside risk hotspots, then active scans;
    regulation packs as rows of bars.
  - **Scans:** tiles, the list panel, then scans finished by week beside Scheduled Scans.
    Replaced by W41: the Scans page follows mockup 05, with no tiles or chart.
  - **Findings:** tiles; needs action by category beside the top data types (a new `type_counts`
    from /v1/findings: per data type, how many need action, under the page's filters); the table
    and the finding detail as before.
  - Nothing else changes: the same data, the same counts kept apart (K15), finished stays grey (K10).
- [x] **W40** Images and PDFs shown as their pages (asked 2026-11-22 with mockup 07 Redaction Preview;
  extends W33, W34 and W38). A reviewer chooses Show the Page; each page is one request.
  - **Before** (Detection Review and the redaction job's side by side) is the page as the file has it.
    Every detected value is painted out on the server, so its pixels never reach the browser. The
    browser draws the value's shape and type, and the model's score, over the spot.
  - **After** (redaction job only) is the page as the copy will hold it, drawn as the writers draw it:
    - a black box over each redacted value, whatever the style (PRD X9; decided 2026-11-22: show the
      boxes the writer makes, not the mockup's labels);
    - on a PDF page read as text, its pictures left out;
    - a kept value painted out and marked "Left as is".
  - **Placed, never searched for** (transform/pages.py):
    - The page is read again as the scan read it: Tesseract for images and OCR pages, PDFium for
      text pages.
    - Its text must match the scan's keyed digest.
    - Detections are placed with the writers' own code (redact_image.placements,
      redact_pdf._native_rects).
    - A page that reads differently is not shown (source_map_mismatch). A PDF's form values are not
      on the page; they are listed as not shown.
  - **The page is the original (K6):** it shows everything the scan didn't flag. So it is:
    - for a named reviewer or admin only;
    - built in the isolated child, never stored;
    - served as a JPEG in the JSON answer (`no-store`) and shown from a blob: URL (CSP `img-src 'self'
      blob:`);
    - recorded as `original_viewed` (who and when, never the page) each time a page is shown.
    - Viewers keep the text view with shapes.
  - **As in the mockup:** each side has a file bar (kind, name, page n of N, how the text was read,
    the view, the zoom); the page sits on a dark stage as a sheet; the type tag and the model's score
    sit inside each box. Both sides zoom (100-300%) and scroll together, so a letter or A4 page is
    readable.
  - Text formats keep the line-by-line view. Tesseract is needed to place findings on pictures
    (PaddleOCR gives no word boxes).
- [x] **W41** The Scans page as mockup 05 Running Scans (asked 2026-11-22). Decided 2026-11-22:
  - **Scope:** source runs (folder sources and scheduled jobs) are listed with the upload scans and
    have their own Pause / Resume / Stop.
  - **Layout:** the page is the list only. Title "Running Scans"; no number tiles, weekly chart or
    Scheduled Scans list. Scheduled sources stay on Sources; the W39 tiles stay on Overview and
    Findings.
  - [x] **Backend** (migration 0025):
    - A run records as it goes the files it listed, how many it has read, the findings those held,
      and who asked for it.
    - `GET /v1/source-runs` lists the runs: source names and counts only, never a file's name.
    - `POST /v1/source-runs/{id}/control` takes Pause, Resume or Stop from a named reviewer, who is
      recorded on the run.
    - The runner reads a Pause or Stop between files (jobs.run_job). The run ends paused or
      stopped, the files it read keep their results, and those not reached keep their earlier
      state, as after a failed run, so nothing is taken to be gone.
    - Resume asks for a folder source again (Run Now). The new run skips the files already read and
      unchanged, and the paused run gives it its place. A job run from the CLI can be paused or
      stopped but not resumed here: its next scheduled run goes on.
    - Uploads first, between files (gap T59): a folder run gives way to a queued upload scan or
      redaction. It ends paused and is asked for again.
  - [x] **Web:** the list as the mockup:
    - columns Scan (source and files), State (Running with its icon), Progress with %, Findings So
      Far, Time (left and elapsed), Started By (initials and name), and the controls;
    - filters: search, state, source, person, period, and Clear Filters;
    - the Active tab's empty state.
- [x] **W42** Sources as a connector catalog (asked 2026-11-22 with a screenshot of a catalog and a
  configuration panel; web only, extends W22 and W24).
  - **Two tabs:** Connector Catalog and My Connections (N, the sources connected or added).
  - **The catalog's cards** (slim, four to a row on a wide screen, asked 2026-11-23): an icon tile, a
    category (Files, Database, Storage, Content, CRM), the
    name, what it reads, and a footer with the connector's state and one action:
    - Available, with Set Up;
    - one connection's name and state, with Configure;
    - for anyone not an administrator, View Job File.
    Only connectors this release has (K13); the rest are named as not available.
  - **What is connected** (asked 2026-11-23):
    - a connector with connections is marked Connected (with the count), listed first, and its
      connections are named with their state;
    - its card leads to My Connections narrowed to that connector, with Show All to widen it again.
  - **The configuration panel** (SourceForm.tsx, from the right):
    - header: the connector's icon, "<Category> connector" and "<Name> configuration";
    - Connection Details: the connection name;
    - the access the connector needs, with its Setup Requirements (from the runbooks) behind a
      disclosure;
    - the server's fields, then the credentials;
    - footer: Cancel, Test Connection and Save Configuration, with the job file one click away.
  - **Not as the screenshot,** to keep W24's rules:
    - credentials are typed, kept encrypted and never shown again, not a secret's name;
    - Salesforce uses the client credentials flow, so it has no callback URL or scopes;
    - HubSpot isn't a connector this release has.
    The first two are overridden by W43 (2026-11-23).
- [x] **W43** The configuration panel organised around how each connector signs in (asked 2026-11-23
  with the same screenshot: "the connector parameter should follow oauth, key etc like the
  screenshot ... it should be easier for the user to config"; /product-discovery). Decided
  2026-11-23: add interactive sign-in alongside app credentials; secrets pasted or referenced,
  chosen per connection; this before gap T62-T64, which are then built into the new panel.
  - Today (audit of /v1/source-forms, 2026-11-23): a connector's identity fields (tenant ID, client
    ID, consumer key, user) sit at the top while its secret sits in a separate Credentials block
    after Include, Exclude and sampling; a connector with two ways in (SFTP password or key, S3 key
    or the server's role, Google Drive shared folder or delegation) shows both at once with no
    choice; options are raw values (postgresql, verify/require/off, sampled/full/metadata_only,
    mongodb+srv).
  - **W43a, auth first** (web and the form schema; no new way to sign in; built 2026-11-23,
    jobs/saved.py METHODS and SourceForm.tsx; Salesforce's login URL sits under its method, as the
    screenshot's org login URL does, and its secret is the consumer secret):
    - each connector names its sign-in methods; the panel shows a chooser when there is more than
      one, the method's box ("OAuth 2.0 · client credentials", "Access key", "SSH key", "Password",
      "Service account key", "The server's own role") with its setup requirements, and that
      method's fields, secrets included, directly under it;
    - then where to connect (host, site, bucket...), then What to Scan (schemas, objects,
      include, exclude, what to read, rows to sample) closed by default;
    - options in words (PostgreSQL; Verify the certificate; Some rows), the values unchanged;
    - the chosen method is kept with the source (settings `auth_method`); its credentials are
      checked against it; a source saved before W43 gets the method its credentials imply.
  - **W43b, secret references** (built 2026-11-23: saved.check_refs/resolve_refs, settings
    PII_SECRET_REF_PREFIX and PII_SECRET_REF_DIR, the panel's "A secret on the server"; a
    reference is kept in the settings as `secret_refs`, `env:NAME` or `file:NAME`; a file must be
    directly in the folder once links are followed, at most 64 KiB):** each secret is pasted (encrypted under PII_SOURCE_KEY_FILE, as
    W24) or "a secret on the server": an environment variable or a file the worker reads when it
    runs the source, never stored or shown. Off unless the server names what may be referenced
    (a variable prefix, a folder), because the value goes to the host the admin names: without the
    limit an admin could send the server's own keys there. A reference outside it is refused.
  - **W43c, interactive sign-in** (Salesforce built 2026-11-23: jobs/oauth.py, the /oauth/callback
    page, routes /v1/oauth/sign-ins; the provider returns to the app's page, not /api, because the
    proxy guard refuses cross-site requests; Microsoft for SharePoint Online and OneDrive built
    2026-11-23, delegated Graph scopes, the user from Graph's /me; Google for Google Drive built
    2026-11-23, an OAuth web client instead of a service account, access_type=offline and consent;
    rotated refresh tokens are kept, W43d) (authorization code with PKCE, confidential client): for
    Salesforce, SharePoint Online and OneDrive (Microsoft) and Google Drive, the method "Sign in
    with ...": the admin gives the app's client ID and secret (pasted or referenced), sees the
    callback URL to register and the scopes asked for (least: Salesforce `api refresh_token`,
    Microsoft delegated `Files.Read.All Sites.Read.All offline_access`, Google `drive.readonly`),
    and signs in in the browser. The server checks the state (random, single use, bound to the
    session, ten minutes), exchanges the code, keeps the refresh token encrypted as the source's
    credential, and shows who signed in. Scans then read as that person and fail with
    `*_auth_failed` when the token is revoked or expires; the panel offers Sign In Again. The code
    and tokens are never logged or returned.
  - Order: W43a, W43b, W43c (one PR each; W43c one provider at a time, Salesforce first).
  - **W43d, rotated refresh tokens kept** (asked 2026-11-23, the follow-up of W43c; built 2026-11-23):
    Microsoft hands out a new refresh token with each access token, Salesforce does when its
    refresh token rotation is on (and then revokes the old one), Google rarely. A connector
    that gets one writes it back to its in-memory secret (connectors/base.replace_secret; a
    mounted secret file is never rewritten); when the run or Test Connection ends, the saved
    source's credentials are sealed again with it (store.replace_saved_credentials), only if
    they are still the ones the run started with, so an admin's newer sign-in is never
    overwritten. A Test Connection with a new, unsaved sign-in gives it back to that sign-in, so
    the save stores the live token. Recorded as `credentials_rotated`.
- [x] **W44** The two connectors W43 left behind (asked 2026-11-24, "why it's still showing the old
  connector, OAuth is missing"; built 2026-11-24):
  - **Folder or file share** opened gap T59's own "Scan a Folder on This Server" dialog, not the
    configuration panel. It now opens the panel like every connector (Connection Details, Sign In:
    the scanner's own account · read access, the folder, What to Scan, Scan again, Test
    Connection, Save Configuration, the job file one click away), with the folder picker as its
    Folder field (web/src/pages/FolderPicker.tsx); the connection's name follows the folder until
    it is typed, and a new folder is scanned once unless a schedule is chosen, as before (decided
    by the user 2026-11-24). It saves through /v1/saved-sources (kind fs; the folder is checked
    against PII_SCAN_ROOTS on test, save and every run, as before). Folder sources made with the
    old dialog keep working and scanning; /v1/folder-sources stays for them.
  - **Microsoft 365 Mail** had app registration (client credentials) only. It now also has
    "OAuth 2.0 · sign in with Microsoft (delegated)", as SharePoint Online and OneDrive do: scopes
    offline_access User.Read Mail.Read Mail.Read.Shared, so it reads the signed-in person's own
    mailbox and the shared mailboxes they may open, of those listed (decided by the user
    2026-11-24); a listed mailbox they may not open fails with m365mail_access_denied (one that
    does not exist, m365mail_mailbox_missing). App registration stays the way to scan many
    mailboxes.
  - SQL, MongoDB, SFTP, S3 and SharePoint Server have no OAuth: they sign in with a database user,
    a key or NTLM, which the panel's Sign In section says.
- [x] **W45** A PDF's or image's original is its page (asked 2026-11-26 with a screenshot: "the pdf
  is not viewing like PDF viewer"). Decided by the user 2026-11-26: in the detection view (W33)
  and the redaction job's side by side (W34), a reviewer's Show Original on a PDF or image opens
  the page view (W40), the page as it looks with what was found marked, not the text the scan
  read. Still K6: reviewers and admins only, on request, recorded through the page route; viewers
  keep the shapes; Show as Text goes back to the text as shapes. Other files keep the original
  text. Built 2026-11-26 (DetectionReview.tsx, RedactionSideBySide.tsx); no API change.
- [x] **W46** View Results for a source's run on the Scans page (asked 2026-11-26 with a screenshot:
  "when scan complete it should show the result tab here for salesforce"). A finished source
  run (completed, partial, stopped or failed) gets View Results, and its name links, to the
  Findings page narrowed to that source (/findings?scope=sources&source=<id>; /v1/source-runs
  gives `source_id`), as an upload's row goes to its results. A source's findings are its
  current ones across runs (jobs/diff.py), not one run's. Built 2026-11-26.
- [x] **W47** The MongoDB connection choice names its scheme (asked 2026-11-26: an Atlas cluster
  name tried under "A host and port" gave "MongoDB didn't answer", since an SRV name has no
  address of its own). The choices are now "Host and port (mongodb://)" and "Atlas cluster or
  SRV name (mongodb+srv://)"; Host says what an Atlas name looks like, Port and Replica set say
  mongodb+srv:// needs neither. The mongodb+srv:// connection itself was already built (gap
  T56). Built 2026-11-26.
- [x] **W48** A queued source scan is shown, with what it waits for (asked 2026-11-26: "i have a
  mongodb connection but i dont have option to scan mongodb"; its Scan Now was greyed out
  because its scan was queued behind a long Google Drive run, and nothing said so). The worker
  scans one saved source at a time. /v1/source-runs also gives `queued`: saved sources asked to
  scan and not started (names, kinds, who asked and when; not one already listed as a paused
  run). The Scans page lists them under Active as Queued, "Waits for <source> to finish" (the
  one running) or "Starts when the worker is free"; on Sources, "Scan queued" says the same.
  Built 2026-11-26.
- [x] **W49** MongoDB, Google Drive, Salesforce, Amazon S3 and Microsoft 365 Mail (the Outlook
  logo) show their own logos on the connector cards and in the set-up panel (asked 2026-11-26,
  with the images). The logos are files of the
  built UI (web/src/assets/connectors/), shown on a plain tile with alt="" since the name is
  beside them; the build keeps every image a file, never a data: URL, because the production
  CSP allows images only from 'self' and blob:. The other connectors keep their icons.
  Built 2026-11-26.
- [x] **W50** A saved policy and a custom data type are edited in place (asked 2026-11-27, from
  TODOS.md: "editing a saved policy or a custom data type in place (delete and add again)").
  On Configure Detection, a policy's pencil replaces what it holds with the current choices
  and may rename it (PUT /v1/policies/{id}, checked as a new policy is; the name stays unique);
  a custom type's pencil edits its pattern, label, check and description (PUT
  /v1/custom-types/{id}, named key, the expressions must compile). A custom type's name and
  entity stay: scans, policies and decisions know it by them. Scans that already started keep
  what they copied; the next scan uses the edit. Both record who changed them last and when
  (migration 0029: updated_by, updated_ms). Admin only, as saving is. Built 2026-11-27.
- [x] **W51** A pattern is tried on sample text before it is saved (asked 2026-11-27, from
  TODOS.md). The add and edit dialogs have "Try it": POST /v1/custom-types/try runs the scan's
  own detector (label, check and time limit) on up to 5,000 characters the person typed and
  answers with positions only (at most 100, Python character offsets), never a value; the
  page marks them in its own copy of the text, split by code point. Nothing is stored or
  logged; a pattern too slow on the sample is refused (custom_type_pattern_too_slow), as a
  scan would fail the file. Named key, admin only. Built 2026-11-27.

### Phase 5 — the UI redesign (docs/plans/2026-11-27-ui-redesign-plan.md, CEO and eng reviewed)

The look is C "Control Room", chosen at the P0 look gate (2026-11-28; docs/designs/ui-redesign-p0/).
Restyle only: the flow, routes and steps stay (redesign R4). Detection and redaction stay apart (K19).

- [x] **W52** Foundation (P1): app tokens for light and dark in web/src/styles/tokens.css, mapped
  onto the design system's own CSS variables so its reused parts follow; every hard-coded color
  in app.css moved to tokens; JetBrains Mono for shapes; a theme switch (light, dark, system)
  setting the design system's `data-theme` attribute, kept in localStorage as a convenience;
  a new Sidebar and TopBar replacing the Rail. Tests: AA contrast for every text pair in both
  themes; every mapped design-system variable still exists in the vendored bundle; no raw color
  in app.css; the switch survives a storage that throws.
  Built 2026-11-28: tokens.css holds every raw color (C's values; buttons keep #2563eb in dark, as
  white on #3b82f6 fails AA, and links get their own lighter token); app.css's ~97 raw colors moved
  to tokens; the DS's `--radius` is 4 px; JetBrains Mono through @fontsource; the two DS parts that
  fix their own colors and are used here (Checkbox, info Badge) re-pointed at tokens; Sidebar
  (nav "Main", shared shell/sections.ts list) and TopBar (section, theme switch, Sign Out, phone
  menu) replace the Rail, retired with its test. Differences from the redesign plan, order only:
  the PageHeader, Section and EmptyState primitives come with their first use in W53, and the
  Lookup entry joins the sidebar with its screen (W56). Pages keep their layouts until W53-W59.
- [x] **W53** Most-seen screens (P2), with Advanced folding (redesign R3) and Configure starting
  with every built-in data type (R5). Built 2026-11-28: Configure's main path is the summary row
  ("Every built-in data type", count, confidence, Save as Policy) and saved policies; the packs
  (with the notice that a pack does not establish a regulation applies), the 79 switches, custom
  types and confidence are under Advanced, open when the scan starts off the default (a pack, a
  changed selection, Strict, Scan Again from a pack); the start sends pack EVERYTHING. PageHeader
  (crumbs, title, badge, one line of facts, actions; no explanatory sentence) on Overview, Scans,
  Upload, Configure, Scan in Progress and Scan Results; panels are bordered surfaces, not shadowed
  cards; Overview's weekly trend and redaction-by-pack panel under More. The Section and
  EmptyState primitives were not needed (panels come from CSS; Overview has no separate empty
  screen to redraw).
- [x] **W54** Detection and redaction screens (P3) and the document viewer (E1). Built 2026-11-28:
  components/DocumentViewer.tsx replaces SideBySide and PageView (DocumentViewer: one or two
  columns, line for line, with the position strip; DocumentPages: the page view). Detection Review
  is one column (eng D3): the text as shapes, each detection its shape with a category underline,
  the strip at the right edge marking where they are, j and k stepping in order (not while typing,
  not over a dialog), and an inspector (data type, where, found by, why, score "uncalibrated",
  status); no detections says so without calling the file safe. Show Original stays a button
  (never a key) and recorded; an image's or PDF's pages appear only after it. PageHeader on the
  screen. The redaction side-by-side keeps two columns (e2e 9 unchanged).
- [x] **W55** Verification receipt per redacted copy (E2), with migration 0032. Built 2026-11-28:
  counts frozen when the copy is written (redaction_files.counts), the verification's versions on
  the run (redaction_runs.versions); GET .../redactions/files/{file}/receipt and receipt.pdf
  (reviewers, receipt_viewed recorded, ?run_id=, kept after Delete Scan Files Now as "File N");
  `privacy-scan migrate --to REV --yes` rolls the schema back. Scan Results offers a Receipt per
  finished file to reviewers: the statement, approval, versions, counts written or approved,
  leftovers, and JSON (the answer already fetched) and PDF downloads; never a value.
- [x] **W56** Person lookup screen over /v1/lookup (E3; sources only, R6). Built 2026-11-28: /lookup,
  admins only (the sidebar's Lookup entry, the palette and "g l" for admins only). A data type from
  the catalog and the value, sent in the request body only and cleared after every outcome
  (matches, none, an error), autocomplete off, never in the address or storage, never shown back;
  "Uploads are not searched"; matches found now (current, not a false positive) counted first, the
  others listed with their status; no match says it is not absence; sources awaiting a rescan
  named; 422 unknown_data_type, 503 hmac_key_unavailable and 403 named_actor_required explained;
  past lookups (who, data type, matches) below. 2026-11-28 (TODOS.md, R6 follow-up): upload scans
  still holding their files are searched too and listed apart ("In Upload Scans", each file linked
  to its review); the "Uploads are not searched" line became what it searches.
- [x] **W57** Command palette and shortcuts, navigation only (E4; its own PR, P1b). Built
  2026-11-28: Cmd/Ctrl K or the top bar's Search opens "Go to" (the accessible dialog: focus in,
  Tab trapped, Escape closes, focus returns); pages from the sidebar's own list, scans
  (/v1/upload-scans, newest 200, says so when cut) and sources (to their findings), loaded on
  open, filtered by name; arrows and Enter; pages still listed when a list fails, with a note.
  "g" then o/s/c/f/p/x/r jumps to a section, "?" lists the shortcuts; both ignored while typing
  in a field or composing, and the palette does not open over another dialog.
- [x] **W58** Dark theme (E5), delivered with W52's tokens (2026-11-28).
- [x] **W59** Section screens (P4). Built 2026-11-28: PageHeader (title, one line of facts,
  actions; no explanatory sentence) on Sources, Findings, Policies, Reports and the OAuth callback;
  the Redacted Log stays a tab of Scan Results and the sign-in form keeps its card, both in the new
  tokens. e2e flow 10 visits Lookup too; flow 10b checks the lookup keeps no value.

### Phase 6 — the Data Inventory (docs/designs/data-inventory.md; office hours, eng, design and eng re-review)

The DPO's live replacement for the inventory spreadsheet (memo docs/memos/data-inventory-dpo.md;
demo test by 2026-12-13). Decisions are cited by the design doc's IDs: eng D9-D44, design DD3-DD22.

- [x] **W60** One spreadsheet guard and one data-type name for every export (D16, D17, D25, D28):
  a public guard (prefixes = + - @ tab CR) used by the job report, the Reports page, the Redacted
  Log and Findings exports, CSV with a leading ', XLSX with every cell typed text; one public
  type_name in policy/catalog.py replacing the copies in api/findings.py and api/reports.py. The
  Findings export gains the tab and CR prefixes; every other column, order and value unchanged.
  Built 2026-11-29: transform/spreadsheet.py csv_cell (the four exports' copies removed) and
  policy/catalog.py type_name; XLSX text cells come with the first XLSX export (W62).
- [x] **W61** An owner per scheduled source (D14, D19, D29), migration 0033 with a downgrade: keyed
  by source name so it can be set before the first run, admin only, audited (who, when), at most
  200 characters, refused for the shared key and unknown names.
  Built 2026-11-29: table source_owners, Store.set_source_owner (an owner_set source event per
  change) and source_owners(); PUT /v1/sources/{name}/owner (admin, named key; 422 owner_invalid,
  404 source_not_found, upload sources included).
- [x] **W62** The inventory server, api/inventory.py and its routes (D12-D44): systems with their
  objects (latest listing only; mail rolled up per mailbox), object type and shape derived on the
  server, groups, the data-type filter (any of), counting and risk from the findings still
  standing, "Column names only" and "Sampled" states, the two per-source caches, and the CSV and
  XLSX export with its About sheet.
  Built 2026-11-29: api/inventory.py (systems, objects, derivation table, mailbox roll-up and
  admin labels, the any-of filter, groups, Standing: risk, Needs action and types), store reads
  (inventory_finding_counts with COMPLETE_COVERAGES, shared with jobs/diff; inventory_coverage,
  inventory_assets, inventory_name_candidates, latest_finished_runs, deleted_sources),
  api/inventory_export.py (CSV per level with "#" caveats, XLSX Systems/Objects/About with text
  cells), GET /v1/inventory, /v1/inventory/sources/{name} and /v1/inventory/export.
- [x] **W63** The Inventory section (DD3-DD21): /inventory and /inventory/sources/<name>, the
  three counts, filters and groups in the URL, the states, the inline owner edit for admins,
  narrow-screen layouts, keyboard and screen-reader behaviour, Inventory second in the sidebar.
  Built 2026-11-29: pages/Inventory.tsx, pages/InventorySystem.tsx and pages/inventoryParts.tsx
  (query in the address, chips +N, risk and coverage cells, inline owner edit, export menu);
  TIER and INVENTORY in status/badges.tsx; the chosen data types carry into a system's link;
  e2e flow 11 scans a folder in place, opens its system, goes Back and exports.

## Phase 7: the design system, two dashboards and persona homes (2026-11-29)

Look: DESIGN.md. Plan and eng review: docs/plans/2026-11-29-design-system-build-plan.md (D1-D10
and the outside-voice fixes). Persona homes reverse Data Inventory eng D9 at the user's request.

- [x] **W64** Restyle to DESIGN.md, no behaviour change: tokens (risk, done, uncharted, coverage
  ink, dark tints), Archivo and Atkinson Hyperlegible Next for Inter and Source Sans 3, a
  CoverageTexture (CSS gradients, always labelled), container-query breakpoints (the 800 px
  Inventory Owner column), the sidebar grouped (Detection, Redaction) with only existing pages.
  Built 2026-11-29: tokens.css (risk, done, coverage, verified, dark tints; --font-sans and
  --font-heading over the vendored Inter), badge overrides in app.css (risk on tint, completed and
  success grey, .badge-verified the one blue badge), Archivo on headings and figures with tabular
  digits, status/CoverageTexture.tsx (in the Inventory's coverage cells), sections.ts `group` and
  the Sidebar's headings, .inv-table container queries (900/680 px of table; the folded columns
  no longer show twice when stacked). e2e screenshots on main and on the branch at 1440, 1024 and
  800 px compared (eng D10): same results (flow 9 fails at 800 px on both: its panes stack under
  900 px by design).
- [x] **W65** The Detection page (/detection): figures, the estate coverage bar, worst-risk
  systems, data types by systems holding them; scheduled sources only (web K15); GET
  /v1/inventory gains `estate` from scanned rows; a scanned source with no listed objects is
  never read as complete.
  Built 2026-11-29: api/inventory.py `_estate` (scanned systems only, coverage summed from each
  system's counts, types by systems holding them and apart by column names) and NONE_LISTED
  ("Nothing listed" in the list, system page and export); pages/Detection.tsx (figures, coverage
  bar with textures and words, worst-risk systems with a link to every one, data types linking to
  the Inventory's filter, Scans for uploads); first in the Detection group; palette jump `g d`.
- [x] **W66** The Redaction page rebuilt as the redaction dashboard: Awaiting approval (items),
  Verified copies (files, the accent), Not redacted (files, with reasons); a steps strip for one
  scan chosen by a fixed rule; the jobs list below; receipts linked per file.
  Built 2026-11-29: pages/Redaction.tsx: three figures with units (Verified Copies the one blue
  figure), `attention` (waiting longest, else the newest job writing, else the newest finished)
  and the five-step strip with aria-current; styles, waiting and jobs as before. No server change.
- [x] **W67** Persona homes: "Viewing as" (privacy officer, security, legal, analyst) kept per
  browser; "/" opens the persona's home, or the Overview (now /overview) with none. A persona
  sets the home page only: no filter, section or permission changes.
  Built 2026-11-29: shell/persona.ts (four personas, localStorage with try/catch, a shared store),
  shell/PersonaHome.tsx ("/" replaced by the home, or /overview), shell/PersonaSwitch.tsx in the
  top bar and, on a phone, the sidebar's drawer; ROUTES.overview and the palette's `g o` moved
  to /overview; e2e flow 12 chooses Security and Legal, reloads, and checks Lookup stays.

## Phase 8: the Original Design canvas, five personas (2026-11-29)

Look: DESIGN.md, rewritten to the AI Data Discovery canvas's Original Design page (the Data
Safeguard design system as drawn), except connectors. From its Sentinel Revamp page: the five
personas, their flows and the section names. Only real data: a canvas card that needs data the
app does not keep is left out. Supersedes W64's look (Archivo, Atkinson, Control Room density)
and W67's four personas.

- [x] **W68** The look back to the canvas: the design system's tokens (hex, AA; primary #086DE8
  and two dark shades off by AA), Inter self-hosted, 14 px body, cards (20.8 px corners, shadow
  and hairline ring), the page header and steps as cards, 44 px controls, the design system's
  navy rail (icon over name, ID-PRIVACY®, "AI Data Discovery"), the top bar as a card.
  Built 2026-11-29: tokens.css, app.css (base, shell, page header, cards), shell/Sidebar.tsx (the
  design system's Sidebar, routed clicks, a drawer below 768 px), shell/TopBar.tsx (UserPill);
  Archivo, Atkinson and JetBrains Mono removed.
- [x] **W69** Five personas (CPO / CISO, DPO / Privacy Analyst, Data Steward, Data / Platform
  Engineer, Compliance Auditor): the rail's order with the home first and marked, "/" opens the
  home, one top-bar action (hidden on its own page). Nothing hidden, nothing granted. A stored
  persona from W67 reads as none.
  Built 2026-11-29: shell/persona.ts (PERSONAS: order, action, flow), sections.ts `sectionsFor`
  takes an order; the W64 group headings removed.
- [x] **W70** The canvas's section names: Data Catalog, Findings & Review, Discovery Scans,
  Protection Studio, Audit & Compliance; page titles and breadcrumbs follow. Sources keeps its
  name and page.
- [x] **W71** "Your flow": the persona's steps above every page, the current one marked, earlier
  ones ticked, the next one a click away; "Not part of your flow" off it. A step on one scan's
  page links only when the address names a scan.
  Built 2026-11-29: shell/FlowStepper.tsx (`stepIndex`), in AppShell.
- [x] **W72** Each canvas screen matched with real data: Overview (stat cards with icons, Needs
  Your Attention, by category, risk hotspots, active scans, policies in use), Choose Data,
  Configure Detection, Redaction Style, Scan in Progress and its states, Running Scans, Scan
  Results and its log, Redaction Preview; cards without data left out and listed.
  Built 2026-11-29, one commit per screen. Reverses web W53 and W54's folds (Configure's and
  Redaction Style's Advanced, Overview's More): the canvas folds nothing. Left out, no data
  yet: a 0-100 risk score, % protected by technique, regions and business domains, owners per
  asset, files scanned this week, source runs in Active Scans, pack regions on the Overview,
  findings per file while it runs, a page or sheet count before a scan, Configure's detection
  preview on one file before the scan (no endpoint), the redacted log's search by file or place,
  a reason per item awaiting review, the "keep the first letter of names" option, and the Broad
  confidence level. A stopped scan's unread files no longer count as scanned (percent, Files
  Done). Every persona and page fits a 390 px phone with no sideways scroll.

## Phase 9: the Sentinel Revamp look, every screen handed off (2026-11-29)

Look: DESIGN.md, rewritten to the canvas's Sentinel Revamp page (the user's choice at handoff:
"Sentinel, its look too"). Connectors stay out (S4 Data Sources, Add Source, Choose Data's source
mode). Only real data; gaps listed. Handoff spec: the Sentinel Handoff artifact. Supersedes
Phase 8's look; keeps its personas, flows, section names and every built feature.

- [x] **W73** The Sentinel shell and tokens: top bar full width and sticky (mark, Search, Viewing
  as, the persona's action, theme, person), the white 232 px sidebar (role label, Home, active
  scan count, New Scan, the masked-evidence footer), 8 px cards with a hairline and soft shadow,
  the page header off its card, category chips with marker shapes, KPI cards without icons, Next
  Best Action on the persona's home from GET /v1/overview's attention list (nothing when none of
  the persona's kinds waits). Built 2026-11-29: styles/tokens.css, app.css, shell/TopBar.tsx,
  Sidebar.tsx, AppShell.tsx, NextBestAction.tsx.
- [x] **W74** Findings & Review as S2: Review Queue, Breakdown (categories, top data types) and
  Redaction Log (GET /v1/redaction jobs) views; Review Next Finding; uploads and sources apart;
  every built filter kept.
- [x] **W75** Overview as S1: High-Risk Systems from the Data Catalog, the redaction style mix,
  the riskiest systems; upload items and source values apart.
- [x] **W76** Data Catalog as S3: the chosen system's detail beside the list (its figures and its
  objects with personal data); filters, export and owners kept.
- [x] **W77** Audit & Compliance as S5: an audit log of reports made and redactions approved,
  newest first. No control matrix or readiness claim without legal review.
- [x] **W78** Scan in Progress as F4: Found So Far, the finished files' counts by category,
  mid-scan (GET /v1/upload-scans/{id}/results, polled when a file finishes).
- [x] **W79** Discovery Scans as F5: number cards (Running, Paused, Queued, Failed in the
  period), each naming its scans; Queued says what it waits for.
- [x] **W80** Upload as F1 Choose What to Scan, with its Summary (source and file count, scope,
  exact size).
  Already matched in Phase 8 and restyled by W73: F2 Configure Detection, F3 Protection Studio
  (Redaction Style), F6 Redaction Preview.
  Left out, no data or against product rules: risk scores and a Critical level; S1's
  per-source by-family bars, domain by region heatmap, environment and region filters, board
  report; S2's false-positive rate, average confidence, escalation, SLA, assign policy, record
  counts and finding numbers; S3's lineage, owners per object (one owner per source), business
  domain, environment, region and record counts; S5's control matrix, evidence packs and
  signing, attestation and readiness; the user's job title (the role in words instead); F1's archive, OCR and "only what changed" switches and time estimate;
  F2's detector switches, confidence slider (Strict / Balanced kept), pre-scan detection preview,
  PCI DSS, GLBA and Custom packs, a "PII" family; F3's technique tabs beyond the real styles
  (suppression, k-anonymity, format-preserving, remove value), scope and write-to choices,
  re-identification risk, utility score, three-person approval and persona acting; F4's rows,
  scan mode, short job id and live findings feed; F5's mode column, schedule times, pause
  reasons. Stopped stays neutral (not the canvas's red); the scan and redaction flows stay apart.

## Phase 10: back to the Original Design, every page as the handoff draws it (2026-11-29)

The user's handoff of the canvas's Original Design page (HANDOFF.md, pasted 2026-11-29): "The
Sentinel revamp is not in scope". The user's choices: the Original Design look, personas out;
the 4-step wizard with Redaction Style before the scan (as the redaction job's starting point;
preview and approval still after results); the backend built for what the canvas needs (gap
T72-T75); Sources, the Add Source drawer and Choose Data's source mode restyled with no change
to connector logic, forms' fields or saved sources. Supersedes Phase 9.

- [x] **W81** The Original Design look back: tokens, the navy rail, the top bar card, cards;
  Next Best Action removed. Phase 9's page additions kept in the Original tokens.
- [x] **W82** Personas out (Viewing as, Your flow, persona homes); "/" opens the Overview; the
  canvas's section names and order: Overview, Sources, Scans, Findings, Policies, Redaction,
  Reports, then Detection, Data Inventory and Lookup.
- [x] **W83** Overview as the canvas draws it: greeting above the title, the date range (7 days,
  30 days, 8 weeks, 90 days), Sources Connected, Files Scanned, Sensitive Items Found, Redacted;
  the awaiting card opens the preview; Risk Hotspots' All Sources; Policies in Use with regions.
  The Sentinel extras (style mix, riskiest systems) removed.
- [x] **W84** Scan in Progress and Running Scans as the canvas draws them: the state lines, the
  stopped header, the time block per state, file kinds, the activity's live row, Configuration
  Used as one line per part with a read-only full view, the row stop dialogs. The Sentinel extras
  (number cards, Found So Far) removed.
- [x] **W85** Scan Results as the canvas draws it: the subtitle and header buttons, the duration
  range, all data types with totals, the verification wording, What Was Redacted with numbered
  pages, reasons with a Review button each, Open Redaction Preview.
- [x] **W86** The 4-step wizard: Choose Data · Configure Detection · Redaction Style · Scan.
  Choose Data's "Where is the data?" cards; Configure's pack and saved-policy dropdowns and
  Continue; Redaction Style before the scan (its choices go into the scan's configuration), with
  Start Scan.
- [x] **W87** Choose Data's source mode: pick a connected source, what it holds (read-only, from
  the Data Inventory), its problem with the fix, and Scan Now (the source's own settings; no
  per-scan scope).
- [x] **W88** Sources as the canvas draws it: the table's columns, row actions, connector groups
  (built connectors only), and the Add Source drawer in two steps (choose a connector, then the
  server's own form, schedule, Test Connection, Save and Scan).
- [x] **W89** Redaction Preview as the canvas draws it: the sample pager, the override note,
  Approve and Run, "Your original files stay untouched."
- [x] **W90** The backend items in the UI: PCI DSS and GLBA packs (gap T72), Broad (gap T73),
  Configure's Detection Preview (gap T74), Keep the first letter of names (gap T75). Built 2026-11-29, with Configure as the canvas: a Regulation pack dropdown, "or", a Saved policy dropdown (the policy list kept for updating and deleting), the saved-policy line, the empty-selection line, the subtitle.
- [x] **W91** The connector catalog on the Sources page again (asked 2026-11-30: "pull all available connector in one
  page rather than in a pannel ... add configuration should show in pannel"): Available Connectors, full width, with its
  search and kinds, below the connected sources (it was cramped in W88's Add Source drawer); Add Source takes you to its
  search; Set Up, Configure and View Job File open in the side panel as before (the server's form, unchanged). The
  kinds-of-connector tiles are gone: the catalog's kinds do their job.
- [x] **W92** Stop, Pause, Start on every row of the Scans page (asked 2026-12-01: "there is no stop pause or start option in this running application, can you add that so that i can stop, pause start/resume"). The controls existed (W11, W41) but hid on the rows that needed them: a run asked to pause or stop, a run whose worker had died (out of memory) and a source waiting in the queue. Now: a run lists `stale` when its lease heartbeat is older than 2 minutes (no worker behind it), says "The worker is not running this scan" and offers only Stop, which ends it at once and frees its lease (a new generation fences out a writer that wakes); Stop turns a pause on its way into a stop; a queued source has Cancel (DELETE /v1/saved-sources/{name}/scan: a reviewer their own request, an admin any); a run that ended has Scan Again for a saved source (an admin's, as Scan Now is). Built 2026-12-01.
- [x] **W93** Scan schedules with a date and time (asked 2026-12-01: "i like to schedule the scan, this feature is not available" and "i should be able to set up the date time, hour, week etc"). A saved source had only "Scan again: every hour / day / week" counted from its last scan, inside its edit form. Now a schedule is a start date and time in the person's time zone, then once or every N hours, days, weeks (on chosen days) or months (jobs/schedule.py; migration 0034 folder_sources.schedule, with when it was saved so a past start does not scan at once); a scan missed while nothing ran happens once, then the schedule goes on. Set in the source form (components/ScheduleEditor.tsx) and from a Schedule button on each saved source's row (PUT /v1/saved-sources/{name}/scan-schedule, an admin's), which shows the schedule in words and the next scan. An older interval keeps working until changed. The Scans page keeps no scheduled list (W84). Nothing is scanned unless the person asks (asked 2026-12-01: "dont run any scan until unless i schedule it"): a new source starts with "Only when asked" and "Scan it once saved" unticked. Built 2026-12-01.
- [x] **W94** The redaction job's side by side reads like the design (asked 2026-12-03 with a screenshot and the canvas's 07 Redaction Preview: "why both side its showing XXX, it should show original vs redaction preview"). Both columns were the whole text as shapes (K1), and a PDF's detections sat far down its page, so the two columns looked the same. Decided by the user 2026-12-03 (both of the options offered): (a) in the text view, a run of lines with nothing found folds into one row ("N lines, nothing found"), keeping two lines beside each detection; a click opens it again (detections.folds); (b) a departure from K21's "on request": a reviewer's PDF or image opens as its page (W40, W45), before and after, recorded through the page route as every page view is; Show as Text goes back to the shapes; viewers never get the page. Text files keep the shapes until Show Original. Detection Review is unchanged. Built 2026-12-03.
- [x] **W95** The page as the file has it, on a click (asked 2026-12-03 after W94: "before view should show the original file render and not XXX with label"). The page view's Before picture had every found value painted out on the server, with its shape and type drawn over it (K1). Decided by the user 2026-12-03, of the options offered (on a click, always, keep masked): a departure from K1, on request only, since CLAUDE.md forbids raw values by default. In the redaction job's page view a reviewer clicks Show Values: the page is fetched again with `values=true` (routes.get_file_page, transform/pages.py), the values left on both pictures (the copy still blacks out what it redacts, and a kept value shows as it will be written); the JSON keeps shapes. Each fetch is recorded as values_viewed (who and when, never the page). Found values are outlined, their label above the box, not drawn over it; Hide Values goes back to the masked page. Not offered to viewers (Detection Review gets it in W96). Built 2026-12-03.
- [x] **W96** Detection Review shows the original beside what was detected (asked 2026-12-03 with the canvas's 02 Configure Detection: "in the detection view also its showing only one view we need to show the orginal vs the detection follow the design"). W54 had made it one column (eng D3), and a page format showed one pane. Decided by the user 2026-12-03 (both detection views; this item is Detection Review, W97 the Configure step's preview): the text view is two columns, line for line, Original File (the text as shapes, or the original after a reviewer's Show Original, recorded as before) beside What We Detect (each detection underlined, the strip, j and k); a reviewer's PDF or image opens as its page (a departure from K20's "on request", as W94 for the redaction job), Original File (each found value's shape in its place) beside What We Detect (each detection boxed with its type and score), DocumentPages `panes="detection"`; Show Values (W95) is offered here too, and leaves the page as the file has it on both panes, recorded as values_viewed; Show as Text goes back. Viewers keep the text as shapes in both columns and never get the page. Built 2026-12-03.
- [x] **W97** The Configure step's Detection Preview (gap T74) shows the original beside what was detected (the same request as W96; the canvas's 02 Configure Detection). It showed one pane, "What we detect", as shapes. Now two panes, Original File beside What We Detect, each with the file bar (kind, name, page N of M, "Original" / "Detection view"). For a PDF or image the preview also returns its first page as a picture (transform/detection_preview._page, through pages.render_page in its own isolated child), every found value painted out on the server, and each candidate's boxes (`rects`): Original File draws each value's shape in its place; What We Detect boxes each candidate by what the current choices do with it (detected: its category's colour and tag; below the level: dashed with its score; type off: dotted, "Off"), worked out live as before. The picture is the original (K6): a named reviewer's only (a shared key gets the candidates and `named_actor_required` for the page), and the view recorded as original_viewed on the draft scan. Show Values (`original=true`, web W95) asks again and shows the page as the file has it on the Original side, recorded as values_viewed; for a text format Show Original adds each section's original text (K20), recorded as original_viewed. Hiding keeps what was fetched, so showing again records nothing new. A page that can't be drawn says why, and the text panes stand. Built 2026-12-03.
- [x] **W98** Fixes from the audit of every canvas screen against the app (2026-12-03). (1) A stopped scan's bytes read left out the files the stop never read (it read "2.8 KB of 2.8 KB" with 4 of 40 files scanned). (2) One percent everywhere: the API's scan list and the Overview's Active Scans carry `percent`, worked out as the scan's page works it out (store.read_percent and ScanProgress.progressPercent, the same rule: bytes, the file in hand as far as it has got, 100 only when every file was read). Running Scans and the Overview showed files finished of all, so one scan read two percents. (3) The Overview names every connector kind as the Sources page does (ten were named; the rest showed their kind id). (4) A draft scan in Running Scans offers Continue Setup (it had no action), and the tabs show no count until the lists have loaded (a "0" read as none). (5) A PDF page's note in the redaction view says the page keeps its own text where it can (gap T71); it still said pages are written as images. Built 2026-12-03.
- [x] **W99** Sources rows as the canvas's 00b draws them (asked 2026-12-03, "fix all gap"). The status says the state in the canvas's words: Scanning now (the source the worker is on), Queued, Sign-in failed (a sign-in the source refused: `*_auth_failed`, an expired or unusable token, credentials missing or wrong), Can't reach (`*_unreachable`, `*_connect_failed`, a timeout), Last run failed (anything else), Not scanned yet, Connected. Each row offers the one action its state needs: View Scan while scanning or queued, Reconnect (the source's configuration, an admin's) for a refused sign-in, Retry after a failure, else Scan Now; Schedule, Configure, View Job File and Findings are under a "⋯" menu (components/ActionMenu: a menu button, arrow keys, Escape back to it). Last Scan says how long ago ("3 days ago", the date and time on hover); Files or Records says its unit (files, tables, objects, collections, messages; items otherwise). Built 2026-12-03.
- [x] **W100** The Overview's Active Scans lists a connected source's scan too, as the canvas's 00a does ("SharePoint · HR site"): a run going on (running, pausing, stopping, paused, or resumed and waiting) and a source asked to scan that hasn't started, each with its connector, its assets listed and the share read (never 100 until the run ends), linking to Running Scans. Uploads are as before (`kind: upload`). Built 2026-12-03.
- [x] **W101** The Redacted Log as the canvas's 06b draws it: "What Was Redacted" with Export at its top; a search by file or location (`?q=`, any case, a file name or a place, `%` and `_` taken as letters; the export too); each data type with its category's dot; Masked Preview (what the copy holds, "was <shape>" under it); the place in words ("Page 4", the locus on hover); the style as a badge; Time; Approved By with initials; numbered pages (1 2 3 4 … N). Never a value, as before. Built 2026-12-03.
- [x] **W102** Redaction Style as the canvas's 03 draws it: Label Options' brackets and case are button groups ([ ] / < > / {{ }}; UPPER CASE / Title Case) and numbering is a switch, "Number each label"; the comparison is "Compare All Styles". Before the scan, the footer's Preview on a Sample Page opens the first uploaded file's first part (the Detection Preview's, gap T74) as shapes beside the same text as the chosen styles would write it: what the level and the data types on would keep, each value's output made from its shape by the code that mirrors the writer (styleSamples). Never a value; nothing is stored; nothing is redacted until a preview is approved after the scan. Built 2026-12-03.
- [x] **W103** Configure's Detection Preview as the canvas's 02 shows it: the first file is previewed when the page opens (the canvas shows a result straight away; it was on request only), and again when another file is picked; a "Part of the file" picker previews another page, sheet or part of the file's first document (`?place=N`, the response lists `places`; one past the end is `place_not_found`); the page zooms (50 to 200%). A PDF's or image's page is still the original painted out and recorded as viewed (K6), now also when the page opens. Built 2026-12-03.
- [x] **W104** The canvas's File Viewer in Detection Review: each detection carries its category's short tag (PI, PFI, PHI...); a long run of lines with nothing found folds into one row until opened (W94's folding; a detection's line never folds, so the strip, j and k reach every one); a row's, a record's or a JSON file's "name: value" lines have the name set apart, and an email's headers are a block of their own (the lines stay the scan's, so offsets are unchanged; a spreadsheet stays one row per record rather than a cell grid); a PDF of more than one page has a page strip, a tile per page with how many detections it holds, which opens that page. Departure (K6): the tiles are not pictures of the pages, since each picture would be the original, fetched and recorded for pages nobody opened. Scores on the text view stay in the inspector and table, labelled uncalibrated. Built 2026-12-03.
- [x] **W105** Add a Source as the canvas's 00c and 00d: Add Source opens a two-step side panel over the page. Step 1, Choose a Connector: every connector under its kind (with what that kind reaches), searchable, chips by kind with counts, each row with what it reads and how it signs in, "N connected" where sources use it, and Connect (an administrator's) or View Job File. Step 2, Connect and Schedule: the connector's own form, unchanged (web W24, W43; the working-connectors guard), titled "Connect X" with the step bar and Back to step 1; for anyone else, or Use a Job File Instead, the job file, also with Back. The catalog stays on the page (W91), and Set Up there opens the form as before, not as step 2. Not built: a detection policy chosen per source (00d), since a source's scans use no saved policy yet; it goes with the connected-source scope. Built 2026-12-03.
- [x] **W106** The smaller differences from the canvas's 01, 02, 04 and 05. Scan in Progress: the files table lists what is being read, then the next file up, then finished files newest first, then the rest of the queue (it listed every finished file before the queue); a stopped scan's summary has its own View Partial Results; Speed says "pausing" while a scan pauses. Choose Data: the canvas's fuller "Where is the data?" wording; each added file has a second line ("1 file", "Archive"; a folder already had "Folder · N files"), and an uploading file its own time left. Configure: Back beside Continue in the header; "Recommended." leads Balanced's hint instead of following its name. Running Scans: no select column when nothing on the tab can be paused or stopped. Kept as they are: a file still being read says "In progress", not "N so far" (a file's findings are written when it finishes); the Custom group keeps its name, since the section below it is Custom Data Types; Scan Results' buttons follow the scan's state. Built 2026-12-03.
- [x] **W107** A finished redaction run says how it ended (found by the person on 2026-12-03: "I don't see the redaction process or complete or able to download"). Scan Results showed "Redacting… N of M" only while a run was queued or running; once it finished with every file failed or not redacted there was no copy, no download and Start Redaction Job again, so the run looked as if it had never happened. Now a finished run has a status line: "Redaction complete: N of M files redacted and checked"; or "Redaction finished: k of M files redacted. j couldn't be:" ("…but no file could be redacted, so there is nothing to download" when none could), each reason with its file count and fix from copy/reasons.ts, and See Each File (the By File tab); a run that failed says it stopped. Display only: why a writer refuses a file is unchanged. Built 2026-12-03.
- [x] **W108** iPhone photos (.heic, .heif) are scanned (found by the person on 2026-12-03: "IMG_1022.heic: This file type can't be scanned ... Can you support this"). User decisions: an optional extra, `heic` (pi-heif, decode only: BSD-3, its wheels bundle libheif and libde265 under LGPL-3; HEVC is patent-pooled, for legal review), not in the default image; scan only, like BMP, GIF and WebP (writing HEIC needs a GPL encoder, so no redacted copy). The file must start as a HEIF does (a box size, "ftyp", a HEIC/HEIF brand: extract/formats.HEIF_BRANDS), else image_signature_mismatch; opened through pi-heif's Pillow plugin and read with OCR as any image (extract/core._heif_opener); without the extra it fails as format_extra_missing, never zero findings, and the Scan Results copy says what to do. Upload lists it as "Image (HEIC)". Built 2026-12-03.
- [x] **W109** Detection Review shows a reviewer the page of an image scanned without a redacted copy (BMP, GIF, WebP; HEIC and HEIF until W110), as it shows PNG, JPEG, TIFF and PDF pages (found by the person on 2026-12-03 on an iPhone photo: "IMG_1022.heic · 0 detections ... This file type can't be shown as text yet"). transform/pages.VIEW_IMAGES: the frame is read as the scan read it (HEIC through the `heic` extra, else format_extra_missing), its text must match the scan's digest, each detection is placed and painted out as on any image; no "after" picture (after_reason format_not_supported) and no redactions listed, as no copy is written (W108 stays scan only). The header gives the file's own detection count while nothing lists them (a viewer's unshown file, a page still loading), never 0. Built 2026-12-03.
- [x] **W110** A HEIC/HEIF photo gets a redacted copy, written as a JPEG (found by the person on 2026-12-04: "Redaction finished, but no file could be redacted ... Redaction for this file type isn't available yet. Convert the file to TXT or CSV"). User decision (2026-12-04): "Write a JPEG copy", replacing W108's scan only for HEIC: writing HEIC needs an HEVC encoder under the GPL, and pi-heif's decoder is all we ship. redact_image.IMAGE_FORMATS holds HEIC/HEIF (read as HEIF), WRITTEN_AS maps them to .jpg: the same black boxes, scan-digest check and read-back check as a JPEG copy; the copy is re-scanned as a JPEG (redaction_service._verify_stored, folder.redact_file) and named for it (copy_name: IMG_1.heic -> IMG_1.jpg in the download, the ZIP and a folder copy); a photo holding more than one image is refused (image_sequence_not_supported), never cut to one. Scans now record a HEIC file's segment digests (BOXED). The format_not_supported advice no longer says "Convert the file to TXT or CSV": an image as PNG or JPEG, a document as DOCX or PDF. Built 2026-12-04.
- [x] **W111** The Overview's estate cards, after the person's dashboard picture (2026-12-04: "I like to catagories the way its showing in the image ... structure, unstructure, semistructure"). Four cards under Needs Your Attention: Data Sources by type (connector kind -> family in api/dashboard.FAMILIES: Relational Databases, File Storage & Content, Enterprise & SaaS Apps, Email & Chat, Non-Relational Stores, Mainframe & Legacy; user decision: only families with a connected source, no 0 for a data lake, warehouse or stream the app cannot connect to), Data Objects by shape (the inventory's objects, a mailbox one, plus the counted upload scans' files, shaped by the inventory's SHAPES), Sensitive Data by Category (an Uploads / Connected Sources tab: items or values, never added, web K15; replaces the uploads-only category card) and Discovery Coverage (objects read in full, sampled, partly read or column names only, not read; sampled never counts as in full; a mailbox counts as its worst-read message). Each ring and gauge has a list beside it with the same numbers. Left out, as DESIGN.md says: the picture's "data elements" count (not recorded). Built 2026-12-04.
- [x] **W112** The person flow (2026-12-04, user decision "Per data subject" for "i like to have person basis flow"): Person Lookup finds one person by up to 10 identifiers at once (POST /v1/lookup/person, audit/person.py; each matched as /v1/lookup matches one: fingerprinted in memory under active and retired keys, never stored, logged or returned; admins with their own sign-in; each identifier recorded as a lookup). The answer is by place (a source's object or an upload's file) with the identifier types found there, its status, and the place's other data types listed apart as the place's, not proven the person's (a table holds many people); held places first; summary of sources, places, upload files and data types; no match is not absence, and what awaits a rescan is named. Three steps on the page (identify, where their data is, act: Review Findings for a source, Review and Redact for an upload's file; a source is never changed by a scan). Identifiers are never joined into a stored profile. The Overview's header has Find a Person for an admin. /v1/lookup stays for one value. Built 2026-12-04.
- [x] **W113** Choose Data for a connected source as the canvas's 01c (2026-12-04, user decisions "Full design, per-scan choices" and "Choose types, keep the rest"): the source list by family (only families in use) with each source's state in words from its last error (Connected, Sign-in expired or failed, Can't reach, No access, Needs attention, Not scanned yet), and beside it what to scan in the picked one: a red banner with Reconnect when it has a problem (choices kept), its objects as a checklist with Select All and Clear (GET /v1/inventory/sources/{name}/objects: masked names, rows for a table read before; a mail source is chosen by mailbox in its settings, more than 1,000 objects are read whole), "Only what changed since the last scan" for file and mail sources, "Include attached files" for Salesforce and Slack; Continue to Configure in the header and footer. Then Configure Detection (a regulation pack, data types switched off by category or one by one; built-in types only) and Scan (what the scan does in words, Start Scan, an admin's); Redaction Style shown as not used for a source scan. The choices go with that one Scan Now (jobs.ScanOptions, folder_sources.request_options, migration 0035) and never change the saved source: objects not chosen are recorded as skipped, keeping their last read's findings, digest and settings (never not listed; a change is read by the next whole scan); a scan for some data types carries the other types' findings forward and records a settings hash that makes the next whole scan read the object again; a full read reads unchanged objects again; the choices survive giving way to uploads and Resume, a due run carries none, and stored choices that no longer read refuse the run (scan_options_invalid). A job file's source is scanned as its file says (Scan Now). Built 2026-12-04.
- [x] **W114** The Data Inventory as the Data Ecosystem design (Figma CDD-CDR Redesign, the Data Ecosystem list and the Data Source page; 2026-12-04, user decisions "Own row, never added" and "Measured columns only"): two tabs, Data Sources and Data Objects, each with its count, a search, and pages with rows per page (10, 25, 50, 100). A source's row: name, family (dashboard.FAMILIES), connector, the shape most of its objects have, objects, findings needing action (linked to Findings), Discovery Coverage (objects read in full or sampled, of all; partly read, column names only and failed reads are not discovered), the sizes its connector recorded (size_bytes; a table's size is never guessed, "N of M sized" when only some had one) and owner; data types, risk, connector, grouping and the High risk / Not fully read toggles sit behind Filters. The Data Objects tab lists every object the scanned sources list now (GET /v1/inventory/objects: masked names, shape, size, records, discovery status; no findings). The uploaded files are one row of their own on top, not counted among the sources and left out of a filtered list, and a page of their own (GET /v1/inventory/uploads, /inventory/uploads): files, size, findings (items, web K15), how many were scanned, each file opening its scan's results. A source's page: back, its shape, Run Discovery (an administrator's, when Scan Now applies: Choose Data, W113), Download Report (the export), four figures (objects, size, findings needing action, discovery coverage), then its objects with size, records (rows_total), discovery status and the source's schedule; a row's menu opens its data types, risk, coverage and last read. Left out until they have a definition and data: total and processed data elements, application, DS-number identifiers and "N/M configured". The design's green "Discovered" is the app's "Scanned" (never success-coloured, ui design 2A). Replaces W76's side panel. Built 2026-12-04.
- [x] **W115** The Data Ecosystem redesign (screens 08, 08b-08g and the 08d elements dialog, 2026-12-04, with UX copy; the user's "Measured columns only" carried over): the page and rail entry are named Data Ecosystem. Data Sources: four figures for the sources shown (data objects, confidential findings, discovery coverage, need attention: a failed read, a failed last run or no owner), rows most confidential findings first, each source's connector, family and shape under its name, its state in a word and why (Needs attention / Partly discovered / Discovered / Not scanned yet / Nothing listed, derived in the browser from coverage, run and owner), Discovery Coverage as a bar, and Run Discovery (an administrator's, when the source can run now) and Open; Discovery, Ownership and All Columns choose the columns (owner and last scan under Ownership); Category and Status filter inline, the rest under More Filters. Data Objects: cards by discovery status that filter (All, Discovered = read in full or sampled, Partly read = partly or column names only, Failed; inventory.STATUSES, GET /v1/inventory/objects?status=), filters by source and object type, each object's findings needing action, and its data types in a dialog: counts per data type (InventoryType.count, standing findings) with its category, unverified types marked, column-name suggestions said apart and never counted, Review in Findings. A source's page: its connector, state and shape beside the name, a facts strip (category, owner, schedule with Set Schedule, last discovery, candidate regulations), figures named for what it holds ("Tables 6"), a lede for its kind, status chips with counts (GET /v1/inventory/sources/{name}?status=), records named for the kind (Rows, Documents, Records, Messages), a file's kind tag (XLS, PDF...), findings needing action with their categories ("PI 41"), and the elements dialog in place of W114's row menu. The design's "In progress" is "Partly read" (the inventory knows how far the latest read got, not whether a job runs now); its "Confidential Elements" are findings; "Discovered" stays neutral (ui design 2A). Left out until they have a definition and data: data elements processed, identified, confirmed and tagged, Tag Confirmed Elements, DS/DO ids, application, department, organization, hosting, residency, "configured" and "not started" counts, job ids, Add Data Object / Add Tables, the Location & Tags columns and the Sample data badge. Built 2026-12-04.
- [x] **W116** The Overview's charts by the data-display rules (2026-12-04, the user's /dashboard-design:chart; also what 08a's charts become): connected sources by type and objects by shape as horizontal bars sorted largest first, not rings of up to seven slices (a ring only suits two to four parts); Discovery Coverage as its figure and one bar split in its four parts, not a gauge; every bar in a card as long as its share of the card's total (the percent beside it), rows on one grid so tracks start and end together; categories sorted largest first; the weekly chart names each week by its first day ("12 Oct", three-letter months) and writes large ticks short and exact (12.5k, 1.25M), its screen-reader label by week; on a narrow card a bar sits under its name, the figures in two columns, and every other week is named. Checked rendered with invented sources, with mocked extremes (seven families, 17.4M objects, 123M values, 13 weeks of millions, parts under 1%), at 1440 px light and dark and at 375 px. Built 2026-12-04.
- [x] **W117** The rest of the 08a dashboard (2026-12-04, the user's yes: leave out what has no data): the line under the title says when the last scan finished (the newest finished upload scan or source read, Overview.last_scan_ms) or that nothing has been scanned; Discovery Coverage is a key number (objects read in full of all listed) in place of Files Scanned, which the category card's note now names; Needs Your Attention in two columns, each action an outline button at the row's end, and a new item for sources with no owner ("no_owner": how many and the first by name; Assign for an administrator, View for others, both to the Data Ecosystem's Ownership columns; the same rule as its Needs attention, web W115); Data Objects grouped by type (the default; dashboard.estate objects.types from the inventory's object types, an upload's file a file) or by shape, with View Data Objects opening that tab; in uploads each category's light bar is found and its solid bar redacted on one scale, the share redacted rounded down (never 100% while one item is left), figures Items Found, Redacted and Awaiting Review; Discovery Coverage links View Scans; the weekly chart sits beside Risk Hotspots and Active Scans beside Policies in Use, each pack a row with its connected sources as a bar, most sources first. Left out, no data behind them: the organization and department filters, the Sample data badge, "elements" figures (scanned, confirmed, tagged), Tag Confirmed, Reconnect as its own action, the on-prem / cloud split of sources, and the by-application charts (Risk Hotspots by application, DPPM by application, its treemap). Built 2026-12-04.
- [x] **W118** Animated charts with the value on hover (2026-12-04, the user's /dashboard-design:chart "make it animated and show the value on hover"): the Overview's and the Data Ecosystem's bars reveal from their start when they first appear (a clip, so no bar is drawn at a wrong length mid-way) and move when their value changes (the category tab, the Data Objects grouping, the period); nothing moves with reduced motion. Every bar row, split part, pack row and coverage bar shows its value and share on hover, the same figures that are written beside it; the weekly chart's weeks, whose values are written nowhere else, are each a focusable image whose label and tooltip carry them (Tab reaches them; the tooltip shows on focus too). Tooltips at a right end open leftwards so none leaves the screen on a phone. Built 2026-12-04.
- [x] **W119** Business context for sources (2026-12-04, the user's choice: add the data the 08 designs need, business context before the review flow): applications as their own list (name, organization, department, owner; store table applications, migration 0036), each source in at most one (store table source_context, keyed by the source's name like source_owners so a saved source can have one before its first run), with its hosting (on-premises, cloud / SaaS, this computer) and data residency (free text, a country or region). Hosting is derived only where it is certain from the connector alone (the SaaS connectors: cloud / SaaS; SharePoint Server: on-premises), marked derived, and an admin's value replaces it; everything else is "Not set", never guessed; no connector reads anything new. API: GET /v1/applications (any role), POST/PUT/DELETE /v1/applications (admin), PUT /v1/sources/{name}/context (admin); each change a source event (applications under kind "application"); the texts are never logged. The Data Ecosystem: an Applications tab (each application's sources, data objects and confidential findings), a source's application, organization, department, hosting and residency in the Ownership and All Columns views, the facts strip and the export, set from the source's page, and filters by application, organization, department and hosting. Deleting an application leaves its sources without one. Built: the Applications tab also counts the sources with no application as a row of their own; an application's figures are its sources' own (uploads are never in one, web K15); the organization and department filters are offered from the applications' values; residency at most 100 characters.
- [x] **W120** The Overview by organization and department, and by application (after W119): 08a's "Show data for" organization and department selects narrow every source figure to the sources of those applications (uploads belong to no application and are left out then, and the page says so); Risk Hotspots by application (an application's sources' values not redacted in place, top category, risk); DPPM, elements found by application: each application's sources' values by category as one stacked bar on a shared scale, an All row, sources with no application as their own row, a table alternative; the treemap left out (a bar compares lengths, a treemap areas). Built: /v1/overview takes organization and department (both must hold) and returns scope and by_application; under a scope the key numbers are the sources' values and the applications, the category card has no Uploads tab and the weekly chart (uploads only) says why it is empty; Risk Hotspots chooses By upload or source / By application; Sensitive Values by Application has Show as Table; an application with no connected source is not a row, one with no values has no risk.
- [x] **W121** The data-element review flow: identified, confirmed, tagged (the user's choices, 2026-12-04: an element is a column or document field path in a structured object, a data type within a file otherwise; confirmed = a check or a reviewer; a tag is the policy file's verdict, computed). For a connected source's data object (uploads keep their own review: Preview): **Element**: the object's standing findings grouped by (structural path, data type); a file's findings have no path, so its elements are its data types. **Detected**: the standing values (the figure the inventory already keeps). **Identified**: the elements. **Confirmed by a check**: an element with at least one standing finding whose validation is evidence as Strict counts it (merge.has_evidence: a checksum, Luhn, a nearby label, a column header), a structural format check that passed (validation ending _format_valid), or a model finding the resolution step accepted from context (model_candidate_accepted_by_context or _by_column); a format-only candidate (an e-mail or phone pattern alone), a verifier, the adjudicator or the uncertainty policy do not confirm. **Confirmed by a reviewer**: a reviewer's Confirm on the element. **Rejected**: a reviewer's Not Sensitive on the element: every finding of that element in the object is marked not sensitive (the existing suppressions, with their history, linked to the review), so it leaves the figures and alerts as Mark Not Sensitive does; a value found after the rejection is a new finding and is not hidden: the element shows again, "new values since rejected". Undo lifts only the marks the rejection made. A reviewer's decision outranks a check (a rejected element is not confirmed). Reviews need the reviewer role and a named key; each one is a source event; the reason is never logged. **Tagged**: a confirmed element's action from the policy file (policy/engine.py, unchanged: first matching rule, else default_action) named by PII_POLICY_PATH, matched with the element's data type and the source's type (file, sql, s3, sftp, sharepoint; other connectors match only rules without a source_type; no jurisdiction, so rules naming one don't match); with no file set the figure says so, an unreadable or invalid file is shown as that error, never as zero tags. Tags drive nothing yet: redaction, SQL copies and folder redaction keep their own settings. API: GET /v1/inventory/sources/{name}/elements?object=<key> (any role; a key may be a mailbox), PUT /v1/inventory/sources/{name}/elements/review (reviewer: object, path, data type, decision confirmed | rejected | none, reason required to reject); store tables element_reviews and element_review_events, suppressions.element_review_id (migration 0037). UI: the Data Ecosystem's elements dialog shows the four figures (confirmed split by check and reviewer, rejected beside) and each element's path, data type, values, how it was confirmed and its tag, with Confirm, Not Sensitive and Undo for reviewers. Built: api/elements.py (confirms(), policy_state() cached by the file's time and size, object_elements(), element_exists()); store.review_element replaces an element's review in one transaction (the previous review's marks lifted first), a rejection suppresses the element's unmarked findings with the review's id, an undo lifts only those, each a source event (element_reviewed, the decision, never the reason); a mark made before the rejection stays after its undo; a double-submitted Mark Not Sensitive still answers the first mark's keys. The dialog fetches the elements, shows the four figures (Identified with how many are marked not sensitive, Confirmed split by check and reviewer, Tagged or "No policy file set" or the file's error), one row per element (its path, breaking only after a "/", over its data type; values; how it was confirmed, with the reviewer's buttons under it; its tag) and asks why before Not Sensitive. Tests: tests/unit/test_element_review.py, web/src/pages/InventoryElements.test.tsx.
- [x] **W122** Redacted copies of BMP, GIF and WEBP images (2026-12-04, the user's format list: every image format the reference design handles): the image writer's black boxes for the three types W18 scans only; BMP and WEBP (lossless) keep exact black, GIF is written through a palette and checked as near black, as JPEG is; a GIF's or WEBP's frames all kept, with their timing; re-scan and verification as for PNG; the page view shows the copy.
- [x] **W123** SVG drawings (the user's format list): scan the text an SVG shows (text, tspan, title, desc) as segments, parsed without DTDs or entities (defusedxml); scripts, styles and embedded images not read and recorded as skipped; scan only until a writer is specified. Built: one segment, svg/text, a line per text element in document order (text with its tspans and textPaths, title, desc, metadata, foreignObject, and aria-label attributes); a script or style inside a foreignObject's HTML is not text; comments are dropped; a DTD or entity is refused as xml_unsafe_construct, a file that does not parse or whose root is not svg as svg_invalid; each embedded picture (<image>) counted under embedded_image_not_scanned, so the file is Partly Scanned; .svg is accepted for uploads and connected sources alike (extract/core.ALLOWED), an unstructured shape in the inventory, an image kind in the UI; no writer, so Redaction for this file type isn't available yet.
- [x] **W124** Images inside DOCX and PPTX (the user's format list): each embedded picture (word/media, ppt/media) read with OCR as its own segment, under the image limits. The user's choice (2026-12-05): the DOCX copy keeps removing every picture, as it already did (ui eng D15), so a finding in a picture is redacted by removal and a picture not read never blocks the copy; PPTX stays scan only. Built: extract/pictures.py, shared by extraction and the DOCX writer; a picture's locus is docx/media/<n> or pptx/media/<n>, its position in name order (never its file name, web W15), its place "Picture n"; a picture not read is listed as embedded_image_not_scanned with why (ocr_off; type: EMF, WMF or another format OCR cannot read; frames; too_large; unreadable; limit: past 30 read), so the file is Partly Scanned; an OCR failure fails the file; the writer checks on the saved bytes that every picture with a finding is gone (else verification_failed) and refuses a picture locus the file does not hold; unscanned_kept lets docx/media loci through, an attached DOCX's in an email too; Preview says such a finding is removed.
- [x] **W125** DICOM (.dcm; PRD U2, the user's format list): the header's text elements as "Keyword: value" lines and burned-in text read with OCR from uncompressed pixel data, through pydicom (MIT, a `dicom` extra); compressed pixel data recorded as not read; scan only until a writer is specified. Built: extract/dicom.py; the header's text elements (PN, LO, SH, ST, LT, UT, UC, UR, DA, DT, AS; sequences included, private elements under their tag, the file meta group not read) as one dicom/header segment with the keywords as label spans, a name given name first and a date as YYYY-MM-DD; codes, times, numbers, UIDs and binary values are not text; uncompressed MONOCHROME1, MONOCHROME2 and RGB frames stretched to 8 bits and read with OCR, one dicom/frame/<n> segment each, up to MAX_PAGES; compressed pixels, another colour space, frames past the limit, unreadable pixels or OCR off recorded as dicom_pixels_not_read with why (the file is Partly Scanned, the header still scanned); the type read from the content ("DICM" after the preamble); without the extra, format_extra_missing; accepted for uploads and connected sources, a semi-structured shape in the inventory; not in the default image (EXTRAS dicom); no writer.
- [x] **W126** Word 97-2003 documents (.doc; PRD U2, the user's request 2026-12-05): the text read from the binary format ([MS-DOC]) through olefile (BSD; a `doc` extra, format_extra_missing without it): the FIB names the table stream and the stories' lengths, the piece table (CLX) where each run of characters lives, 8-bit (Windows-1252, every byte one character) or UTF-16. Each story (body, footnotes, headers and footers, comments, endnotes, text boxes, header text boxes) split into its paragraphs (a paragraph mark or a table cell's end), one segment each, doc/<story>/<n>, its place the story's name; breaks become new lines, field codes are kept with their results, anchors dropped. Pictures and drawn objects are not read: counted as doc_pictures_not_read, so the file is Partly Scanned. Refused with their own code, never read as fewer words: Word 6 and 95 files (doc_version_not_supported), encrypted files (encrypted_doc_not_supported), another Office file or a piece table that doesn't cover the text (doc_invalid). RTF that Word saved under the .doc name is accepted by the signature check and read as RTF. Accepted for uploads, folder and connector sources and email attachments (all from extract/core.ALLOWED); scan only, no redacted copy. Built: extract/doc.py; tests/unit/test_doc.py, with two files macOS textutil wrote from invented text (tests/fixtures/word97) beside the builder's own.
- [x] **W127** PowerPoint 97-2003 decks (.ppt; PRD U2, the user's request 2026-12-05): the text read from the binary format ([MS-PPT]) through olefile (BSD; a `ppt` extra, format_extra_missing without it). The Current User stream names the latest edit; the edits' persist directories place each object, the newest entry winning, so a slide's older copy still in the file is never read. The document's slide list gives the slides in deck order; a slide's text is its drawing's text (text boxes, tables, its own headers and footers), its outline text placed where a shape refers to it and any outline text no shape refers to after; its comments (author and text) and its notes slide's text (from the SlideAtom's notes id) follow. 8-bit text atoms are Latin-1, the others UTF-16. Each paragraph a segment: ppt/slide/<n>/para/<k>, notes/para/<k>, comments/para/<k>, the page its slide; the deck-wide footers ppt/footers/para/<k>, placed after the slides. Pictures (the Pictures stream's BLIPs) counted as ppt_pictures_not_read, so the deck is Partly Scanned; masters, charts' data and embedded objects not read. Refused with their own code: decks before PowerPoint 97 (ppt_version_not_supported), encrypted decks (encrypted_ppt_not_supported), records or edits that don't hold together (ppt_invalid). Scan only. Built: extract/ppt.py; tests/unit/test_ppt.py. Checked 2026-12-05 against all 147 of Apache POI's public .ppt test decks and POI's own expectations for them (text, notes, comments, tables, grouped shapes, slide counts): none crashes or hangs, and four faults that only real decks showed were fixed: comments sit in the slide's ___PPT10 binary tag, inside a data blob that is an atom holding records (another add-in's tag is left alone); a deck saved as PowerPoint 95 & 97-2003 keeps its 97 form in the PP97_DUALSTORAGE storage; PowerPoint 95's Current User is a length and a name (ppt_version_not_supported, not ppt_invalid); an edit pointing back into the chain is repaired from the edit just before the earliest record placed, taken only if one is there (as POI does). A storage where a stream belongs is ppt_invalid (doc_invalid in extract/doc.py), never a parser error. Two POI decks PowerPoint wrote are fixtures (tests/fixtures/ppt97, Apache 2.0). Master slides' text: web W128.
- [x] **W128** Master slides' text in PowerPoint decks, .pptx and .ppt (PRD U2, the user's decision 2026-12-05): text put on a master shows on every slide that uses it, so it is scanned, once, as its own place after the slides and footers. .pptx: the slide masters (presentation order), their layouts (each master's own order), the notes master and the handout master: pptx/master/<n>, pptx/layout/<n>, pptx/notes_master, pptx/handout_master, each /para/<k>. .ppt: the main masters and title masters (the document's master list), the notes master and the handout master (DocumentAtom's ids): ppt/master/<n>, ppt/notes_master, ppt/handout_master. Places: Slide master n, Layout n, Notes master, Handout master; no slide number. On a master or layout, a placeholder's text is read only for the header, footer, date and slide number placeholders; the others (title, body, subtitle, object, picture...) hold the "Click to edit Master…" prompt, which no slide shows (a slide's own placeholder replaces it). Fields are left out (the date and slide number PowerPoint fills in and caches: on POI's .pptx decks they were most of the masters' paragraphs, the slide number alone 1,029 of 2,181, and the date repeated on every layout); every other shape is read. A master that doesn't hold together (a damaged part, a master the directory doesn't place) is counted as masters_not_read and the slides are still read (Partly Scanned). A .pptx part that fails its zip CRC is invalid_pptx, never a parser error. Scan only, both. Built: extract/formats.py, extract/ppt.py, transform/preview.py; tests/unit/test_formats.py, test_ppt.py, test_preview_places.py; checked on Apache POI's 147 .ppt and 95 .pptx test decks: slide text unchanged in every deck, master text added (POI's master_text, WithMaster, 60003 as POI expects, prompts absent); four .ppt decks with a damaged master still read their slides.

- [x] **W129** The Overview as the user's 08a (Dashboard, Overview + CDD merged; PRD V4; the user's go-ahead and choices 2026-12-05: "1A, 2 bottom"). Four key numbers, each a card with a title opening where it comes from, a chip by the number and what the number is made of (components/KpiCard, OverviewKpis): Connected Sources with the applications holding them (W119) and one bar split by hosting as the Data Ecosystem says it (an admin's value, else one the connector makes certain, else Not set); Data Elements Scanned, where a data element is a column (the user's choice 1A, as in W121): the tables' columns read of those their connector listed (asset metadata column_names; a column-names-only table, a failed read and a skipped binary or compound column are listed, not read; inventory.columns_of), rounded down, never 100% while one is left; collections, files and mailboxes are counted as objects, never elements, and the card says so; Sensitive Values in connected sources with "+N this week" and the standing values by the week the read that first found them ended (store.scheduled_sources first_seen), over the page's period; Redacted, items in uploads (redacted, not redacted, awaiting review; a scan never changes a source), "—" with why while an organization or department is shown. "Every card shows … · Last scan …" beside Show data for. Needs Your Attention moved last (the user's choice 2), two columns, each action the design system's outline button naming its item; a new item when sources hold values and no policy file is set or it can't be used (policy_not_set: no element has a tag, W121). Left out, as planned: the "Sample data" badge, the families the app cannot connect to, the Treemap toggle. Built: api/overview.py, api/dashboard.py, api/inventory.py, store.py, routes.py; web components/KpiCard.tsx, OverviewKpis.tsx, pages/Overview.tsx, format.ts compact(); tests/unit/test_overview.py, test_dashboard.py; web Overview.test.tsx, format.test.ts.
- [x] **W130** The Data Ecosystem's Data Sources as the user's 08 (redesign; PRD V4; the user's go-ahead and choices 2026-12-05, as W129: a data element is a column). Four key numbers for the sources shown, each the W129 card with an action at its title in place of a link (components/EcosystemKpis): Data Elements Processed, the tables' columns read of those listed ("X% of listed", Sort by this orders the table by columns read); Confidential Findings, findings needing action with the three sources holding most (Sort by this); Discovery Coverage, objects read of listed, how many sources are at 100% and one square per source by band (95% and up, 80-94%, under 80%; Lowest first); Need Attention, by reason (coverage under 80%, no owner, a read failed, partly read; Show them filters to them). A source whose coverage is under the design's 80% target needs attention and says so. The table gains a Data Elements column after Data Objects ("X of Y", a bar, "columns in N tables"; "No tables" for a source without; the uploaded files' row says files are objects) and sortable Data Elements, Confidential and Discovery Coverage headers (aria-sort; the sort lives in the address, sort and dir; scanned sources first, those with no figure last). api/inventory.py gives each source its elements (tables, listed, read; null without tables). Left out, as planned: the DS ids, the Treemap toggle, the families the app cannot connect to. Built: api/inventory.py; web components/EcosystemKpis.tsx, pages/Inventory.tsx, inventoryParts.tsx; tests/unit/test_data_ecosystem.py; web Inventory.test.tsx.

- [x] **W131** The Data Objects tab as the user's 08c (PRD V4; the user's go-ahead 2026-12-05). The status cards as the design draws them (components in pages/Inventory.tsx StatusCard): a dot, the count with its share of every object as a chip (rounded down, "<1%" for a few), a bar and what it means; they filter as before. Only the statuses the app records per object are cards (Discovered, Partly read, Failed, inventory.STATUSES): In progress, Not started and Not configured are not recorded per object (an object exists once its source is read), so they are left out, never shown as zeros. Discovery / Ownership / All Columns choose the columns as on Data Sources; an object's owner, application and hosting are its source's. Last Job names the run that read the object last (assets.last_scanned_run_id; its short id, the whole id on hover; a mailbox's newest message) and when, "Not read yet" with none. Left out: the DO- ids and Add Data Object (no such thing to add). Built: store.inventory_assets run_id, api/inventory.py last_run; web pages/Inventory.tsx; tests/unit/test_data_ecosystem.py; web Inventory.test.tsx.

- [x] **W132** A source's page and the uploaded files' page (Desktop) as the user's 08b (PRD V4; the user's go-ahead 2026-12-05, "Tables only"). Four key numbers, each the W129 card (components/SourceKpis.tsx): the source's objects split by findings needing action and none; Discovery Coverage (objects read, complete or sampled, of those listed); Data Elements Processed only for a source with tables (columns read of listed, a data element is a column, the user's choice 1A), any other source shows its total size; Confidential Findings by category with Show them (only the objects holding some). The uploaded files show files (in N scans), coverage, size and their items by category, counted apart from the sources (web K15). The list: chips All / Confidential found / None found with their counts, and Discovery status, File type and Category found selects (GET /v1/inventory/systems/{name}/objects found, category, ext; an unknown category or extension is a 422); a Data Elements column ("X of Y columns read") when a row is a table; an uploaded file's items by category beside its count (GET /v1/inventory/uploads found; store.inventory_upload_type_counts). Left out: the "Sample data" badge and DS- ids. Built: api/inventory.py, api/routes.py, store.py; web components/SourceKpis.tsx, pages/InventorySystem.tsx, pages/InventoryUploads.tsx; tests/unit/test_data_ecosystem.py; web Inventory.test.tsx.

- [x] **W133** A data object's elements dialog as the user's 08d (PRD V4; the user's go-ahead 2026-12-05, "Open Policies"). The status chip on the title's line and the icon beside the title (AccessibleDialog badge and className); the four figures each with what it counts on hover and keyboard focus, and how far it falls from the figure before it only in the same unit: Confirmed from Identified and Tagged from Confirmed are elements, Detected counts values, so no drop is shown between Detected and Identified. A banner when confirmed elements have no tag because no policy file can be used (not set, or its error), with Open Policies; with a file set every confirmed element gets its action or the default (policy/engine.py), so the banner never shows then, and it claims nothing about redaction (tags drive nothing else, web W121). The elements show their data type label (the detector's own, never an invented code), a Category column and their values as a bar against the most; "N elements found". W121's reviewer actions are kept. Left out: "M more checked, none found" and Show Types With None (the app keeps no list of the types a read checked per object). The Summary and Detailed Report links come with W134. Built: web components/AccessibleDialog.tsx, pages/InventoryElements.tsx; web InventoryElements.test.tsx, Inventory.test.tsx.

- [x] **W134** A data object's row actions and reports (PRD V4; the user's choice 2026-12-05, "Eye + rescan + View Report"). On a source's page (08b) and the Data Objects tab (08c) each object has View Report, Rescan (Retry when its latest read failed) and its elements (components/ObjectActions.tsx). View Report: the Summary Report (a row per element as the elements dialog shows it, with the object's read and the policy file's state) or the Detailed Report (the inventory report's rows, jobs/report.write_csv, for the object's assets only: a row per finding with its status), CSV from GET /v1/inventory/sources/{name}/report?object=&level=summary|detailed, any role; never a value; also the elements dialog's footer links (08d). Rescan and Retry are an administrator's, for a source this app can run: the new scan's Choose Data opens with the source picked, that object alone chosen and "Only what changed" off, so it is read again even unchanged (web W113's per-scan choices); nothing runs until Start Scan (the user's rule: no scan they did not ask for). An object that can't be chosen alone (a mailbox) is said so, and the scan reads what the source's settings include. Built: api/elements.py object_report, api/routes.py, jobs/report.py; web components/ObjectActions.tsx, SourceMode.tsx, pages/Upload.tsx, InventorySystem.tsx, Inventory.tsx, InventoryElements.tsx; tests/unit/test_element_review.py; web ObjectActions.test.tsx, SourceMode.test.tsx, InventoryElements.test.tsx.

- [x] **W135** The Overview and the Findings page read every listed upload scan in a few queries (PRD V4, web W25, W26; the user's request 2026-12-05 after the load test). Before, each scan cost its own reads: the Overview called results() per scan (the scan twice, its files, its current run and run files, outcome counts and outcome values: 7 queries), the Findings page its current run and occurrences (3), and named every row's data type and packs again; at 470 scans the Overview took 331 ms idle and the reads load test reached p95 7.3 s at 30 users. Now the store reads many scans at once (store.current_runs, list_scan_files_of, outcome_counts_of, outcome_values_of, upload_occurrences_of; ids 400 to an IN), and the single-scan reads are those with one id, so both paths count the same way. Each occurrence joins only its own scan's current approval: an approval holds items for its own scan's occurrences, so one IN over the scans' current approvals gives no occurrence another scan's decision. results_of gives each scan exactly what results() gives it (the saved copy once its files are deleted). The Findings cap (MAX_ROWS) still cuts the oldest scans first, and a data type's name, category and packs are worked out once per type. Nothing shown changes. Left as they were: the Redaction and Reports pages still call results() per scan (api/redaction_overview.py, api/reports.py), the same pattern. Built: store/store.py, transform/results.py, api/overview.py, api/findings.py; tests/unit/test_batched_results.py (each scan's results equal, queries the same with 1 and 5 scans, the cap's order).

- [x] **W136** Scan Results' By File table keeps its Verification column in view at every width (PRD R7, web W72; the user's request 2026-12-08, "By File table cut off"; found by the app check of gap T146). Before, the table was wider than its card below about 1,100 px of window (the file name never wrapped, the bar and Verification had fixed minimums), so at 768 and 1024 px Verification and its reason (why a file was not redacted) sat past the card's edge behind a sideways scroll nothing pointed to, and at 375 px only the file names showed. Now the table follows its card's width (a container query, as web W64's Data Inventory): from 880 px of card it is the table, the file name wrapping and the bar and Verification giving room first; under that each file is one item (name, Detected and Redacted labelled, the bar, Verification with its reason, the downloads) and nothing scrolls sideways. No column or text is hidden; the header row is clipped, still read out. Checked in the browser at 375, 768, 1024 and 1440 px. Styles only: web/src/styles/app.css; test web/src/pages/ScanResultsByFile.test.tsx.

## PRD coverage

| PRD | Status today | Task | | PRD | Status today | Task |
|---|---|---|---|---|---|---|
| U2 | Partial | W18 | | P10 | Built | W17 |
| U3 | Partial | W18 | | S2 | Partial | W3 |
| U4 | Partial | W7 | | S6 | Built | W17 |
| U5 | Partial | W20 (constants) | | S7 | Not built | W4 |
| U6 | Built | W20 | | S8 | Built | W11 (K18) |
| U7 | Not built | W19 | | V4 | Built | W26 |
| U9 | Partial | W7 | | V5 | Built | W11 |
| C1 | Partial | W29 (K12, legal) | | V6 | Built | W11 |
| C5 | Not built | W8 | | V7 | Built | W4, W10 |
| C7 | Partial | stays (K9) | | R2 | Not built | W12 |
| C10 | Built | W30 | | R4 | Partial | W12 |
| P1 | Built | W10 | | R5 | Built | W2, W13 |
| P3 | Partial | W5 | | R6 | Built | W14 |
| P4 | Not built | W5 | | R7 | Built | W14 |
| P5 | Partial | W16 | | R8 | Built | W17 |
| P6 | Partial | W16 | | R9 | Built | W13 |
| P7 | Built | W11 | | R10 | Partial | W12 |
| P8 | Partial | W5 | | X10 | Built | W13 |
| P9 | Partial | W16 | | | | |

## Migrations (in order)

`occurrences.shape` (W2), `scan_events` (W4), `scans.active_ms` (W5), file progress columns (W16),
`redaction_files.residuals` and the dismiss decision (W14), archive members (W19), upload sessions
(W20), run requests and the source registry (W22-W23), source credentials and source events (W24),
finding status and fingerprint lists (W25, W27).
