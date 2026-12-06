# A file source

Copy the shape of `connectors/gdrive.py` (REST), `sharepoint.py` (Graph) or `s3.py` / `sftp.py`.

- `list_assets()` walks folders and yields `AssetRef(locator=relative path, filename, digest,
  metadata)`. The digest is the provider's change token (etag, md5 + size, version + modified
  time): an unchanged file is skipped next run.
- Paths are unique and stable: replace "/" in names, make a second file of one name unique
  (gdrive's `name~<id start>.ext`). Never follow shortcuts or symlinks.
- Include/exclude patterns through `Selection(include, exclude)`; counted, never silently
  dropped (`self.stats`).
- `metadata`: the provider's id (for reads and change feeds), `size_bytes`, `modified_ms`
  (retention clock; leave it out when unknown, never 1970).
- `read(ref)`: refuse `size_bytes > MAX_BYTES` with `file_size_limit` before downloading;
  `stream(ref)` a block at a time for large files (gap T116) so the job reads them in parts
  through the encrypted spool.
- Exports (Docs/Sheets) have no size until made: read whole, refuse past `MAX_BYTES`.
- Optional change feed later: `change_checkpoint()`, `checkpoint_state()`, `changes(state)` as in
  `sharepoint.py` / `gdrive.py` (gap T117 S9c), and the kind added to `jobs.DELTA_KINDS`.
