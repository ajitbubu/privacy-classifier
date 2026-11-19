"""GLiNER2 label configuration (gap T23): labels, entities and score cut-offs come from
configuration; a score in the review band is reported for review, one below it is
dropped; nothing the old fixed 0.50 cut-off reported is lost. A fake model stands in."""

import pytest

from pii_app.detectors.detect import (
    DEFAULT_GLINER_LABELS,
    GLINER_LABELS,
    GLINER_SENSITIVE_LABELS,
    GLiNER2Detector,
)
from pii_app.detectors.model_labels import (
    ACCOUNT_ENTITIES,
    ACCOUNTS,
    HIGH_RISK,
    OTHER,
    UNTRAINED,
    ModelLabel,
    labels_hash,
    load_labels,
)
from pii_app.policy.policy import RESTRICTED
from pii_app.schema import Anchor, ScanError, Segment

pytest.importorskip("torch")

REVIEW = "model_candidate_below_threshold_needs_review"


def seg(text: str) -> Segment:
    return Segment(id="s1", text=text, method="test", anchor=Anchor(path="test"))


class FakeModel:
    """Returns each (label, word, score) whose score reaches the threshold it was called
    with, as the real model does."""

    def __init__(self, *hits):
        self.hits, self.asked, self.threshold = hits, None, None

    def extract_entities(self, text, labels, threshold, **kwargs):
        self.asked, self.threshold = labels, threshold
        entities = {}
        for label, word, score in self.hits:
            if score >= threshold:
                start = text.index(word)
                entities.setdefault(label, []).append(
                    {"start": start, "end": start + len(word), "text": word, "confidence": score})
        return {"entities": entities}


def detector(model, labels=None) -> GLiNER2Detector:
    made = GLiNER2Detector.__new__(GLiNER2Detector)  # no checkpoint
    made.model = model
    if labels is not None:
        made.labels = labels
    return made


def run(model, text, labels=None):
    return [(r.entity, r.validation, r.score) for r in detector(model, labels).detect(seg(text))]


# gap T23
def test_built_in_cut_offs_follow_risk_and_training():
    by_label = {item.label: item for item in DEFAULT_GLINER_LABELS}
    assert set(by_label) == set(GLINER_LABELS) | set(GLINER_SENSITIVE_LABELS)
    for item in DEFAULT_GLINER_LABELS:
        cut = (item.threshold, item.review_threshold)
        if not item.trained:
            assert item.label in GLINER_SENSITIVE_LABELS and cut == UNTRAINED
        else:
            assert cut == (ACCOUNTS if item.entity in ACCOUNT_ENTITIES  # gap T32
                           else HIGH_RISK if item.entity in RESTRICTED else OTHER)
        assert item.description is None  # the model was trained on bare labels
    assert (by_label["passport_number"].threshold, by_label["person"].threshold) == (0.40, 0.55)
    # gap T32: accounts have no review band; only the plain date label is review-only.
    account = by_label["account_number"]
    assert (account.threshold, account.review_threshold) == (0.50, 0.50)
    assert {item.label for item in DEFAULT_GLINER_LABELS if item.review_only} == {"date"}
    # Nothing the old fixed cut-off (0.50) reported is dropped.
    assert all(item.review_threshold <= 0.50 for item in DEFAULT_GLINER_LABELS)


# gap T23
def test_a_score_is_reported_marked_for_review_or_dropped():
    model = FakeModel(("person", "Asha", 0.60), ("person", "Ravi", 0.40), ("person", "Omar", 0.30),
                      ("passport_number", "K1234567", 0.30), ("passport_number", "Z7654321", 0.20),
                      ("religion", "Buddhist", 0.55), ("religion", "Jain", 0.45))
    found = run(model, "Asha Ravi Omar K1234567 Z7654321 Buddhist Jain")

    assert model.threshold == 0.25  # asked down to the lowest review cut-off
    assert isinstance(model.asked, list)  # no descriptions: bare labels, as before
    assert sorted(found) == sorted([
        ("PERSON", "model_candidate", 0.60),
        ("PERSON", REVIEW, 0.40),                 # 0.35 <= score < 0.55
        ("PASSPORT", REVIEW, 0.30),               # high risk: 0.25 <= score < 0.40
        ("RELIGIOUS_BELIEF", "model_candidate_label_outside_training_set", 0.55),
    ])  # dropped: Omar 0.30 < 0.35, Z7654321 0.20 < 0.25, Jain 0.45 < 0.50 (no band)


# gap T23
def test_a_label_file_replaces_the_built_in_labels(tmp_path):
    path = tmp_path / "labels.yaml"
    path.write_text(
        "version: 1\nlabels:\n"
        "  - {label: employee_name, entity: PERSON, threshold: 0.8, review_threshold: 0.6,\n"
        "     description: 'Full name of a member of staff'}\n"
        "  - {label: tax_id, entity: TAX_ID, threshold: 0.5, review_threshold: 0.5}\n")
    labels = load_labels(str(path))
    model = FakeModel(("employee_name", "Asha", 0.70), ("tax_id", "AB12345", 0.90))

    assert sorted(run(model, "Asha AB12345", labels)) == [
        ("PERSON", REVIEW, 0.70), ("TAX_ID", "model_candidate", 0.90)]
    assert model.asked == {"employee_name": {"description": "Full name of a member of staff"},
                           "tax_id": {}}
    assert model.threshold == 0.5


# gap T23
def test_a_label_the_configuration_does_not_have_fails_the_scan():
    labels = (ModelLabel(label="person", entity="PERSON", threshold=0.5, review_threshold=0.5),)
    with pytest.raises(ScanError, match="model_output_contract_changed"):
        run(FakeModel(("tax_id", "AB12345", 0.9)), "AB12345", labels)


# gap T23
@pytest.mark.parametrize("body", [
    "version: 1\nlabels: []\n",
    "version: 2\nlabels: [{label: person, entity: PERSON, threshold: 0.5, review_threshold: 0.5}]\n",
    "version: 1\nlabels: [{label: person, entity: NOT_AN_ENTITY, threshold: 0.5, review_threshold: 0.5}]\n",
    "version: 1\nlabels: [{label: person, entity: PERSON, threshold: 0.3, review_threshold: 0.5}]\n",
    "version: 1\nlabels: [{label: person, entity: PERSON, threshold: 1.5, review_threshold: 0.5}]\n",
    "version: 1\nlabels: [{label: person, entity: PERSON, threshold: 0.5, review_threshold: 0.5},"
    " {label: person, entity: PERSON, threshold: 0.5, review_threshold: 0.5}]\n",
    "version: 1\nlabels: [{label: person, entity: PERSON, threshold: 0.5, review_threshold: 0.5,"
    " extra: 1}]\n",
])
def test_an_invalid_label_file_fails_explicitly(tmp_path, body):
    path = tmp_path / "labels.yaml"
    path.write_text(body)
    with pytest.raises(ScanError, match="model_labels_invalid"):
        load_labels(str(path))


# gap T23
def test_unreadable_or_malformed_label_files_fail_explicitly(tmp_path):
    with pytest.raises(ScanError, match="model_labels_file_unreadable"):
        load_labels(str(tmp_path / "missing.yaml"))
    bad = tmp_path / "bad.yaml"
    bad.write_text("labels: [unclosed")
    with pytest.raises(ScanError, match="model_labels_not_yaml"):
        load_labels(str(bad))


# gap T23
def test_the_label_configuration_is_part_of_the_detector_name(tmp_path, monkeypatch):
    changed = (ModelLabel(label="person", entity="PERSON", threshold=0.5, review_threshold=0.5),)
    assert labels_hash(changed) != labels_hash(DEFAULT_GLINER_LABELS)
    assert labels_hash(DEFAULT_GLINER_LABELS) == labels_hash(DEFAULT_GLINER_LABELS)

    # Through the provider factory: the configured file reaches the detector.
    from pii_app import providers
    from pii_app.settings import load_settings

    path = tmp_path / "labels.yaml"
    path.write_text("version: 1\nlabels:\n"
                    "  - {label: person, entity: PERSON, threshold: 0.5, review_threshold: 0.5}\n")
    seen = {}
    monkeypatch.setattr(providers, "GLiNER2Detector",
                        lambda model_path, **kwargs: seen.update(kwargs) or "detector")
    monkeypatch.setenv("PII_NER_PROVIDER", "gliner2")
    monkeypatch.setenv("PII_MODEL_PATH", str(tmp_path))
    monkeypatch.setenv("PII_GLINER2_LABELS_PATH", str(path))
    monkeypatch.delenv("PII_MODEL_MANIFEST", raising=False)
    assert providers.build_model_detector(load_settings()) == "detector"
    assert seen["labels"] == changed
