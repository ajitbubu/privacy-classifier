"""Approve-and-run redaction (ui eng D17, D21, D24, D26), run by the worker.

  approve()   refuse if anything changed since the preview (per-dimension
              hashes), else store the immutable snapshot, queue one run, and
              delete the outputs of runs it supersedes (ui eng D26)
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
import multiprocessing
import zipfile
from collections import Counter
from collections.abc import Callable, Iterator
from typing import Any

from ..audit.keys import KeyRing
from ..audit.normalize import NORMALIZATION_VERSION
from ..detectors.dictionary import custom_detector
from ..extract.core import EXTRACTION_VERSION, MAX_BYTES, extract_stream
from ..extract.isolation import run_isolated, set_memory_limit
from ..pipeline import Pipeline
from ..policy.policy import POLICY_VERSION
from ..schema import Document, ScanError
from ..settings import Settings, load_settings
from ..store.storage import EncryptedStorage, ObjectAccess, StorageError
from ..store.store import LeaseLost, Store
from .redact import (
    BOXED,
    LARGE_WRITERS,
    STYLES,
    VAULT_STYLES,
    WRITERS,
    Masked,
    RedactionError,
    Span,
    approved_values,
    merge_spans,
    redact_csv_stream,
    redact_plain_stream,
    unscanned_kept,
    verify_csv_stream,
    verify_plain_stream,
)
from .redact_image import IMAGE_FORMATS, copy_extension, copy_name
from .redact_pdf import DETAILS
from .vault import TokenBatch, Vault, VaultError

log = logging.getLogger(__name__)

STALE_AFTER_MS = 120_000


def _redact_child(conn: Any, data: bytes, extension: str, spans: list[Span], memory_mb: int,
                  expected: tuple[bytes, dict[str, str]] | None = None) -> None:
    """Runs in a fresh process with the memory limit: the writer parses the
    untrusted file. Its output is stored by the parent and re-extracted by a
    separate verify child (_verify_child), never trusted from here."""
    set_memory_limit(memory_mb)
    try:
        # Images and PDFs check the text they read again against the scan's.
        options = {"expected": expected} if extension in BOXED else {}
        redacted = WRITERS[extension](data, spans, **options)
        conn.send(("ok", {"redacted": redacted}))
    except RedactionError as exc:
        # gap T146: with the check that refused the copy, when the writer named one
        conn.send(("failed", (exc.code, exc.detail) if exc.detail else exc.code))
    except ScanError:
        conn.send(("failed", "verification_failed"))
    except MemoryError:
        conn.send(("failed", "redaction_memory_limit"))
    except Exception:
        conn.send(("failed", "redaction_failed"))
    finally:
        conn.close()


def _verify_child(conn: Any, source: ObjectAccess, extension: str, memory_mb: int) -> None:
    """A fresh process that extracts the redacted copy exactly as stored (ui eng D15,
    decided 2026-11-14), so a copy is "verified" only on the bytes a download
    would serve. Sends ("batch", {"documents": [...]}) per document, then ("ok", {})."""
    set_memory_limit(memory_mb)
    try:
        # An image, or a redacted PDF (its pages are images), has no text but
        # what OCR reads: read it as the scan would. Its writer has already
        # checked every box on these bytes (redact_image.py, redact_pdf.py).
        settings = load_settings() if extension in BOXED else None
        ocr = extension in IMAGE_FORMATS or (
            extension == ".pdf" and settings is not None and settings.ocr)
        lang = settings.ocr_lang if ocr and settings is not None else "eng"
        with source.open_reader() as output:
            for document in extract_stream(
                    output, f"upload{extension}", output.size, ocr=ocr, ocr_lang=lang):
                conn.send(("batch", {"documents": [document.model_dump()]}))
        conn.send(("ok", {}))
    except ScanError as exc:
        if extension in BOXED and exc.code == "no_text_extracted":
            conn.send(("ok", {}))  # everything readable was covered: nothing is left to scan
        else:
            conn.send(("failed", "verification_failed"))
    except StorageError as exc:
        conn.send(("failed", exc.code))
    except MemoryError:
        conn.send(("failed", "redaction_memory_limit"))
    except Exception:
        conn.send(("failed", "redaction_failed"))
    finally:
        conn.close()


MAX_REDACT_BYTES = MAX_BYTES  # largest file the in-memory writers take
PROGRESS_BYTES = 64 * 1024 * 1024  # a large child reports progress this often


def _redact_large_child(conn: Any, source: tuple[ObjectAccess, Any], extension: str,
                        spans: list[Span], memory_mb: int) -> None:
    """Large TXT/LOG/CSV (Wave 3): stream the original through the writer into a
    new encrypted object, check every masked position in it. `source` is
    (original, output): access to those two objects only, not the storage
    master key; the parent chose the output's key and deletes it on any
    failure. Messages:
      ("batch", {"placed"})               once the output is written
      ("batch", {"progress": n})          while writing or checking (restarts
                                           the time limit)
      ("ok", {"masked": n})
    The output's extraction for the re-scan comes from _verify_child, which
    reads the stored object afresh."""
    set_memory_limit(memory_mb)
    original, output_access = source
    try:
        written = 0

        def progress(data: bytes) -> None:
            nonlocal written
            before, written = written, written + len(data)
            if before // PROGRESS_BYTES != written // PROGRESS_BYTES:
                conn.send(("batch", {"progress": written}))

        with original.open_reader() as reader, output_access.writer() as out:
            def write(data: bytes) -> None:
                out.write(data)
                progress(data)
            if extension == ".csv":
                masked, placed = redact_csv_stream(reader, spans, write)
            else:
                masked, placed = redact_plain_stream(reader, spans, LARGE_WRITERS[extension],
                                                     write)
        conn.send(("batch", {"placed": [entry[:4] for entry in placed]}))
        with output_access.open_reader() as output:
            (verify_csv_stream if extension == ".csv" else verify_plain_stream)(output, placed)
        conn.send(("ok", {"masked": masked}))
    except RedactionError as exc:
        conn.send(("failed", exc.code))
    except ScanError:
        conn.send(("failed", "verification_failed"))
    except StorageError as exc:
        conn.send(("failed", exc.code))
    except MemoryError:
        conn.send(("failed", "redaction_memory_limit"))
    except Exception:
        conn.send(("failed", "redaction_failed"))
    finally:
        conn.close()

# A failure of the child itself (not a refusal by the writer) leaves the file
# Failed, like a scan failure; a writer's refusal leaves it Not redacted.
_CHILD_FAILURES = {"crashed": "redaction_crashed", "time_limit": "redaction_time_limit",
                   "redaction_memory_limit": "redaction_memory_limit",
                   "redaction_failed": "redaction_failed",
                   # The detector failed while re-scanning the output: never "verified"
                   # and never zero findings (CLAUDE.md), just this file failed.
                   "verification_detector_failed": "verification_detector_failed"}


def _refusal(payload: Any) -> tuple[Any, str | None]:
    """gap T146: a redaction child's failure as (code, detail): the detail is kept only when it
    is one of the fixed codes a writer's checks give (DETAILS), so nothing else reaches the row."""
    if isinstance(payload, tuple):
        code, detail = payload
        return code, detail if detail in DETAILS else None
    return payload, None


def _note_residuals(file: dict[str, Any], masked: Masked) -> None:
    """web W14 (PRD R7): what the re-scan found in a refused copy, for its file's row; never
    silently cut short: past MAX_RESIDUALS places, one entry counts the rest."""
    residuals = masked.residuals
    if masked.residuals_dropped:
        residuals.append({"code": "residuals_not_listed", "entity": None, "locus": None,
                          "count": masked.residuals_dropped})
    if residuals:
        file["residuals"] = residuals


def approved_counts(file: dict[str, Any]) -> dict[str, int]:
    """web W55 (redesign O1, E-O6): values approved for redaction in a file, per data type,
    frozen on its row when it is recorded: what a verified copy wrote, what the others were
    asked to. Counts only, never a value; the receipt reads them after the files are gone."""
    return dict(Counter(item["entity"] for item in file["items"] if item["decision"] == "redact"))


class RedactionService:
    def __init__(self, store: Store, storage: EncryptedStorage, pipeline: Pipeline,
                 stale_after_ms: int = STALE_AFTER_MS, settings: Settings | None = None,
                 child_target: Callable[..., None] = _redact_child, poll_seconds: float = 0.2,
                 large_child_target: Callable[..., None] = _redact_large_child,
                 verify_child_target: Callable[..., None] = _verify_child,
                 pseudonym_key: bytes | None = None, vault: Vault | None = None,
                 keyring: KeyRing | None = None):
        self.store, self.storage, self.pipeline = store, storage, pipeline
        # gap T52a: fingerprints of the re-scan's findings, to find an approved value the
        # writer's child left where it reported no mask. None skips that check.
        self.keyring = keyring
        # gap T26a: for the hash and pseudonymize styles; None refuses them.
        self.pseudonym_key = pseudonym_key
        # gap T26c: tokens for the tokenize style; None refuses it.
        self.vault = vault
        self.stale_after_ms = stale_after_ms
        settings = settings or Settings()
        self.timeout_s, self.memory_mb = settings.file_timeout_seconds, settings.file_memory_mb
        self.child_target, self.poll_seconds = child_target, poll_seconds
        self.large_child_target = large_child_target
        self.verify_child_target = verify_child_target
        self._context = multiprocessing.get_context("spawn")

    # --- approval -----------------------------------------------------------------

    def approve(self, scan_id: str, approved_by: str, default_style: str,
                previewed: dict[str, Any], removal_inventory: dict[str, Any]) -> str:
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

    def _with_tokens(self, file: dict[str, Any], spans: list[Span]
                     ) -> tuple[list[Span], TokenBatch | None]:
        """gap T26c: give each tokenize span its vault token. The values are read here, in
        the parent, through Preview's isolated child; the writer child gets tokens only,
        never the vault or its key. Images and PDFs get black boxes: no token is made.
        The tokens are chosen in a batch and written to the vault only once the copy is
        verified (_accepted): a refused file leaves no vault rows (/review of PR #8)."""
        wanted = [index for index, span in enumerate(spans) if span.style in VAULT_STYLES]
        if not wanted or file["extension"] in BOXED:
            return spans, None
        if self.vault is None:
            raise RedactionError("vault_unavailable")
        from .preview import PreviewLimits, span_values

        values = span_values(self.storage, file, [spans[index] for index in wanted],
                             PreviewLimits(self.timeout_s, self.memory_mb))
        spans, batch = list(spans), self.vault.batch()
        try:
            for index, value in zip(wanted, values, strict=True):
                if value is None:
                    raise RedactionError("vault_value_unavailable")
                token = batch.token(spans[index].entity, value)
                spans[index] = spans[index]._replace(token=token)
        except VaultError:
            raise RedactionError("vault_unavailable") from None
        finally:
            del values
        return spans, batch

    def _accepted(self, scan_id: str, key: str, batch: TokenBatch | None) -> str | None:
        """gap T26c: write a verified copy's tokens to the vault. On a refusal the copy is
        deleted and its code returned: a copy whose tokens the vault no longer holds (swept, or
        another token for the value since) is never kept (vault_token_conflict, redone once by
        run_once), nor one holding a value erased since the batch began (vault_value_erased,
        never redone). Any other vault failure is vault_unavailable, as when the tokens were
        chosen (/review of PR #10)."""
        if batch is None:
            return None
        try:
            batch.commit(f"scan:{scan_id}")
        except VaultError as exc:
            self.storage.delete(key)
            return (exc.code if exc.code in ("vault_token_conflict", "vault_value_erased")
                    else "vault_unavailable")
        return None

    def run_once(self) -> bool:
        """Process one claimable run. Returns False when there was none."""
        # web W55: the versions that run this run's re-scans, for its receipts
        claimed = self.store.claim_redaction_run(self.stale_after_ms, {
            "policy_version": POLICY_VERSION, "model_reference": self.pipeline.model_reference,
            "normalization_version": NORMALIZATION_VERSION, "extraction_version": EXTRACTION_VERSION})
        if claimed is None:
            return False
        run, generation = claimed
        try:
            for file in self.store.redaction_plan(run["id"]):
                if file["status"] != "queued":
                    continue
                self.store.redaction_heartbeat(run["id"], generation)
                for _attempt in (1, 2):
                    status, reason, key = self._redact_file(
                        run["scan_id"], file,
                        lambda: self.store.redaction_heartbeat(run["id"], generation))
                    # /review of PR #10: another run saved a value first: once more, with
                    # the vault's tokens as they are now (never after an erasure).
                    if reason != "vault_token_conflict":
                        break
                try:
                    self.store.record_redaction_file(run["id"], generation, file["id"],
                                                     status, reason, key,
                                                     file.get("residuals"), approved_counts(file),
                                                     file.get("reason_detail"))
                except LeaseLost:
                    if key:
                        self.storage.delete(key)
                    raise
                log.info("redaction file done", extra={"status": status, "code": reason,
                                                       "detail": file.get("reason_detail")})
            self.store.finish_redaction_run(run["id"], generation, "completed")
        except LeaseLost:
            log.warning("redaction run lost its claim", extra={"run_id": run["id"]})
        return True

    def _redact_file(self, scan_id: str, file: dict[str, Any],
                     keep_claim: Callable[[], None] = lambda: None
                     ) -> tuple[str, str | None, str | None]:
        """One file's outcome: (status, reason code, output key). web W14 (PRD R7): when the
        re-scan of the copy still finds something, file["residuals"] says what and where; gap
        T146: when a writer's check refused the copy, file["reason_detail"] says which."""
        file.pop("residuals", None)
        file.pop("reason_detail", None)
        if (refused := refusal(file)) is not None:
            return "not_redacted", refused, None
        if file["size_bytes"] > MAX_REDACT_BYTES:
            return self._redact_large(scan_id, file, keep_claim)
        try:
            data = self.storage.read_all(file["storage_key"])
        except StorageError as exc:
            return "failed", exc.code, None
        if hashlib.sha256(data).hexdigest() != file["content_sha256"]:
            return "failed", "source_changed", None
        if file["coverage"] != "scanned" and unscanned_kept(
                file["extension"], data, [r.get("locus") or "" for r in
                                          file["coverage_reasons"] or []]):
            return "not_redacted", "file_not_fully_scanned", None  # ui eng D15
        try:
            spans, batch = self._with_tokens(
                file, merge_spans(file["items"], self.pseudonym_key or b""))
        except RedactionError as exc:
            return "not_redacted", exc.code, None
        expected = None
        if file["extension"] in BOXED and file.get("segment_digests") is not None:
            # The child gets this file's check key, never the storage key.
            try:
                check_key = self.storage.access(file["storage_key"]).segment_check_key()
            except StorageError as exc:
                return "failed", exc.code, None
            expected = (check_key, file["segment_digests"])

        def tick() -> None:
            keep_claim()  # LeaseLost ends the child and the run

        status, payload = run_isolated(self._context, self.child_target,
                                       (data, file["extension"], spans, self.memory_mb,
                                        expected),
                                       self.timeout_s, self.poll_seconds, on_tick=tick)
        del data
        if status != "ok":
            payload, detail = _refusal(payload)
            if detail:
                file["reason_detail"] = detail
            failure = _CHILD_FAILURES.get(payload)
            return ("failed", failure, None) if failure else ("not_redacted", payload, None)
        redacted = payload["redacted"]
        with self.storage.writer(scan_id) as out:
            out.write(redacted.data)
        if out.result is None:  # set on a clean exit from the writer
            return "failed", "storage_write_failed", None
        key = out.result.storage_key
        del redacted.data
        masked = Masked(redacted.placed, approved_values(file["items"]), collect=True)
        # web W110: the copy is re-scanned as the type it is written as
        status, reason = self._verify_stored(scan_id, key, copy_extension(file["extension"]),
                                             masked, keep_claim)
        if status != "verified":
            self.storage.delete(key)
            _note_residuals(file, masked)
            return status, reason, None
        refused = self._accepted(scan_id, key, batch)
        if refused:
            return "not_redacted", refused, None
        if not spans:
            return "verified", "nothing_to_redact", key
        # PRD X9: a style that is not possible in a file type is replaced by the
        # nearest one, and the result says so.
        if file["extension"] in BOXED and any(s.style != "blackout" for s in spans):
            return "verified", "image_styles_as_black_boxes", key
        return "verified", None, key

    def _redact_large(self, scan_id: str, file: dict[str, Any],
                      keep_claim: Callable[[], None]) -> tuple[str, str | None, str | None]:
        """Streaming redaction (Wave 3): nothing whole in memory on either side.
        The child writes and position-checks the output; a separate verify child
        then extracts the stored object for the re-scan here. Any failure
        deletes the output."""
        try:
            digest = hashlib.sha256()
            for chunk in self.storage.read_chunks(file["storage_key"]):
                digest.update(chunk)
        except StorageError as exc:
            return "failed", exc.code, None
        if digest.hexdigest() != file["content_sha256"]:
            return "failed", "source_changed", None
        try:
            spans, batch = self._with_tokens(
                file, merge_spans(file["items"], self.pseudonym_key or b""))
        except RedactionError as exc:
            return "not_redacted", exc.code, None

        state: dict[str, Any] = {"key": None, "masked": None}

        def on_batch(payload: dict[str, Any]) -> None:
            # Progress and anything else the writer reports (its own view of the
            # output's text included) is not trusted for the re-scan.
            if "placed" in payload:
                state["masked"] = Masked((tuple(entry) for entry in payload["placed"]),
                                         approved_values(file["items"]), collect=True)

        try:
            output = self.storage.new_access(scan_id)
            state["key"] = output.storage_key  # ours to delete unless verified
            status, payload = run_isolated(
                self._context, self.large_child_target,
                ((self.storage.access(file["storage_key"]), output), file["extension"],
                 spans, self.memory_mb),
                self.timeout_s, self.poll_seconds, on_tick=lambda: keep_claim(),
                on_message=on_batch)
        except RedactionError as exc:
            status, payload = "not_redacted", exc.code
        except StorageError as exc:
            status, payload = "failed", exc.code
        except BaseException:
            if state["key"]:
                self.storage.delete(state["key"])
            raise
        if status == "ok" and state["masked"] is None:  # "done" without its masked positions
            self.storage.delete(state["key"])
            return "failed", "redaction_failed", None
        if status == "ok":
            status, payload = self._verify_stored(scan_id, state["key"],
                                                  copy_extension(file["extension"]),
                                                  state["masked"], keep_claim)
            if status == "verified":
                refused = self._accepted(scan_id, state["key"], batch)
                if refused:
                    return "not_redacted", refused, None
                return "verified", None if spans else "nothing_to_redact", state["key"]
            self.storage.delete(state["key"])
            _note_residuals(file, state["masked"])
            return status, payload, None
        if state["key"]:
            self.storage.delete(state["key"])
        if status == "not_redacted":
            return "not_redacted", payload, None
        failure = _CHILD_FAILURES.get(payload)
        return ("failed", failure, None) if failure else ("not_redacted", payload, None)

    # PRD R7: each redacted copy is re-scanned
    def _verify_stored(self, scan_id: str, key: str, extension: str, masked: Masked,
                       keep_claim: Callable[[], None]) -> tuple[str, str | None]:
        """Re-extract the stored copy in a fresh child and re-scan it here against
        the masked positions. Returns ("verified", None) or the file's outcome.
        The re-scan uses the scan's own detectors, its custom data types included."""
        scan = self.store.get_scan(scan_id)
        if scan is None:  # the run holds its scan
            return "failed", "scan_not_found"
        extra = custom_detector(scan["config"])
        pipeline = self.pipeline.with_detectors([extra]) if extra else self.pipeline

        fingerprint = self.keyring.fingerprint if self.keyring is not None else None

        def on_batch(payload: dict[str, Any]) -> None:
            if "documents" in payload:
                masked.check([Document(**d) for d in payload["documents"]],
                             lambda document: pipeline.scan_document_split(document, fingerprint))

        try:
            status, payload = run_isolated(
                self._context, self.verify_child_target,
                (self.storage.access(key), extension, self.memory_mb),
                self.timeout_s, self.poll_seconds, on_tick=lambda: keep_claim(),
                on_message=on_batch)
        except RedactionError as exc:  # a value left at a masked position
            return "not_redacted", exc.code
        except ScanError:  # the detector failed during the re-scan
            return "failed", "verification_detector_failed"
        except StorageError as exc:
            return "not_redacted", exc.code
        if status == "ok" and masked.residuals:  # web W14: every leftover was noted first
            return "not_redacted", masked.residuals[0]["code"]
        if status == "ok":
            return "verified", None
        failure = _CHILD_FAILURES.get(payload)
        return ("failed", failure) if failure else ("not_redacted", payload)

    # --- downloads (ui eng D26) ----------------------------------------------------------

    def outputs(self, scan_id: str) -> dict[str, Any] | None:
        """The latest completed run: approver, time and per-file results."""
        return self.store.latest_redaction(scan_id)

    def _downloadable(self, scan_id: str) -> list[dict[str, Any]]:
        latest = self.outputs(scan_id)
        if latest is None:
            raise RedactionError("no_redacted_outputs")
        return [f for f in latest["files"] if f["status"] == "verified" and f["output_key"]]

    def open_output(self, scan_id: str, scan_file_id: str) -> tuple[str, Iterator[bytes]]:
        """(download name, plaintext chunks) of one file from the latest run."""
        for file in self._downloadable(scan_id):
            if file["scan_file_id"] == scan_file_id:
                return _member_names([file])[0], _started(self.storage.read_chunks(file["output_key"]))
        raise RedactionError("output_not_found")

    def stream_zip(self, scan_id: str) -> Iterator[bytes]:
        """ZIP of the latest run's redacted files, streamed. Its members are fixed
        here, before the first byte; a member deleted mid-stream (superseded)
        raises, so a truncated archive is never presented as complete."""
        files = self._downloadable(scan_id)
        members = list(zip(_member_names(files), [f["output_key"] for f in files]))
        for _name, key in members:  # missing or corrupt before the first byte: 404/409
            chunks = self.storage.read_chunks(key)
            try:
                next(chunks, None)
            except StorageError as exc:
                raise RedactionError(exc.code) from None
            finally:
                chunks.close()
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


def _started(chunks: Iterator[bytes]) -> Iterator[bytes]:
    """Read the first chunk now, so a missing or corrupt object raises before a
    streaming response sends "200", not partway through the body."""
    try:
        first = next(chunks, None)
    except StorageError as exc:
        raise RedactionError(exc.code) from None

    def rest() -> Iterator[bytes]:
        if first is not None:
            yield first
        yield from chunks

    return rest()


def refusal(file: dict[str, Any]) -> str | None:
    """Why a file gets no redacted copy, known before reading it; None when it may get one.
    The redaction run and Preview's approval copy (web W15) both ask here."""
    if file["coverage"] != "scanned" and not strips_unscanned(file):
        return "file_not_fully_scanned"
    if file["extension"] not in WRITERS:
        return "format_not_supported"
    if file["size_bytes"] > MAX_REDACT_BYTES and file["extension"] not in LARGE_WRITERS:
        # The other writers work on the whole file in memory: said, never skipped.
        return "file_too_large_to_redact"
    return None


def strips_unscanned(file: dict[str, Any]) -> bool:
    """A partly scanned file is still redactable when its writer drops exactly
    the parts that weren't scanned (ui eng D15). Today: an email whose skipped
    parts are all attachments, which the email writer leaves out."""
    reasons = file["coverage_reasons"] or []
    return (file["coverage"] == "partial" and file["extension"] == ".eml" and bool(reasons)
            and all((r.get("locus") or "").startswith("eml/attachment/") for r in reasons))


def _member_names(files: list[dict[str, Any]]) -> list[str]:
    """Flat, unique names from the (already masked) upload names."""
    names, seen = [], set()
    for file in files:
        base = file["display_name"].replace("\\", "/").rsplit("/", 1)[-1].strip() or "file"
        base = copy_name(base)  # web W110: IMG_1.heic's copy is IMG_1.jpg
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

    def __init__(self) -> None:
        self._parts: list[bytes] = []
        self._position = 0

    def writable(self) -> bool:
        return True

    def write(self, data: Any) -> int:
        self._parts.append(bytes(data))
        self._position += len(data)
        return len(data)

    def tell(self) -> int:
        return self._position

    def drain(self) -> bytes:
        out = b"".join(self._parts)
        self._parts.clear()
        return out
