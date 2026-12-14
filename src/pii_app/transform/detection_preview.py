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

web W97 (the design's Original File beside What We Detect): for a PDF or an image, the first
page as a picture (transform/pages.render_page, in its own isolated child), every found value
painted out on the server, and each candidate's boxes on it (`rects`, fractions of the page;
empty for one not on the page, such as a form field). The picture is the original (K6): the
route gives it to a named reviewer only and records the view. `original` (a reviewer's Show
Values, web W95) leaves the values on the picture; for a text format it adds each section's
original text (K20). A page that can't be drawn says why; the candidates stand without it.
"""

import base64
import logging
import multiprocessing
import re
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
from ..store.store import canonical_position
from . import pages
from .preview import PREVIEW_POLL_SECONDS, PreviewLimits, place_of

log = logging.getLogger(__name__)

MAX_PREVIEW_CHARS = 100_000
MAX_PLACES = 200  # web W103: places offered in the picker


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
            "places": [], "place_index": 0,
            "read_from_image": False, "sections": [], "candidates": [], "page": None,
            "unavailable_reason": reason}


_PAGE = re.compile(r"^(?:pdf/page|image/frame)/(\d+)$")


def _no_page(number: int, reason: str) -> dict[str, Any]:
    return {"page": number, "pages": None, "method": None, "before": None, "unavailable_reason": reason}


def _page(storage: EncryptedStorage, file: dict[str, Any], paths: dict[str, str],
          candidates: list[dict[str, Any]], original: bool, named: bool,
          limits: PreviewLimits) -> dict[str, Any] | None:
    """web W97: the place's page as a picture with each candidate's boxes (see above); None
    when the file is not a page format or the place is not a page. Sets each `rects`."""
    if file["extension"] not in pages.PAGE_FORMATS:
        return None
    page_paths = [m for m in (_PAGE.match(path) for path in paths.values()) if m]
    if not page_paths:
        return None
    number = int(page_paths[0].group(1))
    locus = pages._locus(file["extension"], number)
    if not named:  # the page is the original: a named reviewer's only
        return _no_page(number, "named_actor_required")
    placed: list[int] = []  # the candidates on this page, in the order sent
    spans: list[pages.Placed] = []
    for i, c in enumerate(candidates):
        where, start, end = canonical_position(paths[c["segment_id"]], c["start"], c["end"])
        if where == locus:
            placed.append(i)
            spans.append((start, end, False))
    try:
        status, result = run_isolated(
            multiprocessing.get_context("spawn"), pages.PAGE_CHILD,
            (storage.access(file["storage_key"]), file["extension"], number, spans, [], False, None,
             limits.memory_mb, original),
            limits.timeout_s, PREVIEW_POLL_SECONDS)
    except StorageError:
        status, result = "failed", "source_unavailable"
    if status != "ok":
        log.info("detection preview page failed")  # the code only
        return _no_page(number, result if isinstance(result, str) else "source_unavailable")
    for i, drawn in zip(placed, result["detections"], strict=True):
        candidates[i]["rects"] = drawn["rects"]
    return {"page": number, "pages": result["pages"], "method": result["method"],
            "before": base64.b64encode(result["before"]).decode("ascii"), "unavailable_reason": None}


def _strict_keeps(found: list[Any]) -> set[int]:
    """Indexes Strict keeps, as the worker's StrictEvidence decides within one file: a
    finding with evidence, or one whose value has evidence elsewhere in what was read."""
    evidenced = {(f.entity, f.fingerprint.digest) for f in found
                 if has_evidence(f.validation) and f.fingerprint is not None}
    return {i for i, f in enumerate(found) if has_evidence(f.validation)
            or (f.fingerprint is not None and (f.entity, f.fingerprint.digest) in evidenced)}


def detection_preview(storage: EncryptedStorage, pipeline: Pipeline, settings: Settings,
                      fingerprinter: Any, scan: dict[str, Any], file: dict[str, Any],
                      limits: PreviewLimits | None = None, original: bool = False,
                      named: bool = True, place_index: int = 0) -> dict[str, Any]:
    """One place of one draft scan's file (the first by default), detected at the Broad level
    (see above). `named`: the caller is a named person, who may have the page (web W97).
    web W103 (the canvas's 02 page picker): `place_index` picks another place of the file's
    first document (its pages, sheets or parts, in order, listed as `places`)."""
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
    keys = list(dict.fromkeys(places))  # each place once, in document order
    if place_index >= len(keys):
        return _unavailable(file, "place_not_found")
    first = keys[place_index]
    segments = [s for s, key in zip(document.segments, places, strict=True) if key == first]
    labels = {key: place_of(s.anchor.path).label for s, key in zip(document.segments, places, strict=True)}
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
            "rects": [],  # web W97: set when drawn on the page
        })
    page = _page(storage, file, {s.id: s.anchor.path for s in segments}, candidates, original, named,
                 limits)
    log.info("detection preview", extra={"scan_id": scan["id"], "candidates": len(candidates)})
    return {"file_id": file["id"], "name": file["display_name"], "place": place_of(segments[0].anchor.path).label,
            "more_places": len(set(places)) > 1 or len(document.segments) > len(segments),
            # web W103: the places a person can pick, and which this is
            "places": [labels[key] for key in keys[:MAX_PLACES]], "place_index": place_index,
            "read_from_image": any(s.method.endswith("_ocr") for s in segments),
            "sections": [{"segment_id": s.id, "where": place_of(s.anchor.path).where,
                          "text": shape_text(s.text),
                          # web W97 (K20): a text format's original, only when asked
                          **({"original": s.text} if original and page is None else {})}
                         for s in segments],
            "candidates": candidates, "page": page, "unavailable_reason": None}
