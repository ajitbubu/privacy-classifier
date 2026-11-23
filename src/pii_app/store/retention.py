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
                      reason: str, actor: str | None = None) -> None:
    lease = store.begin_delete(scan_id, STALE_AFTER_MS)
    # Counts survive deletion (ui design 2D): take them while the rows exist
    # (finish_delete is what removes them, so a retry still has them).
    snapshot = summarize(store, scan_id)
    try:
        storage.delete_scan(scan_id)
    except Exception:
        store.finish_run(lease, "failed", {}, error_code="delete_failed")
        raise
    store.finish_delete(lease, scan_id, snapshot, actor)  # PRD S7: who deleted
    log.info("scan files deleted", extra={"scan_id": scan_id, "reason": reason})


# Who the scan's timeline names for a stop by the retention sweep (PRD S7).
RETENTION_ACTOR = "retention sweep"
# web W17 (PRD S6): and for a stop after the pause limit
PAUSE_LIMIT_ACTOR = "pause limit"


def stop_long_paused(store: Store, limit_days: int) -> int:
    """web W17 (PRD S6): stop every scan paused for longer than limit_days. A paused scan stops
    at once (nothing is in hand); its files keep their results, the rest stay unscanned and can
    be scanned later. Each gets an auto_stopped event, which is its notice. Returns how many."""
    stopped = 0
    for scan_id in store.long_paused_scans(store.clock() - limit_days * 86_400_000):
        try:
            state = store.request_control(scan_id, "stop", PAUSE_LIMIT_ACTOR)
        except StoreError:
            continue  # resumed or stopped meanwhile
        if state == "stopped":
            store.record_event(scan_id, "auto_stopped", None)
            stopped += 1
    if stopped:
        log.info("paused scans stopped", extra={"count": stopped})
    return stopped


# PRD U8: deleted after the retention period
def sweep(store: Store, storage: EncryptedStorage) -> dict[str, int]:
    """Delete expired scans' files. A scan still working is asked to stop and
    is deleted on a later sweep. Storage folders with no scan row are removed."""
    counts = {"deleted": 0, "stopping": 0, "busy": 0, "failed": 0, "orphans": 0}
    for scan in store.expired_scans():
        if scan["state"] in ("queued", *IN_FLIGHT):
            try:
                # A system stop: the file in hand is ended at once (review of PR #9), so
                # originals never outlive their retention while a large file finishes.
                state = store.request_control(scan["id"], "stop", RETENTION_ACTOR, now=True)
            except StoreError:
                state = None  # finished meanwhile; next sweep deletes it
            if state != "stopped":  # a running scan stops at its next checkpoint
                counts["stopping"] += 1
                continue
        try:
            delete_scan_files(store, storage, scan["id"], "retention_expired", RETENTION_ACTOR)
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
