"""A scan's timeline (PRD S7, V7; web W4): every start, pause, resume, stop and rescan with
who asked and when, and how each request ended (paused, stopped, completed, failed). actor is
NULL when the scan itself changed state. Scans stored before this revision have no events.

Revision ID: 0018
"""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "scan_events",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),  # insertion order
        sa.Column("scan_id", sa.String(36), sa.ForeignKey("scans.id"), nullable=False),
        sa.Column("action", sa.String(30), nullable=False),
        sa.Column("actor", sa.String(200), nullable=True),
        sa.Column("at_ms", sa.BigInteger, nullable=False),
    )
    op.create_index("ix_scan_events_scan", "scan_events", ["scan_id", "at_ms"])


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
