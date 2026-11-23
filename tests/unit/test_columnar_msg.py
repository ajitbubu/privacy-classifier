"""Parquet, Avro and Outlook .msg files (gap T19b). Synthetic data only."""

import io
import json
import struct

import pytest

from pii_app.extract.core import extract
from pii_app.pipeline import Pipeline
from pii_app.schema import ScanError


def found(data: bytes, filename: str):
    document = extract(data, filename, ocr=False)
    texts = {s.id: s.text for s in document.segments}
    return document, [(f.entity, texts[f.segment_id][f.start:f.end], f.structural_path)
                      for f in Pipeline().scan_document(document)]


# --- Parquet ---------------------------------------------------------------------------


def test_parquet_columns_become_paths():
    pa = pytest.importorskip("pyarrow")
    import pyarrow.parquet as pq

    table = pa.table({"name": ["Asha", "Ravi"], "email": ["asha@example.com", "ravi@example.com"],
                      "photo": [b"\x89PNG", None], "tags": [["vip"], []]})
    out = io.BytesIO()
    pq.write_table(table, out)
    document, items = found(out.getvalue(), "customers.parquet")
    assert {(e, v, p) for e, v, p in items if e == "EMAIL"} == {
        ("EMAIL", "asha@example.com", "parquet/email"), ("EMAIL", "ravi@example.com", "parquet/email")}
    assert any("binary values were not scanned" in w for w in document.warnings)


def test_damaged_parquet_fails_explicitly():
    pytest.importorskip("pyarrow")
    with pytest.raises(ScanError) as error:
        extract(b"PAR1 not really", "x.parquet", ocr=False)
    assert error.value.code == "parquet_invalid"


def test_missing_library_is_an_explicit_failure(monkeypatch):
    import builtins

    real = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name.startswith(("pyarrow", "fastavro", "olefile")):
            raise ImportError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked)
    # each with its own signature: web W18 refuses content of another type first
    for name, head in (("a.parquet", b"PAR1"), ("a.avro", b"Obj\x01"),
                       ("a.msg", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")):
        with pytest.raises(ScanError) as error:
            extract(head + b"\x00" * 600, name, ocr=False)
        assert error.value.code == "format_extra_missing"


# --- Avro ------------------------------------------------------------------------------


def test_avro_records_use_index_free_paths():
    fastavro = pytest.importorskip("fastavro")
    schema = {"type": "record", "name": "Lead", "fields": [
        {"name": "contact", "type": {"type": "record", "name": "C", "fields": [
            {"name": "email", "type": "string"}, {"name": "phone", "type": ["null", "string"]}]}},
        {"name": "score", "type": "int"}]}
    out = io.BytesIO()
    fastavro.writer(out, schema, [
        {"contact": {"email": "asha@example.com", "phone": "555-123-4567"}, "score": 3},
        {"contact": {"email": "ravi@example.com", "phone": None}, "score": 5}])
    _, items = found(out.getvalue(), "leads.avro")
    assert {p for e, _, p in items if e == "EMAIL"} == {"avro/*/contact/email"}
    assert ("PHONE", "555-123-4567", "avro/*/contact/phone") in items


def test_damaged_avro_fails_explicitly():
    pytest.importorskip("fastavro")
    with pytest.raises(ScanError) as error:
        extract(b"Obj\x01garbage", "x.avro", ocr=False)
    assert error.value.code == "avro_invalid"


# --- MSG: a minimal compound file (MS-CFB v3) with Outlook property streams ------------

SECTOR, MINI, CUTOFF = 512, 64, 4096
FREE, END, FATSECT, NOSTREAM = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD, 0xFFFFFFFF


def _chain(first: int, count: int) -> list[int]:
    return [first + i + 1 for i in range(count - 1)] + [END]


def compound_file(tree: dict) -> bytes:
    """tree: {name: bytes (stream) | dict (storage)}. Streams under 4096 bytes go
    to the mini stream, as the format requires; larger ones to regular sectors."""
    entries = []  # [name, type, child, right, start, size]
    big, mini = [], []  # regular-sector blobs, 64-byte mini sectors
    big_chains, mini_fat = [], []

    def add_storage(children: dict) -> int:
        first = NOSTREAM
        for name in sorted(children, reverse=True):
            value, index = children[name], len(entries)
            if isinstance(value, dict):
                entries.append([name, 1, NOSTREAM, first, 0, 0])
                entries[index][2] = add_storage(value)
            elif len(value) < CUTOFF:
                count = max(1, -(-len(value) // MINI))
                start = len(mini)
                mini.extend(value[o:o + MINI].ljust(MINI, b"\0") for o in range(0, count * MINI, MINI))
                mini_fat.extend(_chain(start, count))
                entries.append([name, 2, NOSTREAM, first, start, len(value)])
            else:
                count = -(-len(value) // SECTOR)
                start = sum(len(b) for b in big) // SECTOR
                big.append(value.ljust(count * SECTOR, b"\0"))
                big_chains.append((start, count))
                entries.append([name, 2, NOSTREAM, first, start, len(value)])
            first = index
        return first

    entries.append(["Root Entry", 5, NOSTREAM, NOSTREAM, END, 0])
    entries[0][2] = add_storage(tree)

    def sectors(blob: bytes) -> list[bytes]:
        blob = blob.ljust(-(-len(blob) // SECTOR) * SECTOR, b"\0")
        return [blob[i:i + SECTOR] for i in range(0, len(blob), SECTOR)]

    layout = sectors(b"".join(big))
    ministream_start, ministream = len(layout), sectors(b"".join(mini))
    layout += ministream
    minifat_start = len(layout)
    minifat = sectors(struct.pack(f"<{len(mini_fat)}I", *mini_fat)
                      + b"\xff" * 4 * ((-len(mini_fat)) % 128)) if mini_fat else []
    layout += minifat
    entries[0][4], entries[0][5] = (ministream_start, len(mini) * MINI) if mini else (END, 0)

    directory = b""
    for name, kind, child, right, first_sector, size in entries:
        encoded = (name + "\0").encode("utf-16-le")
        directory += (encoded.ljust(64, b"\0") + struct.pack("<HBB", len(encoded), kind, 1)
                      + struct.pack("<III", NOSTREAM, right, child) + b"\0" * 36
                      + struct.pack("<IQ", first_sector, size))
    dir_start, dir_sectors = len(layout), sectors(directory)
    layout += dir_sectors
    fat_count = 1
    while len(layout) + fat_count > fat_count * 128:
        fat_count += 1
    fat_start = len(layout)

    fat = []
    for first_sector, count in big_chains:
        fat += _chain(first_sector, count)
    if ministream:
        fat += _chain(ministream_start, len(ministream))
    if minifat:
        fat += _chain(minifat_start, len(minifat))
    fat += _chain(dir_start, len(dir_sectors)) + [FATSECT] * fat_count
    fat += [FREE] * (fat_count * 128 - len(fat))

    difat = [fat_start + i for i in range(fat_count)] + [FREE] * (109 - fat_count)
    header = (bytes.fromhex("d0cf11e0a1b11ae1") + b"\0" * 16
              + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + b"\0" * 6
              + struct.pack("<IIIIIIIII", 0, fat_count, dir_start, 0, CUTOFF,
                            minifat_start if minifat else END, len(minifat), END, 0)
              + struct.pack("<109I", *difat))
    fat_bytes = b"".join(struct.pack("<128I", *fat[i * 128:(i + 1) * 128]) for i in range(fat_count))
    return header + b"".join(layout) + fat_bytes


def _u(text: str) -> bytes:
    return text.encode("utf-16-le")


def sample_msg() -> bytes:
    return compound_file({
        "__substg1.0_0037001F": _u("Payroll"),
        "__substg1.0_0C1F001F": _u("asha@example.com"),
        "__substg1.0_1000001F": _u("SSN 123-45-6789 for the file."),
        "__recip_version1.0_#00000000": {"__substg1.0_39FE001F": _u("ravi@example.com")},
        "__attach_version1.0_#00000000": {
            "__substg1.0_3707001F": _u("staff.csv"),
            "__substg1.0_37010102": b"name,email\nSam,sam@example.com\n"},
        "__attach_version1.0_#00000001": {
            "__substg1.0_3707001F": _u("tool.exe"),
            "__substg1.0_37010102": b"MZ"},
    })


def test_msg_headers_body_and_attachments():
    pytest.importorskip("olefile")
    document, items = found(sample_msg(), "mail.msg")
    values = {(e, v) for e, v, _ in items}
    assert {("EMAIL", "asha@example.com"), ("EMAIL", "ravi@example.com"),
            ("US_SSN", "123-45-6789"), ("EMAIL", "sam@example.com")} <= values
    paths = {(v, p) for e, v, p in items if e == "EMAIL"}
    assert ("sam@example.com", "msg/attachment/1/csv/email") in paths
    assert ("ravi@example.com", "msg/Recipient") in paths
    assert any("attachment 2: type not scanned" in w for w in document.warnings)


def test_non_ole_msg_fails_explicitly():
    pytest.importorskip("olefile")
    with pytest.raises(ScanError) as error:
        extract(b"From: a@example.com\n\nhello" + b"\0" * 2000, "x.msg", ocr=False)
    assert error.value.code == "msg_invalid"


# --- review fixes (2026-11-16 /review of PR #2) ------------------------------------------


def test_parquet_row_count_is_checked_from_the_footer_before_decoding():
    pa = pytest.importorskip("pyarrow")
    import pyarrow.parquet as pq

    out = io.BytesIO()  # a small file describing 1.1M rows
    pq.write_table(pa.table({"v": pa.array(["x"] * 1_100_000).dictionary_encode()}), out)
    assert len(out.getvalue()) < 1_000_000
    with pytest.raises(ScanError) as error:
        extract(out.getvalue(), "bomb.parquet", ocr=False)
    assert error.value.code == "structured_node_limit"


def test_avro_stops_at_its_budget(monkeypatch):
    fastavro = pytest.importorskip("fastavro")
    import pii_app.extract.structured as structured

    monkeypatch.setattr(structured, "MAX_NODES", 5)
    schema = {"type": "record", "name": "R", "fields": [{"name": "v", "type": "string"}]}
    out = io.BytesIO()
    fastavro.writer(out, schema, [{"v": "x"}] * 10)
    with pytest.raises(ScanError) as error:
        extract(out.getvalue(), "many.avro", ocr=False)
    assert error.value.code == "extracted_text_limit"


def test_msg_with_only_an_rtf_body_says_the_body_was_not_scanned():
    pytest.importorskip("olefile")
    data = compound_file({
        "__substg1.0_0037001F": _u("Payroll"),
        "__substg1.0_0C1F001F": _u("asha@example.com"),
        "__substg1.0_10090102": b"compressed rtf bytes",
    })
    document = extract(data, "rtf.msg", ocr=False)
    assert [s.code for s in document.skipped] == ["msg_rtf_body_not_scanned"]


def test_parquet_over_its_uncompressed_budget_is_refused_before_decoding(monkeypatch):
    pa = pytest.importorskip("pyarrow")
    import pyarrow.parquet as pq

    import pii_app.extract.structured as structured

    monkeypatch.setattr(structured, "PARQUET_MAX_UNCOMPRESSED", 100)
    out = io.BytesIO()
    pq.write_table(pa.table({"email": ["asha@example.com"] * 50}), out)
    with pytest.raises(ScanError) as error:
        extract(out.getvalue(), "big.parquet", ocr=False)
    assert error.value.code == "extracted_text_limit"


# --- Avro blocks are measured before fastavro inflates them -----------------------------
# TODOS (2026-11-16 /review of PR #2): fastavro inflates a whole block before its first
# record, so a small file with one huge block could fill the scheduler's memory.

AVRO_SCHEMA = {"type": "record", "name": "R", "fields": [{"name": "v", "type": "string"}]}


def avro_file(codec: str, records, block_size: int = 16000) -> bytes:
    fastavro = pytest.importorskip("fastavro")
    out = io.BytesIO()
    fastavro.writer(out, AVRO_SCHEMA, records, codec=codec, sync_interval=block_size)
    return out.getvalue()


@pytest.mark.parametrize("codec", ["null", "deflate", "bzip2", "xz"])
def test_avro_block_over_the_size_limit_is_refused_before_it_is_inflated(monkeypatch, codec):
    import fastavro

    import pii_app.extract.structured as structured

    data = avro_file(codec, [{"v": "x" * 200_000}], block_size=10_000_000)  # one big block
    monkeypatch.setattr(structured, "AVRO_MAX_UNCOMPRESSED", 100_000)

    def never(*args, **kwargs):
        raise AssertionError("fastavro must not read the file")

    monkeypatch.setattr(fastavro, "reader", never)
    with pytest.raises(ScanError) as error:
        extract(data, "bomb.avro", ocr=False)
    assert error.value.code == "extracted_text_limit"


@pytest.mark.parametrize("codec", ["null", "deflate", "bzip2", "xz"])
def test_avro_under_the_limit_is_read_in_every_supported_codec(codec):
    data = avro_file(codec, [{"v": f"user{i}@example.com"} for i in range(500)], block_size=2000)
    _, items = found(data, "leads.avro")
    assert sum(1 for e, _, _ in items if e == "EMAIL") == 500


def _long(value: int) -> bytes:
    value = (value << 1) ^ (value >> 63)
    out = bytearray()
    while value & ~0x7F:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _avro_header(codec: bytes) -> bytes:
    schema = json.dumps(AVRO_SCHEMA).encode()
    entries = [(b"avro.schema", schema), (b"avro.codec", codec)]
    body = _long(len(entries)) + b"".join(
        _long(len(k)) + k + _long(len(v)) + v for k, v in entries) + _long(0)
    return b"Obj\x01" + body + b"S" * 16


def test_avro_codec_without_a_bounded_decompressor_is_refused():
    with pytest.raises(ScanError) as error:
        extract(_avro_header(b"zstandard"), "z.avro", ocr=False)
    assert error.value.code == "avro_codec_not_supported"


def test_avro_block_that_runs_past_the_file_is_invalid():
    data = _avro_header(b"deflate") + _long(1) + _long(5000) + b"short"
    with pytest.raises(ScanError) as error:
        extract(data, "cut.avro", ocr=False)
    assert error.value.code == "avro_invalid"
