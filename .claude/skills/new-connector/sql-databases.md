# A SQL database

Most databases are a dialect of `connectors/sql.py`, not a new connector (MySQL, Oracle, SQL
Server, SAP HANA were added this way; DB2 for i through JDBC in `db2i.py` reuses
`sql.rows_result`).

- An extra in `pyproject.toml` with the driver (check its licence), and `sql_driver_missing`
  when it is not installed.
- Read-only by construction: a read-only session, or `SET TRANSACTION READ ONLY` per
  transaction, or no commit ever where neither exists (SQL Server).
- TLS on and the certificate checked by default; options parsed from the URL each named once.
- One asset per table; binary columns (and columns whose values are bytes) skipped.
- Sampled: newest + random rows; a large table estimated from the catalogue and sampled with the
  dialect's TABLESAMPLE or a random filter. Full: past `MAX_CELLS`, a table with a primary or
  unique NOT NULL key read in key ranges (`sql.TableParts`, gap T115); keyless tables over the
  cap refused (`sql_table_too_large`).
- Tests against a real server in Docker (see the `test-containers` skill) with
  `PII_TEST_<DB>_URL`, plus `tests/integration/test_sql_connector.py`.
