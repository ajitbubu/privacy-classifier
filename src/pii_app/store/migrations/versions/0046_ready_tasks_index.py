"""gap T114: ready ledger tasks in claim order. claim_tasks takes the oldest ready tasks
(created_ms, id) of running runs; with millions of tasks done in a run, the status index alone
left PostgreSQL sorting every ready row on each claim. A partial index of the ready rows, in that
order, keeps a claim's read small whatever a run has done.

Revision ID: 0046
"""

import sqlalchemy as sa
from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None

READY = sa.text("status = 'ready'")


def upgrade() -> None:
    op.create_index("ix_tasks_ready_order", "tasks", ["created_ms", "id"],
                    postgresql_where=READY, sqlite_where=READY)


def downgrade() -> None:
    op.drop_index("ix_tasks_ready_order", table_name="tasks")
