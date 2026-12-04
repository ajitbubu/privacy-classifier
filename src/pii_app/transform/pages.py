"""web W40 (K6): one page of an image or a PDF as it looks, with its detections placed.

Detection Review and the redaction job's side by side show a file's text (W33, W34, W38).
An image or a scanned page has no text to show until it is read, so for these formats a
reviewer can see the page itself, one page per request:

  before  the page as the file has it, with every detected value painted out here, on
          the server. The browser draws the value's shape and its label over the spot, so
          the pixels of a detected value never leave the server;
  after   the page as the redacted copy will hold it, drawn as the writers draw it
          (redact_image, redact_pdf): a black box over what is redacted, whatever the
          style (PRD X9), and on a PDF page read as text, its pictures left out. A kept
          value is painted out here too; the browser marks it as left as is.

Positions are never searched for. The page is read again as the scan read it (Tesseract
for an image or a page read with OCR, PDFium for a page read as text), its text must be
the scan's (the keyed digest in scan_files.segment_digests), and the writers' own placement
code (redact_image.placements, redact_pdf._native_rects) puts each detection on it. A page
that now reads differently is not shown (source_map_mismatch), never guessed at.

The page shows all the text the scan did not flag, so it is the original (K6): reviewers
and admins only, on request, built in an isolated child, never stored, and the view
recorded without values (routes.get_file_page). Boxes are fractions of the page.

web W95 (K1 departure, decided by the user 2026-12-03): `values`, a reviewer's Show Values,
leaves the found values as the file has them, on both pictures (the copy still blacks out
what it redacts). Only in the pictures: the JSON keeps shapes. Recorded as values_viewed.
"""

import base64
import hmac
import io
import logging
import multiprocessing
import warnings
from typing import Any

from PIL import Image, ImageDraw

from ..audit.shape import shape_text
from ..extract.core import MAX_BYTES, MAX_PIXELS, _heif_opener, ocr_image
from ..extract.isolation import run_isolated, set_memory_limit
from ..schema import ScanError
from ..settings import load_settings
from ..store.storage import EncryptedStorage, ObjectAccess, StorageError, segment_digest
from ..store.store import Store
from .document import file_detections
from .preview import PREVIEW_POLL_SECONDS, PreviewLimits, pdf_texts
from .redact import RedactionError, Span, merge_spans
from .redact_image import IMAGE_FORMATS, Rect, black_out, placements
from .redact_pdf import SCALE, _char_map, _native_frame, _native_rects

log = logging.getLogger(__name__)

# web W109: the images that are scanned but have no redacted copy (web W18, W108) are shown
# as pages too, for review; their "after" picture is None (format_not_supported).
VIEW_IMAGES = {**IMAGE_FORMATS, ".bmp": "BMP", ".gif": "GIF", ".webp": "WEBP",
               ".heic": "HEIF", ".heif": "HEIF"}
PAGE_FORMATS = frozenset(VIEW_IMAGES) | {".pdf"}
DISPLAY_MAX = 1600  # the longest side of a page image sent to the browser, in pixels
PAINT = (255, 255, 255)  # what a detected value is painted out with on screen

# (start, end, kept) of a detection, and (start, end) of what the writer redacts
Placed = tuple[int, int, bool]


def _locus(extension: str, page: int) -> str:
    return f"image/frame/{page}" if extension in VIEW_IMAGES else f"pdf/page/{page}"


def _read_as_scanned(check: tuple[bytes, str | None] | None, locus: str, text: str) -> bool:
    """Whether this is the text the scan read here. `check` is (key, recorded digest);
    None for a file scanned before digests were recorded, which keeps the other checks."""
    if check is None:
        return True
    key, recorded = check
    return recorded is not None and hmac.compare_digest(recorded, segment_digest(key, locus, text))


def _span(locus: str, start: int, end: int) -> Span:
    return Span(locus, start, end, "", "blackout")  # placement reads the offsets only


def _image_frame(data: bytes, extension: str, page: int) -> tuple[int, Image.Image]:
    """(frames in the file, this frame as pixels), as the image writer reads it."""
    if VIEW_IMAGES[extension] == "HEIF":
        _heif_opener()  # web W108: format_extra_missing without the `heic` extra
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data)) as image:
            if image.format != VIEW_IMAGES[extension]:
                raise RedactionError("image_unreadable")
            count = getattr(image, "n_frames", 1)
            if page > count:
                raise RedactionError("page_not_found")
            image.seek(page - 1)
            frame = Image.new("RGB", image.size)
            frame.paste(image.convert("RGB"))
    return count, frame


def _ocr_placed(frame: Image.Image, locus: str, spans: list[Placed],
                redactions: list[tuple[int, int]], check: tuple[bytes, str | None] | None,
                lang: str) -> tuple[str, list[list[Rect]], list[list[Rect]]]:
    """A page read with OCR: its text, as the scan read it, and the writer's word boxes."""
    if load_settings().ocr_engine != "tesseract":
        raise RedactionError("image_redaction_needs_tesseract")  # only Tesseract gives boxes
    text = ocr_image(frame, lang)
    if not _read_as_scanned(check, locus, text):
        raise RedactionError("source_map_mismatch")
    wanted = [_span(locus, s, e) for s, e, _kept in spans if e <= len(text)]
    wanted += [_span(locus, s, e) for s, e in redactions]
    placed = placements(frame, text, wanted, lang) if wanted else []
    count = len(wanted) - len(redactions)
    return text, placed[:count], placed[count:]


def _pdf_page(data: bytes, page: int, locus: str, spans: list[Placed],
              redactions: list[tuple[int, int]], check: tuple[bytes, str | None] | None,
              ) -> tuple[int, str, Image.Image, Image.Image | None, str | None, str,
                         list[list[Rect]], list[list[Rect]]]:
    """(pages, method, before frame, after frame or None, why not, text, detection boxes,
    redaction boxes) for one PDF page, read as the scan read it."""
    import pypdfium2 as pdfium

    settings = load_settings()
    try:
        native = pdf_texts(data).get(locus)
    except ScanError:
        native = None  # no page has text: every page was read with OCR, or not at all
    document = pdfium.PdfDocument(data)
    try:
        count = len(document)
        if page > count:
            raise RedactionError("page_not_found")
        pdf_page = document[page - 1]
        try:
            width, height = pdf_page.get_size()
            if width * height * SCALE * SCALE > MAX_PIXELS:
                raise RedactionError("pdf_render_pixel_limit")
            if native is not None and native.strip() and _read_as_scanned(check, locus, native):
                bitmap = pdf_page.render(scale=SCALE, draw_annots=False, may_draw_forms=False)
                try:
                    before = bitmap.to_pil().convert("RGB")
                    textpage = pdf_page.get_textpage()
                    try:
                        conv = bitmap.get_posconv(pdf_page)
                        # mapped only when something is placed, as before (gap T69 shares the map)
                        at = _char_map(native, textpage) if spans or redactions else {}
                        boxes = [_native_rects(native, [_span(locus, s, e)], at, textpage, conv,
                                               before.size)
                                 if e <= len(native) else [] for s, e, _kept in spans]
                        red = [_native_rects(native, [_span(locus, s, e)], at, textpage, conv,
                                             before.size)
                               for s, e in redactions]
                    finally:
                        textpage.close()
                finally:
                    bitmap.close()
                after: Image.Image | None
                try:  # the writer's own page: pictures left out, black boxes drawn
                    after, _, _, _ = _native_frame(pdf_page, native,
                                                [_span(locus, s, e) for s, e in redactions])
                    why = None
                except RedactionError as exc:
                    after, why = None, exc.code
                return count, "pdf_native", before, after, why, native, boxes, red
            scanned_with_ocr = check is not None and check[1] is not None
            if scanned_with_ocr or (check is None and spans):
                if not (settings.ocr and settings.ocr_engine == "tesseract"):
                    raise RedactionError("image_redaction_needs_tesseract")
                bitmap = pdf_page.render(scale=SCALE)  # as the scan rendered it
                try:
                    before = bitmap.to_pil().convert("RGB")
                finally:
                    bitmap.close()
                text, boxes, red = _ocr_placed(before, locus, spans, redactions, check,
                                               settings.ocr_lang)
                after = before.copy()
                black_out(after, (box for touched in red for box in touched))
                return count, "pdf_ocr", before, after, None, text, _aligned(spans, text, boxes), red
            if spans:  # findings on a page with no text read now: nothing to place them by
                raise RedactionError("source_map_mismatch")
            bitmap = pdf_page.render(scale=SCALE, draw_annots=False, may_draw_forms=False)
            try:
                picture = bitmap.to_pil().convert("RGB")
            finally:
                bitmap.close()
            return count, "pdf_picture", picture, picture.copy(), None, "", [], []
        finally:
            pdf_page.close()
    finally:
        document.close()


def _aligned(spans: list[Placed], text: str, boxes: list[list[Rect]]) -> list[list[Rect]]:
    """Boxes per detection, in the detections' order: none for one past the text's end."""
    found = iter(boxes)
    return [next(found) if e <= len(text) else [] for _s, e, _kept in spans]


def _fraction(box: Rect, size: tuple[int, int]) -> list[float]:
    width, height = size
    return [round(box[0] / width, 5), round(box[1] / height, 5),
            round(box[2] / width, 5), round(box[3] / height, 5)]


def _encoded(frame: Image.Image) -> bytes:
    """The page as a JPEG for the screen, its longest side at most DISPLAY_MAX. Painted
    areas are solid, so nothing of a painted value survives the compression."""
    scale = min(1.0, DISPLAY_MAX / max(frame.size))
    if scale < 1:
        frame = frame.resize((max(1, round(frame.width * scale)), max(1, round(frame.height * scale))),
                             Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    frame.save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def _painted(frame: Image.Image, boxes: list[list[Rect]]) -> None:
    draw = ImageDraw.Draw(frame)
    for touched in boxes:
        for box, _covered in touched:
            draw.rectangle((box[0], box[1], box[2] - 1, box[3] - 1), fill=PAINT)


def render_page(data: bytes, extension: str, page: int, spans: list[Placed],
                redactions: list[tuple[int, int]],
                check: tuple[bytes, str | None] | None, values: bool = False) -> dict[str, Any]:
    """One page, in the child: both pictures, each detection's boxes and shape (never its
    value as text), and what the writer redacts; the values painted out unless `values`
    (web W95). Raises RedactionError or ScanError with a code."""
    locus = _locus(extension, page)
    if extension in VIEW_IMAGES:
        if extension not in IMAGE_FORMATS:
            redactions = []  # web W109: no copy is written, so nothing is redacted in one
        count, before = _image_frame(data, extension, page)
        text = ""
        boxes: list[list[Rect]] = [[] for _ in spans]
        red: list[list[Rect]] = []
        if spans or redactions:  # nothing to place: no need to read the page again
            text, placed, red = _ocr_placed(before, locus, spans, redactions, check,
                                            load_settings().ocr_lang)
            boxes = _aligned(spans, text, placed)
        after: Image.Image | None = None
        method = "image_ocr"
        why: str | None = "format_not_supported"  # web W109: no redacted copy
        if extension in IMAGE_FORMATS:
            after, why = before.copy(), None
            black_out(after, (box for touched in red for box in touched))
    else:
        count, method, before, after, why, text, boxes, red = _pdf_page(
            data, page, locus, spans, redactions, check)
    size = before.size
    shown = before.copy()
    if not values:  # web W95: a reviewer who asked sees them as the file has them
        _painted(shown, boxes)  # every detected value, redacted or kept
    if after is not None:
        if not values:
            _painted(after, [b for b, (_s, _e, kept) in zip(boxes, spans) if kept])
        black_out(after, (box for touched in red for box in touched))  # black wins
    return {
        "pages": count, "method": method, "width": size[0], "height": size[1],
        "before": _encoded(shown), "after": _encoded(after) if after is not None else None,
        "after_reason": why,
        "detections": [{"rects": [_fraction(box, size) for box, _ in touched],
                        "shape": shape_text(text[s:e]) if touched else None}
                       for touched, (s, e, _kept) in zip(boxes, spans)],
        "redactions": [[_fraction(box, size) for box, _ in touched] for touched in red],
    }


def _page_child(conn: Any, source: ObjectAccess, extension: str, page: int, spans: list[Placed],
                redactions: list[tuple[int, int]], digests_known: bool, digest: str | None,
                memory_mb: int, values: bool = False) -> None:
    """Child process: one stored object (not the storage master key), one page."""
    set_memory_limit(memory_mb)
    try:
        check = (source.segment_check_key(), digest) if digests_known else None
        conn.send(("ok", render_page(source.read_all(), extension, page, spans, redactions, check,
                                         values)))
    except (RedactionError, ScanError) as exc:
        conn.send(("failed", exc.code))
    except (StorageError, MemoryError):
        conn.send(("failed", "source_unavailable"))
    except Exception:  # a malformed file: say so, never a half-drawn page
        conn.send(("failed", "page_unreadable"))


PAGE_CHILD = _page_child  # tests replace it


def _unavailable(file: dict[str, Any], page: int, reason: str) -> dict[str, Any]:
    return {"file_id": file["id"], "name": file["display_name"], "page": page, "pages": None,
            "method": None, "width": None, "height": None, "before": None, "after": None,
            "after_reason": None, "detections": [], "redactions": [], "unplaced": [],
            "unavailable_reason": reason}


def page_view(store: Store, storage: EncryptedStorage, scan: dict[str, Any],
              file: dict[str, Any], page: int, limits: PreviewLimits | None = None,
              style: str | None = None, values: bool = False) -> dict[str, Any]:
    """`style`: the redaction job's default style, as file_document takes it (web W34).
    `values`: the found values left as the file has them (web W95)."""
    extension = file["extension"]
    if scan["files_state"] != "present":
        return _unavailable(file, page, "files_deleted")
    if extension not in PAGE_FORMATS:
        return _unavailable(file, page, "format_not_viewable_as_page")
    if file["size_bytes"] > MAX_BYTES:
        return _unavailable(file, page, "file_too_large_to_view")
    limits = limits or PreviewLimits()
    locus = _locus(extension, page)
    by_locus = file_detections(store, scan, file, style)
    found = sorted(by_locus.get(locus, []), key=lambda s: (s["start"], -s["end"]))
    # A PDF's form values are not drawn on the page, and the copy leaves them out (W36).
    unplaced = [dict(s, locus=f"{locus}/form") for s in by_locus.get(f"{locus}/form", [])]
    merged = merge_spans({"locus": locus, "locus_start": s["start"], "locus_end": s["end"],
                          "entity": s["entity"], "decision": s["decision"], "style": s["style"],
                          "label_number": s["label_number"]} for s in found)
    digests = file.get("segment_digests")
    try:
        status, result = run_isolated(
            multiprocessing.get_context("spawn"), PAGE_CHILD,
            (storage.access(file["storage_key"]), extension, page,
             [(s["start"], s["end"], s["decision"] != "redact") for s in found],
             [(m.start, m.end) for m in merged], digests is not None,
             (digests or {}).get(locus), limits.memory_mb, values),
            limits.timeout_s, PREVIEW_POLL_SECONDS)
    except StorageError:
        status, result = "failed", "source_unavailable"
    if status != "ok":
        log.info("page view failed")  # the code only: never the file's name or its text
        return _unavailable(file, page, result if isinstance(result, str) else "source_unavailable")

    detections = []
    for detection, placed in zip(found, result["detections"]):
        detection = {k: v for k, v in detection.items() if k != "label_number"}
        if placed["rects"]:
            detections.append(dict(detection, rects=placed["rects"], shape=placed["shape"]))
        else:
            unplaced.append(dict(detection, locus=locus))
    for detection in unplaced:
        detection.pop("label_number", None)
    redactions = [{"entity": m.entity, "rects": rects,
                   "occurrence_ids": [s["occurrence_id"] for s in found
                                      if s["start"] < m.end and m.start < s["end"]
                                      and s["decision"] == "redact"]}
                  for m, rects in zip(merged, result["redactions"])]
    log.info("page viewed", extra={"scan_id": scan["id"]})
    return {"file_id": file["id"], "name": file["display_name"], "page": page,
            "pages": result["pages"], "method": result["method"],
            "width": result["width"], "height": result["height"],
            "before": base64.b64encode(result["before"]).decode("ascii"),
            "after": (base64.b64encode(result["after"]).decode("ascii")
                      if result["after"] is not None else None),
            "after_reason": result["after_reason"], "detections": detections,
            "redactions": redactions, "unplaced": unplaced, "unavailable_reason": None}
