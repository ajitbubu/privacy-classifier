"""Data-subject lookup (gap E2): where was this value found?

The caller gives a data type and a value ("IN_AADHAAR", "1234 5678 9012").
The value is normalized and fingerprinted exactly as at detection time, under
the active key and every retired key, and matched against stored findings of
scheduled sources, and of upload scans still holding their files (TODOS.md, redesign R6:
answered apart, since uploads count places in a file and sources count values; web K15). Two spellings of one identifier therefore match the same
findings, and so does a finding still stored under a retired key.

The value is used in memory only: never stored, logged or returned. A match
says the value was detected there by a past scan; no match does not show the
value is absent (it may be in an asset that was not read, or not detected).

Fingerprints include the normalization version. After NORMALIZATION_VERSION
changes, each source's next run rescans its assets (the version is part of
scan_config_hash); until then, sources_awaiting_rescan names the sources whose
findings of this type cannot be compared, so "no match" is not read as "absent".
"""

from typing import Any

from ..jobs.diff import finding_status
from ..store.store import Store
from .keys import KeyRing


def lookup(store: Store, keyring: KeyRing, entity: str, value: str) -> list[dict[str, Any]]:
    fingerprint = keyring.fingerprint(entity, value)  # ScanError: no rule for the entity
    digests = {fingerprint.key_id: fingerprint.digest, **fingerprint.retired}
    rows = store.findings_by_digest(entity, fingerprint.normalization_version, digests)
    unlisted = {source_id: store.unlisted_asset_ids(source_id)
                for source_id in {row.source_id for row in rows}}
    return [
        {"source": row.source, "locator": row.locator, "coverage": row.coverage,
         "structural_path": row.structural_path, "finding_id": row.finding_id,
         "status": finding_status(row, row, unlisted[row.source_id]),
         "suppressed": row.suppressed_by is not None}
        for row in rows
    ]


def upload_matches(store: Store, keyring: KeyRing, entity: str, value: str) -> list[dict[str, Any]]:
    """Upload files whose current results hold the value: the scan, the file's masked name
    and how many places in it. Never the value, and never a deleted upload."""
    fingerprint = keyring.fingerprint(entity, value)
    digests = {fingerprint.key_id: fingerprint.digest, **fingerprint.retired}
    return [{"scan_id": row.scan_id, "scan": row.scan, "file_id": row.file_id,
             "file": row.file, "places": row.places}
            for row in store.upload_matches(entity, fingerprint.normalization_version, digests)]


def uploads_awaiting_rescan(store: Store, entity: str) -> list[dict[str, str]]:
    from .normalize import NORMALIZATION_VERSION

    return [{"scan_id": row.scan_id, "scan": row.scan}
            for row in store.uploads_awaiting_rescan(entity, NORMALIZATION_VERSION)]


def sources_awaiting_rescan(store: Store, entity: str) -> list[str]:
    from .normalize import NORMALIZATION_VERSION

    return store.sources_awaiting_rescan(entity, NORMALIZATION_VERSION)
