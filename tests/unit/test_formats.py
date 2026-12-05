"""New document formats and the type read from the content (web W18; PRD U2, U3).

Synthetic values only. tests/fixtures/staff.xls was written once with xlwt (BSD):
sheet Staff (name, email, joined: Ravi Kumar, ravi.k@example.com, 2024-03-01) and sheet Notes
(note: call 555-123-4567)."""

import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from pii_app.extract import core
from pii_app.extract.core import extract
from pii_app.extract.formats import check_signature, html_text, rtf_text, svg_text
from pii_app.schema import ScanError
from pii_app.transform.preview import place_of

FIXTURES = Path(__file__).parent.parent / "fixtures"

_CT = ('<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
       '<Default Extension="xml" ContentType="application/xml"/></Types>')
_NS = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
       'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
       'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"


def _slide(*paragraphs: str) -> str:
    body = "".join(f"<a:p><a:r><a:t>{p}</a:t></a:r></a:p>" for p in paragraphs)
    return f'<p:sld {_NS}><p:cSld><p:spTree><p:sp><p:txBody>{body}</p:txBody></p:sp></p:spTree></p:cSld></p:sld>'


def _shape(text: str, placeholder: str | None = None) -> str:
    """A shape, a placeholder when `placeholder` is a type ("" for one without a type)."""
    ph = "" if placeholder is None else (f'<p:ph type="{placeholder}"/>' if placeholder else "<p:ph/>")
    return (f"<p:sp><p:nvSpPr><p:cNvPr id=\"2\" name=\"s\"/><p:cNvSpPr/><p:nvPr>{ph}</p:nvPr></p:nvSpPr>"
            f"<p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>")


def _part(root: str, *shapes: str, after: str = "") -> str:
    return f'<p:{root} {_NS}><p:cSld><p:spTree>{"".join(shapes)}</p:spTree></p:cSld>{after}</p:{root}>'


def pptx(embedded: bool = False, masters: bool = False, broken_master: bool = False) -> bytes:
    """Two slides listed in the order slide2, slide1 (the deck's order is not the file names'),
    the first with a table cell and a line break, the second with speaker notes. With masters
    (web W128): a slide master with one layout, a notes master and a handout master, each with
    prompt placeholders, a date field and text of its own; broken_master: the slide master
    isn't XML."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml", _CT)
        lists = rels = ""
        if masters:
            lists = ('<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId3"/></p:sldMasterIdLst>'
                     '<p:notesMasterIdLst><p:notesMasterId r:id="rId4"/></p:notesMasterIdLst>'
                     '<p:handoutMasterIdLst><p:handoutMasterId r:id="rId5"/></p:handoutMasterIdLst>')
            rels = (f'<Relationship Id="rId3" Type="{_TYPE}slideMaster" Target="slideMasters/slideMaster1.xml"/>'
                    f'<Relationship Id="rId4" Type="{_TYPE}notesMaster" Target="notesMasters/notesMaster1.xml"/>'
                    f'<Relationship Id="rId5" Type="{_TYPE}handoutMaster" '
                    'Target="handoutMasters/handoutMaster1.xml"/>')
            z.writestr("ppt/slideMasters/slideMaster1.xml", _part(
                "sldMaster", _shape("Click to edit Master title style", "title"),
                _shape("Click to edit Master text styles", "body"), _shape("Second level", ""),
                _shape("Prepared by Meera Iyer", "ftr"), _shape("Acme HR · asha.rao@example.com"),
                _shape("Click icon to add picture", "pic"),
                _shape('</a:t></a:r><a:fld id="{1}" type="datetimeFigureOut"><a:t>6/13/2012</a:t></a:fld><a:r><a:t>',
                       "dt"),
                after='<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>')
                if not broken_master else "<p:sldMaster")
            z.writestr("ppt/slideMasters/_rels/slideMaster1.xml.rels",
                       f'<Relationships xmlns="{_RELS}"><Relationship Id="rId1" Type="{_TYPE}slideLayout" '
                       'Target="../slideLayouts/slideLayout1.xml"/></Relationships>')
            z.writestr("ppt/slideLayouts/slideLayout1.xml", _part(
                "sldLayout", _shape("Click to add name", "ctrTitle"), _shape("Click to add role", "subTitle"),
                _shape("Confidential: Ravi Kumar")))
            z.writestr("ppt/notesMasters/notesMaster1.xml", _part(
                "notesMaster", _shape("Click to edit Master text styles", "body"), _shape("HR notes", "hdr")))
            z.writestr("ppt/handoutMasters/handoutMaster1.xml", _part(
                "handoutMaster", _shape("Handout for PAN ABCDE1234F", "ftr")))
        z.writestr("ppt/presentation.xml",
                   f'<p:presentation {_NS}>{lists}<p:sldIdLst><p:sldId id="256" r:id="rId2"/>'
                   '<p:sldId id="257" r:id="rId1"/></p:sldIdLst></p:presentation>')
        z.writestr("ppt/_rels/presentation.xml.rels",
                   f'<Relationships xmlns="{_RELS}"><Relationship Id="rId1" Type="{_TYPE}slide" '
                   f'Target="slides/slide1.xml"/><Relationship Id="rId2" Type="{_TYPE}slide" '
                   f'Target="slides/slide2.xml"/>{rels}</Relationships>')
        z.writestr("ppt/slides/slide2.xml",
                   f'<p:sld {_NS}><p:cSld><p:spTree><p:sp><p:txBody>'
                   '<a:p><a:r><a:t>Contact Asha</a:t></a:r><a:br/><a:r><a:t>asha@example.com</a:t></a:r></a:p>'
                   '</p:txBody></p:sp><p:graphicFrame><a:graphic><a:graphicData><a:tbl><a:tr><a:tc><a:txBody>'
                   '<a:p><a:r><a:t>Phone 555-123-4567</a:t></a:r></a:p></a:txBody></a:tc></a:tr></a:tbl>'
                   '</a:graphicData></a:graphic></p:graphicFrame></p:spTree></p:cSld></p:sld>')
        z.writestr("ppt/slides/slide1.xml", _slide("Quarterly plan", "  "))
        z.writestr("ppt/slides/_rels/slide1.xml.rels",
                   f'<Relationships xmlns="{_RELS}"><Relationship Id="rId9" Type="{_TYPE}notesSlide" '
                   'Target="../notesSlides/notesSlide1.xml"/></Relationships>')
        z.writestr("ppt/notesSlides/notesSlide1.xml",
                   f'<p:notes {_NS}><p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r>'
                   '<a:t>Speaker: ravi.k@example.com</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:notes>')
        if embedded:
            z.writestr("ppt/embeddings/Microsoft_Excel_Worksheet.xlsx", b"PK\x03\x04 a chart's data")
    return out.getvalue()


# --- PowerPoint --------------------------------------------------------------------------------

def test_a_deck_is_read_in_its_order_with_notes_and_tables():
    document = extract(pptx(), "deck.pptx", ocr=False)
    rows = [(s.anchor.path, s.anchor.page, s.text) for s in document.segments]
    assert rows == [
        ("pptx/slide/1/para/1", 1, "Contact Asha\nasha@example.com"),
        ("pptx/slide/1/para/2", 1, "Phone 555-123-4567"),
        ("pptx/slide/2/para/1", 2, "Quarterly plan"),
        ("pptx/slide/2/notes/para/1", 2, "Speaker: ravi.k@example.com"),
    ]
    assert document.skipped == []


def test_a_decks_masters_and_layouts_are_read_once_after_its_slides_without_their_prompts():  # web W128
    document = extract(pptx(masters=True), "deck.pptx", ocr=False)
    rows = [(s.anchor.path, s.anchor.page, s.text) for s in document.segments]
    assert rows[4:] == [
        ("pptx/master/1/para/1", None, "Prepared by Meera Iyer"),  # a footer placeholder: read
        ("pptx/master/1/para/2", None, "Acme HR · asha.rao@example.com"),
        ("pptx/layout/1/para/1", None, "Confidential: Ravi Kumar"),
        ("pptx/notes_master/para/1", None, "HR notes"),
        ("pptx/handout_master/para/1", None, "Handout for PAN ABCDE1234F"),
    ]
    assert [place_of(path).where for path, _, _ in rows[4:]] == [
        "Slide master 1", "Slide master 1", "Layout 1", "Notes master", "Handout master"]
    assert document.skipped == []  # the picture prompt and the date field (6/13/2012) left out


def test_a_master_that_cannot_be_read_is_counted_and_the_slides_still_read():  # web W128
    document = extract(pptx(masters=True, broken_master=True), "deck.pptx", ocr=False)
    assert [s.anchor.path for s in document.segments][4:] == ["pptx/notes_master/para/1", "pptx/handout_master/para/1"]
    assert [(s.code, s.locus, s.detail) for s in document.skipped] == [("masters_not_read", "pptx/masters", "1")]


def test_a_decks_embedded_objects_are_listed_not_refused():
    document = extract(pptx(embedded=True), "deck.pptx", ocr=False)
    assert [(s.code, s.locus) for s in document.skipped] == [("embedded_object_not_scanned", "pptx/embeddings")]
    assert len(document.segments) == 4


def test_a_deck_with_a_macro_is_refused():
    data = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(pptx())) as source, zipfile.ZipFile(data, "w") as target:
        for item in source.infolist():
            target.writestr(item, source.read(item))
        target.writestr("ppt/vbaProject.bin", b"x")
    with pytest.raises(ScanError) as error:
        extract(data.getvalue(), "deck.pptx", ocr=False)
    assert error.value.code == "macro_content_not_supported"


# --- HTML --------------------------------------------------------------------------------------

def test_html_is_its_visible_text_and_telling_attributes():
    page = (b"<html><head><title>Staff</title><style>p{color:red}</style>"
            b"<script>var email='hidden@example.com'</script></head><body>"
            b"<h1>Contact</h1><p>Asha &amp; Ravi: <b>asha@example.com</b></p><!-- old@example.com -->"
            b'<img src="x.png" alt="Photo of Ravi Kumar"><input value="555-123-4567"></body></html>')
    text = html_text(page)
    assert text.split("\n") == ["Staff", "Contact", "Asha & Ravi: asha@example.com",
                                "Photo of Ravi Kumar 555-123-4567"]
    assert "hidden@" not in text and "old@" not in text and "color" not in text
    document = extract(page, "page.html", ocr=False)
    assert document.segments[0].anchor.path == "html/text"


def test_html_in_a_declared_charset_is_read_and_an_unknown_one_refused():
    page = '<meta charset="iso-8859-1"><p>Jos\xe9 P\xe9rez</p>'.encode("latin-1")
    assert html_text(page) == "José Pérez"
    with pytest.raises(ScanError) as error:
        html_text(b"<p>\xe9\xe9</p>")
    assert error.value.code == "text_must_be_utf8"


# --- RTF ---------------------------------------------------------------------------------------

RTF = (rb"{\rtf1\ansi\ansicpg1252\deff0{\fonttbl{\f0 Calibri;}}{\colortbl;\red0\green0\blue0;}"
       rb"{\*\generator Riched20 10.0;}{\info{\author Hidden Author}}"
       rb"\pard Jos\'e9 P\'e9rez\par Email: jose@example.com\par"
       rb"\u8364?42 and {\field{\*\fldinst HYPERLINK secret}{\fldrslt call 555-123-4567}}\par"
       rb" tab\tab end\line next}")


def test_rtf_is_its_text_without_its_tables_of_fonts_or_metadata():
    text = rtf_text(RTF)
    assert text.split("\n") == ["José Pérez", "Email: jose@example.com", "€42 and call 555-123-4567",
                                "tab\tend", "next"]
    assert "Calibri" not in text and "Hidden Author" not in text and "secret" not in text
    assert extract(RTF, "letter.rtf", ocr=False).segments[0].anchor.path == "rtf/text"


def test_rtf_in_another_code_page():
    assert rtf_text(rb"{\rtf1\ansi\ansicpg1251 \'cf\'f0\'e8\'e2\'e5\'f2}") == "Привет"


# --- Excel 97-2003 ---------------------------------------------------------------------------

def test_an_xls_workbook_is_read_sheet_by_sheet():
    document = extract((FIXTURES / "staff.xls").read_bytes(), "staff.xls", ocr=False)
    text = "\n".join(s.text for s in document.segments)
    assert "ravi.k@example.com" in text and "2024-03-01" in text and "555-123-4567" in text
    assert {s.anchor.path.split("/row")[0] for s in document.segments} >= {"xls/sheet/1", "xls/sheet/2"}


# --- images ----------------------------------------------------------------------------------

@pytest.mark.parametrize("name, fmt", [("a.bmp", "BMP"), ("a.gif", "GIF"), ("a.webp", "WEBP")])
def test_new_image_types_are_read_with_ocr(monkeypatch, name, fmt):
    out = io.BytesIO()
    Image.new("RGB", (40, 20), "white").save(out, fmt)
    monkeypatch.setattr(core, "ocr_image", lambda image, lang, engine: "Asha 555-123-4567")
    document = extract(out.getvalue(), name, ocr=True)
    assert [s.text for s in document.segments] == ["Asha 555-123-4567"]
    with pytest.raises(ScanError) as error:
        extract(out.getvalue(), "a.png", ocr=True)
    assert error.value.code == "image_signature_mismatch"


# web W108: iPhone photos (HEIC/HEIF) through the `heic` extra, scan only.
# tests/fixtures/photo.heic: a 1200x300 image of invented text ("Name: Asha Rao", "Phone:
# 555-123-4567") drawn with Pillow and saved as HEIC once with macOS sips.
def test_a_heic_photo_is_read_with_ocr(monkeypatch):
    pytest.importorskip("pi_heif")
    data = (FIXTURES / "photo.heic").read_bytes()
    monkeypatch.setattr(core, "ocr_image", lambda image, lang, engine: f"{image.size} Asha 555-123-4567")
    for name in ("photo.heic", "PHOTO.heif"):
        document = extract(data, name, ocr=True)
        assert [s.text for s in document.segments] == ["(1200, 300) Asha 555-123-4567"]
        assert document.segments[0].anchor.path == "image/frame/1"
    with pytest.raises(ScanError) as error:
        extract(data, "photo.jpg", ocr=True)
    assert error.value.code == "image_signature_mismatch"


# web W108: the real OCR engine reads the fixture's text
def test_a_heic_photo_is_read_by_tesseract():
    pytest.importorskip("pi_heif")
    pytest.importorskip("pytesseract")
    import shutil

    if shutil.which("tesseract") is None:
        pytest.skip("tesseract not installed")
    document = extract((FIXTURES / "photo.heic").read_bytes(), "photo.heic", ocr=True)
    text = "\n".join(s.text for s in document.segments)
    assert "Asha Rao" in text and "555-123-4567" in text


# web W108: without the extra a HEIC photo fails, never as zero findings
def test_a_heic_photo_without_the_extra_fails(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "pi_heif", None)  # import pi_heif raises ImportError
    with pytest.raises(ScanError) as error:
        extract((FIXTURES / "photo.heic").read_bytes(), "photo.heic", ocr=True)
    assert error.value.code == "format_extra_missing"


# web W108; W110: redacted too, the copy a JPEG (redact_image.WRITTEN_AS)
def test_heic_is_accepted_for_scanning_and_redacted_as_a_jpeg():
    from pii_app.transform.redact import WRITERS
    from pii_app.transform.redact_image import WRITTEN_AS

    assert {".heic", ".heif"} <= core.ALLOWED
    assert {".heic", ".heif"} <= set(WRITERS)
    assert WRITTEN_AS == {".heic": ".jpg", ".heif": ".jpg"}
    head = (FIXTURES / "photo.heic").read_bytes()[:64]
    check_signature(".heic", head)
    check_signature(".heif", head)
    with pytest.raises(ScanError) as error:
        check_signature(".heic", b"\x89PNG\r\n\x1a\n" + b"\0" * 32)
    assert error.value.code == "image_signature_mismatch"
    with pytest.raises(ScanError) as error:  # a HEIC photo named as text
        check_signature(".txt", head)
    assert error.value.code == "file_type_mismatch"
    check_signature(".txt", b"1234ftypheic is text that happens to read so")  # no size box: text


# --- the type, from the content (PRD U3) -------------------------------------------------------

@pytest.mark.parametrize("name, data, code", [
    ("notes.txt", b"%PDF-1.7 a PDF named as text", "file_type_mismatch"),
    ("table.csv", b"PK\x03\x04 a zip named as CSV", "file_type_mismatch"),
    ("old.xls", b"PK\x03\x04 an xlsx named .xls", "file_type_mismatch"),
    ("letter.rtf", b"plain words, no RTF header", "file_type_mismatch"),
    ("deck.pptx", b"%PDF-1.7", "invalid_pptx"),
    ("scan.pdf", b"just text", "invalid_pdf_signature"),
    ("photo.webp", b"GIF89a....", "image_signature_mismatch"),
])
def test_content_that_is_not_its_extension_is_refused(name, data, code):
    with pytest.raises(ScanError) as error:
        extract(data + b" " * 64, name, ocr=True)
    assert error.value.code == code


def test_text_that_merely_starts_like_a_format_is_still_text():
    check_signature(".txt", b"BMW service record for Asha")  # BMP's "BM" is too weak to refuse
    check_signature(".csv", b"PAR1,PAR2\n1,2\n")
    assert extract(b"BMW service record", "car.txt", ocr=False).segments[0].text == "BMW service record"


def test_the_new_types_are_accepted_for_upload():
    assert {".pptx", ".html", ".htm", ".rtf", ".xls", ".bmp", ".gif", ".webp"} <= core.ALLOWED


# --- SVG drawings (web W123) ------------------------------------------------------------------

SVG = b"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 400 200">
  <title>Badge for Asha Rao</title>
  <desc>Employee badge, email asha.rao@example.com</desc>
  <style>.name { font: 12px sans-serif; content: "styled@example.com"; }</style>
  <script>var hidden = "script@example.com";</script>
  <!-- comment@example.com -->
  <g aria-label="Phone 555-123-4567">
    <text x="10" y="20">Name: <tspan font-weight="bold">Asha</tspan> <tspan>Rao</tspan></text>
    <text><textPath xlink:href="#p">Joined 2024-03-01</textPath></text>
  </g>
  <image href="data:image/png;base64,iVBORw0KGgo=" width="10" height="10"/>
  <image xlink:href="photo.png" width="10" height="10"/>
</svg>"""


def test_an_svg_is_the_words_it_shows_and_not_its_scripts_styles_or_comments():
    text, images = svg_text(SVG)
    assert text.split("\n") == ["Badge for Asha Rao", "Employee badge, email asha.rao@example.com",
                                 "Phone 555-123-4567", "Name: Asha Rao", "Joined 2024-03-01"]
    assert "script@" not in text and "styled@" not in text and "comment@" not in text
    assert images == 2


def test_an_svg_upload_is_scanned_as_one_segment_and_its_pictures_are_counted_as_not_read():
    document = extract(SVG, "badge.svg", ocr=False)
    assert [s.anchor.path for s in document.segments] == ["svg/text"]
    assert "asha.rao@example.com" in document.segments[0].text
    assert [(s.code, s.locus, s.detail) for s in document.skipped] == [
        ("embedded_image_not_scanned", "svg/images", "2")]
    assert ".svg" in core.ALLOWED
    assert place_of("svg/text").label == "Drawing text"


def test_an_html_label_in_an_svg_is_read_without_its_script():
    label = (b'<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><div xmlns="http://www.w3.org/1999/xhtml">'
             b'Owner <b>Ravi Kumar</b><script>var x = "script@example.com";</script> today</div>'
             b'</foreignObject></svg>')
    assert svg_text(label) == ("Owner Ravi Kumar today", 0)


def test_an_svg_without_pictures_is_fully_read():
    plain = b'<svg xmlns="http://www.w3.org/2000/svg"><text>Ravi Kumar</text></svg>'
    document = extract(plain, "name.svg", ocr=False)
    assert document.segments[0].text == "Ravi Kumar" and document.skipped == []


@pytest.mark.parametrize("data, code", [
    (b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY x "Asha">]><svg><text>&x;</text></svg>',
     "xml_unsafe_construct"),
    (b'<?xml version="1.0"?><!DOCTYPE svg SYSTEM "http://example.com/svg.dtd"><svg/>',
     "xml_unsafe_construct"),
    (b"<svg><text>never closed</svg>", "svg_invalid"),
    (b"<html><body>a web page named .svg</body></html>", "svg_invalid"),
    (b"\x89PNG\r\n\x1a\n a PNG named .svg", "file_type_mismatch"),
])
def test_an_svg_with_a_dtd_or_that_is_not_svg_is_refused(data, code):
    with pytest.raises(ScanError) as error:
        extract(data + b" " * 64, "drawing.svg", ocr=False)
    assert error.value.code == code
