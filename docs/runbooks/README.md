# Runbooks

Each runbook starts from what you see (an exit code, a status, an error) and ends with how
to confirm the fix.

The upload product (the web UI and the API over https, deploy/compose.yaml):
[upload-server.md](upload-server.md), for a server that does not start, an error page in
the browser, or sign-in that fails.

## Scheduled scanning

For operators of `privacy-scan run` / `privacy-scan serve`. These were written from the
code and its tests, not from a deployed stack.

| You see | Runbook |
|---|---|
| A run reports `skipped_locked`, or never seems to start | [stuck-lock.md](stuck-lock.md) |
| Exit code 4, or `"pending"` above 0 under `alerts` | [alerts-pending.md](alerts-pending.md) |
| Run status `failed` or `partial` (exit code 5) | [source-failure.md](source-failure.md) |
| You need to rotate the fingerprint key, or see `Key error:` | [key-rotation.md](key-rotation.md) |
| `Store error:` (exit code 3) | [migration-failure.md](migration-failure.md) |
| Setting up tokenize, giving someone the detokenize permission, an erasure request, or `vault_*` codes | [vault.md](vault.md) |
| Scanning an IBM i system (DB2 for i), or `db2i_*` and `java_runtime_missing` codes | [db2-for-i.md](db2-for-i.md) |
| Scanning SAP ECC / S/4 tables through RFC, or `sap_rfc_*` codes | [sap-rfc.md](sap-rfc.md) |
| Scanning a Salesforce org, or `salesforce_*` codes | [salesforce.md](salesforce.md) |
| Scanning a HubSpot account, or `hubspot_*` codes | [hubspot.md](hubspot.md) |
| Scanning an Outreach org, or `outreach_*` codes | [outreach.md](outreach.md) |
| Scanning Slack channels, or `slack_*` codes | [slack.md](slack.md) |
| Scanning a Highspot instance, or `highspot_*` codes | [highspot.md](highspot.md) |
| Scanning a Firebase project, or `firebase_*` codes | [firebase.md](firebase.md) |
| Scanning SAP S/4HANA through OData, or `s4hana_*` codes | [s4hana.md](s4hana.md) |
| Scanning SAP SuccessFactors, or `successfactors_*` codes | [successfactors.md](successfactors.md) |
| Scanning Google Drive, or `gdrive_*` codes | [google-drive.md](google-drive.md) |
| Scanning a user's OneDrive, or `onedrive_*` codes | [onedrive.md](onedrive.md) |
| Scanning Microsoft 365 mailboxes, or `m365mail_*` codes | [m365-mail.md](m365-mail.md) |
| Scanning SharePoint Server (on-premises), or `spserver_*` codes | [sharepoint-server.md](sharepoint-server.md) |
| Scanning MongoDB, or `mongodb_*` and `collection_*` codes | [mongodb.md](mongodb.md) |
| Scanning MySQL or MariaDB, or a transformed copy to one | [mysql.md](mysql.md) |
| Scanning Oracle | [oracle.md](oracle.md) |
| Scanning SQL Server | [sqlserver.md](sqlserver.md) |
| Scanning SAP HANA | [sap-hana.md](sap-hana.md) |

For a new SAP tenant, use the [SAP access and workload inventory](sap-access-inventory.md) to
record owner-approved scope, protocol/version details, least-privilege access, source budgets and
sandbox evidence before production enablement.

For staged production enablement, pause and rollback steps, see [SAP connector rollout and
rollback](sap-rollout-rollback.md). It documents existing run controls and calls out the remaining
deployment-specific rollback gates.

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
