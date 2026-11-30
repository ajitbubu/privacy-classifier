"""Detection Preview before the scan (gap T74; the Original Design canvas's Configure Detection).

For a draft upload scan, one uploaded file is read in an isolated child (the scanner's own
extraction, with no access but to that one object), and only its first document is kept: the
child stops there. The first place in it (a page, a sheet's first rows, a message part, the
text) is detected with every built-in data type on at the Broad level, by the same pipeline a
scan uses (the model included when one is configured).

Returned, for that place only: its sections as shapes (audit/shape.py: every character masked,
separators kept, one for one, web K1), and each candidate's offsets in its section, type,
category, what found it (rules or the model), the model's score (None for a rule), the
validation code, whether it would go to review, and which levels keep it (strict, balanced,
broad). The browser works out from these what the person's current choices would keep, with
no further request. A value, a file's text and a file name are never logged, and nothing is
stored: the result exists only in the response.

A place longer than MAX_PREVIEW_CHARS is refused, not cut. A model or detector failure is an
error (ScanError), never zero candidates.
"""

import logging
import multiprocessing
from typing import Any

from ..audit.shape import shape_text
from ..detectors.detect import BROAD_ONLY
from ..detectors.merge import has_evidence
from ..extract.core import MAX_BYTES, extract_stream
from ..extract.isolation import run_isolated, set_memory_limit
from ..pipeline import Pipeline
from ..policy.catalog import DATA_TYPES
from ..resolution.resolve import NEEDS_PERSON
from ..schema import Document, ScanError
from ..settings import Settings
from ..store.storage import EncryptedStorage, ObjectAccess, StorageError
from .preview import PREVIEW_POLL_SECONDS, PreviewLimits, place_of

log = logging.getLogger(__name__)

MAX_PREVIEW_CHARS = 100_000


def _preview_child(conn: Any, source: ObjectAccess, extension: str, settings: Settings,
                   memory_mb: int) -> None:
    """Child process: the file's first extracted document, then stop reading."""
    set_memory_limit(memory_mb)
    try:
        from ..providers import build_ocr_engine

        ocr_engine = build_ocr_engine(settings) if settings.ocr else None
        with source.open_reader() as reader:
            for document in extract_stream(reader, f"upload{extension}", reader.size, ocr=settings.ocr,
                                           force_pdf_ocr=settings.force_pdf_ocr,
                                           ocr_lang=settings.ocr_lang, ocr_engine=ocr_engine):
                conn.send(("ok", document.model_dump()))
                return
        conn.send(("ok", None))  # nothing to read
    except (StorageError, ScanError, MemoryError):
        conn.send(("failed", "source_unavailable"))
    except Exception:
        conn.send(("failed", "source_unavailable"))


PREVIEW_CHILD = _preview_child  # tests replace it


def _unavailable(file: dict[str, Any], reason: str) -> dict[str, Any]:
    return {"file_id": file["id"], "name": file["display_name"], "place": None, "more_places": False,
            "read_from_image": False, "sections": [], "candidates": [], "unavailable_reason": reason}


def _strict_keeps(found: list[Any]) -> set[int]:
    """Indexes Strict keeps, as the worker's StrictEvidence decides within one file: a
    finding with evidence, or one whose value has evidence elsewhere in what was read."""
    evidenced = {(f.entity, f.fingerprint.digest) for f in found
                 if has_evidence(f.validation) and f.fingerprint is not None}
    return {i for i, f in enumerate(found) if has_evidence(f.validation)
            or (f.fingerprint is not None and (f.entity, f.fingerprint.digest) in evidenced)}


def detection_preview(storage: EncryptedStorage, pipeline: Pipeline, settings: Settings,
                      fingerprinter: Any, scan: dict[str, Any], file: dict[str, Any],
                      limits: PreviewLimits | None = None) -> dict[str, Any]:
    """The first place of one draft scan's file, detected at the Broad level (see above)."""
    if scan["files_state"] != "present":
        return _unavailable(file, "files_deleted")
    if file["size_bytes"] > MAX_BYTES:
        return _unavailable(file, "file_too_large_to_preview")
    limits = limits or PreviewLimits()
    try:
        status, raw = run_isolated(
            multiprocessing.get_context("spawn"), PREVIEW_CHILD,
            (storage.access(file["storage_key"]), file["extension"], settings, limits.memory_mb),
            limits.timeout_s, PREVIEW_POLL_SECONDS)
    except StorageError:
        status, raw = "failed", None
    if status != "ok":
        log.info("detection preview source failed")
        return _unavailable(file, "source_unavailable")
    if raw is None:
        return _unavailable(file, "nothing_to_preview")
    document = Document(**raw)
    places = [place_of(s.anchor.path).key for s in document.segments]
    if not places:
        return _unavailable(file, "nothing_to_preview")
    first = places[0]
    segments = [s for s, key in zip(document.segments, places, strict=True) if key == first]
    if sum(len(s.text) for s in segments) > MAX_PREVIEW_CHARS:
        return _unavailable(file, "place_too_long_to_preview")
    place = Document(segments=segments)
    # Every built-in type, at the Broad level: the browser narrows to the person's choices.
    found = pipeline.with_broad_rules().scan_document_split(place, fingerprinter)
    strict = _strict_keeps(found)
    candidates = []
    for i, f in enumerate(found):
        if f.entity not in DATA_TYPES:  # a custom type has no definition in a draft yet
            continue
        category, name = DATA_TYPES[f.entity][0], DATA_TYPES[f.entity][1]
        candidates.append({
            "segment_id": f.segment_id, "start": f.start, "end": f.end, "entity": f.entity,
            "type_name": name, "category": category,
            # what found it: a model finding carries a score (uncalibrated), a rule's has none
            "source": "model" if f.score is not None else "rules", "score": f.score,
            # gap T33: kept for a person to decide, as an upload scan's results show it
            "validation": f.validation, "review": f.validation in NEEDS_PERSON,
            "kept": {"strict": i in strict, "balanced": f.validation != BROAD_ONLY, "broad": True},
        })
    log.info("detection preview", extra={"scan_id": scan["id"], "candidates": len(candidates)})
    return {"file_id": file["id"], "name": file["display_name"], "place": place_of(segments[0].anchor.path).label,
            "more_places": len(set(places)) > 1 or len(document.segments) > len(segments),
            "read_from_image": any(s.method.endswith("_ocr") for s in segments),
            "sections": [{"segment_id": s.id, "where": place_of(s.anchor.path).where,
                          "text": shape_text(s.text)} for s in segments],
            "candidates": candidates, "unavailable_reason": None}
