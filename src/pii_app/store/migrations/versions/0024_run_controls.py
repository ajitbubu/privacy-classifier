"""Source runs on the Scans page (web W41): how far a run has got, and Pause / Resume / Stop.

A run records the files it listed, how many it has read and the findings those held, as it
goes, so the Scans page can show progress. A reviewer's Pause or Stop is a request on the
run (who and when); the runner reads it between files and ends the run paused or stopped.
Who asked for the run, when someone did. No name of a file, no value.

Revision ID: 0024
"""

import sqlalchemy as sa
from alembic import op

revision = "0024"
# 0021 until web W7 (0022) and the source credentials (0023) are merged: the one-line
# down_revision then moves to the newest of them, so the chain stays one line.
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("assets_total", sa.Integer, nullable=True))
    op.add_column("runs", sa.Column("assets_done", sa.Integer, nullable=True))
    op.add_column("runs", sa.Column("findings_found", sa.Integer, nullable=True))
    op.add_column("runs", sa.Column("started_by", sa.String(200), nullable=True))
    op.add_column("runs", sa.Column("control", sa.String(20), nullable=True))
    op.add_column("runs", sa.Column("control_by", sa.String(200), nullable=True))
    op.add_column("runs", sa.Column("control_ms", sa.BigInteger, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("runs") as batch:
        for name in ("control_ms", "control_by", "control", "started_by", "findings_found",
                     "assets_done", "assets_total"):
            batch.drop_column(name)
