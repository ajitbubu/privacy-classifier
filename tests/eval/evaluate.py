"""Score the detectors on the synthetic corpus: per-entity precision/recall.

    .venv/bin/python tests/eval/evaluate.py            # print metrics
    .venv/bin/python tests/eval/evaluate.py --write    # record new baseline

Matching is by (document, entity, normalized value), so spacing variants and
duplicate detections count once. Rules-only unless a model detector is passed:
model metrics need a provisioned checkpoint and must be recorded separately.
"""

import json
import sys
import time
from collections import Counter
from pathlib import Path

from pii_app.extract import extract
from pii_app.normalize import normalize
from pii_app.pipeline import Pipeline

HERE = Path(__file__).parent
BASELINE = HERE / "baseline.json"


def evaluate(pipeline: Pipeline | None = None) -> dict:
    pipeline = pipeline or Pipeline()
    gold = json.loads((HERE / "gold.json").read_text())
    tp, fp, fn = Counter(), Counter(), Counter()
    chars, started = 0, time.perf_counter()

    for name, items in sorted(gold.items()):
        data = (HERE / "corpus" / name).read_bytes()
        document = extract(data, name, ocr=False)
        chars += sum(len(segment.text) for segment in document.segments)
        texts = {segment.id: segment.text for segment in document.segments}
        predicted = {
            (item.entity, normalize(item.entity, texts[item.segment_id][item.start:item.end]))
            for item in pipeline.scan_document(document)
        }
        expected = {(entity, normalize(entity, value)) for entity, value in items}
        for entity, _ in predicted & expected:
            tp[entity] += 1
        for entity, _ in predicted - expected:
            fp[entity] += 1
        for entity, _ in expected - predicted:
            fn[entity] += 1

    elapsed = time.perf_counter() - started
    entities = sorted(set(tp) | set(fp) | set(fn))
    metrics = {}
    for entity in entities:
        precision = tp[entity] / (tp[entity] + fp[entity]) if tp[entity] + fp[entity] else 0.0
        recall = tp[entity] / (tp[entity] + fn[entity]) if tp[entity] + fn[entity] else 0.0
        metrics[entity] = {
            "tp": tp[entity], "fp": fp[entity], "fn": fn[entity],
            "precision": round(precision, 4), "recall": round(recall, 4),
        }
    return {
        "metrics": metrics,
        "documents": len(gold),
        "chars": chars,
        "seconds": round(elapsed, 3),
        "detection_mode": "rules_plus_model" if pipeline.model_reference else "rules_only",
    }


def main():
    result = evaluate()
    print(f"{'entity':16} {'prec':>6} {'recall':>6} {'tp':>4} {'fp':>4} {'fn':>4}")
    for entity, m in result["metrics"].items():
        print(f"{entity:16} {m['precision']:6.2f} {m['recall']:6.2f} "
              f"{m['tp']:4} {m['fp']:4} {m['fn']:4}")
    rate = result["chars"] / result["seconds"] if result["seconds"] else 0
    print(f"{result['documents']} docs, {result['chars']} chars, {result['seconds']}s "
          f"({rate:,.0f} chars/s, {result['detection_mode']})")
    if "--write" in sys.argv:
        BASELINE.write_text(json.dumps(
            {"detection_mode": result["detection_mode"], "metrics": result["metrics"]},
            indent=1, sort_keys=True) + "\n")
        print(f"baseline written to {BASELINE.name}")


if __name__ == "__main__":
    main()
