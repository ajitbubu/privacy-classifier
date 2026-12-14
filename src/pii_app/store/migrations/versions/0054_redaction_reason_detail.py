"""Which check refused a redacted copy (gap T146): a fixed detail code beside the file's reason
code (verification_failed), such as pdf_kept_text_under_box. Never a value or a name. Null for
every other outcome, and for rows written before this migration.

Revision ID: 0054
"""

import sqlalchemy as sa
from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("redaction_files", sa.Column("reason_detail", sa.String(60), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("redaction_files") as batch:
        batch.drop_column("reason_detail")
