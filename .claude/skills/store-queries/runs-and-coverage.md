# Runs and coverage

Tables: `sources` (name, kind), `runs` (source_id, status, kind, started_ms, finished_ms,
summary JSON, error_code, control, assets_total, assets_done, findings_found), `leases`,
`job_sources` (scheduled jobs and schedules), `folder_sources` (sources saved in the UI).

- CLI: `privacy-scan runs --job job.yaml`, `privacy-scan report --job job.yaml --format summary`.
- Statuses: running, completed, partial, failed, paused, stopped, resumed, abandoned,
  skipped_locked, queued (ledger); changes runs: changes, changes_partial, changes_waiting.
  `kind` is null for a full run, "changes" for a changes run.
- `summary`: `assets` (scanned, skipped_unchanged, failed), `failures` (code -> count),
  `new_findings`, `full_rescan`, `changes` (read, removed), `ledger` (tasks).
- Coverage per object: `assets.coverage` (full, sampled, reading:k/n, column names only,
  failed:<code>).

```sql
SELECT r.status, r.error_code, r.started_ms, r.finished_ms
FROM runs r JOIN sources s ON s.id = r.source_id
WHERE s.name = :name ORDER BY r.started_ms DESC LIMIT 10;
```

Times are epoch milliseconds; convert for the answer.
