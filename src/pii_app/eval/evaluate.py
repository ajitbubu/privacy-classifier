"""Score the detectors on a synthetic corpus: per-entity precision/recall.

    .venv/bin/python -m pii_app.eval.evaluate            # rules, rules corpus: print metrics
    .venv/bin/python -m pii_app.eval.evaluate --write    # record new rules baseline

    # gap T21: the configured model on the model corpus (names, addresses, dates, accounts)
    PII_NER_PROVIDER=gliner2 PII_MODEL_PATH=... \\
        .venv/bin/python -m pii_app.eval.evaluate --provider [--write]

    # gap T31: documents with no personal data; everything reported is a false positive
    .venv/bin/python -m pii_app.eval.evaluate --benign [--write]              # the rules

    # gap T28b: the gates in config/eval_gates.yaml, whole pipeline; exits 1 when one fails
    .venv/bin/python -m pii_app.eval.evaluate --gates                         # the rules
    ... PII_NER_PROVIDER=gliner2 ... evaluate.py --provider --gates         # rules + model
    ... PII_NER_PROVIDER=gliner2 ... evaluate.py --provider --benign [--write]  # the model

Matching is by (document, entity, normalized value), so spacing variants and
duplicate detections count once. In --provider mode only the model's own findings
are scored (the rules still run but are not counted), entities are compared in
CLASSES, and an "overlap" figure also counts a value that contains or is contained in
a gold value (a boundary difference). --write records data/gold/model/results/<provider>.json.

Data (gap T35b): data/gold/rules (the rules corpus and its baseline), data/gold/model (the model
corpus and recorded results), data/benign (no personal data, and its baseline); the gates are in
config/eval_gates.yaml. A tool for the repository checkout: an installed package has no data/.
"""

import json
import re
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from pii_app.audit.normalize import normalize
from pii_app.extract.core import extract
from pii_app.pipeline import Pipeline

ROOT = Path(__file__).resolve().parents[3]  # the repository (src/pii_app/eval/ -> root)
HERE = ROOT / "data"
BASELINE = HERE / "gold" / "rules" / "baseline.json"
BENIGN_BASELINE = HERE / "benign" / "baseline.json"
BENIGN: dict[str, Any] = {"corpus": "benign/corpus", "gold_file": "benign/gold.json"}
MODEL_RESULTS = HERE / "gold" / "model" / "results"

# One thing has several labels: a date of birth may come back as DATE_OF_BIRTH or as the
# broader PRIVATE_DATE, an account as BANK_ACCOUNT or ACCOUNT_IDENTIFIER. Compare by class.
CLASSES = {
    "DATE_OF_BIRTH": "DATE", "PRIVATE_DATE": "DATE",
    "ACCOUNT_IDENTIFIER": "ACCOUNT", "BANK_ACCOUNT": "ACCOUNT",
    # gap T76: the model's broad licence label on a driving licence is right at its own level
    # (a broad label is never mapped to a subtype without evidence; the rules add that)
    "LICENSE_NUMBER": "LICENSE", "DRIVERS_LICENSE": "LICENSE",
    # gap T77: the model's national ID label on an SSN or an Indian ID is right at its level
    "GOVERNMENT_ID": "NATIONAL_ID", "US_SSN": "NATIONAL_ID", "IN_AADHAAR": "NATIONAL_ID",
    "IN_UAN": "NATIONAL_ID", "IN_ABHA": "NATIONAL_ID", "IN_CKYC": "NATIONAL_ID",
}
# gap T28b: the corpus labels a whole name and a whole address. A part of one, found
# inside the labelled value, is neither a hit nor a false positive.
PARTS = {"FIRST_NAME": "PERSON", "MIDDLE_NAME": "PERSON", "LAST_NAME": "PERSON",
         "LOCATION": "ADDRESS", "POSTAL_CODE": "ADDRESS"}
# gap T36: the keyword detector reports that a category is mentioned ("Religion",
# "Diagnosed"), for review. In a document whose gold has a value of that category, the
# mention is neither a hit nor a false positive. Entity -> other entities of its category.
MENTIONS: dict[str, tuple[str, ...]] = {"HEALTH_DATA": ("MEDICAL_CONDITION", "MEDICATION")}
GATES = ROOT / "config" / "eval_gates.yaml"
MODEL: dict[str, Any] = {"corpus": "gold/model/corpus", "gold_file": "gold/model/gold.json"}


def _squash(value: str) -> str:
    """For "is this part inside that value": the entities normalize case, spaces and (gap T109:
    a ZIP+4 postcode, its hyphen dropped, inside an address that keeps it) punctuation
    differently, so letters and digits alone are compared."""
    return "".join(ch for ch in value if ch.isalnum()).casefold()


def _ratio(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator else 0.0


def evaluate(
    pipeline: Pipeline | None = None,
    *,
    corpus: str = "gold/rules/corpus",
    gold_file: str = "gold/rules/gold.json",
    detectors: set[str] | None = None,
    classes: dict[str, str] | None = None,
    parts: dict[str, str] | None = None,
    mentions: dict[str, tuple[str, ...]] | None = None,
) -> dict[str, Any]:
    """detectors: score only findings from these detector names (None: all).
    classes: entity -> class used for matching (None: the entity itself).
    parts: entity -> the entity it is a part of (see PARTS).
    mentions: set (see MENTIONS) to leave keyword-only findings of a category the gold has
    out of the count; None counts them as any other finding."""
    pipeline = pipeline or Pipeline()
    classes, parts = classes or {}, parts or {}
    family_counts: dict[str, Counter[str]] = {}
    flagged_accepted = 0
    gold = json.loads((HERE / gold_file).read_text())
    tp: Counter[str] = Counter()
    fp: Counter[str] = Counter()
    fn: Counter[str] = Counter()
    fp_review: Counter[str] = Counter()
    near_pred: Counter[str] = Counter()
    near_gold: Counter[str] = Counter()  # predictions / gold values that overlap
    chars, flagged, started = 0, 0, time.perf_counter()

    for name, items in sorted(gold.items()):
        data = (HERE / corpus / name).read_bytes()
        document = extract(data, name, ocr=False)
        chars += sum(len(segment.text) for segment in document.segments)
        texts = {segment.id: segment.text for segment in document.segments}
        predicted, accepted, values = set(), set(), set()
        for item in pipeline.scan_document(document):
            if detectors is None or item.detector in detectors:
                key = (classes.get(item.entity, item.entity),
                       normalize(item.entity, texts[item.segment_id][item.start:item.end]))
                predicted.add(key)
                if "needs_review" not in item.validation:
                    accepted.add(key)
                if not item.validation.startswith("keyword_only"):
                    values.add(key)
        expected = {(classes.get(entity, entity), normalize(entity, value))
                    for entity, value in items}
        predicted = {key for key in predicted
                     if not (key not in expected and key[0] in parts
                             and any(e == parts[key[0]]
                                     and _squash(key[1]) in _squash(g)
                                     for e, g in expected))}
        if mentions is not None:
            categories = {entity for entity, _ in expected}
            predicted = {key for key in predicted
                         if key in expected or key in values
                         or not categories & {key[0], *mentions.get(key[0], ())}}
        family = family_counts.setdefault(re.sub(r"\d*\.\w+$", "", name), Counter())
        family.update(tp=len(predicted & expected), fp=len(predicted - expected),
                      fn=len(expected - predicted))
        flagged_accepted += bool((predicted - expected) & accepted)
        for entity, _ in predicted & expected:
            tp[entity] += 1
        for key in predicted - expected:
            fp[key[0]] += 1
            fp_review[key[0]] += key not in accepted  # gap T32: only ever for review
        flagged += bool(predicted - expected)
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
            "fp_review": fp_review[entity],
            "overlap_found": near_gold[entity],
            "precision": _ratio(tp[entity], tp[entity] + fp[entity]),
            "recall": _ratio(tp[entity], tp[entity] + fn[entity]),
            "overlap_precision": _ratio(near_pred[entity], tp[entity] + fp[entity]),
            "overlap_recall": _ratio(near_gold[entity], tp[entity] + fn[entity]),
        }
    return {
        "metrics": metrics,
        "documents": len(gold),
        # gap T31: documents with at least one false positive.
        "documents_flagged": flagged,
        "flag_rate": _ratio(flagged, len(gold)),
        "documents_flagged_accepted": flagged_accepted,
        # gap T28b: F1 per document family (file name without its number).
        "family_f1": {name: _ratio(2 * c["tp"], 2 * c["tp"] + c["fp"] + c["fn"])
                      for name, c in sorted(family_counts.items())},
        "chars": chars,
        "seconds": round(elapsed, 3),
        "detection_mode": "rules_plus_model" if pipeline.model_reference else "rules_only",
        "model_reference": pipeline.model_reference,
    }


def evaluate_configured_model(benign: bool = False) -> tuple[str, dict[str, Any]]:
    """gap T21: (provider, result) for the model PII_NER_PROVIDER selects, scored on the
    model corpus (or the benign one) by its own findings only. Rules-only is refused:
    there is no model to measure, and its numbers must never be recorded as a model's."""
    from pii_app.providers import build_model_detector
    from pii_app.settings import load_settings

    settings = load_settings()
    detector = build_model_detector(settings)
    if detector is None:
        raise SystemExit("PII_NER_PROVIDER=none: no model to evaluate; set "
                         "PII_NER_PROVIDER and PII_MODEL_PATH")
    # The combined provider's findings keep each model's own name.
    names = {d.name for d in getattr(detector, "detectors", (detector,))}
    from pii_app.providers import build_adjudicator, build_verifier

    # gap T28d: with PII_VERIFIER_PATH set, review-band findings go through the verifier.
    pipeline = Pipeline(model_detector=detector, model_revision=settings.model_revision,
                        verifier=build_verifier(settings),
                        adjudicator=build_adjudicator(settings))
    # The model alone: beside the rules, the merge step (gap T24) would drop the model's
    # finding wherever a rule finding wins, and the model would be scored for that.
    pipeline.detectors = [detector]
    result = evaluate(pipeline, detectors=names, classes=CLASSES, parts=PARTS,
                      **(BENIGN if benign else MODEL))
    return settings.provider, result


def check_gates(found: dict[str, Any], benign: dict[str, Any],
                gates: dict[str, Any]) -> list[tuple[str, float | None, float, bool]]:
    """gap T28b: (gate, measured value, limit, passed) for each gate. `found` is the
    result on the model corpus, `benign` on the benign corpus, both from the whole
    pipeline. A value that cannot be measured fails."""
    from pii_app.policy.policy import RESTRICTED

    high_risk = {CLASSES.get(entity, entity) for entity in RESTRICTED}
    metrics = found["metrics"]
    gold = sum(m["tp"] + m["fn"] for entity, m in metrics.items() if entity in high_risk)
    recall = _ratio(sum(m["overlap_found"] for entity, m in metrics.items()
                        if entity in high_risk), gold) if gold else None
    reported = sum(m["tp"] + m["fp"] for m in metrics.values())
    precision = _ratio(sum(m["tp"] for m in metrics.values()), reported) if reported else None
    scores = list(found["family_f1"].values())
    gap = round(max(scores) - min(scores), 4) if scores else None
    checks = [
        ("recall_high_risk_min", recall, gates["recall_high_risk_min"], "min"),
        ("precision_all_min", precision, gates["precision_all_min"], "min"),
        ("benign_doc_flag_rate_max", benign["flag_rate"], gates["benign_doc_flag_rate_max"], "max"),
        ("per_source_f1_max_gap", gap, gates["per_source_f1_max_gap"], "max"),
    ]
    return [(name, value, limit,
             value is not None and (value >= limit if kind == "min" else value <= limit))
            for name, value, limit, kind in checks]


def gate_inputs(pipeline: Pipeline) -> tuple[dict[str, Any], dict[str, Any]]:
    """The whole pipeline's results on the model corpus and the benign corpus, as the gates
    score them."""
    found = evaluate(pipeline, classes=CLASSES, parts=PARTS, mentions=MENTIONS, **MODEL)
    benign = evaluate(pipeline, classes=CLASSES, parts=PARTS, mentions=MENTIONS, **BENIGN)
    return found, benign


def run_gates(pipeline: Pipeline) -> bool:
    """Print each gate for this pipeline; True when all pass."""
    import yaml

    gates = yaml.safe_load(GATES.read_text())
    found, benign = gate_inputs(pipeline)
    results = check_gates(found, benign, gates)
    print(f"gates for {pipeline.model_reference or 'rules only'} "
          f"(model corpus {found['documents']} docs, benign corpus {benign['documents']} docs)")
    for name, value, limit, passed in results:
        shown = "not measured" if value is None else f"{value:.2f}"
        print(f"  {'PASS' if passed else 'FAIL'}  {name:26} {shown:>12}   limit {limit:.2f}")
    print(f"  benign documents with an accepted finding: {benign['documents_flagged_accepted']} "
          f"of {benign['documents']}; with any finding: {benign['documents_flagged']}")
    return all(passed for *_, passed in results)


def model_pipeline(refusal: str) -> Pipeline:
    """The whole pipeline (rules and the configured model, with the verifier and adjudicator
    when set: gap T28d); SystemExit(refusal) when no model is configured."""
    from pii_app.providers import build_adjudicator, build_model_detector, build_verifier
    from pii_app.settings import load_settings

    settings = load_settings()
    detector = build_model_detector(settings)
    if detector is None:
        raise SystemExit(refusal)
    return Pipeline(model_detector=detector, model_revision=settings.model_revision,
                    verifier=build_verifier(settings), adjudicator=build_adjudicator(settings))


def main() -> None:
    if "--gates" in sys.argv:
        pipeline = Pipeline()
        if "--provider" in sys.argv:
            pipeline = model_pipeline("PII_NER_PROVIDER=none: leave out --provider to gate the rules")
        raise SystemExit(0 if run_gates(pipeline) else 1)
    benign = "--benign" in sys.argv
    if "--provider" in sys.argv:
        provider, result = evaluate_configured_model(benign)
    else:
        provider, result = None, evaluate(parts=PARTS, **(BENIGN if benign else {}))
    print(f"{'entity':16} {'prec':>6} {'recall':>6} {'~prec':>6} {'~recall':>7} "
          f"{'tp':>4} {'fp':>4} {'fn':>4} {'fp for review':>14}")
    for entity, m in result["metrics"].items():
        print(f"{entity:16} {m['precision']:6.2f} {m['recall']:6.2f} "
              f"{m['overlap_precision']:6.2f} {m['overlap_recall']:7.2f} "
              f"{m['tp']:4} {m['fp']:4} {m['fn']:4} {m['fp_review']:14}")
    rate = result["chars"] / result["seconds"] if result["seconds"] else 0
    print(f"{result['documents']} docs, {result['chars']} chars, {result['seconds']}s "
          f"({rate:,.0f} chars/s, {result['model_reference'] or result['detection_mode']})")
    print("~ = overlap: the value contains, or is contained in, a gold value")
    if benign:
        print(f"documents with a false positive: {result['documents_flagged']} of "
              f"{result['documents']} ({result['flag_rate']:.0%})")
    if "--write" not in sys.argv:
        return
    if provider is None and benign:
        BENIGN_BASELINE.write_text(json.dumps(
            {"detection_mode": result["detection_mode"],
             "documents_flagged": result["documents_flagged"],
             "false_positives": {e: m["fp"] for e, m in result["metrics"].items()}},
            indent=1, sort_keys=True) + "\n")
        print(f"benign baseline written to {BENIGN_BASELINE.name}")
    elif provider is None:
        BASELINE.write_text(json.dumps(
            {"detection_mode": result["detection_mode"], "metrics": result["metrics"]},
            indent=1, sort_keys=True) + "\n")
        print(f"baseline written to {BASELINE.name}")
    else:
        MODEL_RESULTS.mkdir(exist_ok=True)
        out = MODEL_RESULTS / f"{provider}{'-benign' if benign else ''}.json"
        out.write_text(json.dumps({**result, "provider": provider,
                                   "recorded": date.today().isoformat()},
                                  indent=1, sort_keys=True) + "\n")
        print(f"model results written to {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
