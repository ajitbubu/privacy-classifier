import json
from pathlib import Path

import pytest

from pii_app.detectors.detect import RuleDetector
from pii_app.pipeline import Pipeline
from pii_app.policy.policy import classify
from pii_app.schema import Anchor, Document, ScanError, Segment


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


# PRD U3
def test_invalid_pdf_signature_is_rejected():
    with pytest.raises(ScanError, match="invalid_pdf_signature"):
        Pipeline().scan(b"Not a PDF", "example.pdf", ocr=False)


# ---------------------------------------------------------------------------
# Provider selection
# ---------------------------------------------------------------------------


# gap T22
def test_default_provider_is_gliner2(monkeypatch):
    monkeypatch.delenv("PII_NER_PROVIDER", raising=False)
    monkeypatch.setenv("PII_MODEL_PATH", "/tmp/some-model-dir")

    import pii_app.settings as settings_module
    from pii_app.settings import load_settings

    assert load_settings().provider == "gliner2"
    assert settings_module.PROVIDERS == {"gliner2", "none"}


# gap T29: GLiNER2 PII is the only model
@pytest.mark.parametrize("removed", ["openai_privacy_filter", "openai_privacy_filter+gliner2"])
def test_removed_providers_fail_at_start(monkeypatch, removed):
    monkeypatch.setenv("PII_NER_PROVIDER", removed)
    monkeypatch.setenv("PII_MODEL_PATH", "/tmp/some-model-dir")

    from pii_app.settings import load_settings

    with pytest.raises(ValueError, match="unknown PII_NER_PROVIDER"):
        load_settings()


def test_model_provider_requires_model_path(monkeypatch):
    monkeypatch.setenv("PII_NER_PROVIDER", "gliner2")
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
        from pii_app.detectors.detect import GLiNER2Detector

        GLiNER2Detector("/nonexistent/model/path")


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

    import pii_app.api.routes as api

    key = "k" * 32
    monkeypatch.setenv("PII_API_KEY", key)
    monkeypatch.setenv("PII_NER_PROVIDER", "gliner2")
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
# CLI error reporting: only settings errors are "configuration" errors, and
# scan-time exception messages are never printed.
# ---------------------------------------------------------------------------


def _run_cli(monkeypatch, capsys, path):
    import sys

    from pii_app.cli import main

    monkeypatch.setattr(sys, "argv", ["privacy-scan", str(path), "--no-ocr"])
    with pytest.raises(SystemExit) as exit_info:
        main()
    captured = capsys.readouterr()
    return exit_info.value.code, captured.out + captured.err


def test_cli_reports_bad_settings_as_configuration_error(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("PII_NER_PROVIDER", "not_a_provider")
    path = tmp_path / "example.txt"
    path.write_text("Email alex@example.com.")

    code, output = _run_cli(monkeypatch, capsys, path)

    assert code == 2
    assert output.startswith("Configuration error: unknown PII_NER_PROVIDER")


def test_cli_scan_time_value_error_is_not_echoed(monkeypatch, capsys, tmp_path):
    import pii_app.cli as cli

    marker = "SYNTHETIC-DOCUMENT-CONTENT-MARKER"

    class ExplodingDetector:
        name = "exploding/0"

        def detect(self, segment):
            raise ValueError(f"bad span near {marker}")

    monkeypatch.setenv("PII_NER_PROVIDER", "gliner2")
    monkeypatch.setenv("PII_MODEL_PATH", str(tmp_path))
    monkeypatch.setattr(cli, "build_model_detector", lambda settings: ExplodingDetector())
    path = tmp_path / "example.txt"
    path.write_text("Email alex@example.com.")

    code, output = _run_cli(monkeypatch, capsys, path)

    assert code == 2
    assert marker not in output
    assert "Configuration error" not in output
    assert output == "Scan failed; document content was not logged.\n"


def test_cli_scan_error_reports_code(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    path = tmp_path / "example.exe"
    path.write_bytes(b"MZ")

    code, output = _run_cli(monkeypatch, capsys, path)

    assert code == 2
    assert output == "Scan failed: unsupported_file_type\n"


# ---------------------------------------------------------------------------
# Regression pins for Pipeline.scan() before the scan_document refactor
# (gap T2a, eng D3 / RG1). Each protects behavior the refactor could drop.
# ---------------------------------------------------------------------------

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "scan_baseline.json"

# Synthetic inputs only. No dates: DOB-based findings depend on today's date.
GOLDEN_INPUTS = {
    "text": ("example.txt", b"Email alex@example.com. SSN 123-45-6789. Phone 555-123-4567."),
    "csv": ("example.csv", b"name,email,phone\nAlex,alex@example.com,555-123-4567\n"),
}


class StubDetector:
    name = "stub/local"

    def __init__(self, spans):
        self.spans = spans  # callable(segment) -> list[(segment_id, start, end)]

    def detect(self, segment):
        from pii_app.schema import Detection

        return [
            Detection(segment_id=sid, start=start, end=end, entity="EMAIL", detector=self.name)
            for sid, start, end in self.spans(segment)
        ]


@pytest.mark.parametrize(
    "spans",
    [
        lambda seg: [(seg.id, 0, len(seg.text) + 5)],  # end past the segment text
        lambda seg: [("other-segment", 0, 1)],  # wrong segment id
    ],
    ids=["end_out_of_range", "wrong_segment_id"],
)
def test_invalid_detector_span_fails_explicitly(spans):
    pipeline = Pipeline(model_detector=StubDetector(spans))
    with pytest.raises(ScanError) as error:
        pipeline.scan(b"Email alex@example.com.", "example.txt", ocr=False)
    assert error.value.code == "invalid_detector_span"


def test_finding_limit_fails_instead_of_truncating():
    text = "x" * 6000
    pipeline = Pipeline(
        model_detector=StubDetector(lambda seg: [(seg.id, i, i + 1) for i in range(5001)])
    )
    with pytest.raises(ScanError) as error:
        pipeline.scan(text.encode(), "example.txt", ocr=False)
    assert error.value.code == "finding_limit_exceeded"


# TODOS.md (from /review of PR #1): a dense file, one value in every short row,
# failed with finding_limit_exceeded. Stored scans now split such a document.
def _dense_document(segments: int, length: int = 2000) -> Document:
    return Document(segments=[
        Segment(id=f"s{n}", text="x" * length, method="utf8", anchor=Anchor(path=f"csv/row/{n}"))
        for n in range(1, segments + 1)])


def test_document_over_the_finding_limit_is_scanned_in_parts_when_stored():
    pipeline = Pipeline(
        model_detector=StubDetector(lambda seg: [(seg.id, i, i + 1) for i in range(2000)]))
    document = _dense_document(4)
    with pytest.raises(ScanError):
        pipeline.scan_document(document)
    found = pipeline.scan_document_split(document)
    assert len(found) == 8000
    assert {(item.segment_id, item.start) for item in found} == {
        (f"s{n}", i) for n in range(1, 5) for i in range(2000)}  # nothing dropped or doubled


def test_a_document_over_the_finding_limit_is_detected_once_not_again_in_halves():
    calls = []

    def dense(seg):
        calls.append(seg.id)
        return [(seg.id, i, i + 1) for i in range(2000)]

    found = Pipeline(model_detector=StubDetector(dense)).scan_document_split(_dense_document(4))
    assert len(found) == 8000
    assert sorted(calls) == ["s1", "s2", "s3", "s4"]  # each segment through the model once


def test_one_segment_over_the_finding_limit_still_fails():
    pipeline = Pipeline(
        model_detector=StubDetector(lambda seg: [(seg.id, i, i + 1) for i in range(5001)]))
    with pytest.raises(ScanError) as error:
        pipeline.scan_document_split(_dense_document(1, length=6000))
    assert error.value.code == "finding_limit_exceeded"


def _normalized_scan(filename: str, data: bytes) -> dict:
    result = Pipeline().scan(data, filename, ocr=False).model_dump(mode="json")
    result.pop("scan_id")
    for finding in result["findings"]:
        finding.pop("id")
    return result


def test_scan_output_matches_golden_baseline():
    expected = json.loads(GOLDEN.read_text(encoding="utf-8"))
    actual = {name: _normalized_scan(*args) for name, args in GOLDEN_INPUTS.items()}
    assert actual == expected


def test_public_api_schema_has_no_fingerprint_fields():
    from pii_app.api.routes import app

    schemas = app.openapi()["components"]["schemas"]
    assert sorted(schemas["Finding"]["properties"]) == [
        "anchor", "detector", "end", "entity", "id", "internal_label", "mappings",
        "resolved_by",  # gap T51a: derived from validation, read-only
        "review_status", "score", "score_kind", "segment_id", "start", "validation",
    ]
    assert sorted(schemas["ScanResult"]["properties"]) == [
        "coverage_complete", "detection_mode", "finding_count", "findings",
        "internal_label", "model_reference", "notice", "policy_version", "scan_id",
        "schema_version", "segment_count", "status", "warnings",
    ]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Last login from 10.63.123.155.", ["10.63.123.155"]),  # sentence end
        ("Host 10.0.0.1, then 10.0.0.2", ["10.0.0.1", "10.0.0.2"]),
        ("Version 1.2.3.4.5 is not an address", []),  # dotted run, not an IP
    ],
)
def test_ipv4_detection_at_sentence_end(text, expected):
    found = [
        text[item.start:item.end]
        for item in RuleDetector().detect(segment(text))
        if item.entity == "IP_ADDRESS"
    ]
    assert found == expected
