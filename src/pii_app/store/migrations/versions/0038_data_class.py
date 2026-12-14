"""gap T112: a saved source's data class (hot, warm, cold or archive; scale plan §3): when it is
read among sources due at once, and an archive source only when someone asks. NULL is warm, so
every saved source keeps its behaviour.

Revision ID: 0038
"""

import sqlalchemy as sa
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("folder_sources") as batch:
        batch.add_column(sa.Column("data_class", sa.String(10), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("folder_sources") as batch:
        batch.drop_column("data_class")
