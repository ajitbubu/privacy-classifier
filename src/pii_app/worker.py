"""Upload-scan worker (ui eng D7): `python -m pii_app.worker`.

One process, one scan at a time:

  heartbeat (workers row) -> claim oldest queued scan (takes its source lease)
    -> for each queued file, in upload order:
         checkpoint: pause -> release(paused); stop -> release(stopped)
         extract in a CHILD process with a time and memory limit; the child
         decrypts the original through the seekable reader (memory only) and
         sends it back in bounded batches (Wave 3: files up to 2 GB)
           - while it runs: keep the lease fresh; a pause or stop waits for the
             file in hand to finish (web K2, K3), then acts at the next checkpoint
           - the time limit restarts with each batch
           - over time/memory, crash, or parser error -> file failed, scan goes on
         detect each batch here (the model loads once per worker, not per file)
           and save it in one fenced transaction; the batches become the file's
           results when the last one is in
    -> release(completed)
  then any queued redaction run (redaction_service.RedactionService)
  then, only when neither had work: one requested or due saved source (gap T59,
    web W24: jobs/saved.SavedScans), read in place by jobs.run_job; the heartbeat goes on
  every few minutes: the retention sweep (retention.sweep)

Lost lease: the run is marked superseded and the worker stops touching the scan.
Logs carry ids and fixed codes only, never names, paths or values.
"""

import logging
import multiprocessing
import os
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .audit.keys import KeyRing, load_keyring, load_pseudonym_key, load_source_key
from .audit.normalize import NORMALIZATION_VERSION
from .detectors.dictionary import custom_detector
from .detectors.merge import (
    has_evidence,  # Strict mode's test of evidence; the merge step shares it
)
from .extract.core import MAX_BYTES, PAGE_PROGRESS, extract_stream
from .extract.isolation import run_isolated, set_memory_limit
from .jobs.jobs import safe_code, scan_config_hash, tier_for
from .jobs.saved import SavedScans
from .pipeline import Pipeline
from .policy.catalog import selected_entities
from .policy.policy import POLICY_VERSION
from .providers import (
    build_adjudicator,
    build_extra_detectors,
    build_model_detector,
    build_ocr_engine,
    build_verifier,
)
from .schema import Document, ScanError
from .settings import Settings, load_settings
from .store import retention
from .store.storage import EncryptedStorage, ObjectAccess, StorageError, load_key, segment_digest
from .store.store import STOP_NOW, AssetRecord, LeaseLost, Store
from .transform.redact import BOXED, RedactionError, removal_inventory
from .transform.redaction_service import RedactionService
from .transform.vault import build_vault

log = logging.getLogger(__name__)

POLL_SECONDS = 0.5
STALE_AFTER_MS = 120_000
PROGRESS_SECONDS = 1.0  # web W16: how often a file's progress is saved


@dataclass(frozen=True)
class ChildResult:
    status: str  # ok | failed | interrupted
    removals: list[str] | None = None  # parts a redacted copy will drop (ui eng D15)
    code: str | None = None  # failure code, or the control action that interrupted


def _extract_child(conn: Any, source: ObjectAccess, extension: str, settings: Settings,
                   memory_mb: int) -> None:
    """Runs in a fresh process, with access to this one object only (not the
    storage master key). Applies the memory limit, reads the encrypted
    original through the seekable reader, and sends each extracted document
    as a ("batch", [dict[str, Any]]) message, then ("ok", {"removals": ...}). Large files
    (Wave 3) are never held whole in memory. Never prints or logs content."""
    set_memory_limit(memory_mb)
    try:
        ocr_engine: Any = build_ocr_engine(settings) if settings.ocr else None
        # web W16 (PRD P5, P6): tell the worker when a page is read with OCR, and which page
        # or frame of how many is being read. Counts and a stage only, never content.
        reading: dict[str, Any] = {"image": False, "page_ocr": False, "total": 0}
        if ocr_engine is not None:
            ocr_engine = _Announcing(ocr_engine, conn, reading)
        PAGE_PROGRESS.set(lambda number, total: _page(conn, reading, number, total))
        with source.open_reader() as reader:
            streamed = reader.size > MAX_BYTES and extension not in PAGED
            for document in extract_stream(
                    reader, f"upload{extension}", reader.size, ocr=settings.ocr,
                    force_pdf_ocr=settings.force_pdf_ocr, ocr_lang=settings.ocr_lang,
                    ocr_engine=ocr_engine):
                if not streamed and reading["total"]:  # the whole file is read: every page
                    conn.send(("progress", {"done": reading["total"], "total": reading["total"],
                                            "unit": "pages"}))
                conn.send(("batch", [document.model_dump()]))
                if streamed:  # a large text, CSV or JSON file: how far through its bytes
                    conn.send(("progress", {"done": reader.tell(), "total": reader.size,
                                            "unit": "bytes"}))
            # Worked out here too: it parses the untrusted file, so it stays in
            # the limited child process. A large workbook's inventory needs the
            # whole file in memory; it is left unknown (None) until large-file
            # redaction (ui T11 step 4).
            if reader.size > MAX_BYTES and extension == ".xlsx":
                removals = None
            else:
                reader.seek(0)
                try:
                    removals = removal_inventory(
                        reader.read() if reader.size <= MAX_BYTES else b"", extension)
                except RedactionError:
                    removals = None
        conn.send(("ok", {"removals": removals}))
    except ScanError as exc:
        conn.send(("failed", safe_code(exc.code)))
    except StorageError as exc:
        conn.send(("failed", exc.code))
    except MemoryError:
        conn.send(("failed", "file_memory_limit"))
    except Exception:
        conn.send(("failed", "extraction_failed"))
    finally:
        conn.close()


# web W16: formats read page by page (or frame by frame), whose progress is pages, not bytes.
PAGED = frozenset({".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff"})


class _Announcing:
    """The OCR engine, saying (once per run of OCR pages) that a page is being read as an
    image, so the file's stage shows it (PRD P5). Calls go through unchanged."""

    def __init__(self, engine: Any, conn: Any, reading: dict[str, Any]):
        self.engine, self.conn, self.reading = engine, conn, reading

    def __call__(self, image: Any) -> Any:
        self.reading["page_ocr"] = True
        if not self.reading["image"]:
            self.reading["image"] = True
            self.conn.send(("progress", {"stage": "reading_image"}))
        return self.engine(image)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.engine, name)


def _page(conn: Any, reading: dict[str, Any], number: int, total: int) -> None:
    """Page `number` of `total` is next. If the page before it was read as text, the OCR
    stage is over (a PDF with some scanned pages); a run of scanned pages stays in it."""
    if reading["image"] and not reading["page_ocr"]:
        reading["image"] = False
        conn.send(("progress", {"stage": "extracting"}))
    reading["page_ocr"] = False
    reading["total"] = total
    conn.send(("progress", {"done": number - 1, "total": total, "unit": "pages"}))


class ScanWorker:
    def __init__(self, store: Store, storage: EncryptedStorage, pipeline: Pipeline,
                 keyring: KeyRing, settings: Settings, worker_id: str | None = None,
                 child_target: Callable[..., None] = _extract_child,
                 poll_seconds: float = POLL_SECONDS,
                 redactions: RedactionService | None = None,
                 folder_scans: SavedScans | None = None):
        self.store, self.storage, self.pipeline = store, storage, pipeline
        self.redactions = redactions
        self.folder_scans = folder_scans  # gap T59
        self._last_sweep = 0.0  # monotonic time of the last retention sweep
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
        while not stop.is_set():
            try:
                busy = self.step()
            except Exception as exc:
                # One failing step (a locked database, a full disk) must not end
                # the worker: its claims go stale and are recovered. Only the
                # exception type is logged, never its text (it may hold values).
                log.error("worker step failed", extra={"error": type(exc).__name__})
                busy = False
            if not busy:
                stop.wait(idle_seconds)

    def step(self) -> bool:
        """One pass of the loop. Returns True when it did work (the loop goes straight on)."""
        self.heartbeat()
        if time.monotonic() - self._last_sweep > retention.SWEEP_SECONDS:
            self._last_sweep = time.monotonic()
            retention.sweep(self.store, self.storage)
            retention.stop_long_paused(self.store, self.settings.pause_limit_days)  # web W17
            # gap T26c: vault rows past PII_VAULT_RETENTION_DAYS.
            vault = getattr(self.redactions, "vault", None)
            if vault is not None:
                vault.sweep()
        busy = self.run_once()
        if self.redactions is not None:
            busy = self.redactions.run_once() or busy
        # gap T59: a folder source only when no upload scan or redaction had work (uploads
        # first); one already running is not interrupted.
        if not busy and self.folder_scans is not None:
            busy = self.folder_scans.run_once()
        return busy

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

    def _expired(self) -> bool:
        """web K23: the scan in hand is past its retention. With one worker the retention
        sweep only runs between scans, so the worker stops an expired scan itself, at once."""
        return self._expires_ms is not None and self.store.clock() >= self._expires_ms

    def _process(self, scan: dict[str, Any], lease: Any) -> None:
        scan_id = scan["id"]
        self._expires_ms: int | None = scan.get("expires_ms")
        for file in self.store.list_scan_files(scan_id):
            if file["stage"] != "queued":
                continue
            action = self.store.scan_control(scan_id) or ("stop" if self._expired() else None)
            if action:
                self._release_for(lease, scan_id, action)
                return
            self.store.set_file_stage(lease, file["id"], "extracting", started=True)
            result = self._scan_file(lease, scan_id, file, scan.get("config") or {})
            if result.status == "interrupted":  # a system stop (STOP_NOW): no file is finished
                self._release_for(lease, scan_id, "stop")
                return
            self.heartbeat()
        # Every file is finished; a pause or stop that arrived after the last
        # checkpoint has nothing left to act on.
        self.store.release_scan(lease, scan_id, "completed")

    def _release_for(self, lease: Any, scan_id: str, action: str) -> None:
        self.store.release_scan(lease, scan_id, "paused" if action == "pause" else "stopped")

    # --- one file -----------------------------------------------------------------

    # PRD P9: a failed file has a reason and never fails the scan
    def _scan_file(self, lease: Any, scan_id: str, file: dict[str, Any], config: dict[str, Any]) -> ChildResult:
        """Extract in the child and detect here, one batch at a time: each batch
        is saved before the next is read. A pause or stop waits for the file to
        finish (web K2, K3; PRD S2, S4) and is honoured at the next checkpoint; a system
        stop (the retention sweep, STOP_NOW) ends the file at once, which is then not
        scanned. Records the outcome, unless interrupted."""
        asset_base = dict(locator=f"upload/{file['ordinal']}", asset_digest=file["content_sha256"],
                          scan_config_hash=self.config_hash, metadata={})
        # Until the file finishes its asset row claims nothing about it.
        pending = AssetRecord(coverage="partial", tier="UNDETERMINED", **asset_base)
        labels: list[str] = []
        skipped: list[dict[str, Any]] = []
        members: list[dict[str, Any]] = []  # web W19: an archive's files, for their rows
        # Images and PDFs: what redaction will read again must match (redact_image.py).
        digests: dict[str, str] | None = {} if file["extension"] in BOXED else None
        check_key = b""

        # The scan's own custom data types, from the definitions it copied at start.
        extra = custom_detector(config)
        # gap T73: Broad also reports, for review, a number that passes an identifier's
        # checksum with no label near it (docs/eval/broad-level.md)
        base = self.pipeline.with_broad_rules() if config.get("mode") == "broad" else self.pipeline
        pipeline = base.with_detectors([extra]) if extra else base
        # gap T37: the merge step must know which types keep_selected will keep.
        pipeline = pipeline.with_selection(selected_entities(config))
        evidence = StrictEvidence()  # this file's values with evidence (PRD C7)
        # web W16 (PRD P5, P6): what the child is doing now, and how far through the file
        child: dict[str, Any] = {"stage": "extracting", "shown": "extracting", "saved_at": 0.0,
                                 "left": 0}

        def show(stage: str) -> None:
            if child["shown"] != stage:
                child["shown"] = stage
                self.store.set_file_stage(lease, file["id"], stage, started=False)

        def on_progress(message: dict[str, Any]) -> None:
            stage = message.get("stage")
            if stage in ("extracting", "reading_image"):
                child["stage"] = stage
                show(stage)
                return
            done, total, unit = message.get("done"), message.get("total"), message.get("unit")
            if not (isinstance(done, int) and isinstance(total, int) and unit in ("pages", "bytes")):
                return  # never trusted further than counts the child can give
            if unit == "pages":
                child["left"] = total - done
            # At most once a second, so a 1,000-page file isn't 1,000 writes.
            if time.monotonic() - child["saved_at"] >= PROGRESS_SECONDS or done >= total:
                child["saved_at"] = time.monotonic()
                self.store.set_file_progress(lease, file["id"], max(0, min(done, total)), max(total, 0), unit)

        def on_batch(raw_documents: list[dict[str, Any]]) -> None:
            show("detecting")  # this batch's text is being detected (PRD P5)
            stored = []
            for raw in raw_documents:
                document = Document(**raw)
                if digests is not None:
                    for segment in document.segments:
                        digests[segment.anchor.path] = segment_digest(
                            check_key, segment.anchor.path, segment.text)
                # Detection can be slow (a model on CPU): refresh the lease first, so
                # a live scan isn't recovered by another worker meanwhile, and stop
                # early (LeaseLost) if it already was.
                self.store.heartbeat(lease)
                stored.extend(pipeline.scan_document_split(document, self.keyring.fingerprint))
                # Parts extraction could not read make the file Partly Scanned (ui eng D25).
                skipped.extend(raw.get("skipped", []))
                if raw.get("member"):
                    members.append(dict(raw["member"]))
            stored = keep_selected(stored, config, evidence)
            labels.extend(item.internal_label for item in stored)
            self.store.add_file_batch(lease, file["id"], pending, stored)
            if child["stage"] == "reading_image" and child["left"] > 0:  # more scanned pages to read
                show("reading_image")

        def tick() -> str | None:
            # web K2, K3: a person's pause or stop never cuts the file off; only a system
            # stop does (web K23: retention must not wait hours for a large file).
            if self.store.scan_control(scan_id) == STOP_NOW or self._expired():
                return "stop"
            # Keep the lease fresh (a large file can outlast STALE_AFTER_MS).
            self.store.heartbeat(lease)
            return None

        try:
            access = self.storage.access(file["storage_key"])
            check_key = access.segment_check_key()
            args = (access, file["extension"], self.settings, self.settings.file_memory_mb)
            status, payload = run_isolated(self._context, self.child_target, args,
                                           self.settings.file_timeout_seconds,
                                           self.poll_seconds, on_tick=tick,
                                           on_message=on_batch, on_progress=on_progress)
        except ScanError as exc:  # detection failed: never zero findings
            status, payload = "failed", safe_code(exc.code)
        except StorageError as exc:  # the original is missing or damaged
            status, payload = "failed", exc.code
        if status == "interrupted":
            return ChildResult("interrupted", code=payload)
        if status == "failed":
            code = {"crashed": "extraction_crashed",
                    "time_limit": "file_time_limit"}.get(payload, payload)
            self.store.record_scan_file(
                lease, file["id"], AssetRecord(coverage=f"failed:{code}", tier="UNDETERMINED",
                                               **asset_base),
                None, coverage="failed", coverage_reasons=[_reason(code)], error_code=code)
            log.info("file failed", extra={"code": code})
            return ChildResult("failed", code=code)
        self.store.finish_scan_file(
            lease, file["id"],
            AssetRecord(coverage="partial" if skipped else "full", tier=tier_for(labels),
                        **asset_base),
            coverage="partial" if skipped else "scanned", coverage_reasons=skipped,
            removals=payload.get("removals"), segment_digests=digests, members=members or None)
        return ChildResult("ok", removals=payload.get("removals"))


class StrictEvidence:
    """One file's Strict mode (PRD C7): a finding without evidence is kept when the same
    value (data type and fingerprint) has evidence elsewhere in the file, so every place a
    value that will be redacted appears is offered for a decision; otherwise the copy would
    keep it there, or the re-check would refuse the file with no remedy (/review of PR #8).
    One seen before the value's evidence is held until a later batch shows it."""

    def __init__(self) -> None:
        self.evidenced: set[tuple[str, str]] = set()
        self.held: dict[tuple[str, str], list[Any]] = {}

    def keep(self, items: list[Any]) -> list[Any]:
        out = []
        for item in items:
            fingerprint = getattr(item, "fingerprint", None)
            key = (item.entity, fingerprint.digest) if fingerprint is not None else None
            if has_evidence(item.validation):
                out.append(item)
                if key is not None:
                    self.evidenced.add(key)
                    out.extend(self.held.pop(key, []))
            elif key is not None and key in self.evidenced:
                out.append(item)
            elif key is not None:
                self.held.setdefault(key, []).append(item)
        return out


# PRD C3: a type switched off is not kept
def keep_selected(stored: list[Any], config: dict[str, Any],
                  evidence: StrictEvidence | None = None) -> list[Any]:
    """Apply the scan's Configure Detection choices: only the selected data
    types, and in Strict mode only findings with evidence, or (with the file's
    StrictEvidence) whose value has evidence elsewhere in it. Balanced keeps
    everything the detectors return."""
    wanted = selected_entities(config)
    selected = [item for item in stored if wanted is None or item.entity in wanted]
    if config.get("mode") != "strict":
        return selected
    if evidence is None:
        return [item for item in selected if has_evidence(item.validation)]
    return evidence.keep(selected)


def _reason(code: str) -> dict[str, Any]:
    return {"code": code, "locus": None, "detail": None}


def main(argv: list[str] | None = None) -> int:
    import argparse

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(prog="python -m pii_app.worker")
    # gap T114: uploads (the default) is this worker as it was; all runs every stage of the task
    # ledger in one process (PostgreSQL, PII_LEDGER_KEY_FILE): `privacy-scan run --ledger` runs
    parser.add_argument("--role", choices=("uploads", "all"), default="uploads")
    args = parser.parse_args(argv if argv is not None else [])  # main(): the default role
    settings = load_settings()
    store = Store(os.getenv("PII_STORE_URL", ""))
    if args.role == "all":
        return _ledger_worker(store, settings)
    storage = EncryptedStorage(settings.data_dir or "", load_key(settings.storage_key_file)) \
        if settings.data_dir else None
    if storage is None:
        print("PII_DATA_DIR is required for the worker", file=sys.stderr)
        return 2
    pipeline = Pipeline(
        model_detector=build_model_detector(settings),
        model_revision=settings.model_revision,
        extra_detectors=build_extra_detectors(settings),
        verifier=build_verifier(settings),  # gap T28d
        adjudicator=build_adjudicator(settings),  # gap T49
        ocr_engine=None,
    )
    keyring = load_keyring(os.getenv("PII_HMAC_KEYRING"))
    worker = ScanWorker(store, storage, pipeline, keyring,
                        settings, redactions=RedactionService(
                            store, storage, pipeline, settings=settings,
                            pseudonym_key=load_pseudonym_key(settings.pseudonym_key_file),
                            vault=build_vault(settings), keyring=keyring))  # gap T26c, T52a
    worker.folder_scans = SavedScans(  # gap T59; web W24: saved sources of every kind
        store, pipeline, keyring, settings, heartbeat=worker.heartbeat,
        source_key=load_source_key(settings.source_key_file))
    stop = threading.Event()
    try:
        worker.serve(stop)
    except KeyboardInterrupt:
        stop.set()
    return 0


def _ledger_worker(store: Store, settings: Settings) -> int:
    """gap T114: one ledger worker until stopped (SIGTERM or Ctrl-C ends it between tasks)."""
    import signal
    import socket

    from .audit.keys import load_ledger_key
    from .jobs.jobs import RunnerConfig
    from .jobs.ledger import LedgerWorker

    key = load_ledger_key(settings.ledger_key_file)
    if key is None:
        print("PII_LEDGER_KEY_FILE is required for --role all", file=sys.stderr)
        return 2
    pipeline = Pipeline(
        model_detector=build_model_detector(settings), model_revision=settings.model_revision,
        extra_detectors=build_extra_detectors(settings), verifier=build_verifier(settings),
        adjudicator=build_adjudicator(settings), ocr_engine=build_ocr_engine(settings))
    worker = LedgerWorker(store, pipeline, load_keyring(os.getenv("PII_HMAC_KEYRING")), settings,
                          key, name=f"{socket.gethostname()}:{os.getpid()}",
                          config=RunnerConfig.from_env())
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=stop.set).start())
    try:
        worker.serve(stop)
    except KeyboardInterrupt:
        stop.set()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
