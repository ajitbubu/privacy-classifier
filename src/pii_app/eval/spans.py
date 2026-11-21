"""Span-level evaluation against gold in the engine plan's JSONL format (gap T47; engine plan
R-EVL-1, §6.3, R-API-1):

    privacy-scan eval [--gold data/gold/spans/gold.jsonl] [--format json|markdown]
    python -m pii_app.eval.spans --build     # rebuild the gold file from the corpora

One document per line:

    {"doc_id": "doc00", "source_type": "doc", "text": "...",
     "spans": [{"start": 10, "end": 21, "label": "EMAIL"}], "meta": {"synthetic": true}}

Labels are this product's data type ids (policy/catalog.py), not the model's label names.
Each document is scanned as one text segment, so offsets are the text's own.

Scores, per label, per source type and overall:
- exact: a predicted span counts when a gold span has the same start, end and label;
- partial: a predicted span counts when it overlaps a gold span of its label (precision), and
  a gold span counts when a predicted span of its label overlaps it (recall).
Labels are compared in evaluate.CLASSES (DATE_OF_BIRTH and PRIVATE_DATE are one class). As in
evaluate.py, a part of a whole value inside a gold span of that whole (a FIRST_NAME inside a
PERSON) and a category mention in a document whose gold holds that category (gap T36) are
neither hits nor false positives. Every finding the pipeline reports counts, review-band ones
included. The report holds counts and ratios only, never text or values.

data/gold/spans/gold.jsonl is built from the committed corpora (data/gold/rules/corpus, its
.txt documents, and data/gold/model/corpus) and their gold values: each value at every place
it occurs as a whole word. It shares nothing with training data (train/datagen.py).
"""

import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from ..pipeline import Pipeline
from ..policy.catalog import is_data_type
from ..schema import Anchor, Document, Segment
from .evaluate import CLASSES, MENTIONS, PARTS, ROOT

GOLD_SPANS = ROOT / "data" / "gold" / "spans" / "gold.jsonl"
_CORPORA = (ROOT / "data" / "gold" / "rules", ROOT / "data" / "gold" / "model")


class GoldError(Exception):
    """A fixed code and the 1-based line at fault; never the line's text."""

    def __init__(self, code: str, line: int = 0):
        self.code, self.line = code, line
        super().__init__(f"{code} line {line}" if line else code)


def _cls(entity: str) -> str:
    return CLASSES.get(entity, entity)


# --- the gold file --------------------------------------------------------------------------


def build_span_gold() -> list[dict[str, Any]]:
    """The gold documents, from the corpora and their gold values (deterministic)."""
    documents = []
    for corpus in _CORPORA:
        gold = json.loads((corpus / "gold.json").read_text(encoding="utf-8"))
        for name in sorted(gold):
            if not name.endswith(".txt"):
                continue  # a CSV is a table, not one text: scanned as one it would differ
            text = (corpus / "corpus" / name).read_text(encoding="utf-8")
            spans: set[tuple[int, int, str]] = set()
            for label, value in gold[name]:
                hits = [(m.start(), m.end()) for m in
                        re.finditer(rf"(?<!\w){re.escape(value)}(?!\w)", text)]
                if not hits:
                    raise GoldError("gold_value_not_in_text")
                spans.update((start, end, label) for start, end in hits)
            stem = name[:-len(".txt")]
            documents.append({
                "doc_id": stem, "source_type": re.sub(r"\d+$", "", stem), "text": text,
                "spans": [{"start": s, "end": e, "label": label} for s, e, label in sorted(spans)],
                "meta": {"synthetic": True, "corpus": corpus.name}})
    return documents


def write_span_gold(path: Path = GOLD_SPANS) -> int:
    documents = build_span_gold()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(d, sort_keys=True, ensure_ascii=False) + "\n"
                            for d in documents), encoding="utf-8")
    return len(documents)


def load_gold(path: str | Path) -> list[dict[str, Any]]:
    """The documents of a gold JSONL file, checked; GoldError names the line at fault."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        raise GoldError("gold_unreadable") from None
    documents, ids = [], set()
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            document = json.loads(line)
        except json.JSONDecodeError:
            raise GoldError("gold_line_not_json", number) from None
        if not isinstance(document, dict) or not isinstance(document.get("text"), str) \
                or not isinstance(document.get("doc_id"), str) \
                or not isinstance(document.get("source_type"), str) \
                or not isinstance(document.get("spans"), list):
            raise GoldError("gold_line_invalid", number)
        if document["doc_id"] in ids:
            raise GoldError("gold_doc_id_repeated", number)
        ids.add(document["doc_id"])
        for span in document["spans"]:
            if not isinstance(span, dict) or not all(
                    isinstance(span.get(k), int) and not isinstance(span.get(k), bool)
                    for k in ("start", "end")):
                raise GoldError("gold_span_invalid", number)
            if not 0 <= span["start"] < span["end"] <= len(document["text"]):
                raise GoldError("gold_span_out_of_range", number)
            if not isinstance(span.get("label"), str) or not is_data_type(span["label"]):
                raise GoldError("gold_label_unknown", number)
        documents.append(document)
    if not documents:
        raise GoldError("gold_empty")
    return documents


# --- scoring ----------------------------------------------------------------------------------


def _predicted(pipeline: Pipeline, document: dict[str, Any]) -> set[tuple[int, int, str]]:
    text = document["text"]
    scanned = Document(segments=[Segment(id="s1", text=text, method="gold",
                                         anchor=Anchor(path="text"))])
    gold = [(s["start"], s["end"], _cls(s["label"])) for s in document["spans"]]
    held = {s["label"] for s in document["spans"]}
    out = set()
    for finding in pipeline.scan_document(scanned):
        whole = PARTS.get(finding.entity)
        if whole and any(gs <= finding.start and finding.end <= ge and c == whole
                         for gs, ge, c in gold):
            continue  # a part of a labelled whole value
        if held & set(MENTIONS.get(finding.entity, ())):
            continue  # a category mention where the gold holds a value of it (gap T36)
        out.add((finding.start, finding.end, _cls(finding.entity)))
    return out


def _counts() -> dict[str, Any]:
    return {"gold": 0, "predicted": 0, "exact_tp": 0, "partial_pred": 0, "partial_gold": 0}


def _add(counts: dict[str, Any], gold: set[tuple[int, int, str]], predicted: set[tuple[int, int, str]]) -> None:
    counts["gold"] += len(gold)
    counts["predicted"] += len(predicted)
    counts["exact_tp"] += len(gold & predicted)
    counts["partial_pred"] += sum(any(c == gc and s < ge and gs < e for gs, ge, gc in gold)
                                  for s, e, c in predicted)
    counts["partial_gold"] += sum(any(c == pc and s < pe and ps < e for ps, pe, pc in predicted)
                                  for s, e, c in gold)


def _ratio(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator else 0.0


def _f1(precision: float, recall: float) -> float:
    return round(2 * precision * recall / (precision + recall), 4) if precision + recall else 0.0


def _metrics(c: dict[str, Any]) -> dict[str, Any]:
    exact_p, exact_r = _ratio(c["exact_tp"], c["predicted"]), _ratio(c["exact_tp"], c["gold"])
    part_p, part_r = _ratio(c["partial_pred"], c["predicted"]), _ratio(c["partial_gold"], c["gold"])
    return {"gold_spans": c["gold"], "predicted_spans": c["predicted"],
            "exact": {"precision": exact_p, "recall": exact_r, "f1": _f1(exact_p, exact_r),
                      "true_positives": c["exact_tp"],
                      "false_positives": c["predicted"] - c["exact_tp"],
                      "false_negatives": c["gold"] - c["exact_tp"]},
            "partial": {"precision": part_p, "recall": part_r, "f1": _f1(part_p, part_r)}}


def score(pipeline: Pipeline, documents: list[dict[str, Any]]) -> dict[str, Any]:
    overall = _counts()
    by_label: dict[str, dict[str, Any]] = defaultdict(_counts)
    by_source: dict[str, dict[str, Any]] = defaultdict(_counts)
    for document in documents:
        gold = {(s["start"], s["end"], _cls(s["label"])) for s in document["spans"]}
        predicted = _predicted(pipeline, document)
        _add(overall, gold, predicted)
        _add(by_source[document["source_type"]], gold, predicted)
        for label in {c for *_, c in gold | predicted}:
            _add(by_label[label], {g for g in gold if g[2] == label},
                 {p for p in predicted if p[2] == label})
    return {"documents": len(documents), "detection_mode": "rules_plus_model"
            if pipeline.model_reference else "rules_only",
            "model_reference": pipeline.model_reference,
            "overall": _metrics(overall),
            "by_label": {k: _metrics(v) for k, v in sorted(by_label.items())},
            "by_source_type": {k: _metrics(v) for k, v in sorted(by_source.items())}}


def markdown(report: dict[str, Any]) -> str:
    def rows(title: str, table: dict[str, Any]) -> list[str]:
        out = [f"\n## {title}\n", "| | gold | predicted | exact P | exact R | exact F1 "
               "| partial P | partial R | partial F1 |", "|---|---|---|---|---|---|---|---|---|"]
        for name, m in table.items():
            e, p = m["exact"], m["partial"]
            out.append(f"| {name} | {m['gold_spans']} | {m['predicted_spans']} | "
                       f"{e['precision']} | {e['recall']} | {e['f1']} | "
                       f"{p['precision']} | {p['recall']} | {p['f1']} |")
        return out

    lines = [f"# Span evaluation\n\n{report['documents']} documents, "
             f"{report['detection_mode']}" + (f" ({report['model_reference']})"
                                              if report["model_reference"] else "") + "."]
    lines += rows("Overall", {"all": report["overall"]})
    lines += rows("By label", report["by_label"])
    lines += rows("By source type", report["by_source_type"])
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    if sys.argv[1:] == ["--build"]:
        print(json.dumps({"documents": write_span_gold()}))
    else:
        sys.exit("usage: python -m pii_app.eval.spans --build")
