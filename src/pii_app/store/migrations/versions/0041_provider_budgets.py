"""gap T117 (the scale plan's S9a): a SaaS provider's budget shared by every worker: until when
a provider and tenant asked to be left alone (its Retry-After), and the requests taken in the
current minute against a source's optional limit. A task waiting for a throttled provider counts
its deferrals apart from its attempts.

Revision ID: 0041
"""

import sqlalchemy as sa
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "provider_budgets",
        sa.Column("scope", sa.String(64), primary_key=True),  # a digest, never the scope itself
        sa.Column("blocked_until_ms", sa.BigInteger, nullable=False),
        sa.Column("window_ms", sa.BigInteger, nullable=False),
        sa.Column("window_count", sa.Integer, nullable=False),
    )
    op.add_column("tasks", sa.Column("deferrals", sa.Integer, nullable=False,
                                     server_default="0"))


def downgrade() -> None:
    op.drop_column("tasks", "deferrals")
    op.drop_table("provider_budgets")
