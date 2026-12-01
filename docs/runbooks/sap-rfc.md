# SAP ECC / S/4 tables through RFC (SOAP)

A scheduled job, or a source added in the web UI (Sources, SAP ECC / S/4 tables (RFC), Set up),
scans ABAP tables of an SAP ECC or S/4HANA system with `source: {kind: sap_rfc}` (gap T105). Each
table is read with the function module RFC_READ_TABLE, called over https at SAP's SOAP-RFC
service (`/sap/bc/soap/rfc`). No SAP SDK, driver or extra is needed.

| Assets | Read as |
|---|---|
| one per table named in `tables`, by its name (`KNA1`) | a table, like a SQL table: its fields are the columns |

The default tables are KNA1 (customers), LFA1 (vendors), ADRC (addresses), ADR6 (e-mail
addresses), ADR2 (telephone numbers), BUT000 (business partners), PA0002 (HR personal data),
PA0006 (HR addresses), PA0009 (HR bank details) and PA0105 (HR communication). An HR table
holds sensitive data: name the tables you mean to scan.

**Not yet run against a real system.** The connector follows the SOAP shapes SAP documents for
the SOAP-RFC service and the two function modules. It is tested against a local fake built to
the same shapes. Before relying on it, run it against a test system
([real-service-tests.md](real-service-tests.md), `PII_TEST_SAP_RFC_*`).

## What you need

- **The SOAP-RFC service, active.** Basis activates the ICF service `/sap/bc/soap/rfc` in
  transaction SICF, on the client to scan, with https (the system's ICM https port).
- **An RFC user for the scanner**, a system user (type B) or communication user (type C), with
  only:
  - `S_RFC` for the function modules RFC_READ_TABLE (function group SDTX) and
    DDIF_FIELDINFO_GET (function group SDIFRUNTIME);
  - `S_TABU_DIS` (the tables' authorization groups) or `S_TABU_NAM` (the tables by name), with
    activity 03 (display) only;
  - for HR tables (PA*), whatever your HR authorization concept asks of a table display
    (RFC_READ_TABLE checks table authorizations, not `P_ORGIN`: decide who may see this).

  The scanner only reads, but give it nothing that writes.
- **Its password**: in a file only the scanner's user can read, or typed in the panel, where it
  is kept encrypted under `PII_SOURCE_KEY_FILE`. It is sent as HTTP Basic, to `base_url` only,
  over https; redirects are never followed.
- **https from the scanner to the system's ICM**, its host and https port. With
  `PII_SOURCE_HOSTS` set, the host must be in it.

## The job file

```yaml
version: 1
name: erp-prd
source:
  kind: sap_rfc
  base_url: https://sap-prd.example.internal:44300   # scheme, host and port only
  sap_client: "100"                                  # three digits, quoted
  user: PRIVACY_SCAN
  password_secret: /run/secrets/sap-rfc-password
  tables: [KNA1, ADRC, ADR6, ADR2, BUT000]          # default: the ten above
  mode: sampled                                      # sampled | full | metadata_only
  sample_rows: 1000
```

## What is read, and how

- **Field definitions** come from DDIF_FIELDINFO_GET: the key fields, lengths and types.
- **Raw fields** (RAW, RAWSTRING, LRAW: INTTYPE X or y) are never read. They are counted in
  `binary_columns_skipped`, as SQL tables count binary columns.
- **Strings** (STRING and SSTRING) cannot be read by RFC_READ_TABLE, and nor can a field wider
  than the row left beside the key. They are skipped, named in `fields_skipped`, and the table's
  coverage is `partial:fields_skipped`.
- **Chunks.** RFC_READ_TABLE returns rows of at most 512 characters. The fields are read in
  chunks that fit, and every chunk carries the key fields. No delimiter is used (a value may
  hold any character): each value is cut out of the row by the OFFSET and LENGTH the call
  returns, and trailing spaces are trimmed. A blank value is empty (ABAP has no NULL).
- **Joining.** Chunks are joined by the key's values, never by row position. RFC_READ_TABLE has
  no ORDER BY, and rows can change between calls: a row whose key is missing from a chunk, or
  appears twice in one, is dropped and counted (`rows_dropped`). Coverage is then
  `partial:rows_changed_during_read`.
- **Modes.**
  - `sampled` reads the first `sample_rows` rows the database returns (ROWCOUNT), not a random
    sample. There is no cheap row count, so one more row is asked for: when it exists, coverage
    is `sampled:1000/1000+` (more may exist).
  - `full` reads every row in pages of 2,000 (ROWSKIPS). A table past the extraction limit
    (1,000,000 cells) is refused with `sql_table_too_large`, never cut short. Each page is a new
    query that skips the rows before it, so a full read of a large table is slow and its load
    falls on the database: prefer `sampled`.
  - `metadata_only` reads the field definitions only, never a row. Candidates come from the
    field names and their dictionary short texts (`E-Mail Address` suggests EMAIL).
- Rows go through the same rows-to-documents step as SQL tables (column classifier, schema
  drift, retention by column). A finding's location is the field (`sql/SMTP_ADDR`), never a key.
- Tables change in place, so every run reads them again.
- Answers are parsed with defusedxml; an answer with a DTD is refused. An answer over the
  extraction limit (10 MB) is refused.

## Error codes

| Code | Meaning | Fix |
|---|---|---|
| `sap_rfc_auth_failed` | The system refused the user and password (or the client) | Check the password, the client, and that the user is not locked |
| `sap_rfc_function_not_authorized` | The user lacks `S_RFC` for RFC_READ_TABLE or DDIF_FIELDINFO_GET | Grant it (function groups SDTX and SDIFRUNTIME) |
| `sap_rfc_forbidden` | The ICM refused the call (403) | Activate `/sap/bc/soap/rfc` in SICF, or allow the user on it |
| `sap_rfc_service_not_found` | No SOAP-RFC service at that address (404) | Check `base_url` and the ICF service |
| `sap_rfc_unreachable` | No connection to the system | Allow https from the scanner to the ICM host and port |
| `sap_rfc_endpoint_not_https` | `base_url` is not https | Use the ICM's https port |
| `sap_rfc_endpoint_invalid` | `base_url` has a path, query or user | Give scheme, host and port only |
| `sap_rfc_client_invalid` | The client is not three digits | Use e.g. `"100"` |
| `sap_rfc_table_name_invalid` | A table name is not an ABAP table name | Upper case, `A-Z 0-9 _ /`, up to 30 characters |
| `sap_rfc_secret_unreadable` | The password file cannot be read | Check the path and its permissions |
| `sap_rfc_bad_response` | An answer that is not the SOAP the scanner expects, or one with a DTD | Check that `base_url` is the SAP system, not a proxy's page |
| `sap_rfc_call_failed` | Another HTTP status (a redirect, for one) | Point `base_url` at the system itself |

For a single table:

| Code | Meaning |
|---|---|
| `sap_rfc_table_not_found` | No such table (NOT_FOUND, TABLE_NOT_AVAILABLE) |
| `sap_rfc_table_not_authorized` | No display authorization for it (NOT_AUTHORIZED: `S_TABU_DIS`/`S_TABU_NAM`) |
| `sap_rfc_not_a_table` | A structure or view without data (TABLE_WITHOUT_DATA) |
| `sap_rfc_row_too_wide` | The system found a chunk wider than its row (DATA_BUFFER_EXCEEDED) |
| `sap_rfc_field_not_valid` | A field the definitions named was refused (FIELD_NOT_VALID) |
| `sap_rfc_key_too_wide` | The key fields alone are wider than 512 characters |
| `sap_rfc_no_key` | A table too wide for one chunk has no key to join chunks by |
| `sap_rfc_no_readable_field` | Every field is raw or a string |
| `sap_rfc_response_too_large` | One answer was over 10 MB |
| `sap_rfc_read_failed` | Another fault: the fault's own text is never kept or logged |
| `sql_table_too_large` | Full mode past the extraction limit |
| `throttled` | The system kept answering 429 or 503 |

## Limits

- SAP does not release RFC_READ_TABLE for customer use; it has no ORDER BY, and reads through
  the application server's memory. Where a released API holds the same data (S/4HANA's OData
  APIs, gap T102), prefer it.
- Not yet run against a real system: the SOAP shapes, the fault for a missing `S_RFC` (matched
  by its text, which is never kept) and the field widths of packed numbers are as documented,
  not as observed.
