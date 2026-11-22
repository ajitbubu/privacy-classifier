"""A filled PDF form's answers are scanned (web W31). The values typed into form
fields are not in the page's text, so before this a filled form was scanned
without them. PDFs are built here from invented values."""

import io

import pytest
from test_redact_pdf import build, text_stream

from pii_app.extract import core as extract_mod
from pii_app.extract.core import extract, extract_stream
from pii_app.pipeline import Pipeline
from pii_app.transform.redact import WRITERS

EMAIL, PHONE = "asha.verma@example.com", "+91 98765 43210"
WIDGETS = [
    # 100: a text field with a tooltip, which names it
    b"<< /Type /Annot /Subtype /Widget /FT /Tx /Rect [72 600 300 620] /T (full_name)"
    b" /TU (Full name) /V (Asha Verma) >>",
    # 101: a text field under a parent (102): its full name joins both
    b"<< /Type /Annot /Subtype /Widget /FT /Tx /Rect [72 570 300 590] /T (email)"
    b" /V (" + EMAIL.encode() + b") /Parent 102 0 R >>",
    b"<< /T (applicant) /Kids [101 0 R] >>",
    # 103: a check box: a name, not text
    b"<< /Type /Annot /Subtype /Widget /FT /Btn /Rect [72 540 84 552] /T (agree) /V /Yes /AS /Yes >>",
    # 104, 105: radio buttons whose parent (106) holds the choice, a name
    b"<< /Type /Annot /Subtype /Widget /Rect [72 510 84 522] /Parent 106 0 R /AS /F >>",
    b"<< /Type /Annot /Subtype /Widget /Rect [90 510 102 522] /Parent 106 0 R /AS /Off >>",
    b"<< /FT /Btn /T (gender) /V /F /Kids [104 0 R 105 0 R] >>",
    # 107: a list box with two choices
    b"<< /Type /Annot /Subtype /Widget /FT /Ch /Rect [72 470 300 500] /T (services)"
    b" /V [(Debit card) (Net banking)] >>",
    # 108: an empty field
    b"<< /Type /Annot /Subtype /Widget /FT /Tx /Rect [72 440 300 460] /T (nominee) /V () >>",
    # 109: a link, not a form field
    b"<< /Type /Annot /Subtype /Link /Rect [72 410 300 430] >>",
    # 110, 111: two widgets of one field (112): its value once
    b"<< /Type /Annot /Subtype /Widget /Rect [72 380 300 400] /Parent 112 0 R >>",
    b"<< /Type /Annot /Subtype /Widget /Rect [72 350 300 370] /Parent 112 0 R >>",
    b"<< /FT /Tx /T (phone) /V (" + PHONE.encode() + b") /Kids [110 0 R 111 0 R] >>",
]
ANNOTS = b"/Annots [100 0 R 101 0 R 103 0 R 104 0 R 105 0 R 107 0 R 108 0 R 109 0 R 110 0 R 111 0 R]"
FORM_TEXT = ("Full name: Asha Verma\n"
             f"applicant.email: {EMAIL}\n"
             "services: Debit card, Net banking\n"
             f"phone: {PHONE}")
LABELS = ["Full name", "applicant.email", "services", "phone"]


@pytest.fixture(autouse=True)
def rules_only(monkeypatch):
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_OCR", "off")


def form_pdf(page_text: bytes = text_stream(["Savings account opening form"])) -> bytes:
    return build([page_text], extra=WIDGETS, page_dict=ANNOTS)


# web W31
def test_a_pages_form_values_are_a_segment_of_label_value_lines():
    document = extract(form_pdf(), "form.pdf", ocr=False)
    page, form = document.segments
    assert (page.anchor.path, page.method) == ("pdf/page/1", "pdf_native")
    assert form.text == FORM_TEXT  # no check box, radio choice, empty field or link
    assert (form.method, form.anchor.path, form.anchor.page) == ("pdf_form", "pdf/page/1/form", 1)
    assert [form.text[start:end] for start, end in form.label_spans] == LABELS
    assert not any("form values" in warning for warning in document.warnings)


# web W31
def test_a_page_with_only_form_values_is_still_reported_as_not_read():
    document = extract(form_pdf(page_text=b""), "form.pdf", ocr=False)
    [form] = document.segments
    assert form.text == FORM_TEXT
    assert [skip.code for skip in document.skipped] == ["page_without_text_ocr_off"]


# web W31
def test_the_form_values_are_scanned_and_the_labels_are_not_findings():
    findings = Pipeline().scan_document(extract(form_pdf(), "form.pdf", ocr=False))
    in_form = [f for f in findings if f.anchor.path == "pdf/page/1/form"]
    assert {"EMAIL", "PHONE"} <= {f.entity for f in in_form}
    form = FORM_TEXT
    for label in LABELS:
        start = form.index(label)
        assert not any(f.start < start + len(label) and start < f.end and f.end <= start + len(label)
                       for f in in_form)


# web W31: a large PDF is read page by page through the same reader
def test_a_streamed_pdf_has_the_form_values_too(monkeypatch):
    data = form_pdf()
    monkeypatch.setattr(extract_mod, "MAX_BYTES", 100)
    documents = list(extract_stream(io.BytesIO(data), "form.pdf", len(data), ocr=False))
    segments = [s for d in documents for s in d.segments]
    assert [(s.anchor.path, s.method) for s in segments] == [
        ("pdf/page/1", "pdf_native"), ("pdf/page/1/form", "pdf_form")]
    assert segments[1].text == FORM_TEXT
    assert [segments[1].text[a:b] for a, b in segments[1].label_spans] == LABELS


# web W31 (review of PR #9): a page read with OCR still has its stored form values read: a
# value need not be drawn (a hidden field, a stale appearance), so OCR alone can miss it
def test_a_page_read_with_ocr_still_has_its_form_values(monkeypatch):
    def ocr_pages(reader, source, **_):
        yield 0, "Savings account opening form", "pdf_ocr", "Page 1: OCR used.", None

    monkeypatch.setattr(extract_mod, "pdf_pages", ocr_pages)
    document = extract(form_pdf(page_text=b""), "form.pdf", ocr=True)
    assert [s.method for s in document.segments] == ["pdf_ocr", "pdf_form"]
    assert document.segments[1].text == FORM_TEXT


# Review of PR #9: a /Parent chain that loops hung extraction for good (the scheduler and
# POST /v1/scans parse in-process). It now fails the file explicitly.
def test_a_form_field_whose_parents_loop_fails_the_file_explicitly():
    from pii_app.schema import ScanError

    looping = [b"<< /Type /Annot /Subtype /Widget /Rect [72 600 300 620] /Parent 101 0 R >>",
               b"<< /T (p) /FT /Tx /V (x) /Parent 100 0 R >>"]
    data = build([text_stream(["Form"])], extra=looping, page_dict=b"/Annots [100 0 R]")
    with pytest.raises(ScanError) as error:
        extract(data, "form.pdf", ocr=False)
    assert error.value.code == "pdf_form_invalid"


# Review of PR #9: a value pypdf cannot decode as PDF text (raw UTF-8 from a non-conformant
# producer: "í" is C3 AD, and AD is undefined) is decoded here, never dropped
def test_a_byte_string_value_is_decoded_not_dropped():
    value = "María maria@example.com".encode()
    widget = [b"<< /Type /Annot /Subtype /Widget /Rect [72 600 300 620] /FT /Tx /T (name) /V <"
              + value.hex().encode() + b"> >>"]
    data = build([text_stream(["Form"])], extra=widget, page_dict=b"/Annots [100 0 R]")
    [_page, form] = extract(data, "form.pdf", ocr=False).segments
    assert form.text == "name: María maria@example.com"


# Review of PR #9: a signature field's value is a dictionary of binary data, not text; it
# was scanned as tens of thousands of characters of escaped bytes
def test_a_signature_field_gives_no_text():
    signed = [b"<< /Type /Annot /Subtype /Widget /Rect [72 600 300 620] /FT /Sig /T (sig) /V 101 0 R >>",
              b"<< /Type /Sig /Filter /Adobe.PPKLite /Contents <" + b"00" * 4096 + b"> >>"]
    data = build([text_stream(["Signed form"])], extra=signed, page_dict=b"/Annots [100 0 R]")
    assert [s.anchor.path for s in extract(data, "form.pdf", ocr=False).segments] == ["pdf/page/1"]


# web W31: the redacted copy is page images without form fields, so a finding in a
# form value is removed with them; the copy still passes its checks
def test_a_form_pdf_is_redacted_without_its_form_values():
    from test_redact_pdf import spans_for

    data = form_pdf()
    spans = spans_for(data)
    assert any(span.locus == "pdf/page/1/form" for span in spans)
    redacted = WRITERS[".pdf"](data, spans)
    assert redacted.masked == len(spans)
    assert EMAIL.encode() not in redacted.data and b"Asha Verma" not in redacted.data
    from pypdf import PdfReader

    assert all("/Annots" not in page for page in PdfReader(io.BytesIO(redacted.data)).pages)
