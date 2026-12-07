# Records as tables over a REST API

Copy the shape of `connectors/hubspot.py`, `salesforce.py`, or `odata.py` + `s4hana.py`.

- One asset per object type (a table): locator `object/<name>`, listed from the API's schema or
  object list. Objects the credential cannot read are counted, not failed; none readable is
  `<kind>_forbidden`.
- Rows go through `sql.rows_result` so detection, column labels and coverage work as for SQL.
  Columns come from the schema, or from the first record when the API has none.
- Modes like SQL: `sampled` (newest by last modified + oldest by created when the API has no
  random order), `full` (every page), `metadata_only` (field names only, tier
  NAME_BASED_CANDIDATE, never findings).
- Pages: follow the provider's next link only when it stays under the configured API root;
  otherwise `<kind>_list_failed` (or `next_link_unexpected`).
- Complex values as JSON text, dates as ISO text; binary values left out and counted.
- Files attached to records (Salesforce Files) are a separate option, read as documents.
- OAuth sign-in in the browser: add the provider to `jobs/oauth.py`; a rotating refresh token
  is written back to the saved source, and ledger runs share it (`connectors/tokens.py`).
