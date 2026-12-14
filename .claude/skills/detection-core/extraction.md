# Readers in extract/

- A reader turns bytes into canonical segments with stable ids (`pdf/page/N`, `doc/<story>/<n>`,
  `<kind>/media/<n>`); offsets are relative to the segment. Redaction depends on these ids.
- Untrusted parsing runs in an isolated child process (`extract/isolation.py`) with time and
  memory limits, given an `ObjectAccess` (one object's subkey), never the master key.
- A file's first bytes must match its extension (`extract/formats.py` `check_signature`).
- Limits are explicit and coded: `MAX_BYTES`, archive limits (5,000 members, 2 GiB, 250:1, 2
  levels), `file_size_limit`, `no_text_extracted`. Never cut text short.
- Large files: the streaming extractor reads TXT/MD/LOG/JSONL/CSV/XLSX/PDF and ZIP members in
  documents of at most 300,000 characters (gap T116); a remote file is spooled encrypted first.
- Pictures not read (OCR off, unsupported) are counted and reported, never silently skipped.
- XML-based formats go through defusedxml, no DTD.
- New formats need fixtures in `tests/fixtures/` (synthetic only) and a writer decision: scan
  only, or a redacted copy (see [writers.md](writers.md)).
- Optional dependencies are extras in `pyproject.toml` (heic, dicom, doc, ppt, msg, columnar);
  check the licence (extract-msg is GPL and not used).
