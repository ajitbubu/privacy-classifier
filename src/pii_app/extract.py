import csv
import datetime as dt
import io
import warnings
import zipfile
from pathlib import Path

from PIL import Image
from pypdf import PdfReader

from .ocr import TesseractOCR
from .schema import Anchor, Document, ScanError, Segment, Skip

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 30
MAX_CHARS = 300_000
MAX_PIXELS = 20_000_000
MAX_ZIP_BYTES = 40 * 1024 * 1024
MAX_CELLS = 1_000_000

ALLOWED = {
    ".txt", ".pdf", ".docx", ".csv", ".xlsx", ".png", ".jpg", ".jpeg", ".tif", ".tiff",
    ".json", ".jsonl", ".xml", ".yaml", ".yml", ".eml", ".log",
}

# Line-oriented formats that are split into overlapping chunks instead of
# failing when their text exceeds MAX_CHARS (see extract_documents).
CHUNKED = {".txt", ".log", ".jsonl"}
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


def validate_filename(name: str) -> str:
    if not name or len(name) > 200 or any(c in name for c in ("\x00", "/", "\\", ":")):
        raise ScanError("invalid_filename")
    suffix = Path(name).suffix.lower()
    if suffix not in ALLOWED:
        raise ScanError("unsupported_file_type")
    return suffix


# Devanagari OCR models often emit ०-९ for printed 0-9 (and Hindi text may use
# them). One code point maps to one, so segment offsets are unchanged.
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def ocr_image(image: Image.Image, lang: str, engine=None) -> str:
    """Run the configured OCR engine (Tesseract with ``lang`` when none is
    given). Any engine failure is a scan error, never empty text."""
    if image.width * image.height > MAX_PIXELS:
        raise ScanError("image_pixel_limit")

    engine = engine or TesseractOCR(lang)
    try:
        text = engine(image.convert("RGB"))
    except Exception as exc:
        raise ScanError("ocr_failed_or_unavailable") from exc
    return text.translate(_DEVANAGARI_DIGITS)


def _validate_ooxml(data: bytes, kind: str, main_part: str) -> None:
    """Zip-bomb, encryption, macro and embedded-object checks for DOCX/XLSX."""
    root = main_part.split("/")[0]
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            names = {entry.filename for entry in entries}

            if len(entries) > 1500:
                raise ScanError(f"{kind}_entry_limit")

            if sum(entry.file_size for entry in entries) > MAX_ZIP_BYTES:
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

                if entry.filename.startswith(f"{root}/embeddings/"):
                    raise ScanError("embedded_objects_not_supported")

    except zipfile.BadZipFile as exc:
        raise ScanError(f"invalid_{kind}") from exc


DOCX_PARTS = ("header", "first_page_header", "even_page_header",
              "footer", "first_page_footer", "even_page_footer")


def docx_paragraphs(word):
    """(path, paragraph) for every paragraph extraction reads: the body (with
    table cells, recursively), then each section's headers and footers.
    Shared with the redaction writer so both see the same paragraphs."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    def walk(container, path: str):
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


def cell_text(value) -> str:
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


def table_segments(rows, path: str):
    """Turn table rows into segment specs: the header row once, then each data
    row as "Header: value" lines. Header text is recorded in label_spans (context,
    not findings) and each line's span in field_spans, so a finding maps to its
    column without using row numbers. Shared by file tables and database samples.

    Yields dicts with text, path, label_spans, field_spans and structure.
    """
    header: list[str] | None = None
    names: list[str] = []
    cells = 0
    for number, row in enumerate(rows, start=1):
        cells += len(row)
        if cells > MAX_CELLS:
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
        }


def csv_dialect(text: str):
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
    ocr_engine=None,
) -> Document:
    suffix = validate_filename(filename)

    if not data:
        raise ScanError("empty_file")
    if len(data) > MAX_BYTES:
        raise ScanError("file_size_limit")

    segments: list[Segment] = []
    notes: list[str] = []
    skipped: list[Skip] = []  # parts not read: Partly Scanned (eng D25)
    char_count = 0

    def add(
        text: str,
        method: str,
        path: str,
        page: int | None = None,
        label_spans: list[tuple[int, int]] | None = None,
        field_spans: list[tuple[int, int, str]] | None = None,
        structure: str = "",
    ):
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

    def add_spec(spec: dict, method: str):
        add(spec["text"], method, spec["path"], label_spans=spec["label_spans"],
            field_spans=spec["field_spans"], structure=spec["structure"])

    def add_table(rows, method: str, path: str):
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
        if suffix in (".txt", ".log"):
            add(_decode_text(data), "utf8", "text" if suffix == ".txt" else "log")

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

        elif suffix == ".eml":
            from . import structured

            try:
                header, bodies, attachments = structured.eml_parts(data)
            except structured.StructureError as exc:
                raise ScanError(exc.code) from None
            if header:
                add_spec(header, "eml_headers")
            for index, body in enumerate(bodies, start=1):
                add(body, "eml_body", f"eml/body/{index}")
            for index, (name, payload) in enumerate(attachments, start=1):
                attached = Path(name).suffix.lower()
                if attached not in ALLOWED or attached == ".eml" or not payload:
                    notes.append(f"Email attachment {index}: type not scanned.")
                    skipped.append(Skip(code="attachment_type_not_scanned",
                                        locus=f"eml/attachment/{index}"))
                    continue
                try:
                    inner = extract(payload, f"attachment{attached}", ocr=ocr,
                                    force_pdf_ocr=force_pdf_ocr, ocr_lang=ocr_lang,
                                    ocr_engine=ocr_engine)
                except ScanError as exc:
                    notes.append(f"Email attachment {index}: not scanned ({exc.code}).")
                    skipped.append(Skip(code="attachment_failed",
                                        locus=f"eml/attachment/{index}", detail=exc.code))
                    continue
                skipped.extend(
                    Skip(code=s.code, locus=f"eml/attachment/{index}/{s.locus}", detail=s.detail)
                    for s in inner.skipped)
                for segment in inner.segments:
                    add(segment.text, f"eml_attachment/{segment.method}",
                        f"eml/attachment/{index}/{segment.anchor.path}", segment.anchor.page,
                        label_spans=segment.label_spans, field_spans=segment.field_spans,
                        structure=_join_structure(f"eml/attachment/{index}",
                                                  segment.structure))
            notes.append("Email: headers, text and HTML bodies, and attachments of "
                         "supported types (one level) are scanned.")

        elif suffix == ".pdf":
            if b"%PDF-" not in data[:1024]:
                raise ScanError("invalid_pdf_signature")

            reader = PdfReader(io.BytesIO(data))

            if reader.is_encrypted:
                raise ScanError("encrypted_pdf_not_supported")
            if len(reader.pages) > MAX_PAGES:
                raise ScanError("pdf_page_limit")

            notes.append(
                "PDF annotations, attachments, form values, metadata, and mixed-page "
                "image coverage are not comprehensively analyzed."
            )

            if force_pdf_ocr and not ocr:
                raise ScanError("force_ocr_requires_ocr")

            rendered = None
            try:
                for index, page in enumerate(reader.pages):
                    text = "" if force_pdf_ocr else page.extract_text() or ""
                    method = "pdf_native"

                    if not text.strip():
                        if not ocr:
                            notes.append(f"Page {index + 1}: no native text; OCR disabled.")
                            skipped.append(Skip(code="page_without_text_ocr_off",
                                                locus=f"pdf/page/{index + 1}"))
                            continue

                        import pypdfium2 as pdfium

                        if rendered is None:
                            rendered = pdfium.PdfDocument(data)

                        pdf_page = rendered[index]
                        bitmap = None
                        try:
                            width, height = pdf_page.get_size()
                            if width * height * 4 > MAX_PIXELS:
                                raise ScanError("pdf_render_pixel_limit")

                            bitmap = pdf_page.render(scale=2)
                            image = bitmap.to_pil()
                            text = ocr_image(image, ocr_lang, ocr_engine)
                        finally:
                            if bitmap is not None:
                                bitmap.close()
                            pdf_page.close()

                        method = "pdf_ocr"
                        notes.append(
                            f"Page {index + 1}: OCR used; extraction may contain errors."
                        )

                    add(text, method, f"pdf/page/{index + 1}", index + 1)
            finally:
                if rendered is not None:
                    rendered.close()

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

        elif suffix == ".docx":
            validate_docx(data)

            from docx import Document as WordDocument

            word = WordDocument(io.BytesIO(data))
            for path, paragraph in docx_paragraphs(word):
                add(paragraph.text, "docx", path)

            notes.append(
                "DOCX images, text boxes, comments, footnotes, tracked changes, "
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
            }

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


def _line_chunks(text: str, size: int, overlap: int):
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


def extract_documents(
    data: bytes,
    filename: str,
    *,
    ocr: bool = True,
    force_pdf_ocr: bool = False,
    ocr_lang: str = "eng",
    ocr_engine=None,
):
    """Like extract(), but yields several Documents for line-oriented files too
    large for one, instead of failing. Used by scheduled scans; uploads keep the
    single-document limit. Chunks overlap, so the same value can be found twice;
    findings are de-duplicated by identity when stored."""
    suffix = validate_filename(filename)
    if suffix not in CHUNKED:
        yield extract(data, filename, ocr=ocr, force_pdf_ocr=force_pdf_ocr, ocr_lang=ocr_lang,
                      ocr_engine=ocr_engine)
        return
    if not data:
        raise ScanError("empty_file")
    if len(data) > MAX_BYTES:
        raise ScanError("file_size_limit")
    text = _decode_text(data)
    if len(text) <= MAX_CHARS:
        yield extract(data, filename, ocr=ocr, force_pdf_ocr=force_pdf_ocr, ocr_lang=ocr_lang,
                      ocr_engine=ocr_engine)
        return

    kind = suffix.lstrip(".")
    if suffix == ".jsonl":
        from . import structured

        segments, size = [], 0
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
