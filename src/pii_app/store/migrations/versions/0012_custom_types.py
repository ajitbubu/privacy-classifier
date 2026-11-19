"""Custom data types (PRD C2 "custom"): a named pattern a person adds from
Configure Detection. A scan copies the definitions it uses into its own
configuration when it starts, so this table only feeds new scans.

Revision ID: 0012
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "custom_types",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("entity", sa.String(50), nullable=False, unique=True),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("description", sa.String(200), nullable=False),
        sa.Column("definition", sa.JSON, nullable=False),
        sa.Column("created_by", sa.String(200), nullable=False),
        sa.Column("created_ms", sa.BigInteger, nullable=False),
    )


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
