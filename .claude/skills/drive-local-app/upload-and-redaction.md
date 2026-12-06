# Upload, scan, review, redact

1. New scan (the 4-step wizard): upload a fixture from `tests/fixtures/` (TXT, CSV, DOCX, PDF,
   an image); a file over 8 MiB arrives in pieces.
2. Configure detection: data types, a saved policy; start.
3. Scan Progress: runs to the end; Pause and Resume work between files.
4. Results: detected = redacted + not redacted + awaiting; unsure findings start as Keep.
5. Detection Review and the detection viewer: shapes by default; Show Values only for a reviewer
   and it is recorded.
6. Redaction style: pick one (samples match `styleSamples.ts`), Preview, Approve; Approve is
   refused if anything changed since the preview.
7. Run redaction: the copy is re-scanned and verified; download it and the report CSV.

Check console errors at each step, and the page at 1440 px and 768 px.
