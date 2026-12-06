# A new table

```python
"""gap TNNN: what the table is for, who writes it, what it never holds.

Revision ID: 00NN
"""

import sqlalchemy as sa
from alembic import op

revision = "00NN"
down_revision = "00MM"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "things",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("source_id", sa.String(36), sa.ForeignKey("sources.id"), nullable=False),
        sa.Column("created_ms", sa.BigInteger, nullable=False),   # times are epoch ms
    )


def downgrade() -> None:
    op.drop_table("things")
```

In `store.py`: the same `sa.Table("things", metadata, ...)` near related tables, with a comment
citing the migration, and `Store` methods for every write.

- Ids are UUID strings; times are BigInteger epoch milliseconds (`self.clock()`).
- Store digests, not names: anything that could name a person is a keyed digest; secrets are
  sealed bytes (`LargeBinary`) under their own key file.
- Writes tied to a run are fenced: `self._fence(conn, lease)` in the same transaction.
- Rows a run owns are removed when the run ends or is abandoned (as `run_credentials`).
