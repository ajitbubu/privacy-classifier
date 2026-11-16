# A run failed or was partial

## What you see
Exit code 5. `privacy-scan runs --job job.yaml` shows the latest run as `failed` (with an
`error_code`) or `partial` (with a `failures` count per code in its summary). If the job has
a webhook, a `run_failed` or `run_partial` alert was sent.

## `failed`: the source could not be listed
| Error code | Meaning | Fix |
|---|---|---|
| `source_root_missing` | The job's `root` does not exist or is not a directory | Check the mount (SMB/NFS shares unmount silently) and the path in the job file |

Nothing was read, so nothing changed: earlier findings stay as they were, and no asset is
marked as gone.

Check and confirm with `privacy-scan sources test --job job.yaml`, which lists the source
and reads its first file without scanning or storing anything.

## `partial`: some assets failed
The run finished; the listed assets failed and the rest were scanned. A failed asset keeps
its earlier findings, shown as `unverified` in the report, with coverage `failed:<code>`.

| Failure code | Meaning | Fix |
|---|---|---|
| `permission_denied` | The scanner's user cannot read the file | Grant read access |
| `asset_vanished` | The file was deleted between listing and reading | None; the next run no longer lists it |
| `file_size_limit` | The file is over the size limit for its type | None today; the file is not scanned |
| `document_parse_failed`, `no_text_extracted` | The file is damaged, encrypted or empty | Inspect the file |
| `symlink_not_followed`, `path_outside_root` | A link points outside the source | Expected: links are never followed |

A failed asset is read again on every run until it succeeds.

## Confirm
`privacy-scan report --job job.yaml` shows coverage `full` for the asset, and the next run
is `completed` with exit code 0.

## Never conclude
Zero findings on an asset with coverage `failed:...` says nothing about its content.
