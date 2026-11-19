# Runbooks: scheduled scanning

For operators of `privacy-scan run` / `privacy-scan serve`. Each runbook starts from what
you see (an exit code, a status, an alert) and ends with how to confirm the fix.

These were written from the code and its tests. They have not yet been exercised on a
deployed stack: there is no container image or compose file (plan task T16).

| You see | Runbook |
|---|---|
| A run reports `skipped_locked`, or never seems to start | [stuck-lock.md](stuck-lock.md) |
| Exit code 4, or `"pending"` above 0 under `alerts` | [alerts-pending.md](alerts-pending.md) |
| Run status `failed` or `partial` (exit code 5) | [source-failure.md](source-failure.md) |
| You need to rotate the fingerprint key, or see `Key error:` | [key-rotation.md](key-rotation.md) |
| `Store error:` (exit code 3) | [migration-failure.md](migration-failure.md) |
| Setting up tokenize, giving someone the detokenize permission, an erasure request, or `vault_*` codes | [vault.md](vault.md) |

## Exit codes of `privacy-scan run`

| Code | Meaning |
|---|---|
| 0 | Run completed, or skipped because another run holds the source |
| 2 | Configuration error: job file, key ring, alert secret, dictionary, settings |
| 3 | Store error: unreachable, not migrated, or schema version mismatch |
| 4 | Run completed but some alerts are still undelivered |
| 5 | Run failed, or completed with failed assets (`partial`) |
| 6 | Run stopped because another run took over its lease (`superseded`) |

## First commands

```bash
privacy-scan runs --job job.yaml            # recent runs: status, error code, counts
privacy-scan sources test --job job.yaml    # can the source be listed and read? scans nothing
privacy-scan sources discover --parent /mnt/shares --job a.yaml --job b.yaml
                                            # which folders of the parent does no job scan?
privacy-scan report --job job.yaml --format html --out inventory.html
```

Output and logs carry run ids, counts and fixed codes. They never carry file paths,
detected values or secrets, so they are safe to paste into a ticket.
