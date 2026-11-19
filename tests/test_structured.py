"""Semi-structured formats and chunking (Wave 1, gap T9 / A2 / O7). Synthetic only."""

import json

import pytest

from pii_app.extract.core import CHUNK_OVERLAP, MAX_CHARS, extract, extract_documents
from pii_app.pipeline import Pipeline
from pii_app.schema import ScanError


def findings(data: bytes, filename: str):
    out = []
    for document in extract_documents(data, filename, ocr=False):
        texts = {s.id: s for s in document.segments}
        for item in Pipeline().scan_document(document):
            out.append((item.entity, texts[item.segment_id].text[item.start:item.end],
                        item.structural_path, item.anchor.path))
    return out


# --- JSON / YAML -------------------------------------------------------------------


def test_json_fields_get_index_free_paths():
    data = json.dumps({"customers": [
        {"name": "Asha", "email": "asha@example.com"},
        {"name": "Ravi", "email": "ravi@example.com", "phones": ["555-123-4567"]},
    ]}).encode()
    found = findings(data, "a.json")
    emails = [(v, p) for e, v, p, _ in found if e == "EMAIL"]
    assert sorted(emails) == [("asha@example.com", "json/customers/*/email"),
                              ("ravi@example.com", "json/customers/*/email")]
    assert ("PHONE", "555-123-4567", "json/customers/*/phones/*") in [
        (e, v, p) for e, v, p, _ in found]


def test_json_key_that_is_personal_data_is_detected_but_never_in_paths():
    data = json.dumps({"scores": {"alex@example.com": 3}}).encode()
    found = findings(data, "a.json")
    assert ("EMAIL", "alex@example.com") in [(e, v) for e, v, _, _ in found]
    for _, _, path, anchor in found:
        assert "alex" not in path and "alex" not in anchor
    assert {p for _, _, p, _ in found} == {"json/scores/{key}"}


def test_plain_keys_are_labels_not_findings():
    found = findings(json.dumps({"email": "asha@example.com"}).encode(), "a.json")
    assert [(e, v) for e, v, _, _ in found] == [("EMAIL", "asha@example.com")]


def test_invalid_json_fails_explicitly():
    with pytest.raises(ScanError) as error:
        extract(b"{not json", "a.json", ocr=False)
    assert error.value.code == "json_invalid"


def _alias_bomb(leaf: str) -> bytes:
    lines = [f"a0: &a0 [{', '.join([leaf] * 10)}]"]
    for i in range(1, 8):  # 10^8 leaves once expanded
        lines.append(f"a{i}: &a{i} [" + ", ".join([f"*a{i - 1}"] * 10) + "]")
    return "\n".join(lines).encode()


@pytest.mark.parametrize(
    "leaf,codes",
    [
        ("x", {"structured_node_limit", "extracted_text_limit"}),  # text-heavy
        ("{}", {"structured_node_limit"}),  # no text: only the node cap can stop it
    ],
)
def test_yaml_alias_bomb_fails_fast(leaf, codes):
    import time

    started = time.monotonic()
    with pytest.raises(ScanError) as error:
        extract(_alias_bomb(leaf), "bomb.yaml", ocr=False)
    assert error.value.code in codes
    assert time.monotonic() - started < 10


def test_yaml_is_parsed_safely():
    with pytest.raises(ScanError) as error:
        extract(b"x: !!python/object/apply:os.system ['echo hi']", "a.yaml", ocr=False)
    assert error.value.code == "yaml_invalid"


def test_jsonl_records_share_a_pattern_path():
    data = b'{"email": "a@example.com"}\n\n{"email": "b@example.com"}\n'
    found = findings(data, "a.jsonl")
    assert {p for e, _, p, _ in found if e == "EMAIL"} == {"jsonl/*/email"}
    with pytest.raises(ScanError) as error:
        extract(b'{"ok": 1}\n{broken\n', "a.jsonl", ocr=False)
    assert error.value.code == "jsonl_invalid_line"


# --- XML ---------------------------------------------------------------------------


def test_xml_elements_and_attributes():
    data = (b'<people><person id="7"><email>asha@example.com</email>'
            b'<phone>555-123-4567</phone></person>'
            b'<person><email>ravi@example.com</email></person></people>')
    found = findings(data, "a.xml")
    assert {(e, p) for e, _, p, _ in found} == {
        ("EMAIL", "xml/people/person/email"), ("PHONE", "xml/people/person/phone"),
    }


@pytest.mark.parametrize(
    "payload,code",
    [
        (b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><x>&b;</x>',
         "xml_unsafe_construct"),
        (b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><x>&e;</x>',
         "xml_unsafe_construct"),
        (b"<unclosed>", "xml_invalid"),
    ],
)
def test_xml_entities_and_bad_documents_fail_explicitly(payload, code):
    with pytest.raises(ScanError) as error:
        extract(payload, "a.xml", ocr=False)
    assert error.value.code == code


# --- email -------------------------------------------------------------------------


EML = b"""From: Asha Rao <asha@example.com>
To: ravi@example.com
Subject: Payroll
MIME-Version: 1.0
Content-Type: multipart/mixed; boundary="b"

--b
Content-Type: text/plain

SSN 123-45-6789 for the file.
--b
Content-Type: text/csv
Content-Disposition: attachment; filename="staff.csv"

name,email
Sam,sam@example.com
--b
Content-Type: application/octet-stream
Content-Disposition: attachment; filename="tool.exe"

MZ
--b--
"""


def test_eml_headers_body_and_supported_attachments():
    found = findings(EML, "a.eml")
    values = {(e, v) for e, v, _, _ in found}
    assert {("EMAIL", "asha@example.com"), ("EMAIL", "ravi@example.com"),
            ("US_SSN", "123-45-6789"), ("EMAIL", "sam@example.com")} <= values
    paths = {(v, p) for e, v, p, _ in found if e == "EMAIL"}
    assert ("ravi@example.com", "eml/To") in paths
    assert ("sam@example.com", "eml/attachment/1/csv/email") in paths


def test_eml_unsupported_attachment_is_reported_not_silent():
    document = extract(EML, "a.eml", ocr=False)
    assert any("attachment 2: type not scanned" in note for note in document.warnings)


# --- chunking ----------------------------------------------------------------------


def test_small_text_is_one_document():
    assert len(list(extract_documents(b"hello", "a.txt", ocr=False))) == 1


def test_large_log_is_chunked_instead_of_failing():
    line = "INFO request ok\n"
    data = (line * (MAX_CHARS // len(line) * 3)).encode()
    with pytest.raises(ScanError):
        extract(data, "big.log", ocr=False)  # uploads keep the single-document limit
    documents = list(extract_documents(data, "big.log", ocr=False))
    assert len(documents) >= 3
    assert all(len(d.segments[0].text) <= MAX_CHARS for d in documents)


def test_value_on_a_chunk_boundary_is_found_in_full():
    filler = "x" * 99 + "\n"
    head = filler * (MAX_CHARS // len(filler) - 1)
    data = (head + "contact asha@example.com today\n" + filler * 2000).encode()
    values = [v for e, v, _, _ in findings(data, "big.txt") if e == "EMAIL"]
    assert values and set(values) == {"asha@example.com"}


def test_long_line_without_newlines_is_hard_split_with_overlap():
    text = ("a" * (MAX_CHARS - 10)) + " bob@example.com " + ("b" * MAX_CHARS)
    values = [v for e, v, _, _ in findings(text.encode(), "big.txt") if e == "EMAIL"]
    assert "bob@example.com" in values
    assert CHUNK_OVERLAP >= len("bob@example.com")


def test_xml_scans_text_beside_attributes_and_in_mixed_content():
    data = (b'<people><person id="7"><name type="full">Alex Morgan</name>'
            b'<note>Call <b>Sam</b> on alex.morgan@example.com today</note></person></people>')
    document = extract(data, "a.xml", ocr=False)
    text = "\n".join(s.text for s in document.segments)
    assert "Alex Morgan" in text                      # leaf with attributes
    assert "on alex.morgan@example.com today" in text  # text after a child element
    found = findings(data, "a.xml")
    assert ("EMAIL", "alex.morgan@example.com") in {(e, v) for e, v, _, _ in found}
