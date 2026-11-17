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

## Upgrading
Migrations only go forward. There is no downgrade.

1. Stop `privacy-scan serve`, the API and the worker.
2. Back up the database.
   - SQLite: with everything stopped, copy the `.db` file together with its `-wal` and
     `-shm` files if they exist.
   - PostgreSQL: `pg_dump`.
3. Run `privacy-scan migrate` with the new version of the code.
4. Start the processes again.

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
