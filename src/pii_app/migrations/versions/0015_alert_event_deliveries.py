"""Record which destinations already accepted each alert event.

An event used to be acked only when every destination accepted it in one pass,
so one failing destination made every working one receive it again on each
run. alert_events.delivered_to lists the destination keys (alerts.destination_key:
a hash, never a URL or address) that accepted it; a retry sends only to the rest.
NULL means none yet.

Revision ID: 0015
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("alert_events", sa.Column("delivered_to", sa.JSON, nullable=True))


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
