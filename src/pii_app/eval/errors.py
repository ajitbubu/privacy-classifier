"""Every false positive and miss, per document (gap T80a): what the scores in evaluate.py count,
one by one, so a regression can be read rather than guessed.

    # the whole pipeline as the gates score it (rules + the configured model), both corpora
    PII_NER_PROVIDER=gliner2 PII_MODEL_PATH=... .venv/bin/python -m pii_app.eval.errors
    # the model's own findings on the model corpus, as evaluate.py --provider scores them
    ... .venv/bin/python -m pii_app.eval.errors --model-only [--benign]

Matching is evaluate.py's (document, class, normalized value), with its parts and mentions
rules; tests/unit/test_eval_errors.py holds the counts equal to evaluate()'s. evaluate.py is
fingerprinted by the release gate, so the matching is repeated here, not changed there.

Values are printed as shapes (audit/shape.py), never as text, though the corpora are synthetic.
A miss also lists what its value was found as instead (another entity on the same text), which
is how a confusion such as a card security code read as a secret shows itself.
"""

import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from typing import Any

from pii_app.audit.normalize import normalize
from pii_app.audit.shape import shape
from pii_app.eval.evaluate import (
    BENIGN,
    CLASSES,
    HERE,
    MENTIONS,
    MODEL,
    PARTS,
    _squash,
    model_pipeline,
)
from pii_app.extract.core import extract
from pii_app.pipeline import Pipeline
from pii_app.schema import StoredFinding


@dataclass(frozen=True)
class Error:
    document: str
    kind: str  # "fp" (reported, not in the gold) or "fn" (in the gold, not reported)
    cls: str  # the class matched on (evaluate.CLASSES), or the entity itself
    entity: str  # the finding's entity (fp) or the gold entity (fn)
    shape: str
    detector: str | None = None
    score: float | None = None
    validation: str | None = None
    found_as: tuple[str, ...] = ()  # fn: entities reported on text overlapping the value


def family(document: str) -> str:
    return re.sub(r"\d*\.\w+$", "", document)


def errors(
    pipeline: Pipeline,
    *,
    corpus: str,
    gold_file: str,
    detectors: set[str] | None = None,
    classes: dict[str, str] | None = None,
    parts: dict[str, str] | None = None,
    mentions: dict[str, tuple[str, ...]] | None = None,
) -> list[Error]:
    """The arguments are evaluate.evaluate()'s; the errors are the ones it counts."""
    classes, parts = classes or {}, parts or {}
    gold = json.loads((HERE / gold_file).read_text())
    out: list[Error] = []
    for name, items in sorted(gold.items()):
        document = extract((HERE / corpus / name).read_bytes(), name, ocr=False)
        texts = {segment.id: segment.text for segment in document.segments}
        found: dict[tuple[str, str], list[tuple[StoredFinding, str]]] = {}
        accepted, values = set(), set()
        for item in pipeline.scan_document(document):
            if detectors is not None and item.detector not in detectors:
                continue
            text = texts[item.segment_id][item.start:item.end]
            key = (classes.get(item.entity, item.entity), normalize(item.entity, text))
            found.setdefault(key, []).append((item, text))
            if "needs_review" not in item.validation:
                accepted.add(key)
            if not item.validation.startswith("keyword_only"):
                values.add(key)
        expected = {(classes.get(entity, entity), normalize(entity, value)): (entity, value)
                    for entity, value in items}
        predicted = {key for key in found
                     if not (key not in expected and key[0] in parts
                             and any(e == parts[key[0]] and _squash(key[1]) in _squash(g)
                                     for e, g in expected))}
        if mentions is not None:
            categories = {entity for entity, _ in expected}
            predicted = {key for key in predicted
                         if key in expected or key in values
                         or not categories & {key[0], *mentions.get(key[0], ())}}
        for key in sorted(predicted - expected.keys()):
            best, text = max(found[key], key=lambda pair: pair[0].score or 0.0)
            out.append(Error(name, "fp", key[0], best.entity, shape(text, best.entity),
                             best.detector, best.score, best.validation))
        for key in sorted(expected.keys() - predicted):
            entity, value = expected[key]
            gold_text = _squash(value)
            instead = sorted({item.entity for pairs in found.values() for item, text in pairs
                              if (t := _squash(text)) and (t in gold_text or gold_text in t)})
            out.append(Error(name, "fn", key[0], entity, shape(value, entity),
                             found_as=tuple(instead)))
    return out


def repeated(found: list[Error]) -> list[tuple[str, str, str, int, dict[str, int]]]:
    """The same error in several documents: (kind, class, entity, documents, per family),
    most documents first. One confusion in a templated family shows up here as a block."""
    docs: dict[tuple[str, str, str], set[str]] = {}
    for error in found:
        docs.setdefault((error.kind, error.cls, error.entity), set()).add(error.document)
    rows = [(kind, cls, entity, len(names), dict(Counter(map(family, sorted(names)))))
            for (kind, cls, entity), names in docs.items()]
    return sorted(rows, key=lambda row: (-row[3], row[:3]))


def report(title: str, found: list[Error], documents: int) -> str:
    fps = sum(e.kind == "fp" for e in found)
    lines = [f"{title}: {fps} false positives, {len(found) - fps} misses, "
             f"in {len({e.document for e in found})} of {documents} documents"]
    for name in sorted({e.document for e in found}):
        lines.append(f"  {name}")
        for e in (e for e in found if e.document == name):
            if e.kind == "fp":
                score = "-" if e.score is None else f"{e.score:.2f}"
                lines.append(f"    FP {e.cls:14} {e.entity:22} {e.shape:24} "
                             f"{(e.detector or '').split('/')[0]:10} {score:>5}  {e.validation}")
            else:
                instead = f"found as {', '.join(e.found_as)}" if e.found_as else "not found"
                lines.append(f"    FN {e.cls:14} {e.entity:22} {e.shape:24} {instead}")
    rows = [row for row in repeated(found) if row[3] > 1]
    if rows:
        lines.append("  in more than one document:")
        for kind, cls, entity, count, families in rows:
            spread = ", ".join(f"{name} {n}" for name, n in families.items())
            lines.append(f"    {kind.upper()} {cls:14} {entity:22} {count:3} documents ({spread})")
    return "\n".join(lines)


def _model_only() -> tuple[Pipeline, set[str]]:
    """evaluate.evaluate_configured_model's pipeline: the model alone, scored by its names."""
    from pii_app.providers import build_adjudicator, build_model_detector, build_verifier
    from pii_app.settings import load_settings

    settings = load_settings()
    detector = build_model_detector(settings)
    if detector is None:
        raise SystemExit("PII_NER_PROVIDER=none: no model; leave out --model-only")
    pipeline = Pipeline(model_detector=detector, model_revision=settings.model_revision,
                        verifier=build_verifier(settings),
                        adjudicator=build_adjudicator(settings))
    pipeline.detectors = [detector]
    return pipeline, {d.name for d in getattr(detector, "detectors", (detector,))}


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    runs: list[tuple[str, dict[str, Any]]]
    if "--model-only" in argv:
        pipeline, names = _model_only()
        data = BENIGN if "--benign" in argv else MODEL
        runs = [("benign corpus" if data is BENIGN else "model corpus",
                 dict(data, detectors=names, classes=CLASSES, parts=PARTS))]
        scope = "the model alone"
    else:
        from pii_app.settings import load_settings

        if load_settings().provider == "none":
            pipeline = Pipeline()
        else:
            pipeline = model_pipeline("no model")
        runs = [(title, dict(data, classes=CLASSES, parts=PARTS, mentions=MENTIONS))
                for title, data in (("model corpus", MODEL), ("benign corpus", BENIGN))]
        scope = "the whole pipeline"
    print(f"{scope}, {pipeline.model_reference or 'rules only'}")
    for title, kwargs in runs:
        documents = len(json.loads((HERE / kwargs["gold_file"]).read_text()))
        print(report(title, errors(pipeline, **kwargs), documents))


if __name__ == "__main__":
    main()
