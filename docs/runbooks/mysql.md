# MySQL and MariaDB sources

A scheduled job scans the tables of a MySQL or MariaDB database with `source: {kind: sql}`,
the same connector as PostgreSQL (gap T57). Each table or view is one asset, read as rows:
column names are the finding paths, and drift alerts and retention by column work as they
do for PostgreSQL.

Tested against MySQL 8.4 and MariaDB 11 in Docker (`tests/integration/test_sql_connector.py`
and `test_transform.py`, with `PII_TEST_MYSQL_URL` and `PII_TEST_MARIADB_URL` set).

## What you need

- **The `mysql` extra** (PyMySQL, MIT): `pip install -e ".[mysql]"`, or the image built with
  `--build-arg EXTRAS="gliner2 postgres mysql"`. The GPL `mysqlclient` driver is never used:
  a `mysql://` or `mariadb://` URL with no driver named uses PyMySQL.
- **A user that can only read**, on the databases to scan. `SHOW VIEW` is needed to read a
  view; without it each view fails as `sql_table_unreadable`:
  ```sql
  CREATE USER 'scanner'@'%' IDENTIFIED BY '<password>';
  GRANT SELECT, SHOW VIEW ON crm.* TO 'scanner'@'%';
  ```
  The scanner also sets its session read-only (`SET SESSION TRANSACTION READ ONLY`), but the
  grants are what keep it from writing.
- **The connection URL in a file** only the scanner's user can read, mounted as a secret. It
  holds the password, for example
  `mysql://scanner:<password>@db1.internal:3306/crm?ssl_ca=/run/secrets/mysql-ca.pem&ssl_check_hostname=true`.
  Use TLS (`ssl_ca`) unless the network is your own. `mariadb://` works the same way.

## The job file

```yaml
version: 1
name: crm-mysql
source:
  kind: sql
  url_secret: /run/secrets/mysql.url
  schemas: [crm, hr]              # databases; default: the URL's database
  include: ["*"]                  # table or database.table patterns
  exclude: ["crm.audit_*"]
  mode: sampled                   # sampled | full | metadata_only
  sample_rows: 1000
interval_minutes: 1440
```

On MySQL and MariaDB a schema is a database, so `schemas` names databases. Then run
`privacy-scan sources test --job crm-mysql.yaml`. It lists the tables and reads one row.

## How it reads

- **sampled:** the newest rows by primary key, then random rows, `sample_rows` in all. A
  table whose estimated size is over 1,000,000 rows is not counted: the total is
  `information_schema`'s estimate (coverage `sampled:1000/~2500000`) and random rows are
  those a `RAND()` filter keeps. That is one pass over the table, with no `count(*)` and no
  sort of every row; MySQL has no `TABLESAMPLE`, so it is not cheaper than that.
- **full:** every row. A table over the extraction limit is refused (`sql_table_too_large`),
  never cut short.
- **metadata_only:** column names only, no values read.
- **Binary columns** (BLOB, BINARY, VARBINARY) are skipped and listed, and so are columns
  whose values come back as bytes though their type is not a binary one (POINT, GEOMETRY and
  the other spatial types). The table's coverage is then `partial:binary_columns_skipped`.
- **JSON columns** are read as text.
- **Time limit:** each statement stops after 60 s: `max_execution_time` on MySQL (reads only)
  and `max_statement_time` on MariaDB.
- **Every run reads every table again,** because rows change in place.

## A transformed copy

`privacy-scan transform --job` (job `transform:`) can write to a MySQL or MariaDB target.
`transform.target_schema` names the database the copies go in; it is created if it does not
exist, so the target user needs `CREATE` there (and `CREATE, DROP, INSERT, DELETE, SELECT`
on it). A target on the source's server is refused (`target_is_the_source`) when its
database is one the source reads, whatever database each URL names.

## Errors

| Code | Cause | Fix |
|---|---|---|
| `sql_driver_missing` | The `mysql` extra is not installed | Install it, or use the image built with it |
| `sql_url_secret_unreadable` | The URL file is missing or unreadable | Mount the secret; check its owner |
| `sql_url_invalid` | The file does not hold a valid URL | Write it as `mysql://user:password@host:3306/db` |
| `sql_connect_failed` | The server refused or did not answer (host, port, TLS, user, password) | Check each. The URL is never printed |
| `sql_catalog_unreadable` | The user cannot list a database's tables | Grant `SELECT` on it, or remove it from `schemas` |
| `sql_table_unreadable` | One table or view could not be read: for a view, usually no `SHOW VIEW` | Grant `SHOW VIEW`, or exclude it |
| `sql_read_failed` | A read failed or took over 60 s | Use `mode: sampled`, or exclude the table |
| `sql_table_too_large` | A full read would be over the extraction limit | Use `mode: sampled` for it |

## Limits

- `max_execution_time` stops reads only on MySQL; MariaDB's limit applies to every statement.
- A large table is still read once a run, by the `RAND()` filter (see above).
- No change watch: `watch: true` does not apply.
- SQL Server and Oracle are not supported.
