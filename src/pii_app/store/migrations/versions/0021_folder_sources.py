"""Folder sources chosen in the web UI (gap T59): a folder on the scanning machine, read in
place by the upload worker. A row is the definition; its runs and findings are kept under
`sources` as for any scheduled source.

Revision ID: 0021
"""

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "folder_sources",
        sa.Column("name", sa.String(100), primary_key=True),
        sa.Column("root", sa.Text, nullable=False),
        sa.Column("interval_minutes", sa.Integer, nullable=True),
        sa.Column("created_by", sa.String(200), nullable=False),
        sa.Column("created_ms", sa.BigInteger, nullable=False),
        sa.Column("requested_by", sa.String(200), nullable=True),
        sa.Column("requested_ms", sa.BigInteger, nullable=True),
        sa.Column("last_attempt_ms", sa.BigInteger, nullable=True),
    )


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
