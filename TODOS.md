# TODOS

## Deferred from /plan-ceo-review 2026-11-11 (docs/plans/2026-11-11-requirements-gap-plan.md)

- [ ] **Indic-script OCR + Devanagari label detection (E6).** Ship tesseract `hin` (and pilot-chosen
  regional) packs in the image; add Devanagari label regexes to India ID rules in identifiers.py.
  Why deferred: no evidence yet that pilot data is regional-language, and no labelled eval set to
  measure accuracy (CLAUDE.md forbids unmeasured accuracy claims). Interim: `PII_OCR_LANG=eng+hin`.
  Trigger: pilot sample shows regional-language documents AND a synthetic eval corpus exists.

- [ ] **CI + image build (T-CI, P1 before Wave 4).**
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

