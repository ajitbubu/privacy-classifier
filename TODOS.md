# TODOS

## Deferred from /plan-ceo-review 2026-11-11 (docs/plans/2026-11-11-requirements-gap-plan.md)

- [x] **Indic-script OCR + Devanagari label detection (E6).** Done 2026-11-15, for Hindi:
  - The image ships tesseract's `hin` pack (+2 MB). The default stays `PII_OCR_LANG=eng`; set
    `eng+hin` to use it.
  - Hindi labels for the India ID rules in identifiers.py: Aadhaar, PAN, voter ID, driving
    licence, vehicle registration, ration card, GST, IFSC, UPI, health account. A label only
    says where to look; the number's format and checksum still decide, as for English labels.
  - Not done, and no accuracy is claimed: OCR quality on Hindi documents is unmeasured (no
    labelled Hindi corpus); other regional scripts; Hindi labels for the rules in detect.py
    (passport, mobile). A number written in Devanagari digits in a text file is detected, but
    its fingerprint differs from the same number in Latin digits (normalize.py is unchanged:
    changing it would re-alert every stored finding). OCR output already uses Latin digits.

- [x] **CI + image build (T-CI, P1 before Wave 4).** CI done (2026-11-14). Image done (2026-11-15): Dockerfile, `deploy/smoke.sh` as a CI job, `docker save` steps in deploy/README.md. CI does not publish the tarball; build it where the pilot image is cut.
  - **What:** git remote; CI job running `pytest` + `ruff check .` on SQLite and a Postgres service;
    Docker image build producing a `docker save` tarball for air-gapped pilots.
  - **Why:** eng D2/D15 require store tests on both engines; Wave 4 has no build/publish path.
  - **Pros:** both-engine tests enforced; reproducible pilot install.
  - **Cons:** needs a git hosting decision; CI minutes and secrets to manage.
  - **Context:** repo has no remote (`git remote get-url origin` empty) and no CI config today.
  - **Effort:** human M / CC S. **Priority:** P1 before Wave 4.
  - **Depends on:** choosing a git host. Approved eng D11 in /plan-eng-review 2026-11-12.

## From /plan-eng-review 2026-11-14 (AI Data Discovery upload UI, ~/.gstack/projects/ajitbubu-privacy-classifier/main-eng-review-20261114-001300.md)

- [x] **Streaming extraction for files over 10 MB (T-LARGE) — now scheduled as Wave 3 (T11, T12).** Done earlier (checkbox was stale; confirmed 2026-11-15): extract_stream handles TXT, LOG, JSONL, CSV, XLSX and PDF up to 2 GB, tests/test_streaming_extract.py.
  Moved from deferred by eng D2 (build streaming) and D18 (three waves). Wave 3 also raises the
  upload limits and adds the golden-equivalence contract (D11): files under the old limits must
  extract to identical segments, offsets, anchors and warnings.

- [x] **Real browser login (P1 before any shared deployment).** Done 2026-11-15 (migration 0009).
  - A person signs in on the app's sign-in page with their own API key from PII_API_KEYS_FILE
    (no separate password store). The API sets an HttpOnly, SameSite=Strict session cookie (Secure
    over https), 12 hours, stored as a hash; every write also needs the session's CSRF value
    (`X-PII-Session-CSRF`), on top of the proxy's Host/Origin/CSRF checks.
  - The proxy adds a key only when PII_UI_API_KEY is set (one person's own machine); by default it
    adds none and people sign in. scripts/start-local no longer requires that variable.
  - Sign-in attempts are limited (2026-11-15): 10 wrong keys in a minute pause sign-in for a
    minute, for everyone, counted per API process.
  - Not done: serving the built UI in production (there is still only
    the Vite dev/preview proxy, and TLS has to come from whatever sits in front).

- [x] **True PDF text removal and image box redaction (P1, after Wave 2).** Done 2026-11-15, with
  no change to how files are scanned.
  - **Images (PNG, JPEG, TIFF):** redact_image.py covers the words of each approved finding with
    solid black boxes, placed from Tesseract's word boxes, which must match the scan's text word
    for word or the file is refused. Metadata is dropped.
  - **PDF:** redact_pdf.py turns every page into an image with black boxes; the copy has no text
    layer, so text under a box is removed, not covered. A page read as text is placed from
    PDFium's character boxes, whose characters must be the scan's characters in order (else
    refused); a page read with OCR is handled as an image. Pictures on text pages, annotations,
    form fields, document information, bookmarks, links and attachments are not carried over.
  - **Both:** checked on the saved bytes (each box black; with OCR on, the covered text can no
    longer be read there). Every style is drawn as a black box and the file's result says so.
  - **Limits:** the redacted PDF is not searchable and is larger; a PDF whose text PDFium orders
    differently from the scan (some multi-column layouts) is refused; a picture inside grouped
    content refuses the file; text drawn as shapes is not found; OCR pages need Tesseract; PDFs
    over 10 MB are not redacted; PDF and image attachments inside an email are still dropped;
    Redaction Preview shows no masked preview for PDFs or images. Only small synthetic PDFs
    were tried: real-world PDFs will show how often the "refused" cases occur.

- [x] **"Broad" confidence level (P3).** Defined and measured 2026-11-15, rules only; **not
  offered** in Configure Detection and not accepted by the API (docs/eval/broad-level.md).
  - Definition: Broad also reports a number that passes an identifier's checksum with no label
    next to it, for review. Everything else is as Balanced.
  - Cost, measured: 7% to 19% of random unlabelled numbers of 8 to 12 digits are reported (10% of
    15-digit ones). On the synthetic corpus Broad adds 17 false positives to Balanced's 0.
  - Benefit: not measured. The corpus has no unlabelled true identifier, the only thing Broad
    could find, and no model checkpoint was available.
  - To revisit: a labelled sample where identifiers appear without labels, and a model-backed run.

- [ ] **Give the UI's additions back to the design system (DT10, P3).** Hand-off written 2026-11-15: docs/design-system-contributions.md (tokens with computed contrast, four components, two defects with suggested fixes). Decided 2026-11-15: the hand-off goes to the design system's maintainers, who apply it in the design system's own source. It is not synced from this repository, which is an app with a vendored copy of the bundle: a sync would make the design system match this app.
  - **What:** upstream to the Data Safeguard UCM design system: the category and redaction-outcome
    tokens (`--cat-*`, `--res-*` in web/src/styles/app.css), the state → Badge + icon map
    (web/src/status/badges.tsx), the focus-trapping dialog (web/src/components/AccessibleDialog.tsx),
    the step indicator and the outcome bar.
  - **Also report two design-system defects found while building:**
    - `Select` puts `aria-label` on a wrapper div with no role, so its trigger is announced only by
      its value; the app works around it with `role="group"` (web/src/ds/index.ts).
    - `bundle.js` ships the demo portal (`ui_kits/pmp-portal`), which mounts itself onto `#root` when
      a global ReactDOM exists; the app keeps ReactDOM off the global object (web/src/ds/setup.ts).
  - **Effort:** human ~0.5 day. **Priority:** P3. Approved design DT10.

- [x] **Open product questions from the UI build (awaiting a decision).** All built 2026-11-15, as the PRD defines them; see each line below.
  - (Done 2026-11-15, as the PRD defines them, X3/X5/X7: asterisk character and fixed length,
    label brackets and case, partial-mask count and side. One set per scan, kept with each approval,
    migration 0008.) Editable label text (X4) done 2026-11-15: a data type's label can have
    its own text, letters, digits, spaces, _ and - only, written as typed. Numbered labels (X6) done
    2026-11-15 (migration 0011): the same value has the same number within its data type across
    the whole scan, in the order findings are listed (file, then position). A JSON field name holding personal data cannot be masked with
    the letter X; that file is refused with `key_mask_reads_as_field_name`.
  - (Done 2026-11-15: "Scan the Other N Files" on a stopped scan. `POST .../rescan {"only":
    "not_scanned"}` queues only the files a stop left unscanned; settings cannot change with it.)
  - (Done 2026-11-15: "What Was Redacted" on Scan Results, per file and data type with the style or
    the reason code; counts only.) (Done 2026-11-15: "Download Report", a CSV of the
    Scan Results counts at `GET .../report`; still available after the files are deleted.)
  - (Done 2026-11-15: saved policies, PRD C1/C8, migration 0010. Save as Policy on Configure Detection stores the data types, confidence, style, its options and per-type styles under a unique name; a saved policy is a starting point like a pack. `GET/POST/DELETE /v1/policies`.)
    (Done 2026-11-15: custom data types, PRD C2, migration 0012. A named pattern added on
    Configure Detection appears under Custom, off until switched on, in no pack. A scan copies the
    definitions it uses, so a later delete does not change it. Adding or deleting needs a named
    key; every match runs under a time limit. `GET/POST/DELETE /v1/custom-types`.)
    Still open: editing a saved policy or a custom data type in place (delete and add again);
    trying a pattern against sample text before saving it.


## From /review + /qa of PR #1, 2026-11-14 (deferred; the critical findings were fixed on the branch)

- [x] **Decided 2026-11-14: re-extract the stored redacted copy before "verified" (P1).** Done. A fresh
  isolated child extracts the bytes actually stored (small and large paths) and the parent re-scans
  that extraction; the child's own report is no longer trusted. Redaction takes about twice as long.
- [x] **Decided 2026-11-14: replace file names on deletion (P1).** Done ("File N.<ext>"). On Delete Scan Files Now and
  retention, display names become "File 1", "File 2"... (by ordinal); counts and coverage stay.
- [x] **Decided 2026-11-14: decision history table (P2).** Done (migration 0005, `decision_events`). Migration 0005: every type/finding decision
  set or cleared, with who and when. Not shown in the UI yet.
- [x] **Decided 2026-11-14: GitHub Actions CI (P2).** Done (.github/workflows/ci.yml). pytest, ruff, vitest and Playwright on push and
  PR; pinned action versions; invented data only.
- [x] **A scan that fails the same way every time is retried forever (P2).** Done: fails after 3 attempts (`scan_recovery_limit`). With the worker's catch-all
  and running-scan recovery, a scan whose `_process` raises the same non-ScanError each time is
  re-claimed every ~2 min and never reaches a final state, so Delete/retention keep refusing it. After N
  recoveries, release it as failed (store.py `claim_next_scan`, worker.py `serve`).
- [x] **Retention sweep: one bad orphan folder stops the rest (P3).** Done. The orphan loop's
  `storage.delete_scan` has no OSError guard (retention.py `sweep`).
- [x] **DOCX `w:mailMerge` kept (P3).** Done. Its query and data-source link often hold a file path, like
  attachedTemplate (redact.py `_DOCX_DROP_SETTINGS`).
- [x] **Slow detection can lose a live worker's lease (P3, multi-worker only).** Done: refreshed before each document. One batch's detection
  refreshes nothing; over 120 s another worker recovers the scan (fencing keeps it correct, the work is
  wasted). Refresh the lease in `on_batch` before detection (worker.py `_scan_file`).
- [x] **Large-scan performance (P2).** Done (all sub-items below).
  - (Done: Results counts come from one grouped query; `usePoll` skips a tick while a request is in flight.)
  - (Done: Preview computes partly-redacted once, sorted per file and locus.)
  - (Done: a batch's findings are merged per value and written in bulk.)
  - (Done: `_text_lines` and `_lines` keep the unfinished line as pieces: linear on long lines.)
  - (Done: `approval_items(occurrence_id)` index, migration 0004.)
- [x] **Dense large files hit `finding_limit_exceeded` (P2).** Done 2026-11-15: scans whose results
  are stored (worker, scheduled runs, the re-scan of a redacted copy) scan a document over the limit
  in halves by segment (`Pipeline.scan_document_split`). One segment over 5,000 findings still fails
  explicitly, and `POST /v1/scans` keeps the limit (its findings come back in one response).
- [x] **Decisions on stale or mid-rescan findings (P2).** Done: refused (`occurrence_not_current`, `scan_busy`); carry-over uses the newest run with results. `set_occurrence_decision` accepts an
  occurrence from a past run and returns 200 while doing nothing; a decision made during a rescan
  after its batch was saved is not carried; a file that fails on rescan moves `run_id` to a run with no
  occurrences, orphaning earlier decisions (store.py `_carry_decisions`, `record_scan_file`).
- [x] **Preview parses untrusted files in the API process (P2).** Done: source maps and indexes are built in an isolated child. `source_texts` and the large-file
  indexes run openpyxl / python-docx / email parsing in the request thread with no time or memory
  limit (preview.py `_sources`). Move them behind `run_isolated`.
- [x] **Parser children hold the master storage key (P3, investigate).** Done 2026-11-15: children
  (extraction, large redaction, verification, preview) get a `storage.ObjectAccess`, one object's
  subkey and path, not the `EncryptedStorage`. The large writer still writes its output itself, but
  through an access to a key the parent chose (and deletes on failure), so it holds two subkeys.
- [x] **Verification re-scans the child's documents, not the stored bytes (P3, investigate).** Done (decided 2026-11-14).
  redaction_service.py `_redact_file` stores `redacted.data` but re-scans the documents the child
  reported; re-extract the stored output in a fresh child before marking it verified.
- [x] **Async upload handler blocks the event loop (P3).** Done: store calls, writes and fsync run in the threadpool. api.py `upload_file` runs AES-GCM, fsync
  and SQLite calls inside `async def`; move them to the threadpool.
- [x] **Approve / delete race on Postgres (P3).** Done: begin_delete locks the scan row first. `begin_delete` checks for queued redaction runs before
  locking the scan row (store.py `begin_delete`); lock it with `with_for_update` first.
- [x] **Downloads fail after 200 (P3).** Done: first chunk read before responding; missing → 404. `open_output` / `stream_zip` read storage lazily, so a missing
  object resets the stream instead of returning 404/409 (redaction_service.py); read the first chunk
  before responding.
- [x] **File names (P3).** Done: names replaced on deletion (decided 2026-11-14). Display names are masked with rules only (connectors/base.py
  `mask_locator`) and survive "Delete Scan Files Now" (needs a product decision: Results after
  deletion lists files by name). Done: `validate_filename` refuses control/format characters.
- [x] **`/v1/upload-scans` caps at 200 scans with no signal (P3).** Done: `truncated` flag + note on Scans. Add `truncated`/`total` or cursor
  paging (api.py `list_upload_scans`, store.py `list_scans`).
- [x] **Small items (P3).** Done: start-local execs Vite so cleanup stops it; worker.py uses the public
  `jobs.safe_code`/`tier_for`.
- [x] **Clearing a type rule records no actor (P3, needs a migration).** Done via the decision history. The rule row (which holds
  `decided_by`) is deleted (api.py `delete_type_decision`). The approval snapshot still names the
  approver and every decision at approval time; a full decision history needs a new table.
- [x] **Test gaps (P3).** Done: detector failure on the scan path; per-finding Keep/Redact × approve /
  stale / supersede; 401 on every `/v1` route (with a check that the list covers them all).
- [x] **Timing-sensitive worker tests (P3).** Done: control after the first saved batch; first batch sent at once. `steady_batches_child` sleeps 0.6 s against a 1 s limit, and
  the between-batch pause/stop tests can fire before any batch is saved (tests/test_worker.py).
- [x] **XLSX header cells holding a detected value are refused, not redacted.** Done 2026-11-15, and
  for CSV too (small and streamed), which had the same defect. Extraction prefixes each data cell
  with its header, so masking the header changes every row; the writers now expect the changed
  label in each data row and place the masks after it.

## From plan T12 (2026-11-16)

- [ ] **DPDP citations: legal review (P1 before a DPDP claim in front of a customer).** The
  DPDP_INDIA mappings in policy.py cite the Act on MeitY's site with s. 2(f) (child: under 18)
  and s. 9 (children's data) and say the Act has no separate sensitive category. These read
  right but no lawyer has checked them, so `citation_verified` stays false and every mapping
  says Candidate. Needs: a reviewer's sign-off recorded with the policy version.
- [ ] **`doc_created` retention clock (P3).** A rule with `clock: doc_created` is refused today:
  extraction does not read document properties (PDF CreationDate, DOCX core properties).
  Adding them means storing one more date per asset, from untrusted metadata.

## From plan T19 (2026-11-16)

- [ ] **Mainframe files beyond one fixed layout (P3).** Variable-length records (RDW/BDW
  prefixes), files with several record types (REDEFINES, OCCURS DEPENDING ON) and files over
  the 10 MB read limit are refused today. DB2 for i needs IBM's driver (licence), not built.
- [ ] **Install the Helm chart on a cluster (P2).** CI lints it and checks it renders the
  same objects as deploy/k8s; nobody has run `helm install` on a cluster yet
  (deploy/k8s-check.sh covers the plain manifests).

## From /review of PR #2, 2026-11-16 (deferred; the critical findings were fixed on the branch)

- [x] **Sampled SQL tables are read in full twice a run (P2).** Done 2026-11-17: on PostgreSQL
  a table the catalogue estimates at over 1,000,000 rows (`EXACT_COUNT_LIMIT`) is not counted;
  its random rows come from `TABLESAMPLE SYSTEM` instead of sorting every row, and coverage
  says the total is an estimate (`sampled:1000/~5000000`, metadata `rows_total_estimated`).
  Smaller tables, views and tables never analysed are counted exactly, as before. SQLite and
  other engines are unchanged. Not measured on a real large table.
- [x] **Image and OCR-PDF redaction trust a fresh OCR pass (P2).** Done 2026-11-17: the scan
  records a keyed hash of each page's or frame's text (`scan_files.segment_digests`,
  migration 0014; the key is derived from the file's own storage subkey, so the redaction
  child never gets the master key). The writers refuse with `source_map_mismatch` when the
  text they read again differs. Files scanned before this change have no hashes and keep the
  older checks only; rescan them to get this one.
- [ ] **One failing alert destination resends to the others (P3).** Delivery is all or
  nothing per event, so a destination with bad credentials makes every working one receive
  the alert again each run. Ack per destination, or cap attempts (alerts.drain).
- [ ] **Two reviewers suppressing the same finding at once (P3).** The second insert can
  fail on the key with a 500; catch IntegrityError and re-read (store.suppress_finding).
- [x] **Avro blocks are inflated whole before the budget applies (P2).** Done 2026-11-17:
  before fastavro reads a file, every block is decompressed in 1 MB pieces and counted, never
  held whole; over 256 MB in all (`AVRO_MAX_UNCOMPRESSED`, as for Parquet) the file is refused
  with `extracted_text_limit`. Codecs: null, deflate, bzip2, xz. snappy, zstandard and lz4
  are refused with `avro_codec_not_supported` (no bounded decompressor in the standard library;
  the image has none of their libraries anyway).
- [ ] **Sampled tables: retention sees only the latest sample (P3).** A finding a sample
  missed stays (unverified) and keeps the table's tier, but `asset_entities` reads only the
  latest read, so an entity-based retention rule can stop matching while the tier stays
  Restricted. Decide one rule for both.
- [ ] **Sign-in limits behind a proxy (P3).** Wrong keys are counted per client address, but
  behind the Vite proxy or a TLS terminator every caller has the proxy's address, so the
  10-a-minute limit acts for everyone, as before. Trusting X-Forwarded-For needs a
  configured proxy address first.
- [ ] **Migration 0013 on a large PostgreSQL store (P3).** Its two indexes are built without
  CONCURRENTLY and block writes to `findings` while they build: run it in a quiet window.
- [ ] **Smaller items (P3).** Model manifest: `PII_GLINER2_MODEL_MANIFEST` without a GLiNER2
  path is a TypeError, and symlinked folders are not walked. Lookup only matches the current
  normalization version. `scan_document_split` re-detects each half after the finding limit.
  `serve` starts every change watcher outside the per-job guard (one failing start stops
  the process; the Linux behaviour was not checked). The state-machines review listed
  transitions with no test (paused-worker recovery, alert kinds when every finding is
  suppressed or delivery fails, sign-out of an expired session).

## Needs a decision (from the /loop of 2026-11-15; nothing below was started)

- [x] **CPU-only `torch` in the image.** Done 2026-11-15: on Linux, `uv.lock` takes `torch` from
  the CPU-only index (`[tool.uv.sources]` in pyproject.toml; same version, `2.15.0+cpu`). The
  model-backed image went from 9.85 GB to 1.93 GB (arm64, measured); rules-only stays 556 MB.
  macOS and `pip install` are unaffected. Not measured: an amd64 build.
- [x] **Folder change watch (plan C2).** Done 2026-11-15 for folders. A job with `watch: true`,
  under `privacy-scan serve`, reads a file about two seconds after it stops changing, in a
  "changes" run that reads only the named files. Such a run lists nothing else, so it never makes
  other files look gone, never delays the next full run and does not count towards the periodic
  full rescan. Needs the new optional `watch` extra (`watchdog`, pinned in uv.lock); without it a
  watched job refuses to start. The full run every `interval_minutes` stays the backstop: events
  can be lost, and SMB/NFS shares often deliver none. Not done: `watch` under `privacy-scan run`
  or the Kubernetes CronJob (both are one-shot); the image does not include the extra by default.
- [x] **Auto-discover new sources (plan C3).** Done 2026-11-15 for folders (the only source kind):
  `privacy-scan sources discover --parent DIR --job a.yaml ...` lists the parent's immediate
  folders as covered, partly covered or unscanned. Report only by default; `--template` with
  `--out-dir` writes a job file per unscanned folder (never run, never overwritten). The wider
  read access was recorded in the plan's threat model first. Not considered: a job's
  include/exclude patterns; folders deeper than the first level.
- [x] **Kubernetes manifests against a cluster.** Done 2026-11-15 with `deploy/k8s-check.sh` on a
  throwaway kind cluster: the API server accepts every manifest under the "restricted" pod
  security rules; the migrate Job and a scan from the CronJob complete against PostgreSQL; the
  NetworkPolicy is enforced. Found: with kind's network plugin a new pod's traffic is unfiltered
  for its first moments. Not checked: a managed Kubernetes service or another network plugin.
- [x] **Audit trail for `POST /v1/lookup`.** Done 2026-11-15 (migration 0007, `lookup_events`): who, which data type, how many matches, when; never the value or its fingerprint. `GET /v1/lookups` lists it.
- Done 2026-11-16: SQL, S3, SFTP and SharePoint connectors, schema drift alerts and retention
  rules (plan T10, T11, C4, T12). The G0 volume target was never set, so `sample_rows`
  keeps the plan default of 1000.
- Still waiting on earlier decisions or outside input: DPDP citations (legal review), PDF and image redaction
  (a licence-cleared library), the "Broad" level (model-backed measurements), Indic OCR (pilot
  evidence), custom data types on Configure Detection, a production way to serve the UI behind
  TLS, design-system upstreaming, and the plan's P2 queue (T19).
- Done since this list was written: real browser login, the Redaction Style options (including
  label text and numbered labels), saved policies, the lookup audit trail.
