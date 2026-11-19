"""The Broad level (docs/eval/broad-level.md): defined and measured, not offered.
Synthetic values only."""

import importlib.util
from pathlib import Path

import pytest
from test_india_ids import valid_aadhaar

from pii_app.detectors.detect import BROAD_ONLY, RuleDetector
from pii_app.pipeline import Pipeline
from pii_app.schema import Anchor, Document, Segment
from pii_app.worker import has_evidence

AADHAAR = valid_aadhaar()


def found(text, broad):
    segment = Segment(id="s", text=text, method="t", anchor=Anchor(path=""))
    return [(d.entity, text[d.start:d.end], d.validation)
            for d in RuleDetector(broad=broad).detect(segment)
            if d.entity in ("IN_AADHAAR", "JP_MY_NUMBER")]


def test_balanced_does_not_report_an_unlabelled_number_and_broad_does():
    text = f"ref {AADHAAR} shipped"
    assert found(text, broad=False) == []
    assert ("IN_AADHAAR", AADHAAR, BROAD_ONLY) in found(text, broad=True)


def test_broad_changes_nothing_for_a_labelled_number_or_a_failed_checksum():
    labelled = f"Aadhaar {AADHAAR}"
    assert [f for f in found(labelled, broad=True) if f[0] == "IN_AADHAAR"] == found(
        labelled, broad=False)
    wrong = AADHAAR[:-1] + ("1" if AADHAAR[-1] != "1" else "2")
    assert [f for f in found(f"ref {wrong}", broad=True) if f[0] == "IN_AADHAAR"] == []


def test_a_broad_only_finding_is_never_evidence():
    assert not has_evidence(BROAD_ONLY)  # Strict would drop it


def test_only_a_pipeline_asked_for_broad_uses_it():
    document = Document(segments=[Segment(id="s1", text=f"ref {AADHAAR}", method="t",
                                          anchor=Anchor(path="text"))])
    pipeline = Pipeline()
    assert pipeline.scan_document(document) == []
    broad = pipeline.with_broad_rules()
    assert {item.validation for item in broad.scan_document(document)} == {BROAD_ONLY}
    assert pipeline.scan_document(document) == []  # the original is unchanged


def test_the_api_does_not_accept_broad():
    """Not offered until its benefit is measured (docs/eval/broad-level.md)."""
    from pydantic import ValidationError

    from pii_app.api.routes import ScanConfig

    with pytest.raises(ValidationError):
        ScanConfig(pack="GDPR", mode="broad")


def test_the_recorded_measurement_still_holds():
    """The figures in docs/eval/broad-level.md, section 2."""
    spec = importlib.util.spec_from_file_location(
        "pii_eval_broad", Path(__file__).parent / "eval" / "broad.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    result = module.corpus()
    assert result["balanced"] == {"tp": 330, "fp": 0, "fn": 0}
    assert result["broad"] == {"tp": 330, "fp": 17, "fn": 0}
    assert {entity: row["broad"]["fp"] for entity, row in result["changed"].items()} == {
        "IN_AADHAAR": 3, "JP_MY_NUMBER": 9, "UK_NHS_NUMBER": 5}
