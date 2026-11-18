"""Score the detectors on a synthetic corpus: per-entity precision/recall.

    .venv/bin/python tests/eval/evaluate.py            # rules, rules corpus: print metrics
    .venv/bin/python tests/eval/evaluate.py --write    # record new rules baseline

    # gap T21: the configured model on the model corpus (names, addresses, dates, accounts)
    PII_NER_PROVIDER=openai_privacy_filter PII_MODEL_PATH=... \\
        .venv/bin/python tests/eval/evaluate.py --provider [--write]

Matching is by (document, entity, normalized value), so spacing variants and
duplicate detections count once. In --provider mode only the model's own findings
are scored (the rules still run but are not counted), entities are compared in
CLASSES, and an "overlap" figure also counts a value that contains or is contained in
a gold value (a boundary difference). --write records model-results/<provider>.json.
"""

import json
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

from pii_app.extract import extract
from pii_app.normalize import normalize
from pii_app.pipeline import Pipeline

HERE = Path(__file__).parent
BASELINE = HERE / "baseline.json"
MODEL_RESULTS = HERE / "model-results"

# The models name the same thing differently: OPF says PRIVATE_DATE and ACCOUNT_IDENTIFIER
# where GLiNER2 may say DATE_OF_BIRTH or BANK_ACCOUNT. Compare them as one class.
CLASSES = {
    "DATE_OF_BIRTH": "DATE", "PRIVATE_DATE": "DATE",
    "ACCOUNT_IDENTIFIER": "ACCOUNT", "BANK_ACCOUNT": "ACCOUNT",
}


def _ratio(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator else 0.0


def evaluate(
    pipeline: Pipeline | None = None,
    *,
    corpus: str = "corpus",
    gold_file: str = "gold.json",
    detectors: set[str] | None = None,
    classes: dict[str, str] | None = None,
) -> dict:
    """detectors: score only findings from these detector names (None: all).
    classes: entity -> class used for matching (None: the entity itself)."""
    pipeline = pipeline or Pipeline()
    classes = classes or {}
    gold = json.loads((HERE / gold_file).read_text())
    tp, fp, fn = Counter(), Counter(), Counter()
    near_pred, near_gold = Counter(), Counter()  # predictions / gold values that overlap
    chars, started = 0, time.perf_counter()

    for name, items in sorted(gold.items()):
        data = (HERE / corpus / name).read_bytes()
        document = extract(data, name, ocr=False)
        chars += sum(len(segment.text) for segment in document.segments)
        texts = {segment.id: segment.text for segment in document.segments}
        predicted = {
            (classes.get(item.entity, item.entity),
             normalize(item.entity, texts[item.segment_id][item.start:item.end]))
            for item in pipeline.scan_document(document)
            if detectors is None or item.detector in detectors
        }
        expected = {(classes.get(entity, entity), normalize(entity, value))
                    for entity, value in items}
        for entity, _ in predicted & expected:
            tp[entity] += 1
        for entity, _ in predicted - expected:
            fp[entity] += 1
        for entity, _ in expected - predicted:
            fn[entity] += 1
        for entity, value in predicted:
            near_pred[entity] += any(e == entity and (value in g or g in value)
                                     for e, g in expected)
        for entity, value in expected:
            near_gold[entity] += any(e == entity and (value in p or p in value)
                                     for e, p in predicted)

    elapsed = time.perf_counter() - started
    entities = sorted(set(tp) | set(fp) | set(fn))
    metrics = {}
    for entity in entities:
        metrics[entity] = {
            "tp": tp[entity], "fp": fp[entity], "fn": fn[entity],
            "precision": _ratio(tp[entity], tp[entity] + fp[entity]),
            "recall": _ratio(tp[entity], tp[entity] + fn[entity]),
            "overlap_precision": _ratio(near_pred[entity], tp[entity] + fp[entity]),
            "overlap_recall": _ratio(near_gold[entity], tp[entity] + fn[entity]),
        }
    return {
        "metrics": metrics,
        "documents": len(gold),
        "chars": chars,
        "seconds": round(elapsed, 3),
        "detection_mode": "rules_plus_model" if pipeline.model_reference else "rules_only",
        "model_reference": pipeline.model_reference,
    }


def evaluate_configured_model() -> tuple[str, dict]:
    """gap T21: (provider, result) for the model PII_NER_PROVIDER selects, scored on the
    model corpus by its own findings only. Rules-only is refused: there is no model to
    measure, and its numbers must never be recorded as a model's."""
    from pii_app.providers import build_model_detector
    from pii_app.settings import load_settings

    settings = load_settings()
    detector = build_model_detector(settings)
    if detector is None:
        raise SystemExit("PII_NER_PROVIDER=none: no model to evaluate; set "
                         "PII_NER_PROVIDER and PII_MODEL_PATH")
    # The combined provider's findings keep each model's own name.
    names = {d.name for d in getattr(detector, "detectors", (detector,))}
    pipeline = Pipeline(model_detector=detector, model_revision=settings.model_revision)
    # The model alone: beside the rules, the merge step (gap T24) would drop the model's
    # finding wherever a rule finding wins, and the model would be scored for that.
    pipeline.detectors = [detector]
    result = evaluate(pipeline, corpus="model_corpus", gold_file="model_gold.json",
                      detectors=names, classes=CLASSES)
    return settings.provider, result


def main():
    if "--provider" in sys.argv:
        provider, result = evaluate_configured_model()
    else:
        provider, result = None, evaluate()
    print(f"{'entity':16} {'prec':>6} {'recall':>6} {'~prec':>6} {'~recall':>7} "
          f"{'tp':>4} {'fp':>4} {'fn':>4}")
    for entity, m in result["metrics"].items():
        print(f"{entity:16} {m['precision']:6.2f} {m['recall']:6.2f} "
              f"{m['overlap_precision']:6.2f} {m['overlap_recall']:7.2f} "
              f"{m['tp']:4} {m['fp']:4} {m['fn']:4}")
    rate = result["chars"] / result["seconds"] if result["seconds"] else 0
    print(f"{result['documents']} docs, {result['chars']} chars, {result['seconds']}s "
          f"({rate:,.0f} chars/s, {result['model_reference'] or result['detection_mode']})")
    print("~ = overlap: the value contains, or is contained in, a gold value")
    if "--write" not in sys.argv:
        return
    if provider is None:
        BASELINE.write_text(json.dumps(
            {"detection_mode": result["detection_mode"], "metrics": result["metrics"]},
            indent=1, sort_keys=True) + "\n")
        print(f"baseline written to {BASELINE.name}")
    else:
        MODEL_RESULTS.mkdir(exist_ok=True)
        out = MODEL_RESULTS / f"{provider}.json"
        out.write_text(json.dumps({**result, "provider": provider,
                                   "recorded": date.today().isoformat()},
                                  indent=1, sort_keys=True) + "\n")
        print(f"model results written to {out.relative_to(HERE)}")


if __name__ == "__main__":
    main()
