"""gap T141 (infra T15, R33): a run's objects listed and read and the findings they held, and a
source's objects read in its kept figures, as 64-bit counts. A campaign of thousands of terabytes
in small files lists more than 2**31 objects; PostgreSQL's 32-bit INTEGER refused such a count.
Widening keeps every value; narrowing back fails on a value that does not fit, never truncates.

Revision ID: 0045
"""

import sqlalchemy as sa
from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None

COLUMNS = {"runs": (("assets_total", True), ("assets_done", True), ("findings_found", True)),
           "source_summaries": (("assets_scanned", False),)}


def upgrade() -> None:
    for table, columns in COLUMNS.items():
        with op.batch_alter_table(table) as batch:
            for name, nullable in columns:
                batch.alter_column(name, type_=sa.BigInteger, existing_type=sa.Integer,
                                   existing_nullable=nullable)


def downgrade() -> None:
    for table, columns in COLUMNS.items():
        with op.batch_alter_table(table) as batch:
            for name, nullable in columns:
                batch.alter_column(name, type_=sa.Integer, existing_type=sa.BigInteger,
                                   existing_nullable=nullable)
