"""Masked previews for Redaction Preview (eng D4, D13, D24; design 3C).

Computed on request, never stored. The page's findings are grouped by file;
each file is decrypted and mapped once (D13); only masked strings leave this
module. Values come from the same TXT/CSV source maps the redaction writers use
(no full extraction of an untrusted file inside the API process); other types
return masked=None with a reason, and the UI shows the type label.

Preview mask (D4: a small, deliberate partial reveal, as in the catalog
examples "R**** S*****" and "XXXX XXXX 4821"):
  - dates, ages, card codes and expiries, coordinates, money, message
    contents: every letter and digit masked;
  - secrets: a fixed "••••••••", so even the length is hidden;
  - mostly-digit values with 8+ letters/digits: the last 4 kept;
  - everything else: the first letter of each word kept.
Separators (spaces, dots, @, dashes) are kept so the shape is recognisable.
"""

import bisect
import csv
import io
import itertools
import logging
import threading
from collections import OrderedDict
from contextlib import ExitStack

from .catalog import DATA_TYPES
from .extract import (
    MAX_BYTES,
    _decode_text,
    _decoded_blocks,
    _text_lines,
    csv_dialect,
    table_segments,
)
from .redact import PARTIAL_MIN, STYLES, _canonical_text_locus, _row_cells, mask, partly_redacted
from .schema import ScanError
from .storage import EncryptedStorage, StorageError
from .store import Store

log = logging.getLogger(__name__)

PAGE_SIZE = 25
SECRET_MASK = "•" * 8
NO_REVEAL = {
    "DATE_OF_BIRTH", "PRIVATE_DATE", "DATE_OF_ADMISSION", "DATE_OF_DISCHARGE", "AGE",
    "CHILD_AGE", "CARD_SECURITY_CODE", "CARD_EXPIRY", "PRECISE_GEOLOCATION",
    "FINANCIAL_DETAILS", "COMMUNICATION_CONTENT",
}


def preview_mask(value: str, entity: str) -> str:
    if entity == "SECRET":
        return SECRET_MASK
    if entity in NO_REVEAL:
        return "".join("*" if ch.isalnum() else ch for ch in value)
    digits = sum(ch.isdigit() for ch in value)
    letters = sum(ch.isalpha() for ch in value)
    if digits >= letters and digits + letters >= PARTIAL_MIN:
        return mask(value, entity, "partial")  # last 4 letters/digits kept
    out, word_start = [], True
    for ch in value:
        if ch.isalpha():
            out.append(ch if word_start else "*")
            word_start = False
        elif ch.isdigit():
            out.append("*")
            word_start = False
        else:
            out.append(ch)
            word_start = True
    return "".join(out)


def source_texts(data: bytes, extension: str) -> dict[str, str] | None:
    """Locus -> text, matching the scan's segments, for formats with a source
    map. None for formats without one."""
    if extension == ".txt":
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
        from .structured import StructureError, json_segments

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
    from .redact import _eml_attachment_ext, _eml_headers_text
    from .structured import StructureError, eml_header_lines, eml_message, eml_walk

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


def _locus(locus: str) -> str:
    return _canonical_text_locus(locus)


class _Mapped:
    """Values from a whole-file source map (files up to MAX_BYTES)."""

    def __init__(self, texts: dict[str, str]):
        self.texts = texts

    def value(self, locus: str, start: int, end: int) -> str | None:
        text = self.texts.get(locus)
        return None if text is None or end > len(text) else text[start:end]


# --- large files (Wave 3, T11 step 4c) ------------------------------------------------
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
LARGE_PREVIEW_TYPES = {".txt": "text", ".log": "log", ".csv": "csv"}
_CACHE_SIZE = 16
_cache: OrderedDict[str, dict] = OrderedDict()
_cache_lock = threading.Lock()
_BOM = "\ufeff".encode()


def _bom_length(reader) -> int:
    head = b""
    while len(head) < 3 and (piece := reader.read(3 - len(head))):
        head += piece
    reader.seek(0)
    return len(_BOM) if head == _BOM else 0


def text_index(reader) -> dict:
    """Checkpoints (character offset, byte offset), one per INDEX_EVERY_CHARS."""
    bom = _bom_length(reader)
    points, chars, size = [(0, bom)], 0, bom
    for block in _decoded_blocks(reader):
        chars += len(block)
        size += len(block.encode("utf-8"))  # exact: the text decoded strictly
        if chars - points[-1][0] >= INDEX_EVERY_CHARS:
            points.append((chars, size))
    return {"kind": "text", "points": points, "chars": chars}


def csv_index(reader) -> dict:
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

    def lines():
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
    return {"kind": "csv", "points": points, "dialect": dialect,
            "header_number": header_number, "header_row": header_row}


def text_value(reader, index: dict, start: int, end: int) -> str | None:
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


def csv_row_text(reader, index: dict, number: int) -> str | None:
    """The scan's segment text for row `number` (None for rows without one)."""
    header_number = index["header_number"]
    if header_number is None or number < header_number:
        return None
    row_start, offset = index["points"][bisect.bisect_right(index["points"],
                                                            (number, float("inf"))) - 1]
    reader.seek(offset)
    blocks = _decoded_blocks(reader, encoding="utf-8-sig" if offset == 0 else "utf-8")
    for current, row in enumerate(csv.reader(_text_lines(blocks), index["dialect"]),
                                  start=row_start):
        if current == number:
            if number == header_number:
                return _row_cells([row])[1][0]
            return _row_cells([index["header_row"], row])[2][0]
    return None


class _Large:
    """Values from a large TXT/LOG/CSV file through its index."""

    def __init__(self, storage: EncryptedStorage, file: dict, stack: ExitStack):
        self.kind = LARGE_PREVIEW_TYPES[file["extension"]]
        self.reader = stack.enter_context(storage.open_reader(file["storage_key"]))
        key = file["storage_key"]
        with _cache_lock:
            index = _cache.get(key)
            if index is not None:
                _cache.move_to_end(key)
        if index is None:
            index = (csv_index if self.kind == "csv" else text_index)(self.reader)
            with _cache_lock:
                _cache[key] = index
                while len(_cache) > _CACHE_SIZE:
                    _cache.popitem(last=False)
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


def _sources(storage: EncryptedStorage, scan: dict, files: dict, rows: list,
             stack: ExitStack) -> dict:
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
        try:
            if large:
                sources[file_id] = _Large(storage, file, stack)
                continue
            data = storage.read_all(file["storage_key"])
            mapped = source_texts(data, file["extension"])
            del data
        except (StorageError, ScanError):
            sources[file_id] = "source_unavailable"
            continue
        sources[file_id] = _Mapped(mapped) if mapped is not None else "format_not_previewable"
    return sources


def _rows(rows: list, sources: dict, files: dict, partly: set, style: str) -> list[dict]:
    out_rows = []
    for r in rows:
        source = sources[r["scan_file_id"]]
        effective = None if r["decision"] == "keep" else (r["style"] or style)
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
                masked = preview_mask(value, r["entity"])
                if effective is not None:
                    after = mask(value, r["entity"], effective)
                del value
        out_rows.append({
            "occurrence_id": r["occurrence_id"], "file_id": r["scan_file_id"],
            "file_name": files[r["scan_file_id"]]["display_name"],
            "entity": r["entity"], "type_name": DATA_TYPES.get(r["entity"], ("", r["entity"]))[1],
            "masked": masked, "after": after, "unavailable_reason": unavailable,
            "decision": r["decision"], "style": effective, "reason": r["reason"],
            "provenance": r["provenance"],
            "partly_redacted": r["occurrence_id"] in partly,
        })
    return out_rows


def build_preview(store: Store, storage: EncryptedStorage, scan_id: str, page: int,
                  style: str) -> dict:
    if style not in STYLES:
        raise ValueError("unknown_style")
    hashes, resolved = store.preview_state(scan_id, style)
    scan = store.get_scan(scan_id)
    files = {f["id"]: f for f in store.list_scan_files(scan_id)}
    partly = set()
    for file_id in files:
        partly |= partly_redacted([r for r in resolved if r["scan_file_id"] == file_id])

    rows = resolved[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
    with ExitStack() as stack:
        sources = _sources(storage, scan, files, rows, stack)
        out_rows = _rows(rows, sources, files, partly, style)

    types: dict[str, dict] = {}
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
                   "keep": sum(r["decision"] == "keep" for r in resolved)},
        "types": sorted(types.values(), key=lambda t: (-t["count"], t["entity"])),
        # What each redacted copy drops beyond the masks (eng D15, design 3B),
        # recorded at scan time; part of what the reviewer approves.
        "removals": [{"file_id": f["id"], "name": f["display_name"],
                      "items": f["removals"] or []} for f in files.values()],
        "rows": out_rows,
    }
