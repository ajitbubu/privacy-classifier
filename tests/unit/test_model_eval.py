"""Model evaluation harness (gap T21): the model corpus is what its builder says, and the
scoring counts only the model's own findings, matches entities by class, and reports a
boundary difference as overlap, not as a hit. A fake model stands in; no checkpoint."""

import importlib
import json
import re
from pathlib import Path

import pytest

from pii_app.pipeline import Pipeline
from pii_app.schema import Detection, Segment

DATA = Path(__file__).resolve().parents[2] / "data"  # gap T35b


def _load(name: str):
    return importlib.import_module(f"pii_app.eval.{name}")


evaluate = _load("evaluate")
GOLD = json.loads((DATA / "gold" / "model" / "gold.json").read_text())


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
        assert (DATA / "gold" / "model" / "corpus" / name).read_text(encoding="utf-8") == body
        assert sorted(map(list, items)) == GOLD[name]
        assert all(value in body for _, value in items)
    entities = {e for items in GOLD.values() for e, _ in items}
    assert {"PERSON", "ADDRESS", "DATE_OF_BIRTH", "PRIVATE_DATE", "ACCOUNT_IDENTIFIER"} <= entities
    emails = [v for items in GOLD.values() for e, v in items if e == "EMAIL"]
    assert emails and all(v.endswith("@example.com") for v in emails)


# gap T21
def test_only_the_models_findings_are_scored_by_class():
    pipeline = Pipeline(model_detector=FakeModel(), model_revision="test")
    result = evaluate.evaluate(pipeline, **evaluate.MODEL,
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
    # Account numbers and IBANs are one class.
    assert m["ACCOUNT"]["fn"] == _gold_count("ACCOUNT_IDENTIFIER", "BANK_ACCOUNT")


# gap T21
def test_rules_only_is_refused_not_recorded_as_a_model(monkeypatch, tmp_path):
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setattr(evaluate, "MODEL_RESULTS", tmp_path / "model-results")
    monkeypatch.setattr("sys.argv", ["evaluate.py", "--provider", "--write"])
    with pytest.raises(SystemExit, match="no model to evaluate"):
        evaluate.main()
    assert not (tmp_path / "model-results").exists()


# gap T34
def test_model_corpus_covers_the_labels_beyond_names_addresses_dates_and_accounts():
    families = {re.sub(r"\d+\.txt$", "", name) for name in GOLD}
    assert families == {"intake", "letter", "chat", "identity", "payment", "access", "health",
                        "case", "card"}  # gap T109: licences as OCR reads them
    assert len(GOLD) == 60
    entities = {e for items in GOLD.values() for e, _ in items}
    assert entities >= {
        "FIRST_NAME", "LAST_NAME", "NATIONAL_ORIGIN", "LOCATION", "GOVERNMENT_ID", "PASSPORT",
        "DRIVERS_LICENSE", "TAX_ID", "PAYMENT_CARD", "CARD_EXPIRY", "CARD_SECURITY_CODE",
        "BANK_ACCOUNT", "ROUTING_NUMBER", "USERNAME", "SECRET", "IP_ADDRESS", "GENDER", "AGE",
        "RELIGIOUS_BELIEF", "RACIAL_ETHNIC_ORIGIN", "MEDICAL_CONDITION", "MEDICATION",
        "TRADE_UNION_MEMBERSHIP", "VETERAN_STATUS", "POLITICAL_OPINION",
        "SEX_LIFE_OR_ORIENTATION", "CITIZENSHIP_IMMIGRATION_STATUS", "CRIMINAL_RECORD", "ALIAS"}
    # Documentation address ranges and a test-style key only; cards pass Luhn.
    for items in GOLD.values():
        for entity, value in items:
            if entity == "IP_ADDRESS":
                assert value.startswith("203.0.113.")
            if entity == "PAYMENT_CARD":
                digits = [int(c) for c in value.replace(" ", "")][::-1]
                assert sum(d if i % 2 == 0 else (d * 2 - 9 if d > 4 else d * 2)
                           for i, d in enumerate(digits)) % 10 == 0


# --- Benign corpus (gap T31): documents with no personal data ----------------------------

BENIGN_GOLD = json.loads((DATA / "benign" / "gold.json").read_text())


# gap T31
def test_benign_corpus_matches_its_builder_and_expects_nothing():
    docs = _load("build_corpus").benign_docs()
    assert {name for name, _ in docs} == set(BENIGN_GOLD) and len(docs) == 30
    assert all(items == [] for items in BENIGN_GOLD.values())
    for name, body in docs:
        assert (DATA / "benign" / "corpus" / name).read_text(encoding="utf-8") == body
        assert "@" not in body  # an email address is the entity itself, not a look-alike


# gap T31
def test_rules_gain_no_false_positives_on_benign_documents():
    baseline = json.loads((DATA / "benign" / "baseline.json").read_text())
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
    with_monday = sum("Monday" in (DATA / "benign" / "corpus" / name).read_text()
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


# --- Gates (gap T28b) ----------------------------------------------------------------------

def _metric(tp=0, fp=0, fn=0, overlap_found=None):
    return {"tp": tp, "fp": fp, "fn": fn,
            "overlap_found": tp if overlap_found is None else overlap_found}


GATE_LIMITS = {"recall_high_risk_min": 0.95, "precision_all_min": 0.85,
               "benign_doc_flag_rate_max": 0.10, "per_source_f1_max_gap": 0.05}


# gap T28b
def test_each_gate_passes_or_fails_on_its_own_number():
    good = {"metrics": {"ACCOUNT": _metric(tp=19, fn=1, overlap_found=20),  # high risk
                        "PERSON": _metric(tp=40, fp=5)},
            "family_f1": {"chat": 0.97, "letter": 0.93}}
    passed = {name: (value, ok) for name, value, _, ok in
              evaluate.check_gates(good, {"flag_rate": 0.10}, GATE_LIMITS)}
    assert passed == {"recall_high_risk_min": (1.0, True),         # counts boundary differences
                      "precision_all_min": (round(59 / 64, 4), True),  # exact, every entity
                      "benign_doc_flag_rate_max": (0.10, True),
                      "per_source_f1_max_gap": (0.04, True)}

    bad = {"metrics": {"ACCOUNT": _metric(tp=18, fn=2), "PERSON": _metric(tp=10, fp=10)},
           "family_f1": {"chat": 0.97, "letter": 0.80}}
    failed = {name: ok for name, _, _, ok in
              evaluate.check_gates(bad, {"flag_rate": 0.11}, GATE_LIMITS)}
    assert failed == dict.fromkeys(GATE_LIMITS, False)

    # No high-risk value in the gold, nothing reported: not measured is not a pass.
    empty = {"metrics": {"PERSON": _metric(fn=3)}, "family_f1": {}}
    unknown = {name: (value, ok) for name, value, _, ok in
               evaluate.check_gates(empty, {"flag_rate": 0.0}, GATE_LIMITS)}
    assert unknown["recall_high_risk_min"] == (None, False)
    assert unknown["precision_all_min"] == (None, False)
    assert unknown["per_source_f1_max_gap"] == (None, False)


class PartsModel:
    """Finds every labelled name, its first name again as a part, and one stray first name."""

    name = "parts-model/1"

    def detect(self, segment: Segment) -> list[Detection]:
        found = []
        for items in GOLD.values():
            for entity, value in items:
                if entity == "PERSON":
                    for match in re.finditer(re.escape(value), segment.text):
                        first = match.start() + len(value.split()[0])
                        found += [
                            Detection(segment_id=segment.id, start=match.start(), end=match.end(),
                                      entity="PERSON", detector=self.name),
                            Detection(segment_id=segment.id, start=match.start(), end=first,
                                      entity="FIRST_NAME", detector=self.name)]
        found += [Detection(segment_id=segment.id, start=m.start(), end=m.end(),
                            entity="FIRST_NAME", detector=self.name)
                  for m in re.finditer("Northwind", segment.text)]
        return found


# gap T28b
def test_a_part_of_a_labelled_value_is_not_a_false_positive():
    pipeline = Pipeline(model_detector=PartsModel(), model_revision="test")
    result = evaluate.evaluate(pipeline, detectors={PartsModel.name}, classes=evaluate.CLASSES,
                               parts=evaluate.PARTS, **evaluate.MODEL)
    letters = sum(name.startswith("letter") for name in GOLD)
    assert result["metrics"]["PERSON"]["fp"] == 0 and result["metrics"]["PERSON"]["recall"] == 1.0
    assert result["metrics"]["FIRST_NAME"] == {**result["metrics"]["FIRST_NAME"],
                                               "tp": 0, "fp": letters}  # only the stray ones
    assert set(result["family_f1"]) >= {"chat", "intake", "letter"}

    # Without the parts map every first name counts against the model, as before.
    plain = evaluate.evaluate(pipeline, detectors={PartsModel.name}, classes=evaluate.CLASSES,
                              **evaluate.MODEL)
    assert plain["metrics"]["FIRST_NAME"]["fp"] > letters


# gap T109: a ZIP+4 postcode inside a labelled address is a part, though its normalized value
# drops the hyphen the address keeps
def test_a_zip_plus_four_inside_an_address_is_a_part():
    class ZipModel:
        name = "zip-model/1"

        def detect(self, segment: Segment) -> list[Detection]:
            return [Detection(segment_id=segment.id, start=m.start(), end=m.end(), score=0.9,
                              entity="POSTAL_CODE", detector=self.name)
                    for m in re.finditer(r"\b\d{5}-\d{4}\b", segment.text)]

    pipeline = Pipeline(model_detector=ZipModel(), model_revision="test")
    result = evaluate.evaluate(pipeline, detectors={ZipModel.name}, classes=evaluate.CLASSES,
                               parts=evaluate.PARTS, **evaluate.MODEL)
    assert "POSTAL_CODE" not in result["metrics"] or result["metrics"]["POSTAL_CODE"]["fp"] == 0
    assert evaluate._squash("62773-4704") in evaluate._squash("633 Lake View Road, IL 62773-4704")


# gap T36
def test_a_keyword_mention_of_a_labelled_category_is_not_a_false_positive():
    rules = Pipeline()
    options = {"classes": evaluate.CLASSES, "parts": evaluate.PARTS}
    plain = evaluate.evaluate(rules, **options, **evaluate.MODEL)["metrics"]
    gated = evaluate.evaluate(rules, **options, mentions=evaluate.MENTIONS, **evaluate.MODEL)["metrics"]
    # "Religion" and "Diagnosed" beside a labelled religion and condition: no longer counted.
    assert plain["RELIGIOUS_BELIEF"]["fp"] == 5 and plain["HEALTH_DATA"]["fp"] == 10
    assert gated["RELIGIOUS_BELIEF"]["fp"] == 0 and "HEALTH_DATA" not in gated
    # A keyword-only finding that is exactly the labelled value stays a hit; a miss stays a miss.
    assert gated["RELIGIOUS_BELIEF"]["tp"] == plain["RELIGIOUS_BELIEF"]["tp"] == 5
    assert gated["MEDICAL_CONDITION"]["tp"] == plain["MEDICAL_CONDITION"]["tp"] > 0
    assert gated["POLITICAL_OPINION"]["fn"] == plain["POLITICAL_OPINION"]["fn"] == 5
    # Entities the keyword detector does not report are scored the same.
    for entity in ("PERSON", "TAX_ID", "PAYMENT_CARD", "EMAIL"):
        assert gated[entity] == plain[entity]


# gap T36: on documents with no person, a keyword mention is still a false positive.
def test_keyword_mentions_still_count_on_benign_documents():
    class Keyword:
        name = "keyword/1"

        def detect(self, segment: Segment) -> list[Detection]:
            return [Detection(segment_id=segment.id, start=m.start(), end=m.end(),
                              entity="HEALTH_DATA", detector=self.name,
                              validation="keyword_only_requires_linkage_review")
                    for m in re.finditer("Monday", segment.text)]

    pipeline = Pipeline(model_detector=Keyword(), model_revision="test")
    results = [evaluate.evaluate(pipeline, detectors={Keyword.name}, mentions=mentions,
                                 **evaluate.BENIGN) for mentions in (None, evaluate.MENTIONS)]
    assert results[0]["metrics"]["HEALTH_DATA"]["fp"] == results[1]["metrics"]["HEALTH_DATA"]["fp"] > 0
    assert results[0]["documents_flagged"] == results[1]["documents_flagged"] > 0


# gap T36
def test_gold_values_stop_at_the_value_not_its_label_or_article():
    taxes = offences = 0
    for name, items in GOLD.items():
        text = (DATA / "gold" / "model" / "corpus" / name).read_text(encoding="utf-8")
        for entity, value in items:
            if entity == "TAX_ID":
                taxes += 1
                assert re.fullmatch(r"\d{2}-\d{7}", value) and f"Tax ID: TIN {value}\n" in text
            if entity == "CRIMINAL_RECORD":
                offences += 1
                assert value[0].isdigit() and f"Criminal record: a {value}." in text
    assert taxes == offences == 5


# gap T28b
def test_the_gates_command_fails_when_a_gate_fails(monkeypatch, capsys):
    # The rules alone miss what only the model finds (names, addresses): the recall gate fails.
    # gap T67: the US SSN rule needs a label now, so no benign document is flagged by the rules.
    monkeypatch.setattr("sys.argv", ["evaluate.py", "--gates"])
    with pytest.raises(SystemExit) as stopped:
        evaluate.main()
    printed = capsys.readouterr().out
    assert stopped.value.code == 1
    assert "FAIL  recall_high_risk_min" in printed and "PASS  benign_doc_flag_rate_max" in printed
    assert "limit 0.10" in printed
    assert "recall_high_risk_min" in printed and "per_source_f1_max_gap" in printed

    # The limits come from the file.
    import yaml
    held = yaml.safe_load(evaluate.GATES.read_text())
    assert {name: held[name] for name in GATE_LIMITS} == GATE_LIMITS
    # gap T66: the release gate's settings sit beside the limits
    assert (held["release_regression_tolerance"], held["release_limits_enforced_from"]) == (0.01, None)
    monkeypatch.setattr(evaluate, "run_gates", lambda pipeline: True)
    with pytest.raises(SystemExit) as stopped:
        evaluate.main()
    assert stopped.value.code == 0


# gap T76: a broad label and its subtype are one class when scoring (as accounts and dates),
# never one label in what a scan reports
def test_the_broad_licence_label_and_a_driving_licence_are_one_class():
    assert evaluate.CLASSES["LICENSE_NUMBER"] == evaluate.CLASSES["DRIVERS_LICENSE"] == "LICENSE"
    from pii_app.detectors.detect import GLINER_LABELS

    # the model's broad licence label stays broad in a scan's findings (CLAUDE.md)
    assert GLINER_LABELS["license_number"] == "LICENSE_NUMBER"
