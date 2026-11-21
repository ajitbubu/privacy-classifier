"""A file's text with its detections marked, for the detection viewer (web W33; K6, K20).

The text is read again from the stored file, on request, in the same isolated child as
Redaction Preview (transform/preview.py): the source maps the redaction writers use, and
for a PDF the scanner's own extraction (page text and form fields; a page read with OCR is
not shown, as OCR is not run again here). Nothing is stored.

By default the whole text is returned as its shape (audit/shape.py: every character
masked, separators and line breaks kept, one for one), so a viewer sees where each
detection sits and nothing of the document (web K1). The original text is returned only
when a reviewer asks for it; the route records who and when, never the text.

Each detection carries its offsets in its section, its type, what found it, the model's
score when there is one, the validation code, and its decision as Preview resolves it.
"""

import logging
import multiprocessing
from typing import Any

from ..audit.shape import shape_text
from ..extract.core import MAX_BYTES, extract
from ..extract.isolation import run_isolated, set_memory_limit
from ..policy.catalog import DATA_TYPES
from ..schema import ScanError
from ..store.storage import EncryptedStorage, ObjectAccess, StorageError
from ..store.store import NEEDS_REVIEW, Store
from .preview import PREVIEW_POLL_SECONDS, PreviewLimits, _locus, after_text, source_texts
from .redact import style_options

log = logging.getLogger(__name__)

# The most text one view returns; a longer file says so rather than being cut.
MAX_VIEW_CHARS = 500_000


def document_texts(data: bytes, extension: str) -> dict[str, str] | None:
    """Locus -> text in document order, keyed as the scan's occurrences are.
    None for a format the viewer cannot show."""
    if extension == ".pdf":
        document = extract(data, "file.pdf", ocr=False)
        return {s.anchor.path: s.text for s in document.segments}
    return source_texts(data, extension)


def _document_child(conn: Any, source: ObjectAccess, extension: str, memory_mb: int) -> None:
    """Child process: parse one object (not the storage master key) into its texts."""
    set_memory_limit(memory_mb)
    try:
        conn.send(("ok", document_texts(source.read_all(), extension)))
    except (StorageError, ScanError, MemoryError):
        conn.send(("failed", "source_unavailable"))


DOCUMENT_CHILD = _document_child  # tests replace it


def section_output(extension: str, locus: str) -> str:
    """web W34: how a redacted copy writes this section. "text": each value is replaced by
    its style's output. A PDF copy is page images (transform/redact_pdf.py): "boxes", every
    style drawn as a black box; its form fields are not drawn at all, "removed"."""
    if extension == ".pdf":
        return "removed" if locus.endswith("/form") else "boxes"
    return "text"


def _unavailable(file: dict[str, Any], reason: str) -> dict[str, Any]:
    return {"file_id": file["id"], "name": file["display_name"], "original": False,
            "sections": [], "unplaced": [], "unavailable_reason": reason}


def file_document(store: Store, storage: EncryptedStorage, scan: dict[str, Any],
                  file: dict[str, Any], original: bool,
                  limits: PreviewLimits | None = None, style: str | None = None) -> dict[str, Any]:
    """`style`: the redaction job's default style (web W34); each detection then carries
    what the copy will write in its place (`after`, as Preview shows it), or None if kept."""
    if scan["files_state"] != "present":
        return _unavailable(file, "files_deleted")
    if file["size_bytes"] > MAX_BYTES:
        return _unavailable(file, "file_too_large_to_view")
    limits = limits or PreviewLimits()
    try:
        status, texts = run_isolated(
            multiprocessing.get_context("spawn"), DOCUMENT_CHILD,
            (storage.access(file["storage_key"]), file["extension"], limits.memory_mb),
            limits.timeout_s, PREVIEW_POLL_SECONDS)
    except StorageError:
        status, texts = "failed", None
    if status != "ok":
        log.info("document source failed")
        return _unavailable(file, "source_unavailable")
    if texts is None:
        return _unavailable(file, "format_not_viewable")
    if sum(len(t) for t in texts.values()) > MAX_VIEW_CHARS:
        return _unavailable(file, "document_too_long_to_view")

    default_style = style or scan["config"].get("style") or "label"
    options = style_options(scan["config"].get("style_options"))
    by_locus: dict[str, list[dict[str, Any]]] = {}
    for row in store.file_findings(scan["id"], file["id"]):
        entity = row["entity"]
        by_locus.setdefault(_locus(row["locus"]), []).append({
            "occurrence_id": row["occurrence_id"], "start": row["locus_start"],
            "end": row["locus_end"], "entity": entity,
            "type_name": DATA_TYPES.get(entity, ("", entity))[1],
            "category": DATA_TYPES.get(entity, ("custom",))[0],
            "detectors": row["detectors"], "validation": row["validation"],
            "score": row["score"], "decision": row["decision"],
            "needs_review": row["provenance"] == NEEDS_REVIEW,
            # web W34: the redaction job's view of the same detection
            "style": None if row["decision"] == "keep" else (row["style"] or default_style),
            "reason": row["reason"], "label_number": row["label_number"],
        })
    sections, unplaced = [], []
    for locus, text in texts.items():
        found = by_locus.pop(locus, [])
        # A detection whose place is not in the text read now is listed, never dropped.
        unplaced += [dict(s, locus=locus) for s in found if s["end"] > len(text)]
        spans = sorted((s for s in found if s["end"] <= len(text)),
                       key=lambda s: (s["start"], -s["end"]))
        for span in spans:  # web W34; the value is shaped first and never kept
            span["after"] = after_text(text[span["start"]:span["end"]], span["entity"],
                                       span["style"], options, span.pop("label_number"))
        sections.append({"locus": locus, "text": text if original else shape_text(text),
                         "spans": spans, "output": section_output(file["extension"], locus)})
    unplaced += [dict(s, locus=locus) for locus, spans in by_locus.items() for s in spans]
    for span in unplaced:
        span.pop("label_number", None)
        span["after"] = None
    log.info("document viewed", extra={"scan_id": scan["id"], "original": original})
    return {"file_id": file["id"], "name": file["display_name"], "original": original,
            "sections": sections, "unplaced": unplaced, "unavailable_reason": None}
