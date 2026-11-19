"""User-defined PII dictionary (Wave 1, gap T8 / A6). Synthetic values only."""

import time

import pytest

from pii_app.audit.normalize import normalize
from pii_app.detectors.dictionary import DictionaryError, load_dictionary
from pii_app.extract.core import extract
from pii_app.pipeline import Pipeline
from pii_app.policy.policy import classify
from pii_app.schema import ScanError


def write(tmp_path, body, name="dict.yaml"):
    path = tmp_path / name
    path.write_text(body)
    return str(path)


BASIC = """
version: 1
name: acme
entries:
  - entity: CUSTOM_EMPLOYEE_CODE
    pattern: 'EMP-\\d{6}'
    label_regex: 'employee\\s+code'
  - entity: PAYMENT_CARD
    pattern: '\\b\\d{16}\\b'
    validator: luhn
"""


def scan(detector, text: bytes):
    pipeline = Pipeline(extra_detectors=[detector])
    document = extract(text, "a.txt", ocr=False)
    texts = {s.id: s.text for s in document.segments}
    return [(f.entity, texts[f.segment_id][f.start:f.end], f.validation, f.detector)
            for f in pipeline.scan_document(document)]


def test_custom_entity_needs_its_label(tmp_path):
    detector = load_dictionary(write(tmp_path, BASIC))
    found = scan(detector, b"Employee code EMP-123456. Ticket EMP-654321.")
    custom = [f for f in found if f[0] == "CUSTOM_EMPLOYEE_CODE"]
    assert [(f[1], f[2]) for f in custom] == [("EMP-123456", "dictionary_format_and_label")]
    assert custom[0][3].startswith("dictionary/acme@")


def test_validator_filters_bad_checksums(tmp_path):
    detector = load_dictionary(write(tmp_path, BASIC))
    found = scan(detector, b"Ref 4111111111111111 and 4111111111111112")
    values = [f[1] for f in found if f[3].startswith("dictionary/")]
    assert values == ["4111111111111111"]


def test_custom_entities_are_personal_and_normalize_like_codes():
    label, mappings = classify("CUSTOM_EMPLOYEE_CODE")
    assert any(m.framework == "DPDP_INDIA" for m in mappings)
    assert normalize("CUSTOM_EMPLOYEE_CODE", "emp-123 456") == normalize(
        "CUSTOM_EMPLOYEE_CODE", "EMP123456")


@pytest.mark.parametrize(
    "body,code",
    [
        ("version: [1", "dictionary_not_yaml"),
        ("version: 1\nname: a\nentries: []\n", "dictionary_invalid"),
        ("version: 1\nname: a\nentries:\n  - {entity: MADE_UP, pattern: x}\n",
         "dictionary_invalid"),
        ("version: 1\nname: a\nentries:\n  - {entity: EMAIL, pattern: x, extra: 1}\n",
         "dictionary_invalid"),
        ("version: 1\nname: a\nentries:\n  - {entity: EMAIL, pattern: '(unclosed'}\n",
         "dictionary_pattern_invalid"),
    ],
)
def test_invalid_dictionary_fails_explicitly(tmp_path, body, code):
    with pytest.raises(DictionaryError) as error:
        load_dictionary(write(tmp_path, body))
    assert error.value.code == code


def test_missing_dictionary_file_fails(tmp_path):
    with pytest.raises(DictionaryError) as error:
        load_dictionary(str(tmp_path / "missing.yaml"))
    assert error.value.code == "dictionary_file_unreadable"


def test_slow_pattern_times_out_instead_of_hanging(tmp_path, monkeypatch):
    # The regex engine defuses many classic catastrophic patterns, so force the
    # timeout path deterministically: a tiny budget over a long input.
    import pii_app.detectors.dictionary as dictionary

    monkeypatch.setattr(dictionary, "MATCH_TIMEOUT_SECONDS", 1e-6)
    body = "version: 1\nname: a\nentries:\n  - {entity: CUSTOM_X, pattern: '(?:\\w+\\s?)*X'}\n"
    detector = load_dictionary(write(tmp_path, body))
    started = time.monotonic()
    with pytest.raises(ScanError) as error:
        scan(detector, b"word " * 50_000)
    assert error.value.code == "dictionary_timeout"
    assert time.monotonic() - started < 5


def test_errors_do_not_echo_pattern_text(tmp_path):
    body = "version: 1\nname: a\nentries:\n  - {entity: EMAIL, pattern: '(secretpattern'}\n"
    with pytest.raises(DictionaryError) as error:
        load_dictionary(write(tmp_path, body))
    assert "secretpattern" not in str(error.value) + " ".join(error.value.fields)


def test_editing_the_dictionary_changes_detector_name(tmp_path):
    first = load_dictionary(write(tmp_path, BASIC, "a.yaml")).name
    second = load_dictionary(write(tmp_path, BASIC.replace("6}", "7}"), "b.yaml")).name
    assert first != second


def test_dictionary_via_settings_reaches_the_api_and_cli(tmp_path, monkeypatch):
    from pii_app.providers import build_extra_detectors
    from pii_app.settings import load_settings

    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setenv("PII_DICTIONARY_PATH", write(tmp_path, BASIC))
    [detector] = build_extra_detectors(load_settings())
    assert detector.name.startswith("dictionary/acme@")
