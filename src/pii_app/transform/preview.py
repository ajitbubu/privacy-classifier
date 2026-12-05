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
from collections import Counter, OrderedDict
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
    if extension == ".docx" and locus.startswith("docx/media/"):
        return "removed"  # web W124: the copy drops every picture
    return "text"


# web W15: where a finding is in its file, in words both Preview and the detection viewer use.
# A place is a position (page, message part, slide, block of rows), never a name from inside
# the file: JSON, YAML and XML keys, sheet names and member names stay out of it. Tables, JSON
# Lines and COBOL records are grouped in blocks of PLACE_ROWS, so a long file has a few places.
PLACE_ROWS = 1000


class Place:
    """key: the place's id within its file (what ?place= sends back); label: its name;
    where: the finding's own position inside it; order: document order within the file."""

    def __init__(self, key: str, label: str, where: str, order: tuple[Any, ...]):
        self.key, self.label, self.where, self.order = key, label, where, order


def _block(n: int) -> tuple[int, str]:
    start = (n - 1) // PLACE_ROWS * PLACE_ROWS + 1
    return start, f"{start:,}–{start + PLACE_ROWS - 1:,}"


def _message(kind: str, parts: list[str]) -> Place | None:
    """eml/... and msg/...: headers, body N, attachment N (with the place inside it)."""
    if parts == ["headers"]:
        return Place(f"{kind}/headers", "Email headers", "Email headers", (0,))
    if len(parts) == 2 and parts[0] == "body" and parts[1].isdigit():
        n = int(parts[1])
        return Place(f"{kind}/body/{n}", f"Email body {n}", f"Email body {n}", (1, n))
    if len(parts) >= 2 and parts[0] == "attachment" and parts[1].isdigit():
        n = int(parts[1])
        inner = _place(parts[2:]) if len(parts) > 2 else None
        return Place(f"{kind}/attachment/{n}", f"Attachment {n}",
                     f"Attachment {n}" + (f" · {inner.where}" if inner else ""), (2, n))
    return None


# web W126: a .doc's stories (extract/doc.py STORIES) as places, in their order in the file
DOC_STORIES = {"body": "Body", "footnotes": "Footnotes", "headers": "Headers and footers",
               "comments": "Comments", "endnotes": "Endnotes", "textboxes": "Text boxes",
               "header_textboxes": "Header text boxes"}


def _place(parts: list[str]) -> Place:
    kind, rest = (parts[0], parts[1:]) if parts else ("", [])
    digits = [int(p) for p in rest if p.isdigit()]
    if kind == "zip" and rest and rest[0].isdigit():
        n, inner = int(rest[0]), _place(rest[1:])
        return Place(f"zip/{n}/{inner.key}", f"Member {n} · {inner.label}",
                     f"Member {n} · {inner.where}", (n, *inner.order))
    if kind in ("eml", "msg") and (message := _message(kind, rest)):
        return message
    if kind in ("pdf", "image", "dicom") and len(rest) >= 2 and rest[0] in ("page", "frame") and rest[1].isdigit():
        n = int(rest[1])
        part = ("read from the picture" if kind in ("image", "dicom")
                else "form fields" if rest[2:] == ["form"] else "page text")
        return Place(f"page/{n}", f"Page {n}", f"Page {n} · {part}", (n,))
    if kind in ("docx", "pptx") and len(rest) == 2 and rest[0] == "media" and rest[1].isdigit():
        n = int(rest[1])  # web W124
        # after the text (a deck's slides too), before other parts
        return Place(f"picture/{n}", f"Picture {n}", f"Picture {n} · read from the picture", (10**9, n))
    if kind in ("pptx", "ppt") and len(rest) >= 2 and rest[0] == "slide" and rest[1].isdigit():
        n = int(rest[1])  # web W127: a .ppt's slides as a .pptx's, its comments too
        part = " · notes" if "notes" in rest else " · comments" if "comments" in rest else ""
        return Place(f"slide/{n}", f"Slide {n}", f"Slide {n}{part}", (n,))
    if kind == "ppt" and rest[:1] == ["footers"]:  # web W127: the whole deck's footers, after its slides
        return Place("footers", "Footers", "Footers", (10**9 - 1,))
    if kind in ("pptx", "ppt") and len(rest) >= 2 and rest[0] in ("master", "layout") and rest[1].isdigit():
        n = int(rest[1])  # web W128: a master's own text, once, after the slides and footers
        name = "Slide master" if rest[0] == "master" else "Layout"
        return Place(f"{rest[0]}/{n}", f"{name} {n}", f"{name} {n}", (10**9 - 1, 1 if rest[0] == "master" else 2, n))
    if kind in ("pptx", "ppt") and rest[:1] in (["notes_master"], ["handout_master"]):
        name = "Notes master" if rest[0] == "notes_master" else "Handout master"
        return Place(rest[0], name, name, (10**9 - 1, 3 if rest[0] == "notes_master" else 4))
    if kind in ("xlsx", "xls") and len(rest) == 4 and rest[0] == "sheet" and rest[2] == "row" \
            and rest[1].isdigit() and rest[3].isdigit():
        sheet, row = int(rest[1]), int(rest[3])
        start, span = _block(row)
        return Place(f"sheet/{sheet}/rows/{start}", f"Sheet {sheet} · Rows {span}",
                     f"Sheet {sheet} · Row {row:,}", (sheet, start))
    if len(rest) == 2 and rest[0] == "row" and rest[1].isdigit():  # CSV, Parquet
        start, span = _block(int(rest[1]))
        return Place(f"rows/{start}", f"Rows {span}", f"Row {int(rest[1]):,}", (start,))
    if kind in ("jsonl", "cobol", "avro") and digits:  # avro/<record>/<field>...
        n = digits[0]
        start, span = _block(n)
        noun = "Line" if kind == "jsonl" else "Record"
        return Place(f"{noun.lower()}s/{start}", f"{noun}s {span}", f"{noun} {n:,}", (start,))
    if kind == "doc" and rest and rest[0] in DOC_STORIES:  # web W126: a Word 97-2003 story
        label = DOC_STORIES[rest[0]]
        return Place(f"doc/{rest[0]}", label, label, (list(DOC_STORIES).index(rest[0]),))
    if kind == "docx" and rest[:1] == ["section"] and len(rest) >= 3 and rest[1].isdigit():
        n, part = int(rest[1]) + 1, rest[2].replace("_", " ")
        label = f"Section {n} · {part}"
        return Place(f"section/{n}/{rest[2]}", label, label, (1, n, rest[2]))
    named = {"docx": "Body", "json": "Fields", "yaml": "Fields", "xml": "Fields",
             "text": "Text", "txt": "Text", "log": "Log", "html": "Page text", "rtf": "Text",
             "svg": "Drawing text", "dicom": "Header"}  # web W123, W125
    if kind in named:
        return Place(kind if kind != "txt" else "text", named[kind], named[kind], (0,))
    return Place("other", "Other parts", "Other parts", (float("inf"),))  # last in its file


def place_of(locus: str) -> Place:
    """web W15: the place of a finding at this locus (see Place)."""
    return _place(_locus(locus).split("/"))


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


def _after(value: str, r: Any, effective: str | None, output: str, options: StyleOptions) -> str | None:
    # web W36: a PDF copy draws a black box whatever the style, and leaves its form fields
    # out, so After shows that, not the style's output.
    return (None if output == "removed" else
            after_text(value, r["entity"], effective if output == "text" or effective is None
                       else "blackout", options, r["label_number"]))


def _rows(rows: list[Any], sources: dict[str, Any], files: dict[str, Any], partly: set[str], style: str,
          options: StyleOptions, config: dict[str, Any], compare: str | None = None) -> list[dict[str, Any]]:
    out_rows = []
    for r in rows:
        source = sources[r["scan_file_id"]]
        place = place_of(r["locus"])  # web W15
        effective = effective_style(r["decision"], r["style"], r["entity"], config, style)
        # web W15: the same finding with another default style; a per-type or per-finding
        # style, or Keep, comes out the same in both.
        compared = (effective_style(r["decision"], r["style"], r["entity"], config, compare)
                    if compare is not None else None)
        output = section_output(files[r["scan_file_id"]]["extension"], _locus(r["locus"]))
        masked = after = after_compare = None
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
                after = _after(value, r, effective, output, options)
                if compare is not None:
                    after_compare = _after(value, r, compared, output, options)
                del value
        out_rows.append({
            "occurrence_id": r["occurrence_id"], "file_id": r["scan_file_id"],
            "file_name": files[r["scan_file_id"]]["display_name"],
            "place": place.label, "place_key": place.key, "where": place.where,
            "entity": r["entity"], "type_name": DATA_TYPES.get(r["entity"], ("", r["entity"]))[1],
            "masked": masked, "after": after, "unavailable_reason": unavailable, "output": output,
            **({"after_compare": after_compare, "style_compare": compared} if compare is not None else {}),
            "decision": r["decision"], "style": effective, "reason": r["reason"],
            "provenance": r["provenance"],
            "partly_redacted": r["occurrence_id"] in partly,
        })
    return out_rows


# Formats Preview can read values from (source_texts, pdf_texts); the rest say why not.
SOURCE_MAP_TYPES = frozenset({".txt", ".md", ".log", ".eml", ".xlsx", ".docx", ".json", ".csv", ".pdf"})
MAX_FIRST = 10


class PreviewInputError(ValueError):
    """web W15: a file, place or first= the scan doesn't have (the API's 422)."""


def file_unavailable(scan: dict[str, Any], file: dict[str, Any]) -> str | None:
    """web W15: why a file's values can't be shown, known without reading it (a file that
    fails when read is found out only then: source_unavailable)."""
    if scan["files_state"] != "present":
        return "files_deleted"
    if file["size_bytes"] > LARGE_PREVIEW_BYTES:
        return None if file["extension"] in LARGE_PREVIEW_TYPES else "file_too_large_to_preview"
    return None if file["extension"] in SOURCE_MAP_TYPES else "format_not_previewable"


def _natural(locus: str) -> tuple[tuple[int, int | str], ...]:
    """A locus in document order: page 2 before page 10 (the store sorts loci as text)."""
    return tuple((0, int(p)) if p.isdigit() else (1, p) for p in _locus(locus).split("/"))


def _places(resolved: list[Any], files: dict[str, Any], scan: dict[str, Any]) -> list[dict[str, Any]]:
    """web W15: per file, its places in document order with their counts."""
    from .redaction_service import refusal  # the redaction run's own rule

    out: dict[str, dict[str, Any]] = {
        f["id"]: {"file_id": f["id"], "name": f["display_name"],
                  "unavailable_reason": file_unavailable(scan, f),
                  # why the approval will not give this file a redacted copy, if it won't
                  "not_redacted_reason": ("files_deleted" if scan["files_state"] != "present"
                                          else refusal(f)),
                  # Review of PR #57: a partly scanned email passes that rule, and the run reads
                  # it to see whether its copy would keep an unscanned attachment (refused if so);
                  # Preview does not parse it here, so it says the check is still to come.
                  "checked_on_redaction": (f["coverage"] != "scanned" and scan["files_state"] == "present"
                                           and refusal(f) is None),
                  "places": {}}
        for f in files.values()}
    for r in resolved:
        place = place_of(r["locus"])
        entry = out[r["scan_file_id"]]["places"].setdefault(place.key, {
            "key": place.key, "label": place.label, "order": place.order,
            "count": 0, "redact": 0, "keep": 0})
        entry["count"] += 1
        entry[r["decision"]] += 1
    for f in out.values():
        f["places"] = [{k: v for k, v in p.items() if k != "order"}
                       for p in sorted(f["places"].values(), key=lambda p: (p["order"], p["key"]))]
    return [f for f in out.values() if f["places"]]


def _select(resolved: list[Any], files: dict[str, Any], file: str | None, place: str | None,
            first: int | None) -> list[Any]:
    """web W15: the findings a page is cut from: all of them in the store's order, or one
    file's, or one place's, or the first `first` of every place, in document order."""
    if file is None and place is None and first is None:
        return resolved
    if file is not None and file not in files:
        raise PreviewInputError("unknown_file")
    if place is not None and file is None:
        raise PreviewInputError("place_needs_file")
    rank = {file_id: index for index, file_id in enumerate(files)}
    picked = []
    for r in resolved:
        if file is not None and r["scan_file_id"] != file:
            continue
        p = place_of(r["locus"])
        if place is not None and p.key != place:
            continue
        picked.append(((rank[r["scan_file_id"]], p.order, p.key, _natural(r["locus"]),
                        r["locus_start"]), r))
    if place is not None and not picked:
        raise PreviewInputError("unknown_place")
    picked.sort(key=lambda item: item[0])
    if first is None:
        return [r for _key, r in picked]
    out, seen = [], Counter[tuple[str, str]]()
    for key, r in picked:
        group = (r["scan_file_id"], key[2])
        if seen[group] < first:
            seen[group] += 1
            out.append(r)
    return out


def build_preview(store: Store, storage: EncryptedStorage, scan_id: str, page: int,
                  style: str, limits: PreviewLimits | None = None, *, file: str | None = None,
                  place: str | None = None, first: int | None = None,
                  compare: str | None = None) -> dict[str, Any]:
    if style not in STYLES or (compare is not None and compare not in STYLES):
        raise ValueError("unknown_style")
    if first is not None and not 1 <= first <= MAX_FIRST:
        raise PreviewInputError("first_out_of_range")
    hashes, resolved = store.preview_state(scan_id, style)
    scan = store.get_scan(scan_id)
    if scan is None:  # callers look the scan up first
        raise StoreError("scan_not_found")
    files = {f["id"]: f for f in store.list_scan_files(scan_id)}
    partly = partly_redacted(resolved)  # per file and locus inside, in O(n log n)

    selected = _select(resolved, files, file, place, first)
    rows = selected[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
    with ExitStack() as stack:
        sources = _sources(storage, scan, files, rows, stack, limits or PreviewLimits())
        out_rows = _rows(rows, sources, files, partly, style,
                         style_options(scan["config"].get("style_options")), scan["config"], compare)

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
        # web W15: the style shown beside it for comparison; never part of `hashes`.
        "compare": compare,
        # web W15: how many findings the pages are cut from (all, a file's, a place's, or the
        # first of every place), and each file's places.
        "rows_total": len(selected), "places": _places(resolved, files, scan),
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
