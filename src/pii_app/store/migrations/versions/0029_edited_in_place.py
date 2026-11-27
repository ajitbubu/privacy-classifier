"""Who last changed a saved policy or a custom data type, and when (web W50: both are edited
in place). Null until the first change.

Revision ID: 0029
"""

import sqlalchemy as sa
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None

TABLES = ("policies", "custom_types")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("updated_by", sa.String(200), nullable=True))
        op.add_column(table, sa.Column("updated_ms", sa.BigInteger, nullable=True))


def downgrade() -> None:
    for table in TABLES:
        with op.batch_alter_table(table) as batch:
            batch.drop_column("updated_ms")
            batch.drop_column("updated_by")
