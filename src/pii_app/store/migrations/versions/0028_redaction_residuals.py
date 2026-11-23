"""What the re-scan of a redacted copy still found (web W14, PRD R7): each leftover's data
type, place and code (residual_detection, approved_value_left) with how many, never a value.
Null for a file whose copy was verified, or that was refused before the re-scan.

Revision ID: 0028
"""

import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("redaction_files", sa.Column("residuals", sa.JSON, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("redaction_files") as batch:
        batch.drop_column("residuals")
