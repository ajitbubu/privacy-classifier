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
from ..extract.core import MAX_BYTES
from ..extract.isolation import run_isolated, set_memory_limit
from ..policy.catalog import DATA_TYPES
from ..schema import ScanError
from ..store.storage import EncryptedStorage, ObjectAccess, StorageError
from ..store.store import NEEDS_REVIEW, Store, effective_style
from .preview import (
    PREVIEW_POLL_SECONDS,
    PreviewLimits,
    _locus,
    after_text,
    pdf_texts,
    place_of,
    scanned_texts,
    section_output,
    source_texts,
)
from .redact import StyleOptions, merge_spans, style_options

log = logging.getLogger(__name__)

# The most text one view returns; a longer file says so rather than being cut.
MAX_VIEW_CHARS = 500_000


def document_texts(data: bytes, extension: str) -> dict[str, str] | None:
    """Locus -> text in document order, keyed as the scan's occurrences are.
    None for a format the viewer cannot show."""
    if extension == ".pdf":
        return pdf_texts(data)
    return source_texts(data, extension)


def _document_child(conn: Any, source: ObjectAccess, extension: str, memory_mb: int) -> None:
    """Child process: parse one object (not the storage master key) into its texts."""
    set_memory_limit(memory_mb)
    try:
        conn.send(("ok", document_texts(source.read_all(), extension)))
    except (StorageError, ScanError, MemoryError):
        conn.send(("failed", "source_unavailable"))


DOCUMENT_CHILD = _document_child  # tests replace it


def _written(value: str, entity: str, style: str | None, output: str, options: StyleOptions,
             label_number: int | None) -> str | None:
    """What the copy holds in place of one value, as the writer for its format writes it:
    the style's output (preview.after_text), a black box on a PDF page whatever the style,
    or nothing for a form field, which the copy leaves out. None: kept, or left out."""
    if style is None or output == "removed":
        return None
    if output == "boxes":
        return "█" * len(value)
    return after_text(value, entity, style, options, label_number)


def _redactions(text: str, locus: str, spans: list[dict[str, Any]], output: str,
                options: StyleOptions) -> list[dict[str, Any]]:
    """Review of PR #9: what the writer redacts in this section, as the writer merges it
    (redact.merge_spans): kept detections are ignored, so a redacted one inside a kept one
    is still redacted; overlapping redacted ones become their union, written with the
    strictest style. Each lists the detections it covers."""
    if output == "removed":
        return []
    merged = merge_spans({"locus": locus, "locus_start": s["start"], "locus_end": s["end"],
                          "entity": s["entity"], "decision": s["decision"], "style": s["style"],
                          "label_number": s["label_number"]} for s in spans)
    return [{"start": m.start, "end": m.end, "entity": m.entity,
             "after": _written(text[m.start:m.end], m.entity, m.style, output, options,
                               m.number),
             "occurrence_ids": [s["occurrence_id"] for s in spans
                                if s["start"] < m.end and m.start < s["end"]
                                and s["decision"] == "redact"]}
            for m in merged]


def file_detections(store: Store, scan: dict[str, Any], file: dict[str, Any],
                    style: str | None) -> dict[str, list[dict[str, Any]]]:
    """Locus -> the file's detections there: offsets, type, what found it, score, decision
    as Preview resolves it, and the style the redaction job writes it in (web W34). No value.
    Shared with the page view (web W40)."""
    config = scan["config"]
    default_style = style or config.get("style") or "label"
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
            "style": effective_style(row["decision"], row["style"], entity, config, default_style),
            "reason": row["reason"], "label_number": row["label_number"],
            "where": place_of(row["locus"]).where,  # web W15: the server names places
        })
    return by_locus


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
    # Only text the scan read: a section read differently now (OCR at scan time, none
    # here) is left out, and its detections are listed as not placed.
    texts = scanned_texts(storage, file, texts)
    if sum(len(t) for t in texts.values()) > MAX_VIEW_CHARS:
        return _unavailable(file, "document_too_long_to_view")

    options = style_options(scan["config"].get("style_options"))
    by_locus = file_detections(store, scan, file, style)
    sections, unplaced = [], []
    for locus, text in texts.items():
        found = by_locus.pop(locus, [])
        output = section_output(file["extension"], locus)
        # A detection whose place is not in the text read now is listed, never dropped.
        unplaced += [dict(s, locus=locus) for s in found if s["end"] > len(text)]
        spans = sorted((s for s in found if s["end"] <= len(text)),
                       key=lambda s: (s["start"], -s["end"]))
        for span in spans:  # web W34; the value is shaped first and never kept
            span["after"] = _written(text[span["start"]:span["end"]], span["entity"],
                                     span["style"], output, options, span["label_number"])
        sections.append({"locus": locus, "where": place_of(locus).where,
                         "text": text if original else shape_text(text),
                         "spans": spans, "output": output,
                         "redactions": _redactions(text, locus, spans, output, options)})
        for span in spans:
            span.pop("label_number")
    unplaced += [dict(s, locus=locus) for locus, spans in by_locus.items() for s in spans]
    for span in unplaced:
        span.pop("label_number", None)
        span["after"] = None
    log.info("document viewed", extra={"scan_id": scan["id"], "original": original})
    return {"file_id": file["id"], "name": file["display_name"], "original": original,
            "sections": sections, "unplaced": unplaced, "unavailable_reason": None}
