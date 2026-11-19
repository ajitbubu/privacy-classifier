"""Record a keyed hash of each segment's text for scanned images and PDFs.

Redaction reads an image or a scanned page again with OCR and places boxes by
the scan's offsets. scan_files.segment_digests lets it refuse the file
(source_map_mismatch) when the text it reads now is not the text the scan read:
another OCR engine, language or Tesseract version would otherwise put boxes on
the wrong words. NULL for other file types and for files scanned before this.

Revision ID: 0014
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scan_files", sa.Column("segment_digests", sa.JSON, nullable=True))


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
