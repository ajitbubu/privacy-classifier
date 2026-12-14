---
name: source-run-triage
description: Investigate a failed, partial, stuck or abandoned privacy-classifier source run (scheduled job, saved source or ledger run) from its error code to a cause and a fix, using the runbooks, without rerunning a real source. Use when a run or Scans page shows failed, partial, stuck or throttled.
---

# Source run triage

Category: Incident Runbooks. Find the run (`privacy-scan runs --job job.yaml`, or its `runs`
row: status, error_code, summary), match the symptom below and read the linked file for the
investigation steps. Never rerun or test a real source without the user's go-ahead; read codes
and counts, never values or secrets.

| Symptom | Read |
|---|---|
| Run `failed` with `<kind>_auth_failed`, `_access_denied`, `_unreachable`, `_*_missing` | [connector-errors.md](connector-errors.md) |
| Run `partial`: some objects failed (`summary.failures`) | [partial-runs.md](partial-runs.md) |
| Run stuck `running`, or new runs `skipped_locked`, or `abandoned` | [stuck-runs.md](stuck-runs.md) |
| `throttled`, `<kind>_throttled`, tasks deferred, a provider asked to wait | [throttling.md](throttling.md) |
| Changes run `failed` `<kind>_changes_expired`, or `changes_waiting` | [change-feeds.md](change-feeds.md) |
| Ledger run never finishes, tasks `dead`, `ledger_*` codes | [ledger-runs.md](ledger-runs.md) |

End with the report in [report.md](report.md).
