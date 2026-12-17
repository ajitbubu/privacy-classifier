# Verification plan
All tests proposed, not executed. Use existing pytest/ruff/mypy and web test tooling. Inspect pyproject and package scripts in M0; do not claim CI success based on this document.

| Test ID | Suite / target | Cases | Acceptance |
|---|---|---|---|
| F01 | current regression suite | feature off; existing scan/upload/redaction/CLI/vault and finding suppression | AC-01,02 |
| F02 | tests/unit transformation operators | null/empty/drop distinct, Unicode, Decimal negative bins, leap dates/timezone, wrong types, overlapping rules, bounded randomization | AC-02,04 |
| F03 | integration typed copy | read-only credentials, schema/PK/FK/unique/null/data types, unauthorized destinations, snapshot drift, rollback | AC-03,04 |
| F04 | keyed strategy | full HMAC vectors; scope difference, canonicalization, namespace join, rotation and large fixture collision check | AC-05 |
| F05 | vault integration PG | concurrent same value, token conflict, batch reserve, commit, retries, erasure/sweep/rotation races, mismatch, expiry | AC-06,07,19 |
| F06 | encryption | tampered nonce/AAD/tag, unknown key, key scope denial, rotated key, nonce uniqueness, provider outage | AC-08 |
| F07 | risk/aggregate | k/l/t known groups, missing QI, small and complementary cells, differencing over releases | AC-09,11,20 |
| F08 | synthetic optional | schema and constraints, exact/near matches, membership inference, model retention and no egress | AC-10,16 |
| F09 | real-format verification | PDF hidden layers, DOCX metadata, image OCR, JSON nested sensitive content, malformed inputs | AC-11 |
| F10 | API authorization | all routes roles, IDOR, stale grants, CSRF, independent approvals, replay, disabled flags, quota | AC-12,14,15 |
| F11 | audit | no PII/token/key in errors/events/logs/metrics, chain tamper/truncation, sink outage | AC-13 |
| F12 | browser | policy builder conditional fields, keyboard, preview no storage, risks, blocked release, download | AC-15 |
| F13 | CI/offline | no external egress, locked deps, existing jobs unaffected, scanners | AC-16,17 |
| F14 | migrations/DR | latest real baseline upgrade on SQLite/PG, backup restore, tombstone reconciliation | AC-18 |
| F15 | crash/cancel | kill worker before/after vault commit, outbox replay, lease expiry, duplicate key, cancellation vs publication | AC-19 |
| F16 | claim negative | tokenized/HMAC/encrypted output never anonymous based on scan/k; missing reviewer criteria fails closed | AC-20 |

## Fixtures and performance
Synthetic fixtures only: customer_id, age, postcode, email, account, diagnosis category; include repeated identities, rare QI combinations, NULL, negative decimals, multilingual strings, embedded PII in metadata, malformed rows and foreign keys. For k check, two groups of 3 and 1 should yield min k=1, unique fraction=1/4; suppressing rare group must be reflected in counts. Generate 100k, 1m and multi-million row datasets; compare existing throughput, p95 latency, memory high-water, backlog and vault contention to M0 agreed budgets. Exercise bounded queues and multiple workers on PostgreSQL; no benchmark claims without measured results. Fault injection at each durable transition; verify no visible partial output and no shared mapping accidentally erased.

## Commands (confirm actual scripts first)
```bash
uv sync --locked
uv run pytest
uv run ruff check .
uv run mypy --strict src
cd web
npm ci
npm test
npm run build
npm run check:bundle
# run existing E2E script as defined in package.json
```
Keep existing coverage threshold (reviewed baseline 85%) and require new changed branch coverage for authorization and risk decisions. Record command, commit, environment, fixture seed (test-only), result, report path, defects and reviewer. Make no release until critical/high findings fixed, all applicable acceptance evidence signed, and rollback/restore rehearsed.
