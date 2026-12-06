# Rules every connector keeps

- **HTTPS** through `connectors/http.py` `Http`: https only (`check_endpoint(url,
  "<kind>_endpoint_not_https")`), redirects never followed with credentials, 429/503 through
  the shared provider budget (gap T117), a body short of its Content-Length refused.
- **Tokens** go only to their own host. A 401 gets one new token, then fails.
- **Secrets** from files: `read_secret(path, "<kind>_secret_unreadable")`; rotated refresh tokens
  written back with `replace_secret`. Never in a log, an error, a locator or a test snapshot.
- **Codes**: `SourceError("<kind>_...")` for the source as a whole (the run fails),
  `AssetReadError("...")` for one object (the run is partial). Fixed strings only: never names,
  ids, paths or response text.
- **Ids** from the API enter a URL or query only after a pattern check (gdrive `FILE_ID`).
- **Locators** are masked before storage; still never build them from names that identify
  people (channel ids, not names; mailbox placeholders in checkpoints).
- **Stats**: anything skipped (unsupported type, shortcut, not selected, unreadable) is counted
  in `self.stats` and reported.
- **No network in tests**: everything against local fakes.
