"""Alembic environment. Migrations run through store.migrate(), which passes
an open connection; the URL is never read from a config file."""

from alembic import context

connection = context.config.attributes.get("connection")
if connection is None:
    raise RuntimeError("run migrations through pii_app.store.migrate()")

context.configure(connection=connection, target_metadata=None, render_as_batch=True)
context.run_migrations()
