"""PDF redaction: every page becomes an image, with solid black boxes over each
approved finding. Nothing of the original text layer is kept, so the text under
a box is removed, not covered.

Pages stay vector where they can (gap T71, user go-ahead 2026-11-29): on a page read as
text, only the text objects that hold a redacted character are taken out of the page's
content; each one's area becomes an image patch cut from the redacted page image (box drawn)
and its other words go into the invisible layer below. The rest of the page keeps its own
fonts and text. The copy is rebuilt from the pages alone, each keeping an allowlist of keys,
so content PDFium replaced is never written. Today's whole-page image is used instead, per
page, when the page is rotated, a redacted character is inside a Form XObject, the page's
resources hold any Form XObject, or a text object carries /ActualText, /Alt or /E.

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
      the scan's characters (spaces and line breaks aside; its line-end hyphen
      is "-"), in the same order, or with whole blocks in another order where
      each block matches one block on the other side and occurs once in each
      reading (gap T106); otherwise the file is refused (source_map_mismatch).
      Positions are never found by searching for a value. A span's characters
      are then covered, line by line.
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
layer written for it; and no word of the layer sits inside a box, but a form's fill-in line
(`_` `.` `-` only) a value is printed on (gap T147). Each check that refuses the copy says which
with a fixed detail code (gap T146, the DETAIL_* names below), kept with the file's result.

Every style is drawn as a black box. Limits: text drawn as shapes is not text
and is not found; a PDF whose text PDFium orders differently from the scan
(some multi-column layouts) is refused, not guessed at.
"""

import io
import math
import unicodedata
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, NamedTuple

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
    "text holding a redacted value: its line becomes an image with the box drawn, the rest of "
    "that line kept as invisible, searchable text (some pages become images entirely)",
    "pictures on pages that have text",
    "comments, form fields and other annotations",
    "document information, bookmarks, links and attachments",
]


# gap T146: which check refused the copy (RedactionError.detail with verification_failed), kept
# with the file's redaction result and logged. Fixed codes only: never a value or a name.
DETAIL_KEPT_TEXT_UNDER_BOX = "pdf_kept_text_under_box"
DETAIL_PAGE_KEYS_LEFT = "pdf_page_keys_left"
DETAIL_PAGE_COUNT_CHANGED = "pdf_page_count_changed"
DETAIL_TEXT_LAYER_MISMATCH = "pdf_text_layer_mismatch"
DETAIL_PAGE_SIZE_CHANGED = "pdf_page_size_changed"
DETAIL_BOX_NOT_BLACK = "pdf_box_not_black"
DETAILS = frozenset({DETAIL_KEPT_TEXT_UNDER_BOX, DETAIL_PAGE_KEYS_LEFT, DETAIL_PAGE_COUNT_CHANGED,
                     DETAIL_TEXT_LAYER_MISMATCH, DETAIL_PAGE_SIZE_CHANGED, DETAIL_BOX_NOT_BLACK})

# gap T147: the only kept characters a box may lie over: a form's fill-in line (underscores,
# dots, dashes) a value is printed on, or leaders drawn beside it
LEADERS = frozenset("_.-")


_plain = plain_chars  # gap T65: one rule for scanning and placing (extract.core)


def _plain_text(text: str) -> str:
    """gap T69: a page's text as compared: each character by _plain, spaces and controls out."""
    return "".join(c for char in text for c in _plain(char))


HYPHEN_MARK = "\x02"  # PDFium's reading of a hyphen that ends a line, one character (gap T106)
HYPHEN_IN_RANGE = "\ufffe"  # the same hyphen in a page's whole text (get_text_range)


def _unicode(textpage: Any, index: int) -> str:
    """One PDFium character as the scan reads it: a line-end hyphen is "-" (gap T106)."""
    import pypdfium2.raw as pdfium_c

    char = chr(pdfium_c.FPDFText_GetUnicode(textpage, index))
    return "-" if char == HYPHEN_MARK else char


def _read(text: str) -> str:
    """A page's text as PDFium gives it, line-end hyphens as "-" (gap T106)."""
    return text.replace(HYPHEN_MARK, "-").replace(HYPHEN_IN_RANGE, "-")


def _occurrences(text: str, piece: str) -> int:
    """How often a piece occurs in a text, overlaps counted."""
    count, at = 0, text.find(piece)
    while at != -1:
        count, at = count + 1, text.find(piece, at + 1)
    return count


def _aligned(a: str, b: str) -> list[tuple[int, int]] | None:
    """gap T106: (position in a, position in b) for every character of two readings of one
    page, or None. The same characters in the same order align one to one. Two readings may
    also order a block differently (a label drawn after its value but placed before it: the
    scan reads in drawing order, PDFium by position): then the characters must still be
    exactly the same, every block out of place must match exactly one block on the other
    side, and its characters must occur only once in each reading (so which copy moved is
    never a guess). Anything else: None. Nothing is searched for a value: the whole page is
    aligned, block by block."""
    from difflib import SequenceMatcher

    if a == b:
        return [(i, i) for i in range(len(a))]
    if sorted(a) != sorted(b):
        return None
    pairs: list[tuple[int, int]] = []
    ours_left: list[tuple[int, int]] = []
    theirs_left: list[tuple[int, int]] = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            pairs += [(i1 + k, j1 + k) for k in range(i2 - i1)]
            continue
        if i2 > i1:
            ours_left.append((i1, i2))
        if j2 > j1:
            theirs_left.append((j1, j2))
    used: set[tuple[int, int]] = set()
    for i1, i2 in ours_left:
        same = [(j1, j2) for j1, j2 in theirs_left if b[j1:j2] == a[i1:i2]]
        if (len(same) != 1 or same[0] in used or _occurrences(a, a[i1:i2]) != 1
                or _occurrences(b, a[i1:i2]) != 1):
            return None
        used.add(same[0])
        pairs += [(i1 + k, same[0][0] + k) for k in range(i2 - i1)]
    return pairs if len(used) == len(theirs_left) else None


def _char_map(text: str, textpage: Any) -> dict[int, list[int]]:
    """Scan text offset -> PDFium character indexes. The characters must be the scan's
    (spaces and line breaks aside), in order or with whole blocks moved (`_aligned`), else
    the file is refused (source_map_mismatch). Positions are never found by searching."""
    from .redact import RedactionError

    ours = [(c, offset) for offset, char in enumerate(text) for c in _plain(char)]
    theirs = [(c, index) for index in range(textpage.count_chars())
              for c in _plain(_unicode(textpage, index))]
    pairs = _aligned("".join(c for c, _ in ours), "".join(c for c, _ in theirs))
    if pairs is None:
        raise RedactionError("source_map_mismatch")
    at: dict[int, list[int]] = {}
    for i, j in sorted(pairs):
        at.setdefault(ours[i][1], []).append(theirs[j][1])
    return at


Run = tuple[str, tuple[float, float, float, float]]  # gap T69: a word and its pixel box


def _same_line(a: tuple[float, ...], b: tuple[float, ...]) -> bool:
    """Two pixel boxes overlap vertically by half the smaller height."""
    return min(a[3], b[3]) - max(a[1], b[1]) >= 0.5 * min(a[3] - a[1], b[3] - b[1])


def _native_runs(text: str, spans: "list[Span]", at: dict[int, list[int]], textpage: Any,
                 conv: Any, only: set[int] | None = None) -> list[Run]:
    """gap T69: the words of the text that was not redacted, each with its pixel box: the
    characters outside every span, split at whitespace, at a redacted character, at a line
    change and where the next character does not follow on the right."""
    covered = {offset for span in spans for offset in range(span.start, span.end)}
    if only is not None:  # gap T71: only these offsets (the rest is still vector text)
        covered |= set(at) - only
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


def _drawn_box(line: "Line", size: tuple[int, int]) -> tuple[int, int, int, int]:
    """A line's box as drawn: the pixels of the value's characters, padded on every side.
    gap T106 stopped the padding at a kept word beside the value (a comma written right after it
    had its centre under the padding); gap T147 no longer stops it: a kept word beside the value
    is judged by the value's characters (`_under_box`), and a stopped padding left up to a few
    pixels of an italic value's ink outside its box (fix round 1 of T147)."""
    return _padded((int(line[0]), int(line[1]), int(line[2] + 1), int(line[3] + 1)), size)


Line = tuple[float, float, float, float]  # gap T147: a value's characters on one line, in pixels


class TextFrame(NamedTuple):
    """gap T147: how a page's text runs (`_in_text`)."""

    boxes: dict[tuple[float, ...], Line]  # each pixel box in the text's own frame
    upright: bool  # the text reads along the picture's x, as a page's text normally reads


InText = TextFrame | None  # None: the characters' angle is not one quarter turn for all of them


def _native_rects(text: str, spans: "list[Span]", at: dict[int, list[int]], textpage: Any,
                  conv: Any, size: tuple[int, int]) -> list[Rect]:
    """(pixel box, covered text) for each line of each span on a page read as text."""
    return _drawn(_native_lines(text, spans, at, textpage, conv), size)


def _drawn(lines: "list[tuple[Line, str]]", size: tuple[int, int]) -> list[Rect]:
    """The box drawn for each line (`_drawn_box`), in the lines' order."""
    return [(_drawn_box(line, size), covered) for line, covered in lines]


def _native_lines(text: str, spans: "list[Span]", at: dict[int, list[int]], textpage: Any,
                  conv: Any) -> "list[tuple[Line, str]]":
    """(the pixel box of a span's characters on one line, the span's text) for each line of each
    span on a page read as text."""

    from .redact import RedactionError

    out: list[tuple[Line, str]] = []
    for span in spans:
        lines: list[list[float]] = []
        for index in sorted({i for offset in range(span.start, span.end) for i in at.get(offset, [])}):
            left, bottom, right, top = textpage.get_charbox(index, loose=True)
            if right <= left or top <= bottom:
                if _unicode(textpage, index).isspace():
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
        out += [((line[0], line[1], line[2], line[3]), covered) for line in lines]
    return out


def _native_frame(page: Any, text: str, spans: "list[Span]"
                  ) -> tuple[Image.Image, list[Rect], list[Run], Any, list[Line], InText]:
    """The page drawn with its boxes, the boxes, the kept words, the converter, the line of the
    value's characters each box is drawn for (gap T147), in the boxes' order, and each line's and
    kept word's box in the text's own frame (`_in_text`)."""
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
        lines: list[tuple[Line, str]] = []
        runs: list[Run] = []
        in_text: InText = None
        textpage = page.get_textpage()
        try:
            try:
                at = _char_map(text, textpage)
            except RedactionError:
                if spans:
                    raise  # its boxes cannot be placed: refused, as before
                at = {}  # gap T69: a page without findings PDFium reads differently gets no layer
            conv = bitmap.get_posconv(page)
            runs = _native_runs(text, spans, at, textpage, conv)  # gap T69
            if spans:
                lines = _native_lines(text, spans, at, textpage, conv)
                rects = _drawn(lines, frame.size)
                in_text = _in_text([line for line, _covered in lines] + [box for _w, box in runs],
                                   textpage, [i for indices in at.values() for i in indices], conv,
                                   page.get_rotation())
        finally:
            textpage.close()
    finally:
        bitmap.close()
    draw = ImageDraw.Draw(frame)
    for box, _covered in rects:
        draw.rectangle((box[0], box[1], box[2] - 1, box[3] - 1), fill=(0, 0, 0))
    return frame, rects, runs, conv, [line for line, _covered in lines], in_text


# --- gap T71: pages that stay vector -----------------------------------------------------

ALT_TEXT_KEYS = {"ActualText", "Alt", "E"}  # marked-content text a viewer may show or copy
# A vector page keeps only these keys: no annotations, thumbnail, metadata or piece info.
PAGE_KEYS = {"/Type", "/Parent", "/MediaBox", "/CropBox", "/BleedBox", "/TrimBox", "/ArtBox",
             "/Resources", "/Contents", "/Rotate", "/UserUnit", "/Group"}
PointRun = tuple[str, tuple[float, float, float, float]]  # a word, (left, bottom, right, top) in points


def _addr(handle: Any) -> int:
    import ctypes

    return ctypes.cast(handle, ctypes.c_void_p).value or 0


def _carries_alt_text(obj: Any) -> bool:
    """A page object inside marked content with /ActualText, /Alt or /E."""
    import ctypes

    import pypdfium2.raw as pdfium_c

    for m in range(max(pdfium_c.FPDFPageObj_CountMarks(obj.raw), 0)):
        mark = pdfium_c.FPDFPageObj_GetMark(obj.raw, m)
        for k in range(max(pdfium_c.FPDFPageObjMark_CountParams(mark), 0)):
            size = ctypes.c_ulong(0)  # in bytes; the key is UTF-16LE
            pdfium_c.FPDFPageObjMark_GetParamKey(mark, k, None, 0, ctypes.byref(size))
            buffer = (ctypes.c_ushort * max(size.value // 2, 1))()
            pdfium_c.FPDFPageObjMark_GetParamKey(mark, k, buffer, size.value, ctypes.byref(size))
            key = bytes(buffer)[:size.value].decode("utf-16-le", "replace").rstrip("\x00")
            if key in ALT_TEXT_KEYS:
                return True
    return False


def _form_pages(data: bytes) -> set[int]:
    """Pages whose resources hold a Form XObject (drawn or not)."""
    from pypdf import PdfReader

    found = set()
    for index, page in enumerate(PdfReader(io.BytesIO(data)).pages):
        resources = page.get("/Resources")
        xobjects = resources.get_object().get("/XObject") if resources else None
        if xobjects and any(xobjects.get_object()[name].get_object().get("/Subtype") == "/Form"
                            for name in xobjects.get_object()):
            found.add(index)
    return found


def _to_points(runs: list[Run], conv: Any) -> list[PointRun]:
    out = []
    for word, (left, top, right, bottom) in runs:
        (x0, y0), (x1, y1) = conv.to_page(left, top), conv.to_page(right, bottom)
        out.append((word, (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))))
    return out


def _page_text(page: Any) -> str:
    textpage = page.get_textpage()
    try:
        return _read(str(textpage.get_text_range()))
    finally:
        textpage.close()


def _vector_page(page: Any, text: str, spans: "list[Span]", frame: Image.Image, rects: list[Rect],
                 conv: Any) -> tuple[list[PointRun], str] | None:
    """Take the text objects holding a redacted character out of the page, put an image patch
    of the redacted frame (box drawn) over each one's area, and return (the kept words of those
    objects, in points; the page's remaining text). None, with the page untouched: use the
    whole-page image."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c

    if page.get_rotation() % 360:
        return None
    top = {_addr(o.raw): o for o in page.get_objects(max_depth=0)}
    if any(o.type == pdfium_c.FPDF_PAGEOBJ_TEXT and _carries_alt_text(o) for o in top.values()):
        return None
    textpage = page.get_textpage()
    try:
        at = _char_map(text, textpage)
        owner = [_addr(pdfium_c.FPDFText_GetTextObject(textpage, i))
                 for i in range(textpage.count_chars())]
        covered = {offset for span in spans for offset in range(span.start, span.end)}
        removed = {owner[i] for offset in covered for i in at.get(offset, [])}
        if not removed or not removed <= set(top):
            return None  # a redacted character inside a Form XObject, or not found
        in_removed = {offset for offset, indexes in at.items()
                      if indexes and all(owner[i] in removed for i in indexes)}
        runs = _native_runs(text, spans, at, textpage, conv, only=in_removed)
        remaining = "".join(_unicode(textpage, i)
                            for i in range(textpage.count_chars()) if owner[i] not in removed)
    finally:
        textpage.close()

    width, height = frame.size
    patches: list[tuple[int, int, int, int]] = []
    for handle in removed:
        left, bottom, right, top_ = top[handle].get_bounds()
        (x0, y0), (x1, y1) = conv.to_bitmap(left, top_), conv.to_bitmap(right, bottom)
        patches.append((max(0, int(min(x0, x1)) - PAD), max(0, int(min(y0, y1)) - PAD),
                        min(width, int(max(x0, x1)) + PAD + 1), min(height, int(max(y0, y1)) + PAD + 1)))
    for box, _covered in rects:  # every box inside a patch, whatever the objects' bounds say
        if not any(p[0] <= box[0] and p[1] <= box[1] and box[2] <= p[2] and box[3] <= p[3]
                   for p in patches):
            patches.append((box[0], box[1], box[2], box[3]))
    if any(not _inside(run, [(p, "") for p in patches]) for run in runs):
        return None  # a kept word outside the patches: its glyphs are gone; image page instead

    for handle in removed:
        page.remove_obj(top[handle])
    for x0, y0, x1, y1 in patches:
        image = pdfium.PdfImage.new(page.pdf)
        image.set_bitmap(pdfium.PdfBitmap.from_pil(frame.crop((x0, y0, x1, y1))))
        (lx, ty), (rx, by) = conv.to_page(x0, y0), conv.to_page(x1, y1)
        image.set_matrix(pdfium.PdfMatrix(rx - lx, 0, 0, ty - by, lx, by))
        page.insert_obj(image)
    page.gen_content()
    return _to_points(runs, conv), remaining


# --- gap T69: the invisible text layer ---------------------------------------------------

GLYPHS_PER_FONT = 255  # one-byte codes 1..255 in each Type 3 font
_GLYPH_WIDTH = 500  # in glyph space (FontMatrix 0.001): each character half an em wide


def _inside(run: Run, rects: list[Rect]) -> bool:
    """A word's centre lies in a box: it would be text under a redaction."""
    x, y = (run[1][0] + run[1][2]) / 2, (run[1][1] + run[1][3]) / 2
    return any(box[0] <= x < box[2] and box[1] <= y < box[3] for box, _covered in rects)


def _in_text(boxes: list[Line], textpage: Any, indices: list[int], conv: Any,
             rotation: int) -> InText:
    """gap T147: each pixel box in the frame where the page's text runs along x: the page's own
    coordinates (points), turned a quarter when its characters run along the page's y (a landscape
    page: /Rotate 90 or 270 with its content turned back by a transform); and whether the text
    reads upright in the picture: its characters' turn and the page's /Rotate (`rotation`,
    clockwise) cancel out. The direction is the characters' angle (PDFium's
    FPDFText_GetCharAngle, which includes every transform), and must be one quarter for every
    character drawn on the page; else (mixed or slanted text, or an angle PDFium cannot give)
    None. Taken while the page is open."""
    import pypdfium2.raw as pdfium_c

    turns = set()
    for index in indices:
        if pdfium_c.FPDFText_IsGenerated(textpage.raw, index) != 0:
            continue
        angle = pdfium_c.FPDFText_GetCharAngle(textpage.raw, index)
        if angle < 0:
            return None
        quarters = math.degrees(angle) / 90
        if abs(quarters - round(quarters)) > 1 / 90:  # more than a degree off a quarter turn
            return None
        turns.add(round(quarters) % 4)
    if not turns or len({turn % 2 for turn in turns}) != 1:
        return None
    along_y = min(turns) % 2 == 1
    out: dict[tuple[float, ...], Line] = {}
    for box in boxes:
        (x0, y0), (x1, y1) = conv.to_page(box[0], box[1]), conv.to_page(box[2], box[3])
        left, bottom, right, top = min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
        out[box] = (bottom, left, top, right) if along_y else (left, bottom, right, top)
    return TextFrame(out, turns == {(-rotation // 90) % 4})


def _under_box(run: Run, rects: list[Rect], lines: list[Line] | None = None,
               in_text: InText = None) -> bool:
    """gap T147: a kept word that refuses the copy as text under a box: its centre inside a box
    drawn, unless, on a page read as text (`lines`, one per box) and on that box's line, (1) it is
    leader characters only (`_` `.` `-`: a form's fill-in line the value is printed on), or (2) it
    has no letter, digit or combining mark and its centre is past the value's characters (the box
    is padded past them, so a mark written right after a value has its centre inside the box but
    beside the value). Any other kept word under a box is refused: only `_` `.` `-` may lie under
    a box (the user's decisions, 2026-12-07 and 2026-12-08). The line of (1) is judged in the
    text's own frame when it is known (`in_text`, from `_in_text`; else in the picture): on a page
    turned 90 or 270 degrees with its content drawn unturned the text runs down the picture, and
    each of the value's characters is a box of its own; with its content turned back (a landscape
    page) the text runs along the page's y. (2) applies only where the text reads upright in the
    picture (`in_text.upright`), and is judged there; anywhere else, or where the characters' angle
    is not known, a mark under a box is refused (the user's decision, 2026-12-08: "Refuse marks on
    turned pages")."""
    word, (x0, y0, x1, y1) = run
    x, y = (x0 + x1) / 2, (y0 + y1) / 2
    for index, (box, _covered) in enumerate(rects):
        if not (box[0] <= x < box[2] and box[1] <= y < box[3]):
            continue
        line = lines[index] if lines is not None else None
        if line is None:
            return True
        if word and set(word) <= LEADERS and (
                _same_line(in_text.boxes[line], in_text.boxes[run[1]]) if in_text is not None
                else _same_line(line, run[1])):
            continue  # (1) a fill-in line under the value
        if (in_text is not None and in_text.upright and _same_line(line, run[1])
                and not line[0] <= x < line[2]
                and not any(unicodedata.category(c)[0] in "LNM" for c in word)):
            continue  # (2) a mark beside the value's characters, not over them
        return True
    return False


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


def _image_points(runs: list[Run], size: tuple[int, int]) -> list[PointRun]:
    """Pixel boxes of a page image rendered at SCALE, in that image page's points."""
    height = size[1] / SCALE
    return [(word, (left / SCALE, height - bottom / SCALE, right / SCALE, height - top / SCALE))
            for word, (left, top, right, bottom) in runs]


def _layer_pdf(runs: list[PointRun], size: tuple[float, float]) -> bytes:
    """A one-page PDF of `size` points holding only `runs` as invisible text (render mode 3,
    glyphs that draw nothing), each word stretched over its box (left, bottom, right, top, in
    the points of the page it is merged onto). Fonts: Type 3, up to GLYPHS_PER_FONT characters
    each, with a ToUnicode map."""
    width, height = size
    # A word followed by another on the same line gets a space after it, so copied or
    # extracted text keeps its words apart ("Alex Morgan", not "AlexMorgan").
    def flipped(box: tuple[float, ...]) -> tuple[float, ...]:  # as a pixel box, for _same_line
        return (box[0], -box[3], box[2], -box[1])

    spaced = [i + 1 < len(runs) and _same_line(flipped(runs[i][1]), flipped(runs[i + 1][1]))
              and runs[i + 1][1][0] >= runs[i][1][0] for i in range(len(runs))]
    chars = list(dict.fromkeys([c for word, _box in runs for c in word] + ([" "] if any(spaced) else [])))
    fonts = [chars[i:i + GLYPHS_PER_FONT] for i in range(0, len(chars), GLYPHS_PER_FONT)]
    code = {c: (i // GLYPHS_PER_FONT, i % GLYPHS_PER_FONT + 1) for i, c in enumerate(chars)}

    ops = ["BT", "3 Tr"]
    for (word, (left, bottom, right, top)), space in zip(runs, spaced):
        font_size = max(top - bottom, 1.0)
        span = right - left
        scaling = max(100 * span / (len(word) * _GLYPH_WIDTH / 1000 * font_size), 1.0)
        ops.append(f"{scaling:.2f} Tz 1 0 0 1 {left:.2f} {bottom:.2f} Tm")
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

    boxes: dict[int, list[Rect]] = {}
    sizes: dict[int, tuple[int, int]] = {}
    layers: dict[int, str] = {}
    # gap T71: per page, ("vector", its layer words in points) or ("image", its one-page PDF)
    built: dict[int, tuple[str, Any]] = {}
    form_pages = _form_pages(data)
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
                lines: list[Line] | None = None  # gap T147: known on a page read as text
                in_text: InText = None  # gap T147: boxes in the text's own frame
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
                    frame, rects, runs, conv, lines, in_text = _native_frame(
                        page, segment.text, by_page.get(locus, []))
                    if index not in form_pages:  # gap T71: keep the page vector if it can
                        if locus not in by_page:  # nothing to redact: the page as it is
                            built[index] = ("vector", [])
                            layers[index] = _page_text(page)
                        else:
                            vector = _vector_page(page, segment.text, by_page[locus], frame,
                                                  rects, conv)
                            if vector is not None:
                                kept, remaining = vector
                                built[index] = ("vector", kept)
                                layers[index] = remaining + "".join(w for w, _box in kept)
            finally:
                page.close()
            if rects:
                boxes[index] = rects
            # never kept text under a box, but leader characters (gap T147)
            if any(_under_box(run, rects, lines, in_text) for run in runs):
                raise RedactionError("verification_failed", DETAIL_KEPT_TEXT_UNDER_BOX)  # gap T146
            sizes[index] = frame.size
            if index in built:
                continue
            layers[index] = "".join(word for word, _box in runs)
            single = io.BytesIO()
            frame.save(single, format="PDF", resolution=72.0 * SCALE)
            built[index] = ("image", (single.getvalue(), _image_points(runs, frame.size),
                                      (frame.size[0] / SCALE, frame.size[1] / SCALE)))
        edited = io.BytesIO()
        source.save(edited)  # the vector pages as PDFium left them
    except RedactionError:
        raise
    except Exception:
        raise RedactionError("pdf_unreadable") from None
    finally:
        source.close()

    try:
        writer = PdfWriter()  # pages only: no catalog entries, outlines, forms or attachments
        vector_pages = PdfReader(edited).pages
        for index in range(len(built)):
            kind, held = built[index]
            if kind == "vector":
                out_page, words = vector_pages[index], held
                box = out_page.mediabox
                size = (float(box.right), float(box.top))
            else:
                image_bytes, words, size = held
                out_page = PdfReader(io.BytesIO(image_bytes)).pages[0]
            if words:  # gap T69: the text that was not redacted, invisible and searchable
                out_page.merge_page(PdfReader(io.BytesIO(_layer_pdf(words, size))).pages[0])
            # gap T71: no annotations, thumbnail or metadata. Before add_page, which copies
            # everything a page refers to into the copy (an annotation's note included).
            for key in list(out_page.keys()):
                if key not in PAGE_KEYS:
                    del out_page[key]
            writer.add_page(out_page)
        buffer = io.BytesIO()
        writer.write(buffer)
    except Exception:
        raise RedactionError("pdf_unreadable") from None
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
    from pypdf import PdfReader

    from .redact import RedactionError

    # gap T71: each page carries only the allowed keys (no annotations, thumbnail, metadata)
    # gap T146: each check below says which refused the copy (a fixed detail code)
    if any(set(page.keys()) - PAGE_KEYS for page in PdfReader(io.BytesIO(output)).pages):
        raise RedactionError("verification_failed", DETAIL_PAGE_KEYS_LEFT)
    copy = pdfium.PdfDocument(output)
    try:
        if len(copy) != len(sizes):
            raise RedactionError("verification_failed", DETAIL_PAGE_COUNT_CHANGED)
        for index in range(len(copy)):
            page = copy[index]
            textpage = page.get_textpage()
            read = _plain_text(_read(textpage.get_text_range()))
            textpage.close()
            page.close()
            # gap T106: the copy is read by position, the layer was written in the scan's
            # order: the same characters, whole blocks at most moved (`_aligned`)
            if _aligned(_plain_text(layers.get(index, "")), read) is None:
                raise RedactionError("verification_failed", DETAIL_TEXT_LAYER_MISMATCH)
        for index, rects in boxes.items():
            page = copy[index]
            bitmap = page.render(scale=SCALE)
            frame = bitmap.to_pil().convert("RGB")
            bitmap.close()
            page.close()
            if any(abs(a - b) > 2 for a, b in zip(frame.size, sizes[index])):
                raise RedactionError("verification_failed", DETAIL_PAGE_SIZE_CHANGED)
            for box, _covered in rects:
                inner = (box[0] + PAD, box[1] + PAD, box[2] - PAD, box[3] - PAD)
                if inner[2] <= inner[0] or inner[3] <= inner[1] or not _is_black(
                        frame.crop(inner), lossy=True):
                    raise RedactionError("verification_failed", DETAIL_BOX_NOT_BLACK)
            if lang is None:
                continue
            for read, (left, top, right, bottom) in _words(frame, lang):
                x, y = (left + right) / 2, (top + bottom) / 2
                if any(box[0] <= x < box[2] and box[1] <= y < box[3] and _legible(read, covered)
                       for box, covered in rects):
                    raise RedactionError("residual_detection")
    finally:
        copy.close()
