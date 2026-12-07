# PostgreSQL

```bash
docker run -d --name pii-test-pg -e POSTGRES_PASSWORD=pw -e POSTGRES_DB=piitest \
  -p 127.0.0.1:54329:5432 postgres:16
docker exec pii-test-pg pg_isready -U postgres          # ready?
export PII_TEST_POSTGRES_URL=postgresql+psycopg://postgres:pw@127.0.0.1:54329/piitest
```

Used by: `tests/integration/test_ledger_runs.py`, `test_ledger_entry_points.py`, store tests on
PostgreSQL, SKIP LOCKED and FOR UPDATE paths (credentials, budgets). Without the variable these
tests are skipped: say so in the report rather than counting them as passed.

The full suite with it: `PII_TEST_POSTGRES_URL=... pytest -q` (about 10 minutes; run it in the
background). Tests create and drop their own schemas; the database itself is disposable.
