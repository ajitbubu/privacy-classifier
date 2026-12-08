"""gap T117: provisional partition finding outcomes.

Revision ID: 0049
"""

import sqlalchemy as sa
from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "partition_findings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("manifest_id", sa.String(36),
                  sa.ForeignKey("partition_manifests.id"), nullable=False),
        sa.Column("structural_path", sa.String(1000), nullable=False),
        sa.Column("column_name", sa.String(1000), nullable=True),
        sa.Column("entity", sa.String(100), nullable=False),
        sa.Column("normalization_version", sa.String(20), nullable=False),
        sa.Column("value_digest", sa.String(64), nullable=False),
        sa.Column("key_id", sa.String(32), nullable=False),
        sa.Column("detectors", sa.JSON, nullable=False),
        sa.Column("internal_label", sa.String(30), nullable=False),
        sa.Column("validation", sa.String(100), nullable=False),
        sa.Column("score", sa.Float, nullable=True),
        sa.UniqueConstraint("manifest_id", "structural_path", "entity", "normalization_version",
                            "value_digest", name="uq_partition_finding_identity"),
    )
    op.create_index("ix_partition_findings_manifest", "partition_findings",
                    ["manifest_id", "column_name", "entity"])
    op.create_table(
        "partition_finding_segments",
        sa.Column("finding_id", sa.String(36), sa.ForeignKey("partition_findings.id"),
                  primary_key=True),
        sa.Column("segment_id", sa.String(200), primary_key=True),
        sa.Column("validation", sa.String(100), nullable=False),
    )
    op.create_index("ix_partition_finding_segments_segment", "partition_finding_segments",
                    ["segment_id"])


def downgrade() -> None:
    op.drop_index("ix_partition_finding_segments_segment", table_name="partition_finding_segments")
    op.drop_table("partition_finding_segments")
    op.drop_index("ix_partition_findings_manifest", table_name="partition_findings")
    op.drop_table("partition_findings")
