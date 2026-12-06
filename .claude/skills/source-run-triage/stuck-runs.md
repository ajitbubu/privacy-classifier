# A run is stuck, skipped as locked, or abandoned

Each source has one lease. A run holds it and beats a heartbeat every `PII_HEARTBEAT_SECONDS`
(15). A second run is `skipped_locked` while the heartbeat is fresh. After
`PII_LEASE_STALE_SECONDS` (120) without one, the next run takes the lease and marks the old run
`abandoned` (`heartbeat_stale`). Full runbook: `docs/runbooks/stuck-lock.md`.

1. Is a run really alive? The worker container (`docker compose -f deploy/compose.yaml ps`,
   worker logs carry codes only), or a `privacy-scan run`/`serve` process for the job.
2. Alive: wait. Never start a second run, never edit `leases` by hand (the generation must only
   move forward; a superseded run stops itself at its next write, exit 6).
3. Dead: once the stale time has passed, the next run takes over. No manual unlock exists.
4. From the UI: Stop on a running run whose worker is gone ends it at once and frees the lease
   (web W92); Pause/Stop on a live run are requests read between objects.
5. The worker died mid-run: check for out-of-memory (`docker inspect` the worker's
   `OOMKilled`, `docker stats`). Large mail and Drive scans have exhausted memory before.
6. Keeps happening while alive: the heartbeat cannot reach the store (store outage, paused
   process); `PII_LEASE_STALE_SECONDS` must be at least twice the heartbeat.
