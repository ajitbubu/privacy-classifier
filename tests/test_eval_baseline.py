"""Detection quality gate on the synthetic corpus (Wave 0, gap T7 / gate G0).

Fails if any entity's precision or recall drops below the recorded baseline,
or if an entity disappears. Rebuild the corpus and re-record the baseline only
deliberately (see tests/eval/evaluate.py). The corpus is synthetic and written
for these rules, so these numbers are a regression floor, not a measure of
accuracy on real documents.
"""

import importlib.util
import json
from pathlib import Path

EVAL = Path(__file__).parent / "eval"


def _evaluate():
    spec = importlib.util.spec_from_file_location("pii_eval", EVAL / "evaluate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.evaluate()


def test_detection_does_not_regress_below_baseline():
    baseline = json.loads((EVAL / "baseline.json").read_text())
    result = _evaluate()
    assert result["detection_mode"] == baseline["detection_mode"]
    regressions = {
        entity: (expected, result["metrics"].get(entity))
        for entity, expected in baseline["metrics"].items()
        if entity not in result["metrics"]
        or result["metrics"][entity]["precision"] < expected["precision"]
        or result["metrics"][entity]["recall"] < expected["recall"]
    }
    assert regressions == {}


def test_corpus_has_no_real_looking_domains():
    gold = json.loads((EVAL / "gold.json").read_text())
    emails = [v for items in gold.values() for e, v in items if e == "EMAIL"]
    assert emails and all(v.endswith("@example.com") for v in emails)
