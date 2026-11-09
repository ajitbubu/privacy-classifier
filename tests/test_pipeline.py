from types import SimpleNamespace

import pytest

from pii_app.detect import (
    OpenAIPrivacyDetector,
    RuleDetector,
    _context_limit,
    _decode_opf_spans,
    _opf_entity_from_tag,
)
from pii_app.pipeline import Pipeline
from pii_app.policy import classify
from pii_app.schema import Anchor, ScanError, Segment


def segment(text: str) -> Segment:
    return Segment(
        id="s1",
        text=text,
        method="test",
        anchor=Anchor(path="test"),
    )


def test_repeated_values_keep_distinct_offsets():
    text = "alex@example.com and alex@example.com"
    results = [
        item
        for item in RuleDetector().detect(segment(text))
        if item.entity == "EMAIL"
    ]

    assert len(results) == 2
    assert results[0].start != results[1].start
    assert all(text[item.start:item.end] == "alex@example.com" for item in results)


def test_offsets_are_code_points_with_non_ascii_text():
    # Accents, an astral-plane emoji, CJK and a UTF-8 BOM precede the values;
    # offsets must index the decoded str, not UTF-8 bytes or UTF-16 units.
    text = "Zoë 😀 Ünal — 日本語 mail alex@example.com, tel 555-123-4567. 👍 alex@example.com"
    result = Pipeline().scan(("﻿" + text).encode("utf-8"), "example.txt", ocr=False)

    values = sorted(text[f.start:f.end] for f in result.findings)

    assert values == ["555-123-4567", "alex@example.com", "alex@example.com"]


def test_raw_values_are_not_returned():
    result = Pipeline().scan(
        b"Email alex@example.com. SSN 123-45-6789.",
        "example.txt",
        ocr=False,
    )

    output = result.model_dump_json()

    assert "alex@example.com" not in output
    assert "123-45-6789" not in output
    assert result.finding_count >= 2
    assert result.status == "needs_review"


def test_invalid_ssn_structure_is_retained_for_review():
    results = RuleDetector().detect(segment("SSN: 000-12-3456"))

    ssn = next(item for item in results if item.entity == "US_SSN")
    assert "invalid_structure" in ssn.validation


def test_no_findings_does_not_mean_public_or_safe():
    result = Pipeline().scan(
        b"This document requires review.",
        "example.txt",
        ocr=False,
    )

    assert result.finding_count == 0
    assert result.internal_label == "UNDETERMINED"
    assert result.coverage_complete is False


def test_ssn_is_not_automatically_gdpr_special_category():
    _, mappings = classify("US_SSN")

    assert not any(
        item.framework == "GDPR" and "special_category" in item.category
        for item in mappings
    )


def test_payment_card_mapping_requires_combination_review():
    _, mappings = classify("PAYMENT_CARD")

    assert any(
        item.category == "financial_access_combination_review"
        for item in mappings
    )


def test_secret_is_not_automatically_personal_data():
    label, mappings = classify("SECRET")

    assert label == "RESTRICTED"
    assert mappings == []


@pytest.mark.parametrize("filename", ["file.doc", "file.exe", "../file.txt"])
def test_unsupported_or_unsafe_filename(filename):
    with pytest.raises(ScanError):
        Pipeline().scan(b"Example", filename, ocr=False)


def test_invalid_pdf_signature_is_rejected():
    with pytest.raises(ScanError, match="invalid_pdf_signature"):
        Pipeline().scan(b"Not a PDF", "example.pdf", ocr=False)


# ---------------------------------------------------------------------------
# Provider selection
# ---------------------------------------------------------------------------


def test_default_provider_is_openai_privacy_filter(monkeypatch):
    monkeypatch.delenv("PII_NER_PROVIDER", raising=False)
    monkeypatch.setenv("PII_MODEL_PATH", "/tmp/some-model-dir")

    import pii_app.settings as settings_module
    from pii_app.settings import load_settings

    assert load_settings().provider == "openai_privacy_filter"
    assert settings_module.PROVIDERS == {
        "openai_privacy_filter", "gliner2", "none"
    }


def test_model_provider_requires_model_path(monkeypatch):
    monkeypatch.setenv("PII_NER_PROVIDER", "openai_privacy_filter")
    monkeypatch.delenv("PII_MODEL_PATH", raising=False)

    with pytest.raises(ValueError, match="PII_MODEL_PATH"):
        from pii_app.settings import load_settings

        load_settings()


def test_unknown_provider_rejected(monkeypatch):
    monkeypatch.setenv("PII_NER_PROVIDER", "some_random_model")

    with pytest.raises(ValueError, match="unknown PII_NER_PROVIDER"):
        from pii_app.settings import load_settings

        load_settings()


def test_none_provider_is_explicit_rules_only(monkeypatch):
    monkeypatch.setenv("PII_NER_PROVIDER", "none")

    from pii_app.providers import build_model_detector
    from pii_app.settings import load_settings

    assert build_model_detector(load_settings()) is None


def test_model_directory_must_exist():
    with pytest.raises(ScanError, match="local_model_directory_missing"):
        from pii_app.detect import OpenAIPrivacyDetector

        OpenAIPrivacyDetector("/nonexistent/model/path")


class FakeModelDetector:
    name = "fake_model/local"

    def detect(self, segment):
        return []


@pytest.mark.parametrize(
    "detector,revision,expected",
    [
        (FakeModelDetector(), "7ffa9a04", "fake_model/local@7ffa9a04"),
        (FakeModelDetector(), None, "fake_model/local@unpinned"),
        (None, "7ffa9a04", None),  # rules-only: no model to reference
    ],
)
def test_model_reference_records_revision(detector, revision, expected):
    pipeline = Pipeline(model_detector=detector, model_revision=revision)
    result = pipeline.scan(b"Email alex@example.com.", "example.txt", ocr=False)
    assert result.model_reference == expected


def test_api_reports_configured_model_revision(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    import pii_app.api as api

    key = "k" * 32
    monkeypatch.setenv("PII_API_KEY", key)
    monkeypatch.setenv("PII_NER_PROVIDER", "openai_privacy_filter")
    monkeypatch.setenv("PII_MODEL_PATH", str(tmp_path))
    monkeypatch.setenv("PII_MODEL_REVISION", "7ffa9a04")
    monkeypatch.setattr(api, "build_model_detector", lambda settings: FakeModelDetector())

    with TestClient(api.app) as client:
        response = client.post(
            "/v1/scans",
            headers={"X-API-Key": key},
            files={"file": ("example.txt", b"Email alex@example.com.", "text/plain")},
        )

    assert response.status_code == 200
    assert response.json()["model_reference"] == "fake_model/local@7ffa9a04"


# ---------------------------------------------------------------------------
# OPF label mapping (native categories are broad; never invent subtypes)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "tag,expected",
    [
        ("B-private_person", "PERSON"),
        ("I-private_person", "PERSON"),
        ("B-private_email", "EMAIL"),
        ("B-account_number", "ACCOUNT_IDENTIFIER"),
        ("B-secret", "SECRET"),
        ("E-private_email", "EMAIL"),
        ("S-private_phone", "PHONE"),
        ("O", None),
    ],
)
def test_opf_tag_mapping(tag, expected):
    assert _opf_entity_from_tag(tag) == expected


def test_opf_private_date_is_not_date_of_birth():
    # Broad native categories must NOT be mapped to finer subtypes.
    assert _opf_entity_from_tag("B-private_date") == "PRIVATE_DATE"
    assert _opf_entity_from_tag("B-private_date") != "DATE_OF_BIRTH"


def test_opf_bioes_decoding_keeps_end_token_and_trims_bpe_space():
    # Offsets/tags as emitted by the real checkpoint: byte-level BPE offsets
    # include the leading space, and the final token carries an E- tag.
    text = "Reach out to alex.smith@example.com or alex.smith@example.com."
    offsets = [(0, 5), (5, 9), (9, 12), (12, 17), (17, 19), (19, 23), (23, 31),
               (31, 35), (35, 38), (38, 43), (43, 45), (45, 49), (49, 57),
               (57, 61), (61, 62)]
    email = ["B-private_email", "I-private_email", "I-private_email",
             "I-private_email", "E-private_email"]
    tags = ["O", "O", "O", *email, "O", *email, "O"]

    spans = _decode_opf_spans(offsets, tags, text)

    assert [(e, s, t) for e, s, t in spans] == [("EMAIL", 13, 35), ("EMAIL", 39, 61)]
    for _, start, end in spans:
        assert text[start:end] == "alex.smith@example.com"


def test_opf_bioes_single_and_adjacent_entities_stay_separate():
    text = "Ann Bob 555"
    offsets = [(0, 0), (0, 3), (3, 7), (7, 11), (11, 11)]
    tags = ["O", "S-private_person", "S-private_person", "S-private_phone", "O"]

    spans = _decode_opf_spans(offsets, tags, text)

    assert spans == [("PERSON", 0, 3), ("PERSON", 4, 7), ("PHONE", 8, 11)]


# ---------------------------------------------------------------------------
# OPF model input must never be silently truncated
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "tokenizer_limit,position_limit,expected",
    [
        (512, 131072, 512),
        (int(1e30), 2048, 2048),  # transformers' "unset" sentinel is ignored
        (None, 4096, 4096),
        (1024, None, 1024),
    ],
)
def test_opf_context_limit_uses_smallest_known_limit(
    tokenizer_limit, position_limit, expected
):
    tokenizer = SimpleNamespace(model_max_length=tokenizer_limit)
    config = SimpleNamespace(max_position_embeddings=position_limit)
    assert _context_limit(tokenizer, config) == expected


def test_opf_context_limit_unknown_fails_explicitly():
    tokenizer = SimpleNamespace(model_max_length=int(1e30))
    config = SimpleNamespace()
    with pytest.raises(ScanError) as error:
        _context_limit(tokenizer, config)
    assert error.value.code == "model_context_length_unknown"


def test_opf_window_over_context_limit_fails_instead_of_truncating():
    calls = []

    def fake_tokenizer(text, **kwargs):
        calls.append(kwargs)
        n = len(text)  # one token per character: far over the limit below
        return {"input_ids": [[0] * n], "offset_mapping": [[(i, i + 1) for i in range(n)]]}

    detector = OpenAIPrivacyDetector.__new__(OpenAIPrivacyDetector)
    detector.tokenizer = fake_tokenizer
    detector.max_tokens = 8
    segment = Segment(
        id="s1", text="a long synthetic sentence", method="test", anchor=Anchor(path="t")
    )

    with pytest.raises(ScanError) as error:
        detector.detect(segment)

    assert error.value.code == "model_input_exceeds_context"
    assert calls and all(call.get("truncation") is False for call in calls)
