# SAP S/4HANA sources

A scheduled job, or a source added in the web UI (Sources, SAP S/4HANA, Set up), scans an S/4HANA
system's business data through SAP's released OData v2 APIs with `source: {kind: s4hana}` (gap
T102). The default service is the Business Partner API, `/sap/opu/odata/sap/API_BUSINESS_PARTNER`:
business partners, customers, suppliers, their addresses, email addresses, phone numbers and bank
details. `services` names others.

| Assets | Read as |
|---|---|
| one per entity set of each service, `<service path>/<entity set>` | a table: the records' properties are the columns |

**Not yet run against a real system.** The connector follows SAP Gateway's OData v2 JSON format
(service document, `$format=json`, `$top`, `$skip`, `__next`, `$count`). It is tested against a
local fake built to the same shapes. Before relying on it, run it against a test system
([real-service-tests.md](real-service-tests.md), `PII_TEST_S4HANA_*`).

## What you need

- **The services**, reachable over https from the scanner. On premise, Basis activates them in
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

- **Listing.** Each service's document (`GET <service>/?$format=json`) names its entity sets. A
  service the system does not have (404) is counted (`services_not_found`); one the user may not
  use (403) is counted too (`services_not_permitted`). If no service is there, the source fails.
- **Rows.** The columns are the first record's properties. `__metadata` and navigation properties
  (links to other entity sets) are left out. A complex value (a structure) or a list is one cell
  of JSON text, so its parts are scanned too. Dates (`/Date(...)/`) become ISO 8601 text in UTC. No
  `$metadata` document is read.
- `sampled` reads the first `sample_rows` records in the service's order (OData v2 has no random
  order). The total comes from `<set>/$count`; without one, the total shows as an estimate.
- `full` reads every page: `__next` when the service gives one, else `$skip`. A set over the
  extraction limit is refused (`sql_table_too_large`), before reading when `$count` gives the
  total; it is never cut short.
- `metadata_only` reads one record's property names, and scans no value.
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
`next_link_unexpected` and `sql_table_too_large` (past the extraction limit).
