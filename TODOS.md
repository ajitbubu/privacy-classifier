# TODOS

## Deferred from /plan-ceo-review 2026-11-11 (docs/plans/2026-11-11-requirements-gap-plan.md)

- [ ] **Indic-script OCR + Devanagari label detection (E6).** Ship tesseract `hin` (and pilot-chosen
  regional) packs in the image; add Devanagari label regexes to India ID rules in identifiers.py.
  Why deferred: no evidence yet that pilot data is regional-language, and no labelled eval set to
  measure accuracy (CLAUDE.md forbids unmeasured accuracy claims). Interim: `PII_OCR_LANG=eng+hin`.
  Trigger: pilot sample shows regional-language documents AND a synthetic eval corpus exists.

- [ ] **Streaming extraction for files over 10 MB (T-LARGE, P2).**
  - **What:** page/chunk streaming extraction for PDF, XLSX and text above `MAX_BYTES` (extract.py:12).
  - **Why:** real file shares hold many >10 MB documents; today they are reported `coverage=failed(limit)`.
  - **Pros:** coverage on real shares; no silent gaps (already reported, just not scanned).
  - **Cons:** parser memory/time risk; needs isolated parser workers (CLAUDE.md production gap).
  - **Context:** pilot plan A2 chunks extracted text but still loads whole files; start from extract.py PDF loop.
  - **Effort:** human L / CC M. **Priority:** P2.
  - **Depends on:** Wave 1 chunking (A2), isolated parser workers. Approved D27 in /plan-ceo-review 2026-11-11.

- [ ] **CI + image build (T-CI, P1 before Wave 4).**
  - **What:** git remote; CI job running `pytest` + `ruff check .` on SQLite and a Postgres service;
    Docker image build producing a `docker save` tarball for air-gapped pilots.
  - **Why:** eng D2/D15 require store tests on both engines; Wave 4 has no build/publish path.
  - **Pros:** both-engine tests enforced; reproducible pilot install.
  - **Cons:** needs a git hosting decision; CI minutes and secrets to manage.
  - **Context:** repo has no remote (`git remote get-url origin` empty) and no CI config today.
  - **Effort:** human M / CC S. **Priority:** P1 before Wave 4.
  - **Depends on:** choosing a git host. Approved eng D11 in /plan-eng-review 2026-11-12.
