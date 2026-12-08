# Store errors

## What you see
`Store error: <code>` and exit code 3, from any `privacy-scan` command, or the API or
worker failing at startup.

| Code | Meaning | Fix |
|---|---|---|
| `store_url_missing` | `PII_STORE_URL` is not set | Set it |
| `store_url_invalid`, `store_engine_unsupported` | The URL is malformed, or not SQLite or PostgreSQL | Correct the URL |
| `store_unavailable` | The database cannot be reached | Check the database, network and credentials |
| `store_not_migrated` | The schema has never been created | Run `privacy-scan migrate` |
| `store_schema_version_mismatch` | The schema and the code are at different versions | See below |
| `migration_downgrade_would_merge_findings` | `migrate --to` below 0050 was refused: findings in the store differ only by record identity (sap R11), and the older schema would have to merge them. Nothing changed | Restore the backup taken before the upgrade instead, or stay at 0050 or later |

## Upgrading
Migrations only go forward. There is no downgrade.

1. Stop `privacy-scan serve`, the API and the worker.
2. Back up the database.
   - SQLite: with everything stopped, copy the `.db` file together with its `-wal` and
     `-shm` files if they exist.
   - PostgreSQL: `pg_dump`.
3. Run `privacy-scan migrate` with the new version of the code.
4. Start the processes again.

### Migration 0013 on a large PostgreSQL store
0013 builds two indexes on `findings` (`ix_findings_digest`, `ix_findings_first_seen`)
without `CONCURRENTLY`, and adds a column to `runs` and `sessions`, all in one
transaction. Until it commits:
- nothing can write to `findings` (reads still work);
- nothing can read or write `runs` or `sessions`: a scan cannot record progress, and the
  API cannot check a sign-in.

The build time grows with the size of `findings`. It has not been measured. Before
upgrading, see how large the table is:

```sql
SELECT pg_size_pretty(pg_total_relation_size('findings')), count(*) FROM findings;
```

Then follow the steps above, with everything stopped, at a time when no scan is due:
- With `privacy-scan serve`, stop it.
- On Kubernetes, the chart's migrate Job runs before the upgrade (a Helm hook), even while
  a scheduled scan is running. Suspend the CronJob first, wait until no scan pod runs,
  upgrade, then resume it:
  ```bash
  kubectl -n privacy-classifier patch cronjob privacy-scan -p '{"spec":{"suspend":true}}'
  kubectl -n privacy-classifier get pods -l app.kubernetes.io/name=privacy-scan   # until none run
  helm upgrade ...                                                               # runs migrate
  kubectl -n privacy-classifier patch cronjob privacy-scan -p '{"spec":{"suspend":false}}'
  ```
  `helm upgrade` waits for the migrate Job; on a large store, give it a `--timeout` longer
  than the 5-minute default.

SQLite stores are not affected in the same way: SQLite locks the whole database during any
migration, and everything is already stopped.

## `store_schema_version_mismatch`
- Code newer than the schema (the usual case after an upgrade): run `privacy-scan migrate`.
- Schema newer than the code (an old version started against an upgraded database): deploy
  the newer code. Do not migrate; the old code cannot.

## A migration failed part-way
1. Do not start the scanner.
2. Note the error.
3. Restore the backup from step 2, and run the previous version until the cause is fixed.

On PostgreSQL a failed migration is rolled back as a whole. On SQLite, restore the backup.

## Rolling back a release
Restore the backup taken before the migration, then deploy the previous version. Everything
recorded since the backup is lost: runs, findings, and reviewers' suppressions and
decisions.

## Confirm
`privacy-scan runs --job job.yaml` returns without a store error.
