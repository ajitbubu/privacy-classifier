"""Per-file removal inventory for redaction (ui eng D15, design 3B): the parts a
redacted copy drops because extraction does not cover them (comments, tracked
changes, ...), recorded at scan time so Preview can list them before approval.

Revision ID: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("scan_files") as batch:
        batch.add_column(sa.Column("removals", sa.JSON, nullable=True))


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
