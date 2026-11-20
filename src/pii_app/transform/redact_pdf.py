"""PDF redaction: every page becomes an image, with solid black boxes over each
approved finding. Nothing of the original text layer is kept, so the text under
a box is removed, not covered.

Scanning is unchanged. A finding in a PDF is an offset in the text the scan
extracted, which has no place on the page, so the writer places it again:

  page read as text (pdf_native)
      PDFium gives every character of the page a box. Its characters must be
      the scan's characters, in the same order (spaces and line breaks aside);
      otherwise the file is refused (source_map_mismatch). Positions are never
      found by searching for a value. A span's characters are then covered,
      line by line.
  page read with OCR (pdf_ocr)
      The page is rendered exactly as the scan rendered it and treated as an
      image (redact_image._cover): Tesseract's words must be the scan's words.

What the scan did not read is not carried into the copy (ui eng D15):
  - pictures on a page that has text (they were not read). A picture inside
    grouped content cannot be taken out here, so such a file is refused;
  - comments, form fields and other annotations (not drawn);
  - document information, bookmarks, links, attachments, scripts and the text
    layer itself: the copy is built from the page images only (PDF_REMOVALS).

Checked on the bytes that will be stored: each box is black, and, when OCR is
on, the covered text can no longer be read there (as for images).

Every style is drawn as a black box. Limits: text drawn as shapes is not text
and is not found; a PDF whose text PDFium orders differently from the scan
(some multi-column layouts) is refused, not guessed at.
"""

import io
import unicodedata
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageDraw

from ..extract.core import MAX_PIXELS, extract
from ..schema import ScanError
from ..settings import load_settings
from .redact_image import PAD, _cover, _is_black, _legible, _padded, _words, check_source

if TYPE_CHECKING:
    from .redact import Redacted, Span

Rect = tuple[Any, ...]  # a box: PIL or PDFium coordinates

SCALE = 2  # the scale extraction renders a page at for OCR: the words must match
PDF_REMOVALS = [
    "the text layer: every page becomes an image, so text can't be selected or searched",
    "pictures on pages that have text",
    "comments, form fields and other annotations",
    "document information, bookmarks, links and attachments",
]


def _plain(char: str) -> list[str]:
    """The characters that count when two readings of a page are compared:
    compatibility forms unfolded ("ﬁ" -> "f", "i"), no spaces, no controls."""
    return [c for c in unicodedata.normalize("NFKC", char)
            if not c.isspace() and unicodedata.category(c) not in ("Cc", "Cf", "Cn", "Co")]


def _native_rects(text: str, spans: "list[Span]", textpage: Any, conv: Any,
                  size: tuple[int, int]) -> list[Rect]:
    """(pixel box, covered text) for each line of each span on a page read as text."""
    import pypdfium2.raw as pdfium_c

    from .redact import RedactionError

    ours = [(c, offset) for offset, char in enumerate(text) for c in _plain(char)]
    theirs = [(c, index) for index in range(textpage.count_chars())
              for c in _plain(chr(pdfium_c.FPDFText_GetUnicode(textpage, index)))]
    if [c for c, _ in ours] != [c for c, _ in theirs]:
        raise RedactionError("source_map_mismatch")
    at: dict[int, list[int]] = {}
    for (_c, offset), (_c2, index) in zip(ours, theirs):
        at.setdefault(offset, []).append(index)

    rects = []
    for span in spans:
        lines: list[list[float]] = []
        for index in sorted({i for offset in range(span.start, span.end) for i in at.get(offset, [])}):
            left, bottom, right, top = textpage.get_charbox(index, loose=True)
            if right <= left or top <= bottom:
                if chr(pdfium_c.FPDFText_GetUnicode(textpage, index)).isspace():
                    continue  # spaces may have no box; nothing of the value is there
                # A visible character of the value with no box could not be covered:
                # refuse rather than leave it showing (2026-11-16 /review of PR #2).
                raise RedactionError("position_unmapped")
            (x0, y0), (x1, y1) = conv.to_bitmap(left, top), conv.to_bitmap(right, bottom)
            box = [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
            last = lines[-1] if lines else None
            # Same line: the two boxes overlap vertically by half the smaller height.
            if last and min(last[3], box[3]) - max(last[1], box[1]) >= 0.5 * min(
                    last[3] - last[1], box[3] - box[1]):
                lines[-1] = [min(last[0], box[0]), min(last[1], box[1]),
                             max(last[2], box[2]), max(last[3], box[3])]
            else:
                lines.append(box)
        if not lines:
            raise RedactionError("position_unmapped")
        covered = text[span.start:span.end]
        rects += [(_padded((int(line[0]), int(line[1]), int(line[2] + 1), int(line[3] + 1)),
                           size), covered) for line in lines]
    return rects


def _native_frame(page: Any, text: str,
                  spans: "list[Span]") -> tuple[Image.Image, list[Rect]]:
    import pypdfium2.raw as pdfium_c

    from .redact import RedactionError

    # Pictures on a page read as text were not read: they do not go into the copy.
    pictures = list(page.get_objects(filter=(pdfium_c.FPDF_PAGEOBJ_IMAGE,)))
    if any(picture.level > 0 for picture in pictures):
        raise RedactionError("pdf_grouped_pictures_not_supported")
    for picture in pictures:
        page.remove_obj(picture)
    if pictures:
        page.gen_content()

    bitmap = page.render(scale=SCALE, draw_annots=False, may_draw_forms=False)
    try:
        frame = bitmap.to_pil().convert("RGB")
        rects = []
        if spans:
            textpage = page.get_textpage()
            try:
                rects = _native_rects(text, spans, textpage, bitmap.get_posconv(page), frame.size)
            finally:
                textpage.close()
    finally:
        bitmap.close()
    draw = ImageDraw.Draw(frame)
    for box, _covered in rects:
        draw.rectangle((box[0], box[1], box[2] - 1, box[3] - 1), fill=(0, 0, 0))
    return frame, rects


def redact_pdf(data: bytes, spans: "Iterable[Span]", expected: tuple[bytes, dict[str, str]] | None = None
                ) -> "Redacted":
    import pypdfium2 as pdfium
    from pypdf import PdfReader, PdfWriter

    from .redact import Redacted, RedactionError, _check

    ordered = _check(list(spans))
    settings = load_settings()
    # Boxes on an OCR page come from Tesseract's words; another engine gives none here.
    use_ocr = settings.ocr and settings.ocr_engine == "tesseract"
    if settings.force_pdf_ocr and not use_ocr:
        raise RedactionError("image_redaction_needs_tesseract")
    try:
        document = extract(data, "upload.pdf", ocr=use_ocr, ocr_lang=settings.ocr_lang,
                           force_pdf_ocr=settings.force_pdf_ocr)
    except ScanError as exc:
        raise RedactionError(exc.code) from None
    if document.skipped:  # a page with no text that was not read: nothing to map it by
        raise RedactionError("image_redaction_needs_tesseract" if settings.ocr
                             else "file_not_fully_scanned")
    pages = {segment.anchor.path: segment for segment in document.segments}

    by_page: dict[str, "list[Span]"] = {}
    for span in ordered:
        if span.locus not in pages:
            raise RedactionError("position_unmapped")
        if span.end > len(pages[span.locus].text):
            raise RedactionError("position_out_of_range")
        by_page.setdefault(span.locus, []).append(span)
    check_source(expected, {locus: segment.text for locus, segment in pages.items()},
                 (span.locus for span in ordered))

    writer, boxes, sizes = PdfWriter(), {}, {}
    source = pdfium.PdfDocument(data)
    try:
        for index in range(len(source)):
            locus = f"pdf/page/{index + 1}"
            page = source[index]
            try:
                width, height = page.get_size()
                if width * height * SCALE * SCALE > MAX_PIXELS:
                    raise RedactionError("pdf_render_pixel_limit")
                segment = pages.get(locus)
                if segment is None:  # a page with no text at all: kept as its picture
                    bitmap = page.render(scale=SCALE, draw_annots=False, may_draw_forms=False)
                    rects: list[Rect] = []
                    frame = bitmap.to_pil().convert("RGB")
                    bitmap.close()
                elif segment.method == "pdf_ocr":
                    bitmap = page.render(scale=SCALE)  # as the scan rendered it
                    frame = bitmap.to_pil().convert("RGB")
                    bitmap.close()
                    rects = []
                    if locus in by_page:
                        rects = _cover(frame, segment.text, by_page[locus], settings.ocr_lang)
                else:
                    frame, rects = _native_frame(page, segment.text, by_page.get(locus, []))
            finally:
                page.close()
            if rects:
                boxes[index] = rects
            sizes[index] = frame.size
            # One page at a time, so a long document is never held as images in memory.
            single = io.BytesIO()
            frame.save(single, format="PDF", resolution=72.0 * SCALE)
            writer.add_page(PdfReader(single).pages[0])
    except RedactionError:
        raise
    except Exception:
        raise RedactionError("pdf_unreadable") from None
    finally:
        source.close()

    buffer = io.BytesIO()
    writer.write(buffer)
    output = buffer.getvalue()
    _verify(output, boxes, sizes, settings.ocr_lang if use_ocr else None)
    return Redacted(data=output, masked=len(ordered), removals=list(PDF_REMOVALS))


def _verify(output: bytes, boxes: dict[int, list[Rect]], sizes: dict[int, tuple[int, int]],
            lang: str | None) -> None:
    """On the bytes that will be stored: the same pages, every box black, and
    (with OCR) no covered text readable where it was. Page images are stored
    as JPEG, so "black" allows for its ringing, away from a box's edges."""
    import pypdfium2 as pdfium
    from pypdf import PdfReader

    from .redact import RedactionError

    if any((page.extract_text() or "").strip() for page in PdfReader(io.BytesIO(output)).pages):
        raise RedactionError("verification_failed")  # a text layer got into the copy
    copy = pdfium.PdfDocument(output)
    try:
        if len(copy) != len(sizes):
            raise RedactionError("verification_failed")
        for index, rects in boxes.items():
            page = copy[index]
            bitmap = page.render(scale=SCALE)
            frame = bitmap.to_pil().convert("RGB")
            bitmap.close()
            page.close()
            if any(abs(a - b) > 2 for a, b in zip(frame.size, sizes[index])):
                raise RedactionError("verification_failed")
            for box, _covered in rects:
                inner = (box[0] + PAD, box[1] + PAD, box[2] - PAD, box[3] - PAD)
                if inner[2] <= inner[0] or inner[3] <= inner[1] or not _is_black(
                        frame.crop(inner), lossy=True):
                    raise RedactionError("verification_failed")
            if lang is None:
                continue
            for read, (left, top, right, bottom) in _words(frame, lang):
                x, y = (left + right) / 2, (top + bottom) / 2
                if any(box[0] <= x < box[2] and box[1] <= y < box[3] and _legible(read, covered)
                       for box, covered in rects):
                    raise RedactionError("residual_detection")
    finally:
        copy.close()
