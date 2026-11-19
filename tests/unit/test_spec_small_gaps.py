"""Small spec gaps closed together: US ABA routing numbers with their checksum (gap T41;
engine plan R-DET-2), Markdown files read as text (gap T42; R-ING-2), and the `fpe` action
as an interface that refuses (gap T43; R-POL-2). Invented values only."""

import pytest
from fastapi import HTTPException

from pii_app.detectors.identifiers import aba_valid
from pii_app.extract import core
from pii_app.extract.core import ALLOWED, extract, extract_documents
from pii_app.pipeline import Pipeline
from pii_app.store.store import canonical_position
from pii_app.transform.redact import (
    PLANNED_STYLES,
    STYLES,
    WRITERS,
    NoFormatPreservingEncryption,
    Span,
    mask,
    rescan,
)


def _found(text: str) -> list[tuple[str, str, str]]:
    document = extract(text.encode(), "a.txt", ocr=False)
    segment = document.segments[0].text
    return [(f.entity, f.validation, segment[f.start:f.end])
            for f in Pipeline().scan_document(document)]


# gap T41
@pytest.mark.parametrize("value, valid", [
    ("021000021", True), ("011000015", True), ("235246082", True), ("800000005", False),
    ("021000022", False),            # checksum
    ("990000004", False),            # prefix 99 is not a Federal Reserve routing symbol
    ("000000000", False),            # placeholder
    ("12345678", False), ("0210000210", False),
])
def test_aba_checksum_and_prefix(value, valid):
    assert aba_valid(value) is valid


# gap T41: a labelled routing number is found with checksum evidence; a bare nine-digit
# number is not; a labelled one that fails the checksum is reported for review only, as for
# every identifier rule (a typo or an OCR error).
def test_a_labelled_us_routing_number_is_found():
    found = _found("Wire to routing number 021000021.\nABA: 011000015\nRTN 021000022\n"
                   "Order 021000021 shipped.\n")
    routing = {v: code for entity, code, v in found if entity == "ROUTING_NUMBER"}
    assert set(routing) == {"021000021", "011000015", "021000022"}
    assert "checksum_pass" in routing["021000021"] and "checksum_pass" in routing["011000015"]
    assert routing["021000022"].startswith("validation_failed_review")
    # The Indian IFSC rule is unchanged.
    assert ("ROUTING_NUMBER", "HDFC0001234") in {(e, v) for e, _c, v in _found("IFSC: HDFC0001234\n")}


MD = "# Contact\n\nWrite to **asha.rao@example.org** or call +91 98765 43210.\n".encode()


# gap T42
def test_markdown_is_scanned_and_redacted_as_text():
    assert ".md" in ALLOWED and WRITERS[".md"] is WRITERS[".txt"]
    as_md = extract(MD, "notes.md", ocr=False)
    as_txt = extract(MD, "notes.txt", ocr=False)
    assert [(s.text, s.anchor.path) for s in as_md.segments] == [
        (s.text, s.anchor.path) for s in as_txt.segments]
    findings = Pipeline().scan_document(as_md)
    assert {f.entity for f in findings} >= {"EMAIL", "PHONE"}
    for style in STYLES:
        spans = sorted({Span(*canonical_position(f.anchor.path, f.start, f.end), f.entity, style,
                             key=bytes(range(32)), token="tok_" + "A" * 26) for f in findings})
        redacted = WRITERS[".md"](MD, spans)
        assert b"asha.rao" not in redacted.data and redacted.data.startswith(b"# Contact")
        rescan(redacted, extract_documents(redacted.data, "notes.md", ocr=False),
               Pipeline().scan_document)


# gap T42: a long Markdown file is chunked under the text loci, as a .txt file is.
def test_long_markdown_uses_the_text_loci(monkeypatch):
    monkeypatch.setattr(core, "MAX_CHARS", 60)
    data = ("filler line\n" * 10 + "Email: asha.rao@example.org\n" + "more\n" * 10).encode()
    paths = {s.anchor.path.split("/chars/")[0]
             for d in extract_documents(data, "big.md", ocr=False) for s in d.segments}
    assert paths == {"txt"}


# gap T43 (plan R-POL-2): fpe exists as an interface that refuses.
def test_fpe_is_an_interface_that_refuses():
    assert PLANNED_STYLES == ("fpe",) and "fpe" not in STYLES
    with pytest.raises(NotImplementedError, match="fpe_not_implemented"):
        mask("4111 1111 1111 1111", "PAYMENT_CARD", "fpe")
    with pytest.raises(NotImplementedError):
        NoFormatPreservingEncryption().encrypt("x", "EMAIL")
    with pytest.raises(NotImplementedError):
        NoFormatPreservingEncryption().decrypt("x", "EMAIL")
    from pii_app.api.routes import _check_style

    with pytest.raises(HTTPException) as refused:
        _check_style("fpe")
    assert (refused.value.status_code, refused.value.detail) == (422, "style_not_implemented")
    with pytest.raises(HTTPException) as unknown:
        _check_style("rot13")
    assert unknown.value.detail == "unknown_style"
