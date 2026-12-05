"""Pictures inside Word and PowerPoint files (web W124): read with OCR, listed when not read,
removed from a DOCX copy. Synthetic files only; OCR is a fake engine."""

import io
import random
import struct
import zipfile

import pytest
from docx import Document as WordDocument
from PIL import Image
from test_formats import pptx

from pii_app.extract import core, pictures
from pii_app.extract.core import extract
from pii_app.schema import ScanError
from pii_app.transform.preview import place_of, section_output
from pii_app.transform.redact import RedactionError, Span, redact_docx, unscanned_kept

# An EMF header (a vector picture, as Word stores logos): record 1, its bounds and frame, " EMF"
EMF = struct.pack("<II4i4i4sIIIHH", 1, 108, 0, 0, 100, 100, 0, 0, 2540, 2540, b" EMF", 0x10000, 108,
                  1, 1, 0) + b"\0" * 64


def _png(size: tuple[int, int] = (40, 20)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, "white").save(out, "PNG")
    return out.getvalue()


def _gif_animation() -> bytes:
    out = io.BytesIO()
    frames = [Image.new("RGB", (8, 8), "red"), Image.new("RGB", (8, 8), "blue")]
    frames[0].save(out, "GIF", save_all=True, append_images=frames[1:])
    return out.getvalue()


def _cut_png() -> bytes:
    """A PNG that opens but whose pixels stop halfway (noise, so the data doesn't compress away)."""
    out = io.BytesIO()
    noise = random.Random(1).randbytes(800)
    Image.frombytes("L", (40, 20), noise).save(out, "PNG")
    return out.getvalue()[: len(out.getvalue()) // 2]


def _docx(*pictures: bytes) -> bytes:
    """A letter with a picture (python-docx's own), the others swapped in under word/media."""
    word = WordDocument()
    word.add_paragraph("Letter for Ravi Kumar")
    word.add_picture(io.BytesIO(_png()))
    out = io.BytesIO()
    word.save(out)
    if not pictures:
        return out.getvalue()
    rebuilt = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(out.getvalue())) as source, zipfile.ZipFile(rebuilt, "w") as target:
        for entry in source.infolist():
            target.writestr(entry, source.read(entry.filename))
        for index, raw in enumerate(pictures, start=2):
            target.writestr(f"word/media/image{index}.bin", raw)
    return rebuilt.getvalue()


class FakeOCR:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, image):
        self.calls += 1
        return f"Badge {self.calls}: asha.rao@example.com"


def test_a_docx_picture_is_read_with_ocr_as_its_own_segment():
    engine = FakeOCR()
    document = extract(_docx(), "letter.docx", ocr=True, ocr_engine=engine)
    rows = [(s.anchor.path, s.method, s.text) for s in document.segments]
    assert rows[0][2] == "Letter for Ravi Kumar"
    assert rows[1:] == [("docx/media/1", "image_ocr", "Badge 1: asha.rao@example.com")]
    assert document.skipped == []
    assert place_of("docx/media/1").where == "Picture 1 · read from the picture"


def test_with_ocr_off_each_picture_is_listed_as_not_read_and_the_text_still_scanned():
    document = extract(_docx(), "letter.docx", ocr=False)
    assert [s.anchor.path for s in document.segments] == ["docx/body/0"]
    assert [(s.code, s.locus, s.detail) for s in document.skipped] == [
        ("embedded_image_not_scanned", "docx/media/1", "ocr_off")]


def test_pictures_ocr_cannot_read_are_listed_with_why(monkeypatch):
    broken = _cut_png()
    big = _png((50, 50))
    monkeypatch.setattr(core, "MAX_PIXELS", 1000)
    document = extract(_docx(EMF, _gif_animation(), broken, big), "letter.docx", ocr=True,
                       ocr_engine=FakeOCR())
    assert [(s.locus, s.detail) for s in document.skipped] == [
        ("docx/media/2", "type"), ("docx/media/3", "frames"), ("docx/media/4", "unreadable"),
        ("docx/media/5", "too_large")]
    assert [s.anchor.path for s in document.segments] == ["docx/body/0", "docx/media/1"]


def test_pictures_past_the_limit_are_listed(monkeypatch):
    monkeypatch.setattr(pictures, "MAX_PICTURES", 1)
    engine = FakeOCR()
    document = extract(_docx(_png()), "letter.docx", ocr=True, ocr_engine=engine)
    assert engine.calls == 1
    assert [(s.locus, s.detail) for s in document.skipped] == [("docx/media/2", "limit")]


def test_a_deck_picture_is_read_with_ocr():
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(pptx())) as source, zipfile.ZipFile(out, "w") as target:
        for entry in source.infolist():
            target.writestr(entry, source.read(entry.filename))
        target.writestr("ppt/media/image1.png", _png())
    document = extract(out.getvalue(), "deck.pptx", ocr=True, ocr_engine=FakeOCR())
    assert document.segments[-1].anchor.path == "pptx/media/1"
    assert document.segments[-1].text == "Badge 1: asha.rao@example.com"


def test_an_ocr_failure_in_a_picture_fails_the_file_never_zero_findings():
    def broken(image):
        raise RuntimeError("engine down")

    with pytest.raises(ScanError) as error:
        extract(_docx(), "letter.docx", ocr=True, ocr_engine=broken)
    assert error.value.code == "ocr_failed_or_unavailable"


# --- the DOCX copy -------------------------------------------------------------------------

def test_a_finding_in_a_picture_is_redacted_by_the_pictures_removal():
    data = _docx()
    result = redact_docx(data, [Span("docx/media/1", 9, 29, "EMAIL", "label"),
                                Span("docx/body/0", 11, 21, "PERSON", "label")])
    with zipfile.ZipFile(io.BytesIO(result.data)) as copy:
        assert not [name for name in copy.namelist() if name.startswith("word/media/")]
    assert result.masked == 2
    assert section_output(".docx", "docx/media/1") == "removed"
    assert section_output(".docx", "docx/body/0") == "text"


def test_a_finding_in_a_picture_the_file_does_not_hold_is_refused():
    with pytest.raises(RedactionError) as error:
        redact_docx(_docx(), [Span("docx/media/9", 0, 4, "EMAIL", "label")])
    assert error.value.code == "position_unmapped"


def test_pictures_not_read_do_not_block_a_docx_copy_but_other_parts_do():
    data = _docx()
    assert unscanned_kept(".docx", data, ["docx/media/1", "docx/media/2"]) is False
    assert unscanned_kept(".docx", data, ["docx/media/1", "docx/section/0/header"]) is True
    assert unscanned_kept(".pptx", data, ["pptx/media/1"]) is True


def test_an_attached_docx_s_pictures_do_not_block_the_email_copy():
    from email.message import EmailMessage

    message = EmailMessage()
    message["From"] = "hr@example.com"
    message["Subject"] = "Letter"
    message.set_content("See the letter.")
    message.add_attachment(_docx(), maintype="application",
                           subtype="vnd.openxmlformats-officedocument.wordprocessingml.document",
                           filename="letter.docx")
    data = message.as_bytes()
    assert unscanned_kept(".eml", data, ["eml/attachment/1/docx/media/1"]) is False
    assert unscanned_kept(".eml", data, ["eml/attachment/1/docx/body/0"]) is True
