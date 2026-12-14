"""Score calibration per data type (gap T52c; engine plan R-DET-6): precision in score bands
and the lowest threshold that reaches a target precision, from the model's own detections on
the span gold and the benign corpus. Hand-computed; a fake model stands in."""

import json
from types import SimpleNamespace

import pytest

from pii_app.eval.calibrate import RECORD, benign_documents, calibrate, model_findings, run
from pii_app.pipeline import Pipeline
from pii_app.schema import Detection


def test_bands_and_the_suggested_threshold_by_hand():
    found = ([("EMAIL", 0.95, True)] * 5 + [("EMAIL", 0.45, False)] * 5
             + [("PHONE", 0.92, True)] * 3)  # too few for a suggestion
    report = calibrate(found, target=0.9, floor=0.25)
    email = report["EMAIL"]
    assert (email["findings"], email["right"]) == (10, 5)
    assert email["bands"] == [{"from": 0.4, "to": 0.5, "findings": 5, "precision": 0.0},
                              {"from": 0.9, "to": 1.0, "findings": 5, "precision": 1.0}]
    assert email["suggested_threshold"] == 0.5  # first step with only the right ones above
    assert report["PHONE"]["suggested_threshold"] is None
    # Never below what the model is asked for.
    assert calibrate([("X", 0.9, True)] * 5, floor=0.35)["X"]["suggested_threshold"] == 0.35


class FakeModel:
    name = "fake-model/1"
    labels = (SimpleNamespace(label="email", entity="EMAIL", threshold=0.55, review_threshold=0.35),)

    def detect(self, segment):
        text = segment.text
        hits = [("asha@example.org", "EMAIL", 0.9), ("Asha", "FIRST_NAME", 0.8),
                ("Order 12", "EMAIL", 0.4)]
        return [Detection(segment_id=segment.id, start=text.index(word),
                          end=text.index(word) + len(word), entity=entity, detector=self.name,
                          score=score) for word, entity, score in hits if word in text]


def test_the_models_own_detections_are_scored():
    gold = [{"doc_id": "a", "source_type": "t", "text": "Asha Rao asha@example.org Order 12",
             "spans": [{"start": 0, "end": 8, "label": "PERSON"},
                       {"start": 9, "end": 25, "label": "EMAIL"}]}]
    found = model_findings(FakeModel(), gold)
    # FIRST_NAME inside the PERSON is a part (not counted); "Order 12" is wrong.
    assert sorted(found) == [("EMAIL", 0.4, False), ("EMAIL", 0.9, True)]
    report = run(Pipeline(model_detector=FakeModel(), model_revision="r1"), gold, 0.9)
    assert report["model_reference"] == "fake-model/1@r1"
    assert report["documents"] == 1 + len(benign_documents())
    assert report["by_label"]["EMAIL"]["configured"] == [
        {"label": "email", "threshold": 0.55, "review_threshold": 0.35}]
    assert "asha" not in json.dumps(report)


def test_benign_documents_hold_no_gold():
    documents = benign_documents()
    assert len(documents) >= 30 and all(d["spans"] == [] for d in documents)


@pytest.mark.skipif(not RECORD.exists(), reason="no calibration recorded")
def test_the_recorded_calibration_is_counts_only():
    record = json.loads(RECORD.read_text())
    assert record["by_label"] and record["target_precision"] == 0.9
    for entry in record["by_label"].values():
        assert set(entry) == {"findings", "right", "bands", "suggested_threshold", "configured"}


class TaxIdModel:
    name = "fake-model/1"

    def detect(self, segment):
        return [Detection(segment_id=segment.id, start=0, end=11, entity="TAX_ID",
                          detector=self.name, score=0.9)]


# gap T81 (training plan decision 3, option A): a tax ID on an SSN is right; on another national ID it is not
def test_a_tax_id_on_an_ssn_is_right_one_way_only():
    def doc(label):
        return {"doc_id": label, "source_type": "t", "text": "123-45-6789 x",
                "spans": [{"start": 0, "end": 11, "label": label}]}

    assert model_findings(TaxIdModel(), [doc("US_SSN")]) == [("TAX_ID", 0.9, True)]
    assert model_findings(TaxIdModel(), [doc("IN_PAN")]) == [("TAX_ID", 0.9, True)]
    assert model_findings(TaxIdModel(), [doc("IN_AADHAAR")]) == [("TAX_ID", 0.9, False)]
    assert model_findings(TaxIdModel(), [doc("GOVERNMENT_ID")]) == [("TAX_ID", 0.9, False)]


class NationalIdModel:
    name = "fake-model/1"

    def detect(self, segment):
        return [Detection(segment_id=segment.id, start=0, end=11, entity="GOVERNMENT_ID",
                          detector=self.name, score=0.9)]


# gap T109 (the user, 2026-12-03): the broad national ID on a country's national identity or
# health number is right; on a tax ID or a GSTIN it stays wrong, and a tax ID on one stays wrong
@pytest.mark.parametrize("label, right", [
    ("UK_NATIONAL_INSURANCE_NUMBER", True), ("UK_NHS_NUMBER", True), ("SG_NRIC", True),
    ("MY_NRIC", True), ("CA_SIN", True), ("TH_NATIONAL_ID", True), ("BR_CPF", True),
    ("CA_HEALTH_CARD", True), ("TAX_ID", False), ("IN_GSTIN", False)])
def test_a_national_id_on_a_countrys_number_is_right_one_way_only(label, right):
    doc = {"doc_id": label, "source_type": "t", "text": "AB123456C x",
           "spans": [{"start": 0, "end": 11, "label": label}]}
    assert model_findings(NationalIdModel(), [doc]) == [("NATIONAL_ID", 0.9, right)]  # its class
    if label == "SG_NRIC":
        assert model_findings(TaxIdModel(), [doc]) == [("TAX_ID", 0.9, False)]
