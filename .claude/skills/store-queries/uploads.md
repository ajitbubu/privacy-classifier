# Upload scans and redactions

Tables: `scans` (state: queued, running, paused, completed, failed...), `scan_events`,
`scan_files` (per file: format, counts, members of archives by name only, segment digests),
`occurrences` (per detection: entity, offsets, decision), `type_decisions`, `approvals`,
`approval_items`, `redaction_runs`, `redaction_files`, `reports`.

- Results totals: detected = redacted + not redacted + awaiting (`transform/results.py`).
- A finding needing review starts as Keep (`default:needs_review`).
- Never read file contents: they are encrypted at rest and decrypting them is not a query.
- Upload items are never added into source figures (web K15); answer them apart.
