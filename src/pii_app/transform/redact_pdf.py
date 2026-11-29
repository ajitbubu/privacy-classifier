"""PDF redaction: every page becomes an image, with solid black boxes over each
approved finding. Nothing of the original text layer is kept, so the text under
a box is removed, not covered.

The copy is searchable (gap T69, user decisions 2026-11-29): on each page image sits an
invisible text layer holding only the text that was not redacted, so search and copy work
and give no redacted value. On a page read as text, each character outside the approved
spans is written at its PDFium character box (the same character map that places the
boxes; a redacted character is never written); on a page read with OCR, the words Tesseract
reads on the redacted image are written (a box yields none, and a word inside one is
dropped). The layer is Type 3 fonts whose glyphs draw nothing, with a ToUnicode map, so any
script is carried and no font file is needed.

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

Checked on the bytes that will be stored: each box is black; when OCR is on, the
covered text can no longer be read there (as for images); each page's text is exactly the
layer written for it; and no word of the layer sits inside a box.

Every style is drawn as a black box. Limits: text drawn as shapes is not text
and is not found; a PDF whose text PDFium orders differently from the scan
(some multi-column layouts) is refused, not guessed at.
"""

import io
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageDraw

from ..extract.core import MAX_PIXELS, extract, plain_chars
from ..schema import ScanError
from ..settings import load_settings
from .redact_image import PAD, _cover, _is_black, _legible, _padded, _words, check_source

if TYPE_CHECKING:
    from .redact import Redacted, Span

Rect = tuple[Any, ...]  # a box: PIL or PDFium coordinates

SCALE = 2  # the scale extraction renders a page at for OCR: the words must match
PDF_REMOVALS = [
    "the original text and fonts: every page becomes an image, with the text that was not "
    "redacted kept as an invisible, searchable layer",
    "pictures on pages that have text",
    "comments, form fields and other annotations",
    "document information, bookmarks, links and attachments",
]


_plain = plain_chars  # gap T65: one rule for scanning and placing (extract.core)


def _plain_text(text: str) -> str:
    """gap T69: a page's text as compared: each character by _plain, spaces and controls out."""
    return "".join(c for char in text for c in _plain(char))


def _char_map(text: str, textpage: Any) -> dict[int, list[int]]:
    """Scan text offset -> PDFium character indexes. The characters must be the scan's, in
    order (spaces and line breaks aside), else the file is refused (source_map_mismatch)."""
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
    return at


Run = tuple[str, tuple[float, float, float, float]]  # gap T69: a word and its pixel box


def _same_line(a: tuple[float, ...], b: tuple[float, ...]) -> bool:
    """Two pixel boxes overlap vertically by half the smaller height."""
    return min(a[3], b[3]) - max(a[1], b[1]) >= 0.5 * min(a[3] - a[1], b[3] - b[1])


def _native_runs(text: str, spans: "list[Span]", at: dict[int, list[int]], textpage: Any,
                 conv: Any) -> list[Run]:
    """gap T69: the words of the text that was not redacted, each with its pixel box: the
    characters outside every span, split at whitespace, at a redacted character, at a line
    change and where the next character does not follow on the right."""
    covered = {offset for span in spans for offset in range(span.start, span.end)}
    runs: list[Run] = []
    word, box, last = "", None, -1
    for offset in sorted(at):
        char_box = None
        for index in at[offset]:
            left, bottom, right, top = textpage.get_charbox(index, loose=True)
            if right > left and top > bottom:
                (x0, y0), (x1, y1) = conv.to_bitmap(left, top), conv.to_bitmap(right, bottom)
                one = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
                char_box = one if char_box is None else (
                    min(char_box[0], one[0]), min(char_box[1], one[1]),
                    max(char_box[2], one[2]), max(char_box[3], one[3]))
        follows = (box is not None and char_box is not None and not
                   any(o in covered or text[o].isspace() for o in range(last + 1, offset))
                   and _same_line(box, char_box) and char_box[0] >= box[0])
        if word and (offset in covered or char_box is None or not follows):
            runs.append((word, box))  # type: ignore[arg-type]
            word, box = "", None
        if offset in covered or char_box is None:
            last = offset
            continue
        word += text[offset]
        box = char_box if box is None else (min(box[0], char_box[0]), min(box[1], char_box[1]),
                                            max(box[2], char_box[2]), max(box[3], char_box[3]))
        last = offset
    if word:
        runs.append((word, box))  # type: ignore[arg-type]
    return runs


def _native_rects(text: str, spans: "list[Span]", at: dict[int, list[int]], textpage: Any,
                  conv: Any, size: tuple[int, int]) -> list[Rect]:
    """(pixel box, covered text) for each line of each span on a page read as text."""
    import pypdfium2.raw as pdfium_c

    from .redact import RedactionError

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
                  spans: "list[Span]") -> tuple[Image.Image, list[Rect], list[Run]]:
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
        rects: list[Rect] = []
        runs: list[Run] = []
        textpage = page.get_textpage()
        try:
            try:
                at = _char_map(text, textpage)
            except RedactionError:
                if spans:
                    raise  # its boxes cannot be placed: refused, as before
                at = {}  # gap T69: a page without findings PDFium reads differently gets no layer
            conv = bitmap.get_posconv(page)
            if spans:
                rects = _native_rects(text, spans, at, textpage, conv, frame.size)
            runs = _native_runs(text, spans, at, textpage, conv)  # gap T69
        finally:
            textpage.close()
    finally:
        bitmap.close()
    draw = ImageDraw.Draw(frame)
    for box, _covered in rects:
        draw.rectangle((box[0], box[1], box[2] - 1, box[3] - 1), fill=(0, 0, 0))
    return frame, rects, runs


# --- gap T69: the invisible text layer ---------------------------------------------------

GLYPHS_PER_FONT = 255  # one-byte codes 1..255 in each Type 3 font
_GLYPH_WIDTH = 500  # in glyph space (FontMatrix 0.001): each character half an em wide


def _inside(run: Run, rects: list[Rect]) -> bool:
    """A word's centre lies in a box: it would be text under a redaction."""
    x, y = (run[1][0] + run[1][2]) / 2, (run[1][1] + run[1][3]) / 2
    return any(box[0] <= x < box[2] and box[1] <= y < box[3] for box, _covered in rects)


def _utf16(char: str) -> str:
    return char.encode("utf-16-be").hex().upper()


def _tounicode(chars: list[str]) -> bytes:
    """A ToUnicode CMap: code i+1 is chars[i] (UTF-16BE, surrogate pairs included)."""
    lines = ["/CIDInit /ProcSet findresource begin", "12 dict begin", "begincmap",
             "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
             "/CMapName /Adobe-Identity-UCS def", "/CMapType 2 def",
             "1 begincodespacerange", "<01> <FF>", "endcodespacerange"]
    for first in range(0, len(chars), 100):  # at most 100 entries per block
        block = chars[first:first + 100]
        lines.append(f"{len(block)} beginbfchar")
        lines += [f"<{first + i + 1:02X}> <{_utf16(c)}>" for i, c in enumerate(block)]
        lines.append("endbfchar")
    lines += ["endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end"]
    return "\n".join(lines).encode("ascii")


def _layer_pdf(runs: list[Run], size: tuple[int, int]) -> bytes:
    """A one-page PDF, the size of a page image rendered at SCALE, holding only `runs` as
    invisible text (render mode 3, glyphs that draw nothing), each word stretched over its
    box. Fonts: Type 3, up to GLYPHS_PER_FONT characters each, with a ToUnicode map."""
    width, height = size[0] / SCALE, size[1] / SCALE
    # A word followed by another on the same line gets a space after it, so copied or
    # extracted text keeps its words apart ("Alex Morgan", not "AlexMorgan").
    spaced = [i + 1 < len(runs) and _same_line(runs[i][1], runs[i + 1][1])
              and runs[i + 1][1][0] >= runs[i][1][0] for i in range(len(runs))]
    chars = list(dict.fromkeys([c for word, _box in runs for c in word] + ([" "] if any(spaced) else [])))
    fonts = [chars[i:i + GLYPHS_PER_FONT] for i in range(0, len(chars), GLYPHS_PER_FONT)]
    code = {c: (i // GLYPHS_PER_FONT, i % GLYPHS_PER_FONT + 1) for i, c in enumerate(chars)}

    ops = ["BT", "3 Tr"]
    for (word, (left, top, right, bottom)), space in zip(runs, spaced):
        font_size = max((bottom - top) / SCALE, 1.0)
        span = (right - left) / SCALE
        scaling = max(100 * span / (len(word) * _GLYPH_WIDTH / 1000 * font_size), 1.0)
        ops.append(f"{scaling:.2f} Tz 1 0 0 1 {left / SCALE:.2f} {height - bottom / SCALE:.2f} Tm")
        current = None
        for char in word + (" " if space else ""):
            font, byte = code[char]
            if font != current:
                ops.append(f"/T{font} {font_size:.2f} Tf")
                current = font
            ops.append(f"<{byte:02X}> Tj")
    ops.append("ET")
    content = " ".join(ops).encode("ascii")

    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        5: b"<< /Length 22 >>\nstream\n500 0 0 0 500 1000 d1\nendstream",  # draws nothing
    }
    font_refs = []
    for index, members in enumerate(fonts):
        font_obj, cmap_obj = 10 + 2 * index, 11 + 2 * index
        names = " ".join(f"/g{i + 1}" for i in range(len(members)))
        procs = " ".join(f"/g{i + 1} 5 0 R" for i in range(len(members)))
        widths = " ".join([str(_GLYPH_WIDTH)] * len(members))
        objects[font_obj] = (
            f"<< /Type /Font /Subtype /Type3 /FontBBox [0 0 {_GLYPH_WIDTH} 1000] "
            f"/FontMatrix [0.001 0 0 0.001 0 0] /CharProcs << {procs} >> "
            f"/Encoding << /Type /Encoding /Differences [1 {names}] >> /FirstChar 1 "
            f"/LastChar {len(members)} /Widths [{widths}] /Resources << >> "
            f"/ToUnicode {cmap_obj} 0 R >>").encode("ascii")
        cmap = _tounicode(members)
        objects[cmap_obj] = b"<< /Length %d >>\nstream\n" % len(cmap) + cmap + b"\nendstream"
        font_refs.append(f"/T{index} {font_obj} 0 R")
    objects[3] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width:.2f} {height:.2f}] "
                  f"/Resources << /Font << {' '.join(font_refs)} >> >> /Contents 4 0 R >>"
                  ).encode("ascii")
    objects[4] = b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream"

    out, offsets = bytearray(b"%PDF-1.7\n"), {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += b"%d 0 obj\n" % number + objects[number] + b"\nendobj\n"
    xref, count = len(out), max(objects) + 1
    out += b"xref\n0 %d\n" % count
    for number in range(count):
        out += (b"%010d 00000 n \n" % offsets[number]) if number in offsets else b"0000000000 65535 f \n"
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (count, xref)
    return bytes(out)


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

    writer, boxes, sizes, layers = PdfWriter(), {}, {}, {}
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
                runs: list[Run] = []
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
                    # gap T69: the words read on the redacted image; a box yields none
                    runs = [(word, box) for word, box in _words(frame, settings.ocr_lang)
                            if not _inside((word, box), rects)]
                else:
                    frame, rects, runs = _native_frame(page, segment.text, by_page.get(locus, []))
            finally:
                page.close()
            if rects:
                boxes[index] = rects
            if any(_inside(run, rects) for run in runs):  # never text under a box
                raise RedactionError("verification_failed")
            sizes[index] = frame.size
            layers[index] = "".join(word for word, _box in runs)
            # One page at a time, so a long document is never held as images in memory.
            single = io.BytesIO()
            frame.save(single, format="PDF", resolution=72.0 * SCALE)
            image_page = PdfReader(single).pages[0]
            if runs:  # gap T69: the text that was not redacted, invisible and searchable
                image_page.merge_page(PdfReader(io.BytesIO(_layer_pdf(runs, frame.size))).pages[0])
                image_page.pop("/Annots", None)  # the merge adds an empty list; none are carried
            writer.add_page(image_page)
    except RedactionError:
        raise
    except Exception:
        raise RedactionError("pdf_unreadable") from None
    finally:
        source.close()

    buffer = io.BytesIO()
    writer.write(buffer)
    output = buffer.getvalue()
    _verify(output, boxes, sizes, settings.ocr_lang if use_ocr else None, layers)
    return Redacted(data=output, masked=len(ordered), removals=list(PDF_REMOVALS))


def _verify(output: bytes, boxes: dict[int, list[Rect]], sizes: dict[int, tuple[int, int]],
            lang: str | None, layers: dict[int, str]) -> None:
    """On the bytes that will be stored: the same pages, each page's text exactly the layer
    written for it (gap T69: nothing else, so nothing of the original text layer), every box
    black, and (with OCR) no covered text readable where it was. Page images are stored as
    JPEG, so "black" allows for its ringing, away from a box's edges."""
    import pypdfium2 as pdfium

    from .redact import RedactionError

    copy = pdfium.PdfDocument(output)
    try:
        if len(copy) != len(sizes):
            raise RedactionError("verification_failed")
        for index in range(len(copy)):
            page = copy[index]
            textpage = page.get_textpage()
            read = _plain_text(textpage.get_text_range())
            textpage.close()
            page.close()
            if read != _plain_text(layers.get(index, "")):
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
