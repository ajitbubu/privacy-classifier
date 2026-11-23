"""A file's progress while it is scanned (web W16, PRD P6): how far through it the scan has
got, in pages (a PDF's pages, an image's frames) or in bytes (a large text, CSV or JSON
file). Counts only. Cleared when the file is queued again.

Revision ID: 0026
"""

import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scan_files", sa.Column("progress_done", sa.BigInteger, nullable=True))
    op.add_column("scan_files", sa.Column("progress_total", sa.BigInteger, nullable=True))
    op.add_column("scan_files", sa.Column("progress_unit", sa.String(10), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("scan_files") as batch:
        for name in ("progress_unit", "progress_total", "progress_done"):
            batch.drop_column(name)
