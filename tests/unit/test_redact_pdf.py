"""PDF redaction (redact_pdf.py): every page becomes an image with black boxes
over each approved finding. PDFs are built here from invented values. The
scanned-page tests need the Tesseract binary."""

import io
import shutil
import sys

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
    # gap T69, T71: the kept text only: the untouched lines as they were, the rest of a line
    # that held a value as invisible text (after them in the page's content)
    assert sorted(reader.pages[0].extract_text().split("\n")) == sorted(
        ["Employee record for Alex Morgan", "Email:", "Phone:", "Notes: none"])
    for raw in (EMAIL.encode(), b"98765", b"Alex Morgan"):  # nothing in the bytes as written text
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


def moved_label_stream() -> bytes:
    """A value drawn before its label but placed after it: the scan (pypdf) reads in drawing
    order, PDFium by position, so the two readings order the line differently."""
    return (b"BT /F1 14 Tf 72 720 Td (Employee record for Alex Morgan) Tj ET "
            b"BT /F1 14 Tf 140 700 Td (" + EMAIL.encode() + b" ) Tj ET "
            b"BT /F1 14 Tf 72 700 Td (Email:) Tj ET "
            b"BT /F1 14 Tf 72 680 Td (Notes: none) Tj ET")


def test_a_block_pdfium_reads_in_another_order_is_placed(monkeypatch):
    """gap T106: the same characters, one whole block in another place: each block is placed
    where PDFium has it, and the value is gone from the copy."""
    data = build([moved_label_stream()])
    document = extract(data, "a.pdf", ocr=False)
    ours = [c for ch in document.segments[0].text for c in module._plain(ch)]
    theirs = [c for c in module._plain_text(page_text(data))]
    assert ours != theirs and sorted(ours) == sorted(theirs)  # the case: same text, moved
    spans = spans_for(data)
    assert "EMAIL" in {span.entity for span in spans}
    redacted = WRITERS[".pdf"](data, spans)
    assert EMAIL not in page_text(redacted.data)
    assert "Email:" in page_text(redacted.data)
    assert EMAIL.encode() not in redacted.data


def test_a_reading_with_other_characters_or_an_ambiguous_move_is_still_refused(monkeypatch):
    """gap T106: only whole blocks that match exactly one block on the other side move;
    a different character, or a block that could go to two places, is refused."""
    class Page:
        def __init__(self, text):
            self.text = text

        def count_chars(self):
            return len(self.text)

    def mapped(ours, theirs):
        return module._char_map(ours, Page(theirs))

    import pypdfium2.raw as pdfium_c

    monkeypatch.setattr(pdfium_c, "FPDFText_GetUnicode", lambda page, index: ord(page.text[index]))
    assert mapped("ab cd", "cd ab") == {0: [3], 1: [4], 3: [0], 4: [1]}
    for ours, theirs in (("ab cd", "ab ce"),       # another character
                         ("xy ab ab", "ab xy ab"),  # the same block twice: which one moved?
                         ("ab cd", "abc")):        # a character missing
        with pytest.raises(RedactionError) as error:
            mapped(ours, theirs)
        assert error.value.code == "source_map_mismatch"


def test_the_alignment_takes_unique_moved_blocks_only():
    """gap T106: one rule for placing and for the read-back check."""
    assert module._aligned("abcd", "abcd") == [(0, 0), (1, 1), (2, 2), (3, 3)]
    assert sorted(module._aligned("Name:JoeEmail:x", "Email:xName:Joe")) == sorted(
        [(i, i + 7) for i in range(8)] + [(8 + i, i) for i in range(7)])
    for a, b in (("abcd", "abce"), ("abab", "baba"), ("xyabab", "abxyab"), ("abc", "ab")):
        assert module._aligned(a, b) is None, (a, b)


def test_the_read_back_takes_a_moved_block_but_nothing_else():
    """gap T106: the copy is read by position, the layer was written in the scan's order."""
    data = build([text_stream(["Name: Joe", "Email: x"])])
    sizes = {0: (1, 1)}
    module._verify(data, {}, sizes, None, {0: "Email: x Name: Joe"})
    for layer in ("Name: Joe Email: xx", "Name: Joe Email:", "Name: Jo Email: xe"):
        with pytest.raises(RedactionError) as error:
            module._verify(data, {}, sizes, None, {0: layer})
        assert error.value.code == "verification_failed"


def test_a_line_end_hyphen_is_read_as_a_hyphen():
    """gap T106: PDFium reads a hyphen that ends a line as U+0002; the scan reads "-".
    Both the placing and the read-back check take it as "-"."""
    lines = ["Notes: call back as a follow-", f"up with {EMAIL} today"]
    data = build([text_stream(lines)])
    assert module.HYPHEN_IN_RANGE in page_text(data)  # the case: PDFium's own marker
    spans = spans_for(data)
    assert "EMAIL" in {span.entity for span in spans}
    redacted = WRITERS[".pdf"](data, spans)
    assert EMAIL not in page_text(redacted.data)


@pytest.mark.parametrize("font", [b"Helvetica", b"Times-Roman"])
def test_a_comma_right_after_a_value_is_not_text_under_its_box(monkeypatch, font):
    """gap T106: at body-text sizes a box's padding reached the centre of the comma written
    right after a value, and the file was refused as kept text under a box. The comma is beside
    the value's characters, so it is not under the box (gap T147, which replaced T106's stop of
    the padding); the comma stays, the value goes."""
    monkeypatch.setattr(sys.modules[__name__], "FONT",
                        b"<< /Type /Font /Subtype /Type1 /BaseFont /" + font + b" >>")
    line = f"Contact {EMAIL}, phone {PHONE}, today"
    data = build([f"BT /F1 10 Tf 40 720 Td 18 TL (Record) Tj T* ({line}) Tj ET".encode()])
    spans = spans_for(data)
    assert {"EMAIL", "PHONE"} <= {span.entity for span in spans}
    redacted = WRITERS[".pdf"](data, spans)
    text = page_text(redacted.data)
    assert EMAIL not in text and "98765" not in text
    assert text.count(",") == 2


def test_a_box_that_was_not_drawn_fails_the_check(monkeypatch):
    from PIL import ImageDraw

    data = build([text_stream(LINES)])
    spans = spans_for(data)
    monkeypatch.setattr(ImageDraw.ImageDraw, "rectangle", lambda *args, **kwargs: None)
    with pytest.raises(RedactionError) as error:
        WRITERS[".pdf"](data, spans)
    assert (error.value.code, error.value.detail) == ("verification_failed", "pdf_box_not_black")  # gap T146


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
        if index in seen:  # the first "@" has no width, however often it is asked for
            return (box[0], box[1], box[0], box[3])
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



# --- gap T69: the searchable text layer -------------------------------------------------------

def page_text(data: bytes, index: int = 0) -> str:
    document = pdfium.PdfDocument(data)
    try:
        textpage = document[index].get_textpage()
        try:
            return textpage.get_text_range()
        finally:
            textpage.close()
    finally:
        document.close()


def char_box(data: bytes, char: str, index: int = 0) -> tuple[float, ...]:
    """The PDFium box (points) of the first `char` on a page."""
    document = pdfium.PdfDocument(data)
    try:
        textpage = document[index].get_textpage()
        at = next(i for i in range(textpage.count_chars())
                  if chr(pdfium.raw.FPDFText_GetUnicode(textpage, i)) == char)
        box = textpage.get_charbox(at, loose=True)
        textpage.close()
        return box
    finally:
        document.close()


def test_the_kept_text_is_searchable_and_copies_without_the_values():
    data = build([text_stream(LINES), text_stream(["Second page, nothing personal"])])
    out = WRITERS[".pdf"](data, spans_for(data)).data
    first = page_text(out)
    assert "Employee record for Alex Morgan" in first and "Notes: none" in first
    assert EMAIL not in first and "98765" not in first and "example.com" not in first
    assert page_text(out, 1) == "Second page, nothing personal"
    # what the product's own extraction reads, as a re-scan would
    read = extract(out, "a.pdf").segments[0].text
    assert sorted(read.split("\n")) == sorted(["Employee record for Alex Morgan", "Email:", "Phone:",
                                                "Notes: none"])


def test_each_kept_word_sits_where_it_was_on_the_page():
    data = build([text_stream(LINES)])
    out = WRITERS[".pdf"](data, spans_for(data)).data
    for char in ("E", "N"):  # "Employee" on the first line, "Notes" on the last
        before, after = char_box(data, char), char_box(out, char)
        # left edge, bottom and top: a word is stretched over its box, each character the
        # same width, so a single character's right edge may differ
        assert all(abs(before[i] - after[i]) <= 3 for i in (0, 1, 3)), (char, before, after)


def test_any_script_and_more_than_255_characters_are_carried():
    runs = [("नमस्ते", (10, 10, 120, 40)), ("Müller", (130, 10, 240, 40)), ("😀", (250, 10, 280, 40)),
            ("".join(chr(0x4E00 + i) for i in range(300)), (10, 60, 1100, 90))]
    layer = module._layer_pdf(runs, (1224, 1584))
    text = page_text(layer)
    assert text.replace("\r\n", "\n") == "नमस्ते Müller 😀\n" + "".join(chr(0x4E00 + i) for i in range(300))
    assert rendered(layer).getextrema() == ((255, 255), (255, 255), (255, 255))  # draws nothing


def test_a_layer_that_is_not_what_was_written_fails_the_check(monkeypatch):
    data = build([text_stream(LINES)])
    real = module._layer_pdf
    monkeypatch.setattr(module, "_layer_pdf",
                        lambda runs, size: real(runs + [("extra", (10, 10, 60, 30))], size))
    with pytest.raises(RedactionError) as error:
        WRITERS[".pdf"](data, spans_for(data))
    assert (error.value.code, error.value.detail) == (  # gap T146
        "verification_failed", "pdf_text_layer_mismatch")


def test_a_word_under_a_box_is_never_written(monkeypatch):
    data = build([text_stream(LINES)])
    real = module._native_runs

    def leaking(text, spans, at, textpage, conv, **kw):
        runs = real(text, spans, at, textpage, conv, **kw)
        return runs + [("leak", (250, 165, 470, 182))]  # inside the email's box

    monkeypatch.setattr(module, "_native_runs", leaking)
    with pytest.raises(RedactionError) as error:
        WRITERS[".pdf"](data, spans_for(data))
    assert (error.value.code, error.value.detail) == (  # gap T146
        "verification_failed", "pdf_kept_text_under_box")


def test_a_page_without_findings_read_differently_is_kept_not_refused(monkeypatch):
    data = build([text_stream(LINES), text_stream(["Second page, nothing personal"])])
    real = module._char_map
    calls = []

    def second_page_differs(text, textpage):
        calls.append(text)
        if text.startswith("Second"):
            raise RedactionError("source_map_mismatch")
        return real(text, textpage)

    monkeypatch.setattr(module, "_char_map", second_page_differs)
    out = WRITERS[".pdf"](data, spans_for(data)).data
    # gap T71: a page with nothing to redact stays as it is, its own text included
    assert "Notes: none" in page_text(out) and page_text(out, 1) == "Second page, nothing personal"


@needs_tesseract
def test_a_scanned_pages_layer_is_what_ocr_reads_on_the_redacted_image():
    scanned = io.BytesIO()
    text_image().save(scanned, format="PDF", resolution=144.0)
    data = scanned.getvalue()
    out = WRITERS[".pdf"](data, spans_for(data)).data
    text = page_text(out)
    assert "Notes" in text and EMAIL not in text and "98765" not in text


def _leaking_child(conn, data, extension, spans, memory_mb, expected=None):
    """A writer child whose text layer also holds the email, away from every box: a fault the
    writer's own checks cannot see (module-level: the spawned process imports it)."""
    from pii_app.transform import redact_pdf
    from pii_app.transform.redaction_service import _redact_child

    real = redact_pdf._native_runs
    redact_pdf._native_runs = lambda *a, **kw: real(*a, **kw) + [(EMAIL, (100, 40, 400, 60))]
    _redact_child(conn, data, extension, spans, memory_mb, expected)


# The service's re-scan of the stored copy is a second net: an approved value that got into
# the layer outside every box refuses the copy (approved_value_left), never "verified".
def test_a_value_leaked_into_the_layer_is_refused_by_the_rescan(env, monkeypatch):  # noqa: F811
    store, storage = env
    scan_id = store.create_draft_scan("Q3 records", "alex", retention_days=7)
    with storage.writer(scan_id) as writer:
        writer.write(build([text_stream(LINES)]))
    store.add_scan_file(scan_id, UploadedFile(
        display_name="record.pdf", extension=".pdf", size_bytes=writer.result.size_bytes,
        content_sha256=writer.result.sha256, storage_key=writer.result.storage_key))
    store.queue_scan(scan_id, {"pack": "DPDP_INDIA"}, "cfg")
    keyring = KeyRing("k1", {"k1": b"k" * 32})
    ScanWorker(store, storage, Pipeline(), keyring, Settings(provider="none", ocr=HAS_TESSERACT,
               file_timeout_seconds=60), poll_seconds=0.1).run_once()
    service = RedactionService(store, storage, Pipeline(), poll_seconds=0.05, keyring=keyring,
                               child_target=_leaking_child)
    service.approve(scan_id, "alex", "blackout", store.snapshot_hashes(scan_id, "blackout"), {})
    service.run_once()
    [output] = service.outputs(scan_id)["files"]
    assert (output["status"], output["reason_code"]) == ("not_redacted", "approved_value_left")



# --- gap T71: pages stay vector ---------------------------------------------------------------

def fonts(data: bytes, index: int = 0) -> set[str]:
    page = PdfReader(io.BytesIO(data)).pages[index]
    found = page["/Resources"].get_object().get("/Font") or {}
    return {str(found[name].get_object().get("/Subtype")) for name in found}


def test_lines_without_a_value_stay_vector_text_in_their_own_font():
    data = build([text_stream(LINES), text_stream(["Second page, nothing personal"])])
    out = WRITERS[".pdf"](data, spans_for(data)).data
    assert "/Type1" in fonts(out)  # Helvetica: the untouched lines are the original text
    assert "/Type3" in fonts(out)  # the invisible words of the lines that held a value
    assert fonts(out, 1) == {"/Type1"}  # a page with nothing to redact: as it was
    assert EMAIL.encode() not in out and b"98765" not in out
    # the line that held the email is a patch: the value's box is black, "Employee" still text
    after = rendered(out)
    assert dark(after, (240, 162, 480, 184))
    image_only = WRITERS[".pdf"](data, spans_for(data))
    assert len(out) < 4 * len(data) + 60000  # vector, not a page-sized image per page
    assert image_only.removals == PDF_REMOVALS


@pytest.mark.parametrize("variant", ["rotated", "form_xobject", "actual_text"])
def test_pages_it_cannot_keep_vector_become_images(variant, monkeypatch):
    form = stream_object(b"<< /Type /XObject /Subtype /Form /BBox [0 0 10 10] >>", b"")
    kwargs = {"rotated": {}, "actual_text": {},
              "form_xobject": {"extra": [form], "resources": b"/XObject << /Fx 100 0 R >>"}}[variant]
    stream = text_stream(LINES)
    if variant == "rotated":  # PDFium says the page is turned: patches would not line up
        monkeypatch.setattr(pdfium.PdfPage, "get_rotation", lambda self: 90)
    if variant == "actual_text":  # a kept line in marked content with /ActualText
        lines = " ".join(f"({line}) Tj T*" for line in LINES[:-1])
        stream = (f"BT /F1 14 Tf 72 720 Td 18 TL {lines} /Span << /ActualText (Notes: none) >> BDC "
                  f"(Notes: none) Tj EMC ET").encode()
    data = build([stream], **kwargs)
    out = WRITERS[".pdf"](data, spans_for(data)).data
    assert "/Type1" not in fonts(out)  # no original text: the whole page is an image
    assert EMAIL.encode() not in out and b"98765" not in out
    assert "Notes: none" in page_text(out)  # still searchable (gap T69)


def test_a_page_thumbnail_and_metadata_are_not_carried_over():
    thumb = stream_object(b"<< /Width 1 /Height 1 /ColorSpace /DeviceGray /BitsPerComponent 8 >>",
                          b"alex.morgan@example.com")  # a stand-in that would show the value
    data = build([text_stream(LINES)], extra=[thumb], page_dict=b"/Thumb 100 0 R /PieceInfo << >>")
    out = WRITERS[".pdf"](data, spans_for(data)).data
    page = PdfReader(io.BytesIO(out)).pages[0]
    assert "/Thumb" not in page and "/PieceInfo" not in page
    assert EMAIL.encode() not in out


# --- gap T146: which check refused the copy ---------------------------------------------------

def _written(data: bytes, spans: list[Span] | None = None) -> tuple[bytes, dict, dict, dict]:
    """A copy as the writer wrote it, with what _verify is given for it: boxes, sizes, layers."""
    spans = spans_for(data) if spans is None else spans
    calls = {}
    real = module._verify

    def keep(output, boxes, sizes, lang, layers):
        calls.update(output=output, boxes=boxes, sizes=sizes, layers=layers)
        real(output, boxes, sizes, lang, layers)

    import unittest.mock

    with unittest.mock.patch.object(module, "_verify", keep):
        WRITERS[".pdf"](data, spans)
    return calls["output"], calls["boxes"], calls["sizes"], calls["layers"]


def _refused_by(output, boxes, sizes, layers) -> str | None:
    with pytest.raises(RedactionError) as error:
        module._verify(output, boxes, sizes, None, layers)
    assert error.value.code == "verification_failed"  # the reason stays the same
    return error.value.detail


def test_each_check_on_the_stored_copy_names_itself():
    """gap T146: the six checks each give their own fixed detail code with verification_failed;
    the copy as written passes all of them."""
    output, boxes, sizes, layers = _written(build([text_stream(LINES)]))
    module._verify(output, boxes, sizes, None, layers)  # as written: verified

    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject

    writer = PdfWriter(clone_from=io.BytesIO(output))
    writer.pages[0][NameObject("/PieceInfo")] = DictionaryObject()
    extra_key = io.BytesIO()
    writer.write(extra_key)
    assert _refused_by(extra_key.getvalue(), boxes, sizes, layers) == "pdf_page_keys_left"

    assert _refused_by(output, boxes, {**sizes, 1: sizes[0]}, layers) == "pdf_page_count_changed"
    assert _refused_by(output, boxes, sizes, {0: "Something else"}) == "pdf_text_layer_mismatch"
    width, height = sizes[0]
    assert _refused_by(output, boxes, {0: (width + 40, height)}, layers) == "pdf_page_size_changed"
    white = [((20, 20, 80, 40), "")]  # a box where the page is paper
    assert _refused_by(output, {0: white}, sizes, layers) == "pdf_box_not_black"
    assert module.DETAILS == {"pdf_kept_text_under_box", "pdf_page_keys_left",
                              "pdf_page_count_changed", "pdf_text_layer_mismatch",
                              "pdf_page_size_changed", "pdf_box_not_black"}


def _under_a_box_child(conn, data, extension, spans, memory_mb, expected=None):
    """A writer child whose kept words include one inside the email's box (module-level: the
    spawned process imports it)."""
    from pii_app.transform import redact_pdf
    from pii_app.transform.redaction_service import _redact_child

    real = redact_pdf._native_runs
    redact_pdf._native_runs = lambda *a, **kw: real(*a, **kw) + [("leak", (250, 165, 470, 182))]
    _redact_child(conn, data, extension, spans, memory_mb, expected)


def test_the_check_that_refused_the_copy_is_kept_with_the_files_result(env, caplog):  # noqa: F811
    """gap T146: the detail goes from the writer's child to the file's row (redaction_files
    .reason_detail) and to Scan Results, and is logged as a code: no name, no value."""
    import logging

    from pii_app.transform.results import summarize

    store, storage = env
    scan_id = store.create_draft_scan("Q3 records", "alex", retention_days=7)
    with storage.writer(scan_id) as writer:
        writer.write(build([text_stream(LINES)]))
    store.add_scan_file(scan_id, UploadedFile(
        display_name="record-of-alex.pdf", extension=".pdf", size_bytes=writer.result.size_bytes,
        content_sha256=writer.result.sha256, storage_key=writer.result.storage_key))
    store.queue_scan(scan_id, {"pack": "DPDP_INDIA"}, "cfg")
    keyring = KeyRing("k1", {"k1": b"k" * 32})
    ScanWorker(store, storage, Pipeline(), keyring, Settings(provider="none", ocr=HAS_TESSERACT,
               file_timeout_seconds=60), poll_seconds=0.1).run_once()
    service = RedactionService(store, storage, Pipeline(), poll_seconds=0.05, keyring=keyring,
                               child_target=_under_a_box_child)
    service.approve(scan_id, "alex", "blackout", store.snapshot_hashes(scan_id, "blackout"), {})
    with caplog.at_level(logging.INFO, logger="pii_app.transform.redaction_service"):
        service.run_once()
    [output] = service.outputs(scan_id)["files"]
    assert (output["status"], output["reason_code"], output["reason_detail"], output["output_key"]) == (
        "not_redacted", "verification_failed", "pdf_kept_text_under_box", None)
    [file] = summarize(store, scan_id)["files"]
    assert (file["outcome_reason"], file["outcome_detail"]) == (
        "verification_failed", "pdf_kept_text_under_box")
    [done] = [r for r in caplog.records if r.getMessage() == "redaction file done"]
    assert (done.code, done.detail) == ("verification_failed", "pdf_kept_text_under_box")
    logged = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "record-of-alex" not in logged and EMAIL not in logged and "98765" not in logged


def test_only_a_known_detail_code_reaches_the_files_row():
    """gap T146: what a child sends as a detail is kept only when it is one of the fixed codes."""
    from pii_app.transform.redaction_service import _refusal

    assert _refusal("verification_failed") == ("verification_failed", None)
    assert _refusal(("verification_failed", "pdf_box_not_black")) == (
        "verification_failed", "pdf_box_not_black")
    assert _refusal(("verification_failed", f"leaked {EMAIL}")) == ("verification_failed", None)


def test_the_detail_column_migrates_up_and_down(tmp_path):
    """gap T146: migration 0054 adds redaction_files.reason_detail, and rolls back."""
    import sqlalchemy as sa

    from pii_app.store import store as store_mod

    url = f"sqlite:///{tmp_path / 'detail.db'}"

    def columns() -> set[str]:
        with store_mod.create_store_engine(url).connect() as conn:
            return {c["name"] for c in sa.inspect(conn).get_columns("redaction_files")}

    assert store_mod.migrate(url, revision="0053") == "0053"
    assert "reason_detail" not in columns()
    assert store_mod.migrate(url) == "0054"
    assert "reason_detail" in columns()
    assert store_mod.migrate(url, revision="0053") == "0053"
    assert "reason_detail" not in columns()
    assert store_mod.migrate(url) == "0054"


# --- gap T147: a box may lie over kept leader characters only ---------------------------------

def _redact_value(stream: bytes, value: str, entity: str = "PERSON") -> tuple[bytes, str]:
    """The page's copy with `value` (found in the scan's text to build the span: a test fixture,
    never how the writer places it) approved for redaction; and the scan's text."""
    data = build([stream])
    segment = extract(data, "a.pdf", ocr=False).segments[0]
    start = segment.text.index(value)
    redacted = WRITERS[".pdf"](data, [Span(segment.anchor.path, start, start + len(value),
                                           entity, "blackout")])
    return redacted.data, segment.text


NAME = "Alex Morgan"
FILL_IN = "_" * 22
FORM_LINE = (b"BT /F1 11 Tf 72 700 Td (Name:) Tj ET "
             b"BT /F1 11 Tf 110 699 Td (" + FILL_IN.encode() + b") Tj ET ")
NAME_ON_IT = b"BT /F1 11 Tf 130 700 Td (Alex Morgan) Tj ET "


@pytest.mark.parametrize("stream", [FORM_LINE + NAME_ON_IT, NAME_ON_IT + FORM_LINE],
                         ids=["line-first", "name-first"])
def test_a_name_printed_on_a_forms_fill_in_line_is_redacted(stream):
    """gap T147: forms print names over fill-in lines, so no box covers the name without part of
    the line: underscores (kept) under the box no longer refuse the copy. The name is gone, the
    line and its label stay."""
    out, _scanned = _redact_value(stream, NAME)
    text = page_text(out)
    assert "Alex" not in text and "Morgan" not in text and NAME.encode() not in out
    assert "Name:" in text and FILL_IN in text


@pytest.mark.parametrize("leaders", ["_" * 18, "." * 18, "-" * 18, "_.-" * 6])
def test_leader_characters_drawn_beside_a_value_may_lie_under_its_box(leaders):
    """gap T147: dots and dashes as well as underscores (leaders drawn beside a value)."""
    stream = (b"BT /F1 11 Tf 72 700 Td (Name:) Tj ET BT /F1 11 Tf 110 699 Td (" + leaders.encode()
              + b") Tj ET " + NAME_ON_IT)
    out, _scanned = _redact_value(stream, NAME)
    assert "Morgan" not in page_text(out) and leaders in page_text(out)


@pytest.mark.parametrize("kept", [b"X", b"7", b"Smith", b"__x__", b"_7_"],
                         ids=["letter", "digit", "word", "letter-in-leaders", "digit-in-leaders"])
def test_any_other_kept_text_under_a_box_still_refuses_the_copy(kept):
    """gap T147: only a word made of `_` `.` `-` alone may lie under a box. A letter or digit, a
    word, or one held among leader characters is still kept text under a box: refused."""
    stream = FORM_LINE + NAME_ON_IT + b"BT /F1 11 Tf 150 700 Td (" + kept + b") Tj ET"
    with pytest.raises(RedactionError) as error:
        _redact_value(stream, NAME)
    assert (error.value.code, error.value.detail) == ("verification_failed", "pdf_kept_text_under_box")


@pytest.mark.parametrize("word,refused", [("______", False), ("-.-.", False), ("_a_", True),
                                          ("....7", True), ("leak", True)])
def test_a_leader_run_never_lets_a_real_word_through(monkeypatch, word, refused):
    """gap T147: the rule is per kept word: any character other than `_` `.` `-` in it refuses
    the copy, whatever else it holds."""
    data = build([text_stream(LINES)])
    real = module._native_runs

    def with_word(text, spans, at, textpage, conv, **kw):
        return real(text, spans, at, textpage, conv, **kw) + [(word, (250, 165, 470, 182))]

    monkeypatch.setattr(module, "_native_runs", with_word)  # a word inside the email's box
    if not refused:
        assert EMAIL not in page_text(WRITERS[".pdf"](data, spans_for(data)).data)
        return
    with pytest.raises(RedactionError) as error:
        WRITERS[".pdf"](data, spans_for(data))
    assert error.value.detail == "pdf_kept_text_under_box"


TIGHT = b"BT /F1 6 Tf -0.5 Tc 40.25 720 Td (PAN ABCDE1234F%s next) Tj ET"


@pytest.mark.parametrize("mark", [b",", b";", b":"])
def test_a_mark_right_after_a_value_is_judged_by_the_values_characters(mark):
    """gap T147: with tight letter spacing a mark written right after a value had its centre half
    a pixel inside the value's box, which is drawn a pixel wider than the value's characters from
    rounding: refused as kept text under a box. Its centre is past the value's characters, so it
    is beside the box, not under it: the value goes, the mark stays."""
    out, _scanned = _redact_value(TIGHT % mark, "ABCDE1234F", "IN_PAN")
    assert page_text(out) == f"PAN {mark.decode()} next"


def test_a_boxs_padding_is_never_stopped_by_a_kept_word(monkeypatch):
    """gap T147 (changes gap T106's rule): the boxes the writer draws on a page are padded on
    every side, though a kept word ends inside the padding right before the value. Through
    `_native_frame`, the path where gap T106 stopped the padding: "Ref " drawn tight before an
    italic name, whose middle is before the value and whose end is inside the left padding, so
    T106's stop cut the left padding back to the value's edge."""
    import math

    monkeypatch.setattr(sys.modules[__name__], "FONT",
                        b"<< /Type /Font /Subtype /Type1 /BaseFont /Times-Italic >>")
    data = build([b"BT /F1 12 Tf -0.4 Tc 40.25 720 Td (Ref ) Tj (Jeff) Tj (. next) Tj ET"])
    segment = extract(data, "a.pdf", ocr=False).segments[0]
    start = segment.text.index("Jeff")  # the fixture's span, never how the writer places it
    span = Span(segment.anchor.path, start, start + 4, "PERSON", "blackout")
    document = pdfium.PdfDocument(data)
    try:
        page = document[0]
        _frame, rects, runs, _conv, lines, _in_text = module._native_frame(page, segment.text, [span])
        page.close()
    finally:
        document.close()
    pad = module.PAD
    [(box, _covered)] = rects
    [line] = lines
    assert box == (int(line[0]) - pad, int(line[1]) - pad, int(line[2] + 1) + pad,
                   int(line[3] + 1) + pad)
    [ref] = [b for word, b in runs if word == "Ref"]
    # where T106 stopped: the word's middle before the value, its end inside the left padding
    assert (ref[0] + ref[2]) / 2 < int(line[0]) and math.ceil(ref[2]) > box[0]


def _value_ink_outside(drawn: bytes, hidden: bytes, boxes: list) -> tuple | None:
    """Where the value's ink (darker with it drawn than without it, by more than 24 of 255, as the
    review's probe measured) lies outside every drawn box: the bounding box of it, or None."""
    from PIL import ImageChops, ImageDraw

    ink = ImageChops.subtract(rendered(hidden).convert("L"), rendered(drawn).convert("L"))
    paint = ImageDraw.Draw(ink)
    for box, _covered in boxes:
        paint.rectangle((box[0], box[1], box[2] - 1, box[3] - 1), fill=0)
    return ink.point(lambda v: 255 if v > 24 else 0).getbbox()


def test_an_italic_value_right_after_a_tight_word_has_no_ink_outside_its_box(monkeypatch):
    """gap T147: the padding used to stop at a kept word beside the value (gap T106). With "Ref "
    drawn tight before an italic name, the left padding was cut back to the value's edge and the
    name's italic J reached up to 4 pixels past its box. The box is padded in full now: none of
    the value's ink is left outside it, and the kept words stay."""
    monkeypatch.setattr(sys.modules[__name__], "FONT",
                        b"<< /Type /Font /Subtype /Type1 /BaseFont /Times-Italic >>")
    head = b"BT /F1 12 Tf -0.4 Tc 40.25 720 Td (Ref ) Tj "
    drawn = build([head + b"(Jeff) Tj (. next) Tj ET"])
    hidden = build([head + b"3 Tr (Jeff) Tj 0 Tr (. next) Tj ET"])  # the same, the name unseen
    segment = extract(drawn, "a.pdf", ocr=False).segments[0]
    start = segment.text.index("Jeff")  # the fixture's span, never how the writer places it
    out, boxes, _sizes, _layers = _written(drawn, [Span(segment.anchor.path, start, start + 4,
                                                        "PERSON", "blackout")])
    assert _value_ink_outside(drawn, hidden, boxes[0]) is None
    text = page_text(out)
    assert "Jeff" not in text and "Ref" in text and "next" in text


@pytest.mark.parametrize("kept", [b"1", b"l"], ids=["digit", "letter"])
def test_a_letter_or_digit_drawn_tight_against_a_value_still_refuses_the_copy(kept):
    """gap T147: only a mark with no letter or digit may lie beside the value under its box (the
    user's decision: boxes may cover kept `_` `.` `-`, any other kept text is refused). A digit
    drawn tight against an ID, which the finding's span missed, refuses the copy."""
    with pytest.raises(RedactionError) as error:
        _redact_value(TIGHT % kept, "ABCDE1234F", "IN_PAN")
    assert (error.value.code, error.value.detail) == ("verification_failed", "pdf_kept_text_under_box")


def test_a_mark_over_the_values_characters_is_still_refused():
    """gap T147: a mark drawn so close that its centre is within the value's characters (much
    tighter spacing) is still kept text under the box."""
    stream = b"BT /F1 6 Tf -1 Tc 40.25 720 Td (PAN ABCDE1234F, next) Tj ET"
    with pytest.raises(RedactionError) as error:
        _redact_value(stream, "ABCDE1234F", "IN_PAN")
    assert error.value.detail == "pdf_kept_text_under_box"


def _upright(*boxes, upright: bool = True) -> "module.TextFrame":
    """gap T147: what `_in_text` gives for an unturned page whose text reads upright: each box in
    page points (the same box flipped), and upright."""
    return module.TextFrame({b: (b[0], 400 - b[3], b[2], 400 - b[1]) for b in boxes}, upright)


def test_a_word_on_another_line_inside_a_box_is_still_judged_by_the_box():
    """gap T147: only a word on the box's own line is judged by the value's characters; another
    line's word whose centre is inside the drawn box is still under it."""
    rects = [((100, 100, 200, 120), "x")]
    line = (101.0, 101.0, 199.0, 119.0)
    other = (101.0, 60.0, 199.0, 80.0)
    below = ("Smith", (150, 112, 260, 140))  # centre (205, 126): outside the box
    past_the_edge = (",", (196, 102, 202, 118))  # centre x 199: in the box, past the line
    frame = _upright(line, other, below[1], past_the_edge[1], (120, 102, 160, 118))
    assert not module._under_box(below, rects, [line], frame)
    assert module._under_box(("Smith", (120, 102, 160, 118)), rects, [line], frame)  # over the value
    assert not module._under_box(past_the_edge, rects, [line], frame)  # beside it, on its line
    assert module._under_box(("Smith", past_the_edge[1]), rects, [line], frame)  # a word: refused
    assert module._under_box(past_the_edge, rects)  # no line known (OCR pages): the box decides
    # the same place, but the box's line is elsewhere: another line's word, judged by the box
    assert module._under_box(past_the_edge, rects, [other], frame)


def test_leader_characters_are_excused_only_on_the_boxs_own_line():
    """gap T147: leader characters may lie under a box only on the line of the value it covers
    (the fill-in line the value is printed on); on another line, or where no line is known, a
    word of them inside a box is kept text under it, as any other."""
    rects = [((100, 100, 200, 120), "x")]
    line = (101.0, 101.0, 199.0, 119.0)
    leaders = ("______", (110, 102, 190, 118))  # centre (150, 110): over the value
    assert not module._under_box(leaders, rects, [line])
    assert module._under_box(leaders, rects, [(101.0, 60.0, 199.0, 80.0)])  # the box's line is elsewhere
    assert module._under_box(leaders, rects)  # no line known
    # in the page's coordinates (an unturned page: the same lines, flipped), as the writer gives them
    other = (101.0, 60.0, 199.0, 80.0)
    frame = _upright(line, other, leaders[1])
    assert not module._under_box(leaders, rects, [line], frame)
    assert module._under_box(leaders, rects, [other], frame)


def _fill_in_line(page_dict: bytes) -> tuple[bytes, bytes, Span]:
    """A name printed on a fill-in line on a page with `page_dict` (/Rotate): the page, the same
    page with the name drawn invisibly (3 Tr), and the name's span."""
    line = b"BT /F1 11 Tf 72 700 Td (Name:) Tj ET BT /F1 11 Tf 110 699 Td (" + b"_" * 30 + b") Tj ET "
    name = b"BT /F1 11 Tf 150 700 Td (Jeff Griff) Tj ET"
    drawn = build([line + name], page_dict=page_dict)
    hidden = build([line + name.replace(b"Td (", b"Td 3 Tr (")], page_dict=page_dict)
    segment = extract(drawn, "a.pdf", ocr=False).segments[0]
    start = segment.text.index("Jeff Griff")  # the fixture's span, never how the writer places it
    return drawn, hidden, Span(segment.anchor.path, start, start + 10, "PERSON", "blackout")


@pytest.mark.parametrize("font", [b"Helvetica", b"Times-Italic"])
@pytest.mark.parametrize("turn", [b"/Rotate 90", b"/Rotate 270"])
def test_a_name_on_a_fill_in_line_is_redacted_on_a_turned_page(monkeypatch, turn, font):
    """gap T147: on a page turned 90 or 270 degrees the text runs down the rendered page, so each
    of the name's characters gets a box of its own and an underscore lying across two of them was
    on neither one's line in the picture: the copy was refused. The line is judged in the page's
    own coordinates: the copy is written, the name gone, none of its ink outside the boxes."""
    monkeypatch.setattr(sys.modules[__name__], "FONT",
                        b"<< /Type /Font /Subtype /Type1 /BaseFont /" + font + b" >>")
    drawn, hidden, span = _fill_in_line(turn)
    out, boxes, _sizes, _layers = _written(drawn, [span])
    assert _value_ink_outside(drawn, hidden, boxes[0]) is None
    text = page_text(out)
    assert "Jeff" not in text and "Griff" not in text and "Name:" in text and "_" * 30 in text


LANDSCAPE = {"90": (b"/Rotate 90", b"0 1 -1 0 612 0 cm "), "270": (b"/Rotate 270", b"0 -1 1 0 0 792 cm ")}


@pytest.mark.parametrize("turn", ["90", "270"])
@pytest.mark.parametrize("below", [7, -7], ids=["below", "above"])
def test_leaders_on_the_next_line_of_a_landscape_page_are_still_refused(turn, below):
    """gap T147: a landscape page is turned (/Rotate 90 or 270) with its content turned back by
    a transform, so its text runs along the page's y. Judged in the page's coordinates, a word of
    leaders on the next line, under the name's box, counted as on the name's line and was let
    through. The line is judged across the way the characters run (their angle): refused."""
    rotate, cm = LANDSCAPE[turn]
    name = b"BT /F1 11 Tf 150 300 Td (Jeff Griff) Tj ET "
    stream = b"q " + cm + b"BT /F1 11 Tf 150 %d Td (______) Tj ET " % (300 - below) + name + b"Q"
    data = build([stream], page_dict=rotate)
    segment = extract(data, "a.pdf", ocr=False).segments[0]
    start = segment.text.index("Jeff Griff")  # the fixture's span, never how the writer places it
    with pytest.raises(RedactionError) as error:
        _written(data, [Span(segment.anchor.path, start, start + 10, "PERSON", "blackout")])
    assert (error.value.code, error.value.detail) == ("verification_failed", "pdf_kept_text_under_box")


def test_a_name_on_a_fill_in_line_of_a_landscape_page_is_redacted():
    """gap T147: on the same landscape page (/Rotate 90), a fill-in line the name is printed on
    is on the name's line across the way the characters run: written, none of the name's ink
    outside its box. (At /Rotate 270 this layout is refused, as before: PDFium reads the label and
    the underscores as one kept word there, and "Name:" is under the box.)"""
    rotate, cm = LANDSCAPE["90"]
    line = (b"BT /F1 11 Tf 72 300 Td (Name:) Tj ET BT /F1 11 Tf 110 299 Td (" + b"_" * 30
            + b") Tj ET ")
    name = b"BT /F1 11 Tf 150 300 Td (Jeff Griff) Tj ET "
    drawn = build([b"q " + cm + line + name + b"Q"], page_dict=rotate)
    hidden = build([b"q " + cm + line + name.replace(b"Td (", b"Td 3 Tr (") + b"Q"], page_dict=rotate)
    segment = extract(drawn, "a.pdf", ocr=False).segments[0]
    start = segment.text.index("Jeff Griff")  # the fixture's span, never how the writer places it
    out, boxes, _sizes, _layers = _written(drawn, [Span(segment.anchor.path, start, start + 10,
                                                        "PERSON", "blackout")])
    assert _value_ink_outside(drawn, hidden, boxes[0]) is None
    assert "Griff" not in page_text(out) and "_" * 30 in page_text(out)


TURNED = {"rotate-90": (b"/Rotate 90", b"", 700), "rotate-270": (b"/Rotate 270", b"", 700),
          "text-turned-90": (b"", b"0 1 -1 0 612 0 cm ", 300)}


@pytest.mark.parametrize("setup", list(TURNED))
def test_a_mark_on_the_next_line_of_a_turned_page_is_refused(setup):
    """gap T147: where the text runs down the rendered page (a page turned 90 or 270 degrees with
    its content drawn unturned, or an upright page with its text turned), the next text line is
    the neighbouring column of the picture, and the picture took a `*` there for a mark beside the
    name's characters. The user, 2026-12-08, "Refuse marks on turned pages": a mark under a box
    is excused only where the text reads upright in the picture; here it refuses the copy."""
    rotate, cm, y = TURNED[setup]
    other = b"BT /F1 11 Tf 170 %d Td (*) Tj ET " % (y - 7)  # under the name's box
    name = b"BT /F1 11 Tf 150 %d Td (Jeff Griff) Tj ET " % y
    data = build([b"q " + cm + other + name + b"Q"], page_dict=rotate)
    segment = extract(data, "a.pdf", ocr=False).segments[0]
    start = segment.text.index("Jeff Griff")  # the fixture's span, never how the writer places it
    with pytest.raises(RedactionError) as error:
        _written(data, [Span(segment.anchor.path, start, start + 10, "PERSON", "blackout")])
    assert (error.value.code, error.value.detail) == ("verification_failed", "pdf_kept_text_under_box")


@pytest.mark.parametrize("setup", list(TURNED))
def test_a_mark_right_after_a_name_on_a_turned_page_is_refused(setup):
    """gap T147: on the same pages a comma drawn tight after the name, under its box, refuses the
    copy too (on an upright page it is written: the mark tests above)."""
    rotate, cm, y = TURNED[setup]
    stream = b"q " + cm + b"BT /F1 6 Tf -0.3 Tc 150 %d Td (Jeff Griff) Tj (,) Tj ET Q" % y
    data = build([stream], page_dict=rotate)
    segment = extract(data, "a.pdf", ocr=False).segments[0]
    start = segment.text.index("Jeff Griff")  # the fixture's span, never how the writer places it
    with pytest.raises(RedactionError) as error:
        _written(data, [Span(segment.anchor.path, start, start + 10, "PERSON", "blackout")])
    assert (error.value.code, error.value.detail) == ("verification_failed", "pdf_kept_text_under_box")


def test_a_mark_beside_a_value_is_excused_only_on_upright_text():
    """gap T147: the mark rule applies only where the text reads upright in the picture; on a
    turned page, or where the characters' angle is not known, a mark under a box is refused."""
    rects = [((100, 100, 200, 120), "x")]
    line = (101.0, 101.0, 190.0, 119.0)
    comma = (",", (192, 102, 196, 118))  # centre x 194: in the box, past the value's characters
    assert not module._under_box(comma, rects, [line], _upright(line, comma[1]))
    assert module._under_box(comma, rects, [line], _upright(line, comma[1], upright=False))
    assert module._under_box(comma, rects, [line])  # the angle not known


def test_a_fill_in_line_on_a_page_turned_upside_down_is_still_refused():
    """gap T147: a page turned 180 degrees is refused as before (recorded in the T147 row): a kept
    word of the label is read joined across the line there, and lies under the name's box."""
    drawn, _hidden, span = _fill_in_line(b"/Rotate 180")
    with pytest.raises(RedactionError) as error:
        _written(drawn, [span])
    assert (error.value.code, error.value.detail) == ("verification_failed", "pdf_kept_text_under_box")


@pytest.mark.parametrize("mark", ["\u093e", "\u094d", "\u0e31", "\u0e48", "\u05b7"],
                         ids=["devanagari-aa", "virama", "thai-mai-han-akat", "thai-mai-ek", "hebrew-patah"])
def test_a_combining_mark_beside_a_value_counts_as_a_letter(mark):
    """gap T147: a combining mark (Unicode category M) is part of a letter the value's span
    missed, so a kept word of it beside the value under the box is refused, as a letter is; a
    plain mark there is not."""
    rects = [((100, 100, 200, 120), "x")]
    line = (101.0, 101.0, 190.0, 119.0)
    beside = (192, 102, 196, 118)  # centre x 194: in the box, past the value's characters
    frame = _upright(line, beside)
    assert module._under_box((mark, beside), rects, [line], frame)
    assert module._under_box(("\u0915" + mark, beside), rects, [line], frame)
    assert not module._under_box((",", beside), rects, [line], frame)
