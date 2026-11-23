"""ZIP archives (web W19; PRD U7; decision K4): each member scanned as its own type, in the
isolated child, under depth, member-count, size and compression-ratio limits; every member a
row; places by index, never by name. Synthetic values only."""

import io
import zipfile

import pytest
from test_worker import env, make_scan, make_worker  # noqa: F401  (fixture)

from pii_app.extract import archive, core
from pii_app.extract.core import extract, extract_documents, extract_stream
from pii_app.schema import ScanError


def _zip(members: dict[str, bytes], method: int = zipfile.ZIP_DEFLATED) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", method) as z:
        for name, data in members.items():
            z.writestr(name, data)
    return out.getvalue()


BUNDLE = {
    "team/notes.txt": b"Call Asha on 555-123-4567",
    "data/staff.csv": b"name,email\nRavi,ravi.k@example.com\n",
    "__MACOSX/team/._notes.txt": b"\x00\x05\x16\x07 resource fork",
    ".DS_Store": b"\x00\x00\x00\x01Bud1",
    "tools/setup.exe": b"MZ not a document",
    "empty/": b"",
}


def _rows(documents):
    return [(d.member.locus, d.member.name, d.member.status, d.member.code)
            for d in documents if d.member is not None]


# web W19: members in order, each as its own type, at zip/<n>/..., names only on the row;
# folder metadata and directories are not members; an unsupported type is a skipped row.
def test_each_member_is_read_as_its_own_type():
    documents = list(extract_documents(_zip(BUNDLE), "bundle.zip", ocr=False))
    assert _rows(documents) == [
        ("zip/1", "team/notes.txt", "scanned", None),
        ("zip/2", "data/staff.csv", "scanned", None),
        ("zip/3", "tools/setup.exe", "skipped", "member_type_not_scanned"),
    ]
    paths = [s.anchor.path for d in documents for s in d.segments]
    assert paths == ["zip/1/text", "zip/2/csv/row/1", "zip/2/csv/row/2"]
    assert not any("notes" in p or "staff" in p for p in paths)  # places carry no names
    assert [s.structure for d in documents for s in d.segments][1] == "zip/2/csv"
    assert len({s.id for d in documents for s in d.segments}) == 3  # unique across members
    skipped = [(s.code, s.locus, s.detail) for d in documents for s in d.skipped]
    assert skipped == [("archive_member_not_scanned", "zip/3", "member_type_not_scanned")]
    assert any("ZIP:" in w for w in documents[0].warnings)


def test_an_archive_inside_one_is_read_to_the_depth_limit():
    inner = _zip({"inner.txt": b"ravi.k@example.com"})
    middle = _zip({"deeper.zip": _zip({"deep.txt": b"x"}), "b.txt": b"Asha"})
    documents = list(extract_documents(_zip({"a.zip": inner, "m.zip": middle}), "outer.zip", ocr=False))
    rows = _rows(documents)
    assert ("zip/1", "a.zip", "scanned", None) in rows
    assert ("zip/1/zip/1", "a.zip/inner.txt", "scanned", None) in rows
    assert ("zip/2/zip/1", "m.zip/deeper.zip", "skipped", "archive_depth_limit") in rows
    assert "zip/1/zip/1/text" in [s.anchor.path for d in documents for s in d.segments]


@pytest.mark.parametrize("setting, value, code", [
    ("MAX_MEMBERS", 2, "archive_member_limit"),
    ("MAX_EXPANDED", 10, "archive_expanded_size_limit"),
])
def test_archive_limits_refuse_the_whole_archive(monkeypatch, setting, value, code):
    monkeypatch.setattr(archive, setting, value)
    with pytest.raises(ScanError) as error:
        list(extract_documents(_zip(BUNDLE), "bundle.zip", ocr=False))
    assert error.value.code == code


def test_member_limits_skip_that_member_with_its_reason(monkeypatch):
    bomb = b"a" * 200_000  # compresses about 1000 to 1
    data = _zip({"bomb.txt": bomb, "ok.txt": b"Asha"})
    rows = _rows(extract_documents(data, "b.zip", ocr=False))
    assert rows[0] == ("zip/1", "bomb.txt", "skipped", "archive_compression_ratio_limit")
    assert rows[1][2] == "scanned"
    monkeypatch.setattr(core, "MAX_BYTES", 3)
    rows = _rows(extract_documents(_zip({"big.txt": b"Asha Ravi"}, zipfile.ZIP_STORED), "b.zip", ocr=False))
    assert rows == [("zip/1", "big.txt", "skipped", "file_size_limit")]


def test_an_encrypted_or_damaged_member_is_a_row_not_silence():
    # zipfile clears the encryption flag when it writes: set it in the bytes, in the first
    # member's local header (offset 6) and its central directory entry (offset 8)
    marked = bytearray(_zip({"secret.txt": b"x", "fine.txt": b"Asha"}))
    marked[6] |= 1
    marked[marked.find(b"PK\x01\x02") + 8] |= 1
    rows = _rows(extract_documents(bytes(marked), "e.zip", ocr=False))
    assert rows[0] == ("zip/1", "secret.txt", "skipped", "encrypted_member_not_supported")
    data = bytearray(_zip({"bad.txt": b"Ravi Kumar was here"}, zipfile.ZIP_STORED))
    at = data.find(b"Ravi Kumar")
    data[at] ^= 0xFF  # the stored bytes no longer match their CRC
    rows = _rows(extract_documents(bytes(data), "c.zip", ocr=False))
    assert rows == [("zip/1", "bad.txt", "failed", "archive_member_corrupt")]


def test_a_member_that_fails_its_own_checks_says_why():
    rows = _rows(extract_documents(_zip({"fake.pdf": b"not a pdf at all"}), "f.zip", ocr=False))
    assert rows == [("zip/1", "fake.pdf", "failed", "invalid_pdf_signature")]


def test_not_a_zip_and_whole_file_reads_are_refused():
    with pytest.raises(ScanError) as error:
        list(extract_documents(b"%PDF-1.7 renamed", "x.zip", ocr=False))
    assert error.value.code == "file_type_mismatch"
    with pytest.raises(ScanError) as error:
        extract(_zip(BUNDLE), "bundle.zip", ocr=False)  # never one document for an archive
    assert error.value.code == "unsupported_file_type"


def test_a_large_archive_is_read_from_its_file(monkeypatch):
    monkeypatch.setattr(core, "MAX_BYTES", 400)  # the archive is "large"; members are small
    data = _zip({f"n{i}.txt": f"note {i}".encode() for i in range(30)})
    assert len(data) > 400
    documents = list(extract_stream(io.BytesIO(data), "big.zip", len(data), ocr=False))
    assert len(_rows(documents)) == 30


def test_an_email_attachment_zip_is_named_not_opened():
    from email.message import EmailMessage

    message = EmailMessage()
    message["From"], message["Subject"] = "a@example.com", "files"
    message.set_content("see attached")
    message.add_attachment(_zip(BUNDLE), maintype="application", subtype="zip", filename="b.zip")
    document = extract(bytes(message), "m.eml", ocr=False)
    assert ("attachment_type_not_scanned", "eml/attachment/1") in [(s.code, s.locus) for s in document.skipped]


# web W19: through the worker: each member's row with its findings; the archive is Partly
# Scanned because one member was not read.
def test_an_uploaded_archive_has_a_row_per_member(env):  # noqa: F811
    store, storage = env
    scan_id = make_scan(store, storage, [_zip(BUNDLE)], extension=".zip")
    assert make_worker(store, storage).run_once() is True
    [file] = store.list_scan_files(scan_id)
    assert file["coverage"] == "partial"  # a member was not read
    members = {m["name"]: m for m in file["members"]}
    assert set(members) == {"team/notes.txt", "data/staff.csv", "tools/setup.exe"}
    assert members["team/notes.txt"]["findings"] >= 1
    assert members["data/staff.csv"]["findings"] >= 1
    assert members["tools/setup.exe"] == {"locus": "zip/3", "name": "tools/setup.exe", "extension": ".exe",
                                          "size": 17, "status": "skipped",
                                          "code": "member_type_not_scanned", "findings": 0}
    assert file["findings_count"] == members["team/notes.txt"]["findings"] + members["data/staff.csv"]["findings"]
