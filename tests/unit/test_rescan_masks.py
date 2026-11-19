"""The output re-scan and masks read as values (gap T38), for every style (gap T39). Detectors read a mask as a value
(the credential rule reports the bars, asterisks or label after "Password:"; the model
reports "[EMAIL ADDRESS]"). A finding wholly inside a masked position is about the mask
only when the stored copy holds a mask's shape there; any other text there, and any
finding that crosses a mask's edge, still refuses the file. Invented values only."""

import re

import pytest
from test_redact import spans_for, verify_rescan

from pii_app.extract.core import extract_documents
from pii_app.pipeline import Pipeline
from pii_app.schema import Detection, Segment
from pii_app.transform.redact import (
    MASK_SHAPES,
    STYLES,
    Masked,
    Redacted,
    RedactionError,
    _mask_shaped,
    redact_txt,
    rescan,
)

EMAIL = "alex.morgan@example.com"
SECRETS = (f"Contact: {EMAIL}\nPassword: harbor-Maple-42!\n"
           "API key: sk_live_9f8a7b6c5d4e3f2a1b0c\nThanks\n").encode()
RESCANNED = list(STYLES)  # gap T39: every style is re-scanned


# gap T38
def test_every_rescanned_style_has_a_shape():
    assert set(MASK_SHAPES) == set(RESCANNED)


# gap T38: before, a file with a password line was refused in every style.
@pytest.mark.parametrize("style", RESCANNED)
def test_a_password_line_redacts_in_every_style(style):
    spans = spans_for(SECRETS, "a.txt", style)
    assert {s.entity for s in spans} >= {"EMAIL", "SECRET"}
    redacted = redact_txt(SECRETS, spans)
    out = redacted.data.decode()
    for raw in (EMAIL, "harbor-Maple", "sk_live"):
        assert raw not in out
    # The credential rule still reads the mask as a secret; that is now accepted.
    found = [f for d in extract_documents(redacted.data, "a.txt", ocr=False)
             for f in Pipeline().scan_document(d) if f.entity == "SECRET"]
    assert found
    verify_rescan(redacted, "a.txt")


class MaskReader:
    """Stands in for the model: reports every label, every run of asterisks and every
    16-character hex string as an email address, as GLiNER2 does with labels."""

    name = "mask-reader/1"

    def detect(self, segment: Segment) -> list[Detection]:
        return [Detection(segment_id=segment.id, start=m.start(), end=m.end(), entity="EMAIL",
                          detector=self.name, score=0.9, validation="model_candidate")
                for m in re.finditer(r"\[[A-Z ]+\]|\*{3,}|\b[0-9a-f]{16}\b", segment.text)]


# gap T38
@pytest.mark.parametrize("style", ["asterisks", "label", "hash"])
def test_a_model_that_reads_masks_as_values_does_not_refuse_the_file(style):
    data = f"Contact: {EMAIL}\nThanks\n".encode()
    redacted = redact_txt(data, spans_for(data, "a.txt", style))
    reader = Pipeline(model_detector=MaskReader(), model_revision="test")
    documents = extract_documents(redacted.data, "a.txt", ocr=False)
    assert any(f.detector == MaskReader.name for d in documents for f in reader.scan_document(d))
    rescan(redacted, extract_documents(redacted.data, "a.txt", ocr=False), reader.scan_document)


# gap T38: the shape is read from the stored copy, never taken from the writer's claim.
# gap T39: also for partial and generalize, which were not re-scanned: a writer could
# report "partial" for a position and leave the value there.
@pytest.mark.parametrize("style", RESCANNED)
def test_a_value_left_where_a_mask_was_claimed_is_still_refused(style):
    spans = spans_for(SECRETS, "a.txt", "label")
    for entity in ("EMAIL", "SECRET"):
        span = next(s for s in spans if s.entity == entity)
        fake = Redacted(data=SECRETS, masked=1, placed=[("text", span.start, span.end, style)])
        with pytest.raises(RedactionError) as error:
            verify_rescan(fake, "a.txt")
        assert error.value.code == "residual_detection"


# gap T38: only a finding wholly inside a mask is accepted; one over its edge is not.
def test_a_finding_over_the_edge_of_a_mask_still_refuses():
    text = "Contact: [EMAIL ADDRESS]morgan\n"
    start = text.index("[")
    placed = [("text", start, start + len("[EMAIL ADDRESS]"), "label")]

    class Edge:
        name = "edge/1"

        def detect(self, segment):
            begin = segment.text.index("[")
            return [Detection(segment_id=segment.id, start=begin + 7, end=begin + 21,
                              entity="EMAIL", detector=self.name, validation="model_candidate")]

    documents = extract_documents(text.encode(), "a.txt", ocr=False)
    with pytest.raises(RedactionError):
        Masked(placed).check(documents, Pipeline(model_detector=Edge(), model_revision="t")
                             .scan_document)


# gap T38
def test_mask_shapes():
    segments = [(0, "ab[EMAIL ADDRESS]cd ████ ***** 0123456789abcdef <Person 7F3A>")]
    assert _mask_shaped(segments, 2, 17, {"label"})
    assert _mask_shaped(segments, 20, 24, {"blackout"})
    assert _mask_shaped(segments, 25, 30, {"asterisks"})
    assert _mask_shaped(segments, 31, 47, {"hash"})
    assert _mask_shaped(segments, 48, 61, {"pseudonymize"})
    assert not _mask_shaped(segments, 2, 17, {"blackout"})      # another style's shape
    assert not _mask_shaped(segments, 1, 17, {"label"})         # not the whole position
    assert not _mask_shaped(segments, 20, 24, {"partial"})      # bars are not a partial mask
    assert not _mask_shaped([(0, "ab[EMAIL"), (8, " ADDRESS]cd")], 2, 17, {"label"})  # split
    # gap T39
    shaped = {"partial": ("*******3210", "+** ***** *3210", "****.******@******.com", "****"),
              "generalize": ("1987", "30-39", "90+", "LS1 ***", "10.20.30.0", "[PERSON]")}
    for style, values in shaped.items():
        for value in values:
            assert _mask_shaped([(0, value)], 0, len(value), {style}), (style, value)
    for style, value in (("partial", "98765 43210"), ("partial", "alex.morgan*"),
                         ("generalize", "12/03/1987"), ("generalize", "110001")):
        assert not _mask_shaped([(0, value)], 0, len(value), {style}), (style, value)
    for value in ("Alex Morgan", EMAIL, "+91 98765 43210", "L7088743", "harbor-Maple-42!"):
        assert not any(shape(value) for shape in MASK_SHAPES.values())
