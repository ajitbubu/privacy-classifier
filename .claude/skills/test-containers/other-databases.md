# Oracle, SQL Server, SAP HANA

- Oracle and SQL Server: Compose profiles in `deploy/compose.yaml` (`test-oracle`, `test-db`);
  start only the profile's services, never the app's (`docker compose -f deploy/compose.yaml
  --profile test-oracle up -d <service>`), then `PII_TEST_ORACLE_URL` / `PII_TEST_MSSQL_URL` as
  the connector runbooks give (`docs/runbooks/oracle.md`, `docs/runbooks/sqlserver.md`). These
  images are large and slow to start; ask before pulling them.
- SAP HANA: no local image; tests run against a fake dialect, and `PII_TEST_HANA_URL` against a
  real test system only when the user provides one (`docs/runbooks/sap-hana.md`).
- DB2 for i: a JDBC-shaped fake only.
