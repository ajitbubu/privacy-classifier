# Ledger tasks (PostgreSQL only)

Table `tasks`: run_id, kind (discover | read), status (ready, claimed, done, failed, dead),
claimed_by, heartbeat_ms, attempts, deferrals, not_before_ms, error_code, outcome JSON.
`ref_sealed` is sealed under the ledger key: never try to read it.

- `Store.task_counts(run_id)`: every status with its count.
- Waiting on a provider: `status = 'ready' AND not_before_ms > now` with `deferrals > 0`.
- Who works: `claimed_by` with fresh `heartbeat_ms`; stale claims are swept back to ready (or
  dead after 3 attempts) by the next worker's step.
- Outcomes: `outcome->>'result'` (scanned, skipped_unchanged, failed) and `outcome->>'failure'`.

```sql
SELECT status, COUNT(*), SUM(deferrals) FROM tasks WHERE run_id = :run GROUP BY status;
```

`run_credentials` and `provider_budgets` hold sealed tokens and digests: count rows, never
decode them.
