"""T5 (eng D1, D15): TXT/CSV redaction writers, 4 styles, positional
verification and re-scan. Positions come from real detection, mapped with
store.canonical_position, exactly as stored occurrences are. Invented values."""

import pytest

from pii_app import extract
from pii_app.extract import extract_documents
from pii_app.pipeline import Pipeline
from pii_app.redact import (
    STYLES,
    WRITERS,
    Redacted,
    RedactionError,
    Span,
    mask,
    redact_csv,
    redact_txt,
    redactable_extensions,
    rescan,
)
from pii_app.store import canonical_position

EMAIL = "alex.morgan@example.com"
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
            spans.append(Span(locus, start, end, finding.entity, style))
    return sorted(set(spans))


def verify_rescan(redacted: Redacted, filename: str):
    rescan(redacted, extract_documents(redacted.data, filename, ocr=False),
           Pipeline().scan_document)


def test_registry_lists_txt_and_csv():
    assert redactable_extensions() == [".csv", ".txt"]
    assert set(WRITERS) == {".txt", ".csv"}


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

