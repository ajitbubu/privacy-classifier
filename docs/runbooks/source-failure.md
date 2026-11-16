# A run failed or was partial

## What you see
Exit code 5. `privacy-scan runs --job job.yaml` shows the latest run as `failed` (with an
`error_code`) or `partial` (with a `failures` count per code in its summary). If the job has
a webhook, a `run_failed` or `run_partial` alert was sent.

## `failed`: the source could not be listed
| Error code | Meaning | Fix |
|---|---|---|
| `source_root_missing` | The job's `root` does not exist or is not a directory | Check the mount (SMB/NFS shares unmount silently) and the path in the job file |
| `sql_url_secret_unreadable` | The file named by `url_secret` is missing or unreadable | Check the mounted secret |
| `sql_url_invalid` | The secret does not hold a SQLAlchemy URL | Write it as `postgresql+psycopg://user:password@host/db` (or `sqlite:///path`) |
| `sql_driver_missing` | No driver for that database is installed | PostgreSQL needs the `postgres` extra; MySQL, SQL Server and Oracle drivers are not bundled |
| `sql_connect_failed` | The database refused or did not answer | Check host, port, credentials and the egress allowlist. The URL is never printed |
| `sql_catalog_unreadable` | The user cannot list tables | Grant catalogue access (`USAGE` on the schema) |

Nothing was read, so nothing changed: earlier findings stay as they were, and no asset is
marked as gone.

Check and confirm with `privacy-scan sources test --job job.yaml`, which lists the source
and reads its first file without scanning or storing anything.

## `partial`: some assets failed
The run finished; the listed assets failed and the rest were scanned. A failed asset keeps
its earlier findings, shown as `unverified` in the report, with coverage `failed:<code>`.

| Failure code | Meaning | Fix |
|---|---|---|
| `permission_denied` | The scanner's user cannot read the file | Grant read access |
| `asset_vanished` | The file was deleted between listing and reading | None; the next run no longer lists it |
| `file_size_limit` | The file is over the size limit for its type | None today; the file is not scanned |
| `document_parse_failed`, `no_text_extracted` | The file is damaged, encrypted or empty | Inspect the file |
| `symlink_not_followed`, `path_outside_root` | A link points outside the source | Expected: links are never followed |
| `sql_table_unreadable`, `sql_read_failed` | The table could not be described or read (no `SELECT` grant, a broken view, a 60 s statement timeout on PostgreSQL) | Grant `SELECT`, fix the view, or exclude the table |

A failed asset is read again on every run until it succeeds.

## Confirm
`privacy-scan report --job job.yaml` shows coverage `full` for the asset, and the next run
is `completed` with exit code 0.

## Schema drift (databases)
When a table gains or loses a column, a column starts holding an entity it did not hold
before, or a new table appears after the source's first run, the run summary has
`schema_drift` counts and a `schema_drift` alert is sent. It lists masked column names and
entity types, never values. A sampled table's entities only accumulate: a sample that misses
a value is not a change.

## Retention rules
A job with `retention_rules_ref` checks every asset against its rules on every run, using
the run's date, so a file can cross its limit without changing. The run summary counts
`retention.assets_exceeding`; the report's `retention_exceeded` column names the rules.
`clock_unavailable` means the asset has no such date (a column rule on a file, a table
without the column); it is never counted as within. An invalid rules file stops the run
before it starts (exit 2, `retention_rules_invalid` with the field names).

## Database coverage
A sampled table has coverage `sampled:<read>/<total>`; its findings always show as
`unverified`, because rows outside the sample were not read. Coverage `metadata_only` means
no values were read at all: tier `NAME_BASED_CANDIDATE` comes from column names only.

## Never conclude
Zero findings on an asset with coverage `failed:...`, `sampled:...` or `metadata_only` says
nothing about the rest of its content.
