# Tests, docs and deploying

Tests:
- `privacy-scan migrate` on a fresh SQLite store and on PostgreSQL (`PII_TEST_POSTGRES_URL`).
- Upgrade, downgrade one step, upgrade again: no error, same schema.
- The new `Store` methods: behavior, fencing (a superseded lease writes nothing), and what is
  never stored (assert a name or value is absent from the rows).

Docs:
- The spec entry names the migration; `CLAUDE.md` names it where the module's line mentions the
  table ("store table provider_budgets, migration 0041").

Deploying:
- The Docker app runs `migrate` as its own service before api and worker (the `docker-rebuild`
  skill); a scheduled deployment runs `privacy-scan migrate` before starting.
- If a migration fails in a deployment: `docs/runbooks/migration-failure.md`.
