"""Masked previews for Redaction Preview (ui eng D4, D13, D24; ui design 3C).

Computed on request, never stored. The page's findings are grouped by file;
each file is decrypted and mapped once (ui eng D13); only masked strings leave this
module. Values come from the same source maps the redaction writers use. The
untrusted parsing (source maps, large-file indexes) runs in an isolated child
with the file time and memory limits (ui eng D7), never in the API process; a
child that fails, dies or runs out of time marks that file "source_unavailable".
Other types return masked=None with a reason, and the UI shows the type label.

Before column (web K1, superseding ui eng D4's partial reveal): the value's shape,
every character masked, separators kept (audit/shape.py), the same as the Redacted Log.
No character of a value leaves this module; the After column is the style's output.
"""

import bisect
import csv
import hmac
import io
import itertools
import logging
import multiprocessing
import threading
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import ExitStack
from typing import Any

from ..audit.shape import shape, shape_text
from ..extract.core import (
    MAX_BYTES,
    _decode_text,
    _decoded_blocks,
    _text_lines,
    csv_dialect,
    extract,
    table_segments,
)
from ..extract.isolation import run_isolated, set_memory_limit
from ..policy.catalog import DATA_TYPES
from ..schema import ScanError
from ..store.storage import EncryptedStorage, ObjectAccess, StorageError, segment_digest
from ..store.store import NEEDS_REVIEW, Store, StoreError, effective_style
from .redact import (
    STYLES,
    VAULT_STYLES,
    StyleOptions,
    _canonical_text_locus,
    _row_cells,
    mask,
    partly_redacted,
    style_options,
)

log = logging.getLogger(__name__)

PAGE_SIZE = 25
# web K1: styles whose Preview output can be built from the shape alone.
SHAPE_STYLES = frozenset({"blackout", "asterisks", "label", "partial", "tokenize"})
# gap T26c: what Preview shows in place of a vault token.
PREVIEW_TOKEN = "tok_…"


def source_texts(data: bytes, extension: str) -> dict[str, str] | None:
    """Locus -> text, matching the scan's segments, for formats with a source
    map. None for formats without one."""
    if extension in (".txt", ".md"):  # gap T42
        return {"text": _decode_text(data)}
    if extension == ".log":
        return {"log": _decode_text(data)}
    if extension == ".eml":
        return _eml_texts(data)
    if extension in (".xlsx", ".docx"):
        from .redact import RedactionError, _docx_segments, _xlsx_segments

        try:
            return (_xlsx_segments if extension == ".xlsx" else _docx_segments)(data)
        except RedactionError:
            return None
    if extension == ".json":
        from ..extract.structured import StructureError, json_segments

        try:
            return {spec["path"]: spec["text"] for spec in json_segments(_decode_text(data))}
        except StructureError:
            return None
    if extension == ".csv":
        text = _decode_text(data)
        rows = csv.reader(io.StringIO(text, newline=""), csv_dialect(text))
        return {spec["path"]: spec["text"] for spec in table_segments(rows, "csv")}
    return None


def _eml_texts(data: bytes) -> dict[str, str] | None:
    """Email loci: eml/headers, eml/body/<n>, eml/attachment/<n>/<inner locus>."""
    from ..extract.structured import StructureError, eml_header_lines, eml_message, eml_walk
    from .redact import _eml_attachment_ext, _eml_headers_text

    try:
        message = eml_message(data)
    except StructureError:
        return None
    texts = {"eml/headers": _eml_headers_text(eml_header_lines(message))[0]}
    body = attachment = 0
    for kind, _part, value in eml_walk(message):
        if kind in ("text", "html"):
            body += 1
            texts[f"eml/body/{body}"] = value
        elif kind == "attachment":
            attachment += 1
            ext = _eml_attachment_ext(value[0])
            inner = None
            if ext != ".eml" and value[1]:
                try:
                    inner = source_texts(value[1], ext)
                except ScanError:
                    inner = None
            for locus, text in (inner or {}).items():
                texts[f"eml/attachment/{attachment}/{locus}"] = text
    return texts


def section_output(extension: str, locus: str) -> str:
    """web W34, W36: how a redacted copy writes a value at this locus. "text": the style's
    output. A PDF copy is page images (transform/redact_pdf.py): "boxes", a black box
    whatever the style; its form fields are not drawn at all, "removed"."""
    if extension == ".pdf":
        return "removed" if locus.endswith("/form") else "boxes"
    return "text"


def pdf_texts(data: bytes) -> dict[str, str]:
    """web W36: a PDF's page text and form fields as the scan read them (no OCR: a page the
    scan read with OCR has no text here, and its findings say the source is unavailable)."""
    return {s.anchor.path: s.text for s in extract(data, "file.pdf", ocr=False).segments}


def scanned_texts(storage: EncryptedStorage, file: dict[str, Any],
                  texts: dict[str, str]) -> dict[str, str]:
    """Review of PR #9: only the texts that are the text the scan read. A file whose
    segments the scan recorded keyed digests of (PDFs, images: scan_files.segment_digests)
    keeps a locus only when its digest matches: read again without OCR, a page the scan
    read with OCR (or with forced OCR) gives other text under the same locus, and the
    scan's offsets would land on the wrong words. A file from before digests keeps all."""
    digests = file.get("segment_digests")
    if digests is None:
        return texts
    try:
        check_key = storage.access(file["storage_key"]).segment_check_key()
    except StorageError:
        return {}
    return {locus: text for locus, text in texts.items()
            if (recorded := digests.get(locus)) is not None
            and hmac.compare_digest(recorded, segment_digest(check_key, locus, text))}


def _locus(locus: str) -> str:
    return _canonical_text_locus(locus)


class _Mapped:
    """Values from a whole-file source map (files up to MAX_BYTES)."""

    def __init__(self, texts: dict[str, str]):
        self.texts = texts

    def value(self, locus: str, start: int, end: int) -> str | None:
        text = self.texts.get(locus)
        return None if text is None or end > len(text) else text[start:end]


# --- large files (Wave 3, ui T11 step 4c) ------------------------------------------------
#
# Over MAX_BYTES a file isn't decrypted and mapped whole. One pass builds an
# index of checkpoints, offsets only and never values: for TXT/LOG, character
# offset -> byte offset; for CSV, row number -> byte offset where the row
# starts, plus the dialect and header row the scan used. A value is then read
# by seeking to the nearest checkpoint and decoding forward. Indexes are kept in
# memory per stored object (its key never changes content) and rebuilt after
# a restart.

LARGE_PREVIEW_BYTES = MAX_BYTES
INDEX_EVERY_CHARS = 1_000_000
INDEX_EVERY_ROWS = 2_000
LARGE_PREVIEW_TYPES = {".txt": "text", ".md": "text", ".log": "log", ".csv": "csv"}
_CACHE_SIZE = PAGE_SIZE  # a page's files at most, so a page never evicts itself
_cache: OrderedDict[tuple[str, str | None], Any] = OrderedDict()  # (storage key, kind) -> child result
_cache_lock = threading.Lock()
_BOM = "\ufeff".encode()


def _bom_length(reader: Any) -> int:
    head = b""
    while len(head) < 3 and (piece := reader.read(3 - len(head))):
        head += piece
    reader.seek(0)
    return len(_BOM) if head == _BOM else 0


def text_index(reader: Any) -> dict[str, Any]:
    """Checkpoints (character offset, byte offset), one per INDEX_EVERY_CHARS."""
    bom = _bom_length(reader)
    points, chars, size = [(0, bom)], 0, bom
    for block in _decoded_blocks(reader):
        chars += len(block)
        size += len(block.encode("utf-8"))  # exact: the text decoded strictly
        if chars - points[-1][0] >= INDEX_EVERY_CHARS:
            points.append((chars, size))
    return {"kind": "text", "points": points, "chars": chars}


def csv_index(reader: Any) -> dict[str, Any]:
    """Checkpoints (row number, byte offset of the row), one per INDEX_EVERY_ROWS,
    with the dialect sniffed as extraction does and the header row."""
    bom = _bom_length(reader)
    blocks = _decoded_blocks(reader)
    head = ""
    for piece in blocks:
        head += piece
        if len(head) >= 4096:
            break
    dialect = csv_dialect(head)
    consumed = bom

    def lines() -> Iterator[str]:
        nonlocal consumed
        for line in _text_lines(itertools.chain([head], blocks)):
            consumed += len(line.encode("utf-8"))
            yield line

    points, header_number, header_row = [(1, bom)], None, None
    for number, row in enumerate(csv.reader(lines(), dialect), start=1):
        if header_row is None and any(value.strip() for value in row):
            header_number, header_row = number, row
        if number % INDEX_EVERY_ROWS == 0:
            points.append((number + 1, consumed))  # the reader pulled this row's lines only
    # Format parameters, not the sniffed class: the index is built in a child
    # process and must pickle.
    params = {name: getattr(dialect, name) for name in (
        "delimiter", "quotechar", "escapechar", "doublequote", "skipinitialspace",
        "lineterminator", "quoting")}
    return {"kind": "csv", "points": points, "dialect": params,
            "header_number": header_number, "header_row": header_row}


def text_value(reader: Any, index: dict[str, Any], start: int, end: int) -> str | None:
    if end > index["chars"]:
        return None
    char, offset = index["points"][bisect.bisect_right(index["points"], (start, float("inf"))) - 1]
    reader.seek(offset)
    held = ""
    for block in _decoded_blocks(reader, encoding="utf-8-sig" if offset == 0 else "utf-8"):
        held += block
        if len(held) >= end - char:
            break
    return held[start - char:end - char] if len(held) >= end - char else None


def csv_row_text(reader: Any, index: dict[str, Any], number: int) -> str | None:
    """The scan's segment text for row `number` (None for rows without one)."""
    header_number = index["header_number"]
    if header_number is None or number < header_number:
        return None
    row_start, offset = index["points"][bisect.bisect_right(index["points"],
                                                            (number, float("inf"))) - 1]
    reader.seek(offset)
    blocks = _decoded_blocks(reader, encoding="utf-8-sig" if offset == 0 else "utf-8")
    for current, row in enumerate(csv.reader(_text_lines(blocks), **index["dialect"]),
                                  start=row_start):
        if current == number:
            if number == header_number:
                return _row_cells([row])[1][0]
            return _row_cells([index["header_row"], row])[2][0]
    return None


def _preview_child(conn: Any, source: ObjectAccess, extension: str, kind: str | None,
                   memory_mb: int) -> None:
    """Child process: the untrusted part of a preview, with access to this one
    object only (not the storage master key). kind None: the source map
    of a whole file (source_texts); "text"/"log"/"csv": a large file's index."""
    set_memory_limit(memory_mb)
    try:
        if kind is None:
            conn.send(("ok", source_texts(source.read_all(), extension)))
        elif kind == "pdf":  # web W36: Preview only; span_values (tokens) never asks for it
            conn.send(("ok", pdf_texts(source.read_all())))
        else:
            with source.open_reader() as reader:
                conn.send(("ok", (csv_index if kind == "csv" else text_index)(reader)))
    except (StorageError, ScanError):
        conn.send(("failed", "source_unavailable"))
    except MemoryError:
        conn.send(("failed", "source_unavailable"))


PREVIEW_CHILD = _preview_child  # tests replace it
PREVIEW_POLL_SECONDS = 0.05


class PreviewLimits:
    """Time and memory for one preview child (the per-file limits by default)."""

    def __init__(self, timeout_s: float = 300, memory_mb: int = 2048):
        self.timeout_s, self.memory_mb = timeout_s, memory_mb


def _parsed(storage: EncryptedStorage, file: dict[str, Any], kind: str | None,
            limits: PreviewLimits) -> tuple[bool, Any]:
    """(ok, result) of the child for this file, cached by storage key. ok is False
    when the child failed, died or ran out of time; a result of None means the
    format has no source map."""
    key = (file["storage_key"], kind)
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return True, _cache[key]
    try:
        status, payload = run_isolated(
            multiprocessing.get_context("spawn"), PREVIEW_CHILD,
            (storage.access(file["storage_key"]), file["extension"], kind, limits.memory_mb),
            limits.timeout_s, PREVIEW_POLL_SECONDS)
    except StorageError as exc:
        status, payload = "failed", exc.code
    if status != "ok":
        log.info("preview source failed", extra={"code": str(payload)})
        return False, None
    with _cache_lock:
        _cache[key] = payload
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)
    return True, payload


class _Large:
    """Values from a large TXT/LOG/CSV file through its index (built in a child)."""

    def __init__(self, storage: EncryptedStorage, file: dict[str, Any], stack: ExitStack, index: dict[str, Any]):
        self.kind = LARGE_PREVIEW_TYPES[file["extension"]]
        self.reader = stack.enter_context(storage.open_reader(file["storage_key"]))
        self.index = index
        self._rows: dict[str, str | None] = {}

    def value(self, locus: str, start: int, end: int) -> str | None:
        if self.kind == "csv":
            if not locus.startswith("csv/row/") or not locus[8:].isdigit():
                return None
            if locus not in self._rows:
                self._rows[locus] = csv_row_text(self.reader, self.index, int(locus[8:]))
            text = self._rows[locus]
            return None if text is None or end > len(text) else text[start:end]
        if locus != self.kind:
            return None
        return text_value(self.reader, self.index, start, end)


def span_values(storage: EncryptedStorage, file: dict[str, Any], spans: list[Any],
                limits: PreviewLimits) -> list[str | None]:
    """gap T26c: the source text at each span (canonical locus and offsets), read through
    the same isolated child as Preview, so the parent never parses the file itself. None
    where a value cannot be read."""
    large = file["size_bytes"] > LARGE_PREVIEW_BYTES
    if large and file["extension"] not in LARGE_PREVIEW_TYPES:
        return [None] * len(spans)
    ok, parsed = _parsed(storage, file, LARGE_PREVIEW_TYPES[file["extension"]] if large else None,
                         limits)
    if not ok or parsed is None:
        return [None] * len(spans)
    with ExitStack() as stack:
        try:
            source = _Large(storage, file, stack, parsed) if large else _Mapped(parsed)
            return [source.value(_locus(s.locus), s.start, s.end) for s in spans]
        except (StorageError, ScanError, csv.Error):
            return [None] * len(spans)


def _sources(storage: EncryptedStorage, scan: dict[str, Any], files: dict[str, Any], rows: list[Any],
             stack: ExitStack, limits: PreviewLimits) -> dict[str, Any]:
    """File id -> a value source, or the reason values can't be shown."""
    sources: dict[str, object] = {}
    for file_id in dict.fromkeys(r["scan_file_id"] for r in rows):
        file = files[file_id]
        if scan["files_state"] != "present":
            sources[file_id] = "files_deleted"
            continue
        large = file["size_bytes"] > LARGE_PREVIEW_BYTES
        if large and file["extension"] not in LARGE_PREVIEW_TYPES:
            sources[file_id] = "file_too_large_to_preview"
            continue
        kind = (LARGE_PREVIEW_TYPES[file["extension"]] if large
                else "pdf" if file["extension"] == ".pdf" else None)
        ok, parsed = _parsed(storage, file, kind, limits)
        if not ok:
            sources[file_id] = "source_unavailable"
            continue
        if large:
            try:
                sources[file_id] = _Large(storage, file, stack, parsed)
            except StorageError:
                sources[file_id] = "source_unavailable"
            continue
        sources[file_id] = (_Mapped(scanned_texts(storage, file, parsed)) if parsed is not None
                            else "format_not_previewable")
    return sources


def after_text(value: str, entity: str, effective: str | None, options: StyleOptions,
               label_number: int | None) -> str | None:
    """What a redacted copy writes for a value, as shown before approval (web K1): built
    from the value's shape, so no character of the value reaches the page. Styles whose
    output comes from the value itself (hash, pseudonymize, generalize) show their label.
    gap T26c: a token is made only when the copy is written, never for a preview.
    None for a finding that is kept."""
    if effective is None:
        return None
    # The whole value's shape, one character for one, so a length-dependent style writes
    # as many characters as the copy will (the display shape stops at 64; review of PR #9).
    # A secret keeps its fixed shape: its length is never shown (web K1).
    shaped = shape(value, entity) if entity == "SECRET" else shape_text(value)
    return mask(shaped, entity, effective if effective in SHAPE_STYLES else "label",
                options, label_number, b"", PREVIEW_TOKEN if effective in VAULT_STYLES else "")


def _rows(rows: list[Any], sources: dict[str, Any], files: dict[str, Any], partly: set[str], style: str,
          options: StyleOptions, config: dict[str, Any]) -> list[dict[str, Any]]:
    out_rows = []
    for r in rows:
        source = sources[r["scan_file_id"]]
        effective = effective_style(r["decision"], r["style"], r["entity"], config, style)
        output = section_output(files[r["scan_file_id"]]["extension"], _locus(r["locus"]))
        masked = after = None
        unavailable = source if isinstance(source, str) else None
        if unavailable is None:
            try:
                value = source.value(_locus(r["locus"]), r["locus_start"], r["locus_end"])
            except (StorageError, ScanError, csv.Error):
                value = None
            if value is None:
                unavailable = "source_unavailable"
            else:
                masked = shape(value, r["entity"])  # web K1
                # web W36: a PDF copy draws a black box whatever the style, and leaves its
                # form fields out, so After shows that, not the style's output.
                after = (None if output == "removed" else
                         after_text(value, r["entity"], effective if output == "text" or effective is None
                                    else "blackout", options, r["label_number"]))
                del value
        out_rows.append({
            "occurrence_id": r["occurrence_id"], "file_id": r["scan_file_id"],
            "file_name": files[r["scan_file_id"]]["display_name"],
            "entity": r["entity"], "type_name": DATA_TYPES.get(r["entity"], ("", r["entity"]))[1],
            "masked": masked, "after": after, "unavailable_reason": unavailable, "output": output,
            "decision": r["decision"], "style": effective, "reason": r["reason"],
            "provenance": r["provenance"],
            "partly_redacted": r["occurrence_id"] in partly,
        })
    return out_rows


def build_preview(store: Store, storage: EncryptedStorage, scan_id: str, page: int,
                  style: str, limits: PreviewLimits | None = None) -> dict[str, Any]:
    if style not in STYLES:
        raise ValueError("unknown_style")
    hashes, resolved = store.preview_state(scan_id, style)
    scan = store.get_scan(scan_id)
    if scan is None:  # callers look the scan up first
        raise StoreError("scan_not_found")
    files = {f["id"]: f for f in store.list_scan_files(scan_id)}
    partly = partly_redacted(resolved)  # per file and locus inside, in O(n log n)

    rows = resolved[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
    with ExitStack() as stack:
        sources = _sources(storage, scan, files, rows, stack, limits or PreviewLimits())
        out_rows = _rows(rows, sources, files, partly, style,
                         style_options(scan["config"].get("style_options")), scan["config"])

    types: dict[str, dict[str, Any]] = {}
    for r in resolved:
        entry = types.setdefault(r["entity"], {
            "entity": r["entity"], "type_name": DATA_TYPES.get(r["entity"], ("", r["entity"]))[1],
            "count": 0, "redact": 0, "keep": 0})
        entry["count"] += 1
        entry[r["decision"]] += 1
    rules = {d["entity"]: d for d in store.type_decisions(scan_id)}
    for entity, entry in types.items():
        rule = rules.get(entity)
        entry["rule"] = None if rule is None else {
            "decision": rule["decision"], "style": rule["style"], "reason": rule["reason"]}

    log.info("preview viewed", extra={"scan_id": scan_id, "page": page, "rows": len(out_rows)})
    return {
        "page": page, "page_size": PAGE_SIZE, "total": len(resolved), "style": style,
        "hashes": hashes,
        "totals": {"redact": sum(r["decision"] == "redact" for r in resolved),
                   "keep": sum(r["decision"] == "keep" for r in resolved),
                   # gap T33: kept only because they need review; part of "keep".
                   "keep_needs_review": sum(r["provenance"] == NEEDS_REVIEW for r in resolved)},
        "types": sorted(types.values(), key=lambda t: (-t["count"], t["entity"])),
        # What each redacted copy drops beyond the masks (ui eng D15, design 3B),
        # recorded at scan time; part of what the reviewer approves.
        "removals": [{"file_id": f["id"], "name": f["display_name"],
                      "items": f["removals"] or []} for f in files.values()],
        "rows": out_rows,
    }
