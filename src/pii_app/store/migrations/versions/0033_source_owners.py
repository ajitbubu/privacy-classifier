"""web W61: an owner per scheduled source, set by an admin. Keyed by the source's name (unique
across sources, saved and folder sources included) so it can be set before the source's first
run creates its sources row; who set it and when are kept on the row, and each change is a
source event.

Revision ID: 0033
"""

import sqlalchemy as sa
from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "source_owners",
        sa.Column("name", sa.String(200), primary_key=True),
        sa.Column("owner", sa.String(200), nullable=False),
        sa.Column("set_by", sa.String(200), nullable=False),
        sa.Column("set_ms", sa.BigInteger, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("source_owners")
