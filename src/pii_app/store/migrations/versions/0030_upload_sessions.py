"""A file sent in pieces (web W20, PRD U6): its upload reservation also holds the key of the
object being written and the file's masked name, so a later piece can be added and the
finished file named. Null for a file sent in one request.

Revision ID: 0030
"""

import sqlalchemy as sa
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("upload_reservations", sa.Column("storage_key", sa.String(80), nullable=True))
    op.add_column("upload_reservations", sa.Column("display_name", sa.String(1000), nullable=True))
    op.add_column("upload_reservations", sa.Column("extension", sa.String(20), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("upload_reservations") as batch:
        batch.drop_column("extension")
        batch.drop_column("display_name")
        batch.drop_column("storage_key")
