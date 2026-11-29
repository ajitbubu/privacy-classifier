# Salesforce sources

A scheduled job can scan the records of a Salesforce org with `source: {kind: salesforce}`
(gap T54). Each object (Contact, Lead, a custom object...) is read as a table: its fields
are the columns, its records the rows. So it gets what a `kind: sql` table gets: sampled,
full or metadata_only reads, the column classifier, schema drift alerts and retention rules
by column. With `files: true` it also scans Salesforce Files (gap T54b): the latest version of
each file the integration user can read, as documents.

Written from the code and its tests against a fake org: it has not yet been run against a
real org (that test is T58).

## What you need

- **Outbound https from the scanner to the org's My Domain** (`https://<domain>.my.salesforce.com`).
  An air-gapped site cannot use this source.
- **An integration user** for the scanner to run as: for example the "Minimum Access - API
  Only Integrations" profile, plus a permission set with Read on the objects to scan (and
  View All Records if sharing rules would hide some). Fields the user cannot see are not
  described, so they are not scanned: check field-level security. Give it no edit rights.
- **A Connected App** (Setup, App Manager, New Connected App):
  1. Enable OAuth Settings; any callback URL (it is not used); scope "Manage user data via
     APIs (api)".
  2. Tick "Enable Client Credentials Flow" and save.
  3. Manage, Edit Policies: set "Run As" to the integration user.
  4. Manage Consumer Details: the consumer key is the job's `client_id`; put the consumer
     secret in a file only the scanner's user can read, mounted as a secret.

## Signing in as a person instead (web W43c)

In the web UI, Sources, Salesforce, Set up offers a second way in: **OAuth 2.0 · sign in (web
server flow)**. Scans then read as the person who signed in, with their access, instead of the
Connected App's Run As user.

- In the Connected App: OAuth settings on, the scopes `api` and `refresh_token`, "Require Proof
  Key for Code Exchange (PKCE)" ticked, and the panel's **Registered callback URL** (this app's
  address followed by `/oauth/callback`) added to its Callback URLs. Keep refresh tokens valid
  until revoked, or scans stop when the token expires.
- Give the login URL, consumer key and consumer secret (typed, or a secret on the server), then
  **Sign In with Salesforce**: Salesforce's page opens in a window of its own. When it is done,
  the panel shows who signed in; Test Connection, then Save.
- With refresh token rotation on in the app, each scan's new refresh token is kept with the
  source (web W43d): Salesforce revokes the old one, so it is never lost.
- The refresh token is exchanged and kept on the server, encrypted with the source's other
  credentials (`PII_SOURCE_KEY_FILE`); it never reaches the browser.
- If the user leaves, loses access or the token is revoked, scans fail with
  `salesforce_auth_failed`: open the source and **Sign In to Salesforce Again**.
- A sign-in waits ten minutes for Salesforce's answer and is usable for thirty after it, held
  in the API process's memory: with more than one API process behind a load balancer, keep a
  sign-in on one (sticky sessions), or sign in again.

A job file cannot sign in: it uses the client credentials flow below.

## The job file

```yaml
version: 1
name: crm
source:
  kind: salesforce
  login_url: https://example.my.salesforce.com     # the org's My Domain, https
  client_id: 3MVG9...                              # the consumer key
  client_secret_secret: /run/secrets/salesforce.secret
  include: [Account, Contact, Lead, Case, Opportunity, User, "*__c"]   # the default
  exclude: ["*__History"]
  mode: sampled          # sampled | full | metadata_only
  sample_rows: 1000
  files: false           # true: Salesforce Files too (gap T54b)
  file_include: ["**"]   # file names; with files: true
  file_exclude: []
  # api_version: "64.0"
```

`include` and `exclude` match object API names, ignoring case. Objects the integration user
cannot query are not listed. Then `privacy-scan sources test --job crm.yaml`: it lists the
objects and reads one record.

## How it reads

- **sampled**: the newest records by LastModifiedDate (half of `sample_rows`), then the
  oldest by CreatedDate, each record once. SOQL has no random order. The oldest records are
  the ones retention rules look for; the newest show what is being entered now.
- **full**: every record, a page of up to 2,000 at a time. A read that would hold more than
  the cell limit in memory is refused (`sql_table_too_large`): use `sampled` for that object.
- **metadata_only**: field names only (candidates by name, never findings); no record is read.
- Binary fields (base64, such as attachments' bodies) are skipped and listed, and the object
  is `partial:binary_columns_skipped`. Compound fields (address, location) are skipped too,
  without making it partial: each of their parts (MailingCity...) is a field of its own.
- Every run reads every selected object again: records change in place.
- API use per object and run: a describe, a count and one or two queries, plus one call per
  2,000 records. These count against the org's daily API request limit.

## Files (gap T54b)

With `files: true` (in the web UI: **Files too**), each run also lists the latest version of
every Salesforce File (ContentVersion) the integration user can read: one asset per file, at
`Files/<document id>/<file name>` (names masked as any locator is).

- A file is read as a document, as a file share's file is: its bytes go through extraction
  (PDF, DOCX, XLSX, text, images with OCR...). Types the scanner cannot read are skipped and
  counted (`skipped_unsupported`); `file_include` and `file_exclude` match the file name.
- Unlike records, a file is **skipped when unchanged**: the change token is the version's id and
  checksum, so only new or changed files are downloaded. A new version is read again.
- A file larger than the extraction limit is not downloaded (`file_size_limit`).
- The file's ContentModifiedDate is its retention clock (`clock: mtime`).
- Not in `metadata_only` mode. Only the files shared with the integration user are listed (Files
  are shared per record and library); to scan every file, give it "View All Data" together with
  "Query All Files".
- A renamed file is a new asset; the old name is reported as no longer listed.
- API use: one query for the list (a page per 2,000 files), plus one download per new or
  changed file.

## Errors

| Code | Cause | Fix |
|---|---|---|
| `salesforce_endpoint_not_https` | `login_url` is not https | Use the My Domain URL with https |
| `salesforce_secret_unreadable` | The secret file is missing or unreadable | Mount the secret; check its owner |
| `salesforce_auth_failed` | Wrong consumer key or secret, the client credentials flow not enabled, no Run As user, or the session refused twice | Check the Connected App's settings and policies |
| `salesforce_unreachable` | No route to the org (proxy, firewall, DNS) | Allow outbound https to the My Domain |
| `salesforce_instance_unexpected` | The token endpoint named an instance on another host than `login_url` | Use the org's My Domain as `login_url`; the token is never sent to another host |
| `salesforce_forbidden` | The user may not use the API, or the org's daily API limit is reached | Check the profile's "API Enabled"; wait for the limit to reset |
| `salesforce_list_failed` | The object list could not be read | Run `sources test`; check the org's status |
| `permission_denied` | One object could not be queried | Grant Read on it, or exclude it |
| `asset_vanished` | An object listed earlier no longer exists | Nothing, if it was deleted on purpose |
| `sql_table_unreadable`, `sql_read_failed` | One object could not be described or read | Run `sources test`; exclude the object if it cannot be read |
| `sql_table_too_large` | A full read would hold too many cells in memory | Use `mode: sampled` for that object |
| `throttled` | Salesforce stayed busy (503) after the retries | Run again later |
| `file_size_limit` | A File is larger than the extraction limit | Nothing; it is not downloaded |
| `read_failed` | One File could not be downloaded | Run again; check the user's access to it |

Errors never carry the token, the secret, record ids or values.

## Limits

- Files are listed in one query: the whole list is read before the first file.
- Older versions of a File are not scanned, only the latest.
- No change watch: `watch: true` does not apply.
- A count on a very large object can be slow; the read is still bounded by `sample_rows`.
