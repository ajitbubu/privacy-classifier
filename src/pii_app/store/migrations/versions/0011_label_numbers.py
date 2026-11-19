"""Numbered labels (PRD X6): the number of each approved finding's value within
its data type, the same wherever that value appears in the scan. Kept with the
approval so a run writes exactly the numbers that were previewed. NULL for
approvals made before this revision.

Revision ID: 0011
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("approval_items", sa.Column("label_number", sa.Integer, nullable=True))


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
