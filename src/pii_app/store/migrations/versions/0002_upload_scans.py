"""Upload scans for the UI: scans, scan_files, occurrences, type_decisions,
approvals, approval_items, redaction_runs, redaction_files, workers.

Frozen copy of the schema at this revision; later changes get new revisions.
Revision ID: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "scans",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), nullable=False,
                  unique=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("control", sa.String(10), nullable=True),
        sa.Column("config", sa.JSON, nullable=False),
        sa.Column("config_hash", sa.String(64), nullable=False),
        sa.Column("created_by", sa.String(200), nullable=False),
        sa.Column("created_ms", sa.BigInteger, nullable=False),
        sa.Column("started_ms", sa.BigInteger, nullable=True),
        sa.Column("finished_ms", sa.BigInteger, nullable=True),
        sa.Column("current_run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=True),
        sa.Column("files_total", sa.Integer, nullable=False),
        sa.Column("files_state", sa.String(20), nullable=False),
        sa.Column("expires_ms", sa.BigInteger, nullable=False),
        sa.Column("error_code", sa.String(100), nullable=True),
        sa.Column("files_deleted_ms", sa.BigInteger, nullable=True),
        sa.Column("results_snapshot", sa.JSON, nullable=True),
    )
    op.create_index("ix_scans_state_created", "scans", ["state", "created_ms"])

    op.create_table(
        "scan_files",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("scan_id", sa.String(36), sa.ForeignKey("scans.id"), nullable=False),
        sa.Column("asset_id", sa.String(36), sa.ForeignKey("assets.id"), nullable=True),
        # Run whose results are current for this file (None until first scanned).
        sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=True),
        # Upload name with detected personal data masked (connectors.mask_locator).
        sa.Column("display_name", sa.String(1000), nullable=False),
        sa.Column("ordinal", sa.Integer, nullable=False),
        sa.Column("extension", sa.String(20), nullable=False),
        sa.Column("size_bytes", sa.BigInteger, nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("storage_key", sa.String(200), nullable=False),
        sa.Column("stage", sa.String(20), nullable=False),
        sa.Column("coverage", sa.String(20), nullable=True),
        sa.Column("coverage_reasons", sa.JSON, nullable=False),
        sa.Column("error_code", sa.String(100), nullable=True),
        sa.Column("findings_count", sa.Integer, nullable=False),
        sa.Column("started_ms", sa.BigInteger, nullable=True),
        sa.Column("finished_ms", sa.BigInteger, nullable=True),
        sa.UniqueConstraint("scan_id", "ordinal", name="uq_scan_files_ordinal"),
    )

    op.create_table(
        "occurrences",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("scan_file_id", sa.String(36), sa.ForeignKey("scan_files.id"),
                  nullable=False),
        sa.Column("finding_id", sa.String(36), sa.ForeignKey("findings.id"), nullable=False),
        sa.Column("locus", sa.String(1000), nullable=False),
        sa.Column("locus_start", sa.Integer, nullable=False),
        sa.Column("locus_end", sa.Integer, nullable=False),
        sa.Column("segment_id", sa.String(100), nullable=False),
        sa.Column("segment_start", sa.Integer, nullable=False),
        sa.Column("segment_end", sa.Integer, nullable=False),
        sa.Column("entity", sa.String(100), nullable=False),
        sa.Column("detectors", sa.JSON, nullable=False),
        sa.Column("validation", sa.String(100), nullable=False),
        sa.Column("decision", sa.String(10), nullable=True),
        sa.Column("decision_style", sa.String(20), nullable=True),
        sa.Column("decision_reason", sa.String(500), nullable=True),
        sa.Column("decided_by", sa.String(200), nullable=True),
        sa.Column("decided_ms", sa.BigInteger, nullable=True),
        sa.UniqueConstraint("run_id", "scan_file_id", "locus", "locus_start", "locus_end",
                            "entity", name="uq_occurrences_identity"),
    )
    op.create_index("ix_occurrences_file_entity", "occurrences", ["scan_file_id", "entity"])

    op.create_table(
        "type_decisions",
        sa.Column("scan_id", sa.String(36), sa.ForeignKey("scans.id"), primary_key=True),
        sa.Column("entity", sa.String(100), primary_key=True),
        sa.Column("decision", sa.String(10), nullable=False),
        sa.Column("style", sa.String(20), nullable=True),
        sa.Column("reason", sa.String(500), nullable=True),
        sa.Column("decided_by", sa.String(200), nullable=False),
        sa.Column("decided_ms", sa.BigInteger, nullable=False),
        sa.CheckConstraint("decision <> 'keep' OR reason IS NOT NULL",
                           name="ck_type_decisions_keep_reason"),
    )

    op.create_table(
        "approvals",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("scan_id", sa.String(36), sa.ForeignKey("scans.id"), nullable=False),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("approved_by", sa.String(200), nullable=False),
        sa.Column("created_ms", sa.BigInteger, nullable=False),
        sa.Column("occurrences_hash", sa.String(64), nullable=False),
        sa.Column("config_hash", sa.String(64), nullable=False),
        sa.Column("style_hash", sa.String(64), nullable=False),
        sa.Column("sources_hash", sa.String(64), nullable=False),
        sa.Column("removal_inventory", sa.JSON, nullable=False),
    )
    op.create_index("ix_approvals_scan_created", "approvals", ["scan_id", "created_ms"])

    op.create_table(
        "approval_items",
        sa.Column("approval_id", sa.String(36), sa.ForeignKey("approvals.id"),
                  primary_key=True),
        sa.Column("occurrence_id", sa.String(36), sa.ForeignKey("occurrences.id"),
                  primary_key=True),
        sa.Column("decision", sa.String(10), nullable=False),
        sa.Column("style", sa.String(20), nullable=True),
        sa.Column("reason", sa.String(500), nullable=True),
        sa.Column("provenance", sa.String(120), nullable=False),
    )

    op.create_table(
        "redaction_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("scan_id", sa.String(36), sa.ForeignKey("scans.id"), nullable=False),
        sa.Column("approval_id", sa.String(36), sa.ForeignKey("approvals.id"),
                  nullable=False, unique=True),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("lease_generation", sa.BigInteger, nullable=True),
        sa.Column("heartbeat_ms", sa.BigInteger, nullable=True),
        sa.Column("created_ms", sa.BigInteger, nullable=False),
        sa.Column("started_ms", sa.BigInteger, nullable=True),
        sa.Column("finished_ms", sa.BigInteger, nullable=True),
        sa.Column("error_code", sa.String(100), nullable=True),
    )
    op.create_index("ix_redaction_runs_scan_created", "redaction_runs",
                    ["scan_id", "created_ms"])

    op.create_table(
        "redaction_files",
        sa.Column("run_id", sa.String(36), sa.ForeignKey("redaction_runs.id"),
                  primary_key=True),
        sa.Column("scan_file_id", sa.String(36), sa.ForeignKey("scan_files.id"),
                  primary_key=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("reason_code", sa.String(100), nullable=True),
        sa.Column("output_key", sa.String(200), nullable=True),
        sa.Column("finished_ms", sa.BigInteger, nullable=True),
    )

    op.create_table(
        "workers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("started_ms", sa.BigInteger, nullable=False),
        sa.Column("heartbeat_ms", sa.BigInteger, nullable=False),
    )


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
