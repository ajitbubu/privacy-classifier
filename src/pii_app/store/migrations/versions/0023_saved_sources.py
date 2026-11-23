"""Sources added in the web UI with their credentials (web W24): folder_sources now holds a
saved source of any kind, with its settings (never a secret) and its credentials, encrypted
under PII_SOURCE_KEY_FILE. source_events records every change, test and run request, never
a value. A folder source is a row of kind fs, as before.

Revision ID: 0023
"""

import sqlalchemy as sa
from alembic import op

revision = "0023"
# It follows 0021: 0022 was never merged, and web W7's upload reservations follow this as 0024.
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("folder_sources") as batch:
        batch.add_column(sa.Column("kind", sa.String(20), nullable=False, server_default="fs"))
        batch.add_column(sa.Column("settings", sa.JSON, nullable=True))
        batch.add_column(sa.Column("credentials", sa.LargeBinary, nullable=True))
        batch.add_column(sa.Column("credentials_set_by", sa.String(200), nullable=True))
        batch.add_column(sa.Column("credentials_set_ms", sa.BigInteger, nullable=True))
        batch.alter_column("root", existing_type=sa.Text, nullable=True)
    op.create_table(
        "source_events",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("action", sa.String(30), nullable=False),
        sa.Column("outcome", sa.String(80), nullable=True),
        sa.Column("actor", sa.String(200), nullable=False),
        sa.Column("created_ms", sa.BigInteger, nullable=False),
    )
    op.create_index("ix_source_events_name", "source_events", ["name", "created_ms"])


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
