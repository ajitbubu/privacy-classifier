"""Train the local verifier (gap T28d; engine plan R-TRN-4).

    privacy-scan train-verifier --config verifier.yaml

    version: 1
    base_model_path: models/deberta-v3-small   # local directory; nothing is downloaded
    data: [data/synthetic/train.jsonl]          # from `privacy-scan datagen`
    reviews: [data/reviews/reviews.jsonl]       # optional, from `privacy-scan export-reviews`
    output_dir: artifacts/verifier-1            # must not exist, or be empty
    epochs: 1
    max_steps: -1                               # above 0: stop after this many steps
    batch_size: 16
    learning_rate: 0.00003
    seed: 1

Examples are (span, context, data type, is_valid):
- valid: every labelled value in the data, with its data type;
- not valid: every finding the scan pipeline (the rules, and the model when one is
  configured) reports that is not a labelled value of that data type. In the hard
  negatives that is every finding: the look-alikes the verifier exists to turn down.

Writes <output_dir>/final (the classifier and its tokenizer) and <output_dir>/artifact.json
(configuration, counts, a SHA-256 per data file, the result). Scan with it by setting
PII_VERIFIER_PATH to <output_dir>/final. Needs the `train` extra.

Evaluation data is never trained on. Only counts and file names are printed or recorded.
"""

import hashlib
import json
import random
from collections import Counter
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..detectors.detect import _GLINER_ALL
from ..pipeline import Pipeline
from ..resolution.verifier import INPUT_VERSION, MAX_LENGTH, verifier_input
from ..schema import Anchor, Document, Segment
from .datagen import in_gold_directory

ADAPTER_DIRECTORY = "final"


class VerifierConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1]
    base_model_path: str = Field(min_length=1)
    data: list[str] = Field(min_length=1)
    reviews: list[str] = Field(default_factory=list)  # gap T28d2
    output_dir: str = Field(min_length=1)
    epochs: int = Field(default=1, ge=1)
    max_steps: int = Field(default=-1, ge=-1)
    batch_size: int = Field(default=16, ge=1)
    learning_rate: float = Field(default=3e-5, gt=0)
    seed: int = 1


def load_config(path: Path) -> VerifierConfig:
    """An invalid file names its fields only."""
    try:
        raw = yaml.safe_load(path.read_bytes())
    except OSError:
        raise ValueError("verifier config file is unreadable") from None
    except yaml.YAMLError:
        raise ValueError("verifier config is not YAML") from None
    try:
        return VerifierConfig.model_validate(raw)
    except ValidationError as exc:
        fields = sorted({".".join(str(part) for part in error["loc"]) for error in exc.errors()})
        raise ValueError(f"verifier config is invalid: {', '.join(fields) or 'document'}") from None


def load_reviews(paths: list[Path]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """gap T28d2: examples exported by `privacy-scan export-reviews`, already in the
    verifier's input format. Errors name the file and line number only."""
    examples, manifest = [], []
    for path in paths:
        if in_gold_directory(path):
            raise ValueError("training never reads a file under an evaluation directory")
        try:
            content = path.read_bytes()
        except OSError:
            raise ValueError(f"review file is unreadable: {path.name}") from None
        count = 0
        for number, line in enumerate(content.decode("utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
                example = {"text": item["text"], "label": item["label"], "entity": item["entity"]}
                valid = (isinstance(example["text"], str) and "[SPAN]" in example["text"]
                         and example["label"] in (0, 1) and isinstance(example["entity"], str))
            except (ValueError, KeyError, TypeError):
                valid = False
            if not valid:
                raise ValueError(f"review file is invalid: {path.name} line {number}")
            examples.append(example)
            count += 1
        manifest.append({"file": path.name, "sha256": hashlib.sha256(content).hexdigest(),
                         "examples": count})
    return examples, manifest


def build_examples(paths: list[Path], pipeline: Pipeline) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(examples, manifest). An example is {"text": verifier input, "label": 0 or 1,
    "entity"}. Errors name the file and line number only."""
    examples: list[dict[str, Any]] = []
    manifest = []
    for path in paths:
        if in_gold_directory(path):
            raise ValueError("training never reads a file under an evaluation directory")
        try:
            content = path.read_bytes()
        except OSError:
            raise ValueError(f"training data file is unreadable: {path.name}") from None
        count = 0
        for number, line in enumerate(content.decode("utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                document = json.loads(line)
                text, spans = document["text"], document["spans"]
                gold = {(span["start"], span["end"], _GLINER_ALL[span["label"]])
                        for span in spans if 0 <= span["start"] < span["end"] <= len(text)}
            except (ValueError, KeyError, TypeError):
                raise ValueError(f"training data is invalid: {path.name} line {number}") from None
            if len(gold) != len({(s["start"], s["end"], s["label"]) for s in spans}):
                raise ValueError(f"training data is invalid: {path.name} line {number}")
            count += 1
            for start, end, entity in sorted(gold):
                examples.append({"text": verifier_input(text, start, end, entity), "label": 1,
                                 "entity": entity})
            segment = Segment(id="s1", text=text, method="synthetic", anchor=Anchor(path="text"))
            for finding in pipeline.scan_document(Document(segments=[segment])):
                if any(finding.entity == entity and finding.start < end and start < finding.end
                       for start, end, entity in gold):
                    continue  # a real value, or a part of one: not a negative
                examples.append({"text": verifier_input(text, finding.start, finding.end,
                                                        finding.entity),
                                 "label": 0, "entity": finding.entity})
        manifest.append({"file": path.name, "sha256": hashlib.sha256(content).hexdigest(),
                         "documents": count})
    if not examples:
        raise ValueError("training data has no documents")
    if len({e["label"] for e in examples}) < 2:
        raise ValueError("training data needs both real values and look-alikes")
    return examples, manifest


def _train(config: VerifierConfig, examples: list[dict[str, Any]], output_dir: Path) -> dict[str, Any]:
    """Fine-tune the base classifier with a plain loop; returns counts. Tests replace this."""
    try:
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
    except ImportError:
        raise ValueError('verifier training needs the "train" extra: pip install -e ".[train]"') from None

    torch.manual_seed(config.seed)
    base = str(Path(config.base_model_path).resolve())
    tokenizer = AutoTokenizer.from_pretrained(base, local_files_only=True)
    # float32: transformers 5 loads this checkpoint as float16 by default, and training in
    # float16 on CPU turns the weights to NaN within a few steps.
    model = AutoModelForSequenceClassification.from_pretrained(
        base, num_labels=2, local_files_only=True, dtype=torch.float32)
    model.train()
    optimizer = torch.optim.AdamW(model.parameters(), lr=config.learning_rate)
    order = list(range(len(examples)))
    rng = random.Random(config.seed)
    steps, last_loss = 0, None
    for _epoch in range(config.epochs):
        rng.shuffle(order)
        for begin in range(0, len(order), config.batch_size):
            batch = [examples[i] for i in order[begin:begin + config.batch_size]]
            encoded = tokenizer([e["text"] for e in batch], truncation=True, padding=True,
                                max_length=MAX_LENGTH, return_tensors="pt")
            labels = torch.tensor([e["label"] for e in batch])
            loss = model(**encoded, labels=labels).loss
            loss.backward()
            optimizer.step()
            optimizer.zero_grad()
            steps, last_loss = steps + 1, float(loss)
            if 0 < config.max_steps <= steps:
                break
        if 0 < config.max_steps <= steps:
            break
    final = output_dir / ADAPTER_DIRECTORY
    model.save_pretrained(str(final))
    tokenizer.save_pretrained(str(final))
    return {"steps": steps, "last_loss": None if last_loss is None else round(last_loss, 4)}


def train_verifier(config: VerifierConfig, pipeline: Pipeline) -> dict[str, Any]:
    """Build the examples, train, and write the artifact; returns counts only."""
    base, output_dir = Path(config.base_model_path), Path(config.output_dir)
    if not base.is_dir():
        raise ValueError("base_model_path is not a local directory")
    if in_gold_directory(output_dir):
        raise ValueError("an artifact is never written under an evaluation directory")
    if output_dir.exists() and (not output_dir.is_dir() or any(output_dir.iterdir())):
        raise ValueError("output_dir exists and is not empty")
    examples, manifest = build_examples([Path(item) for item in config.data], pipeline)
    reviews, review_manifest = load_reviews([Path(item) for item in config.reviews])
    examples += reviews
    output_dir.mkdir(parents=True, exist_ok=True)
    result = _train(config, examples, output_dir)
    if not (output_dir / ADAPTER_DIRECTORY).is_dir():
        raise ValueError("the trainer wrote no model")
    labels = Counter(e["label"] for e in examples)
    counts = {"examples": len(examples), "valid": labels[1], "not_valid": labels[0],
              "from_reviews": len(reviews),
              "by_entity": dict(sorted(Counter(e["entity"] for e in examples).items()))}
    (output_dir / "artifact.json").write_text(json.dumps({
        "version": 1, "input_version": INPUT_VERSION, "base_model": base.name,
        "model": ADAPTER_DIRECTORY, "detectors": [d.name for d in pipeline.detectors],
        "config": config.model_dump(exclude={"base_model_path", "data", "reviews", "output_dir"}),
        "data": manifest, "reviews": review_manifest, "counts": counts, "result": result,
    }, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return {**{k: v for k, v in counts.items() if k != "by_entity"}, **result,
            "model": str(output_dir / ADAPTER_DIRECTORY)}
