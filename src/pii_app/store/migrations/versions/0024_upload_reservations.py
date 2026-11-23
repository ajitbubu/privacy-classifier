"""Uploads in progress (web W7): one row per file still streaming into a draft scan, renewed
as its bytes arrive and removed when it is stored or fails. Starting the scan is refused
while one is live, and each counts against the upload's size limit. No name, no value.

Revision ID: 0024
"""

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "upload_reservations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("scan_id", sa.String(36), nullable=False),
        sa.Column("size_bytes", sa.BigInteger, nullable=False),
        sa.Column("touched_ms", sa.BigInteger, nullable=False),
    )
    op.create_index("ix_upload_reservations_scan", "upload_reservations", ["scan_id"])


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
