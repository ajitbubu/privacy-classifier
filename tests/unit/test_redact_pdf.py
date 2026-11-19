"""PDF redaction (redact_pdf.py): every page becomes an image with black boxes
over each approved finding. PDFs are built here from invented values. The
scanned-page tests need the Tesseract binary."""

import io
import shutil

import pypdfium2 as pdfium
import pytest
from PIL import Image
from pypdf import PdfReader
from test_redact_image import page as text_image
from test_worker import env  # noqa: F401  (fixture)

from pii_app.audit.keys import KeyRing
from pii_app.extract.core import extract
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store.store import UploadedFile, canonical_position
from pii_app.transform import redact_pdf as module
from pii_app.transform.redact import WRITERS, RedactionError, Span, removal_inventory
from pii_app.transform.redact_pdf import PDF_REMOVALS, SCALE
from pii_app.transform.redaction_service import RedactionService
from pii_app.worker import ScanWorker

HAS_TESSERACT = shutil.which("tesseract") is not None
needs_tesseract = pytest.mark.skipif(not HAS_TESSERACT, reason="the Tesseract binary is not installed")

EMAIL, PHONE = "alex.morgan@example.com", "+91 98765 43210"
LINES = ["Employee record for Alex Morgan", f"Email: {EMAIL}", f"Phone: {PHONE}", "Notes: none"]
FONT = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    """The writer reads the scan settings from the environment, as the worker does.
    OCR is on only where Tesseract is installed."""
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_OCR", "on" if HAS_TESSERACT else "off")
    for name in ("PII_OCR_ENGINE", "PII_OCR_LANG", "PII_FORCE_PDF_OCR"):
        monkeypatch.delenv(name, raising=False)


def text_stream(lines) -> bytes:
    parts = ["BT /F1 14 Tf 72 720 Td 18 TL", *(f"({line}) Tj T*" for line in lines), "ET"]
    return " ".join(parts).encode()


def build(pages: list[bytes], extra: list[bytes] = (), page_dict: bytes = b"",
          resources: bytes = b"") -> bytes:
    """A PDF with one content stream per page. `extra` objects are numbered
    from 100 so content can name them ("100 0 R")."""
    count = len(pages)
    kids = b" ".join(b"%d 0 R" % (10 + 2 * i) for i in range(count))
    objects = {1: b"<< /Type /Catalog /Pages 2 0 R >>",
               2: b"<< /Type /Pages /Kids [" + kids + b"] /Count %d >>" % count, 3: FONT}
    for i, stream in enumerate(pages):
        objects[10 + 2 * i] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R "
            b"/Resources << /Font << /F1 3 0 R >> " % (11 + 2 * i) + resources + b" >> "
            + page_dict + b" >>")
        objects[11 + 2 * i] = b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"
    for i, body in enumerate(extra):
        objects[100 + i] = body
    out, offsets = bytearray(b"%PDF-1.4\n"), {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += b"%d 0 obj\n" % number + objects[number] + b"\nendobj\n"
    xref, size = len(out), max(objects) + 1
    out += b"xref\n0 %d\n" % size
    for number in range(size):
        out += (b"%010d 00000 n \n" % offsets[number]) if number in offsets else b"0000000000 65535 f \n"
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (size, xref)
    return bytes(out)


def stream_object(dictionary: bytes, body: bytes) -> bytes:
    return dictionary[:-2] + b" /Length %d >>\nstream\n" % len(body) + body + b"\nendstream"


def spans_for(data: bytes, style: str = "blackout") -> list[Span]:
    spans = set()
    for finding in Pipeline().scan_document(extract(data, "a.pdf", ocr=HAS_TESSERACT)):
        locus, start, end = canonical_position(finding.anchor.path, finding.start, finding.end)
        spans.add(Span(locus, start, end, finding.entity, style))
    return sorted(spans)


def rendered(data: bytes, index: int = 0) -> Image.Image:
    document = pdfium.PdfDocument(data)
    try:
        page = document[index]
        bitmap = page.render(scale=SCALE)
        image = bitmap.to_pil().convert("RGB")
        bitmap.close()
        page.close()
        return image
    finally:
        document.close()


def dark(image: Image.Image, box) -> bool:
    """Whether a region is ink, not paper."""
    return max(high for _low, high in image.crop(box).getextrema()) < 80


def test_text_under_a_finding_is_removed_not_covered():
    data = build([text_stream(LINES)])
    spans = spans_for(data)
    assert {"EMAIL", "PHONE"} <= {span.entity for span in spans}
    redacted = WRITERS[".pdf"](data, spans)

    reader = PdfReader(io.BytesIO(redacted.data))
    assert len(reader.pages) == 1
    assert (reader.pages[0].extract_text() or "").strip() == ""  # no text layer at all
    for raw in (EMAIL.encode(), b"98765", b"Alex Morgan"):
        assert raw not in redacted.data
    box = reader.pages[0].mediabox
    assert (round(float(box.width)), round(float(box.height))) == (612, 792)  # same page size
    assert redacted.masked == len(spans)
    assert redacted.removals == PDF_REMOVALS == removal_inventory(data, ".pdf")


def test_boxes_sit_on_the_values_and_nowhere_else():
    """Text lines sit 18 pt apart from 720 pt up the page: at twice the scale,
    line 1 ends near row 150, lines 2 and 3 (email, phone) fill rows 150-230."""
    data = build([text_stream(LINES)])
    before, after = rendered(data), rendered(WRITERS[".pdf"](data, spans_for(data)).data)
    assert after.size == before.size

    def ink(image, y):
        return sum(1 for x in range(0, image.width, 3) if image.getpixel((x, y))[0] < 80)

    changed = [y for y in range(0, before.height, 2) if ink(after, y) > ink(before, y) + 20]
    assert changed and 148 <= min(changed) and max(changed) <= 232
    # The label "Email:" (72 pt in, left of the box) is still ink on paper, not a box.
    label = (144, 160, 222, 186)
    for image in (before, after):
        low, high = image.crop(label).convert("L").getextrema()
        assert low < 100 and high > 200
    # The value to its right is a solid box now.
    assert dark(after, (240, 162, 480, 184)) and not dark(before, (240, 162, 480, 184))


@needs_tesseract
def test_the_copy_reads_as_the_original_without_the_values():
    data = build([text_stream(LINES)])
    text = extract(WRITERS[".pdf"](data, spans_for(data)).data, "a.pdf", ocr=True).segments[0].text
    assert EMAIL not in text and "98765" not in text
    assert "Employee record for Alex Morgan" in text and "Notes: none" in text


@pytest.mark.parametrize("style", ["asterisks", "label", "partial"])
def test_every_style_is_drawn_as_a_black_box(style):
    data = build([text_stream(LINES)])
    boxed = rendered(WRITERS[".pdf"](data, spans_for(data, style)).data)
    assert boxed.tobytes() == rendered(WRITERS[".pdf"](data, spans_for(data)).data).tobytes()


def test_only_the_page_with_the_finding_is_boxed_and_every_page_is_kept():
    data = build([text_stream(["Cover sheet", "Nothing personal here"]), text_stream(LINES)])
    spans = spans_for(data)
    assert {span.locus for span in spans} == {"pdf/page/2"}
    redacted = WRITERS[".pdf"](data, spans)
    assert len(PdfReader(io.BytesIO(redacted.data)).pages) == 2
    assert rendered(redacted.data, 0).tobytes() != rendered(redacted.data, 1).tobytes()
    first = rendered(redacted.data, 0)
    assert not any(dark(first, (x, y, x + 60, y + 16))
                   for x in range(140, 600, 60) for y in range(140, 260, 16))  # no box on page 1


def test_a_picture_on_a_page_with_text_is_not_carried_over():
    """The scan reads a text page's text, not its pictures (ui eng D15)."""
    picture = stream_object(b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 "
                            b"/ColorSpace /DeviceGray /BitsPerComponent 8 >>", b"\x00")
    content = text_stream(LINES) + b" q 150 0 0 150 300 300 cm /Im1 Do Q"
    data = build([content], extra=[picture], resources=b"/XObject << /Im1 100 0 R >>")
    square = (700, 700, 800, 800)  # inside the 150 pt picture, at twice the scale
    assert dark(rendered(data), square)
    redacted = WRITERS[".pdf"](data, spans_for(data))
    assert not dark(rendered(redacted.data), square)


def test_a_picture_inside_grouped_content_refuses_the_file():
    picture = stream_object(b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 "
                            b"/ColorSpace /DeviceGray /BitsPerComponent 8 >>", b"\x00")
    group = stream_object(b"<< /Type /XObject /Subtype /Form /BBox [0 0 612 792] "
                          b"/Resources << /XObject << /Im1 100 0 R >> >> >>",
                          b"q 150 0 0 150 300 300 cm /Im1 Do Q")
    content = text_stream(LINES) + b" /Fm1 Do"
    data = build([content], extra=[picture, group], resources=b"/XObject << /Fm1 101 0 R >>")
    with pytest.raises(RedactionError) as error:
        WRITERS[".pdf"](data, spans_for(data))
    assert error.value.code == "pdf_grouped_pictures_not_supported"


def test_an_annotation_is_not_carried_over():
    appearance = stream_object(b"<< /Type /XObject /Subtype /Form /BBox [0 0 200 60] >>",
                               b"0 g 0 0 200 60 re f")  # a black block: easy to see without OCR
    annotation = (b"<< /Type /Annot /Subtype /Stamp /Rect [300 300 500 360] /F 4 "
                  b"/Contents (Call Sam on 91234 56789) /AP << /N 100 0 R >> >>")
    data = build([text_stream(LINES)], extra=[appearance, annotation],
                 page_dict=b"/Annots [101 0 R]")
    block = (620, 880, 980, 960)
    assert dark(rendered(data), block)  # drawn by an ordinary viewer
    redacted = WRITERS[".pdf"](data, spans_for(data))
    assert not dark(rendered(redacted.data), block)
    assert b"91234 56789" not in redacted.data  # nor its note


def test_positions_outside_the_page_text_are_refused():
    data = build([text_stream(LINES)])
    for span, code in ((Span("pdf/page/1", 0, 99_999, "EMAIL", "blackout"), "position_out_of_range"),
                       (Span("pdf/page/9", 0, 5, "EMAIL", "blackout"), "position_unmapped"),
                       (Span("text", 0, 5, "EMAIL", "blackout"), "position_unmapped")):
        with pytest.raises(RedactionError) as error:
            WRITERS[".pdf"](data, [span])
        assert error.value.code == code


def test_a_page_pdfium_reads_differently_from_the_scan_is_refused(monkeypatch):
    """Positions are never found by searching: the two readings must agree."""
    data = build([text_stream(LINES)])
    spans = spans_for(data)
    monkeypatch.setattr(module, "_plain", lambda char: [char.upper()] if char.strip() else [])
    assert WRITERS[".pdf"](data, spans)  # the same change on both sides still agrees
    calls = []
    monkeypatch.setattr(module, "_plain",
                        lambda char: ["x"] if char.strip() and not calls.append(1)
                        and len(calls) % 7 == 0 else ([char] if char.strip() else []))
    with pytest.raises(RedactionError) as error:
        WRITERS[".pdf"](data, spans)
    assert error.value.code == "source_map_mismatch"


def test_a_box_that_was_not_drawn_fails_the_check(monkeypatch):
    from PIL import ImageDraw

    data = build([text_stream(LINES)])
    spans = spans_for(data)
    monkeypatch.setattr(ImageDraw.ImageDraw, "rectangle", lambda *args, **kwargs: None)
    with pytest.raises(RedactionError) as error:
        WRITERS[".pdf"](data, spans)
    assert error.value.code == "verification_failed"


def test_a_page_with_no_text_needs_ocr(monkeypatch):
    scanned = io.BytesIO()
    text_image().save(scanned, format="PDF", resolution=144.0)
    monkeypatch.setenv("PII_OCR", "off")
    with pytest.raises(RedactionError) as error:
        WRITERS[".pdf"](scanned.getvalue(), [Span("pdf/page/1", 0, 5, "EMAIL", "blackout")])
    assert error.value.code in ("file_not_fully_scanned", "no_text_extracted")


@needs_tesseract
def test_a_scanned_page_is_covered_from_its_ocr_words():
    scanned = io.BytesIO()
    text_image().save(scanned, format="PDF", resolution=144.0)
    data = scanned.getvalue()
    document = extract(data, "a.pdf", ocr=True)
    assert document.segments[0].method == "pdf_ocr"
    spans = spans_for(data)
    assert {"EMAIL", "PHONE"} <= {span.entity for span in spans}
    redacted = WRITERS[".pdf"](data, spans)
    text = extract(redacted.data, "a.pdf", ocr=True).segments[0].text
    assert EMAIL not in text and "98765" not in text and "Notes: none" in text


def test_a_pdf_is_scanned_approved_redacted_and_verified(env):  # noqa: F811
    store, storage = env
    scan_id = store.create_draft_scan("Q3 records", "alex", retention_days=7)
    with storage.writer(scan_id) as writer:
        writer.write(build([text_stream(LINES)]))
    store.add_scan_file(scan_id, UploadedFile(
        display_name="record.pdf", extension=".pdf", size_bytes=writer.result.size_bytes,
        content_sha256=writer.result.sha256, storage_key=writer.result.storage_key))
    store.queue_scan(scan_id, {"pack": "DPDP_INDIA"}, "cfg")
    worker_settings = Settings(provider="none", ocr=HAS_TESSERACT, file_timeout_seconds=60)
    ScanWorker(store, storage, Pipeline(), KeyRing("k1", {"k1": b"k" * 32}), worker_settings,
               poll_seconds=0.1).run_once()
    [file] = store.list_scan_files(scan_id)
    assert (file["stage"], file["coverage"]) == ("done", "scanned") and file["findings_count"] >= 2
    assert file["removals"] == PDF_REMOVALS  # shown before approval

    service = RedactionService(store, storage, Pipeline(), poll_seconds=0.05)
    service.approve(scan_id, "alex", "label", store.snapshot_hashes(scan_id, "label"),
                    {file["id"]: file["removals"]})
    service.run_once()
    [output] = service.outputs(scan_id)["files"]
    assert (output["status"], output["reason_code"]) == ("verified", "image_styles_as_black_boxes")
    stored = storage.read_all(output["output_key"])
    assert EMAIL.encode() not in stored and stored.startswith(b"%PDF-")



# Regression (2026-11-16 /review of PR #2): a character of a value whose PDFium box
# had no size was skipped, so part of the value could be left uncovered while the
# file passed (with OCR off, the check only looks at the drawn boxes).
def test_a_visible_character_with_no_box_refuses_the_file(monkeypatch):
    data = build([text_stream(LINES)])
    spans = spans_for(data)
    real = pdfium.PdfTextPage.get_charbox
    seen = []

    def flat_once(self, index, loose=False):
        box = real(self, index, loose=loose)
        if not seen and chr(pdfium.raw.FPDFText_GetUnicode(self, index)) == "@":
            seen.append(index)
            return (box[0], box[1], box[0], box[3])  # no width
        return box

    monkeypatch.setattr(pdfium.PdfTextPage, "get_charbox", flat_once)
    with pytest.raises(RedactionError) as error:
        WRITERS[".pdf"](data, spans)
    assert error.value.code == "position_unmapped"


# TODOS (2026-11-16 /review of PR #2): the scan records a keyed hash of each page's text,
# and redaction refuses a file whose text, read again, is not the scan's.
def test_a_page_whose_text_differs_from_the_scans_is_not_redacted(env):  # noqa: F811

    from pii_app.store.store import scan_files

    store, storage = env
    scan_id = store.create_draft_scan("Q3 records", "alex", retention_days=7)
    with storage.writer(scan_id) as writer:
        writer.write(build([text_stream(LINES)]))
    store.add_scan_file(scan_id, UploadedFile(
        display_name="record.pdf", extension=".pdf", size_bytes=writer.result.size_bytes,
        content_sha256=writer.result.sha256, storage_key=writer.result.storage_key))
    store.queue_scan(scan_id, {"pack": "DPDP_INDIA"}, "cfg")
    ScanWorker(store, storage, Pipeline(), KeyRing("k1", {"k1": b"k" * 32}),
               Settings(provider="none", ocr=HAS_TESSERACT, file_timeout_seconds=60),
               poll_seconds=0.1).run_once()
    [file] = store.list_scan_files(scan_id)
    recorded = file["segment_digests"]
    assert set(recorded) == {"pdf/page/1"} and len(recorded["pdf/page/1"]) == 64
    assert EMAIL not in str(recorded)  # a keyed hash, never the text

    # As if the page now read differently from what the scan read.
    with store.engine.begin() as conn:
        conn.execute(scan_files.update().where(scan_files.c.id == file["id"])
                     .values(segment_digests={"pdf/page/1": "0" * 64}))
    service = RedactionService(store, storage, Pipeline(), poll_seconds=0.05)
    service.approve(scan_id, "alex", "blackout", store.snapshot_hashes(scan_id, "blackout"),
                    {file["id"]: file["removals"]})
    service.run_once()
    [output] = service.outputs(scan_id)["files"]
    assert (output["status"], output["reason_code"], output["output_key"]) == (
        "not_redacted", "source_map_mismatch", None)
