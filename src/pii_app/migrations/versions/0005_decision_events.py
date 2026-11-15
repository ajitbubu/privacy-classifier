"""Decision history (decided 2026-11-14): every review decision set or cleared,
type rule or single finding, with who and when. occurrence_id is deliberately
not a foreign key so the trail survives file deletion.

Revision ID: 0005
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "decision_events",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("scan_id", sa.String(36), sa.ForeignKey("scans.id"), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("entity", sa.String(100), nullable=False),
        sa.Column("occurrence_id", sa.String(36), nullable=True),
        sa.Column("action", sa.String(10), nullable=False),
        sa.Column("decision", sa.String(10), nullable=True),
        sa.Column("style", sa.String(20), nullable=True),
        sa.Column("reason", sa.String(500), nullable=True),
        sa.Column("actor", sa.String(200), nullable=False),
        sa.Column("created_ms", sa.BigInteger, nullable=False),
    )
    op.create_index("ix_decision_events_scan_created", "decision_events",
                    ["scan_id", "created_ms"])


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
