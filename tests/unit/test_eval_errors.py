"""The error report (gap T80a) lists exactly the errors evaluate.py counts, values as shapes.
A fake model stands in; no checkpoint."""

import json
import re
from collections import Counter
from pathlib import Path

import pytest

from pii_app.eval import errors as err
from pii_app.eval import evaluate
from pii_app.pipeline import Pipeline
from pii_app.schema import Detection, Segment

DATA = Path(__file__).resolve().parents[2] / "data"
GOLD = json.loads((DATA / "gold" / "model" / "gold.json").read_text())


class FakeModel:
    """Names exactly, dates of birth as PRIVATE_DATE, addresses cut short, the bank of every
    letter as a BANK_ACCOUNT and every card security code as a SECRET."""

    name = "fake-model/1"

    def detect(self, segment: Segment) -> list[Detection]:
        found = []

        def emit(value: str, entity: str, score: float = 0.9):
            for match in re.finditer(re.escape(value), segment.text):
                found.append(Detection(segment_id=segment.id, start=match.start(),
                                       end=match.end(), entity=entity, detector=self.name,
                                       score=score, validation="model_candidate"))

        for items in GOLD.values():
            for entity, value in items:
                if entity == "PERSON":
                    emit(value, "PERSON")
                elif entity == "DATE_OF_BIRTH":
                    emit(value, "PRIVATE_DATE")
                elif entity == "ADDRESS":
                    emit(value.rsplit(" ", 1)[0], "ADDRESS")
                elif entity == "CARD_SECURITY_CODE":
                    emit(value, "SECRET", 1.0)
        emit("Northwind Savings", "BANK_ACCOUNT", 0.97)
        return found


def _model_alone() -> Pipeline:
    model = FakeModel()
    pipeline = Pipeline(model_detector=model, model_revision="test")
    pipeline.detectors = [model]
    return pipeline


def _counts(found: list[err.Error]) -> tuple[Counter[str], Counter[str]]:
    return (Counter(e.cls for e in found if e.kind == "fp"),
            Counter(e.cls for e in found if e.kind == "fn"))


def _metric_counts(result: dict) -> tuple[Counter[str], Counter[str]]:
    metrics = result["metrics"]
    return (Counter({c: m["fp"] for c, m in metrics.items() if m["fp"]}),
            Counter({c: m["fn"] for c, m in metrics.items() if m["fn"]}))


# gap T80a
@pytest.mark.parametrize("data", [evaluate.MODEL, evaluate.BENIGN])
def test_the_model_alone_has_the_errors_evaluate_counts(data):
    kwargs = dict(data, detectors={FakeModel.name}, classes=evaluate.CLASSES,
                  parts=evaluate.PARTS)
    found = err.errors(_model_alone(), **kwargs)
    assert found
    assert _counts(found) == _metric_counts(evaluate.evaluate(_model_alone(), **kwargs))


# gap T80a: the whole pipeline as the gates score it, rules and mentions included
@pytest.mark.parametrize("data", [evaluate.MODEL, evaluate.BENIGN])
def test_the_whole_pipeline_has_the_errors_the_gates_count(data):
    pipeline = Pipeline(model_detector=FakeModel(), model_revision="test")
    kwargs = dict(data, classes=evaluate.CLASSES, parts=evaluate.PARTS,
                  mentions=evaluate.MENTIONS)
    found = err.errors(pipeline, **kwargs)
    result = evaluate.evaluate(pipeline, **kwargs)
    assert _counts(found) == _metric_counts(result)
    assert len({e.document for e in found if e.kind == "fp"}) == result["documents_flagged"]


# gap T80a
def test_a_miss_says_what_it_was_found_as_and_a_template_shows_as_a_block():
    found = err.errors(_model_alone(), **evaluate.MODEL, detectors={FakeModel.name},
                       classes=evaluate.CLASSES, parts=evaluate.PARTS)
    codes = [e for e in found if e.kind == "fn" and e.entity == "CARD_SECURITY_CODE"]
    assert codes and all(e.found_as == ("SECRET",) for e in codes)
    letters = sum(name.startswith("letter") for name in GOLD)
    bank = [e for e in found if e.kind == "fp" and e.entity == "BANK_ACCOUNT"]
    assert len(bank) == letters and {e.score for e in bank} == {0.97}
    assert ("fp", "ACCOUNT", "BANK_ACCOUNT", letters, {"letter": letters}) in err.repeated(found)


# gap T80a: never a value, only its shape
def test_the_report_shows_shapes_not_values():
    found = err.errors(_model_alone(), **evaluate.MODEL, detectors={FakeModel.name},
                       classes=evaluate.CLASSES, parts=evaluate.PARTS)
    text = err.report("model corpus", found, len(GOLD))
    assert "Northwind" not in text and "XXXXXXXXX XXXXXXX" in text
    for items in GOLD.values():
        for entity, value in items:
            if len(value) > 3 and re.search(r"[A-Za-z0-9]{4}", value):
                assert value not in text, entity
    assert "in more than one document:" in text


# gap T80a
def test_model_only_without_a_model_is_refused(monkeypatch):
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    with pytest.raises(SystemExit, match="no model"):
        err.main(["--model-only"])
