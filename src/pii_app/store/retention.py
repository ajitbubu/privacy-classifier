"""Deleting upload-scan files: "Delete Scan Files Now" (ui eng D23) and the
retention sweep (ui eng D6, default 7 days). Logs carry scan ids and reasons only,
never names.

Order: take the scan's lease (Store.begin_delete) -> remove its encrypted
folder (originals and redacted outputs) -> drop occurrence positions and mark
the files deleted (Store.finish_delete). If removal fails, files stay
"deleting" and the next sweep finishes the job.
"""

import logging

from ..transform.results import summarize
from .storage import EncryptedStorage
from .store import IN_FLIGHT, Store, StoreError

log = logging.getLogger(__name__)

STALE_AFTER_MS = 120_000
SWEEP_SECONDS = 300


def delete_scan_files(store: Store, storage: EncryptedStorage, scan_id: str,
                      reason: str) -> None:
    lease = store.begin_delete(scan_id, STALE_AFTER_MS)
    # Counts survive deletion (ui design 2D): take them while the rows exist
    # (finish_delete is what removes them, so a retry still has them).
    snapshot = summarize(store, scan_id)
    try:
        storage.delete_scan(scan_id)
    except Exception:
        store.finish_run(lease, "failed", {}, error_code="delete_failed")
        raise
    store.finish_delete(lease, scan_id, snapshot)
    log.info("scan files deleted", extra={"scan_id": scan_id, "reason": reason})


# PRD U8: deleted after the retention period
def sweep(store: Store, storage: EncryptedStorage) -> dict[str, int]:
    """Delete expired scans' files. A scan still working is asked to stop and
    is deleted on a later sweep. Storage folders with no scan row are removed."""
    counts = {"deleted": 0, "stopping": 0, "busy": 0, "failed": 0, "orphans": 0}
    for scan in store.expired_scans():
        if scan["state"] in ("queued", *IN_FLIGHT):
            try:
                state = store.request_control(scan["id"], "stop")
            except StoreError:
                state = None  # finished meanwhile; next sweep deletes it
            if state != "stopped":  # a running scan stops at its next checkpoint
                counts["stopping"] += 1
                continue
        try:
            delete_scan_files(store, storage, scan["id"], "retention_expired")
            counts["deleted"] += 1
        except StoreError:
            counts["busy"] += 1  # e.g. a redaction run; retried next sweep
        except OSError:
            # The removal failed: the scan stays "deleting" and the next sweep
            # finishes it. One bad folder must not stop the others.
            counts["failed"] += 1  # not "busy": a disk problem
            log.warning("retention removal failed", extra={"scan_id": scan["id"]})
    for scan_id in storage.scan_ids():
        if store.get_scan(scan_id) is None:
            try:
                storage.delete_scan(scan_id)
            except OSError:  # left for the next sweep; the other orphans still go
                log.warning("orphan removal failed", extra={"scan_id": scan_id})
                continue
            counts["orphans"] += 1
    if any(counts.values()):
        log.info("retention sweep", extra=counts)
    return counts
