"""web W119: business context for sources. Applications are their own list (name, organization,
department, owner); a source belongs to at most one, with its hosting and data residency. Keyed
by the source's name like source_owners, so a saved source can have them before its first run.
Who set them and when are kept on the row; each change is a source event.

Revision ID: 0036
"""

import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "applications",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False, unique=True),
        sa.Column("organization", sa.String(200), nullable=True),
        sa.Column("department", sa.String(200), nullable=True),
        sa.Column("owner", sa.String(200), nullable=True),
        sa.Column("set_by", sa.String(200), nullable=False),
        sa.Column("set_ms", sa.BigInteger, nullable=False),
    )
    op.create_table(
        "source_context",
        sa.Column("name", sa.String(200), primary_key=True),
        sa.Column("application_id", sa.String(36), nullable=True),
        sa.Column("hosting", sa.String(20), nullable=True),
        sa.Column("residency", sa.String(100), nullable=True),
        sa.Column("set_by", sa.String(200), nullable=False),
        sa.Column("set_ms", sa.BigInteger, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("source_context")
    op.drop_table("applications")
