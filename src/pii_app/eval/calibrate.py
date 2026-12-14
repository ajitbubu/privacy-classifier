"""How the model's scores relate to being right, per data type (gap T52c; engine plan R-DET-6;
CLAUDE.md: scores are uncalibrated unless calibration is measured):

    PII_NER_PROVIDER=gliner2 PII_MODEL_PATH=... python -m pii_app.eval.calibrate [--target 0.9]
        [--gold data/gold/spans/gold.jsonl] [--write]

Every detection the model itself returns (its detector alone: no merge with the rules, no
resolution, so a value the rules also find still counts) on the span gold (eval/spans.py) and
on the benign corpus (data/benign/corpus: no personal data, so every detection there is wrong)
is scored right when it overlaps a gold span of its class (evaluate.CLASSES), as the partial
span score counts it. The model is asked down to the lowest review threshold, so nothing below
that is seen and no threshold below it is suggested.
Per data type: precision in score bands of 0.1, and the lowest threshold (in steps of 0.05) at
which the findings scored at or above it reach the target precision, given at least
MIN_FINDINGS of them; otherwise none is suggested. The configured cut-offs are shown beside it.

A measurement, never a change: thresholds stay as configured (detectors/model_labels.py,
PII_GLINER2_LABELS_PATH) until someone changes them. The corpora are small and synthetic, so a
suggestion is a starting point for review. --write records docs/eval/calibration.json. Counts
and scores only, never text.
"""

import argparse
import json
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from ..pipeline import Pipeline
from ..schema import Anchor, Segment
from .evaluate import CLASSES, MENTIONS, PARTS, ROOT
from .spans import GOLD_SPANS, load_gold

BENIGN = ROOT / "data" / "benign" / "corpus"
RECORD = ROOT / "docs" / "eval" / "calibration.json"
MIN_FINDINGS = 5
STEPS = [round(step * 0.05, 2) for step in range(1, 20)]
# gap T81 (training plan decision 3, the user, 2026-11-30: option A): in the US an SSN is also the taxpayer's
# number, so the model's tax ID on an SSN is right; and India's PAN is its tax ID (lora-6's 20
# "wrong" tax IDs in calibration were all PANs, none an SSN). One way only: a tax ID on another
# national ID (Aadhaar, UAN) stays wrong, and a national ID on a tax ID stays wrong.
ALSO_RIGHT = {("TAX_ID", "US_SSN"), ("TAX_ID", "IN_PAN")}  # (the model's entity, the gold label)
# gap T109 (the user, 2026-12-03: "count it right"): the model's broad national ID on a country's
# national identity or health number is right. One way only, as above: a specific type is never
# taken from the broad one, and a national ID on a tax ID (or a business's GSTIN) stays wrong.
ALSO_RIGHT |= {("GOVERNMENT_ID", label) for label in (
    "UK_NATIONAL_INSURANCE_NUMBER", "UK_NHS_NUMBER", "SG_NRIC", "MY_NRIC", "CA_SIN",
    "TH_NATIONAL_ID", "BR_CPF", "CA_HEALTH_CARD")}


def _cls(entity: str) -> str:
    return CLASSES.get(entity, entity)


def _model(pipeline: Pipeline) -> Any:
    """The model detector: the pipeline's last detector when a model is configured."""
    return pipeline.detectors[-1] if pipeline.model_reference else None


def model_findings(model: Any, documents: list[dict[str, Any]]
                   ) -> list[tuple[str, float, bool]]:
    """(class, score, right) of each scored detection the model returns."""
    out = []
    for document in documents:
        text = document["text"]
        segment = Segment(id="s1", text=text, method="gold", anchor=Anchor(path="text"))
        gold = [(s["start"], s["end"], _cls(s["label"]), s["label"]) for s in document["spans"]]
        held = {s["label"] for s in document["spans"]}
        for finding in model.detect(segment):
            if finding.score is None:
                continue
            whole = PARTS.get(finding.entity)
            if whole and any(gs <= finding.start and finding.end <= ge and c == whole
                             for gs, ge, c, _ in gold):
                continue  # a part of a labelled whole value (evaluate.py)
            if held & set(MENTIONS.get(finding.entity, ())):
                continue
            label = _cls(finding.entity)
            right = any((c == label or (finding.entity, raw) in ALSO_RIGHT)
                        and finding.start < ge and gs < finding.end for gs, ge, c, raw in gold)
            out.append((label, float(finding.score), right))
    return out


def benign_documents(folder: Path = BENIGN) -> list[dict[str, Any]]:
    return [{"doc_id": path.stem, "source_type": "benign", "spans": [],
             "text": path.read_text(encoding="utf-8")} for path in sorted(folder.glob("*.txt"))]


def calibrate(found: list[tuple[str, float, bool]], target: float = 0.9,
              floor: float = 0.0) -> dict[str, Any]:
    by_label: dict[str, list[tuple[float, bool]]] = defaultdict(list)
    for label, score, right in found:
        by_label[label].append((score, right))
    report = {}
    for label, items in sorted(by_label.items()):
        bands = []
        for low in range(10):
            inside = [right for score, right in items
                      if low / 10 <= score < (low + 1) / 10 or (low == 9 and score == 1.0)]
            if inside:
                bands.append({"from": low / 10, "to": (low + 1) / 10, "findings": len(inside),
                              "precision": round(sum(inside) / len(inside), 4)})
        suggested = None
        for step in (s for s in STEPS if s >= floor - 1e-9):
            above = [right for score, right in items if score >= step]
            if len(above) >= MIN_FINDINGS and sum(above) / len(above) >= target:
                suggested = step
                break
        report[label] = {"findings": len(items), "right": sum(r for _s, r in items),
                         "bands": bands, "suggested_threshold": suggested}
    return report


def _configured(pipeline: Pipeline) -> dict[str, list[dict[str, Any]]]:
    labels = getattr(_model(pipeline), "labels", ())
    out: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in labels:
        out[_cls(item.entity)].append({"label": item.label, "threshold": item.threshold,
                                       "review_threshold": item.review_threshold})
    return dict(out)


def run(pipeline: Pipeline, gold: list[dict[str, Any]], target: float) -> dict[str, Any]:
    model = _model(pipeline)
    found = model_findings(model, gold + benign_documents())
    labels = getattr(model, "labels", ())
    floor = min((item.review_threshold for item in labels), default=0.0)
    report = calibrate(found, target, floor)
    configured = _configured(pipeline)
    for label, entry in report.items():
        entry["configured"] = configured.get(label, [])
    return {"model_reference": pipeline.model_reference, "target_precision": target,
            "min_findings": MIN_FINDINGS, "documents": len(gold) + len(benign_documents()),
            "measured": date.today().isoformat(), "by_label": report}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pii_app.eval.calibrate")
    parser.add_argument("--gold", type=Path, default=GOLD_SPANS)
    parser.add_argument("--target", type=float, default=0.9)
    parser.add_argument("--write", action="store_true", help=f"record {RECORD.relative_to(ROOT)}")
    args = parser.parse_args(argv)
    from ..cli import _pipeline

    pipeline = _pipeline()
    if _model(pipeline) is None:
        print("calibration needs a model (PII_NER_PROVIDER=gliner2)", file=sys.stderr)
        return 2
    report = run(pipeline, load_gold(args.gold), args.target)
    text = json.dumps(report, indent=1, sort_keys=True) + "\n"
    if args.write:
        RECORD.parent.mkdir(parents=True, exist_ok=True)
        RECORD.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
