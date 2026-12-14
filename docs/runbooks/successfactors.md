# SAP SuccessFactors sources

A scheduled job, or a source added in the web UI (Sources, SAP SuccessFactors, Set up), scans a
SuccessFactors instance's employee data through its OData v2 API with
`source: {kind: successfactors}` (gap T103).

| Assets | Read as |
|---|---|
| one per entity (`User`, `PerEmail`...) | a table: the records' properties are the columns |

The default entities are User, PerPerson, PerPersonal, PerEmail, PerPhone, PerAddressDEFLT,
PerNationalId, PerEmergencyContacts, EmpEmployment and EmpJob. `entities` names others (custom
MDF objects too, such as `cust_Badge`).

**Not yet run against a real instance.** The connector follows SAP's documented OData v2 API and
OAuth 2.0 SAML bearer flow. It is tested against a local fake built to the same shapes, whose token
endpoint checks the assertion's signature. Before relying on it, run it against a test instance
([real-service-tests.md](real-service-tests.md), `PII_TEST_SUCCESSFACTORS_*`). In particular, the
first run checks the assertion's issuer, audience and recipient, which follow SAP's example.

## What you need

- **The API host** of your data centre (`api_url`), such as `https://api4.successfactors.com`. It
  must be on `*.successfactors.com`, `*.successfactors.eu`, `*.sapsf.com`, `*.sapsf.eu` or
  `*.sapsf.cn`, over https. The OData root is `<api_url>/odata/v2`.
- **The company ID.**
- **An API user** that reads, and only reads: a permission role (role-based permissions) with
  read access to the employee data to scan, and API login permission.
- **A sign-in, one of two** (the panel's sign-in methods):
  - **OAuth 2.0 SAML bearer** (recommended). In Admin Center, Manage OAuth2 Client Applications,
    register an application for the scanner and generate an X.509 certificate. Download it and
    keep the private key; copy the API key (the client ID). The scanner builds a SAML 2.0
    assertion for the API user, signs it with the private key (RSA-SHA256, exclusive XML
    canonicalization, enveloped signature), and exchanges it at `<api_url>/oauth/token`. **The
    private key is never sent.** SAP's `/oauth/idp` endpoint, which builds the assertion if you
    send it the key, is never used.
    The key may be PEM (a file holding the certificate too is fine) or the bare base64 text
    SuccessFactors shows. It must be RSA and not protected by a passphrase.
  - **Basic**: the API user's name and password; the scanner sends `username@company_id`. **SAP is
    retiring Basic authentication for the SuccessFactors API**: use it only until the SAML bearer
    method is set up.

The token or the password goes only to `<api_url>/odata/v2`. Redirects are never followed. A page
link (`__next`) that leaves the API host or the OData root is refused (`next_link_unexpected`).

## The job file

```yaml
version: 1
name: sf-prod
source:
  kind: successfactors
  api_url: https://api4.successfactors.com
  company_id: ACMECORP
  client_id: <api key>               # SAML bearer
  user_id: sfapi_scanner
  private_key_secret: /run/secrets/sf-private-key.pem
  # or Basic (instead of client_id, user_id and private_key_secret):
  # username: sfapi_scanner
  # password_secret: /run/secrets/sf-password
  entities: [User, PerPerson, PerEmail, PerPhone, PerNationalId]
  mode: sampled                      # sampled | full | metadata_only
  sample_rows: 1000
  # Optional temporal scope for effective-dated entities. Choose as_of_date OR a bounded range.
  # as_of_date: "2025-01-01"
  # from_date: "2024-01-01"
  # to_date: "2024-12-31"
  # filter_parent_date: true          # composite effective-dated child entities only
```

## What is read, and how

- **Listing.** Each entity is asked for one record. An entity the API user may not read (403), or
  that the instance does not have (400 or 404), is counted (`entities_not_permitted`), not listed.
  If none can be read, the source fails with `successfactors_forbidden`.
- **Rows.** The connector reads bounded OData EDMX metadata for declared property types,
  nullability, primary keys and maximum lengths. `__metadata` and navigation properties are left
  out. A complex value or a list is one cell of JSON text. Dates (`/Date(...)/`) become ISO 8601
  text in UTC.
- **Effective-dated entities.** SAP returns the record effective on its current date when no
  effective-date parameter is sent. Set `as_of_date` for a fixed effective date, or set both
  `from_date` and `to_date` for a bounded historical/future range; they cannot be combined.
  `filter_parent_date: true` applies the parent's effective-date filter when querying a composite
  effective-dated child. The selected date scope is included in asset metadata and asset identity,
  so changing it triggers a new read. For a reproducible current-date scan, pin `as_of_date`; the
  default follows SuccessFactors' date at request time. See SAP's [effective-dated OData query
  guide](https://help.sap.com/docs/successfactors-platform/sap-successfactors-api-reference-guide-odata-v2/effective-dated-query-in-odata?locale=en-US).
- `sampled` reads the first `sample_rows` records in the API's order. The total comes from
  `<entity>/$count`.
- `full` reads every page (`__next`, else `$skip`; a full `$top` window the server paged and
  ended without a link goes on with `$skip`, sap R6, within that read only; a resumed read
  that reaches such a window end reads the entity again from page one, sap R9). Large entities are processed as bounded page
  parts and committed incrementally; a single page over the configured extraction cell limit is
  refused with `sql_table_too_large`, never silently cut short. Set `PII_LEDGER_KEY_FILE` to a
  protected 32-byte key file to resume an interrupted entity at its last committed provider
  cursor. Cursor values are encrypted in asset metadata and bound to the source, entity digest
  and scan configuration. Without that key, reads restart from the beginning. Resume does not
  provide a stable SAP snapshot. If the key changes or the API rejects a saved cursor with 400,
  404 or 410, the connector safely replays the entity from page one. Multi-page reads are reported
  as `partial:odata_no_snapshot`; a single response can report full coverage.
- `metadata_only` reads EDMX properties and scans no record values. If EDMX is unavailable, it
  reports metadata unavailable instead of sampling entity values.
- Declared primary keys become keyed, value-free record identities. Raw SAP key values are not
  stored or emitted in findings; missing keys are counted.
- Configure the job's `requests_per_minute` to apply a shared request budget. Jobs share their
  rate-limit and `Retry-After` state by API host, company ID and client ID. When several jobs share that budget, the strictest `requests_per_minute`
  any of them sets applies to all of them, jobs without one included (sap R8).
- Records change in place, so every run reads them again.

## Error codes

| Code | Meaning | Fix |
|---|---|---|
| `successfactors_secret_unreadable` | The key or password file cannot be read | Check the path and its permissions |
| `successfactors_key_invalid` | Not an RSA private key without a passphrase | Use the key generated with the OAuth client's certificate |
| `successfactors_auth_failed` | The token endpoint or the API refused the sign-in | Check the API key, user ID, company ID and the key, or the password |
| `successfactors_forbidden` | None of the entities can be read | Give the API user's role read access |
| `successfactors_auth_method_invalid` | Not exactly one sign-in | Give the three SAML fields, or user name and password |
| `successfactors_host_unexpected` | `api_url` is not a SuccessFactors API host | Use your data centre's API host, with no path |
| `successfactors_endpoint_not_https` | `api_url` is not https | Use https |
| `successfactors_company_invalid` / `successfactors_entity_invalid` | A malformed company ID or entity name | Fix it |
| `successfactors_unreachable` | No connection to the API host | Allow outbound https to it |
| `successfactors_throttled` | The API kept answering 429 or 503 | Run later |
| `successfactors_list_failed` | An answer the scanner did not expect | Report it with the run's ID |

For a single asset: `permission_denied`, `asset_vanished`, `throttled`, `sql_read_failed`,
`next_link_unexpected`, `odata_page_repeated` (the server repeated a page while using `$skip`),
and `sql_table_too_large` (one response exceeds the extraction limit).
