# SAP connector rollout and rollback

This runbook describes a controlled SAP rollout using the connector and run controls in this
repository. It is an operator procedure, not evidence that any SAP tenant is compatible. Do not
enable production scans until each gate below has an owner and recorded evidence.

## Before the first SAP connection

Complete the [SAP access and workload inventory](sap-access-inventory.md) with SAP Basis, the
application/data owner, IAM and privacy/security. Record one product/version/protocol combination
per entry. Do not place passwords, tokens, private keys, personal data or raw SAP records in the
inventory. Resolve all of the following before enabling a source:

- A named source owner and production stop/rollback owner.
- Exact API services, HANA schemas/tables, or RFC function/table allowlists, approved by the
  relevant SAP owner. HR tables require separate HR-owner approval.
- Read-only principal, least-privilege result, TLS trust and credential rotation/revocation test.
- Approved request rate, concurrent connections, scan window, maximum rows/pages, and source-side
  load limits.
- Synthetic or approved planted test data, a forbidden-resource check, pagination/recovery test,
  and evidence for the exact SAP release and service configuration.
- A tested deployment rollback and explicit database-migration compatibility decision.

If a gate is open, keep the connector in a test tenant or leave it disabled. Mock tests and build
results do not satisfy a live compatibility or source-load gate.

## Staged enablement

1. Record the deployment version, connector kind, source identifier, protocol/version, selected
   scope, credential reference, budget, model/policy versions, and approval in the change record.
2. Use a dedicated non-production tenant first. Run `privacy-scan sources test --job <job.yaml>`
   for a job-file source, or the saved-source **Test Connection** action. Confirm the explicit
   probe result and verify the source's audit record. A successful probe verifies only the tested
   list/read operation; it is not a full compatibility or coverage result.
3. Start with metadata-only or a small sample scope. Confirm discovered entities and fields with
   the SAP owner. Then run a narrowly scoped full scan of approved synthetic/planted records.
4. Review the recorded run status, coverage and partial reasons, HTTP/SQL request counts, throttling
   and wait counters, checkpoint behavior, worker load, and SAP-side dialog/work-process/database
   impact. Confirm no raw confidential values appear in logs or telemetry.
5. Expand one source scope at a time only after the owner-approved load and coverage gates pass.
   Keep production schedules off until the scope is signed off. Set request and concurrency budgets
   explicitly; do not rely on defaults for production SAP capacity.
6. Recheck after connector, SAP release, API service, credential, policy/model or schema changes.
   Pin the exact versions and run evidence in the source inventory/change record.

## Pause and rollback

### Revoke a source

Use `POST /v1/sources/{name}/revoke` (administrator only) when a source must be withdrawn, not
merely paused for maintenance. The operation writes a permanent tombstone, removes the saved
encrypted connection definition, stops and fences an active run, cancels queued ledger work and
unsent alerts, and removes the source from ordinary result and inventory views. Saved summary,
inventory and risk report snapshots that name the source are removed; other reports stay. The
source name cannot be reused after revocation; create a new source under a new name after the
incident owner approves access again.

Deleting a saved or folder source in the UI is not a revocation (sap R18, decided 2026-12-07): it
removes the definition and its credentials, stops a scan going for it (`source_deleted`) and cancels
its queued ledger work, but writes no tombstone and hides nothing. A source that never ran can be
re-created under the same name; one that has run keeps its history under its name, so the name
stays taken: creating it again answers 409 `source_name_has_history` (decided 2026-12-07: choose
another name). The stopped run shows "The scan stopped because its source was deleted." on Scans.

The revoke operation does **not** physically erase historical run/finding rows, external
projections, delivered notifications or backups. It returns `purge: not_performed`, with a note that
the data is hidden, not erased, until retention or a manual purge; do not treat it as a completed
erasure request. Follow the product's retention and legal-hold procedure, preserve the
revocation tombstone during restores, and verify each external projection and backup restore before
closing a deletion request. Until that purge/restore workflow is implemented and rehearsed, escalate
formal erasure requests to the data-retention owner.

### Stop new work

- Turn off the saved source schedule in Sources, or stop/reconfigure the job-file scheduler so it no
  longer submits SAP scans. Also stop any external scheduler or manual invocation that can enqueue
  the source.
- Remove or disable queued Scan Now requests where the UI provides that control. Verify the source
  no longer appears as queued in Scans.
- For a running source scan, use Scans → the run's **Stop** control. Verify the run reaches a
  terminal state. A stop can leave the current run partial; retain that outcome in the incident
  record and do not reinterpret it as complete.
- If the worker ignores controls or continues issuing source requests, isolate/stop the worker
  deployment using the environment's approved operations procedure. Preserve logs and run IDs.

### Revert the application safely

- Keep admissions paused while identifying the last known-good application version and the exact
  migration revision installed. Do not delete source definitions, findings, run manifests, or
  checkpoints as a rollback shortcut.
- Check whether the previous application version can read the installed schema. Revisions 0048–0050
  add partition manifests and record-identity columns/uniqueness; older application/schema pairs
  are not assumed compatible. Prefer a forward fix or a tested compatible application rollback.
- Do not run `privacy-scan migrate --to <older-revision> --yes` on production as a routine rollback:
  downgrade migrations can remove schema and identity evidence, and they do not restore a database
  snapshot. A schema downgrade requires a separately reviewed recovery plan, verified backup and
  restore rehearsal, and owner approval.
- Once the compatible version is deployed, verify the worker and API versions, schema revision,
  lease/queue health, source schedule state, and that committed findings remain visible and
  deduplicated. Re-enable only the last approved scope after the incident owner signs off.

## Evidence to retain

Record source ID and SAP system alias, protocol/version, software and migration revisions, run IDs,
scope fingerprint, start/end time, outcome, coverage/partial reasons, safe operational counters,
source-side impact, pause/rollback actions and actors, restore checks, and approval to resume. Do not
retain raw SAP rows, credentials, tokens, private keys, or unrestricted host/error payloads in the
change record.

## Current limits

The repository has per-run pause/resume/stop controls and schedule switches. It does not yet provide
a single SAP-wide admission kill switch, automated connector-version canary, scheduled connection
health probes, live source-lag calculation, or an end-to-end production rollback rehearsal. Those
remain implementation and deployment qualification work. No production SAP system is currently
claimed as validated by this repository's mock-service test results.
