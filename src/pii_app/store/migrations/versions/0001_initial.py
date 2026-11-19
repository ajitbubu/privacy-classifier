"""Initial store: sources, leases, runs, assets, findings, alert_events.

Frozen copy of the schema at this revision; later changes get new revisions.
Revision ID: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sources",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False, unique=True),
        sa.Column("kind", sa.String(50), nullable=False),
        sa.Column("created_ms", sa.BigInteger, nullable=False),
    )
    op.create_table(
        "leases",
        sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), primary_key=True),
        sa.Column("generation", sa.BigInteger, nullable=False),
        sa.Column("holder_run_id", sa.String(36), nullable=True),
        sa.Column("heartbeat_ms", sa.BigInteger, nullable=True),
    )
    op.create_table(
        "runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("lease_generation", sa.BigInteger, nullable=True),
        sa.Column("started_ms", sa.BigInteger, nullable=False),
        sa.Column("finished_ms", sa.BigInteger, nullable=True),
        sa.Column("job_snapshot", sa.JSON, nullable=False),
        sa.Column("versions", sa.JSON, nullable=False),
        sa.Column("summary", sa.JSON, nullable=True),
        sa.Column("error_code", sa.String(100), nullable=True),
    )
    op.create_index("ix_runs_source_started", "runs", ["source_id", "started_ms"])
    op.create_table(
        "assets",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), nullable=False),
        sa.Column("locator", sa.String(2000), nullable=False),
        sa.Column("asset_digest", sa.String(200), nullable=True),
        sa.Column("scan_config_hash", sa.String(64), nullable=True),
        sa.Column("coverage", sa.String(200), nullable=False),
        sa.Column("tier", sa.String(30), nullable=False),
        sa.Column("asset_metadata", sa.JSON, nullable=False),
        sa.Column("last_scanned_run_id", sa.String(36), nullable=True),
        sa.Column("last_seen_run_id", sa.String(36), nullable=False),
        sa.UniqueConstraint("source_id", "locator", name="uq_assets_source_locator"),
    )
    op.create_table(
        "findings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("asset_id", sa.String(36), sa.ForeignKey("assets.id"), nullable=False),
        sa.Column("structural_path", sa.String(1000), nullable=False),
        sa.Column("entity", sa.String(100), nullable=False),
        sa.Column("normalization_version", sa.String(20), nullable=False),
        sa.Column("value_digest", sa.String(64), nullable=False),
        sa.Column("key_id", sa.String(32), nullable=False),
        sa.Column("detectors", sa.JSON, nullable=False),
        sa.Column("internal_label", sa.String(30), nullable=False),
        sa.Column("validation", sa.String(100), nullable=False),
        sa.Column("first_seen_run_id", sa.String(36), nullable=False),
        sa.Column("last_seen_run_id", sa.String(36), nullable=False),
        sa.UniqueConstraint(
            "asset_id", "structural_path", "entity", "normalization_version", "value_digest",
            name="uq_findings_identity",
        ),
    )
    op.create_index("ix_findings_asset", "findings", ["asset_id"])
    op.create_table(
        "alert_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("kind", sa.String(50), nullable=False),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("claim_token", sa.String(36), nullable=True),
        sa.Column("claimed_ms", sa.BigInteger, nullable=True),
        sa.Column("created_ms", sa.BigInteger, nullable=False),
        sa.Column("sent_ms", sa.BigInteger, nullable=True),
    )
    op.create_index("ix_alert_events_status", "alert_events", ["status", "created_ms"])


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
