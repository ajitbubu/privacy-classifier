"""gap T117: opaque, fenced provider partition manifests.

Revision ID: 0048
"""

import sqlalchemy as sa
from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "partition_plans",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("object_key", sa.String(64), nullable=False),
        sa.Column("plan_version", sa.String(100), nullable=False),
        sa.Column("locator", sa.String(2000), nullable=False),
        sa.Column("expected_parts", sa.Integer, nullable=False),
        sa.Column("plan_digest", sa.String(64), nullable=False),
        sa.Column("publication_status", sa.String(20), nullable=False,
                  server_default="pending"),
        sa.Column("asset_id", sa.String(36), nullable=True),
        sa.Column("published_ms", sa.BigInteger, nullable=True),
        sa.Column("created_ms", sa.BigInteger, nullable=False),
        sa.UniqueConstraint("run_id", "object_key", "plan_version",
                            name="uq_partition_plan_identity"),
    )
    op.create_table(
        "partition_manifests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("plan_id", sa.String(36), sa.ForeignKey("partition_plans.id"), nullable=False),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("object_key", sa.String(64), nullable=False),
        sa.Column("plan_version", sa.String(100), nullable=False),
        sa.Column("partition_id", sa.String(64), nullable=False),
        sa.Column("ref_sealed", sa.LargeBinary, nullable=False),
        sa.Column("checkpoint_sealed", sa.LargeBinary, nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("generation", sa.BigInteger, nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("claimed_by", sa.String(200), nullable=True),
        sa.Column("heartbeat_ms", sa.BigInteger, nullable=True),
        sa.Column("coverage", sa.JSON, nullable=True),
        sa.Column("consistency", sa.JSON, nullable=True),
        sa.Column("table_profile", sa.JSON, nullable=True),
        sa.Column("created_ms", sa.BigInteger, nullable=False),
        sa.Column("finished_ms", sa.BigInteger, nullable=True),
        sa.UniqueConstraint("run_id", "object_key", "plan_version", "partition_id",
                            name="uq_partition_manifest_identity"),
    )
    op.create_index("ix_partition_manifests_ready", "partition_manifests", ["created_ms", "id"],
                    postgresql_where=sa.text("status = 'ready'"),
                    sqlite_where=sa.text("status = 'ready'"))
    op.create_index("ix_partition_manifests_asset", "partition_manifests",
                    ["run_id", "object_key", "plan_version"])


def downgrade() -> None:
    op.drop_index("ix_partition_manifests_asset", table_name="partition_manifests")
    op.drop_index("ix_partition_manifests_ready", table_name="partition_manifests")
    op.drop_table("partition_manifests")
    op.drop_table("partition_plans")
