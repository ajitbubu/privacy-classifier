"""gap T65: a PDF page whose pypdf text lost characters is scanned with PDFium's text, so
the values keep them and PDFium can place every finding on the page."""

import io
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
import pytest
from pypdf import PageObject, PdfReader

from pii_app.extract import core
from pii_app.extract.core import extract, fuller_text, plain_chars

PDF = (Path(__file__).parents[1] / "fixtures" / "extract" / "two-page.pdf").read_bytes()


@pytest.mark.parametrize("pypdf_text, pdfium_text, expected", [
    ("Phone 1 833 313 3331", "Phone +1 833-313-3331", "Phone +1 833-313-3331"),  # lost: PDFium's
    ("Phone +1 833-313-3331", "Phone +1 833-313-3331", "Phone +1 833-313-3331"),  # alike: pypdf's
    ("Phone +1\n833", "Phone +1 833", "Phone +1\n833"),  # spacing alone: pypdf's
    ("A B C", "C B A x", "A B C"),  # another order: pypdf's, never guessed
    ("ABCD", "ABC", "ABCD"),  # PDFium has fewer: pypdf's
    ("ab", "a-b\r\nc", "a-b\nc"),  # PDFium's line breaks are made \n
])
def test_pdfium_text_only_when_pypdf_lost_characters(pypdf_text, pdfium_text, expected):
    assert fuller_text(pypdf_text, pdfium_text) == expected


def _pdfium_chars(data: bytes, index: int) -> list[str]:
    document = pdfium.PdfDocument(data)
    try:
        textpage = document[index].get_textpage()
        return [c for i in range(textpage.count_chars())
                for c in plain_chars(chr(pdfium_c.FPDFText_GetUnicode(textpage, i)))]
    finally:
        document.close()


def test_a_page_pypdf_reads_short_is_scanned_with_pdfium_text(monkeypatch):
    original = PageObject.extract_text
    monkeypatch.setattr(PageObject, "extract_text",
                        lambda self, *a, **k: original(self, *a, **k).replace("@", ""))
    page = next(s for s in extract(PDF, "file.pdf", ocr=False).segments if s.anchor.path == "pdf/page/1")
    assert "@" in page.text  # the character pypdf lost is back
    # Placement (transform/redact_pdf._native_rects) needs exactly PDFium's characters.
    assert [c for char in page.text for c in plain_chars(char)] == _pdfium_chars(PDF, 0)


def test_pages_both_read_alike_are_unchanged():
    pypdf_texts = {f"pdf/page/{i + 1}": p.extract_text()
                   for i, p in enumerate(PdfReader(io.BytesIO(PDF)).pages)}
    for segment in extract(PDF, "file.pdf", ocr=False).segments:
        if segment.anchor.path in pypdf_texts:
            assert segment.text == pypdf_texts[segment.anchor.path]


def test_pypdf_text_is_kept_when_pdfium_cannot_open_the_file(monkeypatch):
    original = PageObject.extract_text
    monkeypatch.setattr(PageObject, "extract_text",
                        lambda self, *a, **k: original(self, *a, **k).replace("@", ""))
    monkeypatch.setattr(core, "_open_pdfium", lambda source: None)
    page = next(s for s in extract(PDF, "file.pdf", ocr=False).segments if s.anchor.path == "pdf/page/1")
    assert "@" not in page.text


def test_the_extraction_version_says_pdf_text_changed():
    assert core.EXTRACTION_VERSION == 3
