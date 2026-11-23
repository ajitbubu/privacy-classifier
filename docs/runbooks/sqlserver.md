# SQL Server sources

A scheduled job scans the tables of a SQL Server database with `source: {kind: sql}`, the same
connector as PostgreSQL, MySQL and Oracle (gap T62). Each table or view is one asset, read as
rows: column names are the finding paths, and drift alerts and retention by column work as they
do for the other databases.

Tested against SQL Server 2022 in Docker (`mcr.microsoft.com/mssql/server:2022-latest`;
`tests/integration/test_sql_connector.py` with `PII_TEST_MSSQL_URL`, and `PII_TEST_MSSQL_CA` for
the certificate checks).

## What you need

- **The `mssql` extra** (pymssql, LGPL-2.1, used unmodified as a library; its wheels bundle
  FreeTDS): `pip install -e ".[mssql]"`, or the image built with
  `--build-arg EXTRAS="gliner2 postgres mssql"`. A URL with no driver named (`mssql://...`) uses
  it, never pyodbc.
- **A login that can only read** the tables to scan:
  ```sql
  CREATE LOGIN scanner WITH PASSWORD = '<password>';
  USE crm;
  CREATE USER scanner FOR LOGIN scanner;
  ALTER ROLE db_datareader ADD MEMBER scanner;   -- or GRANT SELECT on each table or schema
  ```
  SELECT on a table also lets the login see its row count in `sys.partitions`; nothing more is
  needed.
  SQL Server has no read-only session. The scanner never commits: any statement it runs ends
  rolled back. But the grants are what keep it from writing.
- **The connection URL in a file** only the scanner's user can read, mounted as a secret:
  `mssql://scanner:<password>@db1.internal:1433/crm`.
  - **TLS is checked by default** (`encrypt=verify`). The server's certificate must be signed by
    an authority this machine trusts, and must name the host in the URL. For a private CA, add
    `tls_ca=/run/secrets/sqlserver-ca.pem`.
  - `encrypt=require` encrypts without checking the certificate (a server's self-signed one).
  - `encrypt=off` is plaintext: use it only on a network you control.
  - FreeTDS, inside pymssql, checks a certificate only when a config file names the
    authorities. For `verify`, the scanner writes that file itself: a private file with one
    section per server. `FREETDSCONF` points the process at it.
- Windows (integrated) authentication is not supported: use a SQL Server login.

In the web UI: Sources, "SQL database", Set up, Database "SQL Server". TLS "Encrypted,
certificate checked" is `verify`.

## The job file

```yaml
version: 1
name: crm-sqlserver
source:
  kind: sql
  url_secret: /run/secrets/sqlserver.url
  schemas: [dbo, sales]           # default: the login's default schema
  include: ["*"]                  # table or schema.table patterns
  exclude: ["dbo.audit_*"]
  mode: sampled                   # sampled | full | metadata_only
  sample_rows: 1000
interval_minutes: 1440
```

Then run `privacy-scan sources test --job crm-sqlserver.yaml`. It lists the tables and reads
one row.

## How it reads

- **sampled:** the newest rows by primary key, then random rows, `sample_rows` in all. A table
  that `sys.partitions` counts at over 1,000,000 rows is not counted with `count(*)`: the total is
  that count (coverage `sampled:1000/~2500000`). Random rows are those a
  `RAND(CHECKSUM(NEWID()))` filter keeps, in one pass over the table.
- **full:** every row. A table over the extraction limit is refused (`sql_table_too_large`),
  never cut short.
- **metadata_only:** column names only, no values read.
- **Binary columns** are skipped and listed, and the table's coverage is then
  `partial:binary_columns_skipped`. That covers VARBINARY and IMAGE, and also columns whose
  values come back as bytes (ROWVERSION, geography, geometry).
- **Time limit:** each statement stops after 60 s, and a login after 15 s.
- The login asks for read-only intent (`ApplicationIntent=ReadOnly`). In an availability group
  with read-only routing, it is sent to a readable secondary.
- **Every run reads every table again,** because rows change in place.

## A transformed copy

SQL Server is a source only. `privacy-scan transform` can copy a SQL Server source's tables to a
PostgreSQL, MySQL or MariaDB target. A SQL Server target is refused
(`target_engine_unsupported`).

## Errors

| Code | Cause | Fix |
|---|---|---|
| `sql_driver_missing` | The `mssql` extra is not installed | Install it, or use the image built with it |
| `sql_url_secret_unreadable` | The URL file is missing or unreadable | Mount the secret; check its owner |
| `sql_url_invalid` | Not a valid URL, an `encrypt` other than verify, require or off, or `tls_ca` without verify | Write it as above |
| `sql_tls_ca_missing` | `verify`, and this machine has no system authorities | Install the CA certificates, or name one with `tls_ca` |
| `sql_connect_failed` | Wrong host, port, login or password; or a certificate that is not trusted or does not name the host | Check each one; the URL is never printed. For a self-signed certificate, use `tls_ca` (or `require`) |
| `sql_catalog_unreadable` | The login cannot list the tables | Grant `db_datareader` or `SELECT` on them |
| `sql_table_unreadable`, `sql_read_failed` | One table: no `SELECT` on it, or a timeout | Grant `SELECT`; run again |
| `sql_table_too_large` | A full read over the extraction limit | Use `mode: sampled` |
