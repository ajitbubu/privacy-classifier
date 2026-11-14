"""Approve-and-run redaction (eng D17, D21, D24, D26), run by the worker.

  approve()   refuse if anything changed since the preview (per-dimension
              hashes), else store the immutable snapshot, queue one run, and
              delete the outputs of runs it supersedes (D26)
  run_once()  claim a run; for each file, in upload order:
                not fully scanned / no writer      -> not_redacted (reason code)
                original changed since upload      -> failed (source_changed)
                merge spans (Redact wins, strictest style) -> writer
                  -> positional check (in the writer) -> re-scan
                  -> encrypted output                -> verified
                any writer or verification error   -> not_redacted (its code)
              a lost claim stops the run and deletes the output just written
  outputs()   latest completed run's files; open_output() / stream_zip() read
              only from it, and a ZIP's members are fixed when it starts

Logs and errors carry ids and codes only, never names or values.
"""

import hashlib
import io
import logging
import zipfile
from collections.abc import Iterator

from .extract import extract_documents
from .pipeline import Pipeline
from .redact import STYLES, WRITERS, RedactionError, merge_spans, rescan
from .schema import ScanError
from .storage import EncryptedStorage, StorageError
from .store import LeaseLost, Store

log = logging.getLogger(__name__)

STALE_AFTER_MS = 120_000


class RedactionService:
    def __init__(self, store: Store, storage: EncryptedStorage, pipeline: Pipeline,
                 stale_after_ms: int = STALE_AFTER_MS):
        self.store, self.storage, self.pipeline = store, storage, pipeline
        self.stale_after_ms = stale_after_ms

    # --- approval -----------------------------------------------------------------

    def approve(self, scan_id: str, approved_by: str, default_style: str,
                previewed: dict, removal_inventory: dict) -> str:
        """Snapshot the scan's current decisions and queue the run, unless the
        scan changed since the preview whose hashes are `previewed`
        (store.ApprovalStale names the changed dimensions). Returns the run id."""
        if default_style not in STYLES:
            raise RedactionError("unknown_style")
        _approval_id, run_id, superseded = self.store.record_approval(
            scan_id, approved_by, default_style, previewed, removal_inventory)
        for key in superseded:
            self.storage.delete(key)
        return run_id

    # --- running ------------------------------------------------------------------

    def run_once(self) -> bool:
        """Process one claimable run. Returns False when there was none."""
        claimed = self.store.claim_redaction_run(self.stale_after_ms)
        if claimed is None:
            return False
        run, generation = claimed
        try:
            for file in self.store.redaction_plan(run["id"]):
                if file["status"] != "queued":
                    continue
                self.store.redaction_heartbeat(run["id"], generation)
                status, reason, key = self._redact_file(run["scan_id"], file)
                try:
                    self.store.record_redaction_file(run["id"], generation, file["id"],
                                                     status, reason, key)
                except LeaseLost:
                    if key:
                        self.storage.delete(key)
                    raise
                log.info("redaction file done", extra={"status": status, "code": reason})
            self.store.finish_redaction_run(run["id"], generation, "completed")
        except LeaseLost:
            log.warning("redaction run lost its claim", extra={"run_id": run["id"]})
        return True

    def _redact_file(self, scan_id: str, file: dict) -> tuple[str, str | None, str | None]:
        if file["coverage"] != "scanned":
            return "not_redacted", "file_not_fully_scanned", None
        writer = WRITERS.get(file["extension"])
        if writer is None:
            return "not_redacted", "format_not_supported", None
        try:
            data = self.storage.read_all(file["storage_key"])
        except StorageError as exc:
            return "failed", exc.code, None
        if hashlib.sha256(data).hexdigest() != file["content_sha256"]:
            return "failed", "source_changed", None
        try:
            spans = merge_spans(file["items"])
            redacted = writer(data, spans)
            documents = extract_documents(redacted.data, f"upload{file['extension']}",
                                          ocr=False)
            rescan(redacted, documents, self.pipeline.scan_document)
        except RedactionError as exc:
            return "not_redacted", exc.code, None
        except ScanError:
            return "not_redacted", "verification_failed", None
        finally:
            del data
        with self.storage.writer(scan_id) as out:
            out.write(redacted.data)
        return "verified", None if spans else "nothing_to_redact", out.result.storage_key

    # --- downloads (D26) ----------------------------------------------------------

    def outputs(self, scan_id: str) -> dict | None:
        """The latest completed run: approver, time and per-file results."""
        return self.store.latest_redaction(scan_id)

    def _downloadable(self, scan_id: str) -> list[dict]:
        latest = self.outputs(scan_id)
        if latest is None:
            raise RedactionError("no_redacted_outputs")
        return [f for f in latest["files"] if f["status"] == "verified" and f["output_key"]]

    def open_output(self, scan_id: str, scan_file_id: str) -> tuple[str, Iterator[bytes]]:
        """(download name, plaintext chunks) of one file from the latest run."""
        for file in self._downloadable(scan_id):
            if file["scan_file_id"] == scan_file_id:
                return _member_names([file])[0], self.storage.read_chunks(file["output_key"])
        raise RedactionError("output_not_found")

    def stream_zip(self, scan_id: str) -> Iterator[bytes]:
        """ZIP of the latest run's redacted files, streamed. Its members are fixed
        here, before the first byte; a member deleted mid-stream (superseded)
        raises, so a truncated archive is never presented as complete."""
        files = self._downloadable(scan_id)
        members = list(zip(_member_names(files), [f["output_key"] for f in files]))
        return self._zip(members)

    def _zip(self, members: list[tuple[str, str]]) -> Iterator[bytes]:
        sink = _Sink()
        with zipfile.ZipFile(sink, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, key in members:
                with archive.open(name, "w", force_zip64=True) as entry:
                    for chunk in self.storage.read_chunks(key):
                        entry.write(chunk)
                        yield sink.drain()
                yield sink.drain()
        yield sink.drain()


def _member_names(files: list[dict]) -> list[str]:
    """Flat, unique names from the (already masked) upload names."""
    names, seen = [], set()
    for file in files:
        base = file["display_name"].replace("\\", "/").rsplit("/", 1)[-1].strip() or "file"
        name, n = base, 1
        while name in seen:
            n += 1
            stem, dot, ext = base.rpartition(".")
            name = f"{stem} ({n}).{ext}" if dot and stem else f"{base} ({n})"
        seen.add(name)
        names.append(name)
    return names


class _Sink(io.RawIOBase):
    """Write-only, unseekable target, so zipfile streams with data descriptors."""

    def __init__(self):
        self._parts: list[bytes] = []
        self._position = 0

    def writable(self) -> bool:
        return True

    def write(self, data) -> int:
        self._parts.append(bytes(data))
        self._position += len(data)
        return len(data)

    def tell(self) -> int:
        return self._position

    def drain(self) -> bytes:
        out = b"".join(self._parts)
        self._parts.clear()
        return out
