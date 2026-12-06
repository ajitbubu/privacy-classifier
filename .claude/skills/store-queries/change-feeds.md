# Change feeds

- `change_checkpoints` (source_id, state JSON, run_id, updated_ms): one per source with
  `changes: delta`. The state holds links or tokens, folder ids and keyed digests, never names.
  `Store.change_checkpoint(source_id)` reads it.
- `assets.removed_run_id`: set when a changes run found the object deleted, moved out or under a
  folder renamed or deleted; cleared when a read records it again.
- Changes runs: `runs.kind = 'changes'`, summary `changes.read` and `changes.removed`.

Questions this answers: when the last checkpoint was taken (`updated_ms`), which run took it,
how many objects the feeds marked gone this week, whether changes are waiting for a full run
(no checkpoint row).
