"""web W93: a saved source's scan schedule: a start date and time in a time zone, then once or
every N hours, days, weeks (on chosen days) or months (jobs/schedule.py), with when it was saved.
Null: none, or the older interval_minutes (counted from the last scan) still applies.

Revision ID: 0034
"""

import sqlalchemy as sa
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("folder_sources", sa.Column("schedule", sa.JSON, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("folder_sources") as batch:
        batch.drop_column("schedule")
