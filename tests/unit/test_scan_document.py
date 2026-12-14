"""scan_document, table field spans and value normalization (Wave 0, gap T2).

Synthetic values only.
"""

import pytest

from pii_app.audit.normalize import NORMALIZATION_VERSION, RULES, normalize
from pii_app.extract.core import extract, table_segments
from pii_app.pipeline import Pipeline, structural_path
from pii_app.policy.policy import ENTITY_TRAITS
from pii_app.schema import Anchor, Document, Fingerprint, RecordIdentity, ScanError, Segment


def recording_fingerprinter():
    seen = []

    def fingerprint(entity, value):
        seen.append((entity, value))
        return Fingerprint(
            key_id="k1",
            normalization_version=NORMALIZATION_VERSION,
            digest=f"{entity}:{normalize(entity, value)}",
        )

    return fingerprint, seen


# --- normalization -----------------------------------------------------------


def test_every_registered_entity_has_exactly_one_rule():
    # A new entity in policy.ENTITY_TRAITS must get an explicit rule.
    assert set(RULES) == set(ENTITY_TRAITS)


@pytest.mark.parametrize(
    "entity,spellings",
    [
        ("IN_AADHAAR", ["1234 5678 9012", "123456789012", "1234-5678-9012"]),
        ("IN_PAN", ["abcde1234f", "ABCDE1234F", "ABCDE 1234 F"]),
        ("EMAIL", ["Alex@Example.com", " alex@example.com "]),
        ("PHONE", ["98765 43210", "+91 98765 43210", "09876543210", "919876543210"]),
        ("PERSON", ["Alex  Smith", "alex smith"]),
    ],
)
def test_spellings_of_one_value_normalize_identically(entity, spellings):
    assert len({normalize(entity, value) for value in spellings}) == 1


def test_secret_keeps_case():
    assert normalize("SECRET", "Hunter2") != normalize("SECRET", "hunter2")


def test_unknown_entity_fails_explicitly():
    with pytest.raises(ScanError) as error:
        normalize("NOT_AN_ENTITY", "x")
    assert error.value.code == "normalization_rule_missing"


def test_rule_that_would_erase_the_value_falls_back_to_text():
    # digits("abc") is empty; two different values must not share an empty identity.
    assert normalize("US_SSN", "abc") != normalize("US_SSN", "xyz")


# --- table field spans and structural paths ----------------------------------


def test_table_segments_record_one_field_span_per_cell():
    specs = list(table_segments([["name", "email"], ["Alex", "alex@example.com"]], "csv"))
    row = specs[1]
    for start, end, field in row["field_spans"]:
        line = row["text"][start:end]
        assert line.startswith(field.split("#")[0] + ": ")
    assert [field for _, _, field in row["field_spans"]] == ["name", "email"]
    assert row["structure"] == "csv"


def test_duplicate_and_blank_headers_get_distinct_field_names():
    specs = list(table_segments([["email", "", "email"], ["a", "b", "c"]], "csv"))
    assert [field for _, _, field in specs[1]["field_spans"]] == [
        "email#1", "column_2", "email#3",
    ]


def test_finding_in_one_column_maps_to_that_column_without_row_number():
    data = b"name,email\nAlex,alex@example.com\nSam,sam@example.com\n"
    stored = Pipeline().scan_document(extract(data, "example.csv", ocr=False))
    paths = {item.structural_path for item in stored if item.entity == "EMAIL"}
    assert paths == {"csv/email"}


def test_pipeline_carries_value_free_record_identity_to_findings():
    identity = RecordIdentity(key_id="k1", digest="a" * 64)
    segment = Segment(id="s1", text="email: alex@example.com", method="sql",
                      anchor=Anchor(path="sql/row/1"), structure="sql",
                      field_spans=[(0, 23, "email")], record_identity=identity)
    findings = Pipeline().scan_document_split(Document(segments=[segment]))
    [email] = [finding for finding in findings if finding.entity == "EMAIL"]
    assert email.record_identity == identity
    assert email.structural_path == "sql/email"


def test_span_across_columns_maps_to_sorted_field_list():
    segment = Segment(
        id="s1",
        text="From: a\nTo: b\nSubject: c",
        method="test",
        anchor=Anchor(path="csv/row/2"),
        structure="csv",
        field_spans=[(0, 7, "From"), (8, 13, "To"), (14, 24, "Subject")],
    )
    assert structural_path(segment, 0, 24) == "csv/{From+Subject+To}"
    assert structural_path(segment, 8, 13) == "csv/To"


def test_email_header_detection_across_csv_columns_has_a_stable_path():
    data = b"From,To,Subject\nalex@example.com,sam@example.com,Lunch\n"
    stored = Pipeline().scan_document(extract(data, "example.csv", ocr=False))
    multi = [item for item in stored if item.structural_path.startswith("csv/{")]
    assert multi, "expected the email-header detection to span several columns"
    assert all(item.structural_path == "csv/{From+Subject+To}" for item in multi)


def test_unstructured_text_location_is_the_asset_itself():
    stored = Pipeline().scan_document(extract(b"Email alex@example.com.", "a.txt", ocr=False))
    assert [item.structural_path for item in stored] == [""]


# --- fingerprinting ------------------------------------------------------------


def test_fingerprinter_receives_exact_detected_text_and_result_is_attached():
    fingerprint, seen = recording_fingerprinter()
    text = b"Email alex@example.com. SSN 123-45-6789."
    stored = Pipeline().scan_document(extract(text, "a.txt", ocr=False), fingerprint)

    assert sorted(seen) == [("EMAIL", "alex@example.com"), ("US_SSN", "123-45-6789")]
    assert all(item.fingerprint and item.fingerprint.key_id == "k1" for item in stored)


def test_without_fingerprinter_findings_carry_no_fingerprint():
    stored = Pipeline().scan_document(extract(b"Email alex@example.com.", "a.txt", ocr=False))
    assert all(item.fingerprint is None for item in stored)


def test_public_scan_drops_internal_fields():
    result = Pipeline().scan(b"Email alex@example.com.", "a.txt", ocr=False)
    dumped = result.findings[0].model_dump()
    assert "fingerprint" not in dumped and "structural_path" not in dumped


# --- Partly Scanned skip reasons (ui ET5, eng D25) ------------------------------------


def two_page_pdf(text: str = "Contact alex.morgan@example.com") -> bytes:
    """Page 1 has native text; page 2 is blank (as a scanned image would be
    without OCR)."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 6 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1, xref)
    return bytes(out)


EML_WITH_SKIPS = b"""From: a@example.com
To: b@example.com
Subject: Records
MIME-Version: 1.0
Content-Type: multipart/mixed; boundary="b"

--b
Content-Type: text/plain

See attached.
--b
Content-Type: application/octet-stream
Content-Disposition: attachment; filename="tool.exe"

MZ
--b
Content-Type: application/pdf
Content-Disposition: attachment; filename="broken.pdf"

not a pdf
--b--
"""


def test_partial_pdf_page_without_text_is_a_structured_skip():
    document = extract(two_page_pdf(), "a.pdf", ocr=False)
    assert [s.model_dump() for s in document.skipped] == [
        {"code": "page_without_text_ocr_off", "locus": "pdf/page/2", "detail": None}]
    assert [seg.anchor.path for seg in document.segments] == ["pdf/page/1"]


def test_partial_email_attachments_are_structured_skips():
    document = extract(EML_WITH_SKIPS, "a.eml", ocr=False)
    assert [s.model_dump() for s in document.skipped] == [
        {"code": "attachment_type_not_scanned", "locus": "eml/attachment/1", "detail": None},
        {"code": "attachment_failed", "locus": "eml/attachment/2",
         "detail": "invalid_pdf_signature"},
    ]
    assert "tool" not in repr(document.skipped)  # positions, never names


def test_partial_skips_inside_an_attachment_carry_its_path():
    import base64

    pdf = base64.encodebytes(two_page_pdf()).decode()
    eml = ("From: a@example.com\nMIME-Version: 1.0\n"
           'Content-Type: multipart/mixed; boundary="b"\n\n--b\nContent-Type: text/plain\n\n'
           "Hi\n--b\nContent-Type: application/pdf\nContent-Transfer-Encoding: base64\n"
           f'Content-Disposition: attachment; filename="a.pdf"\n\n{pdf}--b--\n').encode()
    document = extract(eml, "a.eml", ocr=False)
    assert [(s.code, s.locus) for s in document.skipped] == [
        ("page_without_text_ocr_off", "eml/attachment/1/pdf/page/2")]


def test_partial_fully_read_files_have_no_skips():
    assert extract(b"Contact alex.morgan@example.com\n", "a.txt", ocr=False).skipped == []
