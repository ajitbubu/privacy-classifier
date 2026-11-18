"""Model evaluation harness (gap T21): the model corpus is what its builder says, and the
scoring counts only the model's own findings, matches entities by class, and reports a
boundary difference as overlap, not as a hit. A fake model stands in; no checkpoint."""

import importlib.util
import json
import re
from pathlib import Path

import pytest

from pii_app.pipeline import Pipeline
from pii_app.schema import Detection, Segment

EVAL = Path(__file__).parent / "eval"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"pii_eval_{name}", EVAL / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


evaluate = _load("evaluate")
GOLD = json.loads((EVAL / "model_gold.json").read_text())


class FakeModel:
    """Finds gold values in the synthetic text: names exactly, dates of birth under the
    broad PRIVATE_DATE, addresses without their last token, and one organisation as a
    PERSON (a false positive). Nothing else."""

    name = "fake-model/1"

    def detect(self, segment: Segment) -> list[Detection]:
        found = []

        def emit(value: str, entity: str):
            for match in re.finditer(re.escape(value), segment.text):
                found.append(Detection(segment_id=segment.id, start=match.start(),
                                       end=match.end(), entity=entity, detector=self.name,
                                       validation="model_candidate"))

        for items in GOLD.values():
            for entity, value in items:
                if entity == "PERSON":
                    emit(value, "PERSON")
                elif entity == "DATE_OF_BIRTH":
                    emit(value, "PRIVATE_DATE")
                elif entity == "ADDRESS":
                    emit(value.rsplit(" ", 1)[0], "ADDRESS")
        emit("Northwind Savings", "PERSON")
        return found


def _gold_count(*entities: str) -> int:
    return sum(len({v for e, v in items if e in entities}) for items in GOLD.values())


# gap T21
def test_model_corpus_matches_its_builder_and_gold():
    docs = _load("build_corpus").model_docs()
    assert {name for name, _, _ in docs} == set(GOLD)
    for name, body, items in docs:
        assert (EVAL / "model_corpus" / name).read_text(encoding="utf-8") == body
        assert sorted(map(list, items)) == GOLD[name]
        assert all(value in body for _, value in items)
    entities = {e for items in GOLD.values() for e, _ in items}
    assert {"PERSON", "ADDRESS", "DATE_OF_BIRTH", "PRIVATE_DATE", "ACCOUNT_IDENTIFIER"} <= entities
    emails = [v for items in GOLD.values() for e, v in items if e == "EMAIL"]
    assert emails and all(v.endswith("@example.com") for v in emails)


# gap T21
def test_only_the_models_findings_are_scored_by_class():
    pipeline = Pipeline(model_detector=FakeModel(), model_revision="test")
    result = evaluate.evaluate(pipeline, corpus="model_corpus", gold_file="model_gold.json",
                               detectors={FakeModel.name}, classes=evaluate.CLASSES)
    m = result["metrics"]
    assert result["model_reference"] == "fake-model/1@test"

    # Rules find every email and phone, but they are not the model: nothing counts.
    assert m["EMAIL"]["tp"] == 0 and m["EMAIL"]["fp"] == 0 and m["EMAIL"]["recall"] == 0.0

    # Every name, plus one organisation per letter as a false positive.
    assert m["PERSON"]["recall"] == 1.0
    assert m["PERSON"]["fp"] == sum(name.startswith("letter") for name in GOLD)

    # A date of birth reported as PRIVATE_DATE matches in the DATE class; the
    # appointment dates the fake misses are false negatives.
    assert m["DATE"]["tp"] == _gold_count("DATE_OF_BIRTH")
    assert m["DATE"]["fn"] == _gold_count("PRIVATE_DATE")
    assert "DATE_OF_BIRTH" not in m and "PRIVATE_DATE" not in m

    # A truncated address is not a hit, but it is an overlap.
    assert m["ADDRESS"]["tp"] == 0 and m["ADDRESS"]["recall"] == 0.0
    assert m["ADDRESS"]["overlap_recall"] == 1.0 and m["ADDRESS"]["overlap_precision"] == 1.0
    assert m["ACCOUNT"]["fn"] == _gold_count("ACCOUNT_IDENTIFIER")


# gap T21
def test_rules_only_is_refused_not_recorded_as_a_model(monkeypatch, tmp_path):
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setattr(evaluate, "MODEL_RESULTS", tmp_path / "model-results")
    monkeypatch.setattr("sys.argv", ["evaluate.py", "--provider", "--write"])
    with pytest.raises(SystemExit, match="no model to evaluate"):
        evaluate.main()
    assert not (tmp_path / "model-results").exists()


# --- Benign corpus (gap T31): documents with no personal data ----------------------------

BENIGN_GOLD = json.loads((EVAL / "benign_gold.json").read_text())


# gap T31
def test_benign_corpus_matches_its_builder_and_expects_nothing():
    docs = _load("build_corpus").benign_docs()
    assert {name for name, _ in docs} == set(BENIGN_GOLD) and len(docs) == 30
    assert all(items == [] for items in BENIGN_GOLD.values())
    for name, body in docs:
        assert (EVAL / "benign_corpus" / name).read_text(encoding="utf-8") == body
        assert "@" not in body  # an email address is the entity itself, not a look-alike


# gap T31
def test_rules_gain_no_false_positives_on_benign_documents():
    baseline = json.loads((EVAL / "benign_baseline.json").read_text())
    result = evaluate.evaluate(**evaluate.BENIGN)
    assert result["detection_mode"] == baseline["detection_mode"] == "rules_only"
    found = {entity: m["fp"] for entity, m in result["metrics"].items()}
    worse = {entity: (count, baseline["false_positives"].get(entity, 0))
             for entity, count in found.items()
             if count > baseline["false_positives"].get(entity, 0)}
    assert worse == {}
    assert result["documents_flagged"] <= baseline["documents_flagged"]
    # Everything reported on this corpus is a false positive: nothing can be a hit.
    assert all(m["tp"] == 0 and m["fn"] == 0 for m in result["metrics"].values())


class WeekdayModel:
    """Calls every "Monday" a date: one false positive in each document that has one."""

    name = "weekday-model/1"
    validation = "model_candidate"

    def detect(self, segment: Segment) -> list[Detection]:
        return [Detection(segment_id=segment.id, start=m.start(), end=m.end(),
                          entity="PRIVATE_DATE", detector=self.name, validation=self.validation)
                for m in re.finditer("Monday", segment.text)]


# gap T31
def test_documents_with_a_false_positive_are_counted():
    pipeline = Pipeline(model_detector=WeekdayModel(), model_revision="test")
    result = evaluate.evaluate(pipeline, detectors={WeekdayModel.name},
                               classes=evaluate.CLASSES, **evaluate.BENIGN)
    with_monday = sum("Monday" in (EVAL / "benign_corpus" / name).read_text()
                      for name in BENIGN_GOLD)
    assert 0 < with_monday < len(BENIGN_GOLD)
    assert result["documents_flagged"] == with_monday
    assert result["flag_rate"] == round(with_monday / len(BENIGN_GOLD), 4)
    assert result["metrics"]["DATE"]["fp"] == with_monday  # counted once per document
    assert result["metrics"]["DATE"]["fp_review"] == 0      # accepted, not for review

    # gap T32: the same false positives, reported only for review, are counted as such.
    unsure = WeekdayModel()
    unsure.validation = "model_candidate_below_threshold_needs_review"
    result = evaluate.evaluate(Pipeline(model_detector=unsure, model_revision="test"),
                               detectors={WeekdayModel.name}, classes=evaluate.CLASSES,
                               **evaluate.BENIGN)
    assert result["metrics"]["DATE"]["fp"] == result["metrics"]["DATE"]["fp_review"] == with_monday
