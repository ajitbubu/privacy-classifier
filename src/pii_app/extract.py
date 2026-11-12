import csv
import datetime as dt
import io
import warnings
import zipfile
from pathlib import Path

from PIL import Image
from pypdf import PdfReader

from .schema import Anchor, Document, ScanError, Segment

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 30
MAX_CHARS = 300_000
MAX_PIXELS = 20_000_000
MAX_ZIP_BYTES = 40 * 1024 * 1024
MAX_CELLS = 1_000_000

ALLOWED = {
    ".txt", ".pdf", ".docx", ".csv", ".xlsx", ".png", ".jpg", ".jpeg", ".tif", ".tiff",
}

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


def ocr_image(image: Image.Image, lang: str) -> str:
    import pytesseract

    if image.width * image.height > MAX_PIXELS:
        raise ScanError("image_pixel_limit")

    try:
        return pytesseract.image_to_string(
            image.convert("RGB"),
            lang=lang,
            timeout=30,
        )
    except Exception as exc:
        raise ScanError("ocr_failed_or_unavailable") from exc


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


def extract(
    data: bytes,
    filename: str,
    *,
    ocr: bool = True,
    force_pdf_ocr: bool = False,
    ocr_lang: str = "eng",
) -> Document:
    suffix = validate_filename(filename)

    if not data:
        raise ScanError("empty_file")
    if len(data) > MAX_BYTES:
        raise ScanError("file_size_limit")

    segments: list[Segment] = []
    notes: list[str] = []
    char_count = 0

    def add(
        text: str,
        method: str,
        path: str,
        page: int | None = None,
        label_spans: list[tuple[int, int]] | None = None,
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
            )
        )

    def add_table(rows, method: str, path: str):
        """Header row once as its own segment; each data row as one segment of
        "Header: value" lines, with header text recorded in label_spans."""
        header: list[str] | None = None
        cells = 0
        for number, row in enumerate(rows, start=1):
            cells += len(row)
            if cells > MAX_CELLS:
                raise ScanError("spreadsheet_cell_limit")

            if header is None:
                if not any(value.strip() for value in row):
                    continue
                header = [" ".join(value.split()) for value in row]
                add("\n".join(name for name in header if name), method,
                    f"{path}/row/{number}")
                continue

            lines: list[str] = []
            spans: list[tuple[int, int]] = []
            position = 0
            for index, value in enumerate(row):
                if not value.strip():
                    continue
                name = header[index] if index < len(header) else ""
                prefix = f"{name}: " if name else ""
                if prefix:
                    spans.append((position, position + len(prefix)))
                lines.append(prefix + value)
                position += len(prefix) + len(value) + 1
            add("\n".join(lines), method, f"{path}/row/{number}", label_spans=spans)

    try:
        if suffix == ".txt":
            if b"\x00" in data:
                raise ScanError("binary_text_not_supported")
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise ScanError("text_must_be_utf8") from exc
            add(text, "utf8", "text")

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
                            text = ocr_image(image, ocr_lang)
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
            try:
                dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
            except csv.Error:
                dialect = csv.excel
            add_table(csv.reader(io.StringIO(text, newline=""), dialect), "csv", "csv")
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
            from docx.table import Table
            from docx.text.paragraph import Paragraph

            word = WordDocument(io.BytesIO(data))

            def walk(container, path: str):
                for index, block in enumerate(container.iter_inner_content()):
                    block_path = f"{path}/{index}"

                    if isinstance(block, Paragraph):
                        add(block.text, "docx", block_path)

                    elif isinstance(block, Table):
                        for row_index, row in enumerate(block.rows):
                            for cell_index, cell in enumerate(row.cells):
                                walk(
                                    cell,
                                    f"{block_path}/row/{row_index}/cell/{cell_index}",
                                )

            walk(word, "docx/body")

            for index, section in enumerate(word.sections):
                for name in (
                    "header",
                    "first_page_header",
                    "even_page_header",
                    "footer",
                    "first_page_footer",
                    "even_page_footer",
                ):
                    walk(getattr(section, name), f"docx/section/{index}/{name}")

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
                        text = ocr_image(image, ocr_lang)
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

    return Document(segments=segments, warnings=notes)
