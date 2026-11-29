# Eng Review — AI Data Discovery UI on privacy-classifier backend

> Copied into the repo on 2026-11-17 from the gstack project folder, unchanged below this note.
> Code cites this document with the prefix `ui` (for example `ui eng D15`, `ui design 3B`,
> `ui ET3`); see docs/specs/README.md.

Target (fixed): the plan in the user's request of 2026-11-14, as passed to /plan-eng-review.
Repo: privacy-classifier (branch main, large uncommitted working tree).

## Original plan (unchanged copy)

> Plan: build a React + Vite (TypeScript) web UI inside the current privacy-classifier repo, backed by the existing Python backend (src/pii_app: extract, detect, pipeline, api.py, jobs.py, scheduler.py, store.py, report.py, normalize.py, structured.py). UI follows design canvas https://claude.ai/artifact/MWm3LUbMM6vQjXi44enSc2 (screens: Upload, Configure Detection, Redaction Style, Scan in Progress + Pausing/Paused/Stopped/Stop dialog, Running Scans, Scan Results, Redaction Preview, components sheet) using the Data Safeguard UCM design system (https://claude.ai/artifact/3wguTnHx69YLGQ3usi6Dun). Detection and redaction must come from the existing Python code; extend api.py with the endpoints the UI needs (upload, scan config, start/pause/resume/stop, progress, results, redaction preview/apply, downloads).

User's words: "use the current code base for entire project detect, redact etc and follow the design ... make it as a react vite application and python backend".

## Scope Challenge — A. Assessment (evidence)

Premise table:

| premise | claim | receipt | verdict |
|---|---|---|---|
| P1 | Redaction exists in this codebase | `grep -i redact src/pii_app/*.py` finds only notices; pipeline.py:163 "Locations are page/structure and text offsets, not visual redaction boxes."; CLAUDE.md production gap "Visual coordinates and verified redaction" | FALSE |
| P2 | Design doc's redaction engine is reusable here | docs/designs/IDP-CCE …Technical Overview.md:17 `REDACT/redact.py` — a different codebase (IDP-CCE), not in this repo | FALSE (separate repo) |
| P3 | Backend scans files up to design limits (2 GB/file, 20 GB/upload) | extract.py:14 `MAX_BYTES = 10 * 1024 * 1024`; TODOS.md T-LARGE deferred | FALSE |
| P4 | API supports async multi-file scans with progress | api.py:84-127: one synchronous file per request; api.py:16 `scan_gate = threading.Lock()` → 429 `scanner_busy` | FALSE |
| P5 | A multi-asset run model with leases exists | jobs.py:188 `run_job`, store.py:56 `runs` table, store.py:268 `start_run`, heartbeat thread jobs.py:131 | TRUE (fs sources only) |
| P6 | Pause/resume exists | no pause state in store.py runs statuses (running/abandoned/superseded/skipped_locked/completed/partial) | FALSE |
| P7 | Raw values unavailable for masked previews (R**** S*****) | schema.py:73 Fingerprint "Never contains the value"; report.py:2 "detected values are never stored"; CLAUDE.md "Never return raw matched values by default" | TRUE — partial masks need new, explicit policy |
| P8 | FIRST NAME / LAST NAME labels possible | policy.py ENTITY_TRAITS has FIRST_NAME, LAST_NAME, PERSON; CLAUDE.md forbids mapping OPF broad categories to finer subtypes without evidence | PARTIAL — only where a detector emits them |
| P9 | Supported upload types | extract.py:21-24 ALLOWED: txt pdf docx csv xlsx png jpg jpeg tif tiff json jsonl xml yaml yml eml log | TRUE (no zip/pptx) |
| P10 | Browser auth model | api.py:22-40 static X-API-Key; CLAUDE.md production gap "Ingress authentication" | Needs decision (key in SPA) |

unverified=0

Complexity count (estimated): frontend ~35–45 new files (7 screens + 7 components + shell + DS port of ~30 components + API client); backend ~6–9 changed/new files (api.py, new scan orchestration/service, new redaction module(s), store migration for scan/pause/upload tables, upload storage, results aggregation, tests). New classes/services ≥4 (ScanService/orchestrator, Redactor per format, UploadStore, results aggregator). → Complexity gate trips (≥8 files, ≥2 services).

REALITY: premise-table finding 4 FALSE premises (redaction, limits, async API, pause); unverified=0 src/pii_app/extract.py:14 src/pii_app/api.py:16 src/pii_app/pipeline.py:163
REALITY: already-done pass HEAD 9dc3fd6 log shows no UI or redaction commits; no web/ dir exists 9dc3fd6
REALITY: surface-check finding plan's redaction preview/apply endpoints have no backing function; only routes are GET /health and POST /v1/scans src/pii_app/api.py:105
REALITY: binding-decisions pass no branch decisions recorded; CLAUDE.md non-negotiables bind (no raw values, explicit failure, no silent truncation) CLAUDE.md:36
REALITY: numbers finding design numbers (2 GB, 20 GB, 1,000 files) unsupported by backend limits [measured: src/pii_app/extract.py:14-17] src/pii_app/extract.py:14-17
REALITY: deferred-asks pass no linked issue; request fully covered or deferred with reasons in NOT in scope TODOS.md:1
REALITY: pr-count finding single plan spans backend engine + frontend; resolved as 3 PRs (D18), cost = 3 review gates TODOS.md:1

## Scope record

feature answers: D1=A "Text formats first" (new redact module for TXT/CSV/JSON/XML/LOG/EML/XLSX/DOCX using stored offsets, 4 styles, verify by re-scan; PDF/images reported as Not Redacted with reason); D2=B "Build streaming now" (implement deferred T-LARGE streaming extraction and raise limits toward 2 GB / 20 GB, against recommendation A); structure: D3=A "Original arrangement" (new ScanService + UploadStore + Redactor + ResultsAggregator beside run_job; api.py grows all endpoints; ~9 backend files, 4 new classes; against recommendation B); accepted scope: React+Vite UI for the 7 designed screens + components, Python API extensions, new scan service with pause/resume/stop, text-format redaction with verification, streaming extraction with raised limits; pending remedies: none decided yet (masked-preview policy, browser auth, test depth to be raised in Sections 1–4).

Scope Challenge result: scope accepted as-is (no reduction; D2 expanded scope by pulling T-LARGE in).

Scope Challenge C findings: SC1 (redaction premise false) resolved by D1=A; SC2 (limits) resolved by D2=B; SC3 (two run engines) resolved by D3=A. Carried to Section 1: streaming without isolated workers (TODOS.md T-LARGE "Depends on … isolated parser workers").

## Section 1 — Architecture findings

1. [CRITICAL] (confidence: 9/10) schema.py:73-74 `class Fingerprint … """Keyed hash of a normalized detected value. Never contains the value."""`; report.py:2 "detected values are never stored" — the design's masked previews (R**** S*****, XXXX XXXX 4821, "was …" originals) need characters of the raw value; no source exists for them today.
2. [CRITICAL] (confidence: 9/10) api.py:33-40 `expected = os.getenv("PII_API_KEY", "")` … `secrets.compare_digest(x_api_key, expected)` — a browser SPA must hold this key; CLAUDE.md production gap "Ingress authentication and upload-body limits".
3. [CRITICAL] (confidence: 8/10) api.py:118-127 reads the upload into memory and scans synchronously; async scans, pause/resume and later redaction require keeping uploaded originals and redacted outputs on disk — raw customer documents at rest with no retention/permissions rule.
4. [CRITICAL] (confidence: 8/10) api.py:16 `scan_gate = threading.Lock()` + api.py:85-86 `raise HTTPException(429, "scanner_busy")` — pipeline is serialised; with D2 streaming (TODOS.md: "parser memory/time risk; needs isolated parser workers") a background scan in the API process can exhaust its memory or hang it.
5. [INFORMATIONAL] (confidence: 8/10) policy.py:56 `ENTITY_TRAITS` and policy.py:17 `FRAMEWORKS` already define entity names and framework traits — a hand-written data-type/pack list in the UI would be a second copy (red flag 8, hand-synced list).
6. [INFORMATIONAL] (confidence: 8/10) schema.py:44-46 `score … score_kind: str = "not_scored"` / `validation: str = "not_validated"`; CLAUDE.md "Treat model scores as uncalibrated" — Strict/Balanced/Broad cannot be score thresholds.
7. [INFORMATIONAL] (confidence: 7/10) policy.py ENTITY_TRAITS has FIRST_NAME/LAST_NAME/PERSON; CLAUDE.md forbids mapping broad categories to finer subtypes — "[FIRST NAME] [LAST NAME]" labels only appear when a detector emits those entities; otherwise "[PERSON]".

Design-twice: second shape offered as D3 option B (UploadConnector into run_job); user chose A (separate ScanService). Red flags on chosen shape: (5) split ownership risk — ScanService and run_job both write run/finding state; mitigation: ScanService persists only through Store methods, new tables owned by Store. (8) hand-synced list — finding 5.

## Decision ledger

### R1: Source of masked previews
Finding: Section 1 #1, CRITICAL, 9/10, schema.py:73-74, reviewer: claude
Plan baseline: original proposal — UI shows masked previews per design; mechanism unspecified.
Runtime evidence: no raw or partial values stored anywhere (schema.py:73-74, report.py:2).
Comparison grid:
| Choice | Current | A | B | C |
|---|---|---|---|---|
| R1 preview source | none | computed on request from stored upload + offsets, returned masked, never persisted | masked string persisted in findings table at scan time | no partial reveal; UI shows type labels only |
| Retention of uploads (R3) | pending | pending | pending | pending |
| Auth (R2) | pending | pending | pending | pending |
Question D4:
D4 — Where do masked previews like "R**** S*****" come from?
**Superseded 2026-11-21 by web K1 and K8** (docs/plans/2026-11-21-web-design-completion-plan.md): no character of a value is shown; the masked preview is the value's shape, computed at scan time and stored value-free.
Project/branch/task: privacy-classifier on main; Results, Redacted Log and Preview screens show masked originals.
ELI10: The backend deliberately never keeps the sensitive value itself, only a keyed hash (schema.py:73). But the design shows a few real characters ("R**** S*****", "XXXX XXXX 4821"). Those characters must come from somewhere, and showing them is itself a small disclosure.
Stakes if we pick wrong: partial values pile up in the database and become a leak, or the screens can't show what the design promises.
Recommendation: A because the masked text is computed only when someone looks, from the file we already keep for redaction, and nothing new is stored.
Completeness: A=9/10, B=9/10, C=6/10
Pros / cons:
A) Compute on request (recommended): when a screen asks, the server re-reads the stored upload, applies the mask to the exact offsets and returns only the masked string; nothing is persisted; access is logged without values (human: ~2 days / CC: ~30 min).
  ✅ No partial values are ever written to the database, so a DB dump leaks nothing new
  ✅ Previews vanish automatically when the upload is deleted under the retention rule
  ❌ Each preview re-reads and re-extracts a file, so long log pages are slower to load
B) Store at scan time: save the masked string in a new findings column during the scan (human: ~1 day / CC: ~20 min).
  ✅ Fast page loads; previews still work after the original upload is deleted
  ✅ Simple to build and to test against a fixed table
  ❌ Partial values (first letters, last four digits) accumulate in the database indefinitely
C) No partial reveal: every on-screen value is a type label such as [PHONE NUMBER]; the design's masked examples change (human: ~0.5 day / CC: ~10 min).
  ✅ Zero disclosure on screen; simplest to reason about for compliance
  ✅ Fits CLAUDE.md's "never return raw matched values" with no interpretation
  ❌ Reviewers can't tell two people's records apart, which weakens the approve step
Net: A keeps the design's previews without storing any part of a value; B is faster but stores partial values; C drops the previews entirely.
Header: Masked previews
Options:
A) Compute on request
Server re-reads the stored upload, masks at the exact offsets and returns only the masked string; nothing persisted; access logged without values. Human ~2 days / CC ~30 min. Lowest stored risk; previews disappear when the upload is deleted.
B) Store at scan time
Masked string saved in a new findings column during the scan. Human ~1 day / CC ~20 min. Fast reads and survives upload deletion, but partial values accumulate in the database.
C) No partial reveal
All on-screen values are type labels such as [PHONE NUMBER]. Human ~0.5 day / CC ~10 min. Zero disclosure, but reviewers can't tell two people's records apart and the design changes.

State: approved
Actual answer: A) Compute on request (D4, user answer 2026-11-14)
Accepted scope: masked previews computed server-side on request from the stored upload + exact offsets; only the masked string is returned; nothing persisted; access logged without values. Depends on uploads being retained (R3, pending).
History: none

### R2: Browser authentication for the UI
Finding: Section 1 #2, CRITICAL, 9/10, api.py:33-40, reviewer: claude
Plan baseline: original proposal — UI calls api.py; auth unspecified.
Runtime evidence: api.py accepts a static X-API-Key (≥32 chars) or a per-person key file (api.py:26-31); no browser session support.
Comparison grid:
| Choice | Current | A | B | C |
|---|---|---|---|---|
| R2 browser auth | static X-API-Key header | local-only: API on 127.0.0.1, Vite dev server / built static server proxies /api and injects the key server-side; key never reaches the browser; real login deferred to a TODO | session login now: username/password users table, HttpOnly cookie, CSRF token | user pastes an API key into the UI; held in memory only |
| R1 previews | approved A | A | A | A |
| R3 uploads at rest | pending | pending | pending | pending |
Question D5:
D5 — How does the browser UI authenticate to the API?
Project/branch/task: privacy-classifier on main; the React UI must call api.py, which today checks a static X-API-Key.
ELI10: The API is locked with a secret key sent in a header. A web page can't keep a secret: anything in its JavaScript or browser storage can be read by anyone using the page or any injected script. CLAUDE.md already lists real login ("ingress authentication") as a production gap.
Stakes if we pick wrong: the API key ends up in the shipped JavaScript bundle, so anyone who loads the page can scan or fetch results directly.
Recommendation: A because it keeps the key off the browser entirely and matches the repo's local-only development status; real login stays a tracked production gap.
Completeness: A=7/10, B=10/10, C=5/10
Pros / cons:
A) Local proxy injects the key (recommended): API binds to 127.0.0.1; a tiny server-side proxy (Vite dev proxy in development, the same proxy in a local start script) adds the X-API-Key header; the browser never sees it; per-person keys from PII_API_KEYS_FILE still name the actor; add a TODO for real login (human: ~0.5 day / CC: ~15 min).
  ✅ The key never reaches the browser, its bundle or local storage
  ✅ No new auth system to secure; reuses api.py's existing authenticate()
  ❌ Only safe on a single machine; every UI user acts as the proxy's one actor, so audit trails name one person
B) Session login now: users table, password hashing, HttpOnly session cookie and CSRF tokens; "approved by" shows the real person (human: ~1 wk / CC: ~half day).
  ✅ Real per-person audit ("Approved By Priya N.") and ready for a shared server
  ✅ Closes a CLAUDE.md production gap instead of deferring it
  ❌ A whole auth system to build, test and secure inside a UI project
C) User pastes a key: the UI asks for an API key and keeps it in memory for the session (human: ~2 hrs / CC: ~10 min).
  ✅ Smallest change; each person can use their own key from the keys file
  ✅ Nothing secret ships in the bundle
  ❌ Keys are typed into a web page and exposed to any script on it; easy to leak by copy-paste
Net: A is safe for local use and defers real login; B is the complete answer at roughly a week's cost; C is quick but puts secrets in the page.
Header: Browser auth
Options:
A) Local proxy injects key
API on 127.0.0.1; server-side proxy adds X-API-Key; browser never sees it; per-person keys still name the actor; TODO for real login. Human ~0.5 day / CC ~15 min.
B) Session login now
Users table, password hashing, HttpOnly cookie, CSRF tokens; real per-person audit. Human ~1 wk / CC ~half day.
C) User pastes a key
UI asks for an API key and keeps it in memory. Human ~2 hrs / CC ~10 min. Exposes keys to any script on the page.

State: approved
Actual answer: A) Local proxy injects key (D5, user answer 2026-11-14)
Accepted scope: API binds to 127.0.0.1; a server-side proxy (Vite dev proxy; same proxy in the local start script) adds X-API-Key; the key never reaches the browser bundle or storage; per-person keys from PII_API_KEYS_FILE still name the actor; add a TODOS.md entry for real login.
History: none

### R3: Uploaded originals and redacted outputs at rest
Finding: Section 1 #3, CRITICAL, 8/10, api.py:118-127, reviewer: claude
Plan baseline: original proposal — upload, scan, redact and download; storage unspecified.
Runtime evidence: today uploads live only in request memory (api.py:118-127); no file storage, retention or delete path exists.
Comparison grid:
| Choice | Current | A | B | C |
|---|---|---|---|---|
| R3 storage of originals/outputs | none (memory only) | per-scan folder under PII_DATA_DIR, dir 0700 / files 0600, outside the repo; auto-deleted after a configurable retention (default 7 days) and on "Delete scan" | A plus encryption at rest (AES-GCM, key from a key file, new `cryptography` dependency) | per-scan folder, kept until someone deletes it; no automatic retention |
| R1 previews | approved A (needs retained upload) | A | A | A |
| R2 auth | approved A | A | A | A |
Question D6:
D6 — How are uploaded files and redacted copies kept on disk?
Project/branch/task: privacy-classifier on main; async scans, previews (D4=A) and redaction all need the original upload after the request ends.
ELI10: Today the API reads a file into memory, scans it and forgets it. Pausing, resuming, previewing and redacting all need the original file later, so real customer documents (and redacted copies) will now sit on disk. That needs a place, tight permissions and a rule for when they are deleted.
Stakes if we pick wrong: sensitive documents accumulate on a laptop or server forever, or are readable by other users on the machine.
Recommendation: A because it bounds how long raw documents exist and locks them to the service account, without adding a crypto dependency before there's a key-management plan.
Completeness: A=8/10, B=10/10, C=5/10
Pros / cons:
A) Private folder with retention (recommended): one folder per scan under PII_DATA_DIR (never inside the repo), directories 0700 and files 0600, deleted automatically after a configurable retention (default 7 days) and when a user deletes the scan; deletion is logged without filenames (human: ~1 day / CC: ~20 min).
  ✅ Raw documents have a known lifetime and location, and deletion is testable
  ✅ No new dependency; matches the repo's local-first deployment
  ❌ Files are readable by anyone with root or a disk image during the retention window
B) Encrypted at rest: A plus AES-GCM encryption of every stored file with a key from a key file, via the `cryptography` package (human: ~3 days / CC: ~1 hr).
  ✅ A stolen disk or backup reveals nothing without the key
  ✅ Ready for shared servers where other admins can read the disk
  ❌ Adds a dependency and key rotation/loss handling; a lost key makes every pending scan unrecoverable
C) Keep until deleted: per-scan folder, removed only when a user deletes the scan (human: ~0.5 day / CC: ~10 min).
  ✅ Simplest; results and previews never expire unexpectedly
  ✅ No background cleanup job to maintain
  ❌ Raw documents pile up indefinitely, the opposite of data minimisation
Net: A bounds exposure in time with no new dependency; B also protects against disk theft at the cost of key management; C never cleans up.
Header: Files at rest
Options:
A) Private folder, retention
Per-scan folder under PII_DATA_DIR, 0700/0600, auto-deleted after configurable retention (default 7 days) and on delete; deletion logged without filenames. Human ~1 day / CC ~20 min.
B) Encrypted at rest
A plus AES-GCM encryption with a key file via the cryptography package. Human ~3 days / CC ~1 hr. Lost key makes pending scans unrecoverable.
C) Keep until deleted
Per-scan folder removed only on manual delete. Human ~0.5 day / CC ~10 min. Raw documents pile up indefinitely.

State: approved
Actual answer: B) Encrypted at rest (D6, user answer 2026-11-14)
Accepted scope: per-scan folder under PII_DATA_DIR (outside the repo), dirs 0700 / files 0600, auto-deleted after configurable retention (default 7 days) and on scan delete, deletion logged without filenames; PLUS AES-GCM encryption of every stored original and redacted output with a key from a key file, via the `cryptography` package; key loss/rotation handling required.
History: none

### R4: Where scans execute (process isolation)
Finding: Section 1 #4, CRITICAL, 8/10, api.py:16 + api.py:85-86, TODOS.md T-LARGE dependency, reviewer: claude
Plan baseline: original proposal + D3=A (ScanService) + D2=B (streaming now); execution location unspecified.
Runtime evidence: pipeline is serialised by a process-wide lock (api.py:16); extraction runs in-process with no deadline; TODOS.md T-LARGE "needs isolated parser workers (CLAUDE.md production gap)".
Comparison grid:
| Choice | Current | A | B | C |
|---|---|---|---|---|
| R4 execution | synchronous, in API request | separate worker process claims queued scans from the DB; each file parsed in a child process with a deadline and memory limit; API only enqueues and reads state; pause/stop are DB flags | background thread inside the API process, one scan at a time | separate worker process, but files parsed in that process without per-file limits |
| D2 streaming | approved B | B | B | B |
| D3 structure | approved A (ScanService) | A | A | A |
Question D7:
D7 — Where do scans actually run?
Project/branch/task: privacy-classifier on main; the UI needs background scans with pause/resume, and D2 adds streaming of very large files.
ELI10: Today a scan runs inside the web request and only one can run at a time. Background scans of big files can use lots of memory or hang on a broken PDF. If that happens inside the API process, the whole UI stops responding. TODOS.md says streaming should wait for "isolated parser workers" for exactly this reason.
Stakes if we pick wrong: one malformed 1 GB file freezes or crashes the API, and every scan and screen goes down with it.
Recommendation: A because it is the precondition TODOS.md set for streaming, and pause/resume naturally survive an API restart when state lives in the database.
Completeness: A=10/10, B=5/10, C=7/10
Pros / cons:
A) Separate worker with per-file limits (recommended): `python -m pii_app.worker` claims queued scans from the database; each file is parsed in a child process with a time limit and memory limit, so a bad file fails alone with a stated reason; the API only enqueues and reads progress; pause and stop are flags the worker checks between files (human: ~1 wk / CC: ~half day).
  ✅ A runaway file can't take down the API; it is reported as Failed with a fix
  ✅ Pause, resume and queued scans survive API restarts because state lives in the DB
  ❌ Two processes to start and supervise; per-file child processes add startup cost on tiny files
B) Thread in the API process: a background thread runs one scan at a time behind the existing lock (human: ~2 days / CC: ~1 hr).
  ✅ One process; simplest to run locally
  ✅ Reuses the current scan_gate serialisation as is
  ❌ A hung or memory-hungry file blocks or crashes the API and the UI, against TODOS.md's precondition
C) Separate worker, no per-file limits: worker process as in A, but files parsed inside it (human: ~4 days / CC: ~2 hrs).
  ✅ The API stays up when a scan misbehaves
  ✅ Fewer moving parts than A
  ❌ One bad file still stalls or kills the worker, and every queued scan behind it
Net: A isolates both the API and each file; C isolates only the API; B isolates nothing.
Header: Scan execution
Options:
A) Worker + per-file limits
Separate worker process claims scans from the DB; each file parsed in a child process with time and memory limits; API enqueues and reads state; pause/stop are DB flags. Human ~1 wk / CC ~half day.
B) Thread in API process
Background thread, one scan at a time behind the existing lock. Human ~2 days / CC ~1 hr. A bad file can hang or crash the API.
C) Worker, no per-file limits
Separate worker process; files parsed inside it. Human ~4 days / CC ~2 hrs. One bad file stalls the whole queue.

State: approved
Actual answer: A) Worker + per-file limits (D7, user answer 2026-11-14)
Accepted scope: separate `python -m pii_app.worker` process claims queued scans from the DB; each file parsed in a child process with a time limit and memory limit; a file exceeding them fails alone with a reason; API only enqueues and reads state; pause/stop are DB flags checked between files; state survives API restart.
History: none

### R5: Source of the data-type and regulation-pack catalog
Finding: Section 1 #5, INFORMATIONAL, 8/10, policy.py:17 FRAMEWORKS + policy.py:56 ENTITY_TRAITS, reviewer: claude
Plan baseline: original proposal — Configure screen per design (UI-side list implied by the canvas).
Runtime evidence: entity names and framework traits live only in policy.py; no API exposes them.
Comparison grid:
| Choice | Current | A | B |
|---|---|---|---|
| R5 catalog source | none exposed | backend serves GET /v1/catalog: data types (entity, category, plain name, one-line description, masked example) from one backend catalog keyed by policy.py entities; packs derived from FRAMEWORKS traits; a test fails if an entity lacks a catalog entry | UI hard-codes the design's list of data types and packs |
Question D8:
D8 — Where does the list of data types and regulation packs come from?
Project/branch/task: privacy-classifier on main; Configure Detection lists data types in groups and pack buttons (DPDP, GDPR, HIPAA…).
ELI10: The detectors' data types (AADHAAR, PHONE, MEDICAL_RECORD_NUMBER…) and which regulations care about them already live in policy.py. If the UI keeps its own copy, the two lists drift: a new detector would be invisible in the UI, or the UI would offer a type the backend can't find.
Stakes if we pick wrong: users switch on a data type that silently never matches, which reads as "no data found" when nothing was looked for.
Recommendation: A because one list in the backend drives both detection and the screen, and a test catches drift.
Completeness: A=10/10, B=5/10
Pros / cons:
A) Backend catalog endpoint (recommended): GET /v1/catalog returns each data type (entity id, category, plain name, one-line description, masked example) and each pack's default selection derived from policy.py FRAMEWORKS; a unit test fails when an entity has no catalog entry or a catalog entry has no entity (human: ~1 day / CC: ~20 min).
  ✅ Detection and the Configure screen can never disagree about what exists
  ✅ New detectors appear in the UI with no front-end change
  ❌ Plain-language names and descriptions now live in Python, so copy edits need a backend change
B) Hard-code in the UI: copy the design's groups and packs into a TypeScript file (human: ~0.5 day / CC: ~10 min).
  ✅ Fastest; copy edits are front-end only
  ✅ No new endpoint
  ❌ A second hand-maintained list; drift turns into silent "nothing found" results
Net: A keeps one source of truth at the cost of copy living in the backend; B is quicker but drifts.
Header: Type catalog
Options:
A) Backend catalog endpoint
GET /v1/catalog from one backend catalog keyed by policy.py entities; packs from FRAMEWORKS; test fails on drift. Human ~1 day / CC ~20 min.
B) Hard-code in the UI
Design's groups and packs copied into TypeScript. Human ~0.5 day / CC ~10 min. Second list that can drift.

State: approved
Actual answer: A) Backend catalog endpoint (D8, user answer 2026-11-14)
Accepted scope: GET /v1/catalog from one backend catalog keyed by policy.py entities (id, category, plain name, description, masked example); packs derived from policy.py FRAMEWORKS; unit test fails when an entity lacks a catalog entry or vice versa. UI renders the catalog; no UI-side type list.
History: none

### R6: Meaning of the Strict / Balanced / Broad confidence setting
Finding: Section 1 #6, INFORMATIONAL, 8/10, schema.py:44-46 (`score_kind: str = "not_scored"`, `validation: str = "not_validated"`), CLAUDE.md "Treat model scores as uncalibrated", reviewer: claude
Plan baseline: original proposal — design shows three levels; mechanism unspecified.
Runtime evidence: findings carry a validation label and an optional uncalibrated score; there is no measured lower-evidence tier.
Comparison grid:
| Choice | Current | A | B | C |
|---|---|---|---|---|
| R6 confidence levels | none (all findings returned) | two levels: Strict = findings with validation evidence (checksum or label, validation != "not_validated"); Balanced = everything the pipeline returns today; Broad hidden until a measured lower tier exists | three levels via score thresholds on model scores | no confidence control; always Balanced |
Question D9:
D9 — What do Strict, Balanced and Broad actually mean?
Project/branch/task: privacy-classifier on main; Configure Detection shows a three-way confidence switch.
ELI10: Each finding records whether it was checked (a valid Aadhaar checksum, a "Phone:" label nearby) and sometimes a model score. CLAUDE.md says model scores are uncalibrated, so "score above 0.8" doesn't mean 80% sure. A safe Strict level is "only checked findings". There is no measured looser level yet, so "Broad" would be a guess.
Stakes if we pick wrong: Broad or Strict silently changes what is found using numbers nobody has measured, and users trust a setting that means nothing.
Recommendation: A because both levels are defined by evidence the pipeline already records, and Broad comes back when it can be measured.
Completeness: A=8/10, B=6/10, C=5/10
Pros / cons:
A) Evidence-based, two levels (recommended): Strict keeps only findings with validation evidence; Balanced keeps everything returned today (the default); the Broad option is hidden until an eval corpus measures a looser tier; the screen says what each level keeps (human: ~1 day / CC: ~20 min).
  ✅ Each level has a precise, testable meaning based on recorded evidence
  ✅ Respects CLAUDE.md's uncalibrated-score rule
  ❌ The design's third option is missing until measured, so the UI differs from the canvas
B) Three levels by score: Strict / Balanced / Broad map to model score cut-offs such as 0.9 / 0.6 / 0.3 (human: ~0.5 day / CC: ~10 min).
  ✅ Matches the design's three options exactly
  ✅ Quick to implement
  ❌ Cut-offs on uncalibrated scores are guesses; rule findings have no score at all, so their behaviour is undefined
C) No confidence control: drop the switch; always return everything (human: ~0 / CC: ~0).
  ✅ Nothing to explain or test
  ✅ Avoids implying precision that doesn't exist
  ❌ Removes a control the design gives users for cutting review noise
Net: A gives two honest levels now; B gives three that rest on unmeasured numbers; C removes the choice.
Header: Confidence
Options:
A) Evidence-based, 2 levels
Strict = findings with validation evidence; Balanced = all current findings (default); Broad hidden until measured. Human ~1 day / CC ~20 min.
B) Three levels by score
Model score cut-offs (e.g. 0.9/0.6/0.3). Human ~0.5 day / CC ~10 min. Guesses on uncalibrated scores; rule findings unscored.
C) No confidence control
Drop the switch; always return all findings.

State: approved
Actual answer: A) Evidence-based, 2 levels (D9, user answer 2026-11-14)
Accepted scope: Strict = findings with validation evidence (validation != "not_validated"); Balanced = all current findings (default); Broad hidden until an eval corpus measures a looser tier; Configure screen states what each level keeps.
History: none

### Factual correction (no question): label text
Finding: Section 1 #7. CLAUDE.md non-negotiable ("Do not map OPF's broad categories to finer subtypes … without added evidence") decides it: Label style uses the entity the detector emitted ([PERSON], [PHONE], [IN_AADHAAR] → plain names from the R5 catalog); "[FIRST NAME] [LAST NAME]" appears only when a detector emits FIRST_NAME/LAST_NAME. The design's live example must show the label the catalog gives. No behaviour choice; recorded as a correction.

## Section 1 — Architecture summary

```
 Browser (React+Vite)            127.0.0.1 only
 ┌──────────────┐  /api/*   ┌────────────────────┐  X-API-Key   ┌────────────────────────┐
 │ 7 screens    │──────────▶│ local proxy (R2)    │────────────▶│ api.py (FastAPI)        │
 │ DS components│◀──────────│ injects key         │◀────────────│ thin routes             │
 └──────────────┘  JSON     └────────────────────┘              │  /v1/catalog (R5)       │
                                                                 │  /v1/limits             │
                                                                 │  /v1/uploads            │──┐ encrypted write (R3)
                                                                 │  /v1/scans …/pause …    │  ▼
                                                                 │  /v1/scans/{id}/results │ PII_DATA_DIR/scans/<id>/ (0700, AES-GCM)
                                                                 │  /v1/scans/{id}/preview │──┘ decrypt+mask on request (R1)
                                                                 └──────────┬─────────────┘
                                                                            │ ScanService (D3=A) via Store
                                                                            ▼
                                                                  ┌────────────────────┐
                                                                  │ DB (Store)          │ scans, scan_files, findings,
                                                                  │ queue + pause flags │ redactions (no raw values)
                                                                  └──────────┬─────────┘
                                                                             │ claim
                                                                             ▼
                                                                  ┌────────────────────────────┐
                                                                  │ worker process (R4)        │
                                                                  │  per file: child process   │──▶ Pipeline (detect) — streaming extract (D2)
                                                                  │  time+memory limit          │──▶ Redactor (D1, text formats) ──▶ re-scan verify
                                                                  └────────────────────────────┘
 Scan states: draft→queued→running⇄(pausing→paused)→completed | stopped | failed
```

Production failure per new path:
- Upload: disk full mid-write → upload fails with `storage_full`, partial file removed; plan must state this (now required implementation of R3).
- Worker: child exceeds memory → file marked Failed `file_too_complex`, scan continues (R4).
- Worker crash mid-scan → lease/heartbeat marks scan abandoned; UI shows Failed with Retry (needs explicit handling, Section 2).
- Key file missing (R3) → API and worker refuse to start with a clear error; never write unencrypted.
- Redaction writer error → file listed under Not Redacted with reason; never reported redacted (D1).

Distribution: no CI and no remote (TODOS.md T-CI). The web build (`npm run build`) and the worker entrypoint are new artifacts; build/publish remains deferred under T-CI.

Dispositions (Section 1): #1 accepted D4=A; #2 accepted D5=A; #3 accepted D6=B; #4 accepted D7=A; #5 accepted D8=A; #6 accepted D9=A; #7 factual correction recorded.

## Section 2 — Code quality findings

1. [CRITICAL] (confidence: 8/10) store.py:71 `assets = sa.Table(`, store.py:87 `findings = sa.Table(`, store.py:431 `def _upsert_finding(self, conn, asset_id: str, item: StoredFinding, run_id: str):` — the chosen ScanService (D3=A) needs per-file and per-finding persistence that these tables and methods already provide (masked locators, fingerprints, no raw values); a parallel set of tables would be a second copy of finding storage.
2. [CRITICAL] (confidence: 8/10) CLAUDE.md "Never use text.find() to reconstruct model-returned entity locations" + extract.py DOCX/XLSX segments — redaction writers must map segment-relative offsets back into DOCX runs and XLSX cells; a span crossing two DOCX runs is a known pitfall. Required proof of D1, no question.
3. [CRITICAL] (confidence: 8/10) CLAUDE.md "Preserve exact segment-relative Python character offsets" + extract.py:14-16 limits — streaming (D2) changes how segments are produced; offsets and coverage warnings must stay identical for files under the old limits. Regression risk → Section 3.
4. [INFORMATIONAL] (confidence: 7/10) api.py:97-100 maps errors to codes (`HTTPException(422, exc.code)`, `"scan_failed"`) — the UI needs one code→plain-language-fix table so every error "says how to fix"; required implementation of the design, no question.

### R7: Persistence for upload scans
Finding: Section 2 #1, CRITICAL, 8/10, store.py:71/87/431, reviewer: claude
Plan baseline: D3=A — new ScanService + UploadStore + Redactor + ResultsAggregator beside run_job; persistence tables unspecified.
Runtime evidence: Store already persists sources, assets (masked locator), findings (fingerprints, no values) and runs with leases (store.py:40-117).
Comparison grid:
| Choice | Current | A | B |
|---|---|---|---|
| R7 persistence | assets/findings tables used by folder scans | ScanService writes files and findings through existing Store tables/methods (upload = source kind "upload"); new tables only for what's missing: scans (state, pause/stop flags, config), scan_files (stage, progress, error), redactions (style, output, verification) | ScanService gets its own scan_files/scan_findings tables separate from assets/findings |
| D3 structure | approved A | A | A |
| R4 worker | approved A | A | A |
Question D10:
D10 — Should upload scans store files and findings in the existing tables, or new ones?
Project/branch/task: privacy-classifier on main; the new ScanService (D3=A) must save each file's findings somewhere.
ELI10: Folder scans already save files and findings through Store, and that code enforces the privacy rules (masked file paths, hashes instead of values). The new upload scans could reuse those tables and add only what's new (scan state, pause flags, redaction records), or keep a separate copy of everything.
Stakes if we pick wrong: two finding stores where a privacy fix (say, a masking bug) gets applied to one and not the other.
Recommendation: A because the no-raw-values rules then live in one place and reports work for both kinds of scan.
Completeness: A=10/10, B=7/10
Pros / cons:
A) Reuse Store tables (recommended): uploads become a source of kind "upload"; files and findings go through Store's existing record and upsert methods; new tables only for scans (state, flags, config), scan_files (stage, progress, error) and redactions (style, output, verification); one Alembic migration (human: ~2 days / CC: ~45 min).
  ✅ Masked locators and fingerprinting are enforced by the code already tested in test_store.py
  ✅ report.py's CSV export and future reports cover upload scans with no extra work
  ❌ Upload scans must fit the asset/finding shape; per-scan queries need joins through runs
B) Separate tables: ScanService owns scan_files and scan_findings tables independent of assets/findings (human: ~2 days / CC: ~45 min).
  ✅ Upload scans can shape their tables freely around the UI's needs
  ✅ No risk of disturbing folder-scan data or queries
  ❌ A second finding store; privacy rules and fixes must be duplicated and kept in sync
Net: A keeps one finding store and its privacy guarantees; B buys schema freedom with duplication.
Header: Persistence
Options:
A) Reuse Store tables
Uploads as source kind "upload"; files/findings via Store's existing methods; new tables only for scans, scan_files, redactions; one migration. Human ~2 days / CC ~45 min.
B) Separate tables
ScanService owns scan_files/scan_findings separate from assets/findings. Human ~2 days / CC ~45 min. Duplicates privacy rules.

State: approved
Actual answer: A) Reuse Store tables (D10, user answer 2026-11-14)
Accepted scope: uploads are a source of kind "upload"; files and findings persist through Store's existing record_asset/_upsert_finding paths; new tables only for scans (state, pause/stop flags, config), scan_files (stage, progress, error) and redactions (style, output, verification); one Alembic migration.
History: none

Dispositions (Section 2): #1 accepted D10=A; #2 required proof of D1 (DOCX multi-run and XLSX cell offset mapping tests); #3 regression risk carried to Section 3 (R8); #4 required implementation (single error-code → fix table in the UI).

## Section 3 — Test review

Frameworks: Python = pytest (CLAUDE.md `## Commands`: "Tests (no model): pytest"); 16 test files under tests/. Frontend: none exists (no package.json).

```
CODE PATHS (proposed)                                   USER FLOWS
[+] extract.py streaming (D2)                           [+] Upload
  ├── [★★ TESTED] small-file extraction — test_pipeline.py, test_scan_document.py  ├── [GAP] oversize/unsupported rejected with fix
  ├── [GAP] CRITICAL chunked = unchunked offsets         ├── [GAP] upload interrupted → retry
  └── [GAP] per-file deadline/memory kill → Failed       └── [GAP] [→E2E] upload → configure → start
[+] ScanService + worker (D3, R4, R7)                   [+] Scan control
  ├── [GAP] state machine: queued→running→pausing→paused→running; stop from each  ├── [GAP] [→E2E] pause→pausing→paused→resume
  ├── [GAP] resume does not rescan done files / dup findings                        ├── [GAP] stop confirm keeps partial results
  ├── [GAP] worker crash → abandoned → Failed with retry                            └── [GAP] API restart while paused → still paused
  └── [GAP] child exceeds limit → file Failed, scan continues
[+] Redactor (D1)                                       [+] Results / redaction
  ├── [GAP] 4 styles × TXT/CSV/JSON/XML/LOG/EML           ├── [GAP] detected = redacted + not + awaiting (totals, per type, per file)
  ├── [GAP] DOCX span across runs; XLSX cell              ├── [GAP] PDF/image → Not Redacted with reason
  ├── [GAP] verify re-scan finds nothing / reports remains├── [GAP] [→E2E] preview → approve → run → download
  └── [GAP] writer error → Not Redacted, never "redacted" └── [GAP] no raw value in any API response
[+] Storage (R3)                                        [+] Catalog (R5) / confidence (R6)
  ├── [GAP] AES-GCM round trip; wrong/missing key refuses ├── [GAP] catalog ↔ ENTITY_TRAITS drift test
  ├── [GAP] retention sweep deletes after N days          └── [GAP] Strict keeps only validated findings
  └── [GAP] 0700/0600 permissions
[+] Preview (R1): [GAP] masked string computed, never persisted, access logged without value
[+] Auth (R2): [GAP] browser bundle contains no key; proxy injects header
COVERAGE: 1/30 paths tested (3%) | all new code paths are gaps (expected for a plan)
```

Value cards for the critical items:
- Value: protects=streamed extraction yields identical segments/offsets to current extraction for files under old limits; fails_when=chunk boundary splits a segment or shifts offsets; why_new=existing tests only cover whole-file path; seam=none; no_claim=performance on multi-GB files
- Value: protects=resume never re-scans a done file or duplicates findings; fails_when=resume cursor off by one or stop/pause race; why_new=no pause exists today; seam=none; no_claim=multi-worker concurrency (single worker)
- Value: protects=redacted output contains none of the detected spans (verify re-scan); fails_when=writer misses a DOCX run or XLSX shared string; why_new=no redaction exists; seam=none; no_claim=PDF/image redaction (out of scope D1)
- Value: protects=no API response or log line contains a raw detected value; fails_when=a route serialises segment text; why_new=new routes; seam=none; no_claim=browser memory
- Value: protects=reconciliation detected = redacted + not + awaiting; fails_when=a finding is dropped between scan and redaction; why_new=new aggregation; seam=none; no_claim=UI rendering

### R8: Regression contract for streaming extraction (IRON RULE)
Finding: Section 2 #3, CRITICAL, 8/10, extract.py:14-16, reviewer: claude
Plan baseline: D2=B — implement streaming now and raise limits; regression contract unspecified.
Runtime evidence: tests cover current whole-file extraction (tests/test_pipeline.py, tests/test_scan_document.py, golden fixtures under tests/golden); no chunked path exists.
Comparison grid:
| Choice | Current | A | B |
|---|---|---|---|
| R8 regression contract | none | golden equivalence: for every existing fixture under the old limits, streamed extraction produces byte-identical segment text, ids, offsets, anchors and warnings; intended differences limited to (a) files above old limits now scanned instead of `failed(limit)`; boundary tests at chunk edges for PDF/XLSX/TXT | same contract, proved by generated synthetic files: a test builds TXT/CSV/XLSX/PDF files with planted values at random positions (fixed seeds), including chunk edges, and asserts streamed = whole-file segments/offsets/anchors/warnings; existing fixtures still run unchanged |
Question D11:
D11 — What must streaming extraction keep exactly the same?
Project/branch/task: privacy-classifier on main; D2 rebuilds how files are read, and CLAUDE.md requires exact segment offsets.
ELI10: Every finding's location is a character position inside a segment. If streaming changes where segments start or end, positions shift, and redaction (D1) would mask the wrong characters. We need a written promise of what stays identical, checked by tests.
Stakes if we pick wrong: redaction quietly masks the wrong characters and leaves the real value visible, while tests stay green.
Recommendation: A because real-shaped fixtures catch document quirks that synthetic files miss, and the targeted edge tests cover the boundaries.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Golden equivalence contract (recommended): for every existing fixture under the old limits, streamed extraction must give identical segment text, ids, offsets, anchors and warnings; the only intended change is that files over the old limits get scanned instead of reported as too large; plus boundary tests where a value straddles a chunk edge in PDF, XLSX and TXT (human: ~2 days / CC: ~45 min).
  ✅ Any offset shift fails a test before it reaches redaction
  ✅ States precisely which behaviour changed and which didn't
  ❌ Golden fixtures must be refreshed deliberately whenever extraction legitimately changes
B) Generated-file equivalence: the same promise, checked on synthetic files the test builds itself (TXT/CSV/XLSX/PDF with planted values at random positions, fixed seeds, including chunk edges), comparing streamed and whole-file output; existing fixtures keep running unchanged (human: ~2 days / CC: ~1 hr).
  ✅ Covers many more boundary positions than hand-made fixtures, at any file size
  ✅ No large binary fixtures to commit or refresh
  ❌ Synthetic files miss quirks of real documents (odd PDF encodings, merged XLSX cells) that existing fixtures carry
Net: A anchors the promise on real-shaped fixtures plus targeted edges; B checks far more positions on synthetic files; both keep the existing suite.
Header: Streaming tests
Options:
A) Golden equivalence contract
Identical segments/offsets/anchors/warnings on all existing fixtures under old limits; only change = oversize files now scanned; chunk-edge tests for PDF/XLSX/TXT. Human ~2 days / CC ~45 min.
B) Generated-file equivalence
Same promise, checked on synthetic TXT/CSV/XLSX/PDF files with planted values at seeded random positions incl. chunk edges; existing fixtures unchanged. Human ~2 days / CC ~1 hr.

State: approved
Actual answer: A) Golden equivalence contract (D11, user answer 2026-11-14)
Accepted scope: for every existing fixture under the old limits (extract.py:14-16), streamed extraction yields identical segment text, ids, offsets, anchors and warnings; the only intended change is that files over the old limits are scanned instead of reported failed(limit); plus chunk-edge tests (value straddling a chunk boundary) for PDF, XLSX and TXT.
History: none

### R9: Frontend test framework and end-to-end depth
Finding: Section 3 framework detection — no frontend test framework exists (no package.json); new UI has stateful flows (pause/resume/stop, approve gate), reviewer: claude
Plan baseline: original proposal — tests unspecified for the UI.
Runtime evidence: Python side uses pytest + httpx (pyproject.toml dev extras); nothing for TypeScript.
Comparison grid:
| Choice | Current | A | B |
|---|---|---|---|
| R9 frontend tests | none | Vitest + React Testing Library for components and hooks (state badge mapping, scan-control rules, mask preview rendering, reconciliation display), plus Playwright E2E for 3 flows against a real local API + worker with a test provider config: upload→configure→start; pause→pausing→paused→resume and stop-with-confirm; preview→approve→run→download | Vitest + React Testing Library only; no browser E2E; API covered by pytest + httpx |
Question D12:
D12 — How deeply is the new web UI tested?
Project/branch/task: privacy-classifier on main; the repo has pytest for Python and nothing for the React app.
ELI10: The UI has flows where order matters: pause only becomes "paused" after the current file finishes, stop needs a confirmation, and "Approve and Run" must stay disabled until the box is ticked. Unit tests check each piece; end-to-end tests drive a real browser against the real API and worker to prove the pieces work together.
Stakes if we pick wrong: the screens pass their unit tests but a real pause or approve flow breaks when the worker, API and browser meet.
Recommendation: A because pause/resume and approve-then-redact cross the browser, API and worker, which only a browser test exercises.
Completeness: A=10/10, B=7/10
Pros / cons:
A) Unit plus 3 browser flows (recommended): Vitest and React Testing Library for components and hooks, plus Playwright end-to-end tests for three flows run against a local API and worker: upload→configure→start; pause→pausing→paused→resume and stop with confirmation; preview→approve→run→download (human: ~4 days / CC: ~2 hrs).
  ✅ Proves the cross-process flows the design depends on actually work
  ✅ Catches a disabled-button or focus-trap regression a unit test can miss
  ❌ Playwright adds a browser download and slower, sometimes flaky runs
B) Unit tests only: Vitest and React Testing Library for components and hooks; API behaviour covered by pytest with httpx (human: ~2 days / CC: ~1 hr).
  ✅ Fast, stable tests with no browser to install
  ✅ API logic is still tested directly in Python
  ❌ Nothing checks that the browser, API and worker agree on pause, stop and approve
Net: A pays for a browser runner to prove the end-to-end flows; B is faster and leaves those seams untested.
Header: UI tests
Options:
A) Unit + 3 browser flows
Vitest + React Testing Library, plus Playwright E2E for upload→start, pause/resume/stop, preview→approve→download against local API + worker. Human ~4 days / CC ~2 hrs.
B) Unit tests only
Vitest + React Testing Library; API via pytest + httpx; no browser E2E. Human ~2 days / CC ~1 hr.

State: approved
Actual answer: A) Unit + 3 browser flows (D12, user answer 2026-11-14)
Accepted scope: Vitest + React Testing Library for components and hooks; Playwright E2E for (1) upload→configure→start, (2) pause→pausing→paused→resume and stop with confirmation, (3) preview→approve→run→download, run against a local API + worker with an explicit test provider configuration.
History: none

Required tests (approved by D1, D4–D12, plus required proof):
- tests/test_redact.py — 4 styles × TXT/CSV/JSON/XML/LOG/EML; DOCX span across runs; XLSX cell and shared string; verify re-scan finds none; writer error → Not Redacted; PDF/image → Not Redacted reason.
- tests/test_streaming_extract.py — golden equivalence on existing fixtures (R8); chunk-edge cases PDF/XLSX/TXT.
- tests/test_scan_service.py — state machine incl. stop from each state; resume no rescan/no duplicate findings; worker crash → abandoned → Failed; child over limit → file Failed, scan continues; API restart while paused.
- tests/test_storage.py — AES-GCM round trip; missing/wrong key refuses to start; 0700/0600; retention sweep; delete removes originals and outputs.
- tests/test_api_ui.py (httpx) — catalog drift (R5); Strict filter (R6); limits endpoint; preview returns masked only; no raw value in any response body (scan every route's JSON for planted values); reconciliation detected = redacted + not + awaiting for totals, per type, per file.
- web/src/**/*.test.tsx (Vitest) — state badge mapping (8 states), scan-control allowed actions, approve gate, error-code → fix table.
- web/e2e/*.spec.ts (Playwright) — the 3 flows above; bundle-contains-no-key check (R2).
Tests made obsolete: none.

## Section 4 — Performance findings

1. [CRITICAL] (confidence: 8/10) D4=A ledger R1 "re-reads the stored upload … masks at the exact offsets" + D2=B streaming of multi-GB files — a Redacted Log page of N rows that each decrypt and re-extract a whole file costs N full extractions per page view [scale: unknown file sizes; up to GB per D2].
2. [CRITICAL] (confidence: 8/10) D6=B AES-GCM + D2=B multi-GB files — whole-file encryption in memory would load GBs; encryption must be chunked (per-chunk nonce/tag, streamed). Required proof of D6+D2, no question.
3. [INFORMATIONAL] (confidence: 7/10) store.py:87 findings table — per-type/per-category/per-file counts on Results need GROUP BY with an index on the scan's run/asset and entity; required implementation of D10, no question [scale: 12k+ findings per scan in the design's sample].
4. [INFORMATIONAL] (confidence: 6/10) Medium confidence, verify: live progress via polling every 2 s of GET /v1/scans/{id} with the files table paginated (25/page) is enough for the design's "updates without refresh"; required implementation, no question.

### R10: Cost of computing masked previews
Finding: Section 4 #1, CRITICAL, 8/10, ledger R1 accepted scope, reviewer: claude
Plan baseline: D4=A compute on request; batching unspecified.
Runtime evidence: extraction is per whole file today (extract.py); no segment-addressed reader exists.
Comparison grid:
| Choice | Current | A | B |
|---|---|---|---|
| R10 preview computation | per finding, unspecified | per request: group the page's findings by file, decrypt+extract each file once, mask all its findings; page size capped at 25; streaming reader stops at the last needed segment | per finding: decrypt+extract the file for each row |
| R1 previews | approved A | A | A |
Question D13:
D13 — How are masked previews computed without re-reading huge files for every row?
Project/branch/task: privacy-classifier on main; D4 chose compute-on-request previews and D2 allows multi-GB files.
ELI10: Each masked preview needs the original file decrypted and read again. A page of 25 rows from the same 2 GB file would read that file 25 times. Grouping the rows by file reads each file once per page, and the streaming reader can stop once it has passed the last finding it needs.
Stakes if we pick wrong: the Redacted Log and Preview pages take minutes to load on large files, or time out.
Recommendation: A because it keeps the no-storage guarantee from D4 while bounding work to one read per file per page.
Completeness: A=9/10, B=5/10
Pros / cons:
A) Group by file, cap the page (recommended): each preview request groups its findings by file, decrypts and reads each file once, and masks all that file's findings; pages hold at most 25 rows; the streaming reader stops after the last needed segment (human: ~1 day / CC: ~30 min).
  ✅ Work per page is bounded by the number of distinct files, not rows
  ✅ Keeps D4's promise that nothing derived from a value is stored
  ❌ A page touching 25 different large files is still slow; the UI needs a loading state
B) Per row: decrypt and read the file separately for each preview row (human: ~0.5 day / CC: ~10 min).
  ✅ Simplest code; each row is independent
  ✅ Easy to test row by row
  ❌ Pages repeat full-file reads, so large uploads make the Log and Preview pages unusable
Net: A bounds preview cost by files per page; B is simpler but scales with rows times file size.
Header: Preview cost
Options:
A) Group by file, cap page
Group findings by file; decrypt+read each file once per request; max 25 rows/page; reader stops after the last needed segment. Human ~1 day / CC ~30 min.
B) Per row
Decrypt and read the file separately for each row. Human ~0.5 day / CC ~10 min. Repeats full-file reads.

State: approved
Actual answer: A) Group by file, cap page (D13, user answer 2026-11-14)
Accepted scope: preview requests group findings by file, decrypt and read each file once per request, mask all its findings; max 25 rows per page; the streaming reader stops after the last needed segment; UI shows a loading state.
History: none

## Outside Voice (Codex, gpt-6-astra, completed)

CODEX SAYS (plan review — outside voice): 9 High findings — (1) D10 discards occurrence data D1/D4 need: findings table has no segment ids/offsets and merges repeats; (2) segment offsets are not reversible source locations (synthesized table text, decoded structured values, stripped HTML, combined DOCX runs) — format-specific source maps needed; (3) re-scanning can't prove redaction (same extractor misses same content; XLSX formulas, DOCX comments/tracked changes; partial/label styles need style-specific criteria) — define sanitized reconstruction vs modified original; (4) streaming doesn't bound memory (Pipeline.scan_document accumulates findings) and D13 still reads to EOF; need bounded batches and a segment index; (5) plaintext ingress via UploadFile temp files/proxy buffering; admission limits; (6) chunked AES-GCM needs an established streaming format (nonces, order, truncation); (7) worker lifecycle: claim expiry, fencing, crash recovery, atomic output publication, delete race, pause latency within a 2 GB file; (8) approval has no durable versioned snapshot (review_status not persisted); (9) the proxy becomes the auth boundary: binding, Host/Origin checks, CSRF. Recommendation: revise before implementation; prove one TXT upload→review→redact→download slice first.

Verification of outside finding 1: store.py:87-103 `findings` columns = id, asset_id, structural_path, entity, normalization_version, value_digest, key_id, detectors, internal_label, validation, first/last_seen_run_id; `sa.UniqueConstraint(*IDENTITY_COLUMNS, name="uq_findings_identity")`; store.py:436-446 upsert matches on asset+path+entity+digest. Confirmed: no offsets, repeats collapse. (confidence 9/10)

Required implementation recorded without a question (necessary to deliver already-approved behaviour):
- From #2 (D1): a per-format source map from segment offsets to source positions (DOCX run/paragraph, XLSX cell, CSV cell, JSON/XML value node, EML part); spans crossing fields are reported Not Redacted with a reason, never partially masked.
- From #4 (D2/D13): bounded batches end to end (detection, persistence and verification commit per batch); a per-file segment index (segment id → encrypted chunk number, no values) so previews seek instead of reading to EOF.
- From #5 (D6): request bodies stream straight into the encrypting writer (no plaintext temp files); admission check on declared size and free disk before accepting; abandoned partial uploads deleted.
- From #6 (D6): use an established streaming AEAD construction (header-authenticated, per-chunk nonce from file id + chunk index, final-chunk flag to detect truncation/reordering) rather than an ad hoc chunk format.
- From #7 (D7): claims with expiry and fencing tokens (reuse store.py lease/fence pattern), crash recovery to Failed with Retry, outputs written to a temp name and atomically renamed, delete/retention takes the scan lease first.
- From #9 (D5): proxy binds 127.0.0.1 only, rejects requests whose Host/Origin is not the local UI origin, and requires a CSRF header on mutating routes.

### O1 (reopens R7): Occurrence-level storage
Finding: Outside #1, High, 9/10 verified, store.py:87-103 + store.py:436-446, reviewer: codex (verified by claude)
Plan baseline: R7 approved D10=A — reuse Store tables; new tables only for scans, scan_files, redactions.
Runtime evidence: findings table has no segment id/offsets and collapses repeated values per asset+path+entity+digest.
Comparison grid:
| Choice | Current (D10=A) | A | B | C | D |
|---|---|---|---|---|---|
| O1 occurrence storage | none; findings deduped | add an `occurrences` table (scan_file, segment_id, start, end, entity, finding_id FK to findings, review_status, decision fields; no values) written by ScanService; findings table unchanged for folder scans and fingerprint identity | keep D10=A as approved (no offsets stored) | investigate: prototype both on one TXT file, ≤1 day, then return to this row | defer this change; D1/D4/D13 cannot be implemented until decided |
| D10 other parts (Store reuse for assets/findings) | approved | kept | kept | kept | kept |
Question D14:
D14 — Store every occurrence's exact location, so redaction and previews can work?
Project/branch/task: privacy-classifier on main; reopening D10 because Codex found, and I confirmed, that the findings table stores no locations.
ELI10: To mask a value you need exactly where it is: which segment and which characters. The existing findings table keeps one row per unique value per place and no character positions (store.py:87-103), so if a phone number appears 20 times we can't find all 20. My earlier recommendation for D10 missed this. A small extra table of occurrences (positions only, never values) fixes it while keeping the existing table for its current job.
Stakes if we pick wrong: redaction masks only the first copy of a value, or can't run at all, and the result counts are wrong.
Recommendation: A because redaction (D1), previews (D4) and the counts all need every occurrence's position, which the current table can't hold.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Apply: add an occurrences table (recommended): one row per occurrence with scan file, segment id, start and end offsets, entity, a link to the deduplicated finding, and its review decision; no values stored; folder scans keep using findings unchanged (human: ~2 days / CC: ~1 hr).
  ✅ Every copy of a value can be masked, previewed and counted exactly
  ✅ Review decisions attach to a precise occurrence, which approval (O4) needs
  ❌ One more table to migrate, index and include in retention deletes
B) Keep D10 as approved: no positions stored (human: ~0 / CC: ~0).
  ✅ No schema change beyond what D10 already approved
  ✅ Nothing new to delete under retention
  ❌ Redaction, previews and per-occurrence counts can't be built on it
C) Investigate first: prototype both approaches on one TXT upload, at most one day, then come back to this question (human: ~1 day / CC: ~1 hr).
  ✅ Evidence from a real file before committing to a schema
  ✅ Leaves D10's other parts unchanged meanwhile
  ❌ Delays D1, D4 and D13, which all depend on this answer
D) Defer this change only: leave the question open; redaction and previews stay blocked (human: ~0 / CC: ~0).
  ✅ No commitment now
  ✅ Other approved work (UI shell, catalog, worker) can proceed
  ❌ The core redact path stays unbuildable until this is decided
Net: A unblocks redaction with a values-free positions table; B keeps a table that can't support it; C and D delay the decision.
Header: Occurrences
Options:
A) Add occurrences table
One row per occurrence: scan file, segment id, start/end, entity, link to deduped finding, review decision; no values; folder scans unchanged. Human ~2 days / CC ~1 hr.
B) Keep D10 as approved
No positions stored; redaction, previews and exact counts can't be built.
C) Investigate first
Prototype both on one TXT upload, max 1 day, then return to this question.
D) Defer this change
Leave open; redaction and previews stay blocked.

State: approved
Actual answer: A) Add occurrences table (D14, user answer 2026-11-14)
Accepted scope: new `occurrences` table — one row per occurrence: scan file, segment id, start/end offsets, entity, FK to the deduplicated finding, review decision fields; no values; written by ScanService; findings table unchanged for folder scans; included in retention deletes. Supersedes the "no offsets" gap in R7; R7's other parts stand.
History: R7/D10=A approved earlier; reopened for concrete new risk (outside #1, verified).

### O2: What a redacted file is, and how "verified" is decided
Finding: Outside #3, High, 8/10, extract.py:422 (comprehensive-coverage exclusions per Codex) + D1 "verify by re-scan", reviewer: codex
Plan baseline: D1=A — writers mask stored offsets; verify by re-scanning each output.
Runtime evidence: extraction reads XLSX cached values and excludes some DOCX parts (comments, tracked changes) from coverage; a re-scan with the same extractor cannot see what the first pass missed.
Comparison grid:
| Choice | Current (D1) | A | B | C | D |
|---|---|---|---|---|---|
| O2 output model + verification | modified original; verify = re-scan | modified original with non-covered parts removed (DOCX comments, tracked changes, document properties; XLSX formulas replaced by values, hidden sheets/names cleared; EML non-text parts dropped), each removal listed in the report; verification = positional check that every approved occurrence now holds its masked form, plus re-scan, with style rules (partial: only permitted characters remain; label tokens excluded from detection) | keep D1 as approved (re-scan only) | investigate on one DOCX and one XLSX fixture, ≤1 day, then return | defer this change; redaction ships with re-scan-only verification unresolved |
Question D15:
D15 — What exactly is a "redacted file", and when do we call it verified?
Project/branch/task: privacy-classifier on main; D1 promised "verify by re-scan", and Codex showed why that isn't enough.
ELI10: If the scanner can't see inside Word comments or Excel formulas, it won't find a phone number hidden there, and re-scanning the redacted copy with the same scanner won't find it either. So "re-scanned, nothing remaining" could be false. Safer: strip the parts we can't scan, list what was stripped, and check each masked spot directly.
Stakes if we pick wrong: a file marked "verified clean" still contains a phone number in a comment or formula, and is shared outside the company.
Recommendation: A because it removes what the scanner can't see and checks every masked position directly, so "verified" means something.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Apply: strip unscanned parts, verify positions (recommended): redacted outputs drop parts outside extraction coverage (DOCX comments, tracked changes, properties; XLSX formulas become values, hidden sheets and names cleared; non-text email parts), every removal is listed in the report; verification checks each approved occurrence now holds its masked form, then re-scans, with style-specific rules (human: ~4 days / CC: ~2 hrs).
  ✅ "Verified" can't be fooled by content the scanner never read
  ✅ Users see exactly what was removed besides the masked values
  ❌ Outputs lose comments, formulas and tracked changes, which some teams need
B) Keep D1 as approved: modify the original and re-scan only (human: ~0 / CC: ~0).
  ✅ Outputs keep every comment, formula and revision
  ✅ No extra writer logic
  ❌ Sensitive data in unscanned parts survives while the report says nothing remains
C) Investigate first: test both approaches on one DOCX and one XLSX fixture, at most one day, then return here (human: ~1 day / CC: ~1 hr).
  ✅ Shows concretely what A would strip from real-shaped files
  ✅ Keeps D1 unchanged meanwhile
  ❌ Redaction writers for DOCX/XLSX wait on the answer
D) Defer this change only: leave verification as re-scan-only and unresolved (human: ~0 / CC: ~0).
  ✅ No extra work now
  ✅ TXT/CSV/JSON writers are unaffected
  ❌ DOCX/XLSX results may claim "nothing remaining" when that isn't known
Net: A makes "verified" trustworthy at the cost of stripping comments/formulas; B keeps documents intact but can report false cleanliness.
Header: Verification
Options:
A) Strip unscanned, verify spots
Outputs drop parts outside extraction coverage (DOCX comments/tracked changes/properties; XLSX formulas→values, hidden sheets/names; non-text email parts), listed in the report; verify each masked position, then re-scan with style rules. Human ~4 days / CC ~2 hrs.
B) Keep D1 as approved
Modify original; verify by re-scan only.
C) Investigate first
Test both on one DOCX and one XLSX fixture, max 1 day, then return.
D) Defer this change
Leave verification re-scan-only and unresolved.

State: approved
Actual answer: A) Strip unscanned, verify spots (D15, user answer 2026-11-14)
Accepted scope: redacted outputs remove parts outside extraction coverage (DOCX comments, tracked changes, document properties; XLSX formulas replaced by values, hidden sheets and defined names cleared; non-text email parts dropped), each removal listed in the report; verification = positional check that every approved occurrence holds its masked form, then re-scan; style rules: partial mask keeps only permitted characters, label tokens excluded from detection. Supersedes D1's "verify by re-scan" wording; D1's format scope stands.
History: none

### O3: How quickly pause and stop take effect inside a large file
Finding: Outside #7 (pause latency part), High, 8/10, ledger R4 "pause/stop are DB flags checked between files", reviewer: codex
Plan baseline: D7=A — flags checked between files.
Runtime evidence: with D2 allowing ~2 GB files, a between-files check can leave "Pausing…" for the whole file's extraction and inference [scale: unknown, minutes possible].
Comparison grid:
| Choice | Current (D7) | A | B | C | D |
|---|---|---|---|---|---|
| O3 pause/stop latency | between files only | flags also checked between batches inside a file; Pause finishes the current batch and stops; Resume restarts that file from its start after deleting its partial occurrences; Stop discards the in-flight file (marked Not Scanned); latency bounded to one batch | keep D7: between files only; UI shows "Pausing… finishing the current file (N% through)" | investigate batch timing on a large fixture, ≤1 day, then return | defer; between-files remains, no latency bound stated |
Question D16:
D16 — How fast must Pause and Stop take effect inside a very large file?
**Superseded 2026-11-21 by web K2 and K3** (docs/plans/2026-11-21-web-design-completion-plan.md): Pause and Stop finish the file in hand, as PRD S2 and S4 say; the worker keeps its lease by heartbeat meanwhile.
Project/branch/task: privacy-classifier on main; D7 checks pause/stop between files, and D2 allows files up to ~2 GB.
ELI10: Right now "Pause" waits until the current file is finished. For a 2 GB file that could be many minutes of "Pausing…". Checking between chunks of a file makes pause quick; the simplest safe resume is to restart that one file from the beginning and drop its half-done results, so nothing is counted twice.
Stakes if we pick wrong: users click Pause or Stop and nothing seems to happen for minutes, and assume the product is broken.
Recommendation: A because it bounds the wait to one chunk while keeping resume simple and duplicate-free.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Apply: check between chunks (recommended): pause and stop flags are also checked between batches inside a file; Pause stops after the current batch; Resume restarts that file from the beginning after deleting its partial occurrences; Stop drops the in-flight file and marks it Not Scanned; the wait is at most one batch (human: ~2 days / CC: ~1 hr).
  ✅ Pause and Stop respond within seconds, even on huge files
  ✅ Restarting the file avoids tricky mid-file resume and double counting
  ❌ A paused large file repeats its already-scanned part after Resume
B) Keep D7 as approved: check between files only; the UI shows how far through the current file it is (human: ~0.5 day / CC: ~15 min).
  ✅ Simplest worker loop; matches the design's "finishing the current file" copy
  ✅ No partial-file cleanup logic
  ❌ Pausing can take minutes on large files with no way to hurry it
C) Investigate first: measure batch timing on a large fixture, at most one day, then return here (human: ~1 day / CC: ~1 hr).
  ✅ Picks a batch size from real numbers
  ✅ Keeps D7 unchanged meanwhile
  ❌ The worker's control loop waits on the answer
D) Defer this change only: keep between-files checks with no latency bound stated (human: ~0 / CC: ~0).
  ✅ No extra work now
  ✅ Can revisit once large files are common
  ❌ The design's Pausing state has no promised end time
Net: A makes pause/stop fast at the cost of re-reading part of a large file on resume; B is simpler but can stall for minutes.
Header: Pause latency
Options:
A) Check between chunks
Flags checked between batches inside a file; Pause stops after current batch; Resume restarts that file from its start after deleting partial occurrences; Stop drops the in-flight file. Wait ≤ one batch. Human ~2 days / CC ~1 hr.
B) Keep D7 as approved
Check between files only; UI shows progress through the current file.
C) Investigate first
Measure batch timing on a large fixture, max 1 day, then return.
D) Defer this change
Keep between-files checks; no latency bound.

State: approved
Actual answer: A) Check between chunks (D16, user answer 2026-11-14)
Accepted scope: pause/stop flags also checked between batches inside a file; Pause stops after the current batch; Resume restarts that file from its start after deleting its partial occurrences; Stop drops the in-flight file and marks it Not Scanned; wait bounded to one batch. Amends D7's "between files" wording; D7's isolation design stands.
History: none

### O4: What "Approve and Run" commits to
Finding: Outside #8, High, 8/10, schema.py:70 `review_status: str = "pending"` (in-memory Finding only; not a column of store.py:87-103 findings), reviewer: codex
Plan baseline: design's approve checkbox + "Approve and Run"; no persisted approval defined.
Runtime evidence: review_status exists only on the in-memory Finding model; nothing records what was approved.
Comparison grid:
| Choice | Current | A | B | C | D |
|---|---|---|---|---|---|
| O4 approval record | none | immutable approval snapshot: scan id, plaintext SHA-256 of each source file (computed at upload), approved occurrence ids + decisions, detection config hash, style + options + per-type overrides, approver actor, time; Approve and Run executes exactly that snapshot; refused with "Preview again" if anything changed since; overlapping occurrences merged to the union span using the stricter style | approval is a flag on the scan; run uses whatever state exists at run time | investigate snapshot shape against the occurrences schema, ≤0.5 day, then return | defer; approve stays an unrecorded UI action |
Question D17:
D17 — What exactly does "Approve and Run" approve?
Project/branch/task: privacy-classifier on main; Redaction Preview's approval gates redaction, but nothing records what was approved.
ELI10: Someone ticks "I've checked these samples" and clicks Approve. If the settings or findings change after they looked (a re-scan, a style tweak in another tab), the run could redact something different from what they approved, and the report's "Approved by" would be misleading. Saving an exact snapshot of what they saw, and running only that, keeps the approval honest.
Stakes if we pick wrong: the audit trail says a person approved a redaction they never saw, which undermines the compliance evidence the product exists to provide.
Recommendation: A because the redaction run and the "Approved by" record then refer to the same, unchangeable set of decisions.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Apply: immutable approval snapshot (recommended): store the source file digests, approved occurrences and decisions, config hash, styles and overrides, approver and time; Approve and Run executes exactly that snapshot and refuses with "Preview again" if anything changed; overlapping findings merge into one span with the stricter style (human: ~3 days / CC: ~1.5 hrs).
  ✅ "Approved by" always matches exactly what was redacted
  ✅ Changes after preview can't slip into a run unnoticed
  ❌ Any change after preview forces the user to preview and approve again
B) Keep it simple: approval is a flag on the scan; the run uses whatever findings and settings exist when it starts (human: ~0.5 day / CC: ~15 min).
  ✅ Fast to build; no snapshot tables
  ✅ No "preview again" interruptions
  ❌ What was redacted can differ from what was approved, with no record of the difference
C) Investigate first: design the snapshot against the new occurrences table, at most half a day, then return here (human: ~0.5 day / CC: ~30 min).
  ✅ Fits the snapshot to the final schema
  ✅ No commitment yet
  ❌ The Preview screen's approve flow waits on the answer
D) Defer this change only: approval stays an unrecorded button click (human: ~0 / CC: ~0).
  ✅ No extra work now
  ✅ UI can be built with a placeholder
  ❌ No compliance evidence of who approved what
Net: A makes approval auditable and exact at the cost of re-approval after changes; B is quick but can redact something nobody approved.
Header: Approval
Options:
A) Immutable approval snapshot
Store file digests, approved occurrences and decisions, config hash, styles/overrides, approver, time; run exactly that; refuse with "Preview again" on change; overlaps merge to stricter style. Human ~3 days / CC ~1.5 hrs.
B) Approval flag only
Flag on the scan; run uses current state at start. Human ~0.5 day / CC ~15 min.
C) Investigate first
Design the snapshot against the occurrences table, max 0.5 day, then return.
D) Defer this change
Approval stays an unrecorded click.

State: approved
Actual answer: A) Immutable approval snapshot (D17, user answer 2026-11-14)
Accepted scope: approval snapshot table: scan id, plaintext SHA-256 per source file (computed at upload), approved occurrence ids + decisions, detection config hash, style + options + per-type overrides, approver actor, time; Approve and Run executes exactly that snapshot; refused with "Preview again" when anything changed since preview; overlapping occurrences merged to their union span using the stricter style.
History: none

### O5: Build order (outside recommendation: prove one slice first)
Finding: Outside recommendation line, reviewer: codex — "prove those through one TXT upload→review→redact→download slice before expanding formats and file sizes"; REALITY pr-count finding (one plan spans engine + UI).
Plan baseline: all approved scope built together; no sequencing decided.
Runtime evidence: none of the new modules exist; occurrences, approval, verification and storage format are all new and interdependent.
Comparison grid:
| Choice | Current | A | B | C | D |
|---|---|---|---|---|---|
| O5 build order | unspecified (one effort) | 3 waves, each its own PR: W1 = full vertical slice for TXT + CSV at today's 10 MB limits: all 7 screens wired, catalog, worker with per-file limits, occurrences, approval snapshot, encrypted storage + retention, proxy auth, TXT/CSV writers + verification, E2E flows; W2 = JSON/XML/LOG/EML/XLSX/DOCX writers with strip rules (D15); W3 = streaming extraction + raised limits with the golden contract (D11) | one effort, all approved scope together | investigate sequencing after W1 design spike, ≤0.5 day | defer the sequencing decision |
Question D18:
D18 — Build it all at once, or prove one complete slice first?
Project/branch/task: privacy-classifier on main; the approved scope now spans UI, worker, storage, redaction and streaming, all new.
ELI10: Almost everything here is new and depends on everything else: the occurrences table feeds redaction, which feeds verification, which feeds the results numbers. Building one thin path end to end first (plain text and CSV files, small sizes, every screen working) exposes design mistakes cheaply. Then add the harder formats, then the huge-file streaming.
Stakes if we pick wrong: weeks of parallel work on formats and streaming built on an occurrence or approval design that turns out wrong.
Recommendation: A because each wave ships something usable and the riskiest assumptions are tested on the simplest files first.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Apply: three waves (recommended): Wave 1 is a complete vertical slice for TXT and CSV at today's 10 MB limit (all 7 screens wired, catalog, worker, occurrences, approval snapshot, encrypted storage, proxy auth, redaction + verification, browser tests); Wave 2 adds JSON, XML, LOG, EML, XLSX and DOCX writers with the strip rules; Wave 3 adds streaming and the larger limits with the golden contract; one PR per wave (human: same total effort / CC: same total).
  ✅ The whole flow works for real users after Wave 1
  ✅ Occurrence, approval and verification designs are proven before the hard formats depend on them
  ❌ Large files and DOCX/XLSX redaction arrive later than in a single push; three PR reviews instead of one
B) Keep: build all approved scope as one effort and one PR (human: same total / CC: same total).
  ✅ One review and one release
  ✅ No interim limits to explain to users
  ❌ A wrong core design is discovered only after every format and streaming is built on it
C) Investigate first: spend up to half a day sketching W1's design, then return to this question (human: ~0.5 day / CC: ~30 min).
  ✅ Confirms the slice is truly independent before committing
  ✅ No commitment yet
  ❌ Delays the start of implementation
D) Defer this sequencing decision only (human: ~0 / CC: ~0).
  ✅ Nothing to decide now
  ✅ Can be settled at implementation time
  ❌ Leaves the PR count and review cost unknown
Net: A trades a later arrival of big files and Office formats for early proof of the core design; B ships everything at once with more risk.
Header: Build order
Options:
A) Three waves
W1 = TXT+CSV full vertical slice at 10 MB (all screens, worker, occurrences, approval, encrypted storage, proxy, redaction+verify, E2E); W2 = other text-format writers + strip rules; W3 = streaming + raised limits. One PR per wave.
B) All at once
Build all approved scope as one effort and one PR.
C) Investigate first
Sketch W1's design, max 0.5 day, then return.
D) Defer sequencing
Leave build order undecided.

State: approved
Actual answer: A) Three waves (D18, user answer 2026-11-14)
Accepted scope: one PR per wave. W1 = full vertical slice for TXT + CSV at today's 10 MB limits: all 7 screens wired, catalog, worker with per-file limits, occurrences, approval snapshot, encrypted storage + retention, proxy auth, TXT/CSV writers + verification, E2E flows. W2 = JSON/XML/LOG/EML/XLSX/DOCX writers with D15 strip rules. W3 = streaming extraction + raised limits with the D11 golden contract.
History: none

Outside-voice dispositions: #1 accepted D14=A; #2 required implementation (source maps); #3 accepted D15=A; #4 required implementation (bounded batches, segment index); #5 required implementation (no plaintext temp files, admission check); #6 required implementation (established streaming AEAD construction); #7 lifecycle parts required implementation, latency accepted D16=A; #8 accepted D17=A; #9 required implementation (proxy binding, Host/Origin, CSRF); recommendation accepted D18=A. Remaining disagreements: none.

## TODO decisions

Already approved, no question: TODOS.md entry for real browser login (D5 accepted scope). TODOS.md T-LARGE moves from deferred to scheduled in W3 (D2, D18).

### T1: PDF and image redaction follow-up
Finding: D1=A deferral — PDFs and images listed as Not Redacted; ocr.py returns text only (no word boxes); PDF redaction library licence unresolved (PyMuPDF AGPL), reviewer: claude
Plan baseline: D1=A excludes PDF/image redaction.
Runtime evidence: no redaction code; ocr.py has no bounding boxes.
Comparison grid:
| Choice | Current | A | B | C |
|---|---|---|---|---|
| T1 TODO | not recorded | add TODOS.md item (P1, after W2): true PDF text removal + image box redaction; needs OCR word boxes and a licence-cleared PDF library | skip, no TODO | build it now as part of this plan (reverses D1's exclusion) |
Question D19:
D19 — Record PDF and image redaction as a TODO?
Project/branch/task: privacy-classifier on main; D1 left PDFs and images unredacted and listed them as Not Redacted.
ELI10: Scanned KYC forms and PDFs are among the most sensitive files, but this plan reports them as "not redacted yet". Writing it down as a prioritised TODO, with what's blocking it, makes sure it isn't forgotten after Wave 2.
Stakes if we pick wrong: the gap is forgotten and users keep downloading "redacted" sets that silently exclude their PDFs (they are listed, but easy to overlook).
Recommendation: A because it keeps D1's scope while recording the blockers (OCR word boxes, PDF library licence) for the next planning round.
Completeness: A=8/10, B=4/10, C=10/10
Pros / cons:
A) Add to TODOS.md (recommended): P1 item after Wave 2: true PDF text removal and black boxes on images; blocked on OCR word coordinates and a licence-cleared PDF redaction library (human: ~5 min / CC: ~2 min to record).
  ✅ The most sensitive file types have a tracked, prioritised plan
  ✅ Records the licence question (PyMuPDF is AGPL) before anyone picks a library
  ❌ Users still get no PDF/image redaction until it's built
B) Skip: no TODO; rely on memory (human: ~0 / CC: ~0).
  ✅ Nothing to maintain
  ✅ TODOS.md stays short
  ❌ A known, high-impact gap has no owner or record
C) Build it now: add PDF and image redaction to this plan, reversing D1's exclusion (human: ~3 wks / CC: ~2–3 days extra).
  ✅ Closes the gap in this effort
  ✅ Matches the full design and IDP-CCE's features
  ❌ Needs OCR word boxes and a licence decision first; adds a fourth wave of risk
Net: A records the gap with its blockers; B forgets it; C reopens D1 at large cost.
Header: PDF/image TODO
Options:
A) Add to TODOS.md
P1 after W2: PDF text removal + image boxes; blocked on OCR word boxes and a licence-cleared PDF library.
B) Skip
No TODO recorded.
C) Build it now
Add PDF/image redaction to this plan, reversing D1's exclusion. Human ~3 wks / CC ~2–3 days extra.

State: approved
Actual answer: A) Add to TODOS.md (D19, user answer 2026-11-14)
Accepted scope: TODOS.md P1 item after W2 — true PDF text removal + image box redaction; blocked on OCR word boxes and a licence-cleared PDF redaction library. (TODOS.md edit happens at implementation; product code not touched by this review.)
History: none

### T2: Broad confidence tier
Finding: D9=A hides Broad until a looser tier is measured; tests/eval exists (eval baseline) but no lower-evidence tier is defined, reviewer: claude
Plan baseline: D9=A — Strict and Balanced only.
Runtime evidence: tests/test_eval_baseline.py and tests/eval/ exist; no measured lower-evidence tier.
Comparison grid:
| Choice | Current | A | B | C |
|---|---|---|---|---|
| T2 TODO | not recorded | add TODOS.md item (P3): define and measure a Broad tier on the eval corpus (recall/precision deltas vs Balanced) before showing it in the UI | skip, no TODO | build a Broad tier now (reverses D9) |
Question D20:
D20 — Record the missing "Broad" confidence level as a TODO?
Project/branch/task: privacy-classifier on main; D9 hid Broad until a looser level can be measured.
ELI10: The design offers three confidence levels; we ship two because there's no measured way to "catch more". A TODO says what has to be true (a measured gain on the eval set) before Broad comes back, so it isn't added later on guesswork.
Stakes if we pick wrong: someone later adds Broad as an arbitrary score cut-off, which CLAUDE.md forbids, or the design gap is forgotten.
Recommendation: A because it records the measurement bar Broad has to meet, at almost no cost.
Completeness: A=8/10, B=5/10, C=9/10
Pros / cons:
A) Add to TODOS.md (recommended): P3 item: define a Broad tier and measure its recall and precision against Balanced on the eval corpus before it appears in the UI (human: ~5 min / CC: ~2 min to record).
  ✅ Sets an evidence bar so Broad never ships as a guess
  ✅ Keeps the design's third option on the roadmap
  ❌ Users don't get a "catch more" option for now
B) Skip: no TODO (human: ~0 / CC: ~0).
  ✅ Nothing to maintain
  ✅ Two levels may be enough
  ❌ The design gap and its measurement rule are not recorded anywhere
C) Build it now: define and measure Broad in this plan, reversing D9 (human: ~1 wk / CC: ~1 day extra).
  ✅ Matches the design's three options
  ✅ Measured, so it respects CLAUDE.md
  ❌ Needs an eval corpus with known misses; adds work to an already large plan
Net: A records the bar cheaply; B forgets it; C does the measurement now at real cost.
Header: Broad TODO
Options:
A) Add to TODOS.md
P3: define a Broad tier and measure recall/precision vs Balanced on the eval corpus before showing it.
B) Skip
No TODO recorded.
C) Build it now
Define and measure Broad in this plan, reversing D9. Human ~1 wk / CC ~1 day extra.

State: approved
Actual answer: A) Add to TODOS.md (D20, user answer 2026-11-14)
Accepted scope: TODOS.md P3 item — define a Broad tier and measure recall/precision vs Balanced on the eval corpus before it appears in the UI.
History: none

Approval readiness: PASS — checked R1 (D4), R2 (D5), R3 (D6), R4 (D7), R5 (D8), R6 (D9), R7 (D10, partly superseded by O1/D14), R8 (D11), R9 (D12), R10 (D13), O1 (D14), O2 (D15), O3 (D16), O4 (D17), O5 (D18), T1 (D19), T2 (D20); scope D1, D2, D3. Regression contract carried: D11. No pending records.

Dispositions (Section 4): #1 accepted D13=A; #2 required proof of D6+D2 (chunked streaming AES-GCM, test with a file larger than the chunk size); #3 required implementation (index for per-scan GROUP BY); #4 required implementation (2 s polling, paginated files table).

## Working plan (as approved)

Build in three waves, one PR each (D18):
- **W1 — TXT + CSV vertical slice at today's limits (10 MB/file):** React + Vite + TypeScript app in `web/` using the Data Safeguard design-system components (Button, Badge, Switch, Tabs, Select, Dialog, StatCard, Table) and the 7 new components; all 7 screens wired to the API; local proxy injects X-API-Key, binds 127.0.0.1, checks Host/Origin, requires a CSRF header (D5 + outside #9); `GET /v1/catalog` (D8) and `GET /v1/limits`; ScanService + worker process with per-file child limits, claims/fencing/crash recovery, pause/stop between batches (D3, D7, D16); persistence through Store + new `scans`, `scan_files`, `occurrences`, `redactions`, `approvals` tables in one migration (D10, D14, D17); encrypted storage with retention using an established streaming AEAD construction, no plaintext temp files (D6, outside #5/#6); Strict/Balanced (D9); masked previews computed on request, grouped by file, 25 rows/page (D4, D13); TXT/CSV redaction writers with all 4 styles and positional verification + re-scan (D1, D15); results reconciliation; Vitest + RTL + 3 Playwright flows (D12).
- **W2 — remaining text formats:** JSON/XML/LOG/EML/XLSX/DOCX writers with per-format source maps and strip rules (D1, D15, outside #2).
- **W3 — streaming + raised limits:** streaming extraction with bounded batches and a segment index, golden equivalence contract (D2, D11, outside #4).

## NOT in scope
- PDF and image redaction — deferred to TODO (D19); listed as Not Redacted with a reason.
- Real browser login / per-person sessions — deferred (D5); proxy + per-person key file only.
- Broad confidence level — hidden until measured (D9, D20).
- CI and image build — still TODOS.md T-CI (no CI exists; repo now has an origin remote).
- Sources/connectors UI, Overview dashboard — not in the reviewed canvas (MWm3LUbMM6vQjXi44enSc2).

## What already exists
- Detection: `Pipeline.scan` / `scan_document` (pipeline.py:66, :89), detectors, identifiers, policy mapping — reused unchanged.
- Run persistence: Store sources/assets/findings/runs, leases, heartbeat, fencing (store.py:40-117, :268-371) — reused for files, findings and the lease/fence pattern (D10, outside #7).
- Masked locators and keyed fingerprints (connectors/base.py:53, schema.py:73) — reused; no raw values stored.
- Policy entities and frameworks (policy.py:17, :56) — source of the catalog (D8).
- API auth (api.py:22-40) and private response headers (api.py:65-71) — reused behind the proxy.
- Rebuilt rather than reused: the run loop (D3 chose a separate ScanService over plugging into jobs.run_job); recorded trade-off: two engines share Store but not orchestration.

## Failure modes
| Path | Realistic failure | Handling | Test | User sees |
|---|---|---|---|---|
| Upload | disk full / client disconnect mid-upload | admission check; partial encrypted file deleted | test_storage | clear error with fix |
| Worker | child exceeds time/memory | file Failed `file_too_complex`, scan continues | test_scan_service | Failed + fix |
| Worker | worker process dies | stale lease → scan Failed with Retry | test_scan_service | Failed + Retry |
| Storage | key file missing/wrong | API and worker refuse to start | test_storage | startup error |
| Redaction | span crosses fields / writer error | Not Redacted with reason | test_redact | listed with reason |
| Verification | masked position not as expected | file marked not verified, not "redacted" | test_redact | warning badge |
| Approval | findings/config changed after preview | run refused, "Preview again" | test_api_ui + E2E | clear message |
| Preview | large file, many rows | grouped reads, 25-row cap, loading state | test_api_ui | loading state |
Critical gaps (no test, no handling, silent): 0.

## Worktree parallelization strategy
| Step | Modules touched | Depends on |
|------|----------------|------------|
| S1 API contract (OpenAPI types for W1 routes) | src/pii_app/ (api schemas), web/src/api | — |
| S2 Store migration + ScanService + worker | src/pii_app/, migrations/ | S1 |
| S3 Encrypted storage + retention | src/pii_app/ (storage) | — |
| S4 TXT/CSV redaction + verification | src/pii_app/ (redact) | S2 (occurrences) |
| S5 Web shell + DS port + 7 components | web/ | — |
| S6 Screens wired to API | web/ | S1, S5 |
| S7 E2E | web/e2e | S2, S3, S4, S6 |
Parallel lanes: Lane A: S1 → S2 → S4 (backend core). Lane B: S3 (independent backend module). Lane C: S5 → S6 (frontend). Then S7.
Execution order: launch A + B + C; merge B before S4 lands; S6 starts after S1 merges; S7 last.
Conflict flags: A and B both touch src/pii_app/ — keep storage in its own module; api.py edits only in Lane A.

## Implementation Tasks
Synthesized from this review's findings. Each task derives from a specific finding above. Ratios assumed: features ~30x, tests ~50x, architecture ~5x.

- [x] **T1 (P1, human: ~1d / CC: ~30min)** — api — Define W1 API contract and `/v1/catalog`, `/v1/limits` (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: Section 1 #5 (D8); P3 limits finding
  - Files: src/pii_app/api.py, src/pii_app/catalog.py (new), tests/test_api_ui.py
  - Verify: pytest tests/test_api_ui.py -k "catalog or limits"
- [x] **T2 (P1, human: ~2d / CC: ~1h)** — store — Migration for scans, scan_files, occurrences, redactions, approvals (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: Section 2 #1 (D10), Outside #1 (D14), Outside #8 (D17)
  - Files: src/pii_app/store.py, src/pii_app/migrations/versions/
  - Verify: pytest tests/test_store.py
- [x] **T3 (P1, human: ~1wk / CC: ~half day)** — scanning — ScanService + worker with per-file child limits, claims/fencing, crash recovery, pause/stop between batches (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: Section 1 #4 (D7), Outside #7 (D16)
  - Files: src/pii_app/scans.py (new), src/pii_app/worker.py (new), src/pii_app/api.py
  - Verify: pytest tests/test_scan_service.py
- [x] **T4 (P1, human: ~3d / CC: ~1h)** — storage — Encrypted per-scan storage (established streaming AEAD), retention sweep, no plaintext temp files, admission check (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: Section 1 #3 (D6), Outside #5, #6
  - Files: src/pii_app/storage.py (new), src/pii_app/api.py, pyproject.toml (cryptography)
  - Verify: pytest tests/test_storage.py
- [x] **T5 (P1, human: ~2d / CC: ~45min)** — redaction — TXT/CSV writers, 4 styles, positional verification + re-scan (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: SC1 (D1), Outside #3 (D15)
  - Files: src/pii_app/redact.py (new), tests/test_redact.py
  - Verify: pytest tests/test_redact.py
- [x] **T6 (P1, human: ~2d / CC: ~45min)** — previews/approval — compute-on-request masked previews grouped by file; approval snapshot enforcement (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: Section 1 #1 (D4), Section 4 #1 (D13), Outside #8 (D17)
  - Files: src/pii_app/api.py, src/pii_app/scans.py
  - Verify: pytest tests/test_api_ui.py -k "preview or approval or raw_value"
- [x] **T7 (P1, human: ~0.5d / CC: ~15min)** — proxy — local proxy injecting X-API-Key, 127.0.0.1 bind, Host/Origin checks, CSRF header (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: Section 1 #2 (D5), Outside #9
  - Files: web/vite.config.ts, scripts/start-local (new)
  - Verify: Playwright bundle-has-no-key check; pytest CSRF test
- [x] **T8 (P1, human: ~1wk / CC: ~half day)** — web — Vite app, design-system port, AppShell + rail, 7 new components, 7 screens wired (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: original plan; Section 2 #4 (error-code → fix table); Section 1 #6/#7 (confidence levels, label text)
  - Files: web/
  - Verify: npm test (Vitest)
- [x] **T9 (P1, human: ~2d / CC: ~1h)** — e2e — Playwright: upload→start; pause/resume/stop; preview→approve→download (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: Section 3 (D12)
  - Files: web/e2e/
  - Verify: npx playwright test
- [x] **T10 (P2, W2, human: ~1wk / CC: ~half day)** — redaction — JSON/XML/LOG/EML/XLSX/DOCX writers with source maps and strip rules (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: SC1 (D1), Outside #2, #3 (D15)
  - Files: src/pii_app/redact.py, tests/test_redact.py
  - Verify: pytest tests/test_redact.py
- [x] **T11 (P2, W3, human: ~3wk / CC: ~2d)** — extraction — Streaming extraction with bounded batches and segment index; raise limits (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: SC2 (D2), Outside #4
  - Files: src/pii_app/extract.py, src/pii_app/pipeline.py, src/pii_app/settings.py
  - Verify: pytest tests/test_streaming_extract.py
- [x] **T12 (P2, W3, human: ~2d / CC: ~45min)** — tests — Golden equivalence contract + chunk-edge tests (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: Section 2 #3 (D11)
  - Files: tests/test_streaming_extract.py, tests/golden/
  - Verify: pytest tests/test_streaming_extract.py
- [x] **T13 (P3, human: ~10min / CC: ~2min)** — docs — TODOS.md: real login (D5), PDF/image redaction P1 (D19), Broad tier P3 (D20); move T-LARGE to scheduled W3 (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: TODO decisions
  - Files: TODOS.md
  - Verify: manual read

## Unresolved decisions
None.

## Completion summary
- Step 0: Scope Challenge — scope accepted as-is (D2 expanded scope)
- Reality rows: 7/7 applicable rows emitted, 0 unverified premises
- Architecture Review: 7 issues found
- Code Quality Review: 4 issues found
- Test Review: diagram produced, 29 gaps identified
- Performance Review: 4 issues found
- NOT in scope: written
- What already exists: written
- TODOS.md updates: 2 items proposed to user (both accepted), plus 1 already approved via D5
- Failure modes: 0 critical gaps flagged
- Unresolved decisions: 0 in this review
- Outside voice: codex (gpt-6-astra), completed — 9 High findings, all dispositioned
- Parallelization: 3 lanes, 3 parallel / 1 sequential (E2E last)
- Lake Score: 7/14

## Design Review (plan-design-review, 2026-11-14)

Target: this plan against canvas https://claude.ai/artifact/MWm3LUbMM6vQjXi44enSc2 and the Data Safeguard UCM Design System. No DESIGN.md; the design-system artifact is the token source. Mockups: 0 of 6 requested generated (OpenAI 429 rate limit); review text-only. Outside voices: Codex (completed, hard rejection #7 stacked cards) + Claude subagent (12 findings).

### Approved design decisions
- **1A Redaction timing (approved):** two explicit phases. Redaction Style's primary button is "Start Detection". Results before approval shows Detected with every finding Awaiting Approval and Redacted = 0. Preview's button is "Approve and Redact". After the run, Results shows Redacted (verified), Not Redacted and Awaiting Approval. Canvas copy "Start Scan" / "Approve and Run" and its pre-approval "11,902 redacted" headline must change.
- **1B Upload truth (approved):** limits and accepted types come from GET /v1/limits; each file row carries a capability badge — "Scan and redact", "Scan only: redaction for this type isn't available yet", or rejected before upload "Too large: max 10 MB"; the Added Files summary states "N of M files can be redacted in this release". The canvas's "2 GB per file, 20 GB per upload" copy is removed.
- **1C Coverage vs findings (approved):** Scan Results shows a File Coverage row (Scanned / Not Scanned / Failed, each with count and reason) above the finding tiles; findings keep detected = redacted + not redacted + awaiting; the scan badge reads "Completed with exceptions" when any file was not scanned; each file row carries two badges — Coverage and Redaction outcome (with reason code from the shared error-code → fix table).

Not reopened: Codex suggested restructuring navigation around Scans; the 108 px rail with seven items was specified in the user's original brief, so it stays.

- **2A Zero findings (approved):** neutral empty state on Results — grey info icon, heading "No findings at <level> in N scanned files", body "This doesn't mean the files are free of personal data. Detection can miss values, and N files weren't scanned.", list of unscanned files, actions "Scan Again with Strict Off" and "Download Report"; success colour is never used for zero findings.
- **2B System down (approved):** AppShell status banner (role="status") below the page header. API unreachable: "Can't reach the scanning service. Your scans are safe; we'll reconnect automatically." + Retry Now. Worker offline: "Scans are waiting: the scan worker isn't running. Start it, then this updates." (command shown is the plan's entrypoint, `python -m pii_app.worker` — corrected from the question's placeholder). Queued scans show "Waiting for a worker" after 30 s with no worker heartbeat. Pages keep their last data, greyed, while offline.
- **2C State table (approved):**

```
FEATURE               | LOADING                         | EMPTY                                   | ERROR                                    | SUCCESS                     | PARTIAL
----------------------|---------------------------------|-----------------------------------------|------------------------------------------|-----------------------------|------------------------------------------
Upload list           | row with progress bar + %       | drop area only; Continue disabled       | row: reason + fix + Retry (interrupted); | row "Uploaded" + capability | some uploading: Continue enabled, note
                      |                                 |                                         | rejected row stays with fix              | badge (1B)                  | "N uploads still running"
Configure catalog     | Skeleton group rows             | n/a (catalog always has types)          | inline "Couldn't load data types. Retry" | groups + switches           | n/a
Style live example    | Skeleton sentence               | n/a                                     | inline error + Retry                     | before/after from catalog   | n/a
Scan progress         | Skeleton card                   | n/a                                     | banner (2B) or "Couldn't load this scan" | live counters               | Completed with exceptions (1C)
Running Scans list    | Skeleton table rows             | EmptyState "No active scans" + New Scan | inline error + Retry                     | table                       | n/a
Results               | Skeleton tiles + rows           | zero-findings state (2A)                | inline error + Retry                     | tiles + tables              | coverage row shows Not Scanned (1C)
Preview rows (25/pg)  | Skeleton rows; previous page    | "No findings in this file"              | per-row "Preview unavailable: <reason>"  | masked before/after         | "Showing 1–25 of N"
                      | stays visible                   |                                         |                                          |                             |
Approve and Redact    | button "Saving approval…"       | n/a                                     | stale snapshot (see 3D) / inline error   | moves to Results            | "Redacting… N of M files", per-file status
Downloads             | per-file "Preparing"            | "No redacted files yet"                 | per-file reason + fix                    | per-file "Ready"            | per-file Ready / Not redacted / Expired
```
Loading never uses a whole-page spinner; errors always state the fix; empty states have one primary action.
- **2D Retention UI (approved):** Results and Preview show "Files are kept until <date>, then deleted"; after expiry counts stay and previews/downloads show "Expired: files were deleted on <date>"; Results has a destructive "Delete Scan Files Now" button opening a confirm Dialog ("Delete the N uploaded files and their redacted copies now? Counts and the report stay. This can't be undone."); the deletion is recorded in the scan's Activity timeline.

- **3A Pause/Resume/Stop copy (approved):** Pausing banner "Pausing: finishing the current batch (a few seconds)"; Paused banner "Resume will restart <file> from the beginning; its partial results are discarded"; Stop dialog adds "<file> will be marked Not Scanned. N completed files keep their results."; Files Done and Findings So Far count completed files only (never decrease); the in-flight file shows its own "in progress" count in the Now Scanning row.
- **3B Removals before approval (approved):** Redaction Preview shows a per-file "Will also be removed" panel (e.g. "3 comments, 12 tracked changes, document properties"; "4 formulas become values, 1 hidden sheet"); the approve checkbox text ends "…and remove the parts listed"; the list is part of the approval snapshot (D17); Wave 1 TXT/CSV files show "Nothing else is removed".
- **3C Finding review (approved):** Redaction Preview has a "Decisions" table — one row per data type with count and a Select: Redact (default) / Keep (becomes Not Redacted, reason "Kept by reviewer") / Change Style; any single finding row can be set to Keep with a required reason; approval applies Redact to every still-undecided finding; the confirmation states "N findings will be redacted, M kept"; decisions are stored on occurrences (D14) and captured in the approval snapshot (D17).
- **3D Stale approval and redaction run (approved):** a stale snapshot opens a Dialog "Something changed since you opened this preview" listing what changed (findings re-scanned / style or settings edited / source file changed) with "Preview Again"; decisions are kept wherever the same occurrence still exists, others return to undecided and the dialog states how many; after approval the button shows "Saving approval…", then Results shows "Redacting… N of M files" with per-file status; downloads unlock per file as each finishes.

Journey storyboard (records the approved flow):
```
STEP | USER DOES                          | USER FEELS                    | PLAN SPECIFIES?
-----|------------------------------------|-------------------------------|------------------------------------------
1    | Drops files on Upload              | "Will this handle my files?"  | yes — per-file capability badges (1B)
2    | Picks pack + data types            | in control                    | yes — catalog, Strict/Balanced (canvas + D8/D9)
3    | Picks redaction style              | confident in the output       | yes — live example (canvas); labels from catalog (7B)
4    | Starts Detection                   | "nothing changes yet"         | yes — two phases (1A)
5    | Watches, pauses, stops             | reassured, never alarmed      | yes — honest copy, rising counters (3A); system banner (2B)
6    | Reads Results                      | knows exactly what's covered  | yes — coverage row + findings (1C); zero state (2A)
7    | Reviews and decides in Preview     | precise, not rushed           | yes — Decisions table (3C), removals listed (3B)
8    | Approves and Redacts               | committed, sees progress      | yes — stale dialog + run progress (3D)
9    | Downloads; files expire later      | trusts the record             | yes — per-file downloads, deadline + delete (2D)
```
5-second: one obvious next step per screen. 5-minute: no surprises between Upload and Results. 5-year: approval snapshot + activity timeline give a defensible audit record.

- **4A Flatten stacked cards (approved):** Configure category groups are sections (heading row: chip, name, "N of M on", All switch; hairline divider), type rows are plain rows separated by hairlines, not bordered boxes; confidence is a 2-option segmented control (Strict / Balanced) with one hint line; Scan in Progress shows percent, bar and the four counters as one row of figures inside a single card (no nested StatCards); style picker cards and the upload drop area stay (each is itself the control).

- **5A Tokens and badge map (approved):** CSS variables beside the design system's tokens.css: `--cat-pi`, `--cat-phi`, `--cat-pfi`, `--cat-sens`, `--cat-oid`, `--cat-cred` (fill + text-safe shade, ordered by lightness as in the canvas) and `--res-redacted`, `--res-awaiting` (hatched), `--res-not` (dashed). One state → Badge variant + Lucide icon table: Verified → success + shield-check; Redacted, not verified → warning + triangle-alert, excluded from the Redacted count (counted under Not Redacted, reason "Redacted copy failed verification"); Not redacted → secondary + circle-minus with reason text; Scan and redact → info; Scan only → outline; Too large → destructive; Download Ready → success; Download Expired → secondary. Scan states keep the canvas StateBadge mapping.

- **6A Accessibility for new states (approved):** one polite live region per page announces state changes only ("Scan paused", "Redaction finished: 56 of 58 files redacted") and progress at most every 10 percentage points; the system banner (2B) uses role="status", inline errors use role="alert"; Stop, Stale-approval and Delete dialogs trap focus, close on Escape and return focus to their trigger (wrapping the visual-only design-system Dialog); Decisions-table Selects and Keep actions are Tab-reachable with visible labels; skeleton rows carry aria-busy plus a visually hidden "Loading"; every screen works at 200% zoom with horizontal scroll only inside tables. Existing canvas rules stand (44 px targets, visible focus, real labels, rail stacks under 768 px, tables scroll inside cards).

- **7A Confidence copy (approved):** segmented control options read "Balanced (recommended): flags everything the scanner finds. You'll review more." and "Strict: only flags findings confirmed by a checksum or a nearby label. Fewer to review, but some personal data may be missed."; Broad is not shown. Note: 2A's action "Scan Again with Strict Off" means re-scan at Balanced. Refined 2026-11-20 (/review of PR #8): in Strict mode a place without evidence is also flagged when the same value is confirmed elsewhere in the file (worker.StrictEvidence), so every place a redacted value appears is offered for a decision; the approved copy stays as written.
- **7B Examples from the catalog (approved):** the Redaction Style live example and style-card samples are built from /v1/catalog entries (entity label + masked example), e.g. Label → "[PERSON], phone [PHONE NUMBER]"; Title/UPPER case follows the catalog plain name; the canvas's "[FIRST NAME] [LAST NAME]" example is replaced.
- **7C Packs and policies (approved):** packs and saved policies are radio choices (not tabs); choosing one replaces the whole selection ("Replaces your current selection" + Undo when there are unsaved changes); after any switch change the choice shows "<Pack> · Modified" with "Reset to Pack"; Configuration Used and the report show "<Pack> (modified: N types off/on)".

Pass 7 Unresolved decisions: 3 raised (7A, 7B, 7C), 3 resolved, 0 deferred.

Pass 6 Responsive & Accessibility: 7/10 → 9/10 (remaining: tablet layout of the side-by-side Preview panes — they stack below 1024 px per canvas grid; verify in /design-review).

Pass 5 Design System: 6/10 → 9/10 (all new colours and states mapped to design-system tokens and components; remaining: upstreaming the tokens into the design system).

Pass 4 AI Slop (OPERATE): 6/10 → 9/10. Hard rejection #7 resolved by 4A. Litmus: brand in first screen — YES (rail lockup "AI Data Discovery"); one visual anchor — YES; scannable by headings — YES after 1A labels; one job per section — YES after 4A; cards necessary — YES (only interactive cards remain); motion improves hierarchy — NO (none specified; acceptable for OPERATE); premium without shadows — YES.

Pass 3 User Journey: 5/10 → 9/10 (every step specified; remaining: emotional tone of the expired/deleted state is copy-only, verify in /design-review).

Pass 2 Interaction States: 3/10 → 9/10 (every feature has a specified loading/empty/error/success/partial state; remaining: approval stale-state detail decided in Pass 3).

Pass 1 Information Architecture: 5/10 → 9/10 (sequence and per-screen truth defined; remaining: brand lockup placement inherits the canvas rail logo).

### Design NOT in scope
- Mockups: none approved (0 of 6 generated; OpenAI 429). The canvas remains the visual reference and must be updated to the decisions above.
- Navigation restructure around Scans (Codex) — not reopened; the user's brief specified the 7-item rail.
- Broad confidence option — hidden per eng D9; TODO from eng D20.
- PDF/image redaction UI beyond "Scan only" badges and Not Redacted reasons — deferred per eng D1/D19.
- Upstreaming new tokens/components to the design system — TODO (approved).

### What already exists (design)
- Canvas MWm3LUbMM6vQjXi44enSc2: 7 screens, scan-state variants, StateBadge, FileRow stage chips, CountTile split bar, StylePickerCard, Stop dialog, Running Scans empty state.
- Data Safeguard UCM Design System: tokens.css, Button, Badge, Switch, Tabs, Select, Dialog (visual-only), StatCard, Table, EmptyState, Skeleton, Lucide icons.

### Design TODOS.md updates
- Approved (A): P3 after Wave 1 — upstream `--cat-*`/`--res-*` tokens, the state→badge map and the 7 new components into the Data Safeguard UCM Design System artifact.

## Design Implementation Tasks
Synthesized from this review's findings. Ratios assumed: features ~30x, design/spec ~10x.

- [x] **DT1 (P1, human: ~1d / CC: ~1h)** — canvas — Update the canvas to the approved decisions (1A labels, 1B badges, 1C coverage row, 2A zero state, 2B banner, 2D retention/delete, 3A copy, 3B removals panel, 3C Decisions table, 3D stale dialog + run, 4A flattened sections, 7A–7C) (superseded, not done as written: the 2026-11-27 UI redesign replaced this canvas with look C, docs/designs/ui-redesign-p0/; ticked 2026-11-28)
  - Surfaced by: Design passes 1–7
  - Files: canvas https://claude.ai/artifact/MWm3LUbMM6vQjXi44enSc2
  - Verify: every approved decision visible on its screen
- [x] **DT2 (P1, human: ~2h / CC: ~15min)** — web/tokens — Add `--cat-*`/`--res-*` CSS variables and the single state→Badge+icon map (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: 5A
  - Files: web/src/styles/tokens.css, web/src/components/StatusBadge.tsx
  - Verify: Vitest table test over every state
- [x] **DT3 (P1, human: ~1d / CC: ~45min)** — web+api — Decisions table with per-type Redact/Keep/Change Style and per-finding Keep with reason; persisted on occurrences, captured in the snapshot (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: 3C
  - Files: web/src/pages/Preview/, src/pii_app/api.py, src/pii_app/scans.py
  - Verify: pytest decision endpoints; Playwright flow 3 extended with a Keep
- [x] **DT4 (P1, human: ~4h / CC: ~20min)** — web — Results coverage row, "Completed with exceptions", per-file Coverage + Outcome badges, zero-findings state (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: 1C, 2A
  - Files: web/src/pages/Results/
  - Verify: Vitest render tests incl. zero findings never uses success colour
- [x] **DT5 (P1, human: ~4h / CC: ~20min)** — web — Upload capability badges and limits from /v1/limits; "N of M files can be redacted" (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: 1B
  - Files: web/src/pages/Upload/
  - Verify: Vitest; Playwright flow 1 asserts badges
- [x] **DT6 (P1, human: ~4h / CC: ~20min)** — web — AppShell status banner, Queued "Waiting for a worker", live region, dialog focus trap wrapper (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: 2B, 6A
  - Files: web/src/components/AppShell/, web/src/components/a11y/
  - Verify: Playwright: API stopped → banner; keyboard-only dialog test
- [x] **DT7 (P1, human: ~4h / CC: ~20min)** — web+api — Stale-approval dialog naming the change, decision carry-over, "Redacting… N of M" run state, per-file downloads, removals panel (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: 3B, 3D
  - Files: web/src/pages/Preview/, web/src/pages/Results/, src/pii_app/api.py
  - Verify: pytest stale snapshot; Playwright flow 3
- [x] **DT8 (P1, human: ~3h / CC: ~15min)** — web+api — Retention deadline, expired state and "Delete Scan Files Now" with confirm (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: 2D
  - Files: web/src/pages/Results/, src/pii_app/api.py
  - Verify: pytest delete route; Vitest expired state
- [x] **DT9 (P2, human: ~3h / CC: ~15min)** — web — Configure: flattened sections, Strict/Balanced copy, packs/policies as radio choices with Modified + Reset; Scan in Progress counters only rise and honest pause/stop copy; Style examples from catalog (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: 3A, 4A, 7A, 7B, 7C
  - Files: web/src/pages/Configure/, web/src/pages/ScanProgress/, web/src/pages/RedactionStyle/
  - Verify: Vitest; Playwright flow 2
- [x] **DT10 (P3, human: ~10min / CC: ~2min)** — docs — TODOS.md: upstream tokens, badge map and components to the design system (done: the TODOS.md entry exists; the hand-off itself stays open there; ticked 2026-11-28)
  - Surfaced by: Design TODO decision
  - Files: TODOS.md
  - Verify: manual read

## Design Review Completion Summary
```
  +====================================================================+
  |         DESIGN PLAN REVIEW — COMPLETION SUMMARY                    |
  +====================================================================+
  | System Audit         | no DESIGN.md; DS artifact used; UI scope: 7 screens |
  | Step 0               | 6/10 initial impression; focus: all 7 passes |
  | Pass 1  (Info Arch)  | 5/10 → 9/10 after fixes                    |
  | Pass 2  (States)     | 3/10 → 9/10 after fixes                    |
  | Pass 3  (Journey)    | 5/10 → 9/10 after fixes                    |
  | Pass 4  (AI Slop)    | 6/10 → 9/10 after fixes                    |
  | Pass 5  (Design Sys) | 6/10 → 9/10 after fixes                    |
  | Pass 6  (Responsive) | 7/10 → 9/10 after fixes                    |
  | Pass 7  (Decisions)  | 3 resolved, 0 deferred                     |
  +--------------------------------------------------------------------+
  | NOT in scope         | written (5 items)                           |
  | What already exists  | written                                     |
  | TODOS.md updates     | 1 item proposed (accepted)                  |
  | Approved Mockups     | 0 generated, 0 approved (429 rate limit)    |
  | Decisions made       | 17 added to plan (+1 TODO)                  |
  | Decisions deferred   | 0                                           |
  | Overall design score | 3/10 → 9/10                                 |
  +====================================================================+
```
Plan is design-complete. Run /design-review after implementation for visual QA.

### Unresolved Decisions
None.

## Eng Re-review after design (plan-eng-review run 2, 2026-11-14)

Target (fixed): this plan file, scoped to the engineering impact of the approved design decisions (1A–7C, DT1–DT10). D1–D20 stand unless reopened with new evidence.

### Scope Challenge A — assessment
What already solves sub-problems: occurrences table with decision fields (D14), approval snapshot (D17), worker claims/fencing/heartbeat pattern (store.py:48-54 `leases` with `heartbeat_ms`, store.py:337 `heartbeat`), catalog endpoint (D8), limits endpoint (D2/1B), scan_files stage/progress/error (D10), retention sweep (D6).
New engineering surface from the design: (a) per-type review decisions that must also govern occurrences found later; (b) stable occurrence identity for carry-over across re-scans; (c) stale-snapshot diff by dimension; (d) redaction run as worker work with per-file status; (e) removal inventory per file captured in the snapshot (3B; W1 TXT/CSV = empty); (f) worker liveness visible to the API when idle (2B) — `leases` rows are per source and only heartbeat during runs, so they cannot show an idle worker; (g) delete-now action and its interaction with running work; (h) per-file redaction capability derived from the writer registry (1B); (i) coverage status + reason codes per file (1C) and "redacted, not verified" counted as Not Redacted (5A) — changes reconciliation tests; (j) pack provenance (7C) in config and report; (k) retention deadline column (2D).
Complexity (estimated): changed/new files ≈ 12 (api.py, scans.py, worker.py, store.py + migration, redact.py, catalog.py, web Upload/Configure/ScanProgress/Results/Preview/AppShell); new tables/services ≥ 3. Gate trips.

REALITY: premise-table pass delta premises verified; unverified=0 src/pii_app/store.py:48-54
REALITY: already-done pass no implementation exists for any DT task at HEAD 9dc3fd6 9dc3fd6
REALITY: surface-check pass new routes are proposals; existing route set unchanged src/pii_app/api.py:105
REALITY: binding-decisions pass D1–D20 and design 1A–7C recorded above bind this run; none contradicted TODOS.md:1
REALITY: numbers pass no new numeric claims beyond design copy (30 s heartbeat window, 10% announce step) [estimated] src/pii_app/store.py:337
REALITY: deferred-asks pass no linked issue; design TODO recorded TODOS.md:1
REALITY: pr-count pass delta folds into the approved waves (D18); no new PR TODOS.md:1

### Scope record (run 2)
feature answers: none proposed (no cuts; 3B removal inventory is naturally W2-only since W1 TXT/CSV removes nothing); structure: D21=A "Original arrangement" (new tables `workers`, `redaction_runs`, `redaction_files`, `type_decisions`; RedactionService beside ScanService; against recommendation B); accepted scope: approved design decisions 1A–7C and DT1–DT10 on that arrangement; pending remedies: D22 per-type decision semantics, D23 delete while work is running, test additions.
Scope Challenge result (run 2): scope accepted as-is.

### Section 1 (run 2) — Architecture findings
1. [CRITICAL] (confidence: 8/10) design 3C "approval applies Redact to every still-undecided finding" + 3D "decisions are kept wherever the same occurrence still exists" — a per-type Keep has no defined effect on occurrences of that type that appear after a re-scan.
2. [CRITICAL] (confidence: 8/10) design 3D carry-over + ledger O1 occurrences rows get new ids per scan — carry-over needs a stable occurrence key. Required implementation of 3D: key = (source file plaintext SHA-256, segment id, start, end, entity); decisions migrate by key.
3. [CRITICAL] (confidence: 7/10) design 2D "Delete Scan Files Now" + outside #7 "delete/retention takes the scan lease first" — what the user sees when deleting while detection or redaction is running is unspecified.
4. [INFORMATIONAL] (confidence: 8/10) store.py:48-54 `leases` (`source_id` primary key, `heartbeat_ms`) heartbeats only while a run holds a source; an idle worker leaves no trace. Required implementation of 2B on D21: worker upserts its `workers` row every 10 s; GET /v1/health returns api status + worker_last_seen; UI banner after 30 s.
5. [INFORMATIONAL] (confidence: 8/10) design 1B capability badges — the redactable-type list must be derived from the redact.py writer registry and served by /v1/limits (red flag 8, hand-synced list). Required implementation.
6. [INFORMATIONAL] (confidence: 7/10) design 5A "Redacted, not verified … counted under Not Redacted" + 1C coverage row — reconciliation rules change; required test update (Section 3).
7. [INFORMATIONAL] (confidence: 7/10) design 3B — removal inventory computed by each writer's dry-run at preview time and stored in the approval snapshot; W1 writers return an empty inventory. Required implementation.
8. [INFORMATIONAL] (confidence: 7/10) design 7C — scans.config stores pack id plus added/removed type ids; Configuration Used and the report render "<Pack> (modified: …)". Required implementation.
9. [INFORMATIONAL] (confidence: 6/10) Medium confidence, verify: design 3D "lists what changed" — the snapshot must store one hash per dimension (occurrence set, detection config, style options + overrides, per-file source digests) so the stale check can name the dimension. Required implementation.

### R11: Meaning of a per-type review decision over time
Finding: Section 1 (run 2) #1, CRITICAL, 8/10, design 3C/3D, reviewer: claude
Plan baseline: design 3C approved (per-type Redact/Keep/Change Style + per-finding Keep) and D21=A (`type_decisions` table); semantics over re-scan unspecified.
Runtime evidence: none (new feature).
Comparison grid:
| Choice | Current | A | B |
|---|---|---|---|
| R11 per-type decision semantics | unspecified | rule: a type decision applies to every current and future occurrence of that type in the scan unless a per-finding decision overrides it; the snapshot resolves rules into concrete occurrence decisions at approval; the stale dialog states "N new findings now follow your <type> rule" | expand: choosing a type decision writes it onto each existing occurrence; occurrences that appear after a re-scan start undecided (Redact by default) and the stale dialog lists them |
| D21 structure | approved A | A | A |
Question D22:
D22 — Does a "Keep all phone numbers" choice also cover phone numbers found later?
Project/branch/task: privacy-classifier main; the design's Decisions table lets reviewers set Redact / Keep / Change Style per data type, and the snapshot can go stale after a re-scan.
ELI10: A reviewer marks the whole Phone Number type as Keep (say, company helplines). Then a re-scan finds 5 more phone numbers. Either the rule still applies, and they're kept too, or the choice only covered the numbers that existed when they clicked, and the new 5 default to Redact.
Stakes if we pick wrong: either new findings are kept without anyone seeing them, or a reviewer's clear intent is silently ignored for new findings.
Recommendation: A because it matches what the reviewer expressed ("this type"), and the stale dialog makes the newly covered findings visible before approval.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Type choice is a rule (recommended): it applies to all current and future findings of that type in this scan unless a single finding is set differently; at approval the rule is resolved into concrete per-finding decisions in the snapshot; the stale dialog says "5 new findings now follow your Phone Number rule" (human: ~1 day / CC: ~30 min).
  ✅ Matches the reviewer's intent; no surprise Redact on a type they chose to keep
  ✅ The snapshot still records exactly which findings were kept, for audit
  ❌ New findings can be kept without the reviewer opening each one, relying on the dialog to surface them
B) Type choice is a one-time bulk edit: it writes Keep onto each existing finding; findings that appear after a re-scan start undecided and default to Redact, and the stale dialog lists them (human: ~0.5 day / CC: ~20 min).
  ✅ Nothing is kept unless a person decided on it at that moment
  ✅ Simpler data model: decisions live only on findings
  ❌ Contradicts the reviewer's "whole type" choice for later findings, which may redact helplines they meant to keep
Net: A follows the reviewer's stated intent and surfaces new matches; B never extends a choice and may override intent.
Header: Type decisions
Options:
A) Type choice is a rule
Applies to current and future findings of that type unless overridden per finding; resolved into per-finding decisions in the snapshot; stale dialog counts newly covered findings. Human ~1 day / CC ~30 min.
B) One-time bulk edit
Writes onto existing findings only; later findings start undecided (Redact by default) and are listed in the stale dialog. Human ~0.5 day / CC ~20 min.

State: approved
Actual answer: A) Type choice is a rule (D22, user answer 2026-11-14)
Accepted scope: `type_decisions` rows are rules that apply to every current and future occurrence of that type in the scan unless a per-occurrence decision overrides; approval resolves rules into concrete per-occurrence decisions stored in the snapshot; the stale dialog states "N new findings now follow your <type> rule".
History: none

### R12: Deleting scan files while work is running
Finding: Section 1 (run 2) #3, CRITICAL, 7/10, design 2D + outside #7 (delete takes the scan lease), reviewer: claude
Plan baseline: design 2D approved "Delete Scan Files Now" with confirm Dialog; behaviour during running detection/redaction unspecified.
Runtime evidence: none (new feature).
Comparison grid:
| Choice | Current | A | B |
|---|---|---|---|
| R12 delete while running | unspecified | delete allowed only when no work is running (Paused, Stopped, Completed, Failed); while Running, Pausing or Redacting the button is disabled with "Pause or stop the scan first"; deleting a Paused scan makes it Stopped; delete takes the scan lease | delete always allowed: it first stops running detection/redaction (Stop semantics: in-flight file Not Scanned / not redacted), waits for the worker to release the lease, then deletes |
| D22 type rules | approved A | A | A |
Question D23:
D23 — What happens if someone clicks "Delete Scan Files Now" while the scan or redaction is still running?
Project/branch/task: privacy-classifier main; design 2D added an early-delete action; the worker may be mid-file when it is clicked.
ELI10: Deleting files the worker is reading or writing at that moment can leave half-written outputs or errors. Either we only allow delete when nothing is running, or the delete button first stops the work, waits for the worker to let go, then deletes.
Stakes if we pick wrong: a delete races the worker and leaves a redacted copy behind, or shows a confusing error in the middle of an urgent clean-up.
Recommendation: A because it keeps one clear order (stop, then delete) visible to the user, and the delete code never races the worker.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Only when idle (recommended): the button is disabled with "Pause or stop the scan first" while Running, Pausing or Redacting; enabled when Paused, Stopped, Completed or Failed; deleting a Paused scan turns it Stopped; delete takes the scan lease (human: ~0.5 day / CC: ~15 min).
  ✅ No race with the worker; the delete path stays simple and testable
  ✅ The user sees the order of operations explicitly
  ❌ An urgent delete takes two clicks (Stop, then Delete)
B) Delete stops work first: one click stops detection or redaction, waits for the worker to release the lease (with a "Stopping…" state), then deletes (human: ~1 day / CC: ~30 min).
  ✅ One action for an urgent clean-up
  ✅ Still race-free, because it waits for the lease
  ❌ A longer, multi-stage action with more failure states to show and test
Net: A is simpler and explicit at the cost of one extra click; B is one click with a more complex flow.
Header: Delete running
Options:
A) Only when idle
Disabled with "Pause or stop the scan first" while running/pausing/redacting; Paused → Stopped on delete; delete takes the scan lease. Human ~0.5 day / CC ~15 min.
B) Delete stops work first
One click stops work, waits for the lease ("Stopping…"), then deletes. Human ~1 day / CC ~30 min.

State: approved
Actual answer: A) Only when idle (D23, user answer 2026-11-14)
Accepted scope: "Delete Scan Files Now" enabled only in Paused, Stopped, Completed or Failed; disabled with "Pause or stop the scan first" while Running, Pausing or Redacting; deleting a Paused scan makes it Stopped; delete acquires the scan lease before removing files.
History: none

Dispositions (Section 1, run 2): #1 accepted D22=A; #2 required implementation (stable occurrence key); #3 accepted D23=A; #4–#9 required implementation of approved design decisions.

### Section 2 (run 2) — Code quality findings
1. [INFORMATIONAL] (confidence: 7/10) D21=A adds RedactionService beside ScanService; both claim worker jobs. Approved outside #7 already requires claims with expiry and fencing reusing the store.py lease/fence pattern (store.py:324 `_fence`), so both services call one Store claim/fence API — common work under that approval, no new question.
2. [INFORMATIONAL] (confidence: 7/10) design 5A badge map — UI state map must be keyed by backend status/reason enums; a Vitest drift test enumerates the enums served by the API so a new backend state cannot render unmapped. Required implementation.
3. [INFORMATIONAL] (confidence: 6/10) Medium confidence, verify: coverage and outcome reason codes (1C, 5A) extend the single error-code → fix table (Section 2 #4, run 1); no second table. Required implementation.
Dispositions (Section 2, run 2): all required implementation; no new choices.

### Section 3 (run 2) — Test review
```
CODE PATHS (new from design)                           USER FLOWS
[+] type_decisions rules (D22)                         [+] Preview decisions
  ├── [GAP] rule applies to later occurrences            ├── [GAP] [→E2E] set type Keep → re-scan → dialog counts new
  └── [GAP] per-occurrence override beats rule           └── [GAP] per-finding Keep requires reason
[+] carry-over by stable key                           [+] Stale approval
  ├── [GAP] decision survives re-scan with same key      ├── [GAP] [→E2E] dialog names changed dimension
  └── [GAP] changed span → undecided, counted            └── [GAP] approve refused until Preview Again
[+] stale check per dimension (hashes)                 [+] Redaction run
  └── [GAP] each dimension detected independently        ├── [GAP] [→E2E] Redacting… N of M; per-file downloads unlock
[+] RedactionService + redaction_files                 [+] Delete
  ├── [GAP] per-file status; failure → Not Redacted      ├── [GAP] disabled while running/pausing/redacting
  └── [GAP] unverified counted under Not Redacted        └── [GAP] paused → Stopped after delete; lease taken
[+] workers heartbeat + /v1/health                     [+] System banner
  └── [GAP] stale after 30 s → worker offline            └── [GAP] [→E2E] worker stopped → "Waiting for a worker"
[+] /v1/limits capability from writer registry         [+] Upload badges
  └── [GAP] registry drift test                          └── [GAP] Too large rejected before upload
[+] reconciliation incl. coverage row                  [+] Results zero state never success colour
[+] counters from completed files only (never decrease)
[+] pack provenance in config/report; retention expires_at
COVERAGE: 0/22 new paths tested (all proposed)
```
Required tests (proof of approved D22, D23 and design 1A–7C; no new framework):
- tests/test_scan_service.py — type rules apply to later occurrences; override precedence; carry-over by stable key; counters monotonic; delete refused while running; paused → stopped on delete.
  Value: protects=a type Keep governs later findings unless overridden; fails_when=rule resolution ignores new occurrences; why_new=type rules are new; seam=none; no_claim=UI wording
- tests/test_api_ui.py — stale check names each dimension; approve refused when stale; /v1/health worker_last_seen; /v1/limits capability from registry; reconciliation with coverage row and unverified-as-not-redacted; pack provenance in report.
  Value: protects=the stale dialog names the true changed dimension; fails_when=hashes collapse dimensions; why_new=new snapshot fields; seam=none; no_claim=browser rendering
- tests/test_redact.py — redaction_files status transitions; unverified file excluded from Redacted; W1 removal inventory empty.
  Value: protects=no file counts as redacted unless verified; fails_when=verify failure still marks redacted; why_new=new run tracking; seam=none; no_claim=W2 formats
- web Vitest — badge map drift test over API enums; counters never decrease; zero-findings state uses no success token.
- Playwright — extend flow 3 with type Keep + re-scan + stale dialog + per-file download; new flow: worker stopped → banner.
Tests made obsolete: none. Test Plan artifact updated below.

### Section 4 (run 2) — Performance findings
1. [INFORMATIONAL] (confidence: 7/10) D22 rule resolution at approval touches every occurrence of a scan [scale: ~12k in the design's sample; unknown upper bound with W3 streaming] — resolve with one set-based UPDATE/INSERT per type, not per-row round trips; snapshot items stored as rows (approval_items) rather than one JSON blob, since they are queried per file for downloads. Required implementation of D17/D22.
2. [INFORMATIONAL] (confidence: 7/10) design 3D per-file downloads + "Download Redacted Files" — bulk download must stream a ZIP of decrypted outputs chunk by chunk (no whole-archive buffering) [scale: up to the 20 GB upload cap in W3]. Required implementation of D6/D2.
3. [INFORMATIONAL] (confidence: 6/10) Medium confidence, verify: worker heartbeat every 10 s and UI polling every 2 s add negligible load [estimated: 1 small UPDATE per 10 s; 1 status GET per 2 s per open tab]. No action.
Dispositions (Section 4, run 2): #1, #2 required implementation; #3 no action.

### Outside Voice (run 2, Codex gpt-6-astra, completed)
CODEX SAYS: 7 findings — (1 High) stable occurrence key not unique: identical uploads share a digest; chunked TXT reuses segment `s1` with chunk-local offsets; detection identity includes detector; (2 High) overlapping findings can get Keep vs Redact or incompatible styles; (3 High) Scanned/Not Scanned/Failed loses partial coverage (skipped PDF pages, skipped attachments); (4 High) downloads have no approval-generation semantics; (5 High) lease does not stop children or open download streams; deletion/expiry need a full protocol; (6 Medium) monotonic counters conflict with re-scan; (7 Medium) "unmatched → undecided" vs rule inheritance inconsistent; type-level Keep bypasses the required reason. Recommendation: revise state and identity contracts before implementation.

Verification: extract.py:591-597 `Segment(id="s1", text=chunk, …, anchor=Anchor(path=f"{kind}/chars/{start}-{start + len(chunk)}"))` inside `_line_chunks(text, MAX_CHARS, CHUNK_OVERLAP)` — confirmed (chunks reuse `s1`, overlap); pipeline.py:117-122 dedup key `(segment_id, start, end, entity, detector)` — confirmed; extract.py:363-366 pages without native text skipped with a note — confirmed.

Corrections to required implementation (no behaviour choice, recorded without a question):
- From #1 (corrects run-2 Section 1 #2): occurrence identity = (scan_file id — stable for the same upload across re-scans, so identical uploads never share decisions; canonical source coordinates = anchor path + absolute offset within the source, chunk start added for chunked text; entity). Occurrences from different detectors on the same span merge into one occurrence before storage; overlapping-chunk duplicates merge by canonical coordinates.
- From #5 (completes D23 + D6): delete/expiry protocol — set scan `deleting` atomically (rejects new jobs, previews and downloads), verify no active child (guaranteed by D23 idle-only; expiry waits for idle), each download stream checks the flag per chunk and aborts, remove files, then mark `deleted` and log; report "complete" only after removal.
- From #6 (clarifies design 3A): "never decrease" applies within one detection run; a re-scan is a new run whose counters start at 0; Results totals reflect the latest completed run and are labelled with its time.

### O6: Overlapping findings with conflicting decisions
Finding: Outside run 2 #2, High, 7/10, D17 "overlapping occurrences merged to their union span using the stricter style" (covers styles, not Keep vs Redact), reviewer: codex
Plan baseline: D17 approved — overlaps merge to union span with stricter style; Keep vs Redact overlap unspecified.
Runtime evidence: none (new feature).
Comparison grid:
| Choice | Current | A | B | C | D |
|---|---|---|---|---|---|
| O6 Keep vs Redact overlap | unspecified | Redact wins on overlapping characters (privacy-protective); the Keep occurrence is marked "Partly redacted: overlaps a redacted finding" in Preview before approval; styles keep D17's stricter-style rule | approval blocked until the reviewer resolves each overlap conflict | investigate how often overlaps occur on the eval corpus, ≤0.5 day, then return | defer; overlap conflicts unresolved |
Question D24:
D24 — If one finding is marked Keep and an overlapping one is marked Redact, what happens?
Project/branch/task: privacy-classifier main; D17 merges overlapping findings using the stricter style, but doesn't cover Keep vs Redact on the same characters.
ELI10: Two detectors can flag overlapping text, for example an address and a name inside it. If the reviewer keeps the address but the name inside it is set to Redact, the same characters are both kept and masked. The system needs one rule so the approved plan is always possible to carry out.
Stakes if we pick wrong: either personal data the reviewer wanted masked stays visible, or approval gets stuck on edge cases nobody understands.
Recommendation: A because it fails toward privacy and shows the effect in Preview before approval, matching CLAUDE.md's protective stance.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Apply: Redact wins on overlap (recommended): overlapping characters are redacted; the Keep finding shows "Partly redacted: overlaps a redacted finding" in Preview so the reviewer sees it before approving; styles follow D17's stricter-style rule (human: ~0.5 day / CC: ~20 min).
  ✅ Never leaves data visible that a reviewer asked to mask
  ✅ Approval is always executable, with the effect shown up front
  ❌ A Keep can be partly overridden, which may surprise reviewers on dense documents
B) Block until resolved: approval is refused while any Keep/Redact overlap exists; the reviewer resolves each (human: ~1 day / CC: ~30 min).
  ✅ Nothing happens that the reviewer didn't explicitly choose
  ✅ Clear audit of every resolved conflict
  ❌ Large scans may stall on many tiny overlaps
C) Investigate first: measure overlap frequency on the eval corpus, at most half a day, then return (human: ~0.5 day / CC: ~20 min).
  ✅ Picks the rule with real numbers
  ✅ No commitment yet
  ❌ The approval resolver waits on the answer
D) Defer this change only: leave overlap conflicts undefined (human: ~0 / CC: ~0).
  ✅ No work now
  ✅ Other approval logic proceeds
  ❌ The snapshot may contain an impossible edit plan
Net: A fails toward privacy and shows it; B demands explicit resolution; C and D delay.
Header: Overlaps
Options:
A) Redact wins on overlap
Overlapping characters redacted; Keep finding shows "Partly redacted" in Preview; styles per D17. Human ~0.5 day / CC ~20 min.
B) Block until resolved
Approval refused while Keep/Redact overlaps exist. Human ~1 day / CC ~30 min.
C) Investigate first
Measure overlap frequency on the eval corpus, max 0.5 day, then return.
D) Defer this change
Leave overlap conflicts undefined.

State: approved
Actual answer: A) Redact wins on overlap (D24, user answer 2026-11-14)
Accepted scope: overlapping characters between a Keep and a Redact occurrence are redacted; the Keep occurrence shows "Partly redacted: overlaps a redacted finding" in Preview before approval; style conflicts follow D17's stricter-style rule; the snapshot stores the resolved edit plan.
History: none

### O7: Partially scanned files
Finding: Outside run 2 #3, High, 8/10 verified, extract.py:363-366 (pages without native text skipped with a note when OCR is off), reviewer: codex
Plan baseline: design 1C approved — coverage Scanned / Not Scanned / Failed with reasons.
Runtime evidence: extraction already records per-page and per-part skips as document notes (extract.py:363-366); these files currently count as "Scanned".
Comparison grid:
| Choice | Current (1C) | A | B | C | D |
|---|---|---|---|---|---|
| O7 partial coverage | 3 statuses | add a 4th status "Partly Scanned" with structured reasons (e.g. "3 of 12 pages had no text and OCR was off", "2 attachments skipped"); counted in the File Coverage row; zero-findings state lists partly scanned files with what was skipped; scan badge "Completed with exceptions" when any file is partly scanned | keep 3 statuses; partly scanned files count as Scanned with the note shown only in the file's detail | investigate which skip notes exist across extractors, ≤0.5 day, then return | defer |
Question D25:
D25 — Should a file where some pages or attachments were skipped count as "Scanned"?
Project/branch/task: privacy-classifier main; the design's coverage row has Scanned / Not Scanned / Failed, but extraction can skip parts of a file.
ELI10: A PDF where 3 of 12 pages are images (with OCR off), or an email whose attachments were skipped, was only partly read. Calling it "Scanned" hides those pages, so "no findings" in that file could be wrong. A "Partly Scanned" status with the reason makes the gap visible.
Stakes if we pick wrong: someone trusts a "Scanned, no findings" PDF whose image pages were never read and still hold an Aadhaar number.
Recommendation: A because it follows CLAUDE.md's "zero findings never imply safe" rule down to individual pages, with reasons the extractor already produces.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Apply: add "Partly Scanned" (recommended): a fourth coverage status with structured reasons from extraction notes; counted in the coverage row; listed in the zero-findings state; triggers "Completed with exceptions" (human: ~1 day / CC: ~30 min).
  ✅ No file looks fully read when part of it was skipped
  ✅ Reuses the skip notes the extractors already write
  ❌ Notes must be turned into structured reason codes for every extractor
B) Keep three statuses: partly scanned files show as Scanned; the skip note appears only in the file's detail view (human: ~0 / CC: ~0).
  ✅ Simpler coverage row
  ✅ No extractor changes
  ❌ The headline numbers overstate coverage
C) Investigate first: list the skip notes each extractor emits, at most half a day, then return (human: ~0.5 day / CC: ~20 min).
  ✅ Knows the full set of reasons before designing codes
  ✅ No commitment yet
  ❌ The coverage model stays open meanwhile
D) Defer this change only (human: ~0 / CC: ~0).
  ✅ No work now
  ✅ 1C ships as designed
  ❌ Partial coverage stays hidden behind "Scanned"
Net: A shows partial reads honestly; B keeps the row simple but overstates coverage.
Header: Partial scan
Options:
A) Add "Partly Scanned"
Fourth coverage status with structured reasons; in coverage row and zero-findings list; triggers "Completed with exceptions". Human ~1 day / CC ~30 min.
B) Keep three statuses
Partly scanned files show as Scanned; note only in file detail.
C) Investigate first
List skip notes per extractor, max 0.5 day, then return.
D) Defer this change
Leave partial coverage hidden.

State: approved
Actual answer: A) Add "Partly Scanned" (D25, user answer 2026-11-14)
Accepted scope: fourth coverage status "Partly Scanned" with structured reason codes derived from extractor skip notes (e.g. pages without text with OCR off, skipped attachments); counted in the File Coverage row; listed in the zero-findings state; triggers "Completed with exceptions". Amends design 1C.
History: none

### O8: Which redaction run do downloads come from?
Finding: Outside run 2 #4, High, 8/10, design 3D per-file downloads + D21 `redaction_runs`, reviewer: codex
Plan baseline: D17 snapshot executes redaction; D21 redaction_runs/redaction_files; download semantics across runs unspecified.
Runtime evidence: none (new feature).
Comparison grid:
| Choice | Current | A | B | C | D |
|---|---|---|---|---|---|
| O8 download generations | unspecified | every output belongs to one redaction run (one approval snapshot); Results, badges, per-file downloads and the ZIP always show the latest completed run, labelled "From approval at <time> by <person>"; starting a new approval marks the previous run's outputs Superseded (no longer downloadable, deleted at once); a ZIP's file list is fixed when it starts | keep all runs' outputs downloadable; the user picks a run from a list | investigate re-approval frequency, ≤0.5 day | defer |
Question D26:
D26 — After a second approval, which redacted files can people download?
Project/branch/task: privacy-classifier main; a scan can be approved and redacted more than once (e.g. after changing decisions), and downloads must not mix the two.
ELI10: If someone approves, downloads, then changes a decision and approves again, two sets of redacted files exist. Without a rule, a ZIP could mix files from both approvals, or an old redacted file could be downloaded after the reviewer changed their mind.
Stakes if we pick wrong: a file redacted under an outdated decision gets shared, and the audit trail can't say which approval produced it.
Recommendation: A because one current set of outputs, clearly labelled with its approval, is the simplest thing a compliance officer can trust.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Apply: latest run only (recommended): every output belongs to one approval run; Results, badges, per-file downloads and the ZIP use the latest completed run, labelled "From approval at <time> by <person>"; a new approval makes the previous outputs Superseded and deletes them immediately; a ZIP's file list is fixed when it starts (human: ~1 day / CC: ~30 min).
  ✅ Downloads always match the current, labelled approval
  ✅ Fewer sensitive copies on disk, in line with data minimisation
  ❌ Earlier outputs can't be re-downloaded once superseded (the approval record remains)
B) Keep every run: all runs' outputs stay downloadable until retention; the user picks a run from a list (human: ~1.5 days / CC: ~45 min).
  ✅ Full history of outputs available
  ✅ Useful when two approvals serve different audiences
  ❌ More copies of redacted data on disk, and more chances to pick the wrong set
C) Investigate first: check how often re-approval happens in practice, at most half a day, then return (human: ~0.5 day / CC: ~20 min).
  ✅ Evidence before committing
  ✅ No commitment yet
  ❌ Download logic waits on the answer
D) Defer this change only (human: ~0 / CC: ~0).
  ✅ No work now
  ✅ First approval works either way
  ❌ Mixed or stale downloads possible after a re-approval
Net: A keeps one trustworthy current set; B keeps history at the cost of more copies and choice errors.
Header: Downloads
Options:
A) Latest run only
Outputs tied to one approval run; UI and ZIP use the latest completed run, labelled with its approval; new approval supersedes and deletes old outputs; ZIP list fixed at start. Human ~1 day / CC ~30 min.
B) Keep every run
All runs downloadable until retention; user picks a run. Human ~1.5 days / CC ~45 min.
C) Investigate first
Check re-approval frequency, max 0.5 day, then return.
D) Defer this change
Leave download generations undefined.

State: approved
Actual answer: A) Latest run only (D26, user answer 2026-11-14)
Accepted scope: every redacted output belongs to exactly one redaction run (one approval snapshot); Results, badges, per-file downloads and the ZIP use the latest completed run, labelled "From approval at <time> by <person>"; a new approval marks the previous run's outputs Superseded and deletes them immediately; a ZIP's membership is fixed when the download starts.
History: none

Correction from outside #7 (first half, no behaviour choice): D22 already makes type rules apply to future occurrences, so after a re-scan an unmatched occurrence inherits its type's rule when one exists (provenance recorded as "rule: <type>") and is undecided only when no rule exists; the stale dialog counts both groups separately. Design 3D's "others return to undecided" is read with this precedence.

### O9: Does a type-level Keep need a reason?
Finding: Outside run 2 #7 (second half), Medium, 7/10, design 3C "any single finding row can be set to Keep with a required reason" vs per-type Keep with no reason, reviewer: codex
Plan baseline: design 3C — per-finding Keep requires a reason; per-type Keep has none; D22 makes per-type Keep a rule that also covers future findings.
Runtime evidence: none (new feature).
Comparison grid:
| Choice | Current | A | B | C | D |
|---|---|---|---|---|---|
| O9 type-level Keep reason | not required | required: choosing Keep for a whole type asks for one reason, stored on the rule and copied as provenance onto every occurrence it covers (now and later) | not required; per-type Keep occurrences get the reason "Kept by reviewer (type rule)" | investigate with a pilot reviewer, ≤0.5 day | defer |
Question D27:
D27 — Should keeping a whole data type also require a reason?
Project/branch/task: privacy-classifier main; single-finding Keep needs a reason, but a whole-type Keep (which per D22 also covers future findings) currently doesn't.
ELI10: Keeping one phone number needs a reason, but keeping every phone number, including ones found later, doesn't. That's backwards for an audit: the bigger decision has less explanation. Asking for one reason when a type is set to Keep closes the gap at the cost of one extra field.
Stakes if we pick wrong: an auditor sees hundreds of kept values with no recorded justification beyond "type rule".
Recommendation: A because the widest Keep decision deserves at least one stated reason, recorded on every value it covers.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Apply: reason required for type Keep (recommended): setting a type to Keep opens a small required reason field (e.g. "Company helpline numbers"); the reason is stored on the rule and appears on every finding it covers, including later ones (human: ~2h / CC: ~10 min).
  ✅ Every kept value has a human reason in the audit trail
  ✅ Discourages blanket Keeps made carelessly
  ❌ One more step when keeping a type
B) Keep current design: no reason for type Keep; covered findings show "Kept by reviewer (type rule)" (human: ~0 / CC: ~0).
  ✅ Fastest review flow
  ✅ Matches design 3C as approved
  ❌ The broadest decision is the least explained
C) Investigate first: try both with a pilot reviewer, at most half a day, then return (human: ~0.5 day / CC: ~20 min).
  ✅ Real reviewer feedback
  ✅ No commitment yet
  ❌ The Decisions table's final shape waits
D) Defer this change only (human: ~0 / CC: ~0).
  ✅ No work now
  ✅ Can add later
  ❌ Early audits lack reasons for type-level keeps
Net: A adds one field for a complete audit trail; B keeps the flow lighter with less justification.
Header: Type Keep
Options:
A) Reason required
Type Keep asks for one reason, stored on the rule and shown on every covered finding. Human ~2h / CC ~10 min.
B) Keep current design
No reason; covered findings show "Kept by reviewer (type rule)".
C) Investigate first
Try both with a pilot reviewer, max 0.5 day, then return.
D) Defer this change
Leave type-level Keep without a reason for now.

State: approved
Actual answer: A) Reason required (D27, user answer 2026-11-14)
Accepted scope: setting a data type to Keep requires one reason, stored on the type rule and recorded as provenance on every occurrence it covers, including occurrences found later. Amends design 3C.
History: none

Outside-voice dispositions (run 2): #1 correction (occurrence identity); #2 accepted D24=A; #3 accepted D25=A; #4 accepted D26=A; #5 required implementation (delete/expiry protocol); #6 correction (counters per run); #7 correction (rule inheritance precedence) + accepted D27=A. Remaining disagreements: none.

Approval readiness (run 2): PASS — checked R11 (D22), R12 (D23), O6 (D24), O7 (D25), O8 (D26), O9 (D27); structure D21; run-1 approvals unchanged; design decisions 1A–7C carried. No pending records.

## Implementation Tasks (run 2, post-design)
Synthesized from run-2 findings; extends T1–T13 and DT1–DT10. Ratios: features ~30x, tests ~50x.

- [x] **ET1 (P1, human: ~1d / CC: ~45min)** — store — Migration for workers, redaction_runs, redaction_files, type_decisions (rule + reason), approval_items, scans.expires_at/deleting, scan_files coverage status incl. Partly Scanned (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: D21, D22, D25, D27, Section 4 #1 (run 2)
  - Files: src/pii_app/store.py, src/pii_app/migrations/versions/
  - Verify: pytest tests/test_store.py
- [x] **ET2 (P1, human: ~1d / CC: ~45min)** — scanning — Occurrence identity (scan_file + canonical coordinates + entity), detector/overlap-chunk merge, rule resolution with precedence, carry-over by key (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: Section 1 #1–#2, outside #1, #7 (run 2)
  - Files: src/pii_app/scans.py, src/pii_app/extract.py (chunk start in anchors only)
  - Verify: pytest tests/test_scan_service.py -k "identity or rule or carry"
- [x] **ET3 (P1, human: ~1d / CC: ~45min)** — redaction — RedactionService runs as worker jobs; per-file status; overlap resolution Redact-wins; latest-run downloads with supersede+delete; streaming ZIP with fixed membership (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: D21, D24, D26, Section 4 #2 (run 2)
  - Files: src/pii_app/redaction_service.py (new), src/pii_app/redact.py, src/pii_app/api.py
  - Verify: pytest tests/test_redact.py tests/test_api_ui.py -k "download or overlap"
- [x] **ET4 (P1, human: ~4h / CC: ~20min)** — api — Stale check by per-dimension hashes; /v1/health with worker_last_seen; /v1/limits capability from writer registry; delete/expiry protocol idle-only (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: Section 1 #3–#5, #9, D23, outside #5 (run 2)
  - Files: src/pii_app/api.py, src/pii_app/worker.py
  - Verify: pytest tests/test_api_ui.py -k "stale or health or limits or delete"
- [x] **ET5 (P1, human: ~4h / CC: ~20min)** — extraction — Structured skip reason codes for Partly Scanned (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: D25
  - Files: src/pii_app/extract.py, src/pii_app/schema.py
  - Verify: pytest tests/test_scan_document.py -k partial
- [x] **ET6 (P2, human: ~3h / CC: ~15min)** — web — Type-Keep reason field; "Partly redacted" marker; "From approval at … by …" label; Partly Scanned in coverage row and zero state; badge-map drift test (built 2026-11-14/15 in PRs #1-#3 (the upload product); the PRD's build status is the record; ticked 2026-11-28)
  - Surfaced by: D24, D25, D26, D27, Section 2 #2 (run 2)
  - Files: web/src/pages/Preview/, web/src/pages/Results/, web/src/components/StatusBadge.tsx
  - Verify: npm test; Playwright flow 3 extended

## Completion summary (run 2)
- Step 0: Scope Challenge — scope accepted as-is (structure D21=A, original arrangement)
- Reality rows: 7/7 applicable rows emitted, 0 unverified premises
- Architecture Review: 9 issues found
- Code Quality Review: 3 issues found
- Test Review: diagram produced, 22 gaps identified
- Performance Review: 3 issues found
- NOT in scope: unchanged from run 1 and design review
- What already exists: unchanged; plus store.py leases/heartbeat pattern cited
- TODOS.md updates: 0 new items proposed
- Failure modes: 0 critical gaps flagged (delete/expiry, partial coverage and download generations now handled)
- Unresolved decisions: 0 in this review
- Outside voice: codex (gpt-6-astra), completed — 7 findings, all dispositioned
- Parallelization: ET1 first; then Lane A ET2→ET3, Lane B ET4, Lane C ET5; ET6 after ET1 API contract — 3 parallel / 2 sequential
- Lake Score: 0/0 — no run-2 question was completeness-scored (all differed in kind); N/A

## GSTACK REVIEW REPORT

| Review | Trigger | Why | Runs | Status | Findings |
|--------|---------|-----|------|--------|----------|
| CEO Review | `/plan-ceo-review` | Scope & strategy | 0 | — | — |
| Outside Review | codex (`codex-plan-review` plan-review phase ×2; `design-outside-voices` design phase) | Independent 2nd opinion | 3 | completed | plan run 1: 9 High; design: hard rejection #7 + 9; plan run 2: 7 (5 High) — all dispositioned |
| Eng Review | `/plan-eng-review` | Architecture & tests (required) | 2 | ISSUES OPEN | 37 issues, 0 critical gaps (run 2; all decisions resolved and mapped to tasks) |
| Design Review | `/plan-design-review` | UI/UX gaps | 1 | CLEAR (FULL) | score: 3/10 → 9/10, 17 decisions |
| DX Review | `/plan-devex-review` | Developer experience gaps | 0 | — | — |

- **OUTSIDE COVERAGE:** codex plan-review run 1 completed (9 High); codex design phase completed (hard rejection #7, 9 findings); codex plan-review run 2 completed (7 findings: occurrence identity, overlap conflicts, partial coverage, download generations, delete protocol, counters, rule inheritance).
- **CROSS-MODEL:** run 2 — the native review found per-type rule semantics, delete-while-running and worker liveness; Codex added three verified code-level gaps the native review missed (chunked TXT reuses segment `s1`, detector in the dedup key, skipped PDF pages counted as scanned) plus overlap conflicts and download generations. Agreement on stale-snapshot dimensions and delete races.
- **VERDICT:** DESIGN CLEARED. Eng Review ISSUES OPEN — every decision answered and mapped to tasks (T1–T13, DT1–DT10, ET1–ET6); not clean by definition while issues are counted. eng review required

NO UNRESOLVED DECISIONS
