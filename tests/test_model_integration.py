"""Integration tests against the REAL downloaded model checkpoint.

These tests are SKIPPED until the model is downloaded locally, because they
must never trigger a network download from inside a scan. Run them after
provisioning the model (see README.md).

    PII_MODEL_PATH=/abs/path/models/openai-privacy-filter \
    PII_NER_PROVIDER=openai_privacy_filter \
    pytest tests/test_model_integration.py

The goal: validate the adapter's span contract against the exact checkpoint
revision you pinned. If the checkpoint's output format differs from what the
adapter expects, the adapter must fail loudly (ScanError) — spans must never
be guessed or reconstructed with text.find().
"""

import os

import pytest

pytestmark = pytest.mark.skipif(
    not os.getenv("PII_MODEL_PATH") or not os.path.isdir(os.getenv("PII_MODEL_PATH", "")),
    reason="model not provisioned locally; see README.md",
)


def _pipeline():
    from pii_app.detect import OpenAIPrivacyDetector
    from pii_app.pipeline import Pipeline

    return Pipeline(model_detector=OpenAIPrivacyDetector(os.environ["PII_MODEL_PATH"]))


def _model_detector(pipeline):
    """Select the model detector by type, never by list position: rule and
    keyword detectors precede it in Pipeline.detectors."""
    from pii_app.detect import OpenAIPrivacyDetector

    found = [d for d in pipeline.detectors if isinstance(d, OpenAIPrivacyDetector)]
    assert len(found) == 1, "expected exactly one OpenAIPrivacyDetector in the pipeline"
    return found[0]


# gap T1: the model detector is selected by type
def test_model_loads_and_detects_email():
    pipeline = _pipeline()
    result = pipeline.scan(
        b"Contact alex.smith@example.com for details.",
        "example.txt",
        ocr=False,
    )

    emails = [f for f in result.findings if f.entity == "EMAIL"]
    assert emails, "expected at least one EMAIL finding"
    assert result.detection_mode == "rules_plus_model"


def test_model_spans_are_exact_and_repeatable():
    from pii_app.schema import Anchor, Segment

    pipeline = _pipeline()
    text = "Reach out to alex.smith@example.com or alex.smith@example.com."
    segment = Segment(id="s1", text=text, method="test", anchor=Anchor(path="t"))

    detector = _model_detector(pipeline)
    spans = [
        (d.start, d.end)
        for d in detector.detect(segment)
        if d.entity == "EMAIL"
    ]

    assert len(spans) >= 2
    assert spans[0] != spans[1]
    for start, end in spans:
        assert text[start:end] == "alex.smith@example.com"


def _model_email_values(text: str) -> list[str]:
    from pii_app.schema import Anchor, Segment

    segment = Segment(id="s1", text=text, method="test", anchor=Anchor(path="t"))
    return [
        text[d.start:d.end]
        for d in _model_detector(_pipeline()).detect(segment)
        if d.entity == "EMAIL"
    ]


def test_model_viterbi_spans_cover_multiple_entity_types():
    from pii_app.schema import Anchor, Segment

    text = "Call Maria Garcia at 415-555-0199 on 2024-03-05 about invoice 88213."
    segment = Segment(id="s1", text=text, method="test", anchor=Anchor(path="t"))

    found = {
        (d.entity, text[d.start:d.end])
        for d in _model_detector(_pipeline()).detect(segment)
    }

    assert ("PERSON", "Maria Garcia") in found
    assert ("PHONE", "415-555-0199") in found
    assert ("PRIVATE_DATE", "2024-03-05") in found  # not mapped to DATE_OF_BIRTH


def test_model_offsets_are_code_points_after_non_ascii_text():
    # Accents, astral-plane emoji and CJK precede each email.
    text = "Zoë 😀 日本語 — reach alex.smith@example.com or 👍 alex.smith@example.com."

    values = _model_email_values(text)

    assert values == ["alex.smith@example.com", "alex.smith@example.com"]


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Known model labeling error: the checkpoint tags the ' 👍' token right "
        "after an email as E-private_email, so the span absorbs it. Offsets are "
        "correct; the label is wrong. Constrained Viterbi decoding does not change "
        "it (B-I-I-I-I-E is a valid path), so this is not a decoding defect. "
        "Remove this marker if a future checkpoint passes."
    ),
)
def test_model_span_excludes_emoji_directly_after_email():
    text = "Zoë 😀 日本語 — reach alex.smith@example.com 👍 or alex.smith@example.com."

    values = _model_email_values(text)

    assert values == ["alex.smith@example.com", "alex.smith@example.com"]


def test_model_detection_fails_explicitly_on_bad_output():
    """A broken model output contract must raise, not produce zero findings."""
    from pii_app.schema import Detection, ScanError, Segment

    pipeline = _pipeline()
    detector = _model_detector(pipeline)
    original = detector.detect

    def broken(segment: Segment):
        return [
            Detection(
                segment_id=segment.id,
                start=len(segment.text) + 5,  # out of range on purpose
                end=len(segment.text) + 10,
                entity="EMAIL",
                detector=detector.name,
            )
        ]

    detector.detect = broken
    try:
        with pytest.raises(ScanError, match="invalid_detector_span"):
            pipeline.scan(b"hello world", "example.txt", ocr=False)
    finally:
        detector.detect = original
