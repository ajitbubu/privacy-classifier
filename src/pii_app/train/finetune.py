"""LoRA fine-tuning of the local GLiNER2 checkpoint (gap T28c).

    privacy-scan train --config train.yaml

    version: 1
    model_path: models/gliner2-pii          # local directory; nothing is downloaded
    data: [data/synthetic/train.jsonl]      # from `privacy-scan datagen`
    output_dir: artifacts/gliner2-lora-1    # must not exist, or be empty
    epochs: 1
    max_steps: -1                           # above 0: stop after this many steps
    batch_size: 2
    learning_rate: 0.0005
    lora_r: 8
    lora_alpha: 16.0
    lora_dropout: 0.0
    seed: 1
    labels_path: null                       # the label file to scan with (default: built in)
    dev_data: []                            # gap T83a: `privacy-scan datagen --dev` files
    eval_steps: 250                         # with dev_data: check the dev set every N steps
    early_stopping_patience: 3              # ... and stop after N checks with no improvement

Writes the adapter to <output_dir>/final and <output_dir>/artifact.json (configuration,
labels, a SHA-256 per training file, the result, and the label configuration: each label's
entity, threshold, review threshold and context keywords, with its hash; gap T51b, engine
plan R-TRN-2). Every label in the data must be in that configuration. Scan with it by setting
PII_MODEL_ADAPTER_PATH to <output_dir>/final. Needs the `train` extra (peft).

Evaluation data is never trained on: a data file or output directory under data/gold,
data/benign or tests/fixtures is refused. Only counts and file names are printed or recorded, never text.

gap T83a: with dev_data, the trainer scores the held-out dev split (datagen --dev; every document
must be marked split "dev", and no training document may be) every eval_steps steps, keeps the
checkpoint with the lowest dev loss and stops early; the adapter is then <output_dir>/best and
artifact.json records the step chosen and the dev loss at each check. Gold is never used to
choose: it only confirms a choice (scripts/compare-adapters).
"""

import hashlib
import json
from pathlib import Path
from typing import Any, Literal, cast

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .datagen import in_gold_directory

ADAPTER_DIRECTORY = "final"  # where the gliner2 trainer puts the last adapter
BEST_DIRECTORY = "best"  # gap T83a: where it puts the one with the lowest dev loss


class TrainConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1]
    model_path: str = Field(min_length=1)
    data: list[str] = Field(min_length=1)
    output_dir: str = Field(min_length=1)
    epochs: int = Field(default=1, ge=1)
    max_steps: int = Field(default=-1, ge=-1)
    batch_size: int = Field(default=2, ge=1)
    learning_rate: float = Field(default=5e-4, gt=0)
    lora_r: int = Field(default=8, ge=1)
    lora_alpha: float = Field(default=16.0, gt=0)
    lora_dropout: float = Field(default=0.0, ge=0, lt=1)
    seed: int = 1
    # gap T51b: the label configuration (detectors/model_labels.py) recorded in the artifact
    labels_path: str | None = None
    # gap T83a: the held-out dev split, checked during training to choose the checkpoint
    dev_data: list[str] = Field(default_factory=list)
    eval_steps: int = Field(default=250, ge=1)
    early_stopping_patience: int = Field(default=3, ge=1)


def load_config(path: Path) -> TrainConfig:
    """An invalid file names its fields only."""
    try:
        raw = yaml.safe_load(path.read_bytes())
    except OSError:
        raise ValueError("training config file is unreadable") from None
    except yaml.YAMLError:
        raise ValueError("training config is not YAML") from None
    try:
        return TrainConfig.model_validate(raw)
    except ValidationError as exc:
        fields = sorted({".".join(str(part) for part in error["loc"]) for error in exc.errors()})
        raise ValueError(f"training config is invalid: {', '.join(fields) or 'document'}") from None


def load_examples(paths: list[Path], split: str = "train",
                  labels: list[str] | None = None
                  ) -> tuple[list[dict[str, Any]], list[str], list[dict[str, Any]]]:
    """(examples, labels, manifest) from datagen JSONL files. An example is
    {"text", "entities": {label: [values]}} with every label of the data set present: a
    label with no value in a document is a negative there. Errors name the file and line
    number only. split "train" refuses a dev document and "dev" anything else (gap T83a);
    labels: the label set to use (the training data's, for the dev set)."""
    documents, manifest = [], []
    for path in paths:
        if in_gold_directory(path):
            raise ValueError("training never reads a file under an evaluation directory")
        try:
            content = path.read_bytes()
        except OSError:
            raise ValueError(f"training data file is unreadable: {path.name}") from None
        count = negatives = 0
        for number, line in enumerate(content.decode("utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                document = json.loads(line)
                text, spans = document["text"], document["spans"]
                found = [(span["label"], text[span["start"]:span["end"]]) for span in spans
                         if 0 <= span["start"] < span["end"] <= len(text)]
                marked = (document.get("meta") or {}).get("split", "train")
            except (ValueError, KeyError, TypeError, AttributeError):
                raise ValueError(f"training data is invalid: {path.name} line {number}") from None
            if marked != split:  # gap T83a: dev data is never trained on
                raise ValueError(f"{split} data holds a {marked} document: {path.name} line {number}")
            if len(found) != len(spans) or any(not value.strip() for _, value in found):
                raise ValueError(f"training data is invalid: {path.name} line {number}")
            documents.append((text, found))
            count += 1
            negatives += not found
        manifest.append({"file": path.name, "sha256": hashlib.sha256(content).hexdigest(),
                         "documents": count, "without_spans": negatives})
    if not documents:
        raise ValueError("training data has no documents")
    seen = sorted({label for _, found in documents for label, _ in found})
    if not seen:
        raise ValueError("training data has no labelled value")
    if labels is None:
        labels = seen
    elif set(seen) - set(labels):
        raise ValueError("dev data has labels the training data has not: "
                         + ", ".join(sorted(set(seen) - set(labels))))
    examples = []
    for text, found in documents:
        entities: dict[str, list[str]] = {label: [] for label in labels}
        for label, value in found:
            if value not in entities[label]:
                entities[label].append(value)
        examples.append({"text": text, "entities": entities})
    return examples, labels, manifest


def _train(config: TrainConfig, examples: list[dict[str, Any]], output_dir: Path,
           dev: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Run the gliner2 trainer; returns its result. Tests replace this."""
    try:
        from gliner2 import GLiNER2
        from gliner2.training import GLiNER2Trainer, InputExample, TrainingConfig
    except ImportError:
        raise ValueError('fine-tuning needs the "train" extra: pip install -e ".[train]"') from None

    model = GLiNER2.from_pretrained(str(Path(config.model_path).resolve()), local_files_only=True)
    checked: dict[str, Any] = {"eval_strategy": "no"}
    if dev:  # gap T83a: lowest dev loss kept as "best"; old step checkpoints pruned
        checked = {"eval_strategy": "steps", "eval_steps": config.eval_steps, "save_best": True,
                   "metric_for_best": "eval_loss", "early_stopping": True,
                   "early_stopping_patience": config.early_stopping_patience,
                   "save_total_limit": 1}
    trainer = GLiNER2Trainer(model=model, config=TrainingConfig(
        output_dir=str(output_dir), num_epochs=config.epochs, max_steps=config.max_steps,
        batch_size=config.batch_size, task_lr=config.learning_rate, seed=config.seed,
        use_lora=True, lora_r=config.lora_r, lora_alpha=config.lora_alpha,
        lora_dropout=config.lora_dropout, save_adapter_only=True,
        report_to_wandb=False, num_workers=0, pin_memory=False, **checked))

    def inputs(items: list[dict[str, Any]]) -> list[Any]:
        return [InputExample(text=e["text"], entities=e["entities"]) for e in items]

    return cast(dict[str, Any], trainer.train(train_data=inputs(examples),
                                              eval_data=inputs(dev) if dev else None))


def _label_config(path: str | None) -> dict[str, Any]:
    """gap T51b: the label configuration a scan with this adapter is meant to use."""
    from ..detectors.detect import DEFAULT_GLINER_LABELS
    from ..detectors.model_labels import labels_hash, load_labels
    from ..schema import ScanError

    try:
        labels = load_labels(path) if path else DEFAULT_GLINER_LABELS
    except ScanError as exc:
        raise ValueError(exc.code) from None
    return {"source": "file" if path else "built_in", "hash": labels_hash(labels),
            "labels": [item.model_dump(mode="json") for item in labels]}


def finetune(config: TrainConfig) -> dict[str, Any]:
    """Fine-tune and write the artifact; returns counts and the adapter's location."""
    model_dir, output_dir = Path(config.model_path), Path(config.output_dir)
    if not model_dir.is_dir():
        raise ValueError("model_path is not a local directory")
    if in_gold_directory(output_dir):
        raise ValueError("an artifact is never written under an evaluation directory")
    if output_dir.exists() and (not output_dir.is_dir() or any(output_dir.iterdir())):
        raise ValueError("output_dir exists and is not empty")
    examples, labels, manifest = load_examples([Path(item) for item in config.data])
    dev: list[dict[str, Any]] = []
    dev_manifest: list[dict[str, Any]] = []
    if config.dev_data:  # gap T83a
        dev, _, dev_manifest = load_examples([Path(item) for item in config.dev_data], "dev", labels)
    label_config = _label_config(config.labels_path)
    unknown = sorted(set(labels) - {item["label"] for item in label_config["labels"]})
    if unknown:
        raise ValueError("training labels not in the label configuration: " + ", ".join(unknown))

    output_dir.mkdir(parents=True, exist_ok=True)
    result = _train(config, examples, output_dir, dev) if dev else _train(config, examples, output_dir)
    chosen = BEST_DIRECTORY if dev else ADAPTER_DIRECTORY
    adapter = output_dir / chosen
    if not adapter.is_dir():
        raise ValueError("the trainer wrote no adapter" if not dev else
                         "the trainer wrote no best adapter: no dev check ran (eval_steps above the steps run?)")
    summary: dict[str, Any] = {
        "steps": result.get("total_steps"), "epochs": result.get("total_epochs"),
        "seconds": round(float(result.get("total_time_seconds") or 0.0), 1)}
    record: dict[str, Any] = {}
    if dev:  # gap T83a: the dev loss at each check, and the step kept
        checks = [{"step": m.get("step"), "eval_loss": round(float(m["eval_loss"]), 6)}
                  for m in result.get("eval_metrics_history") or [] if "eval_loss" in m]
        best = min(checks, key=lambda c: c["eval_loss"]) if checks else None
        summary["best_step"] = best["step"] if best else None
        record = {"dev_data": dev_manifest, "dev_checks": checks}
    (output_dir / "artifact.json").write_text(json.dumps({
        "version": 2, "base_model": model_dir.name, "adapter": chosen,
        "config": config.model_dump(exclude={"model_path", "data", "output_dir", "labels_path",
                                             "dev_data"}),
        "labels": labels, "data": manifest, "result": summary, "label_config": label_config,
        **record,
    }, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return {"documents": len(examples), "labels": len(labels), **summary,
            "adapter": str(adapter)}
