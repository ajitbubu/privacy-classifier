"""An occurrence's shape (web K8): the value with every character masked, computed where the
value is fingerprinted (audit/shape.py) and shown by the Redacted Log and Preview in place of
the value. NULL for occurrences stored before this revision.

Revision ID: 0017
"""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("occurrences", sa.Column("shape", sa.String(80), nullable=True))


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
