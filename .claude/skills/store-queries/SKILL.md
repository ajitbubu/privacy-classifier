---
name: store-queries
description: Read-only questions about the privacy-classifier store (runs, assets, findings, tasks, change checkpoints, saved sources) and recorded evaluation results. Use to answer "how many / which runs / why partial / what did the last scan find" with counts and codes, never values.
---

# Store queries

Category: Data & Analysis. The store is SQLAlchemy Core (`src/pii_app/store/store.py`), SQLite
WAL or PostgreSQL via `PII_STORE_URL`. Here you only read:

- `SELECT` or `Store` read methods; no UPDATE or DELETE, no migration.
- Counts, statuses, codes and ids only; never matched values, text, filenames or tokens.
  Locators are masked; do not unmask them. Never print a store URL holding a password.
- `Store.ensure_source(name, kind)` inserts when the name is new: look it up first.

Match the question and read the linked file:

| The question | Read |
|---|---|
| Which runs, when, why failed or partial, how far | [runs-and-coverage.md](runs-and-coverage.md) |
| What was found, where, by type, standing or retired | [findings.md](findings.md) |
| A ledger run's tasks, workers, deferrals | [ledger-tasks.md](ledger-tasks.md) |
| Change feeds, checkpoints, objects marked gone | [change-feeds.md](change-feeds.md) |
| Upload scans and redactions | [uploads.md](uploads.md) |
| Model and rules accuracy, gates, calibration | [eval-results.md](eval-results.md) |
