"""Integration tests against the REAL downloaded model checkpoint.

These tests are SKIPPED until the model is downloaded locally, because they
must never trigger a network download from inside a scan. Run them after
provisioning the model (see README.md).

    PII_MODEL_PATH=/abs/path/models/gliner2-pii \
    PII_NER_PROVIDER=gliner2 \
    pytest tests/integration/test_model_integration.py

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
    from pii_app.detectors.detect import GLiNER2Detector
    from pii_app.pipeline import Pipeline

    return Pipeline(model_detector=GLiNER2Detector(os.environ["PII_MODEL_PATH"]))


def _model_detector(pipeline):
    """Select the model detector by type, never by list position: rule and
    keyword detectors precede it in Pipeline.detectors."""
    from pii_app.detectors.detect import GLiNER2Detector

    found = [d for d in pipeline.detectors if isinstance(d, GLiNER2Detector)]
    assert len(found) == 1, "expected exactly one GLiNER2Detector in the pipeline"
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


def test_model_spans_cover_multiple_entity_types():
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


# gap T30: observed on fastino/gliner2-privacy-filter-PII-multi
def test_model_address_parts_become_one_finding():
    from pii_app.schema import Anchor, Segment

    text = "Please deliver to 238 Hill Crescent, Springfield, IL 62752 by Friday."
    segment = Segment(id="s1", text=text, method="test", anchor=Anchor(path="t"))
    addresses = [text[d.start:d.end] for d in _model_detector(_pipeline()).detect(segment)
                 if d.entity == "ADDRESS"]

    assert addresses == ["238 Hill Crescent, Springfield, IL 62752"]


# gap T30
def test_model_finds_an_ordinary_date_and_keeps_a_date_of_birth_narrow():
    from pii_app.schema import Anchor, Segment

    text = "Name: Maria Garcia\nDate of birth: 1964-04-07\nNext appointment: 6 August 2026"
    segment = Segment(id="s1", text=text, method="test", anchor=Anchor(path="t"))
    dates = {(d.entity, text[d.start:d.end])
             for d in _model_detector(_pipeline()).detect(segment) if "DATE" in d.entity}

    assert ("PRIVATE_DATE", "6 August 2026") in dates
    assert ("DATE_OF_BIRTH", "1964-04-07") in dates
    assert ("PRIVATE_DATE", "1964-04-07") not in dates


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Known model labeling error: right after a date-of-birth line the checkpoint also "
        "labels the appointment date as date_of_birth (0.80). The span is found either "
        "way; the extra date-of-birth finding is wrong. Remove this marker if a future "
        "checkpoint passes."
    ),
)
def test_model_does_not_call_an_appointment_date_a_date_of_birth():
    from pii_app.schema import Anchor, Segment

    text = "Name: Maria Garcia\nDate of birth: 1964-04-07\nNext appointment: 6 August 2026"
    segment = Segment(id="s1", text=text, method="test", anchor=Anchor(path="t"))
    births = [text[d.start:d.end] for d in _model_detector(_pipeline()).detect(segment)
              if d.entity == "DATE_OF_BIRTH"]

    assert births == ["1964-04-07"]


# gap T28c: two LoRA steps on the real checkpoint, then a scan with the adapter.
def test_model_fine_tunes_and_scans_with_the_adapter(tmp_path):
    pytest.importorskip("peft")
    from pii_app.detectors.detect import GLiNER2Detector
    from pii_app.schema import Anchor, Segment
    from pii_app.train import datagen, finetune

    data = tmp_path / "train.jsonl"
    datagen.write(data, 8, 0.25, seed=4)
    summary = finetune.finetune(finetune.TrainConfig(
        version=1, model_path=os.environ["PII_MODEL_PATH"], data=[str(data)],
        output_dir=str(tmp_path / "artifact"), max_steps=2))
    assert summary["steps"] == 2 and (tmp_path / "artifact" / "artifact.json").is_file()

    stock = GLiNER2Detector(os.environ["PII_MODEL_PATH"])
    tuned = GLiNER2Detector(os.environ["PII_MODEL_PATH"], adapter_path=summary["adapter"])
    assert tuned.name.startswith(stock.name + "+adapter@")  # results name the adapter

    text = "Contact alex.smith@example.com for details."
    segment = Segment(id="s1", text=text, method="test", anchor=Anchor(path="t"))
    emails = [text[d.start:d.end] for d in tuned.detect(segment) if d.entity == "EMAIL"]
    assert emails == ["alex.smith@example.com"]


# gap T40 (plan R-NFR-2): the model loads and scans with every connection refused and the
# Hugging Face offline variables unset, so only local_files_only keeps it off the network.
def test_the_model_loads_and_scans_with_no_network(monkeypatch):
    import socket

    from pii_app.detectors.detect import GLiNER2Detector
    from pii_app.extract.core import extract
    from pii_app.pipeline import Pipeline

    attempts = []

    def refuse(*args, **kwargs):
        attempts.append(args[:1])
        raise OSError("network blocked by test")

    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.delenv("TRANSFORMERS_OFFLINE", raising=False)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    pipeline = Pipeline(model_detector=GLiNER2Detector(os.environ["PII_MODEL_PATH"]))
    document = extract(b"Please write to Asha Rao at asha.rao@example.org about the refund.\n",
                       "a.txt", ocr=False)
    entities = {f.entity for f in pipeline.scan_document(document)}
    assert {"EMAIL", "PERSON"} <= entities
    assert attempts == []
