"""gap T117 S9c (the scale plan's S9c, infra R14): a source's change checkpoint (a Graph delta link
and what is needed to read changes from it: folder ids and keyed digests, never names), taken by
a full run and moved on by each changes run; and an asset a change feed reported deleted or moved
out of the scanned folder, marked removed by that run (the user's choice: gone at once).

Revision ID: 0043
"""

import sqlalchemy as sa
from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "change_checkpoints",
        sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), primary_key=True),
        sa.Column("state", sa.JSON, nullable=False),
        sa.Column("run_id", sa.String(36), nullable=False),  # the run that moved it last
        sa.Column("updated_ms", sa.BigInteger, nullable=False),
    )
    op.add_column("assets", sa.Column("removed_run_id", sa.String(36), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("assets") as batch:
        batch.drop_column("removed_run_id")
    op.drop_table("change_checkpoints")
