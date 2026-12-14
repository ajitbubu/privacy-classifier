# SAP HANA sources

A scheduled job scans the tables of an SAP HANA database (on-premises or HANA Cloud) with
`source: {kind: sql}`, the same connector as PostgreSQL, Oracle and SQL Server (gap T104). Each
table or view is one asset, read as rows: column names are the finding paths, and drift alerts
and retention by column work as they do for the other databases.

**Not yet run against a real HANA.** The connector is tested with a fake dialect
(`tests/unit/test_sql_hana.py`); `tests/integration/test_hana_connector.py` runs against a real
one when `PII_TEST_HANA_URL` is set (see "Testing" below). Until it has, treat the first scan of
a real system as its test.

## What you need

- **The `hana` extra**: `pip install -e ".[hana]"`, or the image built with
  `--build-arg EXTRAS="gliner2 postgres hana"`. It is not in the default image. It installs
  sqlalchemy-hana (Apache 2.0) and hdbcli, SAP's Python driver.
- **Licence note, for legal review before shipping the extra to a customer:** hdbcli is
  distributed under the **SAP Developer License Agreement**, not an open-source licence. Its
  terms limit use and redistribution; check that the way the image is built and handed over
  (with hdbcli inside, or installed by the customer) is allowed for the deployment in question.
  Building an image with `EXTRAS="... hana"` puts hdbcli in that image. sqlalchemy-hana is
  Apache 2.0 and raises no such question.
- **A user that can only read** the schemas to scan:
  ```sql
  CREATE USER PII_SCANNER PASSWORD "<password>" NO FORCE_FIRST_PASSWORD_CHANGE;
  GRANT SELECT ON SCHEMA SAPHANADB TO PII_SCANNER;   -- each schema to scan
  ```
  The scanner also starts every transaction read-only (`SET TRANSACTION READ ONLY`), but the
  grants are what keep it from writing.
- **Row estimates (optional):** the scanner reads `SYS.M_TABLES.RECORD_COUNT` for a table's size.
  If the user may not read that view, or it shows no row for the table, the table is counted
  exactly instead (`COUNT(*)`): the scan still works, but a large table's random sample is a sort
  of every row. If large tables are scanned sampled, grant what your Basis team uses to read
  monitoring views (such as `CATALOG READ`); which privilege a system needs is not yet checked
  on a real one.
- **The connection URL in a file** only the scanner's user can read, mounted as a secret. It
  holds the password:
  `hana://PII_SCANNER:<password>@hana1.internal:30015`.
  - **TLS is on and the certificate is checked by default** (`encrypt=true`,
    `sslValidateCertificate=true`, added when the URL does not say). The server's certificate
    must be signed by an authority hdbcli trusts; `sslTrustStore=<path to a PEM file>` names
    another.
  - `?sslValidateCertificate=false` encrypts without checking the certificate.
    `?encrypt=false` turns encryption off: use it only on a network you control. A URL that
    turns encryption off but asks for the certificate to be checked, or names an option twice
    (in any case: hdbcli reads `ENCRYPT` and `encrypt` alike), is refused (`sql_url_invalid`).
  - **Ports:** 30015 is the SQL port of instance 00's first tenant (3NN15 for instance NN).
    **HANA Cloud listens on 443:**
    `hana://PII_SCANNER:<password>@<instance-id>.hana.prod-eu10.hanacloud.ondemand.com:443`.
  - A tenant database reached through the system database: the tenant's name as the URL's path,
    `hana://PII_SCANNER:<password>@hana1.internal:30013/HXE` (sqlalchemy-hana's convention).
  - The scanner sets its own time limits (`connectTimeout` 15 s, `communicationTimeout` 60 s);
    the URL's values for those are ignored.

In the web UI: Sources, "SQL database", Set up, Database SAP HANA. The database name there is
the **schema** to read (the Schemas field adds more); the port defaults to 30015 (enter 443 for
HANA Cloud). TLS "verify" checks the certificate, "require" encrypts without checking, "off"
does not encrypt.

## The job file

```yaml
version: 1
name: erp-hana
source:
  kind: sql
  url_secret: /run/secrets/hana.url
  schemas: [SAPHANADB, HR]        # default: the user's own schema
  include: ["*"]                  # table or schema.table patterns
  exclude: ["*audit*"]
  mode: sampled                   # sampled | full | metadata_only
  sample_rows: 1000
  max_concurrent_requests: 2      # optional ceiling shared across workers on this HANA host
interval_minutes: 1440
requests_per_minute: 30             # optional shared query budget across HANA jobs on this host
```

Then run `privacy-scan sources test --job erp-hana.yaml`. It lists the tables and reads one row.
Table and schema names that HANA holds in upper case are shown in lower case (SQLAlchemy's
convention); a name created in quotes with mixed case, or with characters like `/`, keeps it.

## How it reads

- **sampled:** the newest rows by primary key, then random rows, `sample_rows` in all. A
  table that `M_TABLES` says is over 1,000,000 rows is not counted: the total is that number
  (coverage `sampled:1000/~2500000`). A column table's random rows come from
  `TABLESAMPLE SYSTEM`, a share of its data; a row table's (TABLESAMPLE reads column tables only)
  from a `RAND()` filter, in one pass over the table. A table with no estimate is counted.
- **full:** every row. A table over the extraction limit is read in bounded key ranges when it
  has a primary key or a unique key whose columns are all `NOT NULL`; without such a key it is
  refused (`sql_table_too_large`), never cut short. Set `PII_LEDGER_KEY_FILE` to a protected
  32-byte key file to resume an interrupted table after its last committed key range. The
  checkpoint is encrypted and bound to the source, table digest and scan configuration. Resume
  requires the key signature and row count to match; otherwise the table safely restarts at the
  beginning. A scan is best-effort: HANA changes during a run are not read from one snapshot.
  If the table spans multiple keyset transactions, the scan reports best-effort consistency and
  does not claim complete coverage unless another partial condition is already reported. Primary
  or non-null unique key values are converted to keyed, value-free record identities; raw keys are
  never stored in findings.
- **metadata_only:** column names only, no values read.
- When `requests_per_minute` is configured, HANA SQL statements use a shared host-level request
  budget across jobs, including catalog reads (the host and port the connector connects to;
  the job's URL secret is not read to choose it). The strictest limit any job on the host sets
  applies to all of them (sap R8). `SET TRANSACTION READ ONLY` is not counted. This limits
  request rate; it does not impose a guarantee of source-side workload capacity.
- `max_concurrent_requests` is an optional cross-worker ceiling for checked-out HANA connections
  across jobs on the same host. Workers renew short-lived permits while a connection is open;
  permits expire after worker loss. When all permits stay occupied for five seconds, the scan is
  reported as throttled and ledger runs defer the object for retry.
- **Binary and spatial columns** (BLOB, VARBINARY, ST_GEOMETRY, ST_POINT) are skipped and listed;
  the table's coverage is then `partial:binary_columns_skipped`. CLOB, NCLOB and TEXT columns
  are read as text.
- **Time limit:** each round trip to the database stops after 60 s (hdbcli's
  `communicationTimeout`).
- **Every run reads every table again,** because rows change in place.

## A transformed copy

SAP HANA is a source only. `privacy-scan transform` can copy a HANA source's tables to a
PostgreSQL, MySQL or MariaDB target; a HANA target is refused (`target_engine_unsupported`).

## Testing

`PII_TEST_HANA_URL` (a test system holding no real data, its URL as above, for a user that may
create tables in its own schema) runs `tests/integration/test_hana_connector.py`, which is
skipped otherwise:

```sh
PII_TEST_HANA_URL='hana://piitest:<password>@hana.internal:30015?sslValidateCertificate=false' \
  pytest tests/integration/test_hana_connector.py -rs
```

It makes two tables of invented rows (a column table and a row table), checks the read-only
transactions, the binary skip, and the estimate and sampling of each kind, and drops them.
SAP HANA, express edition, runs on x86-64 Linux; HANA Cloud has a free tier.

## Errors

| Code | Cause | Fix |
|---|---|---|
| `sql_driver_missing` | The `hana` extra is not installed | Install it, or use an image built with it |
| `sql_url_secret_unreadable` | The URL file is missing or unreadable | Mount the secret; check its owner |
| `sql_url_invalid` | Not a valid URL; no host; `encrypt` or `sslValidateCertificate` not true or false, named twice, or a checked certificate without encryption | Write it as above |
| `sql_connect_failed` | Wrong host, port, user or password; an untrusted certificate; HANA Cloud's allowed IP addresses | Check each; the URL is never printed |
| `sql_catalog_unreadable` | The user cannot list the tables | Grant `SELECT` on the schema |
| `sql_table_unreadable`, `sql_read_failed` | One table: no `SELECT` on it, or a round trip over 60 s | Grant `SELECT`; use a smaller `sample_rows` |
| `sql_table_too_large` | A full read over the extraction limit | Use `mode: sampled` |
