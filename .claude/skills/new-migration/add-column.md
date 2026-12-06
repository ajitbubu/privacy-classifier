# A column or index on an existing table

```python
def upgrade() -> None:
    op.add_column("assets", sa.Column("removed_run_id", sa.String(36), nullable=True))
    # or, for a counter: sa.Column("deferrals", sa.Integer, nullable=False, server_default="0")


def downgrade() -> None:
    with op.batch_alter_table("assets") as batch:   # SQLite cannot drop a column in place
        batch.drop_column("removed_run_id")
```

- Existing rows must stay valid: `nullable=True`, or `nullable=False` with a `server_default`.
- Mirror it in `store.py` with a comment: `# migration 00NN (gap TNNN): what it means`.
- Every query that should honour the column changes with it (for example, a "removed" column
  must be excluded from every listing query); grep the table's uses in `store.py` and `api/`.
- Indexes: `op.create_index("ix_<table>_<cols>", "<table>", [...])`, dropped in downgrade.
