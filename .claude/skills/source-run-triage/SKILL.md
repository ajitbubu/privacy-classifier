---
name: source-run-triage
description: Investigate a failed, partial, stuck or abandoned privacy-classifier source run (scheduled job, saved source or ledger run) from its error code to a cause and a fix, using the runbooks, without rerunning a real source. Use when a run or Scans page shows failed, partial, stuck or throttled.
---

# Source run triage

Category: Incident Runbooks. Symptom, then investigation, then a report.

## Rules

- Do not rerun or start a scan on a real source to "see what happens": scans run only when the
  user asks. Test Connection (`privacy-scan sources test --job`) only with their go-ahead.
- Read counts and codes, never values (see `store-queries`). Never print secrets.

## 1. The symptom

- Which run: `privacy-scan runs --job job.yaml`, or the `runs` row (status, error_code,
  summary.failures, coverage). For a ledger run, `task_counts(run_id)` and the failed tasks'
  error codes.
- Whole run failed (`<kind>_*` code) or some objects failed (`summary.failures`, run partial)?

## 2. Map the code to a runbook

| Symptom | Runbook |
|---|---|
| `<kind>_auth_failed`, `_access_denied`, `_unreachable`, `_*_missing` | `docs/runbooks/<kind>.md` errors table |
| run stuck "running", `skipped_locked` | `docs/runbooks/stuck-lock.md` (lease, heartbeat) |
| a code not in the connector's runbook | `docs/runbooks/source-failure.md` |
| `migrate` or schema errors | `docs/runbooks/migration-failure.md` |
| `throttled`, `<kind>_throttled`, tasks deferred | connector runbook "Throttling" (gap T117: waits past 60 s are deferred, read next run) |
| `<kind>_changes_expired` | changes wait for the next full run; nothing is lost |
| alerts not delivered | `docs/runbooks/alerts-pending.md` |
| keys rotated, fingerprints differ | `docs/runbooks/key-rotation.md` |
| `file_size_limit`, `no_text_extracted` on objects | expected limits; see the connector runbook "Limits" |

## 3. Investigate

Read the connector code path that raises the code (`grep -n '"<code>"' src/pii_app`), the
source's settings in the job file or saved source (form fields, never secrets), and recent runs
for when it started. Check worker health for stuck runs (`docker compose ps`, worker logs: they
carry codes, never values).

## 4. Report

The run, the code, the cause (stated as known or as a hypothesis), the runbook's fix, what the
user needs to do (rotate a secret, grant a scope, allow a host), and whether earlier findings
stay (a failed or partial run never marks unread objects gone).
