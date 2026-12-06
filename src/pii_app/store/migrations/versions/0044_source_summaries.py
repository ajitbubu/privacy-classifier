"""gap T131 (infra T10, R22; the user's choice: recompute when a run ends): each scheduled source's
Overview figures (objects read, values by data type and tier, values by when first found), kept
when a run of it ends and when a reviewer's mark changes them, so the Overview, Sources, Data
Inventory and Reports read one row per source instead of counting every finding. Counts only,
never a value or a locator.

Revision ID: 0044
"""

import sqlalchemy as sa
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "source_summaries",
        sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), primary_key=True),
        sa.Column("assets_scanned", sa.Integer, nullable=False),
        sa.Column("findings", sa.JSON, nullable=False),    # [{entity, tier, count}]
        sa.Column("first_seen", sa.JSON, nullable=False),  # [{ms, count}]
        sa.Column("computed_ms", sa.BigInteger, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("source_summaries")
