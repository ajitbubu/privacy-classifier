"""gap T114: the task ledger (PostgreSQL only; the scale plan's S4a): a run's work as tasks that
workers claim, each claim a new generation that its commit is fenced on. ref_sealed holds the raw
object reference sealed under PII_LEDGER_KEY_FILE; object_key a keyed digest of its locator.

Revision ID: 0039
"""

import sqlalchemy as sa
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tasks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("object_key", sa.String(64), nullable=False),
        sa.Column("locator", sa.String(2000), nullable=True),
        sa.Column("ref_sealed", sa.LargeBinary, nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("generation", sa.BigInteger, nullable=False),
        sa.Column("claimed_by", sa.String(200), nullable=True),
        sa.Column("heartbeat_ms", sa.BigInteger, nullable=True),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("not_before_ms", sa.BigInteger, nullable=False),
        sa.Column("error_code", sa.String(100), nullable=True),
        sa.Column("created_ms", sa.BigInteger, nullable=False),
        sa.Column("finished_ms", sa.BigInteger, nullable=True),
        sa.UniqueConstraint("run_id", "object_key", name="uq_tasks_run_object"),
    )
    op.create_index("ix_tasks_status_run", "tasks", ["status", "run_id", "not_before_ms"])


def downgrade() -> None:
    op.drop_index("ix_tasks_status_run", table_name="tasks")
    op.drop_table("tasks")
