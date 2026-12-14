"""Record a bounded failure reason when a provider partition plan cannot publish.

Revision ID: 0052
"""

import sqlalchemy as sa
from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("partition_plans", sa.Column("publication_error", sa.String(100), nullable=True))


def downgrade() -> None:
    op.drop_column("partition_plans", "publication_error")
