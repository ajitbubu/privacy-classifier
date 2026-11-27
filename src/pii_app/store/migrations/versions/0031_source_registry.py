"""web W23: the sources job files define, recorded by the scheduler that runs them (their
schedule's timing fields, when it last looked, a Scan Now waiting); and an on/off switch for
the schedule of a source saved in the UI.

Revision ID: 0031
"""

import sqlalchemy as sa
from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "job_sources",
        sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), primary_key=True),
        sa.Column("schedule", sa.JSON, nullable=False),
        sa.Column("seen_ms", sa.BigInteger, nullable=False),
        sa.Column("requested_by", sa.String(200), nullable=True),
        sa.Column("requested_ms", sa.BigInteger, nullable=True),
    )
    op.add_column("folder_sources", sa.Column("schedule_off_by", sa.String(200), nullable=True))
    op.add_column("folder_sources", sa.Column("schedule_off_ms", sa.BigInteger, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("folder_sources") as batch:
        batch.drop_column("schedule_off_ms")
        batch.drop_column("schedule_off_by")
    op.drop_table("job_sources")
