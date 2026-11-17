import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pii_app.detect import (
    _FORBIDDEN,
    VITERBI_BIAS_KEYS,
    OpenAIPrivacyDetector,
    RuleDetector,
    _context_limit,
    _decode_opf_spans,
    _load_viterbi_biases,
    _opf_entity_from_tag,
    _viterbi_decode,
    _viterbi_tables,
)
from pii_app.pipeline import Pipeline
from pii_app.policy import classify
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


def test_default_provider_is_openai_privacy_filter(monkeypatch):
    monkeypatch.delenv("PII_NER_PROVIDER", raising=False)
    monkeypatch.setenv("PII_MODEL_PATH", "/tmp/some-model-dir")

    import pii_app.settings as settings_module
    from pii_app.settings import load_settings

    assert load_settings().provider == "openai_privacy_filter"
    assert settings_module.PROVIDERS == {
        "openai_privacy_filter", "gliner2", "openai_privacy_filter+gliner2", "none"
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

    monkeypatch.setenv("PII_NER_PROVIDER", "openai_privacy_filter")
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


# ---------------------------------------------------------------------------
# OPF constrained Viterbi decoding: degenerate cases fail, never fall back
# ---------------------------------------------------------------------------

BIASES = {key: float(index + 1) for index, key in enumerate(VITERBI_BIAS_KEYS)}


def _write_calibration(tmp_path, biases):
    path = tmp_path / "viterbi_calibration.json"
    path.write_text(json.dumps({"operating_points": {"default": {"biases": biases}}}))
    return path


def test_opf_detector_name_records_viterbi_decoding():
    # Findings and model_reference carry this name; it must reveal the decoder.
    assert OpenAIPrivacyDetector.name == "openai_privacy_filter/local-viterbi"


def test_viterbi_calibration_loads_default_operating_point(tmp_path):
    assert _load_viterbi_biases(_write_calibration(tmp_path, BIASES)) == BIASES


def test_viterbi_calibration_missing_fails_explicitly(tmp_path):
    with pytest.raises(ScanError) as error:
        _load_viterbi_biases(tmp_path / "viterbi_calibration.json")
    assert error.value.code == "viterbi_calibration_missing"


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        json.dumps({"operating_points": {}}),
        json.dumps({"operating_points": {"default": {"biases": {}}}}),
        json.dumps({"operating_points": {"default": {"biases": {**BIASES, "extra": 0}}}}),
        json.dumps({"operating_points": {"default": {"biases": {
            **BIASES, VITERBI_BIAS_KEYS[0]: True}}}}),
        json.dumps({"operating_points": {"default": {"biases": {
            **BIASES, VITERBI_BIAS_KEYS[0]: "1.0"}}}}),
        json.dumps({"operating_points": {"default": {"biases": {
            **BIASES, VITERBI_BIAS_KEYS[0]: float("inf")}}}}),
    ],
)
def test_viterbi_calibration_invalid_fails_explicitly(tmp_path, content):
    path = tmp_path / "viterbi_calibration.json"
    path.write_text(content)
    with pytest.raises(ScanError) as error:
        _load_viterbi_biases(path)
    assert error.value.code == "viterbi_calibration_invalid"


def test_viterbi_tables_enforce_bioes_and_apply_biases():
    labels = ["O", "B-x", "I-x", "E-x", "S-x", "B-y", "I-y"]
    o, bx, ix, ex, sx, by, iy = range(len(labels))
    start, end, trans = _viterbi_tables(labels, BIASES)
    b = BIASES

    assert [start[i] == 0.0 for i in range(7)] == [True, True, False, False, True, True, False]
    assert [end[i] == 0.0 for i in range(7)] == [True, False, False, True, True, False, False]

    assert trans[o][o] == b["transition_bias_background_stay"]
    assert trans[o][bx] == b["transition_bias_background_to_start"]
    assert trans[o][sx] == b["transition_bias_background_to_start"]
    assert trans[bx][ix] == b["transition_bias_inside_to_continue"]
    assert trans[ix][ex] == b["transition_bias_inside_to_end"]
    assert trans[ex][o] == b["transition_bias_end_to_background"]
    assert trans[sx][by] == b["transition_bias_end_to_start"]

    for prev, nxt in [(o, ix), (o, ex), (bx, o), (bx, iy), (ix, by), (ex, ix), (sx, ix)]:
        assert trans[prev][nxt] == _FORBIDDEN, (labels[prev], labels[nxt])


@pytest.mark.parametrize("labels", [["B-x", "E-x"], ["O", "X-x"], ["O", "B_x"]])
def test_viterbi_tables_reject_unexpected_label_space(labels):
    with pytest.raises(ScanError) as error:
        _viterbi_tables(labels, BIASES)
    assert error.value.code == "model_label_space_unexpected"


def _zero_bias_tables(labels):
    torch = pytest.importorskip("torch")
    biases = {key: 0.0 for key in VITERBI_BIAS_KEYS}
    return torch, [torch.tensor(t) for t in _viterbi_tables(labels, biases)]


def test_viterbi_decode_replaces_invalid_argmax_path():
    labels = ["O", "B-x", "I-x", "E-x"]
    torch, tables = _zero_bias_tables(labels)
    logprobs = torch.full((3, 4), -20.0)
    logprobs[0, 0], logprobs[0, 1] = -0.1, -3.0  # O best, B-x possible
    logprobs[1, 2], logprobs[1, 0] = -0.1, -1.0  # I-x best: invalid after O
    logprobs[2, 0], logprobs[2, 3] = -0.1, -2.0  # O best, E-x possible

    assert logprobs.argmax(dim=-1).tolist() == [0, 2, 0]  # O, I-x, O: not valid BIOES
    # O,O,O scores -1.2; B,I,E scores -5.1.
    assert _viterbi_decode(logprobs, *tables) == [0, 0, 0]


def test_viterbi_decode_no_valid_path_fails_explicitly():
    torch, tables = _zero_bias_tables(["O", "B-x", "E-x"])
    logprobs = torch.full((2, 3), float("nan"))
    with pytest.raises(ScanError) as error:
        _viterbi_decode(logprobs, *tables)
    assert error.value.code == "viterbi_no_valid_path"


# ---------------------------------------------------------------------------
# Regression pins for Pipeline.scan() before the scan_document refactor
# (gap T2a, eng D3 / RG1). Each protects behavior the refactor could drop.
# ---------------------------------------------------------------------------

GOLDEN = Path(__file__).parent / "golden" / "scan_baseline.json"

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
    from pii_app.api import app

    schemas = app.openapi()["components"]["schemas"]
    assert sorted(schemas["Finding"]["properties"]) == [
        "anchor", "detector", "end", "entity", "id", "internal_label", "mappings",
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
