"""Add source revocation tombstones.

Revision ID: 0051
"""

import sqlalchemy as sa
from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "source_revocations",
        sa.Column("name", sa.String(100), primary_key=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("revoked_ms", sa.BigInteger, nullable=False),
        sa.Column("revoked_by", sa.String(200), nullable=False),
        sa.Column("source_id", sa.String(36), nullable=True),
    )
    op.create_index("ix_source_revocations_source_id", "source_revocations", ["source_id"])


def downgrade() -> None:
    op.drop_index("ix_source_revocations_source_id", table_name="source_revocations")
    op.drop_table("source_revocations")
