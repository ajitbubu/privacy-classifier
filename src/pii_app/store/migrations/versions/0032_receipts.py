"""web W55 (redesign E2, redesign O1, E-O6, E-O7): a redacted copy's receipt outlives its files.
redaction_files.counts freezes the per-type counts when the file is recorded (written for a
verified copy, approved otherwise), since Delete Scan Files Now removes the approval items they
come from; redaction_runs.versions records the versions that ran the verifying re-scan.
Null for files and runs recorded before this revision.

Revision ID: 0032
"""

import sqlalchemy as sa
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("redaction_files", sa.Column("counts", sa.JSON, nullable=True))
    op.add_column("redaction_runs", sa.Column("versions", sa.JSON, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("redaction_runs") as batch:
        batch.drop_column("versions")
    with op.batch_alter_table("redaction_files") as batch:
        batch.drop_column("counts")
