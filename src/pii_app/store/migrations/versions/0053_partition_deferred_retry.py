"""Durable provider Retry-After for partition claims.

Revision ID: 0053
"""

import sqlalchemy as sa
from alembic import op

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("partition_manifests", sa.Column(
        "not_before_ms", sa.BigInteger, nullable=False, server_default="0"))
    op.add_column("partition_manifests", sa.Column(
        "deferrals", sa.Integer, nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("partition_manifests", "deferrals")
    op.drop_column("partition_manifests", "not_before_ms")
