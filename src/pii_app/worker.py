"""Upload-scan worker (eng D7): `python -m pii_app.worker`.

One process, one scan at a time:

  heartbeat (workers row) -> claim oldest queued scan (takes its source lease)
    -> for each queued file, in upload order:
         checkpoint: pause -> release(paused); stop -> release(stopped)
         decrypt original (in this process, memory only)
         extract in a CHILD process with a time and memory limit
           - while it runs: keep the lease fresh and watch the control flag;
             pause/stop terminate the child at once (the file is restarted on
             resume, or marked not scanned on stop: eng D16)
           - over time/memory, crash, or parser error -> file failed, scan goes on
         detect here (the model loads once per worker, not per file)
         record findings + occurrences in one fenced transaction
    -> release(completed)
  then any queued redaction run (redaction_service.RedactionService)
  every few minutes: the retention sweep (retention.sweep)

Lost lease: the run is marked superseded and the worker stops touching the scan.
Logs carry ids and fixed codes only, never names, paths or values.
"""

import logging
import multiprocessing
import os
import re
import sys
import threading
import time
import uuid
from dataclasses import dataclass

from . import retention
from .catalog import selected_entities
from .extract import extract_documents
from .jobs import _code, _tier, scan_config_hash
from .keys import KeyRing, load_keyring
from .normalize import NORMALIZATION_VERSION
from .pipeline import Pipeline
from .policy import POLICY_VERSION
from .providers import build_extra_detectors, build_model_detector, build_ocr_engine
from .redaction_service import RedactionService
from .schema import Document, ScanError
from .settings import Settings, load_settings
from .storage import EncryptedStorage, StorageError, load_key
from .store import AssetRecord, LeaseLost, Store

log = logging.getLogger(__name__)

POLL_SECONDS = 0.5
STALE_AFTER_MS = 120_000


@dataclass(frozen=True)
class ChildResult:
    status: str  # ok | failed | interrupted
    documents: list | None = None
    code: str | None = None  # failure code, or the control action that interrupted


def _extract_child(conn, data: bytes, extension: str, settings: Settings, memory_mb: int):
    """Runs in a fresh process. Applies the memory limit, extracts, and sends
    plain dicts back. Never prints or logs content."""
    try:
        import resource

        limit = memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    except (ImportError, ValueError, OSError):
        pass  # not enforceable on this platform; the time limit still applies
    try:
        ocr_engine = build_ocr_engine(settings) if settings.ocr else None
        documents = [
            document.model_dump()
            for document in extract_documents(
                data, f"upload{extension}", ocr=settings.ocr,
                force_pdf_ocr=settings.force_pdf_ocr, ocr_lang=settings.ocr_lang,
                ocr_engine=ocr_engine,
            )
        ]
        conn.send(("ok", documents))
    except ScanError as exc:
        conn.send(("failed", _code(exc.code)))
    except MemoryError:
        conn.send(("failed", "file_memory_limit"))
    except Exception:
        conn.send(("failed", "extraction_failed"))
    finally:
        conn.close()


class ScanWorker:
    def __init__(self, store: Store, storage: EncryptedStorage, pipeline: Pipeline,
                 keyring: KeyRing, settings: Settings, worker_id: str | None = None,
                 child_target=_extract_child, poll_seconds: float = POLL_SECONDS,
                 redactions: RedactionService | None = None):
        self.store, self.storage, self.pipeline = store, storage, pipeline
        self.redactions = redactions
        self.keyring, self.settings = keyring, settings
        self.worker_id = worker_id or str(uuid.uuid4())
        self.started_ms = int(time.time() * 1000)
        self.child_target = child_target
        self.poll_seconds = poll_seconds
        self._context = multiprocessing.get_context("spawn")
        self.config_hash = scan_config_hash(pipeline, settings)

    # --- loop --------------------------------------------------------------------

    def heartbeat(self) -> None:
        self.store.worker_heartbeat(self.worker_id, self.started_ms)

    def serve(self, stop: threading.Event, idle_seconds: float = 2.0) -> None:
        last_sweep = 0.0
        while not stop.is_set():
            self.heartbeat()
            if time.monotonic() - last_sweep > retention.SWEEP_SECONDS:
                retention.sweep(self.store, self.storage)
                last_sweep = time.monotonic()
            busy = self.run_once()
            if self.redactions is not None:
                busy = self.redactions.run_once() or busy
            if not busy:
                stop.wait(idle_seconds)

    def run_once(self) -> bool:
        """Claim and process one queued scan. Returns False when none was queued."""
        versions = {
            "policy_version": POLICY_VERSION,
            "model_reference": self.pipeline.model_reference,
            "normalization_version": NORMALIZATION_VERSION,
            "key_id": self.keyring.active,
            "scan_config_hash": self.config_hash,
        }
        claimed = self.store.claim_next_scan(versions, STALE_AFTER_MS)
        if claimed is None:
            return False
        scan, lease = claimed
        try:
            self._process(scan, lease)
        except LeaseLost:
            self.store.mark_superseded(lease.run_id)
            log.warning("scan superseded: lease lost", extra={"scan_id": scan["id"]})
        return True

    def _process(self, scan: dict, lease) -> None:
        scan_id = scan["id"]
        for file in self.store.list_scan_files(scan_id):
            if file["stage"] != "queued":
                continue
            action = self.store.scan_control(scan_id)
            if action:
                self._release_for(lease, scan_id, action)
                return
            self.store.set_file_stage(lease, file["id"], "extracting")
            result = self._extract(lease, scan_id, file)
            if result.status == "interrupted":
                self._release_for(lease, scan_id, result.code)
                return
            self._record(lease, file, result, scan.get("config") or {})
            self.heartbeat()
        # Every file is finished; a pause or stop that arrived after the last
        # checkpoint has nothing left to act on.
        self.store.release_scan(lease, scan_id, "completed")

    def _release_for(self, lease, scan_id: str, action: str) -> None:
        self.store.release_scan(lease, scan_id, "paused" if action == "pause" else "stopped")

    # --- one file -----------------------------------------------------------------

    def _extract(self, lease, scan_id: str, file: dict) -> ChildResult:
        try:
            data = self.storage.read_all(file["storage_key"])
        except StorageError as exc:
            return ChildResult("failed", code=exc.code)
        parent, child = self._context.Pipe(duplex=False)
        process = self._context.Process(
            target=self.child_target,
            args=(child, data, file["extension"], self.settings, self.settings.file_memory_mb),
            daemon=True,
        )
        process.start()
        child.close()
        del data
        deadline = time.monotonic() + self.settings.file_timeout_seconds
        try:
            while True:
                if parent.poll(self.poll_seconds):
                    try:
                        status, payload = parent.recv()
                    except EOFError:
                        return ChildResult("failed", code="extraction_crashed")
                    if status == "ok":
                        return ChildResult("ok", documents=payload)
                    return ChildResult("failed", code=payload)
                if not process.is_alive():
                    # Killed by the memory limit or the OS before it could report.
                    return ChildResult("failed", code="extraction_crashed")
                if time.monotonic() > deadline:
                    return ChildResult("failed", code="file_time_limit")
                action = self.store.scan_control(scan_id)
                if action:
                    return ChildResult("interrupted", code=action)
                self.store.heartbeat(lease)
        finally:
            if process.is_alive():
                process.terminate()
            process.join(timeout=5)
            if process.is_alive():
                process.kill()
                process.join()
            parent.close()

    def _record(self, lease, file: dict, result: ChildResult, config: dict) -> None:
        asset_base = dict(locator=f"upload/{file['ordinal']}", asset_digest=file["content_sha256"],
                          scan_config_hash=self.config_hash, metadata={})
        if result.status == "failed":
            self.store.record_scan_file(
                lease, file["id"], AssetRecord(coverage=f"failed:{result.code}",
                                               tier="UNDETERMINED", **asset_base),
                None, coverage="failed", coverage_reasons=[_reason(result.code)],
                error_code=result.code)
            log.info("file failed", extra={"code": result.code})
            return
        self.store.set_file_stage(lease, file["id"], "detecting")
        stored = []
        try:
            for raw in result.documents:
                stored.extend(self.pipeline.scan_document(Document(**raw),
                                                          self.keyring.fingerprint))
        except ScanError as exc:
            code = _code(exc.code)
            self.store.record_scan_file(
                lease, file["id"], AssetRecord(coverage=f"failed:{code}", tier="UNDETERMINED",
                                               **asset_base),
                None, coverage="failed", coverage_reasons=[_reason(code)], error_code=code)
            return
        stored = keep_selected(stored, config)
        # Parts extraction could not read make the file Partly Scanned (eng D25).
        skipped = [skip for raw in result.documents for skip in raw.get("skipped", [])]
        self.store.record_scan_file(
            lease, file["id"],
            AssetRecord(coverage="partial" if skipped else "full",
                        tier=_tier(i.internal_label for i in stored), **asset_base),
            stored, coverage="partial" if skipped else "scanned", coverage_reasons=skipped)


# Strict (eng D9, design 7A): "only flags findings confirmed by a checksum or a
# nearby label". Detectors name their evidence in the validation code; format-
# only matches (format_candidate, ipv4_format_valid, structure_plausible_...)
# and model-only results are not evidence.
_EVIDENCE = re.compile(r"checksum_pass|luhn_pass|(?:^|_)label(?:_|$)|column_header")


def has_evidence(validation: str) -> bool:
    return (not validation.startswith("model_") and "failed" not in validation
            and _EVIDENCE.search(validation) is not None)


def keep_selected(stored: list, config: dict) -> list:
    """Apply the scan's Configure Detection choices: only the selected data
    types, and in Strict mode only findings with evidence. Balanced keeps
    everything the detectors return."""
    wanted = selected_entities(config)
    strict = config.get("mode") == "strict"
    return [item for item in stored
            if (wanted is None or item.entity in wanted)
            and (not strict or has_evidence(item.validation))]


def _reason(code: str) -> dict:
    return {"code": code, "locus": None, "detail": None}


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    settings = load_settings()
    store = Store(os.getenv("PII_STORE_URL", ""))
    storage = EncryptedStorage(settings.data_dir or "", load_key(settings.storage_key_file)) \
        if settings.data_dir else None
    if storage is None:
        print("PII_DATA_DIR is required for the worker", file=sys.stderr)
        return 2
    pipeline = Pipeline(
        model_detector=build_model_detector(settings),
        model_revision=settings.model_revision,
        extra_detectors=build_extra_detectors(settings),
        ocr_engine=None,
    )
    worker = ScanWorker(store, storage, pipeline, load_keyring(os.getenv("PII_HMAC_KEYRING")),
                        settings, redactions=RedactionService(store, storage, pipeline))
    stop = threading.Event()
    try:
        worker.serve(stop)
    except KeyboardInterrupt:
        stop.set()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
