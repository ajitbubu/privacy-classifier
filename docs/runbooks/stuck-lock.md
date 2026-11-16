# A run is skipped as locked

## What you see
`privacy-scan run` prints `"status": "skipped_locked"` and exits 0, or
`privacy-scan runs --job job.yaml` shows a run stuck in `running`.

## Why
Each source has one lease. A run holds it and refreshes a heartbeat every
`PII_HEARTBEAT_SECONDS` (default 15). A second run of the same source is skipped while that
heartbeat is fresh. This is correct when another run really is in progress.

If the holder was killed, nothing releases the lease. It becomes stale after
`PII_LEASE_STALE_SECONDS` (default 120) without a heartbeat. The next run then takes the
lease and marks the dead run `abandoned` with error code `heartbeat_stale`.

## What to do
1. Check whether a run is really in progress: is a `privacy-scan run` or `serve` process
   alive for this job, on this or another machine?
2. If one is alive, wait. Do not start a second one.
3. If none is alive, wait until `PII_LEASE_STALE_SECONDS` has passed since it died, then run
   the job again. No manual unlock is needed, and none exists.

Do not edit the `leases` table by hand. A run that lost its lease but is still alive stops
itself at its next write (`superseded`, exit code 6), and that protection depends on the
lease generation only ever moving forward.

## Confirm
`privacy-scan runs --job job.yaml` shows the old run as `abandoned` and a new run as
`completed` or `partial`.

## If it keeps happening
A run that is alive but marked stale means the heartbeat could not reach the store for two
minutes (store outage, or a paused process). Raise `PII_LEASE_STALE_SECONDS`; it must be at
least twice `PII_HEARTBEAT_SECONDS`.
