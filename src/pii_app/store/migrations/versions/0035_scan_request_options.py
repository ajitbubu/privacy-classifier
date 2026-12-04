"""web W113: a saved source's Scan Now may carry choices for that one scan (the objects to read,
a full read, attached files, the data types to look for: jobs.ScanOptions). Cleared with the
request when a run claims it. Null: the source's own settings.

Revision ID: 0035
"""

import sqlalchemy as sa
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("folder_sources", sa.Column("request_options", sa.JSON, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("folder_sources") as batch:
        batch.drop_column("request_options")
