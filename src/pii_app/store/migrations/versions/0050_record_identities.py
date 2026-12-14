"""Add keyed structured-record identity to findings and provisional partition outcomes.

Revision ID: 0050
"""

import sqlalchemy as sa
from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("findings") as batch:
        batch.add_column(sa.Column("record_identity_key_id", sa.String(32),
                                   nullable=False, server_default=""))
        batch.add_column(sa.Column("record_identity_digest", sa.String(64),
                                   nullable=False, server_default=""))
        batch.drop_constraint("uq_findings_identity", type_="unique")
        batch.create_unique_constraint(
            "uq_findings_identity",
            ["asset_id", "structural_path", "entity", "normalization_version",
             "value_digest", "record_identity_digest"],
        )

    with op.batch_alter_table("partition_findings") as batch:
        batch.add_column(sa.Column("record_identity_key_id", sa.String(32), nullable=False,
                                   server_default=""))
        batch.add_column(sa.Column("record_identity_digest", sa.String(64), nullable=False,
                                   server_default=""))
        batch.drop_constraint("uq_partition_finding_identity", type_="unique")
        batch.create_unique_constraint(
            "uq_partition_finding_identity",
            ["manifest_id", "structural_path", "entity", "normalization_version",
             "value_digest", "record_identity_digest"],
        )


def downgrade() -> None:
    # sap R11 (review M6): below 0050 a finding is unique without its record identity, so
    # findings that differ only by it would have to merge into one. A downgrade never drops
    # findings: it is refused with a code (the transaction rolls back, the store stays at 0050+).
    from pii_app.store.store import StoreError

    bind = op.get_bind()
    for table, owner in (("findings", "asset_id"), ("partition_findings", "manifest_id")):
        merged = bind.execute(sa.text(
            f"SELECT 1 FROM {table} GROUP BY {owner}, structural_path, entity, "
            "normalization_version, value_digest HAVING COUNT(*) > 1")).first()
        if merged is not None:
            raise StoreError("migration_downgrade_would_merge_findings")

    with op.batch_alter_table("partition_findings") as batch:
        batch.drop_constraint("uq_partition_finding_identity", type_="unique")
        batch.create_unique_constraint(
            "uq_partition_finding_identity",
            ["manifest_id", "structural_path", "entity", "normalization_version",
             "value_digest"],
        )
        batch.drop_column("record_identity_digest")
        batch.drop_column("record_identity_key_id")

    with op.batch_alter_table("findings") as batch:
        batch.drop_constraint("uq_findings_identity", type_="unique")
        batch.create_unique_constraint(
            "uq_findings_identity",
            ["asset_id", "structural_path", "entity", "normalization_version", "value_digest"],
        )
        batch.drop_column("record_identity_digest")
        batch.drop_column("record_identity_key_id")
