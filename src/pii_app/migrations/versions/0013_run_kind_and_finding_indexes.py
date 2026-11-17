"""Mark runs of changed files, index findings for lookup and alerts, and bind
sessions to the key they were signed in with.

- runs.kind: "changes" for a run of changed files only (plan C2); NULL for a full
  run. The scheduler's due time ignores every changes run, whatever its status:
  one that failed or was skipped must not push back the next full listing.
- ix_findings_digest (POST /v1/lookup) and ix_findings_first_seen (composing a
  new_findings alert) replace full scans of the findings table.

Revision ID: 0013
"""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("kind", sa.String(20), nullable=True))
    op.create_index("ix_findings_digest", "findings", ["value_digest", "entity"])
    op.create_index("ix_findings_first_seen", "findings", ["first_seen_run_id"])
    # The SHA-256 of the key a session was signed in with: a rotated key ends its
    # sessions. Sessions from before this column have none and must sign in again.
    op.add_column("sessions", sa.Column("key_digest", sa.String(64), nullable=True))


def downgrade() -> None:
    raise NotImplementedError("forward-only migrations; restore a backup to roll back")
