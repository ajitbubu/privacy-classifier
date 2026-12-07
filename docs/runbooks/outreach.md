# Outreach sources

A source added in the web UI (Sources, Outreach, Set up) scans an Outreach org's records with
`source: {kind: outreach}` (gap T98), as the person who signed in. Each record type
(prospects, accounts, opportunities, mailings, calls, users) is read as a table: a record's
attributes are the columns, the records the rows. So it gets what a `kind: sql` table gets:
sampled, full or metadata_only reads, the column classifier, schema drift alerts and
retention rules by column. Mailings carry the email subject and body text: scanned as cell
text, never stored. Relationships (the ids of other records) are not read.

Written from the code and its tests against a fake org: it has not yet been run against a real
org ([real-service-tests.md](real-service-tests.md), `PII_TEST_OUTREACH_*`).

## What you need

- **Outbound https from the scanner to `api.outreach.io`.** An air-gapped site cannot use it.
- **An Outreach app** (Outreach's developer portal):
  1. Read scopes only: `prospects.read`, `accounts.read`, `opportunities.read`,
     `mailings.read`, `calls.read`, `users.read`.
  2. Its redirect URIs include the panel's **Registered callback URL** (this app's address
     followed by `/oauth/callback`).
  3. Copy the client ID and secret into the panel, then **Sign In with Outreach** as a user who
     can see the records to scan: scans read as that user. Test Connection, then Save.
- The panel keeps the callback URL with the source: Outreach asks for it again each time the
  session is renewed.

## Sessions

Outreach gives a new refresh token every time the session is renewed, and the old one stops
working. A saved source keeps the newest one, encrypted with its other credentials
(`PII_SOURCE_KEY_FILE`; web W43d), so every scan renews from the last.

A job file can name a refresh token in a mounted secret file, but the scanner never rewrites a
mounted secret: the token works for one run only, and the next run fails with
`outreach_auth_failed`. Add Outreach sources in the web UI.

In a ledger run (`privacy-scan run --ledger`, many workers) the workers share the run's token: one
worker at a time refreshes it and the others use the new one, kept in the store sealed under
`PII_LEDGER_KEY_FILE` until the run ends (gap T117 S9b). The one-run limit above still applies.

Outreach also ends sign-ins from time to time; then scans fail with `outreach_auth_failed`:
open the source and **Sign In to Outreach Again**.

## How it reads

- **Listing** asks each selected record type for one record. A type the user's token has no
  scope for is not listed, and counted (`objects_not_permitted`); if none can be read, the
  source fails (`outreach_forbidden`).
- **sampled**: the newest records by `updatedAt` (half of `sample_rows`), then the oldest by
  `createdAt`, each once. **full**: every record, following the API's next-page links, which
  must stay on `api.outreach.io/api/v2/`. A read that would hold more than the cell limit is
  refused (`sql_table_too_large`). **metadata_only**: the attribute names of one record (its
  values are not scanned): Outreach has no field list.
- When Outreach gives no record count, the records read are reported as the total, marked
  estimated.
- API use per record type and run: a count, then a call per 100 records. Outreach allows
  10,000 requests an hour per user; answers of 429 are waited out and retried.

## Errors

| Code | Cause | Fix |
|---|---|---|
| `outreach_auth_failed` | The sign-in ended (revoked, expired, or a job file's token already used) | Open the source and sign in again |
| `outreach_secret_unreadable` | The client secret or token could not be read | Check the source's credentials |
| `outreach_forbidden` | The user can read none of the selected record types | Add the scopes to the app; sign in again |
| `outreach_unreachable` | No route to `api.outreach.io` | Allow outbound https to it |
| `outreach_endpoint_not_https` | `api_url` or the callback URL is not https | Use https (plain http only on this machine) |
| `outreach_list_failed` | Listing failed for another reason | Run Test Connection; check Outreach's status |
| `permission_denied` | One record type could not be read | Add its scope, or exclude it |
| `sql_read_failed` | A page could not be read, or a next-page link left the API | Run again; report it if it repeats |
| `sql_table_too_large` | A full read would hold too many cells | Use `sampled` for that record type |
| `throttled` | Outreach stayed busy after the retries | Run again later |

Errors never carry tokens, the secret, record ids or values.

## Limits

- Not read: tasks, sequences, templates, Kaia recordings and transcripts.
- No change watch: `watch: true` does not apply.
