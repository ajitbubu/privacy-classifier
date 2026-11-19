"""Measure the Broad level against Balanced (TODOS.md: "Broad" confidence level).

    .venv/bin/python tests/eval/broad.py

Broad also reports a number that passes an identifier's checksum when no label
says what it is. Two measurements, rules only:

  1. Chance: of random numbers of each length, with no label, how many does
     Broad report? This is what any unlabelled number (an order id, a phone
     number, a row id) costs. It is a property of the checksums, not of a corpus.
  2. The synthetic corpus: what Broad adds to Balanced there. The corpus was
     written for the rules (its true identifiers are all labelled), so it can
     show the cost of Broad but not its benefit.

Rules only. A model-backed measurement needs a provisioned checkpoint.
"""

import importlib.util
import json
import random
from collections import Counter
from pathlib import Path

from pii_app.detectors.detect import BROAD_ONLY, RuleDetector
from pii_app.pipeline import Pipeline
from pii_app.schema import Anchor, Segment

HERE = Path(__file__).parent
SAMPLES = 20_000


def chance(length: int, rng: random.Random) -> dict:
    """Random `length`-digit numbers, one per line, after a word that is no label."""
    detector = RuleDetector(broad=True)
    flagged, entities = 0, Counter()
    for start in range(0, SAMPLES, 500):
        numbers = [str(rng.randint(1, 9)) + "".join(str(rng.randint(0, 9)) for _ in range(length - 1))
                   for _ in range(min(500, SAMPLES - start))]
        text = "\n".join(f"ref {number}" for number in numbers)
        segment = Segment(id="s", text=text, method="eval", anchor=Anchor(path="eval"))
        hit = {}
        for item in detector.detect(segment):
            if item.validation == BROAD_ONLY:
                hit.setdefault(text.count("\n", 0, item.start), set()).add(item.entity)
        flagged += len(hit)
        for found in hit.values():
            entities.update(found)
    return {"length": length, "samples": SAMPLES, "flagged": flagged,
            "rate": round(flagged / SAMPLES, 4), "as": dict(sorted(entities.items()))}


def corpus() -> dict:
    spec = importlib.util.spec_from_file_location("pii_eval", HERE / "evaluate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    balanced = module.evaluate(Pipeline())["metrics"]
    broad = module.evaluate(Pipeline().with_broad_rules())["metrics"]
    rows = {}
    for entity in sorted(set(balanced) | set(broad)):
        a = balanced.get(entity, {"tp": 0, "fp": 0, "fn": 0})
        b = broad.get(entity, {"tp": 0, "fp": 0, "fn": 0})
        if (a["tp"], a["fp"], a["fn"]) != (b["tp"], b["fp"], b["fn"]):
            rows[entity] = {"balanced": a, "broad": b}

    def total(metrics, key):
        return sum(m[key] for m in metrics.values())

    return {"changed": rows,
            "balanced": {k: total(balanced, k) for k in ("tp", "fp", "fn")},
            "broad": {k: total(broad, k) for k in ("tp", "fp", "fn")}}


def measure() -> dict:
    rng = random.Random(20261115)
    return {"chance": [chance(length, rng) for length in range(8, 17)], "corpus": corpus()}


if __name__ == "__main__":
    print(json.dumps(measure(), indent=1))
