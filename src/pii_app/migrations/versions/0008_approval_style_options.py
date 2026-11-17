"""Redaction style options (PRD X3, X5, X7) kept with each approval, so a run
uses exactly the options that were previewed. NULL = the defaults (approvals
made before this revision).

Revision ID: 0008
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("approvals", sa.Column("style_options", sa.JSON, nullable=True))


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
