# Redaction writers in transform/

- `transform/redact.py` `WRITERS` is the list `/v1/limits` serves: add a format there.
- Styles: four styles with per-scan `StyleOptions`; `web/src/styleSamples.ts` mirrors `mask()`
  exactly (change both together). Plus generalize, hash and pseudonymize (HMAC with
  `PII_PSEUDONYM_KEY_FILE`; pseudonymous, never called anonymous), and tokenize through the vault.
- Every output is re-scanned and verified (`redaction_service.py`); approval is refused if
  anything changed since the preview.
- Images (`redact_image.py`): boxes over OCR word boxes, checked on the saved pixels; the text
  read again must match the keyed hash the scan recorded or the file is refused. HEIC is written
  as JPEG.
- PDF (`redact_pdf.py`): boxes from PDFium character boxes that must match the scan's text; pages
  stay vector, a redacted line becomes an image patch, the kept words an invisible text layer;
  some layouts are refused (TODOS.md).
- A writer never leaves a value in metadata, an embedded picture or an older revision; when it
  cannot be sure, it refuses with a code.
- Folder copies (`transform/folder.py`) and SQL copies (`transform/sql_copy.py`) reuse the
  writers; never in place.
