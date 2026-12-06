---
name: new-connector
description: Scaffold a new source connector for privacy-classifier scheduled scanning (a SaaS API, database or file store) with its job schema, saved-source form, fake-server tests and runbook. Use when adding a source kind; not for changing an existing connector.
---

# New source connector

Category: Scaffolding & Templates. Start from the closest existing connector and copy its
shape: files (`sharepoint.py`, `gdrive.py`, `s3.py`), tables via REST (`hubspot.py`,
`salesforce.py`: rows through `sql.rows_result`), documents as JSON lines (`mongodb.py`,
`firebase.py`).

## 0. Spec and decisions

Add a gap-plan task (`docs/plans/2026-11-11-requirements-gap-plan.md`) first. Ask the user what
the spec cannot settle: the sign-in method, read scope, sampled versus full, a new extra or
licence.

## 1. The connector: `src/pii_app/connectors/<kind>.py`

- `kind = "<kind>"`, `list_assets()` yielding `AssetRef(locator, filename, digest, metadata)`.
  The digest is the change token: an unchanged object is skipped.
- `read(ref) -> bytes` (at most `MAX_BYTES`, else `AssetReadError("file_size_limit")`); for
  large files `stream(ref)` (gap T116). `probe(ref)` for Test Connection.
- HTTPS through `connectors/http.py` `Http` (https only, no redirects, 429/503 and the shared
  budget, gap T117). Secrets through `read_secret(path, "<kind>_secret_unreadable")`.
- Errors are fixed codes `<kind>_*` (`SourceError` for the source, `AssetReadError` for one
  object). Never put names, ids, tokens or response text in a code or a log.
- Ids from the API go into a URL or query only after a pattern check.
- Locators never carry names that identify people (channel ids, not channel names).

## 2. Wiring (every place a kind is named)

| File | What |
|---|---|
| `src/pii_app/jobs/jobs.py` | a `<Kind>Source(_Strict)` model in the source union, and its branch in `build_connector` |
| `src/pii_app/jobs/saved.py` | the form and secrets classes, sign-in `METHODS`, the label, and the job built from the form |
| `src/pii_app/api/dashboard.py` | its family in `FAMILIES` (and hosting only when certain) |
| `web/src/pages/Sources.tsx`, `web/src/components/SourceMode.tsx` | the kind's name and mode, if the UI lists kinds |
| `pyproject.toml` | an extra only if a new dependency is needed (check its licence) |

Other connectors, their forms and saved sources must not change (people rely on working ones).

## 3. Tests: `tests/integration/test_<kind>_connector.py`

A local fake server (`http.server` in a thread) speaking the API's real shapes. Cover: listing
with paging, unchanged skip, read and size limit, each error code, a token refused once, a job
run through `run_job`, the form in `tests/unit/test_saved_sources.py`. An optional real-account
test in `tests/integration/test_real_services.py`, skipped unless `PII_TEST_<KIND>_*` is set.

## 4. Docs

`docs/runbooks/<kind>.md` (what you need, the job file, how it reads, errors, limits), a line
under connectors in `CLAUDE.md`, the gap-plan entry, and the "Production gaps" sentence while it
has only run against a fake.
