"""Image redaction (PNG, JPEG, TIFF, BMP, GIF, WEBP, and HEIC/HEIF photos written as JPEG):
solid black boxes over the words of each approved finding. The pixels are replaced, so nothing
is left under the box.

web W122: BMP, GIF and WEBP get copies too. WEBP is written lossless and BMP is lossless, so
their boxes are exactly black; a GIF holds a palette of 256 colours, so its boxes are checked as
near black, as JPEG's are. A GIF's or WEBP's frames are all kept, with their timing.

web W110: a HEIC/HEIF photo (read through the `heic` extra) gets its copy as a JPEG
(WRITTEN_AS): writing HEIC needs an HEVC encoder under the GPL, and the decoder is all we
ship. The copy is named for its type (copy_name: IMG_1.heic -> IMG_1.jpg), re-scanned as a
JPEG, and a photo holding more than one image is refused (image_sequence_not_supported).

A finding in an image is a position in the text OCR read from it. That text
has no place in the picture until the words are found again, so the writer:

  1. extracts the image exactly as the scan did (same OCR engine and language)
     and checks the text is the scan's: its keyed hash must equal the one the
     scan recorded (scan_files.segment_digests), and every span must fit in it;
  2. reads the words with their boxes (Tesseract) and requires the same words,
     in the same order, as that text. Otherwise the file is refused
     (source_map_mismatch): positions are never found by searching for a value;
  3. covers every word a span touches. A span inside a word ("Email:a@b.c,")
     covers the whole word: more is hidden, never less;
  4. saves a new image from pixels only, so metadata is dropped (IMAGE_REMOVALS);
  5. checks the result: each box is black in the saved bytes, and reading the
     saved image again does not find the covered word, or a piece of it, where
     it was (residual_detection). OCR reads a solid box as stray marks ("i!",
     "a"), so the question is whether the original can be read, not whether
     anything can.

Every style is drawn as a black box: asterisks, labels and partial masks are
text, and there is no text to write them into (PRD X9). The caller says so on
the file (redaction_service: image_styles_as_black_boxes).

Limits: Tesseract only (PaddleOCR gives no word boxes here). What OCR did not
read (handwriting, faces, logos, text it missed) is not found and not covered.
"""

import hmac
import io
import re
import warnings
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, cast

from PIL import Image, ImageDraw

from ..extract.core import _DEVANAGARI_DIGITS, extract
from ..extract.ocr import tesseract_input
from ..schema import ScanError
from ..settings import load_settings
from ..store.storage import segment_digest

if TYPE_CHECKING:
    from .redact import Redacted, Span

Rect = tuple[Any, ...]  # a box: PIL or PDFium coordinates

# The images that get a redacted copy, and the format each is read as
IMAGE_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".tif": "TIFF", ".tiff": "TIFF",
                 ".heic": "HEIF", ".heif": "HEIF",
                 ".bmp": "BMP", ".gif": "GIF", ".webp": "WEBP"}  # web W122
# web W122: the formats whose saved boxes are only near black (lossy or a palette)
NEAR_BLACK = {"JPEG", "GIF"}
# web W110: a type with no encoder we ship is written as another
WRITTEN_AS = {".heic": ".jpg", ".heif": ".jpg"}
IMAGE_REMOVALS = ["image metadata (EXIF, comments and embedded profiles)"]
PAD = 2  # pixels added around a word's box: OCR boxes can sit tight on the glyphs
# JPEG is lossy: a black box comes back as nearly black, with ringing at its edges.
JPEG_BLACK = 48
_LOCUS = re.compile(r"^image/frame/(\d+)$")


def copy_extension(extension: str) -> str:
    """The redacted copy's type: the file's own, or the one it is written as (web W110)."""
    return WRITTEN_AS.get(extension, extension)


def copy_name(name: str) -> str:
    """A file's name for its redacted copy: its type's ending changed where the copy is
    written as another type (web W110), else the name as it is."""
    stem, dot, ending = name.rpartition(".")
    written = WRITTEN_AS.get(f".{ending.lower()}") if dot and stem else None
    return f"{stem}{written}" if written else name


def _words(image: Image.Image, lang: str) -> list[tuple[str, tuple[int, int, int, int]]]:
    """(text, box) of each word Tesseract reads, in reading order. The text gets
    the same digit normalization as extraction's. gap T107: Tesseract is given the same
    image as when the scan read the text (tesseract_input); a box read on an enlarged
    image is brought back to the original's pixels, rounded outwards."""
    import pytesseract

    prepared, factor = tesseract_input(image)
    data = pytesseract.image_to_data(prepared, lang=lang, timeout=30,
                                     output_type=pytesseract.Output.DICT)
    return [
        (text.translate(_DEVANAGARI_DIGITS),
         (left // factor, top // factor, -(-(left + width) // factor),
          -(-(top + height) // factor)))
        for text, left, top, width, height in zip(
            data["text"], data["left"], data["top"], data["width"], data["height"])
        if text.strip()
    ]


def _padded(box: tuple[int, int, int, int], size: tuple[int, int]) -> tuple[int, int, int, int]:
    left, top, right, bottom = box
    return (max(0, left - PAD), max(0, top - PAD), min(size[0], right + PAD),
            min(size[1], bottom + PAD))


def _is_black(region: Image.Image, lossy: bool) -> bool:
    limit = JPEG_BLACK if lossy else 0
    extrema = cast(tuple[tuple[int, int], ...], region.convert("RGB").getextrema())
    return all(high <= limit for _low, high in extrema)


def check_source(expected: tuple[bytes, dict[str, str]] | None, texts: dict[str, str],
                 loci: Iterable[str]) -> None:
    """The text read again for each locus a span is in is the text the scan read.

    `expected` is (check key, {locus: digest}) recorded at scan time
    (worker.py); None for a file scanned before digests were recorded, which
    keeps the other checks only. Without this, another OCR engine, language or
    Tesseract version could read different text, and the scan's offsets would
    put boxes on the wrong words."""
    from .redact import RedactionError

    if expected is None:
        return
    check_key, digests = expected
    for locus in sorted(set(loci)):
        recorded = digests.get(locus)
        if recorded is None or locus not in texts or not hmac.compare_digest(
                recorded, segment_digest(check_key, locus, texts[locus])):
            raise RedactionError("source_map_mismatch")


def redact_image(data: bytes, spans: "Iterable[Span]", extension: str, expected: tuple[bytes, dict[str, str]] | None = None
                ) -> "Redacted":
    from .redact import Redacted, RedactionError, _check

    ordered = _check(list(spans))
    settings = load_settings()
    if settings.ocr_engine != "tesseract":
        raise RedactionError("image_redaction_needs_tesseract")
    lang = settings.ocr_lang
    try:
        document = extract(data, f"upload{extension}", ocr=True, ocr_lang=lang)
    except ScanError as exc:
        raise RedactionError(exc.code) from None
    texts = {segment.anchor.path: segment.text for segment in document.segments}

    by_frame: dict[int, "list[Span]"] = {}
    for span in ordered:
        match = _LOCUS.match(span.locus)
        if match is None or span.locus not in texts:
            raise RedactionError("position_unmapped")
        if span.end > len(texts[span.locus]):
            raise RedactionError("position_out_of_range")
        by_frame.setdefault(int(match.group(1)), []).append(span)
    check_source(expected, texts, (span.locus for span in ordered))

    frames, boxes = [], {}
    timing: dict[str, Any] = {}  # web W122: an animation's looping and each frame's timing
    durations: list[int] = []
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                timing = {"loop": image.info["loop"]} if "loop" in image.info else {}
                for index in range(getattr(image, "n_frames", 1)):
                    image.seek(index)
                    image.load()  # a WEBP frame's duration is known once it is loaded
                    if isinstance(image.info.get("duration"), (int, float)):
                        durations.append(int(image.info["duration"]))
                    # Pixels only: a fresh image carries none of the original's metadata.
                    frame = Image.new("RGB", image.size)
                    frame.paste(image.convert("RGB"))
                    number = index + 1
                    if number in by_frame:
                        boxes[number] = _cover(frame, texts[f"image/frame/{number}"],
                                               by_frame[number], lang)
                    frames.append(frame)
    except RedactionError:
        raise
    except Exception:
        raise RedactionError("image_unreadable") from None

    written = IMAGE_FORMATS[copy_extension(extension)]
    if len(frames) > 1 and written == "JPEG" and extension in WRITTEN_AS:
        raise RedactionError("image_sequence_not_supported")  # web W110: a JPEG holds one
    buffer = io.BytesIO()
    options: dict[str, Any] = ({"quality": 95} if written == "JPEG"
                               else {"lossless": True} if written == "WEBP" else {})
    if len(frames) > 1:
        options.update(save_all=True, append_images=frames[1:])
        if written in ("GIF", "WEBP"):
            options.update(timing)
            if len(durations) == len(frames):
                options["duration"] = durations
    frames[0].save(buffer, format=written, **options)
    output = buffer.getvalue()

    _verify(output, boxes, lang, lossy=written in NEAR_BLACK)
    return Redacted(data=output, masked=len(ordered), removals=list(IMAGE_REMOVALS))


def placements(frame: Image.Image, text: str, spans: "list[Span]", lang: str) -> list[list[Rect]]:
    """For each span, (padded box, word) of every word it touches, in reading order. The
    words Tesseract reads must be the text's words; otherwise source_map_mismatch.
    Shared by the writer and the page view (web W40), so both place a span alike."""
    from .redact import RedactionError

    tokens = [(match.start(), match.end(), match.group()) for match in re.finditer(r"\S+", text)]
    words = _words(frame, lang)
    if [token for _start, _end, token in tokens] != [word for word, _box in words]:
        raise RedactionError("source_map_mismatch")
    placed = []
    for span in spans:
        touched = [(_padded(box, frame.size), word)
                   for (start, end, _token), (word, box) in zip(tokens, words)
                   if start < span.end and span.start < end]
        if not touched:
            raise RedactionError("position_unmapped")
        placed.append(touched)
    return placed


def black_out(frame: Image.Image, boxes: Iterable[Rect]) -> None:
    draw = ImageDraw.Draw(frame)
    for box, _covered in boxes:
        # rectangle() includes its far edge; the box is half-open.
        draw.rectangle((box[0], box[1], box[2] - 1, box[3] - 1), fill=(0, 0, 0))


def _cover(frame: Image.Image, text: str, spans: "list[Span]", lang: str) -> list[Rect]:
    """Black out the words each span touches. Returns (box drawn, word covered)."""
    drawn = [box for touched in placements(frame, text, spans, lang) for box in touched]
    black_out(frame, drawn)
    return drawn


def _legible(read: str, covered: str) -> bool:
    """Whether what OCR now reads in a box is the covered word or a piece of it."""
    read = "".join(char for char in read if char.isalnum()).casefold()
    covered = "".join(char for char in covered if char.isalnum()).casefold()
    if not read or not covered:
        return False
    if len(read) < 3 or len(covered) < 3:
        return read == covered  # too short to tell a piece from a stray mark
    return read in covered or covered in read


def _verify(output: bytes, boxes: dict[int, list[Rect]], lang: str, lossy: bool) -> None:
    """On the bytes that will be stored: every box is black, and reading the
    image again does not find a covered word where it was."""
    from .redact import RedactionError

    with Image.open(io.BytesIO(output)) as image:
        for number, drawn in boxes.items():
            image.seek(number - 1)
            frame = image.convert("RGB")
            for box, _covered in drawn:
                if box[2] - box[0] < 1 or box[3] - box[1] < 1 or not _is_black(
                        frame.crop(box), lossy):
                    raise RedactionError("verification_failed")
            for read, (left, top, right, bottom) in _words(frame, lang):
                x, y = (left + right) / 2, (top + bottom) / 2
                if any(box[0] <= x < box[2] and box[1] <= y < box[3] and _legible(read, covered)
                       for box, covered in drawn):
                    raise RedactionError("residual_detection")
