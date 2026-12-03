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

- [x] **Streaming extraction for files over 10 MB (T-LARGE) — now scheduled as Wave 3 (T11, T12).** Done earlier (checkbox was stale; confirmed 2026-11-15): extract_stream handles TXT, LOG, JSONL, CSV, XLSX and PDF up to 2 GB, tests/unit/test_streaming_extract.py.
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
  - Serving the built UI in production: done 2026-11-18 (pii_app.server over https,
    deploy/compose.upload.yaml, nginx and Caddy examples; docs/plans/2026-11-17-tls-ui-serving-plan.md).

- [x] **True PDF text removal and image box redaction (P1, after Wave 2).** Done 2026-11-15, with
  no change to how files are scanned.
  - **Images (PNG, JPEG, TIFF):** redact_image.py covers the words of each approved finding with
    solid black boxes, placed from Tesseract's word boxes, which must match the scan's text word
    for word or the file is refused. Metadata is dropped.
  - **PDF:** since 2026-11-29 (gap T71) pages stay vector: the text objects holding a redacted
    character are removed from the page (so text under a box is removed, not covered) and their
    area becomes an image patch with the box; the rest keeps its fonts. Rotated pages, pages with
    Form XObjects and text with /ActualText become whole-page images. Kept words of a patched line
    and image pages' text are an invisible, searchable layer (gap T69). A page read as text is placed from
    PDFium's character boxes, whose characters must be the scan's characters in order (else
    refused); a page read with OCR is handled as an image. Pictures on text pages, annotations,
    form fields, document information, bookmarks, links and attachments are not carried over.
  - **Both:** checked on the saved bytes (each box black; with OCR on, the covered text can no
    longer be read there). Every style is drawn as a black box and the file's result says so.
  - **Limits:** a redacted line is an image (it is not selectable as the original was; its
    words are searchable); in the copy's text the kept words of a patched line come after the
    page's other text; a PDF whose text PDFium orders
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
    Done 2026-11-27: editing a saved policy or a custom data type in place (web W50); trying a
    pattern against sample text before saving it (web W51).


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
  the between-batch pause/stop tests can fire before any batch is saved (tests/unit/test_worker.py).
- [x] **XLSX header cells holding a detected value are refused, not redacted.** Done 2026-11-15, and
  for CSV too (small and streamed), which had the same defect. Extraction prefixes each data cell
  with its header, so masking the header changes every row; the writers now expect the changed
  label in each data row and place the masks after it.

## From plan T12 (2026-11-16)

- [ ] **DPDP citations: legal review (P1 before a DPDP claim in front of a customer).** The
  DPDP_INDIA mappings in policy.py cite the Act on MeitY's site with s. 2(f) (child: under 18)
  and s. 9 (children's data) and say the Act has no separate sensitive category. These read
  right but no lawyer has checked them, so `citation_verified` stays false and every mapping
  says Candidate. Needs: a reviewer's sign-off recorded with the policy version. Since
  2026-11-29 (gap T70) there is a place for it: add a Review to policy/reviews.py REVIEWS for the
  current POLICY_VERSION and DPDP_INDIA; `privacy-scan policy status` shows it.
- [x] **`doc_created` retention clock (P3).** Done 2026-11-19: extract/properties.py reads a
  PDF's /CreationDate and the dcterms:created core property of DOCX and XLSX (defusedxml; a
  core part over 64 KB is not read); the date is kept with the asset (`created_ms`), so an
  unchanged file is not read again, and a file read before this clock existed is read once for
  it. Untrusted metadata: a missing or unreadable date, or one after the run's date, reports
  clock_unavailable. Other file types and tables have no such clock.

## From plan T19 (2026-11-16)

- [x] **Mainframe files beyond one fixed layout (P3).** Done 2026-11-19, except DB2 for i
  (below). Variable-length records (2026-11-17): a copybook rule's `record_format: rdw`
  (RECFM=V) or `bdw` (RECFM=VB); each record must be exactly the copybook's length; spanned
  records (VS/VBS), extended BDWs and malformed descriptors fail with `record_descriptor_invalid`.
  Several record types (2026-11-19): REDEFINES is decoded in every layout of the bytes; a
  layout that does not decode is left out for that record, and a record no layout decodes fails
  the file. The copybook does not say which layout a record uses, so text views of packed
  bytes are scanned too (no values, at worst noise). OCCURS m TO n DEPENDING ON: one table, the
  record's last item, counted by an earlier whole-number field; rdw/bdw only (a fixed file
  stores every occurrence, and the ones past the counter would go unscanned). Files over 10 MB
  are read record by record (FsConnector.open, Layout.stream) up to the streamed limit (2 GB).
  Not tested against a file from a real mainframe.
- [x] **DB2 for i (P3).** Built 2026-11-21 as gap T53 (user decision: JTOpen, the open-source
  JDBC driver, not IBM's licensed ODBC driver): connectors/db2i.py, `kind: db2i`, the `ibmi`
  extra, Java and the pinned jar in the image only with EXTRAS ibmi. Tested against a
  JDBC-shaped fake and, in deploy/smoke.sh, the driver loading through JPype; never against
  a real IBM i system (docs/runbooks/db2-for-i.md).
- [x] **Install the Helm chart on a cluster (P2).** Done 2026-11-17 on kind:
  deploy/helm-check.sh (a CI job) installs it, runs one scan from its CronJob, upgrades and
  uninstalls it. It found two things, fixed: a succeeded migrate hook Job stayed after
  uninstall (now deleted on success), and the README offered `namespace.create: true` for
  an install, which cannot work (the namespace and secret must exist first). Not checked:
  a managed Kubernetes service, a failed migrate hook.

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
- [x] **One failing alert destination resends to the others (P3).** Done 2026-11-17: each
  destination that accepts an event is recorded (alert_events.delivered_to, migration 0015;
  keys are hashes, never URLs or addresses), a retry sends only to the rest, and the event is
  acked once all have it. A destination added to the job later still gets pending events.
  Attempts are not capped: a destination that never recovers keeps its events pending.
- [x] **Two reviewers suppressing the same finding at once (P3).** Done 2026-11-17:
  store.suppress_finding inserts first and treats the key conflict as "already suppressed",
  returning the first reviewer's row (PostgreSQL; SQLite writers were already serialized).
- [x] **Avro blocks are inflated whole before the budget applies (P2).** Done 2026-11-17:
  before fastavro reads a file, every block is decompressed in 1 MB pieces and counted, never
  held whole; over 256 MB in all (`AVRO_MAX_UNCOMPRESSED`, as for Parquet) the file is refused
  with `extracted_text_limit`. Codecs: null, deflate, bzip2, xz. snappy, zstandard and lz4
  are refused with `avro_codec_not_supported` (no bounded decompressor in the standard library;
  the image has none of their libraries anyway).
- [x] **Sampled tables: retention sees only the latest sample (P3).** Done 2026-11-17, one
  rule for both: a sample proves no absence. On a partial read, a rule's `entities` also
  match what earlier reads found (asset metadata `retention_entities`), as the tier keeps
  them; a complete read resets them. A column-clock rule on a partial read with no old row
  in the sample is `not_verified`, not `within` (old rows in a sample still mean `exceeds`).
- [x] **Sign-in limits behind a proxy (P3).** Done 2026-11-17: the client address comes
  from uvicorn's proxy-header handling, which trusts X-Forwarded-For only from
  `--forwarded-allow-ips` (default 127.0.0.1) and takes the rightmost address a trusted proxy
  did not add. Behind a TLS terminator, set it to that proxy (README "Sign-in"). The local
  Vite proxy now drops the X-Forwarded-* values a browser sent and names the address that
  connected: before, uvicorn trusted it as 127.0.0.1, so a caller could pick a new address
  for every guess (the 100-a-minute ceiling still held).
- [x] **Migration 0013 on a large PostgreSQL store (P3).** Its two indexes are built without
  CONCURRENTLY and block writes to `findings` while they build: run it in a quiet window.
  Done 2026-11-17: docs/runbooks/migration-failure.md says what it locks, how to size
  `findings` first, and how to suspend the CronJob around a Helm upgrade. The migration is
  unchanged (it has shipped); its build time is not measured.
- [x] **Smaller items (P3).** Done 2026-11-17: lookup and normalization versions. Decided:
  rescan, not versioned normalizers. A version change already makes each job's next run
  rescan (the version is in scan_config_hash); until then /v1/lookup names the sources whose
  current findings of that type are under an older version (`awaiting_rescan`), so no match
  there is not read as absent. Also done 2026-11-17: tests for the transitions the state-machines review listed (a scan left
  pausing by a dead worker ends paused and resumes; an alert whose findings were all
  suppressed is closed, not sent; delivery failure is tracked per destination; signing out
  of an expired session is refused and signing in again works). `scan_document_split` applies the finding limit to each segment in one
  pass, so a dense document is no longer detected again in halves (each segment goes through
  the model once). A GLiNER2 manifest without a model path fails with
  `model_manifest_without_model_path` (was a TypeError); a linked folder in a model directory
  is refused (`model_directory_has_linked_folder`: its files were never checked); `serve`
  starts each change watch on its own, so one that fails is reported on stderr (job and
  error type) and its job keeps its full runs, instead of the process stopping. Not checked:
  the Linux inotify behaviour itself.

## From /review of PR #8, 2026-11-20 (deferred by decision; the other findings were fixed on the branch)

- [x] **Folder tokenize writes vault rows before the copy is accepted (P3).** Done 2026-11-21:
  a folder copy's tokens are chosen in a `vault.TokenBatch` (reads only) and written in one
  transaction after the copy is written, so a refused file leaves no rows. If the vault changed
  in between (erased, swept, or another token for the value), nothing is written and the copy
  is deleted (`vault_token_conflict`). Uploads too, done 2026-11-22: `redaction_service`
  chooses an upload file's tokens in a batch and commits it only after the copy is written and
  re-scanned (both writers); a refused file leaves no rows, a conflict deletes the copy
  (`not_redacted`, `vault_token_conflict`). Hardened 2026-11-22 (/review of PR #10): folder
  copies save their tokens just before the copy is written (an interrupted write leaves rows
  that expire, never a copy with unsaved tokens) and a file with no token never touches the
  vault; commit reads a batch's rows in one query, writes them in lookup order (no deadlock
  between batches), treats a renewal whose row went meanwhile as a conflict, and refuses new
  values when an erasure of their data type was audited since the batch began
  (`vault_value_erased`, never retried); a conflict is retried once; `Vault.tokenize` is gone (the batch is the only writer).
- [x] **The transform step drops copies of tables the source stops listing (P3).** Done
  2026-11-21: a run where one of the job's schemas holds no table or view at all (before
  include/exclude; mistyped or dropped, or on some databases a lost privilege) drops nothing
  and counts the kept copies (`tables_kept_unlisted`); a failed drop is counted
  (`drop_failures`) and no longer fails a run whose tables were written; since /review of
  PR #10 it makes the transform partial (`ok` false, exit 1). Kept by design (gap T52e): an include/exclude edit drops the
  copies of tables no longer selected. The registry table stays trusted, now stated in
  sql_copy.py: give the target connection rights in the target schema only.
- [x] **An "ISBN:" label skips the card rules for 978/979 numbers (P3, theoretical).**
  Closed 2026-11-21 without a rule change: `isbn13` takes exactly 13 digits starting 978 or 979,
  a length and range no card scheme issues (13-digit card numbers are Visa, starting 4; Troy's
  979 range is 16 digits). Keeping a card finding beside the skip would bring back the ISBN
  false positive gap T52b removed. tests/unit/test_followups.py now pins the narrowness: a
  labelled number of any card's shape (16 or 19 digits from 978/979, a 13-digit Visa) is still
  a card candidate.

## From /plan-ceo-review of the UI redesign, 2026-11-27 (docs/plans/2026-11-27-ui-redesign-plan.md)

- [x] **Person lookup over uploads (P2).** Done 2026-11-28: POST /v1/lookup also answers
  `uploads` (each upload file whose current results hold the value: scan, masked file name,
  places) and `uploads_awaiting_rescan`, apart from the source matches (web K15), for upload
  scans still holding their files; deleting the files removes their occurrences, so a deleted
  upload is never found. The lookup trail counts source findings plus upload files. The screen
  lists them under "In Upload Scans", each linked to the file's Detection Review, and says what it
  searches. Tests: tests/unit/test_lookup.py, Lookup.test.tsx, e2e flow 10b. Was: deferred by decision R6 (D12): the lookup screen
  (web W56, E3) searches scheduled sources only, as POST /v1/lookup does
  (src/pii_app/api/routes.py:2049), and says so on screen. An upload scan still holding files
  (up to PII_RETENTION_DAYS, 7 by default) is not searched, so a person's value there is not
  found. Needs: a keyed fingerprint match over upload findings, under the K8 and K15 rules, and
  tests; then the screen drops its "uploads are not searched" line.

## From /plan-eng-review of the Data Inventory, 2026-11-29 (docs/designs/data-inventory.md)

- [ ] **Persona home screens (P3).** Deferred in the eng review (D9): with only the DPO persona, a
  setting would choose between one home screen and the current one.
  - **What:** a persona per person (DPO, security, legal, analyst) that chooses the home screen and
    default views. It grants nothing: roles stay viewer < reviewer < admin (memo premise 5).
  - **Why:** "persona basis" was the user's first ask (office hours, 2026-11-29).
  - **Pros:** a recorded place to restart once a second persona exists. **Cons:** a per-actor
    settings table and migration (with downgrade), a picker, and a home screen per persona.
  - **Context:** build after the 5 DPO demos (docs/memos/data-inventory-dpo.md, KILL/CONTINUE
    2026-12-13) if they validate the inventory; start in web/src/shell (TopBar, Sidebar) and store.py.
  - **Depends on / blocked by:** the Data Inventory shipping; the memo's KILL/CONTINUE result.

## From /plan-design-review of the Data Inventory, 2026-11-29 (docs/designs/data-inventory.md)

- [x] **Write a DESIGN.md (P3).** Done 2026-11-29 by /design-consultation: DESIGN.md at the repo
  root (open DESIGN.md format), with a CLAUDE.md pointer. Was: approved in the design review (D22): the repository had no
  DESIGN.md, so every design review and new page re-derived the look from code and old plans.
  - **What:** one DESIGN.md holding the app's design rules: type (Inter 13/14 px body, 20/24 px
    titles, JetBrains Mono for shapes and IDs), density (36 px rows, right-aligned numbers),
    colour (graphite neutrals, one accent, category dots; completed and "none found" grey, never
    green), badges from status/badges.tsx only, surfaces not cards, motion, breakpoints.
  - **Why:** the rules live in three places today: docs/plans/2026-11-27-ui-redesign-plan.md §1,
    web/src/styles/tokens.css and the header comment of web/src/status/badges.tsx.
  - **Pros:** reviews and builders calibrate against one file. **Cons:** one more document to keep
    in step with tokens.css.
  - **Context:** start with /design-consultation, seeded from the three sources above; keep tokens
    in tokens.css as the values and cite them by name.
  - **Depends on / blocked by:** after the 5 DPO demos (2026-12-13); nothing blocks it.


## From /qa of feat/w99-design-gaps, 2026-12-03 (deferred lows; ISSUE-001 to 003 were fixed on the branch)

- [ ] **"So far" copy after a scan has finished (P3, ISSUE-004).** Scan Progress on a completed scan says
  "Findings so far 8", "Files failed 0 · see table" and Speed "— files / min"; the Scans list's Completed
  tab has a "Findings So Far" column. Once a scan is done these read as "Findings", no pointer when 0
  failed, and no speed tile (or the average).
- [ ] **Add Source category tabs hide HR and Chat at the drawer's width (P3, ISSUE-005, web W105).** The
  strip scrolls (overflow-x auto, arrow keys reach every tab) but nothing shows there is more than the cut
  edge: a fade or wrapping the tabs.
- [ ] **Overview's category caption (P3, ISSUE-006).** "Light bar is everything found" describes the track,
  which is full width on every row, 0 / 0 included; the fill is the redacted share. Say "Bar fills with the
  share redacted", or draw the found bar to scale.
- [ ] **Configure shows Custom twice (P3, ISSUE-007).** The Custom group's empty state ("You haven't added
  any custom data types yet" + Add Custom Data Type) sits right above a separate "Custom Data Types" card
  saying the same thing.
