"""A document's own creation date, for the doc_created retention clock (TODOS: doc_created
retention clock; gap W5, A5). Untrusted metadata: what cannot be read is None, never an error."""

import io
import zipfile
from datetime import UTC, datetime

import pytest

from pii_app.extract.properties import MAX_CORE_BYTES, created_ms, pdf_date_ms

JAN_2010 = int(datetime(2010, 1, 1, tzinfo=UTC).timestamp() * 1000)


@pytest.mark.parametrize("value, expected", [
    ("D:20100101000000Z", JAN_2010),
    ("D:20100101053000+05'30'", JAN_2010),
    ("D:20091231190000-05'00'", JAN_2010),
    ("D:20091231190000-0500", JAN_2010),
    ("D:2010", JAN_2010),
    ("20100101", JAN_2010),
    ("D:20101301", None),          # month 13
    ("yesterday", None),
    ("", None),
])
def test_pdf_dates(value, expected):
    assert pdf_date_ms(value) == expected


def test_pdf_creation_date():
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(72, 72)
    writer.add_metadata({"/CreationDate": "D:20100101000000Z"})
    out = io.BytesIO()
    writer.write(out)
    assert created_ms(out.getvalue(), "a.PDF") == JAN_2010
    plain = PdfWriter()
    plain.add_blank_page(72, 72)
    out = io.BytesIO()
    plain.write(out)
    assert created_ms(out.getvalue(), "b.pdf") is None


def test_docx_and_xlsx_core_properties():
    import docx
    import openpyxl

    document = docx.Document()
    document.core_properties.created = datetime(2010, 1, 1, tzinfo=UTC)
    out = io.BytesIO()
    document.save(out)
    assert created_ms(out.getvalue(), "a.docx") == JAN_2010
    book = openpyxl.Workbook()
    book.properties.created = datetime(2010, 1, 1)
    out = io.BytesIO()
    book.save(out)
    assert created_ms(out.getvalue(), "a.xlsx") == JAN_2010


def _zip(parts: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return out.getvalue()


CORE = (b'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/'
        b'metadata/core-properties" xmlns:dcterms="http://purl.org/dc/terms/">'
        b"<dcterms:created>%s</dcterms:created></cp:coreProperties>")


@pytest.mark.parametrize("data", [
    b"not a zip",
    _zip({"word/document.xml": b"<w/>"}),                          # no core part
    _zip({"docProps/core.xml": CORE % b"someday"}),                 # not a date
    _zip({"docProps/core.xml": CORE % b"2010" + b" " * MAX_CORE_BYTES}),  # too big to read
    _zip({"docProps/core.xml": b'<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>'}),  # entities refused
    b"%PDF-1.7 broken",
])
def test_unreadable_metadata_is_no_date(data):
    assert created_ms(data, "a.docx") is None
    assert created_ms(data, "a.pdf") is None


def test_other_types_record_no_date():
    assert created_ms(b"anything", "a.txt") is None
    assert created_ms(b"anything", "noextension") is None


def test_a_seekable_file_is_read_and_left_at_its_start():
    """gap T137: a file read in parts gives its handle, not its bytes; the extractor reads it
    from the start after."""
    import openpyxl
    from pypdf import PdfWriter

    book = openpyxl.Workbook()
    book.properties.created = datetime(2010, 1, 1)
    xlsx = io.BytesIO()
    book.save(xlsx)
    xlsx.seek(37)
    assert created_ms(xlsx, "a.xlsx") == JAN_2010 and xlsx.tell() == 0
    writer = PdfWriter()
    writer.add_blank_page(72, 72)
    writer.add_metadata({"/CreationDate": "D:20100101000000Z"})
    pdf = io.BytesIO()
    writer.write(pdf)
    assert created_ms(pdf, "a.pdf") == JAN_2010 and pdf.tell() == 0
    broken = io.BytesIO(b"PK not a zip")
    assert created_ms(broken, "a.xlsx") is None and broken.tell() == 0
    assert not broken.closed  # the caller's file stays open
