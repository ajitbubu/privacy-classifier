"""A scan's active time (PRD P3, P8; web W5): the time spent scanning, without pauses.
segment_started_ms is set when a worker takes the scan and added into active_ms when it lets
the scan go. Scans stored before this revision start at 0 and the UI falls back to wall time.

Revision ID: 0019
"""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scans", sa.Column("active_ms", sa.BigInteger, nullable=False, server_default="0"))
    op.add_column("scans", sa.Column("segment_started_ms", sa.BigInteger, nullable=True))


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
