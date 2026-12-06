# A ledger run misbehaves

Ledger runs (gap T114, PostgreSQL only): `privacy-scan run --job a.yaml --ledger` queues a
discovery task (so do a plain `run` and `serve` of a job with `ledger: true`, file shares and S3
only, gap T130, and `serve --ledger` for every job, gap T129); `python -m pii_app.worker --role all` workers claim tasks (SKIP LOCKED) and the
run finishes when no task is ready or claimed.

1. Task counts by status: `Store.task_counts(run_id)` (ready, claimed, done, failed, dead).
2. Match:

| What you see | Cause |
|---|---|
| tasks stay `ready`, nothing claims them | no worker running, or workers on another store; `ledger_key_not_configured` if `PII_LEDGER_KEY_FILE` is missing |
| tasks `dead`, `task_attempts_exhausted` | a worker died on that object 3 times (memory, a parser crash); the run ends partial |
| `task_worker_lost` | a worker stopped beating; the task went back to ready |
| `ledger_config_mismatch` | a worker with other detection settings or copybook files than the run's (`scan_config_hash`, gap T125); align settings or stop that worker |
| `ledger_ref_missing`, `ledger_ref_unreadable` | a sealed reference missing, or another ledger key |
| run `failed` with the discovery's code | the listing failed: see [connector-errors.md](connector-errors.md) |
| `ledger_unsupported` at start | the job uses `transform.after_each_run` (bulk discovery stays read only, gap T128: run `privacy-scan transform --job` when the copy is wanted). Alerts, retention rules, copybooks, change feeds and watch jobs work (gap T122-T126, T129: `serve --ledger` keeps the watch); a changes run is always a plain `run --changes` |

3. Deferred tasks waiting on a provider: see [throttling.md](throttling.md).
4. A run whose workers all stopped keeps its lease until stale; a new run then marks it
   `abandoned`.
