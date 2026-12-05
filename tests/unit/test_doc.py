"""Word 97-2003 documents (.doc; PRD U2, web W126): the text of each story, paragraph by
paragraph, through the piece table; scan only. Synthetic files only: the builder below, and two
files macOS textutil wrote from invented text (tests/fixtures/word97: letter.doc from four lines,
staff.doc from a two-row table), so a writer other than ours is covered."""

import builtins
import struct
from email.message import EmailMessage
from pathlib import Path

import pytest
from test_columnar_msg import compound_file

from pii_app.extract import doc
from pii_app.extract.core import extract
from pii_app.schema import ScanError
from pii_app.transform import preview
from pii_app.transform.preview import place_of
from pii_app.transform.redact import WRITERS

FIXTURES = Path(__file__).parents[1] / "fixtures" / "word97"
TEXT_AT = 2048  # where the builder puts the characters in WordDocument


def word_doc(stories: dict[str, str], *, version: int = 0xC1, flags: int = 0x0200, table: str = "1Table",
             unicode_from: int | None = None, short_by: int = 0) -> bytes:
    """A Word 97 file: the FIB (csw 14, cslw 22, 93 fc/lcb pairs), the stories' text after it,
    and a piece table in the table stream (a Prc first, as Word writes). The text is one 8-bit
    piece, or two when `unicode_from` is set: the characters from there on as UTF-16."""
    lengths = [len(stories.get(name, "")) for name in doc.STORIES]
    text = "".join(stories.get(name, "") for name in doc.STORIES)
    if any(lengths[1:]):
        text += "\r"  # Word ends the stories after the body with one more paragraph mark
    split = len(text) if unicode_from is None else unicode_from
    first, second = text[:split].encode("cp1252"), text[split:].encode("utf-16-le")
    word = bytearray(TEXT_AT) + first + second
    fib = bytearray(struct.pack("<HH", 0xA5EC, version) + bytes(6) + struct.pack("<H", flags) + bytes(20))
    fib += struct.pack("<H", 14) + bytes(28)
    lw = [0] * 22
    for index, length in zip((3, 4, 5, 7, 8, 9, 10), lengths, strict=True):
        lw[index] = length
    fib += struct.pack("<H", 22) + struct.pack("<22i", *lw)
    pieces = [(0, split, (TEXT_AT * 2) | 0x40000000)]
    if second:
        pieces.append((split, len(text), TEXT_AT + len(first)))
    cps = [0] + [end for _, end, _ in pieces]
    cps[-1] -= short_by
    plc = struct.pack(f"<{len(cps)}I", *cps) + b"".join(
        struct.pack("<HIH", 0, fc, 0) for _, _, fc in pieces)
    clx = b"\x01" + struct.pack("<h", 2) + b"\0\0" + b"\x02" + struct.pack("<I", len(plc)) + plc
    pairs = [(0, 0)] * 93
    pairs[33] = (64, len(clx))
    fib += struct.pack("<H", 93) + b"".join(struct.pack("<II", *pair) for pair in pairs)
    word[:len(fib)] = fib
    return compound_file({"WordDocument": bytes(word), table: bytes(64) + clx})


def segments(data: bytes, name: str = "notes.doc"):
    document = extract(data, name, ocr=False)
    return [(s.anchor.path, s.method, s.text) for s in document.segments], document.skipped


def test_a_letter_textutil_wrote_is_read_paragraph_by_paragraph():
    rows, skipped = segments((FIXTURES / "letter.doc").read_bytes())
    assert rows == [("doc/body/0", "doc", "Letter for Ravi Kumar"),
                    ("doc/body/1", "doc", "Email: asha.rao@example.com · café ₹500"),
                    ("doc/body/3", "doc", "PAN ABCDE1234F")]
    assert skipped == []
    assert place_of("doc/body/3").where == "Body"


def test_a_table_textutil_wrote_is_read_cell_by_cell():
    rows, _ = segments((FIXTURES / "staff.doc").read_bytes())
    assert [text for _, _, text in rows] == ["Staff list", "Name", "Phone", "Asha Rao", "+91 98450 12345",
                                             "See HR."]


def test_every_story_is_read_from_8_bit_and_utf16_pieces():
    data = word_doc({"body": "Dear Ravi Kumar\rRef 12\r", "footnotes": "\x02 asha.rao@example.com\r",
                     "headers": "HR · confidential\r\r", "comments": "Check PAN ABCDE1234F\r",
                     "endnotes": "Phone +91 98450 12345\r", "textboxes": "Badge 4471\r",
                     "header_textboxes": "Logo text ₹\r"}, unicode_from=10)
    rows, _ = segments(data)
    assert rows == [
        ("doc/body/0", "doc", "Dear Ravi Kumar"), ("doc/body/1", "doc", "Ref 12"),
        ("doc/footnotes/0", "doc", "asha.rao@example.com"),
        ("doc/headers/0", "doc", "HR · confidential"),
        ("doc/comments/0", "doc", "Check PAN ABCDE1234F"),
        ("doc/endnotes/0", "doc", "Phone +91 98450 12345"),
        ("doc/textboxes/0", "doc", "Badge 4471"),
        ("doc/header_textboxes/0", "doc", "Logo text ₹")]
    assert [place_of(path).where for path, _, _ in rows[2:]] == [
        "Footnotes", "Headers and footers", "Comments", "Endnotes", "Text boxes", "Header text boxes"]
    assert list(preview.DOC_STORIES) == list(doc.STORIES)


def test_control_characters_fields_and_cells():
    body = ("Call\x0bme\x1e\x1fnow\r"
            "\x13 HYPERLINK \"mailto:hr@example.com\" \x14HR desk\x15\r"
            "Name\x07Asha Rao\x07\x07\r")
    rows, skipped = segments(word_doc({"body": body}))
    assert [text for _, _, text in rows] == [
        "Call\nme-now", 'HYPERLINK "mailto:hr@example.com"  HR desk', "Name", "Asha Rao"]
    assert skipped == []


def test_pictures_are_counted_as_not_read_so_the_file_is_partly_scanned():
    rows, skipped = segments(word_doc({"body": "Signed\x01 by Ravi\r\x08\r"}))
    assert [text for _, _, text in rows] == ["Signed by Ravi"]
    assert [(s.code, s.locus, s.detail) for s in skipped] == [("doc_pictures_not_read", "doc/pictures", "2")]


def test_rtf_word_saved_with_the_doc_name_is_read_as_rtf():
    rows, _ = segments(b"{\\rtf1\\ansi Letter for Ravi Kumar\\par}", "old.doc")
    assert rows == [("rtf/text", "rtf", "Letter for Ravi Kumar")]


@pytest.mark.parametrize("data, code", [
    (word_doc({"body": "x\r"}, version=0x65), "doc_version_not_supported"),  # Word 95
    (word_doc({"body": "x\r"}, flags=0x0300), "encrypted_doc_not_supported"),
    (word_doc({"body": "x\r"}, table="0Table"), "doc_invalid"),  # the FIB names 1Table
    (word_doc({"body": "Ravi Kumar\r"}, short_by=3), "doc_invalid"),  # pieces short of the text
    (compound_file({"Workbook": bytes(4096)}), "doc_invalid"),  # a workbook named .doc
    (compound_file({"WordDocument": {"Text": b"x"}}), "doc_invalid"),  # a storage where the stream belongs
])
def test_files_that_cannot_be_read_fail_with_their_own_code_never_fewer_words(data, code):
    with pytest.raises(ScanError) as error:
        extract(data, "notes.doc", ocr=False)
    assert error.value.code == code


def test_a_piece_past_the_end_of_the_stream_is_refused():
    plc = struct.pack("<2I", 0, 11) + struct.pack("<HIH", 0, (TEXT_AT * 2) | 0x40000000, 0)
    clx = b"\x02" + struct.pack("<I", len(plc)) + plc
    with pytest.raises(ScanError) as error:
        doc._text(bytes(100), clx, 0, len(clx), 11)  # the piece starts past the stream's end
    assert error.value.code == "doc_invalid"


def test_a_file_that_is_not_a_word_file_is_refused_by_its_content():
    with pytest.raises(ScanError) as error:
        extract(b"plain words, not Word", "notes.doc", ocr=False)
    assert error.value.code == "file_type_mismatch"


def test_without_olefile_the_scan_fails_explicitly(monkeypatch):
    real = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name == "olefile":
            raise ImportError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked)
    with pytest.raises(ScanError) as error:
        extract((FIXTURES / "letter.doc").read_bytes(), "letter.doc", ocr=False)
    assert error.value.code == "format_extra_missing"


def test_a_doc_attached_to_an_email_is_scanned():
    message = EmailMessage()
    message["From"] = "hr@example.com"
    message["Subject"] = "Letter"
    message.set_content("See the letter.")
    message.add_attachment((FIXTURES / "letter.doc").read_bytes(), maintype="application",
                           subtype="msword", filename="letter.doc")
    rows, _ = segments(message.as_bytes(), "mail.eml")
    assert ("eml/attachment/1/doc/body/3", "eml_attachment/doc", "PAN ABCDE1234F") in rows


def test_a_doc_is_scan_only():
    assert ".doc" not in WRITERS
