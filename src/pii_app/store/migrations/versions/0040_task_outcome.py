"""gap T114 (the scale plan's S4b): what became of a read task's object (result, failure, found,
new), for the ledger run's summary when its last task ends.

Revision ID: 0040
"""

import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("outcome", sa.JSON, nullable=True))


def downgrade() -> None:
    op.drop_column("tasks", "outcome")
