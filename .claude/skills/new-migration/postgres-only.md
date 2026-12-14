# PostgreSQL-only features

The store runs on SQLite (single machine) and PostgreSQL. Features only PostgreSQL has:

- `SELECT ... FOR UPDATE SKIP LOCKED` (task claims), `FOR UPDATE` row locks (shared
  credentials), `INSERT ... ON CONFLICT DO NOTHING` (`sqlalchemy.dialects.postgresql.insert`).
- Guard methods that need them with `self.require_ledger()` (raises on SQLite with a clear
  code), or a dialect check with an SQLite path that is correct for one process.
- The migration itself must run on both: create the tables everywhere even if only PostgreSQL
  uses them.
- Test on PostgreSQL with `PII_TEST_POSTGRES_URL` (the `test-containers` skill); such tests are
  skipped without it, and the report must say they were skipped.
