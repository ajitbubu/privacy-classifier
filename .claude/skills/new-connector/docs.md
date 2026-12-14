# Runbook and docs

- `docs/runbooks/<kind>.md` with the sections the others use: what you need (the app or
  account, its scopes, the secret files), the job file (a complete example), how it reads
  (listing, change tokens, limits), errors (code, cause, fix), limits.
- `CLAUDE.md`: a line under "Scheduled source scanning -> connectors/" saying what it reads,
  how it signs in, its modes, and "not yet run on a real system" while that is true; add it to
  the "Production gaps" fakes list.
- The gap-plan entry: what was built, its tests, what is left.
- `docs/runbooks/real-service-tests.md` if a real-account test was added.
- `docs/runbooks/README.md` lists the runbook.
