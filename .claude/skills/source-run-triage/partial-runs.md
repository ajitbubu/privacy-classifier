# The run is partial: some objects failed

The listing worked; some objects could not be read. Their earlier findings stay (unverified),
the next run reads them again.

1. Read `summary.failures` (code -> count) and `summary.assets` (scanned, skipped_unchanged,
   failed).
2. Look each code up in `docs/runbooks/source-failure.md` ("`partial`: some assets failed")
   and the connector's runbook.

| Code | Meaning | Action |
|---|---|---|
| `permission_denied` | the account cannot read that object | grant read, or exclude it |
| `asset_vanished` | deleted between listing and reading | none |
| `file_size_limit` | over the limit for its type (no streamed reader for it) | expected; exclude or split |
| `asset_size_changed`, `asset_changed` | changed while streamed in parts | none; read next run |
| `document_parse_failed`, `no_text_extracted` | damaged, encrypted, empty, or pictures only | inspect with the owner |
| `throttled` | the provider asked to wait past 60 s | see [throttling.md](throttling.md) |
| `sql_table_unreadable`, `sql_read_failed`, `sql_table_too_large` | no SELECT, broken view, timeout, keyless table over the cap | grant, fix, or add a key |

3. Which objects: `assets` rows of the source with `coverage` starting `failed:` (masked
   locators only).
4. Is it new? Compare with the previous runs' failures. A code that appears for every object
   at once usually means a source-wide change (permissions revoked, scope removed).
