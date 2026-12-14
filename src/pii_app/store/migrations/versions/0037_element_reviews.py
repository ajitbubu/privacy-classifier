"""web W121: a reviewer's decision on a data element (a column or field path in a structured
object, a data type within a file) of a connected source's object: confirmed or rejected, who and
when, with every decision kept in a history. A rejection marks the element's findings not
sensitive through the existing suppressions; suppressions.element_review_id names the review
that made a mark, so undoing it lifts only those.

Revision ID: 0037
"""

import sqlalchemy as sa
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "element_reviews",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), nullable=False),
        sa.Column("object_key", sa.String(300), nullable=False),
        sa.Column("structural_path", sa.String(1000), nullable=False),
        sa.Column("entity", sa.String(100), nullable=False),
        sa.Column("decision", sa.String(20), nullable=False),
        sa.Column("reason", sa.String(500), nullable=True),
        sa.Column("actor", sa.String(200), nullable=False),
        sa.Column("created_ms", sa.BigInteger, nullable=False),
        sa.UniqueConstraint("source_id", "object_key", "structural_path", "entity",
                            name="uq_element_reviews_element"),
    )
    op.create_table(
        "element_review_events",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), nullable=False),
        sa.Column("object_key", sa.String(300), nullable=False),
        sa.Column("structural_path", sa.String(1000), nullable=False),
        sa.Column("entity", sa.String(100), nullable=False),
        sa.Column("decision", sa.String(20), nullable=False),  # confirmed | rejected | none
        sa.Column("reason", sa.String(500), nullable=True),
        sa.Column("actor", sa.String(200), nullable=False),
        sa.Column("created_ms", sa.BigInteger, nullable=False),
    )
    with op.batch_alter_table("suppressions") as batch:
        batch.add_column(sa.Column("element_review_id", sa.String(36), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("suppressions") as batch:
        batch.drop_column("element_review_id")
    op.drop_table("element_review_events")
    op.drop_table("element_reviews")
