"""Adapters side by side (gap T80c): each adapter measured as evaluate.py, calibrate.py and the
release gate measure it; the median seed and the proposed adoption rule. A fake model stands
in; no checkpoint."""

import json
import re

import pytest

from pii_app.eval import compare, evaluate
from pii_app.eval.calibrate import benign_documents, model_findings
from pii_app.eval.spans import GOLD_SPANS, load_gold
from pii_app.pipeline import Pipeline
from pii_app.schema import Detection, Segment

GOLD = json.loads((evaluate.HERE / "gold" / "model" / "gold.json").read_text())


class FakeModel:
    """Names exactly, scored, and one organisation per letter as a PERSON."""

    name = "fake-model/1"

    def detect(self, segment: Segment) -> list[Detection]:
        found = []
        values = {v for items in GOLD.values() for e, v in items if e == "PERSON"}
        for value in sorted(values) + ["Northwind Savings"]:
            for match in re.finditer(re.escape(value), segment.text):
                found.append(Detection(segment_id=segment.id, start=match.start(),
                                       end=match.end(), entity="PERSON", detector=self.name,
                                       score=0.9, validation="model_candidate"))
        return found


# gap T80c: the same numbers the three tools give one by one
def test_an_adapter_is_measured_as_evaluate_calibrate_and_the_gate_measure_it():
    model = FakeModel()
    m = compare.measure_detector("artifacts/fake/final", model, "test")
    alone = Pipeline(model_detector=model, model_revision="test")
    alone.detectors = [model]
    found = evaluate.evaluate(alone, detectors={model.name}, classes=evaluate.CLASSES,
                              parts=evaluate.PARTS, **evaluate.MODEL)
    assert (m.tp, m.fp, m.fn) == tuple(sum(x[k] for x in found["metrics"].values())
                                       for k in ("tp", "fp", "fn"))
    assert m.fp == sum(name.startswith("letter") for name in GOLD)
    scored = model_findings(model, load_gold(GOLD_SPANS) + benign_documents())
    assert (m.calibration_right, m.calibration_total) == (sum(r for *_, r in scored), len(scored))
    assert m.model_reference == "fake-model/1@test"
    assert "precision_all_min" in m.gates and m.regressions == []  # no release to regress from

    before = {"gates": {name: {"value": 0.0 if name in {"family_gap_max"} else 1.0}
                        for name in m.gates}, "benign_false_positives": 0}
    worse = compare.measure_detector("artifacts/fake/final", model, "test", release=before)
    assert any(r.startswith("precision_all_min") for r in worse.regressions)


def _m(name: str, tp: int = 330, fp: int = 0, fn: int = 0, right: int = 500,
       failing: tuple[str, ...] = (), regressed: tuple[str, ...] = ()) -> compare.Measured:
    gates = {"precision_all_min": {"value": 0.99, "limit": 0.98, "passed": True},
             "family_gap_max": {"value": 0.0, "limit": 0.05, "passed": True}}
    for gate in failing:
        gates[gate] = {"value": 0.5, "limit": 0.98, "passed": False}
    return compare.Measured(f"artifacts/{name}/final", "ref", tp, fp, fn, 0, right, 550, gates,
                            list(regressed))


# gap T80c: the median seed, by tp - fp - fn then calibration, never the best
def test_the_median_seed_is_the_middle_one():
    seeds = [_m("a", fp=12), _m("b", fn=3, right=511), _m("c", fp=1, fn=1)]
    assert compare.label(compare.median_seed(seeds).adapter) == "b"
    assert compare.label(compare.median_seed(seeds[:2]).adapter) == "a"  # even: the lower
    assert compare.label("artifacts/gliner2-lora-6s2/final") == "gliner2-lora-6s2"
    assert compare.label("artifacts/gliner2-lora-9s1/best") == "gliner2-lora-9s1"  # gap T83a
    assert compare.label("adapters/gliner2-lora-6") == "gliner2-lora-6"


# gap T80c: the adoption rule proposed in the training plan
def test_the_proposed_adoption_rule():
    release = _m("release", fn=3, right=511)
    good = [_m("a", fp=1, fn=1, right=515), _m("b", fn=2, right=520), _m("c", right=530)]
    assert compare.verdict(good, release) == []

    one_fails = [*good[:2], _m("c", fp=12, failing=("precision_all_min",))]
    assert compare.verdict(one_fails, release) == ["c fails precision_all_min"]
    assert compare.verdict(good[:2], release) == ["2 seed(s), the rule asks for 3"]
    regressed = [good[0], _m("b", fn=2, right=520, regressed=("family_gap_max: 0.00 -> 0.02",)),
                 good[2]]
    assert compare.verdict(regressed, release) == [
        "median seed regressed: family_gap_max: 0.00 -> 0.02"]
    weaker = [_m("a", fn=5), _m("b", fn=4, right=530), _m("c", fn=4, right=520)]
    assert compare.verdict(weaker, release) == ["median seed's model alone 326 < release 327"]
    assert "no --release" in compare.verdict(good, None)[0]
    text = compare.report({"lora-x": one_fails}, release)
    assert "fail: precision_all_min 0.500" in text and "does not meet" in text


# gap T80c
def test_bad_arguments_are_refused(tmp_path, capsys):
    with pytest.raises(SystemExit):
        compare.main(["no-equals-sign"])
    with pytest.raises(SystemExit, match="no adapter directory"):
        compare.main([f"x={tmp_path / 'missing'}"])
