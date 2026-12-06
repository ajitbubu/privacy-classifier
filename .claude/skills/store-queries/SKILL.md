---
name: store-queries
description: Read-only questions about the privacy-classifier store (runs, assets, findings, tasks, change checkpoints, saved sources) and recorded evaluation results. Use to answer "how many / which runs / why partial / what did the last scan find" with counts and codes, never values.
---

# Store queries

Category: Data & Analysis. The store is SQLAlchemy Core (`src/pii_app/store/store.py`), SQLite
WAL or PostgreSQL via `PII_STORE_URL`. Every write goes through `Store`; here you only read.

## Rules

- Read only: `SELECT`, or `Store` read methods. No UPDATE or DELETE, no migration.
- Return counts, statuses, error codes and ids. Never matched values, document text, filenames
  or tokens. Locators are masked already; do not try to unmask them.
- Never print `PII_STORE_URL` when it holds a password.
- `Store.ensure_source(name, kind)` inserts a source when the name is new: look the name up in
  `sources` first.

## Tables worth knowing

| Table | What |
|---|---|
| `sources`, `job_sources`, `folder_sources` | scheduled sources, their schedules, sources saved in the UI |
| `runs` | one row per run: status (running, completed, partial, failed, paused, stopped, abandoned, changes, ...), summary JSON, error_code, control |
| `leases` | one per source: generation, holder run, heartbeat (see docs/runbooks/stuck-lock.md) |
| `assets` | a source's objects: masked locator, coverage, `removed_run_id` (gone by a change feed) |
| `findings` | per asset and entity: tier, score; status across runs in jobs/diff.py |
| `tasks` | ledger runs (PostgreSQL): ready, claimed, done, failed, dead; deferrals |
| `change_checkpoints`, `provider_budgets`, `run_credentials` | change feeds, shared Retry-After, sealed shared tokens (never readable) |
| `scans`, `scan_files`, `occurrences`, `redaction_runs` | upload scans and redaction |

## Entry points

```bash
privacy-scan runs --job job.yaml                    # a job's runs and coverage
privacy-scan report --job job.yaml --format summary
```

In Python, `Store(url)` read methods: `unlisted_asset_ids(source_id)`, `findings_for_source`,
`change_checkpoint(source_id)`, `task_counts(run_id)` (ledger), `run_job_state(run_id)`.

## Evaluation results

`data/gold/model/results/*.json` (model runs; `release.json` is the release gate) and
`docs/eval/` (recorded measurements, `calibration.json`). Gates are in `config/eval_gates.yaml`.
