---
name: new-migration
description: Add an Alembic schema migration to the privacy-classifier store (a new table, column or index) with the matching store.py table definition and tests on SQLite and PostgreSQL. Use whenever store.py's tables change.
---

# New store migration

Category: Scaffolding & Templates. Every schema change is a migration in
`src/pii_app/store/migrations/versions/` plus the same change in `store.py`'s `sa.Table`, with
writes only through `Store` methods.

Match the change and read the linked file:

| Change | Read |
|---|---|
| Pick the number; another branch took it too | [numbering.md](numbering.md) |
| A new table | [new-table.md](new-table.md) |
| A column or index on an existing table | [add-column.md](add-column.md) |
| PostgreSQL-only features (SKIP LOCKED, FOR UPDATE, upserts) | [postgres-only.md](postgres-only.md) |
| Tests, docs and deploying it | [test-and-ship.md](test-and-ship.md) |
