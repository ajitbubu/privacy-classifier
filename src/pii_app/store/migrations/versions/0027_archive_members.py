"""An archive's members (web W19, PRD U7): each file inside an uploaded ZIP with its name
inside the archive, type, size, how it went (scanned, skipped, failed and why) and its
findings, for its row under the archive. Null for a file that is not an archive.

Revision ID: 0027
"""

import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scan_files", sa.Column("members", sa.JSON, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("scan_files") as batch:
        batch.drop_column("members")
