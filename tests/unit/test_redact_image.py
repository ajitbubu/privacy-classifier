"""Image redaction (redact_image.py): black boxes over the words of each
approved finding. Needs the Tesseract binary; images are drawn here from
invented values."""

import io
import shutil
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont
from test_worker import env  # noqa: F401  (fixture)

from pii_app.audit.keys import KeyRing
from pii_app.extract.core import extract
from pii_app.extract.ocr import SMALL_EDGE
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store.store import UploadedFile, canonical_position
from pii_app.transform import redact_image as module
from pii_app.transform.redact import WRITERS, RedactionError, Span, removal_inventory
from pii_app.transform.redact_image import IMAGE_REMOVALS
from pii_app.transform.redaction_service import RedactionService
from pii_app.worker import ScanWorker

pytestmark = pytest.mark.skipif(shutil.which("tesseract") is None,
                                reason="the Tesseract binary is not installed")

EMAIL, PHONE = "alex.morgan@example.com", "+91 98765 43210"
LINES = ["Employee record for Alex Morgan", f"Email: {EMAIL}", f"Phone: {PHONE}", "Notes: none"]


@pytest.fixture(autouse=True)
def rules_only(monkeypatch):
    """The writer reads the OCR settings from the environment, as the worker does."""
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    for name in ("PII_OCR_ENGINE", "PII_OCR_LANG", "PII_OCR"):
        monkeypatch.delenv(name, raising=False)


def page(lines=LINES) -> Image.Image:
    image = Image.new("RGB", (1000, 80 + 60 * len(lines)), "white")
    draw, font = ImageDraw.Draw(image), ImageFont.load_default(size=30)
    for index, line in enumerate(lines):
        draw.text((40, 30 + index * 60), line, fill="black", font=font)
    return image


def encoded(image: Image.Image, fmt: str = "PNG", **options) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format=fmt, **options)
    return buffer.getvalue()


def spans_for(data: bytes, name: str, style: str = "blackout") -> list[Span]:
    spans = []
    for segment_doc in [extract(data, name, ocr=True)]:
        for finding in Pipeline().scan_document(segment_doc):
            locus, start, end = canonical_position(finding.anchor.path, finding.start, finding.end)
            spans.append(Span(locus, start, end, finding.entity, style))
    return sorted(set(spans))


def read(data: bytes, name: str) -> str:
    return " ".join(segment.text for segment in extract(data, name, ocr=True).segments)


@pytest.mark.parametrize("extension, fmt", [(".png", "PNG"), (".jpg", "JPEG"), (".tiff", "TIFF"),
                                            (".bmp", "BMP"), (".gif", "GIF"), (".webp", "WEBP")])  # web W122
def test_values_are_covered_and_the_rest_stays_readable(extension, fmt):
    data = encoded(page(), fmt)
    spans = spans_for(data, f"a{extension}")
    assert {"EMAIL", "PHONE"} <= {span.entity for span in spans}
    redacted = WRITERS[extension](data, spans)

    text = read(redacted.data, f"a{extension}")
    assert EMAIL not in text and "98765" not in text and "43210" not in text
    # (The label beside a box is untouched, but OCR misreads it next to solid
    # black: "Email:" comes back as "Ena". The pixel test below covers it.)
    assert "Employee record" in text and "Notes: none" in text
    with Image.open(io.BytesIO(redacted.data)) as out:
        assert (out.format, out.size) == (fmt, page().size)
    assert redacted.masked == len(spans)
    assert redacted.removals == IMAGE_REMOVALS == removal_inventory(data, extension)


def test_the_pixels_under_a_box_are_gone():
    data = encoded(page())
    [email] = [span for span in spans_for(data, "a.png") if span.entity == "EMAIL"]
    redacted = WRITERS[".png"](data, [email])
    before, after = Image.open(io.BytesIO(data)).convert("RGB"), Image.open(
        io.BytesIO(redacted.data)).convert("RGB")
    changed = [(x, y) for x in range(0, before.width, 4) for y in range(0, before.height, 4)
               if before.getpixel((x, y)) != after.getpixel((x, y))]
    assert changed and all(after.getpixel(point) == (0, 0, 0) for point in changed)
    # Only the email's line changed: the phone was not approved for redaction here.
    assert {y for _x, y in changed} <= set(range(80, 140))
    assert "98765" in read(redacted.data, "a.png")


@pytest.mark.parametrize("style", ["asterisks", "label", "partial"])
def test_every_style_is_drawn_as_a_black_box(style):
    data = encoded(page())
    boxed = WRITERS[".png"](data, spans_for(data, "a.png", style)).data
    assert boxed == WRITERS[".png"](data, spans_for(data, "a.png", "blackout")).data


def test_a_span_inside_a_word_covers_the_whole_word():
    data = encoded(page())
    [email] = [span for span in spans_for(data, "a.png") if span.entity == "EMAIL"]
    inside = email._replace(start=email.start + 3, end=email.end - 3)
    assert EMAIL[-8:] not in read(WRITERS[".png"](data, [inside]).data, "a.png")


def test_metadata_is_dropped():
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    info.add_text("Author", "Asha Rao")
    data = encoded(page(), "PNG", pnginfo=info)
    assert b"Asha Rao" in data
    assert b"Asha Rao" not in WRITERS[".png"](data, spans_for(data, "a.png")).data

    exif = Image.Exif()
    exif[0x013B] = "Asha Rao"  # Artist
    photo = encoded(page(), "JPEG", exif=exif)
    assert b"Asha Rao" in photo
    assert b"Asha Rao" not in WRITERS[".jpg"](photo, spans_for(photo, "a.jpg")).data


def test_a_finding_in_the_second_frame_is_covered_there():
    first, second = page(["Cover sheet", "Nothing personal here"]), page()
    data = encoded(first, "TIFF", save_all=True, append_images=[second])
    spans = spans_for(data, "a.tiff")
    assert spans and {span.locus for span in spans} == {"image/frame/2"}
    redacted = WRITERS[".tiff"](data, spans)
    with Image.open(io.BytesIO(redacted.data)) as out:
        assert out.n_frames == 2
    document = extract(redacted.data, "a.tiff", ocr=True)
    texts = {segment.anchor.path: segment.text for segment in document.segments}
    assert "Cover sheet" in texts["image/frame/1"]
    assert EMAIL not in texts["image/frame/2"] and "Notes: none" in texts["image/frame/2"]


def test_positions_outside_the_image_text_are_refused():
    data = encoded(page())
    for span, code in ((Span("image/frame/1", 0, 99_999, "EMAIL", "blackout"), "position_out_of_range"),
                       (Span("image/frame/7", 0, 5, "EMAIL", "blackout"), "position_unmapped"),
                       (Span("text", 0, 5, "EMAIL", "blackout"), "position_unmapped")):
        with pytest.raises(RedactionError) as error:
            WRITERS[".png"](data, [span])
        assert error.value.code == code


def test_words_that_do_not_match_the_scans_text_refuse_the_file(monkeypatch):
    """Positions are never found by searching: if the words read with boxes are
    not the scan's words, in order, nothing is drawn."""
    data = encoded(page())
    spans = spans_for(data, "a.png")
    real = module._words
    monkeypatch.setattr(module, "_words", lambda image, lang: real(image, lang)[1:])
    with pytest.raises(RedactionError) as error:
        WRITERS[".png"](data, spans)
    assert error.value.code == "source_map_mismatch"


def test_only_tesseract_can_place_the_boxes(monkeypatch):
    monkeypatch.setattr(module, "load_settings",
                        lambda: Settings(provider="none", ocr_engine="paddle"))
    with pytest.raises(RedactionError) as error:
        WRITERS[".png"](encoded(page()), [Span("image/frame/1", 0, 5, "EMAIL", "blackout")])
    assert error.value.code == "image_redaction_needs_tesseract"


def test_a_box_that_was_not_drawn_fails_the_check(monkeypatch):
    data = encoded(page())
    spans = spans_for(data, "a.png")
    monkeypatch.setattr(ImageDraw.ImageDraw, "rectangle", lambda *args, **kwargs: None)
    with pytest.raises(RedactionError) as error:
        WRITERS[".png"](data, spans)
    assert error.value.code == "verification_failed"  # the pixels are not black

    monkeypatch.setattr(module, "_is_black", lambda region, lossy: True)
    with pytest.raises(RedactionError) as error:
        WRITERS[".png"](data, spans)
    assert error.value.code == "residual_detection"   # and the words can still be read


def test_an_image_is_scanned_approved_redacted_and_verified(env):  # noqa: F811
    store, storage = env
    scan_id = store.create_draft_scan("Q3 records", "alex", retention_days=7)
    with storage.writer(scan_id) as writer:
        writer.write(encoded(page()))
    store.add_scan_file(scan_id, UploadedFile(
        display_name="scan.png", extension=".png", size_bytes=writer.result.size_bytes,
        content_sha256=writer.result.sha256, storage_key=writer.result.storage_key))
    store.queue_scan(scan_id, {"pack": "DPDP_INDIA"}, "cfg")
    settings = Settings(provider="none", ocr=True, file_timeout_seconds=60)
    ScanWorker(store, storage, Pipeline(), KeyRing("k1", {"k1": b"k" * 32}), settings,
               poll_seconds=0.1).run_once()
    [file] = store.list_scan_files(scan_id)
    assert (file["stage"], file["coverage"]) == ("done", "scanned") and file["findings_count"] >= 2
    assert file["removals"] == IMAGE_REMOVALS  # shown before approval

    service = RedactionService(store, storage, Pipeline(), poll_seconds=0.05)
    service.approve(scan_id, "alex", "label", store.snapshot_hashes(scan_id, "label"),
                    {file["id"]: file["removals"]})
    service.run_once()
    [output] = service.outputs(scan_id)["files"]
    # Verified, and the result says the label style was drawn as boxes (PRD X9).
    assert (output["status"], output["reason_code"]) == ("verified", "image_styles_as_black_boxes")
    text = read(storage.read_all(output["output_key"]), "scan.png")
    assert EMAIL not in text and "98765" not in text and "Notes: none" in text


HEIC = Path(__file__).resolve().parents[1] / "fixtures" / "photo.heic"  # web W108's fixture


# web W110: an iPhone photo's copy is a JPEG (no HEIC encoder is shipped), its values boxed,
# checked against the scan's text and read back as a JPEG
def test_a_heic_photo_is_written_as_a_jpeg():
    pytest.importorskip("pi_heif")
    data = HEIC.read_bytes()
    spans = spans_for(data, "a.heic")
    assert "PHONE" in {span.entity for span in spans}
    out = WRITERS[".heic"](data, spans, expected=(CHECK_KEY, digests_for(data, "a.heic")))
    assert out.data[:3] == b"\xff\xd8\xff"  # JPEG
    with Image.open(io.BytesIO(out.data)) as image:
        assert image.format == "JPEG" and not image.info.get("exif")
    text = read(out.data, "a.jpg")
    assert "555-123-4567" not in text and "Asha" in text
    assert removal_inventory(data, ".heic") == IMAGE_REMOVALS


# web W110: a photo holding more than one image can't be one JPEG: refused, never cut
def test_a_heic_holding_more_than_one_image_is_refused(monkeypatch):
    pytest.importorskip("pi_heif")
    data = HEIC.read_bytes()
    spans = spans_for(data, "a.heic")
    from pi_heif.as_plugin import HeifImageFile

    monkeypatch.setattr(HeifImageFile, "n_frames", 2)  # the photo again as a second image
    monkeypatch.setattr(HeifImageFile, "seek", lambda self, index: None)
    with pytest.raises(RedactionError) as error:
        WRITERS[".heic"](data, [s for s in spans if s.locus == "image/frame/1"])
    assert error.value.code == "image_sequence_not_supported"


# web W110: a HEIC photo uploaded, scanned, approved, redacted and verified as a JPEG, the
# download named for its type
def test_a_heic_upload_gets_a_verified_jpeg_copy(env):  # noqa: F811
    pytest.importorskip("pi_heif")
    from pii_app.transform.redaction_service import _member_names

    store, storage = env
    scan_id = store.create_draft_scan("Photos", "alex", retention_days=7)
    with storage.writer(scan_id) as writer:
        writer.write(HEIC.read_bytes())
    store.add_scan_file(scan_id, UploadedFile(
        display_name="IMG_1022.heic", extension=".heic", size_bytes=writer.result.size_bytes,
        content_sha256=writer.result.sha256, storage_key=writer.result.storage_key))
    store.queue_scan(scan_id, {"pack": "DPDP_INDIA"}, "cfg")
    ScanWorker(store, storage, Pipeline(), KeyRing("k1", {"k1": b"k" * 32}),
               Settings(provider="none", ocr=True, file_timeout_seconds=60),
               poll_seconds=0.1).run_once()
    [file] = store.list_scan_files(scan_id)
    assert file["stage"] == "done" and file["findings_count"] >= 1
    assert file["segment_digests"]  # recorded at scan time, as for any image (BOXED)

    service = RedactionService(store, storage, Pipeline(), poll_seconds=0.05)
    service.approve(scan_id, "alex", "blackout", store.snapshot_hashes(scan_id, "blackout"),
                    {file["id"]: file["removals"]})
    service.run_once()
    [output] = service.outputs(scan_id)["files"]
    assert output["status"] == "verified", output["reason_code"]
    assert "555-123-4567" not in read(storage.read_all(output["output_key"]), "copy.jpg")
    name, _chunks = service.open_output(scan_id, file["id"])
    assert name == "IMG_1022.jpg" == _member_names([output])[0]


# --- the scan's own text, checked by its keyed hash ---------------------------------------
# TODOS (2026-11-16 /review of PR #2): offsets were placed on a fresh OCR reading without
# checking that it read the scan's text; another engine, language or Tesseract version
# could put the boxes on the wrong words.

CHECK_KEY = b"c" * 32


def digests_for(data: bytes, name: str, key: bytes = CHECK_KEY) -> dict[str, str]:
    from pii_app.store.storage import segment_digest

    return {s.anchor.path: segment_digest(key, s.anchor.path, s.text)
            for s in extract(data, name, ocr=True).segments}


def test_text_that_matches_the_scans_hash_is_redacted():
    data = encoded(page())
    out = WRITERS[".png"](data, spans_for(data, "a.png"),
                          expected=(CHECK_KEY, digests_for(data, "a.png")))
    assert EMAIL not in read(out.data, "a.png")


def test_text_read_differently_from_the_scan_refuses_the_file():
    from pii_app.store.storage import segment_digest

    data = encoded(page())
    spans = spans_for(data, "a.png")
    # What another OCR pass might have read: the same words but one.
    other = read(data, "a.png").replace("record", "recard")
    for expected in ((CHECK_KEY, {"image/frame/1": segment_digest(CHECK_KEY, "image/frame/1", other)}),
                     (CHECK_KEY, {}),  # nothing recorded for that frame
                     (b"d" * 32, digests_for(data, "a.png"))):  # another file's key
        with pytest.raises(RedactionError) as error:
            WRITERS[".png"](data, spans, expected=expected)
        assert error.value.code == "source_map_mismatch"


# --- gap T107: small images are read gray and twice as large --------------------------------

def small_card(lines=LINES) -> Image.Image:
    """An ID-card-sized image (under SMALL_EDGE on its longer side) with small type."""
    image = Image.new("RGB", (620, 30 + 26 * len(lines)), (236, 230, 214))
    draw, font = ImageDraw.Draw(image), ImageFont.load_default(size=15)
    for index, line in enumerate(lines):
        draw.text((14, 12 + index * 26), line, fill=(25, 25, 30), font=font)
    return image


def test_a_small_image_is_redacted_with_the_scans_own_reading():
    """gap T107: the scan reads the enlarged image; the writer finds the same words on it and
    draws each box on the original's pixels, so the value is gone and the rest is kept."""
    image = small_card()
    assert max(image.size) < SMALL_EDGE
    data = encoded(image)
    spans = spans_for(data, "a.png")
    assert {"EMAIL", "PHONE"} <= {span.entity for span in spans}
    redacted = WRITERS[".png"](data, spans)
    text = read(redacted.data, "a.png")
    assert EMAIL not in text and "98765" not in text
    assert "Employee record" in text
    with Image.open(io.BytesIO(redacted.data)) as out:
        assert out.size == image.size


def test_word_boxes_from_an_enlarged_image_come_back_to_the_original(monkeypatch):
    """gap T107: a box read on the image made twice as large is halved, rounded outwards."""
    import pytesseract

    seen = {}

    def fake(image, **kwargs):
        seen["size"], seen["mode"] = image.size, image.mode
        return {"text": ["Email:", ""], "left": [21, 0], "top": [9, 0],
                "width": [41, 0], "height": [19, 0]}

    monkeypatch.setattr(pytesseract, "image_to_data", fake)
    assert module._words(Image.new("RGB", (500, 300), "white"), "eng") == [("Email:", (10, 4, 31, 14))]
    assert seen == {"size": (1000, 600), "mode": "L"}
    assert module._words(Image.new("RGB", (1200, 300), "white"), "eng") == [("Email:", (21, 9, 62, 28))]
    assert seen == {"size": (1200, 300), "mode": "RGB"}  # a large image as before


# --- web W122: BMP, GIF and WEBP copies ---------------------------------------------------

def test_a_lossless_webp_keeps_its_boxes_exactly_black():
    data = encoded(page(), "WEBP", lossless=True)
    [email] = [span for span in spans_for(data, "a.webp") if span.entity == "EMAIL"]
    before = Image.open(io.BytesIO(data)).convert("RGB")
    after = Image.open(io.BytesIO(WRITERS[".webp"](data, [email]).data)).convert("RGB")
    changed = [(x, y) for x in range(0, before.width, 4) for y in range(0, before.height, 4)
               if before.getpixel((x, y)) != after.getpixel((x, y))]
    assert changed and all(after.getpixel(point) == (0, 0, 0) for point in changed)


@pytest.mark.parametrize("extension, fmt", [(".gif", "GIF"), (".webp", "WEBP")])
def test_an_animation_keeps_every_frame_and_its_timing(extension, fmt):
    first, second = page(["Cover sheet", "Nothing personal here", "Page one", "End"]), page()  # one size
    options = {"lossless": True} if fmt == "WEBP" else {}
    data = encoded(first, fmt, save_all=True, append_images=[second], duration=700, loop=0, **options)
    spans = spans_for(data, f"a{extension}")
    assert spans and {span.locus for span in spans} == {"image/frame/2"}
    redacted = WRITERS[extension](data, spans)
    with Image.open(io.BytesIO(redacted.data)) as out:
        out.seek(1)
        out.load()  # a WEBP frame's duration is known once it is loaded
        assert (out.format, out.n_frames, out.info.get("duration"), out.info.get("loop")) == (fmt, 2, 700, 0)
    texts = {s.anchor.path: s.text for s in extract(redacted.data, f"a{extension}", ocr=True).segments}
    assert "Cover sheet" in texts["image/frame/1"]
    assert EMAIL not in texts["image/frame/2"] and "Notes: none" in texts["image/frame/2"]


def test_bmp_gif_and_webp_are_offered_for_redaction():
    from pii_app.transform.redact import redactable_extensions

    assert {".bmp", ".gif", ".webp"} <= set(redactable_extensions())

