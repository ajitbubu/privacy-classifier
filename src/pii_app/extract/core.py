import csv
import datetime as dt
import io
import re
import unicodedata
import warnings
import zipfile
from collections.abc import Callable, Iterable, Iterator
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from PIL import Image
from pypdf import PdfReader

from ..schema import Anchor, Document, RecordIdentity, ScanError, Segment, Skip
from .ocr import TesseractOCR

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 30
MAX_CHARS = 300_000
MAX_PIXELS = 20_000_000
MAX_ZIP_BYTES = 40 * 1024 * 1024
MAX_CELLS = 1_000_000

# PRD U2: accepted types (a subset of the PRD's list)
ALLOWED = {
    ".txt", ".md", ".pdf", ".docx", ".csv", ".xlsx", ".png", ".jpg", ".jpeg", ".tif", ".tiff",
    ".json", ".jsonl", ".xml", ".yaml", ".yml", ".eml", ".log",
    ".parquet", ".avro", ".msg",  # need the `columnar` / `msg` extras (gap T19b)
    ".pptx", ".html", ".htm", ".rtf", ".xls", ".bmp", ".gif", ".webp",  # web W18 (PRD U2)
    ".zip",  # web W19 (PRD U7): read member by member (extract_documents, extract_stream)
    ".heic", ".heif",  # web W108: iPhone photos, scan only; need the `heic` extra
    ".svg",  # web W123: a drawing's words, scan only
    ".dcm",  # web W125: DICOM, scan only; needs the `dicom` extra
    ".doc",  # web W126 (PRD U2): Word 97-2003, scan only; needs the `doc` extra
    ".ppt",  # web W127 (PRD U2): PowerPoint 97-2003, scan only; needs the `ppt` extra
}

# Line-oriented formats that are split into overlapping chunks instead of
# failing when their text exceeds MAX_CHARS (see extract_documents).
CHUNKED = {".txt", ".md", ".log", ".jsonl"}  # gap T42: Markdown is text
CHUNK_OVERLAP = 256

STRUCTURED_NOTE = (
    "JSON/YAML/XML/JSONL: each object is scanned as 'key: value' lines; locations "
    "are path patterns with list positions as '*'. Keys that look like data are "
    "scanned and shown as {key} in locations."
)

TABLE_NOTE = (
    "CSV/XLSX: the first non-empty row is treated as column headers. Each data row "
    "is scanned as 'header: value' lines and offsets refer to that text. XLSX "
    "formulas are read as their last saved values; comments, charts, images and "
    "cell formatting are not analyzed. Numeric cells lose leading zeros and digits "
    "beyond 15 significant figures, so long identifiers stored as numbers may be missed."
)


# PRD U3: rejected with a reason; type from the extension
def validate_filename(name: str) -> str:
    if not name or len(name) > 200 or any(c in name for c in ("\x00", "/", "\\", ":")):
        raise ScanError("invalid_filename")
    # Control and format characters (bidi overrides and isolates, zero-width) make a
    # name display as something else in the UI, ZIP members and downloads.
    if any(unicodedata.category(c) in ("Cc", "Cf") for c in name):
        raise ScanError("invalid_filename")
    suffix = Path(name).suffix.lower()
    if suffix not in ALLOWED:
        raise ScanError("unsupported_file_type")
    return suffix


# Devanagari OCR models often emit ०-९ for printed 0-9 (and Hindi text may use
# them). One code point maps to one, so segment offsets are unchanged.
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def ocr_image(image: Image.Image, lang: str, engine: Any = None) -> str:
    """Run the configured OCR engine (Tesseract with ``lang`` when none is
    given). Any engine failure is a scan error, never empty text."""
    if image.width * image.height > MAX_PIXELS:
        raise ScanError("image_pixel_limit")

    engine = engine or TesseractOCR(lang)
    try:
        text = engine(image.convert("RGB"))
    except Exception as exc:
        raise ScanError("ocr_failed_or_unavailable") from exc
    return str(text).translate(_DEVANAGARI_DIGITS)


def _validate_ooxml(data: Any, kind: str, main_part: str,
                    max_expanded: int = MAX_ZIP_BYTES, embedded_ok: bool = False) -> None:
    """Zip-bomb, encryption, macro and embedded-object checks for DOCX/XLSX.
    `data` is the file's bytes or a seekable binary file object."""
    root = main_part.split("/")[0]
    try:
        with zipfile.ZipFile(io.BytesIO(data) if isinstance(data, bytes) else data) as archive:
            entries = archive.infolist()
            names = {entry.filename for entry in entries}

            if len(entries) > 1500:
                raise ScanError(f"{kind}_entry_limit")

            if sum(entry.file_size for entry in entries) > max_expanded:
                raise ScanError(f"{kind}_expanded_size_limit")

            if not {"[Content_Types].xml", main_part}.issubset(names):
                raise ScanError(f"invalid_{kind}")

            for entry in entries:
                if entry.flag_bits & 1:
                    raise ScanError(f"encrypted_{kind}_not_supported")

                if entry.file_size > max(1, entry.compress_size) * 250:
                    raise ScanError(f"{kind}_compression_ratio_limit")

                if "vbaproject" in entry.filename.lower():
                    raise ScanError("macro_content_not_supported")

                if entry.filename.startswith(f"{root}/embeddings/") and not embedded_ok:
                    raise ScanError("embedded_objects_not_supported")

    except zipfile.BadZipFile as exc:
        raise ScanError(f"invalid_{kind}") from exc


# web W16 (PRD P6): the page or frame being read now, told to whoever listens (the worker's
# isolated child, which passes it on to the worker). Nothing is reported when no one does.
PAGE_PROGRESS: ContextVar[Callable[[int, int], None] | None] = ContextVar("page_progress", default=None)


def _page_progress(number: int, total: int) -> None:
    report = PAGE_PROGRESS.get()
    if report is not None:
        report(number, total)


def plain_chars(char: str) -> list[str]:
    """The characters that count when two readings of a page are compared:
    compatibility forms unfolded ("ﬁ" -> "f", "i"), no spaces, no controls."""
    return [c for c in unicodedata.normalize("NFKC", char)
            if not c.isspace() and unicodedata.category(c) not in ("Cc", "Cf", "Cn", "Co")]


def fuller_text(pypdf_text: str, pdfium_text: str) -> str:
    """gap T65: PDFium's text for a page when pypdf's reading of it lost characters (seen:
    "+" and "-" gone from phone numbers): pypdf's characters are PDFium's with some missing,
    in the same order. Any other difference keeps pypdf's text."""
    ours = [c for char in pypdf_text for c in plain_chars(char)]
    theirs = [c for char in pdfium_text for c in plain_chars(char)]
    if len(theirs) <= len(ours):
        return pypdf_text
    remaining = iter(theirs)
    return pdfium_text.replace("\r\n", "\n") if all(c in remaining for c in ours) else pypdf_text


def _open_pdfium(source: Any) -> Any:
    """The PDF opened with PDFium, or None when PDFium can't open it (gap T65: pypdf's text
    is then kept, as before)."""
    import pypdfium2 as pdfium

    try:
        return pdfium.PdfDocument(source)
    except pdfium.PdfiumError:
        return None


def _pdfium_page_text(document: Any, index: int) -> str | None:
    """A page's text as PDFium reads it; None when PDFium can't read the page."""
    import pypdfium2 as pdfium

    try:
        page = document[index]
        try:
            textpage = page.get_textpage()
            try:
                return str(textpage.get_text_range())
            finally:
                textpage.close()
        finally:
            page.close()
    except pdfium.PdfiumError:
        return None


def pdf_pages(reader: Any, source: Any, *, ocr: bool, force_pdf_ocr: bool, ocr_lang: str,
              ocr_engine: Any) -> Iterator[tuple[int, str | None, str | None, str | None, Skip | None]]:
    """Per page: (index, text or None, method, note or None, skip or None).
    Native text first; a page without it is read with OCR, or skipped (and
    recorded) when OCR is off. `source` is the PDF's bytes or a seekable file
    object, opened for rendering only when a page needs OCR. Shared by the
    whole-file and streaming paths so both read pages the same way."""
    rendered = None
    try:
        total = len(reader.pages)
        for index, page in enumerate(reader.pages):
            _page_progress(index + 1, total)
            text = "" if force_pdf_ocr else page.extract_text() or ""
            if text.strip():
                # gap T65: the characters pypdf lost, from PDFium, which places findings
                if rendered is None:
                    rendered = _open_pdfium(source)
                if rendered is not None and (full := _pdfium_page_text(rendered, index)) is not None:
                    text = fuller_text(text, full)
                yield index, text, "pdf_native", None, None
                continue
            if not ocr:
                yield (index, None, None, f"Page {index + 1}: no native text; OCR disabled.",
                       Skip(code="page_without_text_ocr_off", locus=f"pdf/page/{index + 1}"))
                continue

            import pypdfium2 as pdfium

            if rendered is None:
                rendered = pdfium.PdfDocument(source)
            pdf_page = rendered[index]
            bitmap = None
            try:
                width, height = pdf_page.get_size()
                if width * height * 4 > MAX_PIXELS:
                    raise ScanError("pdf_render_pixel_limit")
                bitmap = pdf_page.render(scale=2)
                text = ocr_image(bitmap.to_pil(), ocr_lang, ocr_engine)
            finally:
                if bitmap is not None:
                    bitmap.close()
                pdf_page.close()
            yield (index, text, "pdf_ocr",
                   f"Page {index + 1}: OCR used; extraction may contain errors.", None)
    finally:
        if rendered is not None:
            rendered.close()


# Bump on any change to what extraction reads, so scheduled sources rescan unchanged files
# (jobs.scan_config_hash). 2: a PDF's form-field values (web W31). 3: PDFium's text for a
# page whose pypdf text lost characters (gap T65).
EXTRACTION_VERSION = 3

PDF_NOTE = ("PDF annotations other than form fields, XFA forms, attachments, metadata, and "
            "mixed-page image coverage are not comprehensively analyzed.")


# A field tree deeper than this is malformed (a /Parent chain that loops never ends): the
# file fails explicitly rather than hang (review of PR #9).
MAX_FIELD_DEPTH = 32


def _lineage(field: Any) -> Iterator[Any]:
    """The field, then each /Parent up the chain. Raises ScanError("pdf_form_invalid")
    past MAX_FIELD_DEPTH, so a loop in the chain can never spin."""
    node: Any = field
    for _ in range(MAX_FIELD_DEPTH):
        if node is None:
            return
        yield node
        parent = node.get("/Parent")
        node = parent.get_object() if parent is not None else None
    if node is not None:
        raise ScanError("pdf_form_invalid")


def _field_name(field: Any) -> str:
    """A form field's label: its tooltip (/TU) when it has one, else its full name
    (each /T up the /Parent chain, joined with dots)."""
    names: list[str] = []
    for node in _lineage(field):
        if "/TU" in node and not names:
            return str(node["/TU"]).strip()
        if "/T" in node:
            names.append(str(node["/T"]))
    return ".".join(reversed(names)).strip()


def _field_value(field: Any) -> str:
    """A text or choice field's value (on the widget or a parent; /FT and /V are
    inherited). Only text: a check box or radio button holds a name (/Yes, /Off), and a
    signature field (/Sig) a dictionary of binary data; both give nothing."""
    from pypdf.generic import ArrayObject

    chain = list(_lineage(field))
    kind = next((str(node["/FT"]) for node in chain if "/FT" in node), None)
    if kind not in ("/Tx", "/Ch"):
        return ""
    for node in chain:
        if "/V" in node:
            value = node["/V"]
            value = value.get_object() if hasattr(value, "get_object") else value
            if isinstance(value, ArrayObject):  # a list box with several choices
                return ", ".join(text for item in value if (text := _pdf_text(item)))
            return _pdf_text(value)
    return ""


def _pdf_text(value: Any) -> str:
    """A field value as text. A string pypdf could not decode (bytes outside PDFDocEncoding,
    often raw UTF-8 from a non-conformant producer) and a text stream are decoded here, never
    dropped: UTF-16 with its byte-order mark, else UTF-8, else Latin-1, which takes any byte."""
    from pypdf.generic import ByteStringObject, StreamObject, TextStringObject

    if isinstance(value, TextStringObject):
        return str(value)
    if isinstance(value, StreamObject):
        value = value.get_data()
    elif not isinstance(value, ByteStringObject):
        return ""  # a name, a number, a dictionary: not a text value
    data = bytes(value)
    if data[:2] in (b"\xfe\xff", b"\xff\xfe"):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def pdf_form_lines(page: Any) -> tuple[str, list[tuple[int, int]]]:
    """web W31: a page's filled-in form values as "Label: value" lines, and the spans of
    the labels (context for detectors, never findings: Segment.label_spans).
    A filled form's answers are not in the page's text; without this they were
    never scanned. Each field once, in the page's widget order."""
    text, labels, seen = "", [], set()
    for ref in page.get("/Annots") or []:
        widget = ref.get_object()
        if widget.get("/Subtype") != "/Widget":
            continue
        value = _field_value(widget).strip()
        name = _field_name(widget) or "Field"
        if not value or (name, value) in seen:  # radio kids share one value
            continue
        seen.add((name, value))
        if text:
            text += "\n"
        labels.append((len(text), len(text) + len(name)))
        text += f"{name}: {value}"
    return text, labels


DOCX_PARTS = ("header", "first_page_header", "even_page_header",
              "footer", "first_page_footer", "even_page_footer")


def docx_paragraphs(word: Any) -> Iterator[tuple[str, Any]]:
    """(path, paragraph) for every paragraph extraction reads: the body (with
    table cells, recursively), then each section's headers and footers.
    Shared with the redaction writer so both see the same paragraphs."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    def walk(container: Any, path: str) -> Iterator[tuple[str, Any]]:
        for index, block in enumerate(container.iter_inner_content()):
            block_path = f"{path}/{index}"
            if isinstance(block, Paragraph):
                yield block_path, block
            elif isinstance(block, Table):
                for row_index, row in enumerate(block.rows):
                    for cell_index, cell in enumerate(row.cells):
                        yield from walk(cell, f"{block_path}/row/{row_index}/cell/{cell_index}")

    yield from walk(word, "docx/body")
    for index, section in enumerate(word.sections):
        for name in DOCX_PARTS:
            yield from walk(getattr(section, name), f"docx/section/{index}/{name}")


def validate_docx(data: bytes) -> None:
    _validate_ooxml(data, "docx", "word/document.xml")


def validate_xlsx(data: bytes) -> None:
    _validate_ooxml(data, "xlsx", "xl/workbook.xml")


def validate_pptx(data: bytes) -> None:
    """web W18: a deck's embedded objects (a chart's workbook) are listed as not scanned,
    not refused: nearly every deck with a chart has one."""
    _validate_ooxml(data, "pptx", "ppt/presentation.xml", embedded_ok=True)


def cell_text(value: object) -> str:
    """Render a spreadsheet cell value as text, without locale formatting."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, dt.datetime):
        if value.time() == dt.time(0):
            return value.date().isoformat()
        return value.isoformat(sep=" ")
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _field_names(header: list[str]) -> list[str]:
    """Stable per-column names: the header text, 'column_<n>' when blank, and a
    '#<n>' suffix when two columns share a header."""
    names = [name or f"column_{index + 1}" for index, name in enumerate(header)]
    return [
        f"{name}#{index + 1}" if names.count(name) > 1 else name
        for index, name in enumerate(names)
    ]


def _decode_text(data: bytes) -> str:
    if b"\x00" in data:
        raise ScanError("binary_text_not_supported")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ScanError("text_must_be_utf8") from exc


def table_segments(rows: Iterable[list[str]], path: str,
                   max_cells: int | None = MAX_CELLS,
                   record_identities: Iterable[RecordIdentity | None] | None = None
                   ) -> Iterator[dict[str, Any]]:
    """Turn table rows into segment specs: the header row once, then each data
    row as "Header: value" lines. Header text is recorded in label_spans (context,
    not findings) and each line's span in field_spans, so a finding maps to its
    column without using row numbers. Shared by file tables and database samples.

    Yields dicts with text, path, label_spans, field_spans and structure.
    """
    header: list[str] | None = None
    names: list[str] = []
    cells = 0
    identities = iter(record_identities) if record_identities is not None else None
    for number, row in enumerate(rows, start=1):
        cells += len(row)
        if max_cells is not None and cells > max_cells:
            raise ScanError("spreadsheet_cell_limit")

        if header is None:
            if not any(value.strip() for value in row):
                continue
            header = [" ".join(value.split()) for value in row]
            names = _field_names(header)
            lines, field_spans, position = [], [], 0
            for index, name in enumerate(header):
                if not name:
                    continue
                lines.append(name)
                field_spans.append((position, position + len(name), names[index]))
                position += len(name) + 1
            yield {
                "text": "\n".join(lines),
                "path": f"{path}/row/{number}",
                "label_spans": [],
                "field_spans": field_spans,
                "structure": path,
            }
            continue

        lines, spans, field_spans, position = [], [], [], 0
        record_identity = next(identities, None) if identities is not None else None
        for index, value in enumerate(row):
            if not value.strip():
                continue
            name = header[index] if index < len(header) else ""
            field = names[index] if index < len(names) else f"column_{index + 1}"
            prefix = f"{name}: " if name else ""
            if prefix:
                spans.append((position, position + len(prefix)))
            line = prefix + value
            lines.append(line)
            field_spans.append((position, position + len(line), field))
            position += len(line) + 1
        yield {
            "text": "\n".join(lines),
            "path": f"{path}/row/{number}",
            "label_spans": spans,
            "field_spans": field_spans,
            "structure": path,
            "record_identity": record_identity,
        }


def csv_dialect(text: str) -> Any:
    """The CSV dialect extraction uses; the redaction writer parses with the same
    one so its row numbers and cells match the scanned segments."""
    try:
        return csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        return csv.excel


def _join_structure(prefix: str, structure: str) -> str:
    return f"{prefix}/{structure}" if structure else prefix


def extract(
    data: bytes,
    filename: str,
    *,
    ocr: bool = True,
    force_pdf_ocr: bool = False,
    ocr_lang: str = "eng",
    ocr_engine: Any = None,
) -> Document:
    suffix = validate_filename(filename)
    if suffix == ".zip":  # web W19: one document per member, never one for the whole archive
        raise ScanError("unsupported_file_type")

    if not data:
        raise ScanError("empty_file")
    if len(data) > MAX_BYTES:
        raise ScanError("file_size_limit")
    from .formats import check_signature, is_rtf

    check_signature(suffix, data[:1024])  # web W18 (PRD U3): the type, from the content

    segments: list[Segment] = []
    notes: list[str] = []
    skipped: list[Skip] = []  # parts not read: Partly Scanned (ui eng D25)
    char_count = 0

    def read_pictures(kind: str) -> None:
        """web W124: each picture a Word or PowerPoint file stores, read with OCR."""
        from .pictures import pictures

        for locus, picture, why in pictures(data, kind, ocr, MAX_PIXELS):
            if picture is None:
                skipped.append(Skip(code="embedded_image_not_scanned", locus=locus, detail=why))
            else:
                add(ocr_image(picture, ocr_lang, ocr_engine), "image_ocr", locus)

    def add(
        text: str,
        method: str,
        path: str,
        page: int | None = None,
        label_spans: list[tuple[int, int]] | None = None,
        field_spans: list[tuple[int, int, str]] | None = None,
        structure: str = "",
    ) -> None:
        nonlocal char_count

        if not text.strip():
            return

        char_count += len(text)
        if char_count > MAX_CHARS:
            raise ScanError("extracted_text_limit")

        segments.append(
            Segment(
                id=f"s{len(segments) + 1}",
                text=text,
                method=method,
                anchor=Anchor(
                    path=path,
                    page=page,
                    precision="page_text" if page else "structural",
                ),
                label_spans=label_spans or [],
                structure=structure,
                field_spans=field_spans or [],
            )
        )

    def add_spec(spec: dict[str, Any], method: str) -> None:
        add(spec["text"], method, spec["path"], label_spans=spec["label_spans"],
            field_spans=spec["field_spans"], structure=spec["structure"])

    def add_table(rows: Iterable[list[str]], method: str, path: str) -> None:
        for spec in table_segments(rows, path):
            add(
                spec["text"],
                method,
                spec["path"],
                label_spans=spec["label_spans"],
                field_spans=spec["field_spans"],
                structure=spec["structure"],
            )

    try:
        if suffix in (".txt", ".md", ".log"):  # gap T42: Markdown is read as text
            add(_decode_text(data), "utf8", "log" if suffix == ".log" else "text")

        elif suffix in (".json", ".jsonl", ".yaml", ".yml", ".xml"):
            from . import structured

            try:
                if suffix == ".json":
                    specs = structured.json_segments(_decode_text(data))
                elif suffix == ".jsonl":
                    specs = (spec for _, record in structured.jsonl_records(_decode_text(data))
                             for spec in record)
                elif suffix == ".xml":
                    specs = structured.xml_segments(data)
                else:
                    specs = structured.yaml_segments(_decode_text(data))
                for spec in specs:
                    add_spec(spec, suffix.lstrip("."))
            except structured.StructureError as exc:
                raise ScanError(exc.code) from None
            notes.append(STRUCTURED_NOTE)

        elif suffix in (".eml", ".msg"):
            from . import structured

            kind = suffix[1:]
            try:
                if kind == "eml":
                    header, bodies, attachments = structured.eml_parts(data)
                    unread: list[Any] = []
                else:
                    header, bodies, attachments, unread = structured.msg_parts(data)
            except structured.StructureError as exc:
                raise ScanError(exc.code) from None
            for code in unread:
                notes.append("Email body stored only as compressed RTF: not scanned.")
                skipped.append(Skip(code=code, locus=f"{kind}/body"))
            if header:
                add_spec(header, f"{kind}_headers")
            for index, body in enumerate(bodies, start=1):
                add(body, f"{kind}_body", f"{kind}/body/{index}")
            for index, (name, payload) in enumerate(attachments, start=1):
                attached = Path(name).suffix.lower()
                if attached not in ALLOWED or attached in (".eml", ".msg", ".zip") or not payload:
                    notes.append(f"Email attachment {index}: type not scanned.")
                    skipped.append(Skip(code="attachment_type_not_scanned",
                                        locus=f"{kind}/attachment/{index}"))
                    continue
                try:
                    inner = extract(payload, f"attachment{attached}", ocr=ocr,
                                    force_pdf_ocr=force_pdf_ocr, ocr_lang=ocr_lang,
                                    ocr_engine=ocr_engine)
                except ScanError as exc:
                    notes.append(f"Email attachment {index}: not scanned ({exc.code}).")
                    skipped.append(Skip(code="attachment_failed",
                                        locus=f"{kind}/attachment/{index}", detail=exc.code))
                    continue
                skipped.extend(
                    Skip(code=s.code, locus=f"{kind}/attachment/{index}/{s.locus}",
                         detail=s.detail)
                    for s in inner.skipped)
                for segment in inner.segments:
                    add(segment.text, f"{kind}_attachment/{segment.method}",
                        f"{kind}/attachment/{index}/{segment.anchor.path}", segment.anchor.page,
                        label_spans=segment.label_spans, field_spans=segment.field_spans,
                        structure=_join_structure(f"{kind}/attachment/{index}",
                                                  segment.structure))
            notes.append("Email: headers, text and HTML bodies, and attachments of "
                         "supported types (one level) are scanned.")

        elif suffix == ".parquet":
            from . import structured

            try:
                rows, binary = structured.parquet_rows(data)
            except structured.StructureError as exc:
                raise ScanError(exc.code) from None
            add_table(rows, "parquet", "parquet")
            notes.append(TABLE_NOTE)
            if binary:
                notes.append(f"Parquet: {binary} binary values were not scanned.")
                skipped.append(Skip(code="binary_values_not_scanned", locus="parquet"))

        elif suffix == ".avro":
            from . import structured

            try:
                for number, record in enumerate(structured.avro_records(data), start=1):
                    for spec in structured.tree_segments(record, "avro",
                                                         anchor_prefix=str(number),
                                                         pattern_prefix="*"):
                        add_spec(spec, "avro")
            except structured.StructureError as exc:
                raise ScanError(exc.code) from None
            notes.append(STRUCTURED_NOTE)

        elif suffix == ".pdf":
            if b"%PDF-" not in data[:1024]:
                raise ScanError("invalid_pdf_signature")

            reader = PdfReader(io.BytesIO(data))

            if reader.is_encrypted:
                raise ScanError("encrypted_pdf_not_supported")
            if len(reader.pages) > MAX_PAGES:
                raise ScanError("pdf_page_limit")

            notes.append(PDF_NOTE)

            if force_pdf_ocr and not ocr:
                raise ScanError("force_ocr_requires_ocr")

            for index, text, method, note, skip in pdf_pages(
                    reader, data, ocr=ocr, force_pdf_ocr=force_pdf_ocr, ocr_lang=ocr_lang,
                    ocr_engine=ocr_engine):
                if note:
                    notes.append(note)
                if skip:
                    skipped.append(skip)
                if text is not None and method is not None:  # a page with text has a method
                    add(text, method, f"pdf/page/{index + 1}", index + 1)
                # Read on every page, OCR too: a stored value need not be drawn (a hidden
                # field, a stale appearance), so OCR alone can miss it (review of PR #9).
                form, labels = pdf_form_lines(reader.pages[index])
                add(form, "pdf_form", f"pdf/page/{index + 1}/form", index + 1,
                    label_spans=labels)

        elif suffix == ".csv":
            if b"\x00" in data:
                raise ScanError("binary_text_not_supported")
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise ScanError("text_must_be_utf8") from exc
            add_table(csv.reader(io.StringIO(text, newline=""), csv_dialect(text)), "csv", "csv")
            notes.append(TABLE_NOTE)

        elif suffix == ".xlsx":
            validate_xlsx(data)

            import openpyxl
            from openpyxl import xml as openpyxl_xml

            if not openpyxl_xml.DEFUSEDXML:
                raise ScanError("xlsx_requires_defusedxml")

            workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            try:
                for index, sheet in enumerate(workbook.worksheets, start=1):
                    rows = ([cell_text(value) for value in row]
                            for row in sheet.iter_rows(values_only=True))
                    add_table(rows, "xlsx", f"xlsx/sheet/{index}")
            finally:
                workbook.close()
            notes.append(TABLE_NOTE)

        elif suffix == ".pptx":  # web W18
            from .formats import pptx_paragraphs

            validate_pptx(data)
            paragraphs, embedded, masters_not_read = pptx_paragraphs(data)
            for path, slide, text in paragraphs:
                add(text, "pptx", path, slide)
            if embedded:
                skipped.append(Skip(code="embedded_object_not_scanned", locus="pptx/embeddings",
                                    detail=str(embedded)))
            if masters_not_read:  # web W128: the slides are read, a broken master is counted
                skipped.append(Skip(code="masters_not_read", locus="pptx/masters",
                                    detail=str(masters_not_read)))
            read_pictures("pptx")  # web W124
            notes.append("PowerPoint: the text of every slide and its notes, and of its masters and "
                          "layouts, is scanned, and its pictures are read with OCR; charts' data and "
                          "embedded objects are not.")

        elif suffix == ".ppt":  # web W127 (PRD U2)
            from . import ppt

            ppt_texts, pictures_not_read, masters_not_read = ppt.read(data)
            for path, slide_number, ppt_text in ppt_texts:
                add(ppt_text, "ppt", path, slide_number)
            if pictures_not_read:
                skipped.append(Skip(code="ppt_pictures_not_read", locus="ppt/pictures",
                                    detail=str(pictures_not_read)))
            if masters_not_read:  # web W128: the slides are read, a broken master is counted
                skipped.append(Skip(code="masters_not_read", locus="ppt/masters",
                                    detail=str(masters_not_read)))
            notes.append("PowerPoint 97-2003: the text of every slide (text boxes, tables, headers "
                         "and footers), its comments and its notes, and of its masters, is scanned; "
                         "pictures, charts' data and embedded objects are not.")

        elif suffix in (".html", ".htm"):  # web W18
            from .formats import html_text

            add(html_text(data), "html", "html/text")
            notes.append("HTML: the text a reader sees and the alt, title, placeholder and value "
                         "attributes are scanned; scripts, styles and comments are not.")

        elif suffix == ".svg":  # web W123
            from .formats import svg_text

            text, images = svg_text(data)
            add(text, "svg", "svg/text")
            if images:
                skipped.append(Skip(code="embedded_image_not_scanned", locus="svg/images",
                                    detail=str(images)))
            notes.append("SVG: the drawing's text, titles, descriptions and labels are scanned; "
                         "scripts and styles are not text, and embedded pictures are not read.")

        elif suffix == ".dcm":  # web W125
            from . import dicom

            dataset = dicom.read(data)
            text, labels = dicom.header(dataset)
            add(text, "dicom", "dicom/header", label_spans=labels)
            pictures, why = dicom.frames(dataset, MAX_PAGES, ocr)
            for index, picture in enumerate(pictures, start=1):
                _page_progress(index, len(pictures))
                add(ocr_image(picture, ocr_lang, ocr_engine), "image_ocr", f"dicom/frame/{index}", index)
            if why:
                skipped.append(Skip(code="dicom_pixels_not_read", locus="dicom/pixels", detail=why))
            notes.append("DICOM: the header's names, IDs, dates and texts are scanned, and text burned "
                         "into uncompressed images is read with OCR; codes, times, numbers and UIDs "
                         "are not text.")

        elif suffix == ".rtf" or (suffix == ".doc" and is_rtf(data)):  # web W18; W126: RTF named .doc
            from .formats import rtf_text

            add(rtf_text(data), "rtf", "rtf/text")
            notes.append("RTF: the document's text is scanned; pictures, embedded objects and "
                         "document properties are not.")

        elif suffix == ".doc":  # web W126 (PRD U2)
            from . import doc

            doc_texts, pictures_not_read = doc.read(data)
            for path, doc_text in doc_texts:
                add(doc_text, "doc", path)
            if pictures_not_read:
                skipped.append(Skip(code="doc_pictures_not_read", locus="doc/pictures",
                                    detail=str(pictures_not_read)))
            notes.append("Word 97-2003: the text of the body, headers and footers, footnotes, "
                         "endnotes, comments and text boxes is scanned, field codes included; "
                         "pictures, embedded objects and document properties are not.")

        elif suffix == ".xls":  # web W18
            from .formats import xls_sheets

            for index, rows in enumerate(xls_sheets(data), start=1):
                add_table(([cell_text(value) for value in row] for row in rows), "xls",
                          f"xls/sheet/{index}")
            notes.append(TABLE_NOTE)

        elif suffix == ".docx":
            validate_docx(data)

            from docx import Document as WordDocument

            word = WordDocument(io.BytesIO(data))
            for path, paragraph in docx_paragraphs(word):
                add(paragraph.text, "docx", path)
            read_pictures("docx")  # web W124

            notes.append(
                "DOCX pictures are read with OCR. Text boxes, comments, footnotes, tracked changes, "
                "metadata, and some drawing content are not comprehensively analyzed. "
                "Linked headers or merged cells can produce duplicate findings."
            )

        else:
            if not ocr:
                raise ScanError("image_requires_ocr")

            expected = {
                ".png": "PNG",
                ".jpg": "JPEG",
                ".jpeg": "JPEG",
                ".tif": "TIFF",
                ".tiff": "TIFF",
                ".bmp": "BMP",  # web W18
                ".gif": "GIF",
                ".webp": "WEBP",
                ".heic": "HEIF",  # web W108
                ".heif": "HEIF",
            }
            if suffix in (".heic", ".heif"):
                _heif_opener()

            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)

                with Image.open(io.BytesIO(data)) as image:
                    if image.format != expected[suffix]:
                        raise ScanError("image_signature_mismatch")

                    frames = getattr(image, "n_frames", 1)
                    if frames > MAX_PAGES:
                        raise ScanError("image_frame_limit")

                    for index in range(frames):
                        image.seek(index)
                        _page_progress(index + 1, frames)
                        text = ocr_image(image, ocr_lang, ocr_engine)
                        add(text, "image_ocr", f"image/frame/{index + 1}", index + 1)

            notes.append(
                "OCR may miss handwriting or poor-quality text. "
                "Image metadata and non-text visual identifiers are not analyzed."
            )

    except ScanError:
        raise
    except Exception as exc:
        raise ScanError("document_parse_failed") from exc

    if not segments:
        raise ScanError("no_text_extracted")

    return Document(segments=segments, warnings=notes, skipped=skipped)


def _heif_opener() -> None:
    """web W108: HEIC/HEIF images open through pi-heif (the `heic` extra); without it the file
    fails as format_extra_missing, never as zero findings."""
    try:
        import pi_heif
    except ImportError:
        raise ScanError("format_extra_missing") from None
    pi_heif.register_heif_opener()


def _line_chunks(text: str, size: int, overlap: int) -> Iterator[tuple[int, str]]:
    """Split text into chunks of at most `size` characters, cut at line ends
    where possible, each overlapping the previous by up to `overlap` characters
    so a value on a boundary is wholly inside at least one chunk. Yields
    (start offset, chunk text)."""
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            cut = text.rfind("\n", start + overlap + 1, end)
            if cut != -1:
                end = cut + 1
        yield start, text[start:end]
        if end >= len(text):
            return
        next_start = end - overlap
        newline = text.find("\n", next_start, end)
        start = newline + 1 if newline != -1 and newline + 1 < end else next_start


# --- streaming (Wave 3, ui eng D2/D11) -------------------------------------------
#
# Files up to MAX_BYTES keep the exact path above (extract_documents), so their
# output is unchanged by construction (golden contract, ui eng D11). Larger files of
# the types below are read incrementally from a binary file object and yielded
# in bounded documents; before Wave 3 they failed with file_size_limit.

STREAM_MAX_BYTES = 2 * 1024 ** 3
STREAMED = {".txt", ".md", ".log", ".jsonl", ".csv", ".xlsx", ".pdf"}
STREAM_MAX_PAGES = 5_000
UPLOAD_MAX_BYTES = 20 * 1024 ** 3  # all files of one upload scan together
UPLOAD_MAX_FILES = 5_000  # PRD U5 (web W20): files of one upload scan, stored and still sending


def max_file_bytes(extension: str) -> int:
    """Largest file of this type an upload scan accepts: STREAM_MAX_BYTES for
    the types read in batches, MAX_BYTES for the rest."""
    return STREAM_MAX_BYTES if extension in STREAMED else MAX_BYTES
STREAM_MAX_ZIP_BYTES = 8 * 1024 ** 3  # expanded size of a large workbook; ratio check still applies
READ_BLOCK = 1024 * 1024
LARGE_NOTE = ("Large file scanned in overlapping chunks of up to {chars} characters; "
              "locations give each chunk's character range.")


def _decoded_blocks(fileobj: Any, block: int = READ_BLOCK,
                   encoding: str = "utf-8-sig") -> Iterator[str]:
    """UTF-8 text of a binary stream, block by block, with the same refusals as
    _decode_text: any NUL byte, or bytes that aren't UTF-8. Reading from the
    middle of a file, pass encoding="utf-8" so a U+FEFF there is kept."""
    import codecs

    decoder = codecs.getincrementaldecoder(encoding)("strict")
    while True:
        data = fileobj.read(block)
        if b"\x00" in data:
            raise ScanError("binary_text_not_supported")
        try:
            text = decoder.decode(data, final=not data)
        except UnicodeDecodeError as exc:
            raise ScanError("text_must_be_utf8") from exc
        if text:
            yield text
        if not data:
            return


def _stream_line_chunks(blocks: Iterable[str], size: int,
                        overlap: int) -> Iterator[tuple[int, str]]:
    """_line_chunks over text arriving in blocks: the same (start, chunk) pairs
    as _line_chunks on the whole text, holding about one chunk in memory."""
    blocks = iter(blocks)
    buf, buf_start, eof = "", 0, False

    def ensure(length: int) -> None:
        nonlocal buf, eof
        while len(buf) < length and not eof:
            piece = next(blocks, None)
            if piece is None:
                eof = True
            else:
                buf += piece

    start = 0
    while True:
        ensure(start - buf_start + size + 1)  # enough to know whether text goes on
        rel = start - buf_start
        if rel >= len(buf) and eof:
            return
        total_known = eof
        end = start + min(size, len(buf) - rel)
        at_end = total_known and end >= buf_start + len(buf)
        if not at_end:
            cut = buf.rfind("\n", rel + overlap + 1, end - buf_start)
            if cut != -1:
                end = buf_start + cut + 1
        yield start, buf[rel:end - buf_start]
        if at_end:
            return
        next_start = end - overlap
        newline = buf.find("\n", next_start - buf_start, end - buf_start)
        start = (buf_start + newline + 1
                 if newline != -1 and buf_start + newline + 1 < end else next_start)
        buf, buf_start = buf[start - buf_start:], start


_LINE_END = re.compile(r"\r\n|\r|\n")


def _text_lines(blocks: Iterable[str]) -> Iterator[str]:
    """Lines of text arriving in blocks, ends kept, split exactly as
    io.StringIO(text, newline="") splits them: on \r\n, \r and \n only (not on
    the other characters str.splitlines treats as breaks). The unfinished line
    is kept as pieces and joined once, so a very long line stays linear."""
    partial: list[str] = []
    held_cr = False  # a block ended in "\r": the next may start with "\n"
    for piece in blocks:
        if held_cr:
            piece, held_cr = "\r" + piece, False
        cursor = 0
        for match in _LINE_END.finditer(piece):
            if match.end() == len(piece) and match.group() == "\r":
                partial.append(piece[cursor:match.start()])
                held_cr = True
                break
            partial.append(piece[cursor:match.end()])
            yield "".join(partial)
            partial = []
            cursor = match.end()
        else:
            partial.append(piece[cursor:])
    if held_cr:
        partial.append("\r")
    tail = "".join(partial)
    if tail:
        yield tail


def _csv_rows(blocks: Iterator[str], dialect: Any = None) -> Any:
    """Rows of a CSV arriving in text blocks, with extraction's dialect (sniffed
    from the first 4096 characters unless given)."""
    import itertools

    blocks = iter(blocks)
    head = ""
    for piece in blocks:
        head += piece
        if len(head) >= 4096:
            break
    if dialect is None:
        dialect = csv_dialect(head)
    return csv.reader(_text_lines(itertools.chain([head], blocks)), dialect)


def _batched(specs: Iterable[dict[str, Any]], method: str,
             warnings: list[str]) -> Iterator[Document]:
    """Group segment specs into Documents of at most MAX_CHARS characters."""
    segments: list[Segment] = []
    size = 0
    for spec in specs:
        if segments and size + len(spec["text"]) > MAX_CHARS:
            yield Document(segments=segments, warnings=list(warnings))
            segments, size = [], 0
        segments.append(Segment(
            id=f"s{len(segments) + 1}", text=spec["text"], method=method,
            anchor=Anchor(path=spec["path"]), label_spans=spec["label_spans"],
            field_spans=spec["field_spans"], structure=spec["structure"],
            record_identity=spec.get("record_identity")))
        size += len(spec["text"])
    if segments:
        yield Document(segments=segments, warnings=list(warnings))


def extract_stream(fileobj: Any, filename: str, size: int, *, ocr: bool = True,
                   force_pdf_ocr: bool = False, ocr_lang: str = "eng",
                   ocr_engine: Any = None) -> Iterator[Document]:
    """Documents for a file read from a binary file object of `size` bytes.
    Up to MAX_BYTES this is extract_documents on the whole file (unchanged
    output); larger TXT, LOG, JSONL, CSV, XLSX and PDF files are streamed in
    bounded documents. Other types keep the MAX_BYTES limit. A large file that
    yields no text fails with no_text_extracted, as a small one does."""
    suffix = validate_filename(filename)
    if suffix == ".zip":  # web W19: member by member from the seekable file, any size allowed
        if size > STREAM_MAX_BYTES:
            raise ScanError("file_size_limit")
        yield from _archive(fileobj, size, ocr=ocr, force_pdf_ocr=force_pdf_ocr,
                            ocr_lang=ocr_lang, ocr_engine=ocr_engine)
        return
    if size <= MAX_BYTES:
        yield from extract_documents(fileobj.read(), filename, ocr=ocr,
                                     force_pdf_ocr=force_pdf_ocr, ocr_lang=ocr_lang,
                                     ocr_engine=ocr_engine)
        return
    if suffix not in STREAMED or size > STREAM_MAX_BYTES:
        raise ScanError("file_size_limit")
    from .formats import check_signature

    head = fileobj.read(1024)
    fileobj.seek(0)
    check_signature(suffix, head)  # web W18 (PRD U3)

    produced = False
    try:
        for document in _stream_large(fileobj, suffix, ocr=ocr, force_pdf_ocr=force_pdf_ocr,
                                      ocr_lang=ocr_lang, ocr_engine=ocr_engine):
            produced = produced or bool(document.segments)
            yield document
    except ScanError:
        raise
    except Exception as exc:
        raise ScanError("document_parse_failed") from exc
    if not produced:  # never let an unreadable large file look like a clean one
        raise ScanError("no_text_extracted")


def _archive(source: Any, size: int, *, ocr: bool, force_pdf_ocr: bool, ocr_lang: str,
             ocr_engine: Any) -> Iterator[Document]:
    """web W19 (PRD U7): an archive's members, each read as its own type."""
    from .archive import NOTE, zip_documents
    from .formats import check_signature

    if not size:
        raise ScanError("empty_file")
    if isinstance(source, bytes):
        head = source[:1024]
    else:
        head = source.read(1024)
        source.seek(0)
    check_signature(".zip", head)

    def read_member(data: bytes, name: str) -> Iterator[Document]:
        return extract_documents(data, name, ocr=ocr, force_pdf_ocr=force_pdf_ocr,
                                 ocr_lang=ocr_lang, ocr_engine=ocr_engine)

    first = True
    for document in zip_documents(source, read_member=read_member, max_bytes=MAX_BYTES):
        if first:
            document = document.model_copy(update={"warnings": [*document.warnings, NOTE]})
            first = False
        yield document


def _stream_large(fileobj: Any, suffix: str, *, ocr: bool, force_pdf_ocr: bool, ocr_lang: str,
                  ocr_engine: Any) -> Iterator[Document]:
    if suffix == ".xlsx":
        yield from _stream_xlsx(fileobj)
        return
    if suffix == ".pdf":
        yield from _stream_pdf(fileobj, ocr=ocr, force_pdf_ocr=force_pdf_ocr,
                               ocr_lang=ocr_lang, ocr_engine=ocr_engine)
        return

    blocks = _decoded_blocks(fileobj)
    if suffix in (".txt", ".md", ".log"):
        kind = "log" if suffix == ".log" else "txt"  # gap T42: Markdown loci are text loci
        note = LARGE_NOTE.format(chars=MAX_CHARS)
        for start, chunk in _stream_line_chunks(blocks, MAX_CHARS, CHUNK_OVERLAP):
            if chunk.strip():
                yield Document(segments=[Segment(
                    id="s1", text=chunk, method="utf8",
                    anchor=Anchor(path=f"{kind}/chars/{start}-{start + len(chunk)}"))],
                    warnings=[note])
    elif suffix == ".jsonl":
        import json

        from . import structured

        def records() -> Iterator[dict[str, Any]]:
            for number, line in enumerate(_lines(blocks), start=1):
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except (ValueError, RecursionError):
                    raise ScanError("jsonl_invalid_line") from None
                yield from structured.tree_segments(value, "jsonl", anchor_prefix=str(number),
                                                    pattern_prefix="*")
        yield from _batched(records(), "jsonl", [STRUCTURED_NOTE])
    else:  # .csv
        rows = _csv_rows(blocks)
        yield from _batched(table_segments(rows, "csv", max_cells=None), "csv", [TABLE_NOTE])


def _stream_xlsx(fileobj: Any) -> Iterator[Document]:
    """Sheet rows of a large workbook, read from the seekable file object with
    openpyxl's read-only mode, in documents of at most MAX_CHARS characters.
    Same checks and anchors as the whole-file path."""
    _validate_ooxml(fileobj, "xlsx", "xl/workbook.xml", max_expanded=STREAM_MAX_ZIP_BYTES)
    fileobj.seek(0)

    import openpyxl
    from openpyxl import xml as openpyxl_xml

    if not openpyxl_xml.DEFUSEDXML:
        raise ScanError("xlsx_requires_defusedxml")

    workbook = openpyxl.load_workbook(fileobj, read_only=True, data_only=True)
    try:
        def specs() -> Iterator[dict[str, Any]]:
            for index, sheet in enumerate(workbook.worksheets, start=1):
                rows = ([cell_text(value) for value in row]
                        for row in sheet.iter_rows(values_only=True))
                yield from table_segments(rows, f"xlsx/sheet/{index}", max_cells=None)
        yield from _batched(specs(), "xlsx", [TABLE_NOTE])
    finally:
        workbook.close()


def _stream_pdf(fileobj: Any, *, ocr: bool, force_pdf_ocr: bool, ocr_lang: str,
                ocr_engine: Any) -> Iterator[Document]:
    """Pages of a large PDF, read from the seekable file object, in documents
    of at most MAX_CHARS characters. Each document carries the notes and
    skipped pages of its own pages; pages after the last text go in a final
    document without segments, so no skip is lost."""
    head = fileobj.read(1024)
    fileobj.seek(0)
    if b"%PDF-" not in head:
        raise ScanError("invalid_pdf_signature")
    reader = PdfReader(fileobj)
    if reader.is_encrypted:
        raise ScanError("encrypted_pdf_not_supported")
    if len(reader.pages) > STREAM_MAX_PAGES:
        raise ScanError("pdf_page_limit")
    if force_pdf_ocr and not ocr:
        raise ScanError("force_ocr_requires_ocr")

    base = [PDF_NOTE]
    segments: list[Segment] = []
    notes: list[str] = []
    skipped: list[Skip] = []
    size = 0
    for index, text, method, note, skip in pdf_pages(
            reader, fileobj, ocr=ocr, force_pdf_ocr=force_pdf_ocr, ocr_lang=ocr_lang,
            ocr_engine=ocr_engine):
        parts: list[tuple[str, str, str, list[tuple[int, int]]]] = []
        if text is not None and method is not None and text.strip():
            parts.append((text, method, f"pdf/page/{index + 1}", []))
        form, labels = pdf_form_lines(reader.pages[index])  # every page, OCR too
        if form:
            parts.append((form, "pdf_form", f"pdf/page/{index + 1}/form", labels))
        for part, part_method, path, labels in parts:
            if len(part) > MAX_CHARS:
                raise ScanError("extracted_text_limit")  # never cut a page silently
            if segments and size + len(part) > MAX_CHARS:
                yield Document(segments=segments, warnings=base + notes, skipped=skipped)
                segments, notes, skipped, size = [], [], [], 0
            segments.append(Segment(
                id=f"s{len(segments) + 1}", text=part, method=part_method, label_spans=labels,
                anchor=Anchor(path=path, page=index + 1, precision="page_text")))
            size += len(part)
        if note:
            notes.append(note)
        if skip:
            skipped.append(skip)
    if segments or notes or skipped:
        yield Document(segments=segments, warnings=base + notes, skipped=skipped)


def _lines(blocks: Iterable[str]) -> Iterator[str]:
    """Lines of text arriving in blocks, without their line endings. The
    unfinished line is kept as pieces and joined once (linear on long lines)."""
    partial: list[str] = []
    for piece in blocks:
        lines = piece.split("\n")
        if len(lines) == 1:
            partial.append(piece)
            continue
        partial.append(lines[0])
        yield "".join(partial).rstrip("\r")
        yield from (line.rstrip("\r") for line in lines[1:-1])
        partial = [lines[-1]]
    tail = "".join(partial)
    if tail:
        yield tail.rstrip("\r")


def extract_documents(
    data: bytes,
    filename: str,
    *,
    ocr: bool = True,
    force_pdf_ocr: bool = False,
    ocr_lang: str = "eng",
    ocr_engine: Any = None,
) -> Iterator[Document]:
    """Like extract(), but yields several Documents for line-oriented files too
    large for one, instead of failing. Used by scheduled scans; uploads keep the
    single-document limit. Chunks overlap, so the same value can be found twice;
    findings are de-duplicated by identity when stored."""
    suffix = validate_filename(filename)
    if suffix == ".zip":  # web W19
        yield from _archive(data, len(data), ocr=ocr, force_pdf_ocr=force_pdf_ocr,
                            ocr_lang=ocr_lang, ocr_engine=ocr_engine)
        return
    if suffix not in CHUNKED:
        yield extract(data, filename, ocr=ocr, force_pdf_ocr=force_pdf_ocr, ocr_lang=ocr_lang,
                      ocr_engine=ocr_engine)
        return
    if not data:
        raise ScanError("empty_file")
    if len(data) > MAX_BYTES:
        raise ScanError("file_size_limit")
    from .formats import check_signature

    check_signature(suffix, data[:1024])  # web W18 (PRD U3)
    text = _decode_text(data)
    if len(text) <= MAX_CHARS:
        yield extract(data, filename, ocr=ocr, force_pdf_ocr=force_pdf_ocr, ocr_lang=ocr_lang,
                      ocr_engine=ocr_engine)
        return

    kind = "txt" if suffix == ".md" else suffix.lstrip(".")  # gap T42
    if suffix == ".jsonl":
        from . import structured

        segments: list[Segment] = []
        size = 0
        try:
            for number, specs in structured.jsonl_records(text):
                record_size = sum(len(spec["text"]) for spec in specs)
                if segments and size + record_size > MAX_CHARS:
                    yield Document(segments=segments, warnings=[STRUCTURED_NOTE])
                    segments, size = [], 0
                for spec in specs:
                    segments.append(Segment(
                        id=f"s{len(segments) + 1}", text=spec["text"], method="jsonl",
                        anchor=Anchor(path=spec["path"]), label_spans=spec["label_spans"],
                        field_spans=spec["field_spans"], structure=spec["structure"],
                    ))
                size += record_size
        except structured.StructureError as exc:
            raise ScanError(exc.code) from None
        if segments:
            yield Document(segments=segments, warnings=[STRUCTURED_NOTE])
        return

    note = (f"Large file scanned in overlapping chunks of up to {MAX_CHARS} characters; "
            "locations give each chunk's character range.")
    for start, chunk in _line_chunks(text, MAX_CHARS, CHUNK_OVERLAP):
        if chunk.strip():
            yield Document(
                segments=[Segment(id="s1", text=chunk, method="utf8",
                                  anchor=Anchor(path=f"{kind}/chars/{start}-{start + len(chunk)}"))],
                warnings=[note],
            )
