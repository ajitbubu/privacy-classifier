"""gap T117 S9b (the scale plan's S9b, infra R13): a rotating OAuth credential shared by the workers
of one ledger run: the current access token and refresh token, sealed under PII_LEDGER_KEY_FILE,
their version, and until when the access token works. Kept only while the run runs.

Revision ID: 0042
"""

import sqlalchemy as sa
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "run_credentials",
        sa.Column("identity", sa.String(64), primary_key=True),  # a digest of run and credential
        sa.Column("run_id", sa.String(36), nullable=False, index=True),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("access_sealed", sa.LargeBinary, nullable=True),
        sa.Column("access_expires_ms", sa.BigInteger, nullable=False),
        sa.Column("refresh_sealed", sa.LargeBinary, nullable=True),
        sa.Column("updated_ms", sa.BigInteger, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("run_credentials")
