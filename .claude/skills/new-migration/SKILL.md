---
name: new-migration
description: Add an Alembic schema migration to the privacy-classifier store (a new table, column or index) with the matching store.py table definition and tests on SQLite and PostgreSQL. Use whenever store.py's tables change.
---

# New store migration

Category: Scaffolding & Templates.

## Steps

1. **Number.** `ls src/pii_app/store/migrations/versions/` and take the next four-digit id.
   Check `origin/main` and open PRs too: two branches adding the same number make a chain that
   must be merged by hand.
2. **File** `src/pii_app/store/migrations/versions/00NN_<what>.py`:

   ```python
   """gap TNNN: what the table is for and who writes it.

   Revision ID: 00NN
   """

   import sqlalchemy as sa
   from alembic import op

   revision = "00NN"
   down_revision = "00MM"
   branch_labels = None
   depends_on = None


   def upgrade() -> None:
       op.create_table(...)          # or op.add_column(...)


   def downgrade() -> None:
       op.drop_table(...)            # exact reverse; batch_alter_table for SQLite column drops
   ```

3. **store.py.** The same columns in the `sa.Table` definition, with a comment citing the
   migration. New columns on existing tables get `server_default` or `nullable=True` so old
   rows stay valid.
4. **Writes stay in `Store`.** Every write is a `Store` method, fenced with `self._fence(conn,
   lease)` when it belongs to a run. Secrets are sealed before they reach a column; identifiers
   that could name people are stored as keyed digests.
5. **Tests.** `privacy-scan migrate` on a fresh SQLite store and on the disposable PostgreSQL
   (`PII_TEST_POSTGRES_URL`); upgrade then downgrade then upgrade; the new methods' behavior.
   PostgreSQL-only features (SKIP LOCKED, FOR UPDATE) need `store.require_ledger()` or a
   dialect check.
6. **Docs.** Name the migration in the spec entry and in CLAUDE.md where the module's line
   mentions its table.

## Running deployments

The Docker app runs `migrate` as its own service: after a rebuild, `up --no-deps migrate`
before `api` and `worker` (see `docker-rebuild`).
