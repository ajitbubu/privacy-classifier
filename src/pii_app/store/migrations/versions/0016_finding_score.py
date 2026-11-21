"""A finding's score (gap T48; engine plan R-OUT-1): the highest score among the value's
occurrences in the latest read of its asset, as the detector gave it (uncalibrated). NULL for
findings stored before this revision and for detectors that give none.

Revision ID: 0016
"""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("findings", sa.Column("score", sa.Float, nullable=True))


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
