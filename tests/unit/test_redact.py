"""ui T5 (ui eng D1, D15): TXT/CSV redaction writers, 4 styles, positional
verification and re-scan. Positions come from real detection, mapped with
store.canonical_position, exactly as stored occurrences are. Invented values."""

import json

import pytest

from pii_app.extract import core as extract
from pii_app.extract.core import extract_documents
from pii_app.pipeline import Pipeline
from pii_app.store.store import canonical_position
from pii_app.transform.redact import (
    STYLES,
    WRITERS,
    Redacted,
    RedactionError,
    Span,
    mask,
    merge_spans,
    redact_csv,
    redact_docx,
    redact_eml,
    redact_json,
    redact_log,
    redact_txt,
    redact_xlsx,
    redact_xml,
    redactable_extensions,
    removal_inventory,
    rescan,
)

EMAIL = "alex.morgan@example.com"
KEY = bytes(range(32))  # gap T26a: a test key for the hash and pseudonymize styles
TOKEN = "tok_TESTTOKEN234567TESTTOKEN23"  # gap T26c: what the vault gives a tokenize span
PHONE = "+91 98765 43210"
TXT = f"Contact: {EMAIL}\nPhone: {PHONE}\nThanks — café team\n".encode()
CSV = (f"Name,Email,Phone\r\nAlex Morgan,{EMAIL},{PHONE}\r\n"
       f"Sam Lee,sam.lee@example.org,\"Phone: {PHONE}\"\r\n").encode()


def spans_for(data: bytes, filename: str, style: str) -> list[Span]:
    spans = []
    for document in extract_documents(data, filename, ocr=False):
        for finding in Pipeline().scan_document(document):
            locus, start, end = canonical_position(finding.anchor.path, finding.start,
                                                   finding.end)
            spans.append(Span(locus, start, end, finding.entity, style, key=KEY, token=TOKEN))
    return sorted(set(spans))


def verify_rescan(redacted: Redacted, filename: str):
    rescan(redacted, extract_documents(redacted.data, filename, ocr=False),
           Pipeline().scan_document)


def test_registry_lists_txt_and_csv():
    assert {".txt", ".csv"} <= set(WRITERS)


def test_mask_styles():
    assert mask("Alex", "EMAIL", "blackout") == "█" * 4
    assert mask("Alex", "EMAIL", "asterisks") == "****"
    assert mask(EMAIL, "EMAIL", "label") == "[EMAIL ADDRESS]"
    assert mask(PHONE, "PHONE", "partial") == "+** ***** *3210"
    assert mask("A-12", "PHONE", "partial") == "*-**"  # too short to keep anything
    with pytest.raises(RedactionError):
        mask("x", "EMAIL", "rot13")


@pytest.mark.parametrize("style", STYLES)
def test_txt_every_style_removes_values_and_verifies(style):
    spans = spans_for(TXT, "a.txt", style)
    assert {s.entity for s in spans} >= {"EMAIL", "PHONE"}
    redacted = redact_txt(TXT, spans)
    out = redacted.data.decode()
    assert EMAIL not in out and "98765" not in out
    assert out.endswith("Thanks — café team\n")  # untouched text is byte-identical
    assert redacted.masked == len(spans) and redacted.removals == []
    verify_rescan(redacted, "a.txt")


def test_txt_keeps_bom_and_crlf():
    data = b"\xef\xbb\xbf" + f"Email: {EMAIL}\r\nok\r\n".encode()
    redacted = redact_txt(data, spans_for(data, "a.txt", "label"))
    assert redacted.data == b"\xef\xbb\xbf" + b"Email: [EMAIL ADDRESS]\r\nok\r\n"


def test_txt_chunk_positions_are_absolute(monkeypatch):
    monkeypatch.setattr(extract, "MAX_CHARS", 60)
    data = ("filler line\n" * 10 + f"Email: {EMAIL}\n" + "more\n" * 10).encode()
    spans = spans_for(data, "big.txt", "asterisks")
    assert spans and all(s.locus == "txt/chars" for s in spans)
    out = redact_txt(data, spans).data.decode()
    assert EMAIL not in out and out.count("\n") == data.decode().count("\n")


@pytest.mark.parametrize("style", STYLES)
def test_csv_every_style_masks_cells_and_verifies(style):
    spans = spans_for(CSV, "a.csv", style)
    assert {s.entity for s in spans} >= {"EMAIL", "PHONE"}
    redacted = redact_csv(CSV, spans)
    out = redacted.data.decode()
    assert EMAIL not in out and "sam.lee@" not in out and "98765" not in out
    assert out.startswith("Name,Email,Phone\r\n")  # header and line endings kept
    assert out.count("\r\n") == 3
    verify_rescan(redacted, "a.csv")


def test_csv_masks_only_inside_the_cell():
    spans = [s for s in spans_for(CSV, "a.csv", "label") if s.entity == "EMAIL"]
    out = redact_csv(CSV, spans).data.decode().splitlines()
    assert out[1] == f"Alex Morgan,[EMAIL ADDRESS],{PHONE}"


def test_csv_span_over_a_header_label_is_refused():
    # Row 2 segment is "Name: Alex Morgan\nEmail: ...": 0-4 is the label "Name".
    with pytest.raises(RedactionError) as error:
        redact_csv(CSV, [Span("csv/row/2", 0, 4, "PERSON", "blackout")])
    assert error.value.code == "position_unmapped"


def test_bad_spans_are_refused():
    cases = [
        ([Span("text", 0, 9999, "EMAIL", "label")], "position_out_of_range"),
        ([Span("text", 3, 3, "EMAIL", "label")], "position_out_of_range"),
        ([Span("text", 0, 5, "EMAIL", "label"), Span("txt/chars", 3, 8, "EMAIL", "label")],
         "overlapping_spans"),
        ([Span("csv/row/2", 0, 3, "EMAIL", "label")], "position_unmapped"),
        ([Span("text", 0, 3, "EMAIL", "sparkle")], "unknown_style"),
    ]
    for spans, code in cases:
        with pytest.raises(RedactionError) as error:
            redact_txt(TXT, spans)
        assert error.value.code == code
    with pytest.raises(RedactionError) as error:
        redact_csv(CSV, [Span("csv/row/99", 0, 3, "EMAIL", "label")])
    assert error.value.code == "position_unmapped"


def test_rescan_refuses_a_value_left_at_a_masked_position():
    # A writer that "masked" nothing: the re-scan must catch it.
    spans = spans_for(TXT, "a.txt", "label")
    email = next(s for s in spans if s.entity == "EMAIL")
    fake = Redacted(data=TXT, masked=1, placed=[("text", email.start, email.end, "label")])
    with pytest.raises(RedactionError) as error:
        verify_rescan(fake, "a.txt")
    assert error.value.code == "residual_detection"


def test_kept_values_elsewhere_do_not_fail_the_rescan():
    phone_only = [s for s in spans_for(TXT, "a.txt", "blackout") if s.entity == "PHONE"]
    redacted = redact_txt(TXT, phone_only)
    assert EMAIL in redacted.data.decode()  # reviewer chose Keep
    verify_rescan(redacted, "a.txt")


def test_errors_carry_codes_not_values():
    with pytest.raises(RedactionError) as error:
        redact_txt(TXT, [Span("text", 9, 30, "EMAIL", "nope")])
    assert EMAIL not in str(error.value)



# --- Wave 2: LOG and JSON (ui T10) ----------------------------------------------------

LOG = f"2026-11-14 10:00:01 INFO login user={EMAIL}\n2026-11-14 10:00:02 INFO ok\n".encode()
JSON_DOC = json.dumps({
    "customer": {"name": "Sam Lee", "email": EMAIL, "phones": [PHONE, "+91 91234 56789"],
                 "account_id": 1234},
    EMAIL: {"note": "contact by email"},
    "orders": [{"id": 7, "contact": "Phone: +91 98765 43210"}],
}, indent=2).encode()


@pytest.mark.parametrize("style", STYLES)
def test_log_every_style(style):
    spans = spans_for(LOG, "a.log", style)
    assert spans and all(s.locus == "log" for s in spans)
    redacted = redact_log(LOG, spans)
    assert EMAIL not in redacted.data.decode()
    assert redacted.data.decode().endswith("INFO ok\n")
    verify_rescan(redacted, "a.log")


@pytest.mark.parametrize("style", STYLES)
def test_json_every_style_masks_values_and_keys(style):
    spans = spans_for(JSON_DOC, "a.json", style)
    entities = {s.entity for s in spans}
    assert {"EMAIL", "PHONE"} <= entities
    redacted = redact_json(JSON_DOC, spans)
    out = redacted.data.decode()
    assert EMAIL not in out and "98765" not in out and "91234" not in out
    document = json.loads(out)  # still valid JSON
    assert document["customer"]["name"] == "Sam Lee"  # untouched values stay
    assert set(document) - {"customer", "orders"} != {EMAIL}  # the email key was masked
    assert out.startswith("{\n  ")  # indentation kept
    verify_rescan(redacted, "a.json")


def test_json_compact_stays_compact_and_numbers_become_masked_strings():
    data = json.dumps({"contact": {"Phone": PHONE}, "values": [1, 2]}).encode()
    spans = spans_for(data, "a.json", "label")
    out = redact_json(data, spans).data.decode()
    assert "\n" not in out.strip()
    assert json.loads(out)["contact"]["Phone"] == "[PHONE NUMBER]"
    assert json.loads(out)["values"] == [1, 2]


def test_json_refuses_keys_that_would_collide():
    data = json.dumps({EMAIL: 1, "sam.lee@example.org": 2}).encode()
    spans = [s for s in spans_for(data, "a.json", "label") if s.entity == "EMAIL"]
    assert len(spans) == 2
    with pytest.raises(RedactionError) as error:
        redact_json(data, spans)
    assert error.value.code == "key_collision"


def test_json_refuses_positions_it_cannot_map():
    with pytest.raises(RedactionError) as error:
        redact_json(JSON_DOC, [Span("json/nowhere", 0, 3, "EMAIL", "label")])
    assert error.value.code == "position_unmapped"


def test_registry_lists_wave_two_types():
    assert redactable_extensions() == [".bmp", ".csv", ".docx", ".eml", ".gif", ".heic", ".heif",
                                       ".jpeg", ".jpg", ".json", ".log", ".md", ".pdf", ".png",
                                       ".tif", ".tiff", ".txt", ".webp", ".xlsx", ".xml"]
    # gap T42: .md; web W110: HEIC; web W122: BMP, GIF, WEBP


XML_DOC = (b'<?xml version="1.0" encoding="UTF-8"?>\n'
           b'<!-- exported for audit -->\n'
           b'<people>\n'
           b'  <person id="7" contact="alex.morgan@example.com">\n'
           b'    <name type="full">Alex Morgan</name>\n'
           b'    <phone>+91 98765 43210</phone>\n'
           b'    <note>Call <b>Sam</b> on sam.lee@example.org today</note>\n'
           b'  </person>\n'
           b'</people>\n')


@pytest.mark.parametrize("style", STYLES)
def test_xml_every_style_masks_attributes_text_and_mixed_content(style):
    spans = spans_for(XML_DOC, "a.xml", style)
    assert {"EMAIL", "PHONE"} <= {s.entity for s in spans}
    redacted = redact_xml(XML_DOC, spans)
    out = redacted.data.decode()
    assert EMAIL not in out and "sam.lee@" not in out and "98765" not in out
    assert out.startswith('<?xml version="1.0" encoding="UTF-8"?>\n<people>')
    assert "exported for audit" not in out  # the comment is dropped and listed
    assert redacted.removals == ["1 comment"]
    assert "today</note>" in out and "<b>Sam</b>" in out  # untouched text stays put
    verify_rescan(redacted, "a.xml")


def test_xml_removal_inventory_counts_what_is_dropped():
    data = (b'<?xml version="1.0"?>\n<!DOCTYPE people>\n<!-- a --><!-- b -->'
            b'<?render fast?><people><p>x</p></people>')
    assert removal_inventory(data, ".xml") == [
        "2 comments", "1 processing instruction", "the document type declaration"]
    assert removal_inventory(b"plain", ".txt") == []


def test_xml_keeps_namespace_prefixes():
    data = (b'<c:customers xmlns:c="urn:example:crm"><c:email>alex.morgan@example.com'
            b'</c:email></c:customers>')
    out = redact_xml(data, spans_for(data, "a.xml", "label")).data.decode()
    assert "<c:email>[EMAIL ADDRESS]</c:email>" in out and 'xmlns:c="urn:example:crm"' in out


def test_xml_refuses_a_span_over_a_tag_name():
    spec_locus = spans_for(XML_DOC, "a.xml", "label")[0].locus
    with pytest.raises(RedactionError) as error:
        redact_xml(XML_DOC, [Span(spec_locus, 0, 3, "EMAIL", "label")])
    assert error.value.code == "position_unmapped"


EML_DOC = (b"From: Asha Rao <asha@example.com>\n"
           b"To: ravi@example.com\n"
           b"Subject: Payroll for alex.morgan@example.com\n"
           b"Received: from mail.example.com\n"
           b"Message-ID: <abc@mail.example.com>\n"
           b"MIME-Version: 1.0\n"
           b'Content-Type: multipart/mixed; boundary="b"\n\n'
           b"--b\nContent-Type: text/plain\n\nPhone: +91 98765 43210 for the file.\n"
           b"--b\nContent-Type: text/html\n\n<p>Email <b>alex.morgan@example.com</b></p>"
           b"<script>var x='sam@example.com'</script>\n"
           b'--b\nContent-Type: text/csv\nContent-Disposition: attachment; filename="staff-alex.csv"\n\n'
           b"name,email\nSam,sam.lee@example.org\n"
           b'--b\nContent-Type: application/pdf\nContent-Disposition: attachment; filename="scan.pdf"\n\n'
           b"%PDF-1.4 nothing\n--b--\n")
EML_RAW = ["asha@example", "ravi@example", "alex.morgan", "98765", "sam.lee", "sam@example",
           "staff-alex", "scan.pdf", "Received:", "Message-ID", "<script"]


def merged(data: bytes, filename: str, style: str) -> list[Span]:
    items = [dict(locus=s.locus, locus_start=s.start, locus_end=s.end, entity=s.entity,
                  decision="redact", style=s.style, occurrence_id=str(i))
             for i, s in enumerate(spans_for(data, filename, style))]
    return [s._replace(token=TOKEN) for s in merge_spans(items, KEY)]


@pytest.mark.parametrize("style", STYLES)
def test_eml_every_style_rebuilds_from_scanned_parts(style):
    redacted = redact_eml(EML_DOC, merged(EML_DOC, "a.eml", style))
    out = redacted.data.decode()
    assert [raw for raw in EML_RAW if raw in out] == []
    assert 'filename="attachment-1.csv"' in out
    assert redacted.removals == [
        "2 other headers (Received, Message-ID)",
        "HTML formatting of 1 body (the text is kept)",
        "1 attachment that can't be redacted yet (PDF)",
        "attachment file names (replaced with attachment-1, attachment-2, ...)",
    ]
    verify_rescan(redacted, "a.eml")


def test_eml_masked_address_headers_read_back_exactly():
    import email
    import email.policy

    out = redact_eml(EML_DOC, merged(EML_DOC, "a.eml", "label")).data
    message = email.message_from_bytes(out, policy=email.policy.default)
    assert str(message["From"]) == '"[MESSAGE CONTENTS]" <>'
    assert str(message["Subject"]) == "[MESSAGE CONTENTS]"


def test_eml_header_only_findings_keep_their_header_names():
    data = b"From: a@example.org\nSubject: hello\n\nNothing here.\n"
    out = redact_eml(data, merged(data, "a.eml", "asterisks")).data.decode()
    assert out.startswith("From: ") and "a@example.org" not in out and "Subject: hello" in out


def test_eml_removal_inventory_matches_the_writer():
    assert removal_inventory(EML_DOC, ".eml") == redact_eml(
        EML_DOC, merged(EML_DOC, "a.eml", "label")).removals


def test_rescan_treats_context_findings_as_context():
    from pii_app.transform.redact import _left_over

    assert _left_over(5, 10, 5, 10)        # exactly the masked text
    assert _left_over(6, 8, 5, 10)         # inside it
    assert _left_over(3, 7, 5, 10)         # partly over it
    assert not _left_over(0, 20, 5, 10)    # around it: a block-level finding
    assert not _left_over(11, 15, 5, 10)   # elsewhere


def _xlsx(build) -> bytes:
    import io as _io

    import openpyxl

    book = openpyxl.Workbook()
    build(book)
    buffer = _io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _workbook(book):
    from openpyxl.comments import Comment
    from openpyxl.workbook.defined_name import DefinedName

    sheet = book.active
    sheet.title = "Payroll Alex"
    sheet.append(["Name", "Email", "Phone", "Total"])
    sheet.append(["Sam Lee", EMAIL, PHONE, 10])
    sheet.append(["Ravi", "ravi@example.com", "", "=D2*2"])
    sheet["A2"].comment = Comment("call alex.morgan@example.com", "HR")
    sheet["B3"].hyperlink = "mailto:ravi@example.com"
    hidden = book.create_sheet("Secret")
    hidden.append(["Email"])
    hidden.append(["hidden.person@example.net"])
    hidden.sheet_state = "hidden"
    book.defined_names["boss"] = DefinedName("boss", attr_text='"boss@example.com"')
    book.properties.creator = "Asha Rao"


XLSX_DOC = _xlsx(_workbook)


def _cells(data: bytes) -> dict:
    import io as _io

    import openpyxl

    book = openpyxl.load_workbook(_io.BytesIO(data))
    return {sheet.title: [[c.value for c in row] for row in sheet.iter_rows()]
            for sheet in book.worksheets}, book


@pytest.mark.parametrize("style", STYLES)
def test_xlsx_every_style_masks_cells_and_drops_unscanned_parts(style):
    spans = spans_for(XLSX_DOC, "a.xlsx", style)
    assert {"EMAIL", "PHONE"} <= {s.entity for s in spans}
    redacted = redact_xlsx(XLSX_DOC, spans)
    sheets, book = _cells(redacted.data)
    assert list(sheets) == ["Sheet 1"]  # hidden sheet removed, sheet name replaced
    flat = repr(sheets)
    for raw in (EMAIL, "98765", "ravi@example.com", "hidden.person", "Payroll Alex"):
        assert raw not in flat
    assert sheets["Sheet 1"][1][0] == "Sam Lee" and sheets["Sheet 1"][1][3] == 10
    assert len(book.defined_names) == 0
    import io as _io
    import zipfile

    parts = zipfile.ZipFile(_io.BytesIO(redacted.data))
    assert b"Asha Rao" not in parts.read("docProps/core.xml")  # no author stored at all
    assert not any("comments" in name or "drawing" in name for name in parts.namelist())
    sheet = book.worksheets[0]
    assert all(c.comment is None and c.hyperlink is None for row in sheet.iter_rows() for c in row)
    verify_rescan(redacted, "a.xlsx")


def test_xlsx_removal_inventory_lists_what_is_dropped():
    assert removal_inventory(XLSX_DOC, ".xlsx") == [
        "1 formula (replaced by their last saved values)",
        "1 hidden sheet",
        "1 defined name",
        "1 cell comment",
        "1 hyperlink target",
        "document properties (author, title and similar)",
        "sheet names (replaced with Sheet 1, Sheet 2, ...)",
    ]
    assert redact_xlsx(XLSX_DOC, spans_for(XLSX_DOC, "a.xlsx", "label")).removals == \
        removal_inventory(XLSX_DOC, ".xlsx")


# Regression: custom properties and data validations kept the original value in a
# copy marked verified. Found by /review + /qa on 2026-11-14 (PR #1).
def test_xlsx_parts_openpyxl_keeps_are_dropped_and_listed():
    import io as _io
    import zipfile

    from openpyxl.formatting.rule import Rule
    from openpyxl.packaging.custom import StringProperty
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.worksheet.scenario import InputCells, Scenario
    from openpyxl.worksheet.table import Table

    def build(book):
        sheet = book.active
        sheet.append(["Email", "Note"])
        sheet.append([EMAIL, "x"])
        book.custom_doc_props.append(StringProperty(name="Owner", value=EMAIL))
        rule = DataValidation(type="list", formula1=f'"{EMAIL},other"', prompt=f"use {EMAIL}")
        sheet.add_data_validation(rule)
        rule.add("B2")
        sheet.conditional_formatting.add("B2", Rule(type="containsText", operator="containsText",
                                                    text=EMAIL, formula=[f'NOT(ISERROR(SEARCH("{EMAIL}",B2)))']))
        sheet.add_table(Table(displayName="People", ref="A1:B2"))
        # Filter values and scenario inputs are copies of cell values too.
        sheet.auto_filter.ref = "A1:B2"
        sheet.auto_filter.add_filter_column(0, [EMAIL])
        sheet.scenarios.append(Scenario(name="s1", inputCells=[InputCells(r="A2", val=EMAIL)]))

    data = _xlsx(build)
    redacted = redact_xlsx(data, spans_for(data, "a.xlsx", "label"))
    parts = zipfile.ZipFile(_io.BytesIO(redacted.data))
    assert [n for n in parts.namelist() if EMAIL.encode() in parts.read(n)] == []
    assert redacted.removals == [
        "document properties (author, title and similar)",  # openpyxl's default creator
        "custom document properties",
        "1 data validation rule",
        "1 conditional formatting rule",
        "1 table definition (the cells stay)",
        "1 sheet filter",
        "1 scenario",
        "sheet names (replaced with Sheet 1, Sheet 2, ...)",
    ]
    verify_rescan(redacted, "a.xlsx")


def test_xlsx_sheet_starting_below_a1_still_maps():
    def build(book):
        sheet = book.active
        sheet["C4"], sheet["D4"] = "Name", "Email"
        sheet["C5"], sheet["D5"] = "Sam Lee", EMAIL

    data = _xlsx(build)
    out = redact_xlsx(data, spans_for(data, "a.xlsx", "label")).data
    sheets, _ = _cells(out)
    assert "[EMAIL ADDRESS]" in repr(sheets) and EMAIL not in repr(sheets)


def _docx_bytes() -> bytes:
    import io as _io

    from docx import Document as WordDocument
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    word = WordDocument()
    word.core_properties.author = "Asha Rao"
    p = word.add_paragraph("Email: alex.")
    p.add_run("morgan").bold = True                  # one value across three runs
    p.add_run("@example.com today")
    word.add_paragraph("Call +91 98765 43210 about the claim.")
    table = word.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Contact"
    table.cell(0, 1).text = "Phone: +91 91234 56789"
    word.sections[0].header.paragraphs[0].text = "Prepared for sam.lee@example.org"

    # A hyperlink whose target is an address too (targets aren't scanned).
    link_para = word.add_paragraph("See ")
    rid = link_para.part.relate_to("mailto:hidden.target@example.net",
                                   "http://schemas.openxmlformats.org/officeDocument/2006/"
                                   "relationships/hyperlink", is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), rid)
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "ravi@example.com"
    run.append(text)
    link.append(run)
    link_para._p.append(link)

    # A tracked insertion (not scanned) holding a phone number.
    tracked = word.add_paragraph("Notes: ")
    ins = OxmlElement("w:ins")
    ins.set(qn("w:id"), "1")
    ins.set(qn("w:author"), "Asha Rao")
    ins_run = OxmlElement("w:r")
    ins_text = OxmlElement("w:t")
    ins_text.text = "+91 90000 11111"
    ins_run.append(ins_text)
    ins.append(ins_run)
    tracked._p.append(ins)

    word.add_comment(p.runs[0], text="check with tracked.person@example.com", author="HR")
    buffer = _io.BytesIO()
    word.save(buffer)
    return buffer.getvalue()


DOCX_DOC = _docx_bytes()
DOCX_RAW = [EMAIL, "alex.", "98765", "91234", "sam.lee@", "ravi@example.com",
            "hidden.target", "90000", "tracked.person", "Asha Rao"]


def _docx_text(data: bytes) -> str:
    import io as _io
    import zipfile

    parts = zipfile.ZipFile(_io.BytesIO(data))
    return "".join(parts.read(n).decode("utf-8", "replace") for n in parts.namelist())


@pytest.mark.parametrize("style", STYLES)
def test_docx_every_style_masks_across_runs_and_drops_unscanned_parts(style):
    spans = spans_for(DOCX_DOC, "a.docx", style)
    assert {"EMAIL", "PHONE"} <= {s.entity for s in spans}
    redacted = redact_docx(DOCX_DOC, spans)
    everything = _docx_text(redacted.data)
    assert [raw for raw in DOCX_RAW if raw in everything] == []
    assert "Email: " in everything and "today" in everything  # text around the mask stays
    verify_rescan(redacted, "a.docx")


# Regression: a paragraph holding two values raised TypeError (the overlap check compared a
# position with a Span), so a real document's contact line or table row failed as
# redaction_failed and nothing was downloadable. Found by the person on 2026-12-03 (web W107).
def test_docx_redacts_two_values_in_one_paragraph():
    import io as _io

    import docx

    word = docx.Document()
    word.add_paragraph(f"Contact: {EMAIL} or +91 98765 43210, both today")
    buffer = _io.BytesIO()
    word.save(buffer)
    data = buffer.getvalue()
    spans = spans_for(data, "a.docx", "label")
    assert len({s.locus for s in spans}) == 1 and len(spans) >= 2  # both in the one paragraph
    redacted = redact_docx(data, spans)
    everything = _docx_text(redacted.data)
    assert EMAIL not in everything and "98765" not in everything
    assert "Contact: " in everything and "both today" in everything
    verify_rescan(redacted, "a.docx")


def test_docx_removal_inventory_lists_what_is_dropped():
    assert removal_inventory(DOCX_DOC, ".docx") == [
        "1 tracked change",
        "1 comment",
        "1 hyperlink target (the link text stays)",
        "custom XML data",  # python-docx's default template carries a customXml part
        "document properties (author, title and similar)",
    ]
    assert redact_docx(DOCX_DOC, spans_for(DOCX_DOC, "a.docx", "label")).removals == \
        removal_inventory(DOCX_DOC, ".docx")


# Regression: embedded chunks, custom XML, document variables and the template
# link were kept but never scanned. Found by /review on 2026-11-14 (PR #1).
def test_docx_unread_parts_are_dropped_and_listed():
    import io as _io
    import zipfile

    from docx import Document as WordDocument
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.opc.packuri import PackURI
    from docx.opc.part import Part
    from docx.oxml import parse_xml

    ns = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
    word = WordDocument()
    word.add_paragraph("Hello")
    package = word.part.package
    chunk = Part(PackURI("/word/afchunk1.html"), "text/html",
                 f"<html><body>{EMAIL}</body></html>".encode(), package)
    rid = word.part.relate_to(chunk, RT.A_F_CHUNK)
    body = word.element.body
    body.insert(len(body) - 1, parse_xml(f'<w:altChunk {ns} r:id="{rid}"/>'))
    data_part = Part(PackURI("/customXml/item99.xml"), "application/xml",
                     f"<d>{EMAIL}</d>".encode(), package)
    word.part.relate_to(data_part, RT.CUSTOM_XML)
    settings = word.part._settings_part
    template = settings.relate_to(
        "file:///C:/Users/asha.rao/letter.dotx",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/attachedTemplate",
        is_external=True)
    settings.element.append(parse_xml(f'<w:attachedTemplate {ns} r:id="{template}"/>'))
    settings.element.append(parse_xml(
        f'<w:docVars {ns}><w:docVar w:name="owner" w:val="{EMAIL}"/></w:docVars>'))
    source = settings.relate_to(
        "file:///C:/Users/asha.rao/contacts.xlsx",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/mailMergeSource",
        is_external=True)
    settings.element.append(parse_xml(
        f'<w:mailMerge {ns}><w:mainDocumentType w:val="formLetters"/>'
        f'<w:query w:val="SELECT * FROM `C:\\Users\\asha.rao\\contacts.xlsx`"/>'
        f'<w:dataSource r:id="{source}"/></w:mailMerge>'))
    buffer = _io.BytesIO()
    word.save(buffer)
    data = buffer.getvalue()

    redacted = redact_docx(data, spans_for(data, "a.docx", "label"))
    parts = zipfile.ZipFile(_io.BytesIO(redacted.data))
    leaks = [n for n in parts.namelist()
             if EMAIL.encode() in parts.read(n) or b"asha.rao" in parts.read(n)]
    assert leaks == []
    assert redacted.removals == removal_inventory(data, ".docx")
    assert {"1 embedded document", "custom XML data", "document variables",
            "attached template link", "mail merge settings"} <= set(redacted.removals)


def test_replace_across_runs_keeps_the_text_around_the_mask():
    from pii_app.transform.redact import _replace_across_runs

    texts = ["Email: alex.", "morgan", "@example.com today"]
    _replace_across_runs(texts, 7, 30, "[EMAIL]")
    assert texts == ["Email: [EMAIL]", "", " today"]


# --- streaming plain-text writer (Wave 3, ui T11 step 4b) -----------------------------------

import csv  # noqa: E402
import io  # noqa: E402
import random  # noqa: E402

from pii_app.transform.redact import (  # noqa: E402
    Masked,
    _left_over,
    redact_csv_stream,
    redact_plain_stream,
    verify_csv_stream,
    verify_plain_stream,
)


class Trickle(io.BytesIO):
    """Short reads, so spans and multi-byte characters cross block edges."""

    def __init__(self, data: bytes, step: int):
        super().__init__(data)
        self.step = step

    def read(self, size=-1):
        return super().read(self.step if size < 0 else min(size, self.step))


@pytest.mark.parametrize("seed", range(25))
def test_streamed_plain_redaction_equals_the_in_memory_writer(seed):
    rng = random.Random(seed)
    text = ("\ufeff" if seed % 3 == 0 else "") + "".join(
        rng.choice(["a", "é", "—", "\n", " ", "x", "😀"]) for _ in range(rng.randrange(1, 400)))
    data = text.encode()
    decoded = text.removeprefix("\ufeff")
    spans, cursor = [], 0
    while cursor < len(decoded) - 1 and len(spans) < 12:
        start = rng.randrange(cursor, len(decoded))
        end = rng.randrange(start + 1, min(len(decoded), start + 30) + 1)
        spans.append(Span("text", start, end, "EMAIL", rng.choice(STYLES), key=KEY, token=TOKEN))
        cursor = end + rng.randrange(0, 20)
    expected = redact_txt(data, spans)
    out = io.BytesIO()
    masked, placed = redact_plain_stream(Trickle(data, rng.randrange(1, 9)), spans, "text",
                                         out.write)
    assert out.getvalue() == expected.data
    assert (masked, [p[:4] for p in placed]) == (expected.masked, expected.placed)
    verify_plain_stream(Trickle(out.getvalue(), rng.randrange(1, 9)), placed)


def test_streamed_plain_redaction_refusals():
    data = b"hello alex.morgan@example.com\n"
    with pytest.raises(RedactionError) as error:
        redact_plain_stream(io.BytesIO(data), [Span("text", 6, 400, "EMAIL", "label")], "text",
                            io.BytesIO().write)
    assert error.value.code == "position_out_of_range"
    with pytest.raises(RedactionError) as error:
        redact_plain_stream(io.BytesIO(data), [Span("csv/row/1", 0, 2, "EMAIL", "label")],
                            "text", io.BytesIO().write)
    assert error.value.code == "position_unmapped"
    with pytest.raises(RedactionError) as error:
        redact_plain_stream(io.BytesIO(b"a\x00b"), [], "text", io.BytesIO().write)
    assert error.value.code == "binary_text_not_supported"


def test_streamed_positional_check_catches_a_changed_output():
    data = b"hello alex.morgan@example.com\n"
    out = io.BytesIO()
    _masked, placed = redact_plain_stream(io.BytesIO(data),
                                          [Span("text", 6, 29, "EMAIL", "label")], "text",
                                          out.write)
    tampered = out.getvalue().replace(b"[EMAIL", b"[EMAIX")
    with pytest.raises(RedactionError) as error:
        verify_plain_stream(io.BytesIO(tampered), placed)
    assert error.value.code == "verification_failed"
    with pytest.raises(RedactionError):
        verify_plain_stream(io.BytesIO(b"hello"), placed)  # output cut short


@pytest.mark.parametrize("seed", range(20))
def test_masked_lookup_equals_the_linear_check(seed):
    rng = random.Random(seed)
    ranges, cursor = [], 0
    for _ in range(rng.randrange(0, 30)):
        start = cursor + rng.randrange(0, 10)
        end = start + rng.randrange(1, 10)
        ranges.append(("text", start, end, "label"))
        cursor = end
    if seed % 4 == 0 and ranges:  # overlapping ranges take the fallback
        ranges.append(("text", 0, cursor + 5, "label"))
    lookup = Masked(ranges)
    for _ in range(200):
        start = rng.randrange(0, cursor + 10)
        end = start + rng.randrange(1, 15)
        expected = any(_left_over(start, end, a, b) for _l, a, b, _s in ranges)
        assert lookup.hit("text", start, end) == expected


def _csv_text(rng) -> str:
    cell = lambda: rng.choice(["", "Sam Lee", "a@b.co", "x,y", 'say "hi"', "multi\nline",  # noqa: E731
                               "é😀", "  ", "98765 43210"])
    rows = [["", ""]] * rng.randrange(0, 2) + [["Name", "Email", "Note"]]
    rows += [[cell() for _ in range(rng.randrange(1, 5))] for _ in range(rng.randrange(1, 12))]
    buffer = io.StringIO(newline="")
    csv.writer(buffer, lineterminator=rng.choice(["\r\n", "\n"])).writerows(rows)
    return ("\ufeff" if rng.random() < 0.3 else "") + buffer.getvalue()


@pytest.mark.parametrize("seed", range(30))
def test_streamed_csv_redaction_equals_the_in_memory_writer(seed):
    rng = random.Random(seed)
    data = _csv_text(rng).encode()
    spans = []
    for document in extract_documents(data, "a.csv", ocr=False):
        for segment in document.segments:
            for start, end, _field in segment.field_spans:
                labels = [b for a, b in segment.label_spans if a == start]
                value_start = labels[0] if labels else start
                if end - value_start > 1 and rng.random() < 0.6 and segment.label_spans:
                    spans.append(Span(segment.anchor.path, value_start + 1, end, "EMAIL",
                                      rng.choice(STYLES), key=KEY, token=TOKEN))
    expected = redact_csv(data, spans)
    out = io.BytesIO()
    masked, placed = redact_csv_stream(Trickle(data, rng.randrange(1, 9)), spans, out.write)
    assert out.getvalue() == expected.data
    assert masked == expected.masked
    assert sorted(p[:4] for p in placed) == sorted(expected.placed)
    verify_csv_stream(Trickle(out.getvalue(), rng.randrange(1, 9)), placed)


def test_streamed_csv_refusals_and_checks():
    data = b"Name,Email\r\nSam,sam@example.com\r\n"
    for spans, code in [
        ([Span("csv/row/9", 0, 3, "EMAIL", "label")], "position_unmapped"),  # no such row
        ([Span("csv/row/2", 0, 9, "EMAIL", "label")], "position_unmapped"),  # crosses a label
        ([Span("csv/row/2", 0, 400, "EMAIL", "label")], "position_out_of_range"),
        ([Span("text", 0, 3, "EMAIL", "label")], "position_unmapped"),
    ]:
        with pytest.raises(RedactionError) as error:
            redact_csv_stream(io.BytesIO(data), spans, io.BytesIO().write)
        assert error.value.code == code
    out = io.BytesIO()
    _m, placed = redact_csv_stream(io.BytesIO(data), [Span("csv/row/2", 17, 32, "EMAIL",
                                                           "label")], out.write)
    assert b"sam@example.com" not in out.getvalue()
    with pytest.raises(RedactionError):
        verify_csv_stream(io.BytesIO(data), placed)  # the original isn't the masked copy


# TODOS.md (from /review of PR #1): a detected value in an XLSX header cell was
# refused (verification_failed), because every data row's segment carries the
# header as its "Header: value" label and so changes when the header is masked.
def _header_book() -> bytes:
    import io as _io

    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Name", f"Contact {EMAIL}", "Phone"])
    sheet.append(["Sam Lee", "sam.lee@example.org", PHONE])
    sheet.append(["Asha Rao", "asha.rao@example.org", ""])
    buffer = _io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


@pytest.mark.parametrize("style", STYLES)
def test_xlsx_header_cell_holding_a_value_is_redacted(style):
    data = _header_book()
    spans = spans_for(data, "a.xlsx", style)
    assert any(s.locus == "xlsx/sheet/1/row/1" and s.entity == "EMAIL" for s in spans)
    redacted = redact_xlsx(data, spans)
    sheets, _book = _cells(redacted.data)
    flat = repr(sheets)
    for raw in (EMAIL, "sam.lee@example.org", "asha.rao@example.org", "98765"):
        assert raw not in flat
    header = sheets["Sheet 1"][0]
    assert header[0] == "Name" and header[1].startswith("Contact ") and header[2] == "Phone"
    assert sheets["Sheet 1"][1][0] == "Sam Lee"
    assert redacted.masked == len(spans)
    verify_rescan(redacted, "a.xlsx")  # every mask is where `placed` says it is


def test_csv_header_cell_holding_a_value_is_redacted():
    data = f"Name,Contact {EMAIL}\r\nSam Lee,sam.lee@example.org\r\n".encode()
    redacted = redact_csv(data, spans_for(data, "a.csv", "label"))
    assert redacted.data.decode().splitlines() == [
        "Name,Contact [EMAIL ADDRESS]", "Sam Lee,[EMAIL ADDRESS]"]
    verify_rescan(redacted, "a.csv")


def test_csv_stream_header_cell_holding_a_value_matches_the_in_memory_writer():
    data = (f"Name,Contact {EMAIL},Phone\r\nSam Lee,sam.lee@example.org,{PHONE}\r\n"
            f"Asha Rao,asha.rao@example.org,\r\n").encode()
    spans = spans_for(data, "a.csv", "label")
    out = io.BytesIO()
    masked, placed = redact_csv_stream(io.BytesIO(data), spans, out.write)
    whole = redact_csv(data, spans)
    assert out.getvalue() == whole.data and masked == whole.masked
    assert sorted(entry[:4] for entry in placed) == sorted(whole.placed)
    verify_csv_stream(io.BytesIO(out.getvalue()), placed)


# --- style options (PRD X3, X5, X7) --------------------------------------------------

from pii_app.transform.redact import DEFAULT_OPTIONS, MASK_SHAPES, StyleOptions, style_options  # noqa: E402


def test_mask_style_options():
    assert mask("Alex", "EMAIL", "asterisks", StyleOptions(asterisk_char="X")) == "XXXX"
    assert mask("Alex", "EMAIL", "asterisks", StyleOptions(asterisk_char="#")) == "####"
    # A fixed length does not reveal how long the value was.
    fixed = StyleOptions(asterisk_fixed=True)
    assert mask("Al", "EMAIL", "asterisks", fixed) == mask(EMAIL, "EMAIL", "asterisks", fixed) == "********"  # web K17

    assert mask(EMAIL, "EMAIL", "label", StyleOptions(label_brackets="angle")) == "<EMAIL ADDRESS>"
    assert mask(EMAIL, "EMAIL", "label", StyleOptions(label_brackets="curly",
                                                    label_case="title")) == "{{Email Address}}"

    assert mask(PHONE, "PHONE", "partial", StyleOptions(partial_keep=2)) == "+** ***** ***10"
    assert mask(PHONE, "PHONE", "partial", StyleOptions(partial_side="start")) == "+91 98*** *****"
    # At least as many characters are masked as kept: 12 digits cannot keep 6... they can (6 of 12),
    # but 11 cannot, so nothing is kept.
    assert mask("123456789012", "PHONE", "partial", StyleOptions(partial_keep=6)) == "******789012"
    assert mask("12345678901", "PHONE", "partial", StyleOptions(partial_keep=6)) == "***********"

    # Options of one style never change another, and the defaults are today's output.
    every = StyleOptions("X", True, "angle", "title", 2, "start")
    assert mask("Alex", "EMAIL", "blackout", every) == "█" * 4
    for style in STYLES:
        assert (mask(PHONE, "PHONE", style, DEFAULT_OPTIONS, key=KEY, token=TOKEN)
                == mask(PHONE, "PHONE", style, key=KEY, token=TOKEN))


@pytest.mark.parametrize("raw", [
    {"asterisk_char": "?"}, {"asterisk_fixed": "yes"}, {"label_brackets": "round"},
    {"label_case": "lower"}, {"partial_keep": 0}, {"partial_keep": 7}, {"partial_keep": True},
    {"partial_side": "middle"}, {"number_each": True}, {"partial_names": "yes"},
])
def test_unknown_style_options_are_refused(raw):
    with pytest.raises(RedactionError) as error:
        style_options(raw)
    assert error.value.code == "unknown_style_option"


def test_stored_style_options_round_trip_and_default():
    assert style_options(None) == style_options({}) == DEFAULT_OPTIONS
    raw = {"asterisk_char": "#", "asterisk_fixed": True, "label_brackets": "curly",
           "label_case": "title", "partial_keep": 3, "partial_side": "start"}
    assert style_options(raw)._asdict() == {**raw, "label_text": (), "label_numbered": False,
                                            "partial_names": False}


def test_partial_mask_can_keep_the_first_letter_of_names():
    """gap T75: names keep each word's first letter; other types and the default are unchanged."""
    names = style_options({"partial_names": True})
    assert mask("John Smith", "PERSON", "partial", names) == "J*** S****"
    assert mask("Asha", "FIRST_NAME", "partial", names) == "A***"
    assert mask("Mary-Ann van der Berg", "LAST_NAME", "partial", names) == "M***-A** v** d** B***"
    assert mask("José Núñez", "PERSON", "partial", names) == "J*** N****"
    # a combining mark belongs to its word: one initial per word, not per syllable
    assert mask("राम शर्मा", "PERSON", "partial", names) == "र** श****"
    # more shown than masked, or more than a partial mask may show: every character masked
    assert mask("J. Li", "PERSON", "partial", names) == "*. **"
    assert mask("A B C D E F G H", "PERSON", "partial", names) == "* * * * * * * *"
    assert mask("Ann Bea Cid Dee Eve Fay Gus", "PERSON", "partial", names) == "*** *** *** *** *** *** ***"
    # not a name type, or the option off: the partial mask as before
    assert mask(PHONE, "PHONE", "partial", names) == mask(PHONE, "PHONE", "partial")
    assert mask("John Smith", "PERSON", "partial") == "**** *mith"
    assert mask("John Smith", "PERSON", "asterisks", names) == "*" * 10
    for value in ("John Smith", "राम शर्मा", "J. Li", "A B C D E F G H"):
        assert MASK_SHAPES["partial"](mask(value, "PERSON", "partial", names))


def test_numbered_labels():
    """PRD X6: [PERSON 1], [PERSON 2]. The number arrives with the span."""
    numbered = style_options({"label_numbered": True})
    assert mask(EMAIL, "EMAIL", "label", numbered, 3) == "[EMAIL ADDRESS 3]"
    assert mask(EMAIL, "EMAIL", "label", numbered) == "[EMAIL ADDRESS]"      # number not known
    assert mask(EMAIL, "EMAIL", "label", DEFAULT_OPTIONS, 3) == "[EMAIL ADDRESS]"  # not asked for
    assert mask(EMAIL, "EMAIL", "asterisks", numbered, 3) == "*" * len(EMAIL)
    both = style_options({"label_numbered": True, "label_brackets": "curly", "label_case": "title",
                          "label_text": {"PHONE": "TEL"}})
    assert mask(EMAIL, "EMAIL", "label", both, 12) == "{{Email Address 12}}"
    assert mask(PHONE, "PHONE", "label", both, 2) == "{{TEL 2}}"
    with pytest.raises(RedactionError):
        style_options({"label_numbered": "yes"})


def test_merged_spans_carry_the_number_of_the_entity_that_names_the_label():
    items = [
        dict(locus="text", locus_start=0, locus_end=10, entity="EMAIL", decision="redact",
             style="label", occurrence_id="a", label_number=4, options={"label_numbered": True}),
        dict(locus="text", locus_start=5, locus_end=20, entity="PHONE", decision="redact",
             style="blackout", occurrence_id="b", label_number=9, options={"label_numbered": True}),
        dict(locus="text", locus_start=30, locus_end=40, entity="EMAIL", decision="redact",
             style="label", occurrence_id="c", label_number=4, options={"label_numbered": True}),
    ]
    first, second = merge_spans(items)
    assert (first.entity, first.style, first.number) == ("PHONE", "blackout", 9)  # stricter wins
    assert (second.entity, second.number) == ("EMAIL", 4)


def test_label_text_can_be_set_per_data_type():
    """PRD X4: [AADHAAR], [MRN] where the type's name would be longer."""
    options = style_options({"label_text": {"EMAIL": "Work email", "PHONE": "TEL"},
                             "label_brackets": "angle", "label_case": "title"})
    assert options.label_text == (("EMAIL", "Work email"), ("PHONE", "TEL"))  # hashable, sorted
    assert mask(EMAIL, "EMAIL", "label", options) == "<Work email>"  # written as typed
    assert mask(PHONE, "PHONE", "label", options) == "<TEL>"
    assert mask("Alex", "PERSON", "label", options) == "<Person>"    # others keep their name
    assert mask(EMAIL, "EMAIL", "asterisks", options) == "*" * len(EMAIL)
    assert len({Span("text", 0, 4, "EMAIL", "label", options)}) == 1


@pytest.mark.parametrize("texts", [
    {"EMAIL": ""}, {"EMAIL": "x" * 41}, {"EMAIL": "[EMAIL]"}, {"EMAIL": "a<b>"}, {"EMAIL": " lead"},
    {"EMAIL": "two\nlines"}, {"NOT_A_TYPE": "X"}, {"EMAIL": 5}, ["EMAIL"],
])
def test_label_text_that_could_hold_markup_or_brackets_is_refused(texts):
    with pytest.raises(RedactionError) as error:
        style_options({"label_text": texts})
    assert error.value.code == "unknown_style_option"


OPTION_SETS = [
    StyleOptions(label_numbered=True, label_brackets="angle"),
    StyleOptions(asterisk_char="X", asterisk_fixed=True, label_brackets="curly",
                 label_case="title", partial_keep=2, partial_side="start"),
    StyleOptions(asterisk_char="#", label_brackets="angle", partial_keep=6,
                 label_text=(("EMAIL", "Work email"), ("PHONE", "TEL"))),
    StyleOptions(partial_names=True, partial_keep=2),  # gap T75
]
FORMATS = [("a.txt", TXT), ("a.csv", CSV), ("a.log", LOG), ("a.json", JSON_DOC),
           ("a.xml", XML_DOC), ("a.eml", EML_DOC), ("a.xlsx", XLSX_DOC), ("a.docx", DOCX_DOC)]


@pytest.mark.parametrize("options", OPTION_SETS)
@pytest.mark.parametrize("style", STYLES)
@pytest.mark.parametrize("filename, data", FORMATS, ids=[name for name, _ in FORMATS])
def test_every_format_redacts_and_verifies_with_style_options(filename, data, style, options):
    """Every writer passes the options to the mask, and its own positional check
    and the re-scan still hold with masks of another length or character."""
    items = [dict(locus=s.locus, locus_start=s.start, locus_end=s.end, entity=s.entity,
                  decision="redact", style=s.style, occurrence_id=str(i), label_number=i + 1,
                  # as the approval stores them
                  options={**options._asdict(), "label_text": dict(options.label_text)})
             # (label_number: any number will do here; the store assigns one per value)
             for i, s in enumerate(spans_for(data, filename, style))]
    spans = [s._replace(token=TOKEN) for s in merge_spans(items, KEY)]
    assert spans and all(span.options == options for span in spans)
    writer = WRITERS["." + filename.rsplit(".", 1)[1]]
    if filename == "a.json" and style == "asterisks" and options.asterisk_char == "X":
        # JSON_DOC has an email as a field name: a run of X's would read back as
        # an ordinary field name, so the file is refused with that reason.
        with pytest.raises(RedactionError) as error:
            writer(data, spans)
        assert error.value.code == "key_mask_reads_as_field_name"
        return
    redacted = writer(data, spans)
    assert redacted.masked == len(spans)
    verify_rescan(redacted, filename)
    if filename == "a.txt":
        out = redacted.data.decode()
        assert EMAIL not in out
        number = next(span.number for span in spans if span.entity == "EMAIL")
        assert mask(EMAIL, "EMAIL", style, options, number, KEY, TOKEN) in out


# Regression: once PDFs and images got writers, the email writer (which keeps
# attachments it can redact) started handing it PDF and image attachments. Their
# copy is a picture, which the email's position-by-position check cannot compare.
@pytest.mark.parametrize("name, subtype, payload", [
    ("scan.png", "png", b"\x89PNG\r\n\x1a\n" + b"0" * 32),
    ("record.pdf", "pdf", b"%PDF-1.4\n" + b"0" * 32),
])
def test_eml_pdf_and_image_attachments_are_dropped_and_listed(name, subtype, payload):
    from email.message import EmailMessage

    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = "a@example.com", "b@example.com", "Hi"
    message.set_content("Contact alex.morgan@example.com")
    maintype = "image" if subtype == "png" else "application"
    message.add_attachment(payload, maintype=maintype, subtype=subtype, filename=name)
    removals = removal_inventory(message.as_bytes(), ".eml")
    assert any("1 attachment that can't be redacted yet" in line for line in removals)
