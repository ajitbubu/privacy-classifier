"""Golden equivalence contract for streaming extraction (ui eng D11, T12).

For every fixture under the old limits, extraction must keep producing
identical documents: segment text, ids, methods, anchors, spans, structure,
warnings and skipped parts. Text is pinned by length and SHA-256, so the
golden file holds no text. Refresh deliberately, only when extraction is
meant to change: PII_UPDATE_GOLDEN=1 pytest tests/unit/test_streaming_extract.py
"""

import hashlib
import json
import os
from pathlib import Path

import pytest

from pii_app.extract.core import extract_documents
from pii_app.schema import ScanError

HERE = Path(__file__).resolve().parents[1]  # tests/ (gap T35c)
GOLDEN = HERE / "fixtures" / "extract_baseline.json"
FIXTURES = sorted([*(HERE / "fixtures" / "extract").iterdir(),
                   *(HERE.parent / "data" / "gold" / "rules" / "corpus").iterdir()])


def canonical(path: Path) -> object:
    try:
        documents = list(extract_documents(path.read_bytes(), path.name, ocr=False))
    except ScanError as exc:
        return {"error": exc.code}
    return [{
        "warnings": document.warnings,
        "skipped": [s.model_dump() for s in document.skipped],
        "segments": [{
            "id": s.id, "method": s.method, "anchor": s.anchor.model_dump(),
            "label_spans": [list(x) for x in s.label_spans],
            "field_spans": [list(x) for x in s.field_spans],
            "structure": s.structure, "length": len(s.text),
            "sha256": hashlib.sha256(s.text.encode("utf-8")).hexdigest(),
        } for s in document.segments],
    } for document in documents]


def _key(path: Path) -> str:
    return str(path.relative_to(HERE.parent))  # repository-relative (gap T35b)


def test_golden_covers_every_fixture_type():
    kinds = {p.suffix for p in FIXTURES}
    assert {".txt", ".csv", ".pdf", ".xlsx", ".docx", ".eml", ".xml", ".json", ".jsonl",
            ".yaml", ".log"} <= kinds


def test_long_text_fixture_is_chunked():
    long_text = canonical(HERE / "fixtures" / "extract" / "long.txt")
    assert len(long_text) > 1  # pins today's chunk boundaries and overlap


@pytest.mark.parametrize("path", FIXTURES, ids=_key)
def test_extraction_matches_the_golden_contract(path):
    if os.getenv("PII_UPDATE_GOLDEN") == "1":
        golden = json.loads(GOLDEN.read_text()) if GOLDEN.exists() else {}
        golden[_key(path)] = canonical(path)
        GOLDEN.write_text(json.dumps(golden, indent=1, sort_keys=True) + "\n")
        return
    golden = json.loads(GOLDEN.read_text())
    assert canonical(path) == golden[_key(path)]


# --- streaming behaviour (ui T11) ---------------------------------------------------------

import io  # noqa: E402
import random  # noqa: E402
import uuid  # noqa: E402

from pypdf import PdfReader  # noqa: E402

from pii_app.extract import core as extract_mod  # noqa: E402
from pii_app.extract.core import (  # noqa: E402
    _line_chunks,
    _stream_line_chunks,
    extract_stream,
    table_segments,
)


def _random_text(seed: int, length: int) -> str:
    rng = random.Random(seed)
    parts = []
    while sum(map(len, parts)) < length:
        parts.append("x" * rng.randrange(0, 90) + ("\n" if rng.random() < 0.8 else ""))
    return "".join(parts)[:length]


@pytest.mark.parametrize("seed", range(40))
def test_streamed_chunks_equal_whole_text_chunks(seed):
    rng = random.Random(seed)
    text = _random_text(seed, rng.randrange(0, 2000))
    size, overlap = rng.randrange(20, 200), rng.randrange(0, 15)
    blocks, i = [], 0
    while i < len(text):
        step = rng.randrange(1, 300)
        blocks.append(text[i:i + step])
        i += step
    assert list(_stream_line_chunks(blocks, size, overlap)) == list(_line_chunks(text, size, overlap))


def test_small_files_take_the_unchanged_path():
    for path in (HERE / "fixtures" / "extract").iterdir():
        data = path.read_bytes()
        assert [d.model_dump() for d in extract_stream(io.BytesIO(data), path.name, len(data),
                                                       ocr=False)] == \
            [d.model_dump() for d in extract_documents(data, path.name, ocr=False)]


@pytest.fixture
def small_limits(monkeypatch):
    """The same code paths at test-friendly sizes: "large" means over 100 KB,
    and a chunk or batch holds at most 20,000 characters."""
    monkeypatch.setattr(extract_mod, "MAX_BYTES", 100_000)
    monkeypatch.setattr(extract_mod, "MAX_CHARS", 20_000)


def _large_text() -> bytes:
    line = "Claim {i}: contact user{i}@example.com about the payment.\n"
    out, total, i = [], 0, 0
    while total <= extract_mod.MAX_BYTES:
        piece = line.format(i=i).encode()
        out.append(piece)
        total += len(piece)
        i += 1
    return b"".join(out)


def test_large_text_streams_in_the_same_chunks_as_before(small_limits):
    data = _large_text()
    documents = list(extract_stream(io.BytesIO(data), "big.txt", len(data), ocr=False))
    expected = [(start, chunk) for start, chunk in
                _line_chunks(data.decode(), extract_mod.MAX_CHARS, extract_mod.CHUNK_OVERLAP)]
    assert [(d.segments[0].anchor.path, d.segments[0].text) for d in documents] == [
        (f"txt/chars/{s}-{s + len(c)}", c) for s, c in expected]
    assert len(documents) > 1  # really chunked


def test_large_csv_streams_rows_with_the_header_carried(small_limits):
    rows = ["Name,Email"] + [f"Person {i},user{i}@example.com" for i in range(4_000)]
    data = ("\r\n".join(rows) + "\r\n").encode()
    assert len(data) > extract_mod.MAX_BYTES
    documents = list(extract_stream(io.BytesIO(data), "big.csv", len(data), ocr=False))
    assert len(documents) > 1
    streamed = [(s.anchor.path, s.text) for d in documents for s in d.segments]
    whole = [(spec["path"], spec["text"]) for spec in
             table_segments([r.split(",") for r in rows], "csv", max_cells=None)]
    assert streamed == whole
    assert all(len("".join(s.text for s in d.segments)) <= extract_mod.MAX_CHARS for d in documents)


def test_large_jsonl_streams_records(small_limits):
    data = b"".join(json.dumps({"id": i, "email": f"user{i}@example.com"}).encode() + b"\n"
                    for i in range(3_000))
    assert len(data) > extract_mod.MAX_BYTES
    documents = list(extract_stream(io.BytesIO(data), "big.jsonl", len(data), ocr=False))
    assert len(documents) > 1
    paths = [s.anchor.path for d in documents for s in d.segments]
    assert paths[0] == "jsonl/1" and paths[-1] == "jsonl/3000" and len(paths) == 3_000


def test_large_files_keep_the_refusals(small_limits):
    data = _large_text()
    nul = data[:-10] + b"\x00" + data[-9:]
    with pytest.raises(ScanError) as error:
        list(extract_stream(io.BytesIO(nul), "big.txt", len(nul), ocr=False))
    assert error.value.code == "binary_text_not_supported"
    with pytest.raises(ScanError) as error:
        list(extract_stream(io.BytesIO(b"\xff" + data), "big.txt", len(data) + 1, ocr=False))
    assert error.value.code == "text_must_be_utf8"
    with pytest.raises(ScanError) as error:  # not a streamed type: old limit stands
        list(extract_stream(io.BytesIO(data), "big.xml", len(data), ocr=False))
    assert error.value.code == "file_size_limit"


# --- XLSX and PDF streamed through a seekable reader (ui T11 step 2b) ---------------------


def _pdf(pages: list[str]) -> bytes:
    """A PDF with one page per entry: native text lines, or blank for ""."""
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(len(pages)))
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids.encode(), len(pages))]
    font = 3 + 2 * len(pages)
    for i, text in enumerate(pages):
        lines = "".join(f"({line}) Tj 0 -14 Td " for line in text.split("\n"))
        stream = f"BT /F1 10 Tf 40 760 Td {lines}ET".encode() if text else b""
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R "
                       b"/Resources << /Font << /F1 %d 0 R >> >> >>" % (4 + 2 * i, font))
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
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


def _page_text(n: int) -> str:
    return "\n".join(f"Page {n} line {j}: contact user{n}x{j}@example.com about claim {n}"
                     for j in range(12))


def _large_pdf(blank: set[int] = frozenset()) -> bytes:
    pages, data = [], b""
    while len(data) <= extract_mod.MAX_BYTES:
        first = len(pages) + 1
        pages += ["" if n in blank else _page_text(n) for n in range(first, first + 20)]
        data = _pdf(pages)
    return data


def test_large_pdf_streams_pages_with_their_anchors(small_limits):
    data = _large_pdf()
    documents = list(extract_stream(io.BytesIO(data), "big.pdf", len(data), ocr=False))
    assert len(documents) > 1
    reader = PdfReader(io.BytesIO(data))
    expected = [(f"pdf/page/{i + 1}", i + 1, page.extract_text())
                for i, page in enumerate(reader.pages)]
    streamed = [(s.anchor.path, s.anchor.page, s.text) for d in documents for s in d.segments]
    assert streamed == expected
    assert all(s.method == "pdf_native" and s.anchor.precision == "page_text"
               for d in documents for s in d.segments)
    assert all(sum(len(s.text) for s in d.segments) <= extract_mod.MAX_CHARS for d in documents)


def test_large_pdf_keeps_skipped_pages_in_their_batch(small_limits):
    data = _large_pdf(blank={2, 7})
    documents = list(extract_stream(io.BytesIO(data), "big.pdf", len(data), ocr=False))
    skipped = [s.locus for d in documents for s in d.skipped]
    assert skipped == ["pdf/page/2", "pdf/page/7"]
    first = documents[0]
    assert {s.locus for s in first.skipped} == {"pdf/page/2", "pdf/page/7"}
    assert "Page 2: no native text; OCR disabled." in first.warnings
    pages = [s.anchor.page for d in documents for s in d.segments]
    assert 2 not in pages and 7 not in pages


def test_large_pdf_trailing_blank_pages_are_still_reported(small_limits):
    text = _large_pdf()
    count = len(PdfReader(io.BytesIO(text)).pages)
    data = _pdf([_page_text(n) for n in range(1, count + 1)] + ["", ""])
    documents = list(extract_stream(io.BytesIO(data), "big.pdf", len(data), ocr=False))
    assert [s.locus for s in documents[-1].skipped] == [f"pdf/page/{count + 1}",
                                                        f"pdf/page/{count + 2}"]


def test_large_pdf_ocr_reads_pages_through_the_same_reader(small_limits):
    from test_ocr import FakeEngine

    data = _large_pdf(blank={3})
    engine = FakeEngine("PAN: ABCPV1234K")
    documents = list(extract_stream(io.BytesIO(data), "big.pdf", len(data), ocr=True,
                                    ocr_engine=engine))
    assert engine.calls == 1
    page3 = [s for d in documents for s in d.segments if s.anchor.page == 3]
    assert [(s.method, s.text) for s in page3] == [("pdf_ocr", "PAN: ABCPV1234K")]
    assert not any(d.skipped for d in documents)


def test_large_pdf_refusals(small_limits, monkeypatch):
    data = _large_pdf()
    with pytest.raises(ScanError) as error:
        list(extract_stream(io.BytesIO(b"junk" * 2000 + data), "big.pdf", len(data) + 8000,
                            ocr=False))
    assert error.value.code == "invalid_pdf_signature"
    monkeypatch.setattr(extract_mod, "STREAM_MAX_PAGES", 10)
    with pytest.raises(ScanError) as error:
        list(extract_stream(io.BytesIO(data), "big.pdf", len(data), ocr=False))
    assert error.value.code == "pdf_page_limit"
    monkeypatch.setattr(extract_mod, "STREAM_MAX_PAGES", 5_000)
    monkeypatch.setattr(extract_mod, "MAX_CHARS", 500)  # one page is longer than a batch
    with pytest.raises(ScanError) as error:
        list(extract_stream(io.BytesIO(data), "big.pdf", len(data), ocr=False))
    assert error.value.code == "extracted_text_limit"


def test_large_pdf_without_any_text_is_not_a_clean_result(small_limits):
    data = _large_pdf(blank=set(range(1, 10_000)))
    with pytest.raises(ScanError) as error:
        list(extract_stream(io.BytesIO(data), "big.pdf", len(data), ocr=False))
    assert error.value.code == "no_text_extracted"


def _large_xlsx() -> tuple[bytes, list[list[list[str]]]]:
    import openpyxl

    book = openpyxl.Workbook()
    sheets = []
    for n, sheet in enumerate([book.active, book.create_sheet("Two")]):
        rows = [["Name", "Email", "Note"]] + [
            [f"Person {n}-{i}", f"user{n}x{i}@example.com", f"{random.Random(i).random()}"]
            for i in range(4_000)]
        for row in rows:
            sheet.append(row)
        sheets.append(rows)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue(), sheets


def test_large_xlsx_streams_rows_per_sheet(small_limits):
    data, sheets = _large_xlsx()
    assert len(data) > extract_mod.MAX_BYTES
    documents = list(extract_stream(io.BytesIO(data), "big.xlsx", len(data), ocr=False))
    assert len(documents) > 1
    streamed = [(s.anchor.path, s.text, s.method) for d in documents for s in d.segments]
    whole = [(spec["path"], spec["text"], "xlsx")
             for index, rows in enumerate(sheets, start=1)
             for spec in table_segments(rows, f"xlsx/sheet/{index}", max_cells=None)]
    assert streamed == whole
    assert all(len("".join(s.text for s in d.segments)) <= extract_mod.MAX_CHARS
               for d in documents)


def test_large_xlsx_keeps_the_zip_checks(small_limits, monkeypatch):
    data, _ = _large_xlsx()
    monkeypatch.setattr(extract_mod, "STREAM_MAX_ZIP_BYTES", 1000)
    with pytest.raises(ScanError) as error:
        list(extract_stream(io.BytesIO(data), "big.xlsx", len(data), ocr=False))
    assert error.value.code == "xlsx_expanded_size_limit"
    with pytest.raises(ScanError) as error:
        list(extract_stream(io.BytesIO(b"PK" + bytes(200_000)), "big.xlsx", 200_002, ocr=False))
    assert error.value.code == "invalid_xlsx"


def test_large_files_stream_through_the_encrypted_reader(small_limits, tmp_path):
    from pii_app.store.storage import EncryptedStorage

    storage = EncryptedStorage(tmp_path / "data", bytes(range(32)))
    data, _ = _large_xlsx()
    for name, payload in (("big.xlsx", data), ("big.pdf", _large_pdf())):
        expected = [d.model_dump() for d in
                    extract_stream(io.BytesIO(payload), name, len(payload), ocr=False)]
        with storage.writer(str(uuid.uuid4())) as writer:
            writer.write(payload)
        with storage.open_reader(writer.result.storage_key) as reader:
            assert [d.model_dump() for d in
                    extract_stream(reader, name, len(payload), ocr=False)] == expected


@pytest.mark.parametrize("text", [
    "a\x0bb,c\nd,e\n", 'x,"q\x1cr"\ny,z\n', "h1,h2 k,l\r\nm,n\n", "a,b\rc,d\r\ne,f",
    "p\x0cq,r\x85s\n t,u\n", 'n,"multi\r\nline"\r\nz,w\r\n',
])
@pytest.mark.parametrize("step", [1, 2, 3, 1000])
def test_streamed_csv_rows_split_lines_like_the_whole_file(text, step):
    """Only \r\n, \r and \n end a line: not the other breaks str.splitlines knows."""
    import csv

    from pii_app.extract.core import _csv_rows

    blocks = [text[i:i + step] for i in range(0, len(text), step)]
    assert list(_csv_rows(blocks)) == list(csv.reader(io.StringIO(text, newline="")))


# Regression: _text_lines and _lines appended each block to the pending text and
# rescanned all of it, so one very long line (a huge CSV field, JSONL without
# newlines) cost quadratic time. They now keep the unfinished line as pieces;
# these pin the exact splitting rules. Found by /review on 2026-11-14 (PR #1).
def _random_text_and_blocks(rng):
    alphabet = ["a", "b", "\r", "\n", "\r\n", " ", "\x0b", "é", "xyz" * 5]
    text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 60)))
    cuts = sorted(rng.sample(range(len(text) + 1), k=min(len(text) + 1, rng.randint(0, 8))))
    blocks = [text[a:b] for a, b in zip([0, *cuts], [*cuts, len(text)])]
    return text, blocks


def test_text_lines_split_like_stringio_whatever_the_blocks():
    import io
    import random

    from pii_app.extract.core import _text_lines

    rng = random.Random(11)
    for _ in range(2000):
        text, blocks = _random_text_and_blocks(rng)
        assert list(_text_lines(iter(blocks))) == list(io.StringIO(text, newline="")), (text, blocks)


def test_lines_split_on_newline_whatever_the_blocks():
    import random

    from pii_app.extract.core import _lines

    rng = random.Random(12)
    for _ in range(2000):
        text, blocks = _random_text_and_blocks(rng)
        *full, last = text.split("\n")  # the last piece counts only if it isn't empty
        expected = [line.rstrip("\r") for line in full] + ([last.rstrip("\r")] if last else [])
        assert list(_lines(iter(blocks))) == expected, (text, blocks)
