"""gap T117: expiring provider concurrency permits shared by workers.

Revision ID: 0047
"""

import sqlalchemy as sa
from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "provider_slots",
        sa.Column("token", sa.String(36), primary_key=True),
        sa.Column("scope", sa.String(64), nullable=False),
        sa.Column("expires_ms", sa.BigInteger, nullable=False),
    )
    op.create_index("ix_provider_slots_scope_expiry", "provider_slots", ["scope", "expires_ms"])


def downgrade() -> None:
    op.drop_index("ix_provider_slots_scope_expiry", table_name="provider_slots")
    op.drop_table("provider_slots")
