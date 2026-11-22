# DB2 for i sources

A scheduled job can scan the tables of an IBM i system (formerly AS/400) with
`source: {kind: db2i}` (gap T53). It reads them through JTOpen, IBM's open-source JDBC
driver (IBM Public License 1.0), so IBM's licensed ODBC driver is not needed. A table is
read exactly as a `kind: sql` table: sampled, full or metadata_only, with the column
classifier and schema drift alerts.

Written from the code and its tests: it has not been run against a real IBM i system.

## What you need

- **The image built with `ibmi`:** `docker build --build-arg EXTRAS="gliner2 postgres ibmi" ...`.
  That adds a headless Java runtime and the JTOpen jar at `/opt/jtopen/jt400.jar` (pinned
  version, SHA-256 checked during the build; `LICENSE` and `NOTICE` beside it). The default
  image has neither. Outside the image: install the `ibmi` extra (JPype1) and Java 8 or later,
  and set the job's `driver_jar` to your copy of `jt400.jar`.
- **A user profile for the scanner** with `*USE` authority to the libraries and `SELECT` on
  their tables, and nothing more. The connection is opened read-only (`access=read only`),
  so the scanner cannot change data even with more authority, but give it none.
- **The password in a file** only the scanner's user can read, mounted as a secret.
- **The host server ports open from the scanner:** with TLS (the default) the secure
  database and sign-on servers and the port mapper; the system must have a certificate for
  them (Digital Certificate Manager). `tls: false` sends the password and the rows in clear:
  use it only on a network you control.

## The job file

```yaml
version: 1
name: ibmi-customers
source:
  kind: db2i
  host: ibmi.example.internal     # a host name or IPv4 address
  user: SCANUSR
  password_secret: /run/secrets/db2i.pw
  libraries: [CUSTLIB, HRLIB]     # as the catalogue stores them: upper case
  include: ["*"]                  # TABLE or LIBRARY.TABLE patterns
  exclude: ["*.AUDIT*"]
  mode: sampled                   # sampled | full | metadata_only
  sample_rows: 1000
  # tls: false                    # only on a network you control
  # driver_jar: /opt/jtopen/jt400.jar
```

Then `privacy-scan sources test --job ibmi.yaml`: it lists the tables and reads one row.

## Errors

| Code | Cause | Fix |
|---|---|---|
| `db2i_driver_missing` | No `ibmi` extra, no jar at `driver_jar`, or a JVM already started without it | Use the image built with `ibmi`, or install the extra and point `driver_jar` at the jar |
| `java_runtime_missing` | No Java runtime the scanner can start | Use the image built with `ibmi`, or install Java 8+ (set `JAVA_HOME` if it is not found) |
| `db2i_password_secret_unreadable` | The password file is missing or unreadable | Mount the secret; check its owner |
| `db2i_connect_failed` | Wrong host, port blocked, TLS not set up on the system, wrong user or password, a disabled profile | Check each; the code never says which, because the driver's message can hold the host or the user |
| `sql_catalog_unreadable` | The libraries could not be listed | Check the profile's authority to the libraries |
| `sql_table_unreadable`, `sql_read_failed` | One table could not be described or read (no authority, a statement over 60 s) | Grant `SELECT`, or exclude the table |
| `sql_table_too_large` | A full read would hold too many cells in memory | Use `mode: sampled` for that table |

A library that lists no table gives no assets and no error: check its name is upper case.

## Limits

- Random rows come from `ORDER BY RAND()`, which sorts the whole table; on a very large
  table that is slow (PostgreSQL's TABLESAMPLE has no Db2 for i equivalent used here).
- Values are read as the driver's text: dates in ISO form (`date format=iso`).
- Binary columns (BLOB, BINARY, VARBINARY, CHAR/VARCHAR FOR BIT DATA) are skipped and listed.
- DDS logical files are not listed; their physical files are.
