# Oracle sources

A scheduled job scans the tables of an Oracle database with `source: {kind: sql}`, the same
connector as PostgreSQL and MySQL (gap T61). Each table or view is one asset, read as rows:
column names are the finding paths, and drift alerts and retention by column work as they
do for the other databases.

Tested against Oracle Database 23ai Free in Docker (`gvenzl/oracle-free`;
`tests/integration/test_sql_connector.py` with `PII_TEST_ORACLE_URL` set).

## What you need

- **The `oracle` extra** (python-oracledb, Apache 2.0 or UPL): `pip install -e ".[oracle]"`,
  or the image built with `--build-arg EXTRAS="gliner2 postgres oracle"`. It runs in thin
  mode: no Oracle Client libraries are installed. A URL with no driver named
  (`oracle://...`) uses it.
- **A user that can only read** the tables to scan:
  ```sql
  CREATE USER scanner IDENTIFIED BY "<password>";
  GRANT CREATE SESSION TO scanner;
  GRANT SELECT ON hr.employees TO scanner;      -- each table, or READ ANY TABLE on 23ai
  GRANT SELECT ON sys.all_tables TO scanner;    -- usually granted to PUBLIC already
  ```
  The scanner also starts every transaction read-only (`SET TRANSACTION READ ONLY`; Oracle
  has no read-only session), but the grants are what keep it from writing.
- **The connection URL in a file** only the scanner's user can read, mounted as a secret. It
  holds the password and names the service:
  `oracle://scanner:<password>@db1.internal:2484/?service_name=ORCLPDB1&protocol=tcps`.
  - `protocol=tcps` uses TLS. It needs a TCPS listener on the server, whose certificate
    the scanner's system trusts. `ssl_server_dn_match=false` turns off only the check of the
    certificate's name. `protocol=tcp`, the default, is plaintext: use it only on a network
    you control.
  - A SID instead of a service: `oracle://scanner:<password>@db1.internal:1521/ORCL`.
  - A TNS alias, or a URL with neither a service name nor a SID, is refused
    (`sql_url_invalid`): the scanner could not tell whether the connection is encrypted.
    SQLAlchemy's own handling would drop `protocol=tcps` without a word, so the scanner
    builds the connect descriptor itself.

In the web UI: Sources, "PostgreSQL, MySQL, MariaDB or Oracle", Set up, Database Oracle. The
database name is the service name, and TLS "verify" or "require" means TCPS.

## The job file

```yaml
version: 1
name: hr-oracle
source:
  kind: sql
  url_secret: /run/secrets/oracle.url
  schemas: [HR, PAYROLL]          # owners; default: the user's own tables
  include: ["*"]                  # table or schema.table patterns
  exclude: ["hr.audit_*"]
  mode: sampled                   # sampled | full | metadata_only
  sample_rows: 1000
interval_minutes: 1440
```

Then run `privacy-scan sources test --job hr-oracle.yaml`. It lists the tables and reads one row.
Table and schema names that Oracle holds in upper case are shown in lower case (SQLAlchemy's
convention); a name created in quotes with mixed case keeps it.

## How it reads

- **sampled:** the newest rows by primary key, then random rows, `sample_rows` in all. A
  table whose optimizer statistics (`ALL_TABLES.NUM_ROWS`) say it is over 1,000,000 rows is
  not counted: the total is that estimate (coverage `sampled:1000/~2500000`) and random rows
  are those a `DBMS_RANDOM` filter keeps, in one pass over the table. A table with no
  statistics is counted.
- **full:** every row. A table over the extraction limit is refused (`sql_table_too_large`),
  never cut short.
- **metadata_only:** column names only, no values read.
- **Binary columns** (BLOB, RAW, LONG RAW) are skipped and listed; the table's coverage is
  then `partial:binary_columns_skipped`. CLOB and NCLOB columns are read as text.
- **Time limit:** each round trip to the database stops after 60 s (python-oracledb's
  `call_timeout`).
- **Every run reads every table again,** because rows change in place.
- **A table changed while it is read,** or in the few seconds before (ALTER, TRUNCATE), fails
  that run with `sql_read_failed`: a read-only transaction refuses it (ORA-01466). The next
  run reads it.

## A transformed copy

Oracle is a source only. `privacy-scan transform` can copy an Oracle source's tables to a
PostgreSQL, MySQL or MariaDB target; an Oracle target is refused (`target_engine_unsupported`).

## Errors

| Code | Cause | Fix |
|---|---|---|
| `sql_driver_missing` | The `oracle` extra is not installed | Install it, or use the image built with it |
| `sql_url_secret_unreadable` | The URL file is missing or unreadable | Mount the secret; check its owner |
| `sql_url_invalid` | Not a valid URL; no service name or SID; both; or `protocol` other than tcp or tcps | Write it as above |
| `sql_connect_failed` | Wrong host, port, service, user or password; no TCPS listener; an untrusted certificate | Check each; the URL is never printed |
| `sql_catalog_unreadable` | The user cannot list the tables | Grant `CREATE SESSION` and `SELECT` on the tables |
| `sql_table_unreadable`, `sql_read_failed` | One table: no `SELECT` on it, a timeout, or a change while it was read | Grant `SELECT`; run again |
| `sql_table_too_large` | A full read over the extraction limit | Use `mode: sampled` |
