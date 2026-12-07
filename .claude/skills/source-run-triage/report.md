# The triage report

Keep it short and factual:

- **Run:** source name, run id, kind (full, changes, ledger), status, when.
- **Code:** the error or failure codes and counts.
- **Cause:** what you found, marked as confirmed (with the evidence) or as a hypothesis.
- **Fix:** the runbook's step, and who does it (the user: rotate a secret, grant a scope, allow
  a host; or nothing: read next run).
- **Findings:** whether earlier findings stay. A failed or partial run never marks unread
  objects gone; a changes run marks gone only what the feed reported.
- **Not checked:** anything you could not verify without running the source.

Never include values, filenames, paths, ids from the provider, tokens or secrets.
