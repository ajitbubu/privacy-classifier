"""Index approval_items by occurrence_id: finish_delete (Delete Scan Files Now
and retention) removes items by occurrence, and the primary key leads with
approval_id, so without it every delete scanned the whole table.

Revision ID: 0004
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_approval_items_occurrence", "approval_items", ["occurrence_id"])


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
