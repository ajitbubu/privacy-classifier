# SAP S/4HANA sources

A scheduled job, or a source added in the web UI (Sources, SAP S/4HANA, Set up), scans an S/4HANA
system's business data through the configured released OData V2 or V4 APIs with `source: {kind: s4hana}` (gap
T102). The default service is the Business Partner API, `/sap/opu/odata/sap/API_BUSINESS_PARTNER`:
business partners, customers, suppliers, their addresses, email addresses, phone numbers and bank
details. `services` names others.

| Assets | Read as |
|---|---|
| one per entity set of each service, `<service path>/<entity set>` | a table: the records' properties are the columns |

**Not yet run against a real system.** V2 uses SAP Gateway's JSON format (service document,
`$format=json`, `$top`, `$skip`, `__next`, `$count`). V4 uses the OData JSON service document,
`value` record collections, `$top`, and opaque `@odata.nextLink` continuations. Both are tested
against synthetic responses. Before relying on either path, run it against a test system
([real-service-tests.md](real-service-tests.md), `PII_TEST_S4HANA_*`).

## What you need

- **The services**, reachable over https from the scanner. Set `odata_version` to the version
  published by the selected released API and provide that version's exact service root path. The
  default Business Partner path is a V2 example; SAP V4 API paths can differ. On premise, Basis activates them in
  `/IWFND/MAINT_SERVICE`. In S/4HANA Cloud, a communication arrangement exposes them
  (SAP_COM_0008 for Business Partner).
- **A user, in one of two ways** (the panel's sign-in methods):
  - **Basic**: a communication user (S/4HANA Cloud) or a technical user (on premise) and its
    password. On premise, give it display authorizations for the business data and `S_SERVICE` for
    the services, and nothing more.
  - **OAuth 2.0 client credentials**: a client ID and secret, and the system's token URL (on
    premise, configured in `SOAUTH2`; often `https://<host>/sap/bc/sec/oauth2/token?sap-client=<NNN>`).
- **The client** (`sap_client`), when the system has several: three digits, sent as `sap-client=`
  on every request to the system.

The scanner only sends GET requests. The password goes only to `base_url`; the client secret only
to `token_url`, and the token it gets only to `base_url`. Both must be https. Redirects are never
followed. A page link (`__next`) that leaves the service's host or path is refused
(`next_link_unexpected`), so nothing is sent anywhere else.

## The job file

```yaml
version: 1
name: s4-prod
source:
  kind: s4hana
  odata_version: v2                  # v2 | v4; select the exact API's published version
  base_url: https://my-s4.example.com
  sap_client: "100"                  # optional
  username: SCANNER_COMM             # Basic: the user and a file holding its password
  password_secret: /run/secrets/s4-password
  # or OAuth 2.0 client credentials (instead of username and password_secret):
  # token_url: https://my-s4.example.com/sap/bc/sec/oauth2/token?sap-client=100
  # client_id: SCANNER_CLIENT
  # client_secret_secret: /run/secrets/s4-client-secret
  services:
    - /sap/opu/odata/sap/API_BUSINESS_PARTNER
  include: ["*"]                     # entity set names
  exclude: ["A_BusinessPartnerTaxNumber"]
  mode: sampled                      # sampled | full | metadata_only
  sample_rows: 1000
```

## What is read, and how

- **Listing.** Each service's document names its entity sets. V2 requests `?$format=json`; V4 uses
  the standard JSON service document. A
  service the system does not have (404) is counted (`services_not_found`); one the user may not
  use (403) is counted too (`services_not_permitted`). If no service is there, the source fails.
- **Rows.** The connector reads the bounded OData EDMX metadata document for declared property
  types, nullability, primary keys and maximum lengths. The columns are the entity's declared
  properties; `__metadata` and navigation properties
  (links to other entity sets) are left out. A complex value (a structure) or a list is one cell
  of JSON text, so its parts are scanned too. Dates (`/Date(...)/`) become ISO 8601 text in UTC.
- `sampled` reads the first `sample_rows` records in the service's order (OData has no random
  order). The total comes from `<set>/$count`; without one, the total shows as an estimate.
- `full` reads every page: V2 `__next`, V4 opaque `@odata.nextLink`/`@nextLink`, or `$skip` when
  the service does not provide a continuation. V4 continuation URLs are never modified; they must
  remain under the configured service root. When the server pages inside the read's `$top` window
  and that full window ends without a link, the read goes on with `$skip` (sap R6, review B2),
  within that read only: a read resumed from a kept cursor that reaches such a window end reads
  the entity set again from page one (sap R9; shown as a cursor restart), never `$skip` from a
  count kept across runs. Large entity sets
  are processed as bounded page parts and committed incrementally; a single page that exceeds
  the configured extraction cell limit is refused (`sql_table_too_large`), never silently cut
  short. Set `PII_LEDGER_KEY_FILE` to a protected 32-byte key file to resume an interrupted read
  from its last committed provider cursor. Cursor values are encrypted in asset metadata and
  bound to the source, entity digest and scan configuration. Without that key, interrupted reads
  restart from the beginning. If the key changes or SAP rejects a saved cursor with 400, 404 or
  410, the connector safely replays the entity from page one. Resume does not provide a stable
  SAP snapshot. Multi-page reads are reported as `partial:odata_no_snapshot`; a single response
  can report full coverage.
- `metadata_only` reads EDMX properties and scans no record values. If EDMX is unavailable, it
  reports metadata unavailable instead of sampling entity values.
- Primary keys declared in EDMX become keyed, value-free record identities. Raw SAP key values are
  not stored or emitted in findings; keys that are missing from a record are counted.
- Configure the job's `requests_per_minute` to apply a shared SAP-system request budget. Jobs with
  the same S/4HANA base URL share rate-limit and `Retry-After` state. When several jobs share that budget, the strictest `requests_per_minute`
  any of them sets applies to all of them, jobs without one included (sap R8).
- Records change in place, so every run reads them again.
- Some entity sets cannot be read without a parent's key (a 400 from the service): they fail as
  that asset (`sql_read_failed`). Exclude them.

## Error codes

| Code | Meaning | Fix |
|---|---|---|
| `s4hana_secret_unreadable` | The password or client secret file cannot be read | Check the path and its permissions |
| `s4hana_auth_failed` | The system or the token URL refused the credentials | Check the user, password, client ID and secret |
| `s4hana_forbidden` | No service let the user in | Grant `S_SERVICE` (or the communication arrangement) |
| `s4hana_service_missing` | None of the services exists | Check the paths; activate them in `/IWFND/MAINT_SERVICE` |
| `s4hana_auth_method_invalid` | Not exactly one sign-in (Basic, or the three OAuth fields) | Give one |
| `s4hana_endpoint_not_https` | `base_url` or `token_url` is not https | Use https |
| `s4hana_endpoint_invalid` | `base_url` has a user, query or fragment | Give the system's address only |
| `s4hana_service_invalid` | A service is not a path such as `/sap/opu/odata/sap/API_X` | Fix the path |
| `s4hana_sap_client_invalid` | The client is not three digits | Fix it |
| `s4hana_unreachable` | No connection to the system | Check the network and the host |
| `s4hana_throttled` | The system kept answering 429 or 503 | Run later |
| `s4hana_list_failed` | An answer the scanner did not expect | Report it with the run's ID |

For a single asset: `permission_denied`, `asset_vanished`, `throttled`, `sql_read_failed`,
`next_link_unexpected`, `odata_page_repeated` (the server repeated a page while using `$skip`),
and `sql_table_too_large` (one response exceeds the extraction limit).
