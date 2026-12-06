# A changes run failed or waits

Jobs with `changes: delta` (SharePoint Online, OneDrive, M365 Mail, Google Drive; gap T117 S9c)
run changes runs between full runs from the provider's feed, from a checkpoint the last full run
took (`change_checkpoints`).

| Outcome | Meaning | Action |
|---|---|---|
| `changes_waiting` | no full run has taken a checkpoint yet | none; the next full run takes one |
| `failed` `<kind>_changes_expired` | the provider no longer takes the link or token (Graph 410, Drive 400/410), or the HMAC key changed | none: the checkpoint is dropped and changes wait for the next full run; nothing is marked gone |
| `failed` `<kind>_changes_failed` | the feed answered in an unexpected shape | rerun later; a full run takes a new checkpoint |
| `changes_partial` | some changed objects failed to read | as [partial-runs.md](partial-runs.md) |

Check:
1. When the last full run ran (`runs` kind null, status completed or partial) and whether it
   saved a checkpoint (`change_checkpoints.run_id`, `updated_ms`).
2. Expired links often mean changes runs were off for long (Graph keeps delta links for a
   limited time): shorten `changes_every_minutes` or run full runs more often.
3. Objects "gone" after a changes run are `assets.removed_run_id` set: deleted, moved out of
   scope, or under a folder renamed or deleted. They count as unlisted until read again.
4. Not tracked by design: sharing (permission) changes.
