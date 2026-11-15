# TODOS

## Deferred from /plan-ceo-review 2026-11-11 (docs/plans/2026-11-11-requirements-gap-plan.md)

- [ ] **Indic-script OCR + Devanagari label detection (E6).** Ship tesseract `hin` (and pilot-chosen
  regional) packs in the image; add Devanagari label regexes to India ID rules in identifiers.py.
  Why deferred: no evidence yet that pilot data is regional-language, and no labelled eval set to
  measure accuracy (CLAUDE.md forbids unmeasured accuracy claims). Interim: `PII_OCR_LANG=eng+hin`.
  Trigger: pilot sample shows regional-language documents AND a synthetic eval corpus exists.

- [ ] **CI + image build (T-CI, P1 before Wave 4).** CI done (2026-11-14); the Docker image build for air-gapped pilots remains.
  - **What:** git remote; CI job running `pytest` + `ruff check .` on SQLite and a Postgres service;
    Docker image build producing a `docker save` tarball for air-gapped pilots.
  - **Why:** eng D2/D15 require store tests on both engines; Wave 4 has no build/publish path.
  - **Pros:** both-engine tests enforced; reproducible pilot install.
  - **Cons:** needs a git hosting decision; CI minutes and secrets to manage.
  - **Context:** repo has no remote (`git remote get-url origin` empty) and no CI config today.
  - **Effort:** human M / CC S. **Priority:** P1 before Wave 4.
  - **Depends on:** choosing a git host. Approved eng D11 in /plan-eng-review 2026-11-12.

## From /plan-eng-review 2026-11-14 (AI Data Discovery upload UI, ~/.gstack/projects/ajitbubu-privacy-classifier/main-eng-review-20261114-001300.md)

- [ ] **Streaming extraction for files over 10 MB (T-LARGE) — now scheduled as Wave 3 (T11, T12).**
  Moved from deferred by eng D2 (build streaming) and D18 (three waves). Wave 3 also raises the
  upload limits and adds the golden-equivalence contract (D11): files under the old limits must
  extract to identical segments, offsets, anchors and warnings.

- [ ] **Real browser login (P1 before any shared deployment).**
  - **What:** session login (users, HttpOnly cookie, CSRF token) in front of the API.
  - **Why:** today the local proxy (web/vite.config.ts) adds one person's API key for everyone who can
    reach 127.0.0.1:5173; audit names come from PII_API_KEYS_FILE, so a shared machine shares an identity.
  - **Context:** eng D5 chose the proxy for local use; CLAUDE.md lists ingress authentication as a
    production gap. The proxy's Host/Origin/CSRF checks (web/src/proxyGuard.ts) stay useful behind login.
  - **Effort:** human ~1 wk / CC ~1 day. **Priority:** P1 before sharing. Approved eng D5.

- [ ] **True PDF text removal and image box redaction (P1, after Wave 2).**
  - **What:** redaction writers for PDF and images that remove the text, not just cover it.
  - **Why:** PDF and image uploads are scanned but reported "Not redacted: format not supported".
  - **Blocked on:** OCR word boxes (positions per word) and a licence-cleared PDF redaction library.
  - **Effort:** human ~3 wks / CC ~2–3 days. **Priority:** P1 after W2. Approved eng D19.

- [ ] **"Broad" confidence level (P3).**
  - **What:** define a looser level than Balanced and measure its recall and precision against
    Balanced on the eval corpus (tests/eval) before it appears in Configure Detection.
  - **Why:** eng D9 shows only Strict and Balanced because model scores are uncalibrated (CLAUDE.md).
  - **Effort:** human ~1 wk / CC ~1 day. **Priority:** P3. Approved eng D20.

- [ ] **Give the UI's additions back to the design system (DT10, P3).**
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

- [ ] **Open product questions from the UI build (awaiting a decision).**
  - Redaction Style options shown in the canvas but not built, because the backend writes four fixed
    styles: asterisk length and character, bracket style, case, "number each value", partial-mask counts.
  - "Scan the Other N Files" after a stop (needs a re-scan of only the not-scanned files).
  - "What Was Redacted" log on Scan Results, and "Download Report" (no report generator yet).
  - Saved policies and custom data types on Configure Detection (no backend).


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
- [ ] **Dense large files hit `finding_limit_exceeded` (P2).** 5,000 findings per 300k-char batch
  (pipeline.py MAX_FINDINGS_PER_DOCUMENT) fails a large CSV with one value per short row. Fails
  explicitly, but decide whether streamed batches should size by findings too.
- [x] **Decisions on stale or mid-rescan findings (P2).** Done: refused (`occurrence_not_current`, `scan_busy`); carry-over uses the newest run with results. `set_occurrence_decision` accepts an
  occurrence from a past run and returns 200 while doing nothing; a decision made during a rescan
  after its batch was saved is not carried; a file that fails on rescan moves `run_id` to a run with no
  occurrences, orphaning earlier decisions (store.py `_carry_decisions`, `record_scan_file`).
- [x] **Preview parses untrusted files in the API process (P2).** Done: source maps and indexes are built in an isolated child. `source_texts` and the large-file
  indexes run openpyxl / python-docx / email parsing in the request thread with no time or memory
  limit (preview.py `_sources`). Move them behind `run_isolated`.
- [ ] **Parser children hold the master storage key (P3, investigate).** The `EncryptedStorage` object
  is pickled into parser children (worker.py `_scan_file`, redaction_service.py `_redact_large`);
  pass a per-object read handle and keep writes in the parent.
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
- [ ] **XLSX header cells holding a detected value are refused, not redacted.** Extraction prefixes each
  data cell with its header, so masking the header changes every row and verification refuses the
  file (safe, but unhelpful).
