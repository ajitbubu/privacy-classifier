# HubSpot sources

A scheduled job, or a source added in the web UI (Sources, HubSpot, Set up), can scan the CRM
records of a HubSpot account with `source: {kind: hubspot}` (gap T97). Each object type
(contacts, companies, deals, tickets, notes, emails, calls, meetings, tasks, custom objects) is
read as a table: its properties are the columns, its records the rows. So it gets what a
`kind: sql` table gets: sampled, full or metadata_only reads, the column classifier, schema
drift alerts and retention rules by column.

Written from the code and its tests against a fake account: it has not yet been run against a
real account (set `PII_TEST_HUBSPOT_ACCESS_TOKEN`: [real-service-tests.md](real-service-tests.md)).

## What you need

- **Outbound https from the scanner to `api.hubapi.com`.** An air-gapped site cannot use this
  source.
- **A private app** in the HubSpot account (Settings, Integrations, Private Apps):
  1. Scopes: read only, for the objects to scan (contacts, companies, deals, tickets and the
     engagements), and `crm.schemas.custom.read` with `crm.objects.custom.read` for custom
     objects. No write scope.
  2. Copy its access token into a file only the scanner's user can read, mounted as a secret,
     or paste it in the web UI's panel (kept encrypted under `PII_SOURCE_KEY_FILE`).
  3. HubSpot advises rotating the token every six months: rotating ends the old one, so
     update the secret (or open the source and enter the new token) at the same time.

## The job file

```yaml
version: 1
name: crm
source:
  kind: hubspot
  access_token_secret: /run/secrets/hubspot.token
  include: [contacts, companies, deals, tickets, notes, emails, calls, meetings, tasks, "p[0-9]*_*"]   # the default
  exclude: []
  mode: sampled          # sampled | full | metadata_only
  sample_rows: 1000
  # api_url: https://api.hubapi.com
```

`include` and `exclude` match object names, ignoring case. Custom objects go by their fully
qualified name (`p<account id>_<name>`), which the default pattern matches. Then
`privacy-scan sources test --job crm.yaml`: it lists the objects and reads one record.

## How it reads

- **Listing** asks each selected standard object for one record. An object the token has no
  scope for is not listed; the run's stats count it (`objects_not_permitted`). Custom objects
  come from the schemas API; without its scope none are listed (`custom_objects_unavailable`).
  If the token can read none of the selected objects, the source fails (`hubspot_forbidden`):
  never an empty scan.
- **sampled**: the newest records by last modified date (half of `sample_rows`), then the
  oldest by created date, each record once, through the search API. The search API returns at
  most 10,000 records per query, so each half is capped there. The oldest records are the ones
  retention rules look for; the newest show what is being entered now.
- **full**: every record's id, a page of 100 at a time, then their properties in one batch
  read per page. A read that would hold more than the cell limit in memory is refused
  (`sql_table_too_large`): use `sampled` for that object. Objects with hundreds of
  properties (contacts usually) reach the limit at a few thousand records.
- **metadata_only**: property names only (candidates by name, never findings); no record is read.
- Every property that is not archived is read, including HubSpot's own (`hs_...`); engagement
  bodies (`hs_note_body`, email text) are scanned as cell text, never stored.
- Every run reads every selected object again: records change in place.
- API use per object and run: a properties call, a count and one or two searches (a call per
  100 records), or for `full` two calls per 100 records. HubSpot allows 190 requests per
  10 seconds per app on Professional and Enterprise; answers of 429 are waited out and retried.

## Errors

| Code | Cause | Fix |
|---|---|---|
| `hubspot_endpoint_not_https` | `api_url` is not https | Leave it unset, or use https |
| `hubspot_secret_unreadable` | The token file is missing or unreadable | Mount the secret; check its owner |
| `hubspot_auth_failed` | The token is wrong, rotated or revoked | Enter the app's current token |
| `hubspot_forbidden` | The token has no read scope for any selected object | Add the scopes in the private app, or change `include` |
| `hubspot_unreachable` | No route to `api.hubapi.com` (proxy, firewall, DNS) | Allow outbound https to it |
| `hubspot_list_failed` | The objects could not be listed | Run `sources test`; check HubSpot's status |
| `permission_denied` | One object could not be searched or read | Add its scope, or exclude it |
| `asset_vanished` | An object listed earlier no longer exists (a deleted custom object) | Nothing, if it was deleted on purpose |
| `sql_table_unreadable`, `sql_read_failed` | One object's properties or records could not be read | Run `sources test`; exclude the object if it cannot be read |
| `sql_table_too_large` | A full read would hold too many cells in memory | Use `mode: sampled` for that object |
| `throttled` | HubSpot stayed busy (429) after the retries | Run again later, or lower how often it runs |

Errors never carry the token, record ids or values.

## Limits

- HubSpot files (File Manager) and attachments are not scanned.
- No sign-in in the browser yet: the private app's token only.
- No change watch: `watch: true` does not apply.
