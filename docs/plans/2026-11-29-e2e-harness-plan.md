# End-to-end app harness (gap T72, proposed)

Status: proposed 2026-11-29, not started. Nothing here is built until the user approves it.

## Goal

One harness that brings up the whole application on synthetic data, drives its real flows
(upload, scan, review, redact; sources added in the UI, including a browser sign-in;
scheduled jobs, reports and alerts) and checks the results. It also checks the
non-negotiable rules across the whole stack at once: no value we planted appears in a log,
the store, an API answer or an alert. Fast enough to run before every merge with rules only;
a second profile runs with the model, locally, as the release gate does.

## What exists today

- `web/e2e/` (Playwright): `stack.mjs` starts the real API and worker on a throwaway
  encrypted store (rules only, OCR off), plus the https production server; 25 tests cover the
  upload product: upload, pause/stop, preview, approve, redact, download, styles, policies,
  the document viewer, every rail section, lookup, sign-in, CSRF, the proxy guard.
- Connector fakes (Salesforce org, Graph, Drive, SharePoint Server with NTLM, a jobs fake)
  live inside their pytest files, started per test; the app stack cannot point at them.
- `tests/integration/test_real_services.py` (T58): real accounts when PII_TEST_* is set.
- `scripts/release-gate` (T66): detection accuracy with the model, no app flows.

## Gaps the harness closes

| Gap | Today | With the harness |
|---|---|---|
| Sources added in the UI | unit tests of the routes | add, sign in, test, save, scan, findings, report, in the browser |
| OAuth sign-in (web W43c) | unit tests with a faked token exchange | the browser goes to a fake authorize page and back to /oauth/callback |
| Scheduled scanning | integration tests per module | `privacy-scan run`, `report`, alerts delivered to a local sink |
| Leaks | each module tests its own outputs | one sentinel checks every output of every scenario |
| Failure behaviour | per module | a broken model or connector fails the scan visibly, never zero findings |
| Model, Postgres | not end to end | profiles `model` and `postgres` |

## Architecture

```
                       scripts/e2e  (one entry point: profile, scenarios)
                                 |
        +------------------------+-------------------------+
        |                        |                         |
  Stack launcher           Fake services             Scenario runners
  tests/harness/stack.py   tests/harness/fakes/      pytest -m e2e   (API + CLI)
   temp dir, keys,          salesforce (REST +        Playwright      (UI, web/e2e)
   store, migrate           OAuth authorize)               |
   API, worker, server      graph, drive               drive the stack
   profile: rules|model     sink (webhook, syslog)          |
            sqlite|postgres                                 v
        |                        |                   Leak sentinel
        +-----------+------------+                   tests/harness/sentinel.py
                    v                                 after every scenario: grep
           the real application                       logs, store file, data dir,
           api.py, worker.py, server.py,              API answers, sink payloads
           CLI, connectors                            for the planted values
                                                            |
                                                      junit + summary
```

### 1. Stack launcher (`tests/harness/stack.py`)

What `web/e2e/stack.mjs` does today, in Python, so pytest and Playwright share one launcher:
a temp folder, fresh keys (storage, HMAC ring, source key, named API keys with roles
viewer/reviewer/admin), migrate, then the API, the worker and optionally the https server.
It captures every process's output to a file the sentinel reads, and removes everything on
exit. `stack.mjs` becomes a thin wrapper that runs it, so the 25 existing tests run unchanged.

Profiles:
- `rules` (default): PII_NER_PROVIDER=none, OCR off, SQLite. Every merge.
- `model`: the configured GLiNER2 (and adapter) from the environment; local only, like
  `scripts/release-gate`. Never downloads.
- `postgres`: PII_STORE_URL from PII_TEST_POSTGRES_URL, a throwaway database.

### 2. Fake services (`tests/harness/fakes/`)

The fakes move out of their test files into importable modules that run either inside a test
or as a server the stack points at. The connector tests import them from there: no copy.
- `salesforce.py`: today's `Org` (token, describe, query, files), plus an OAuth
  authorize page that sends the browser back to `/oauth/callback` with a code, and a token
  endpoint that checks the PKCE verifier.
- `graph.py`, `drive.py`: the same for Microsoft and Google sign-in and files.
- `sink.py`: receives alerts by webhook and syslog and keeps them for the sentinel.

All on 127.0.0.1 over plain http (connectors allow http only for local hosts), invented
records only.

### 3. Synthetic data and planted values

Each scenario generates its records and files from invented values, as `web/e2e/fixtures.ts`
does, plus a set of canaries: distinctive values (an email, a phone, a national ID with a
valid checksum) that the harness knows and the app must find but never write out in clear.

### 4. Scenarios

API and CLI (pytest, `tests/e2e/`, marker `e2e`):
1. Upload, scan, review, approve, redact, verify, through the API with each role.
2. Salesforce source by OAuth sign-in: start, fake authorize, callback, test, save, the
   worker scans, findings and report list the planted values by type and masked locator.
3. Salesforce by client credentials, Google Drive, SharePoint Online: save, test, scan.
4. Scheduled job: `privacy-scan run --job` against the fakes, a second run skips unchanged
   assets, `report` in csv/html/jsonl, an alert delivered to the sink.
5. Data-subject lookup finds the planted email by fingerprint; the answer has no value.
6. Failure: a model path that cannot load, a connector that answers 500, a revoked token:
   the scan or source shows the error code; never "completed, 0 findings".
7. Worker stopped mid-scan and restarted: the lease is taken over, no duplicate results.
8. Retention: "Delete Scan Files Now" removes the scan's objects from the data dir.

UI (Playwright, `web/e2e/sources.spec.ts`): scenario 2 in the browser, with the sign-in
window, the panel's "signed in as", Test Connection and Save, and the source's findings.

### 5. Leak sentinel (`tests/harness/sentinel.py`)

After every scenario, fail if any canary (and its normalised forms: digits only, lower case)
appears in:
- the captured output of the API, worker, server and CLI;
- the store file (SQLite) or the store's tables (Postgres);
- the data dir (it holds ciphertext only, so a hit means plaintext reached disk);
- any API answer the scenario received, except the routes that exist to show a value
  (the original view a reviewer asked for, the redacted download), which are listed
  explicitly in one place;
- every payload the sink received.

This checks, for the whole stack, "never log or store matched values" and "never return raw
values by default".

### 6. Runner and reports

`scripts/e2e [--profile rules|model|postgres] [--only <scenario>] [--ui]`: runs the
pytest scenarios, then Playwright with `--ui`. JUnit XML and a one-page summary (scenario,
time, result, sentinel result) in a temp folder. CI's existing e2e job runs
`scripts/e2e --ui` with the rules profile; the model profile is local only.

## Security implications

- Synthetic data only; the harness refuses to start with PII_STORE_URL or PII_DATA_DIR set to
  anything outside its temp folder, so it cannot touch a real store.
- Keys are generated per run, 0600, in the temp folder, removed on exit.
- Fakes listen on 127.0.0.1 only. The OAuth fake is test code and never ships in the image
  (it lives under tests/, which the Dockerfile does not copy; a test checks that).
- No external network: in the rules profile the stack runs with no outbound access needed.
- The sentinel's list of routes allowed to show a value is the one place to review when it changes.

## Plan

Each step is one PR, with tests, `pytest`, `ruff check .`, `mypy` and the existing Playwright
suite passing before it lands.

1. Record T72 in the requirements-gap plan, with this file. Verify: spec traceability test.
2. Stack launcher in Python; `stack.mjs` wraps it. Verify: the 25 Playwright tests pass
   unchanged; the launcher removes its temp folder on success, failure and Ctrl-C.
3. Fakes moved to `tests/harness/fakes/`; Salesforce gains the OAuth authorize and PKCE
   token endpoints; the sink. Verify: every connector test passes importing them; a test of
   the fake's PKCE check.
4. Leak sentinel, with a test that plants a value in a log line and sees it fail.
   Verify: it passes on the existing flows; it fails on a deliberate leak.
5. API and CLI scenarios 1-8. Verify: all pass on the rules profile; scenario 6 fails if a
   model error is turned into zero findings (checked by a test that patches that in).
6. UI scenario for the Salesforce sign-in. Verify: passes headless and headed.
7. `scripts/e2e`, the `model` and `postgres` profiles, docs/runbooks/e2e-harness.md, CI job
   switched to `scripts/e2e --ui`. Verify: one local run of each profile, recorded.

Rough size: steps 2-4 about two days, 5-6 about three, 7 one.

## Optional later: an AI exploratory layer (OpenAI), not part of T72

The user mentioned the OpenAI API. An agent could drive the UI through Playwright on the
harness's synthetic stack, try paths no scenario covers, and propose new scenarios, which a
person turns into deterministic tests. Conditions, if wanted:
- It needs explicit approval and a spec change first: CLAUDE.md forbids external calls
  without approval.
- Only against the harness stack with synthetic data; the page text it sees is invented, but
  it still leaves the machine, so never with the `model` profile's corpora or any real data.
- It never decides pass or fail; the deterministic scenarios and the sentinel do.

Recommendation: build T72 first; decide on this layer after, with the gaps T72 leaves.

## Open questions

1. CI cannot run Actions today (billing); until it can, `scripts/e2e` is run locally before a
   merge. Acceptable?
2. Which connectors in scenario 3 beyond Salesforce: all with fakes, or Salesforce, Drive and
   SharePoint Online first?
3. Is the optional OpenAI layer wanted at all?
