"""LoRA fine-tuning (gap T28c): the configuration, the conversion of generated documents
into the trainer's examples, the artifact, what is refused, and how a scan is pointed at an
adapter. The trainer itself is replaced here; tests/integration/test_model_integration.py runs it on the
real checkpoint."""

import hashlib
import json
from pathlib import Path

import pytest

from pii_app.schema import ScanError
from pii_app.train import datagen, finetune

DATA = Path(__file__).resolve().parents[2] / "data"  # gap T35b


def _config(tmp_path, **extra):
    model = tmp_path / "model"
    model.mkdir(exist_ok=True)
    data = tmp_path / "train.jsonl"
    if not data.exists():
        datagen.write(data, 20, 0.25, seed=2)
    return finetune.TrainConfig(**{"version": 1, "model_path": str(model), "data": [str(data)],
                                   "output_dir": str(tmp_path / "artifact"), **extra})


def _fake_train(calls):
    def train(config, examples, output_dir):
        calls.append((config, examples))
        (output_dir / "final").mkdir()
        (output_dir / "final" / "adapter_model.safetensors").write_bytes(b"weights")
        return {"total_steps": 10, "total_epochs": 1, "total_time_seconds": 3.21}
    return train


# gap T28c
def test_config_file_is_validated_and_names_only_fields(tmp_path):
    path = tmp_path / "train.yaml"
    path.write_text("version: 1\nmodel_path: m\ndata: [a.jsonl]\noutput_dir: out\nlora_r: 16\n")
    config = finetune.load_config(path)
    assert (config.lora_r, config.epochs, config.max_steps, config.seed) == (16, 1, -1, 1)

    path.write_text("version: 1\nmodel_path: m\ndata: []\noutput_dir: out\nepochs: 0\nsecret: x\n")
    with pytest.raises(ValueError, match="invalid: data, epochs, secret"):
        finetune.load_config(path)
    path.write_text("data: [unclosed")
    with pytest.raises(ValueError, match="not YAML"):
        finetune.load_config(path)
    with pytest.raises(ValueError, match="unreadable"):
        finetune.load_config(tmp_path / "missing.yaml")


# gap T28c
def test_documents_become_examples_with_every_label_present(tmp_path):
    data = tmp_path / "train.jsonl"
    datagen.write(data, 40, 0.25, seed=2)
    documents = [json.loads(line) for line in data.read_text(encoding="utf-8").splitlines()]
    examples, labels, manifest = finetune.load_examples([data])

    assert labels == sorted({s["label"] for d in documents for s in d["spans"]})
    assert manifest == [{"file": "train.jsonl", "documents": 40, "without_spans": 10,
                         "sha256": hashlib.sha256(data.read_bytes()).hexdigest()}]
    for document, example in zip(documents, examples, strict=True):
        assert example["text"] == document["text"] and set(example["entities"]) == set(labels)
        expected = {label: [] for label in labels}
        for span in document["spans"]:
            value = document["text"][span["start"]:span["end"]]
            if value not in expected[span["label"]]:
                expected[span["label"]].append(value)
        assert example["entities"] == expected  # a label with no value: an empty list
        assert all(value in example["text"] for values in expected.values() for value in values)
    assert sum(not any(e["entities"].values()) for e in examples) == 10  # the hard negatives


# gap T28c
@pytest.mark.parametrize("line", [
    "not json",
    '{"text": "abc"}',
    '{"text": "abc", "spans": [{"start": 1, "end": 9, "label": "person"}]}',  # outside the text
    '{"text": "a  c", "spans": [{"start": 1, "end": 3, "label": "person"}]}',  # only spaces
])
def test_invalid_training_data_names_the_file_and_line_only(tmp_path, line):
    data = tmp_path / "bad.jsonl"
    data.write_text('{"text": "Nora Verma", "spans": [{"start": 0, "end": 10, "label": "person"}]}\n'
                    + line + "\n")
    with pytest.raises(ValueError) as error:
        finetune.load_examples([data])
    assert str(error.value) == "training data is invalid: bad.jsonl line 2"


# gap T28c
def test_data_without_documents_or_labels_is_refused(tmp_path):
    empty = tmp_path / "empty.jsonl"
    empty.write_text("\n")
    with pytest.raises(ValueError, match="no documents"):
        finetune.load_examples([empty])
    empty.write_text('{"text": "status=500", "spans": []}\n')
    with pytest.raises(ValueError, match="no labelled value"):
        finetune.load_examples([empty])
    with pytest.raises(ValueError, match="unreadable: missing.jsonl"):
        finetune.load_examples([tmp_path / "missing.jsonl"])


# gap T28c: evaluation data is never trained on (plan R-TRN-3)
def test_evaluation_directories_are_refused(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(finetune, "_train", _fake_train(calls))
    for gold in (DATA / "gold" / "model" / "gold.json", DATA / "gold" / "model" / "corpus" / "intake00.txt",
                 Path(__file__).resolve().parents[1] / "fixtures" / "scan_baseline.json"):
        with pytest.raises(ValueError, match="never reads a file under an evaluation directory"):
            finetune.finetune(_config(tmp_path, data=[str(gold)]))
    with pytest.raises(ValueError, match="never written under an evaluation directory"):
        finetune.finetune(_config(tmp_path, output_dir=str(DATA / "gold" / "artifact")))
    assert calls == [] and not (DATA / "gold" / "artifact").exists()


# gap T28c
def test_finetune_writes_one_artifact(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(finetune, "_train", _fake_train(calls))
    config = _config(tmp_path, lora_r=16, epochs=2)
    summary = finetune.finetune(config)

    out = tmp_path / "artifact"
    assert summary == {"documents": 20, "labels": len(calls[0][1][0]["entities"]), "steps": 10,
                       "epochs": 1, "seconds": 3.2, "adapter": str(out / "final")}
    artifact = json.loads((out / "artifact.json").read_text())
    assert artifact["base_model"] == "model" and artifact["adapter"] == "final"
    assert artifact["config"]["lora_r"] == 16 and artifact["config"]["epochs"] == 2
    assert "model_path" not in artifact["config"] and str(tmp_path) not in json.dumps(artifact)
    assert artifact["data"][0]["documents"] == 20 and len(artifact["data"][0]["sha256"]) == 64
    assert artifact["labels"] == sorted(calls[0][1][0]["entities"])
    assert artifact["result"] == {"steps": 10, "epochs": 1, "seconds": 3.2}
    # gap T51b (plan R-TRN-2): the label configuration and thresholds travel with the adapter.
    from pii_app.detectors.detect import DEFAULT_GLINER_LABELS
    from pii_app.detectors.model_labels import labels_hash

    config_record = artifact["label_config"]
    assert artifact["version"] == 2 and config_record["source"] == "built_in"
    assert config_record["hash"] == labels_hash(DEFAULT_GLINER_LABELS)
    person = next(item for item in config_record["labels"] if item["label"] == "person")
    assert {"entity", "threshold", "review_threshold", "context_positive"} <= set(person)
    text = (tmp_path / "train.jsonl").read_text(encoding="utf-8")
    assert not any(name in json.dumps(artifact) for name in datagen.FIRST if name in text)

    # An artifact is never overwritten.
    with pytest.raises(ValueError, match="exists and is not empty"):
        finetune.finetune(config)
    assert len(calls) == 1


# gap T28c
def test_finetune_refuses_a_missing_model_and_a_run_with_no_adapter(tmp_path, monkeypatch):
    monkeypatch.setattr(finetune, "_train", lambda *args: {"total_steps": 0})
    with pytest.raises(ValueError, match="wrote no adapter"):
        finetune.finetune(_config(tmp_path))
    with pytest.raises(ValueError, match="model_path is not a local directory"):
        finetune.finetune(_config(tmp_path, model_path=str(tmp_path / "nowhere"),
                                  output_dir=str(tmp_path / "other")))


# gap T28c
def test_the_command_prints_counts_only(tmp_path, monkeypatch, capsys):
    import sys

    from pii_app.cli import main

    monkeypatch.setattr(finetune, "_train", _fake_train([]))
    config = _config(tmp_path)
    path = tmp_path / "train.yaml"
    path.write_text(json.dumps(config.model_dump()))  # JSON is YAML
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "train", "--config", str(path)])
    main()
    printed = json.loads(capsys.readouterr().out)
    assert printed["documents"] == 20 and printed["adapter"].endswith("final")
    assert set(printed) == {"documents", "labels", "steps", "epochs", "seconds", "adapter"}


# gap T28c
def test_a_scan_is_pointed_at_an_adapter_by_setting(tmp_path, monkeypatch):
    from pii_app import providers
    from pii_app.detectors.detect import GLiNER2Detector
    from pii_app.settings import load_settings

    seen = {}
    monkeypatch.setenv("PII_DEVICE", "cpu")  # the detector is replaced: no torch to find a GPU with
    monkeypatch.setattr(providers, "GLiNER2Detector",
                        lambda path, device, **options: seen.update(options) or "detector")
    monkeypatch.setenv("PII_NER_PROVIDER", "gliner2")
    monkeypatch.setenv("PII_MODEL_PATH", str(tmp_path))
    monkeypatch.delenv("PII_MODEL_MANIFEST", raising=False)
    monkeypatch.delenv("PII_GLINER2_LABELS_PATH", raising=False)
    monkeypatch.delenv("PII_MODEL_ADAPTER_PATH", raising=False)
    assert providers.build_model_detector(load_settings()) == "detector" and seen == {}
    monkeypatch.setenv("PII_MODEL_ADAPTER_PATH", str(tmp_path / "final"))
    providers.build_model_detector(load_settings())
    assert seen == {"adapter_path": str(tmp_path / "final")}

    # A directory without adapter weights fails before any model is loaded.
    with pytest.raises(ScanError, match="local_adapter_directory_missing"):
        GLiNER2Detector(str(tmp_path), adapter_path=str(tmp_path / "final"))


# gap T51b: a label file is recorded as given; data with a label it lacks is refused.
def test_the_artifact_records_a_label_file(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(finetune, "_train", _fake_train(calls))
    labels = tmp_path / "labels.yaml"
    labels.write_text("version: 1\nlabels:\n  - {label: email, entity: EMAIL, threshold: 0.8, "
                      "review_threshold: 0.5}\n")
    with pytest.raises(ValueError, match="training labels not in the label configuration"):
        finetune.finetune(_config(tmp_path, labels_path=str(labels)))
    assert calls == []
    bad = tmp_path / "bad.yaml"
    bad.write_text("version: 1\nlabels: []\n")
    with pytest.raises(ValueError, match="model_labels_invalid"):
        finetune.finetune(_config(tmp_path, labels_path=str(bad)))


# gap T83a: the dev split is checked during training and the lowest dev loss is kept
def test_the_dev_split_chooses_the_checkpoint(tmp_path, monkeypatch):
    dev = tmp_path / "dev.jsonl"
    datagen.write(dev, 10, 0.25, seed=5, split="dev")
    datagen.write(tmp_path / "train.jsonl", 400, 0.25, seed=2)  # every label the dev set has
    calls = []

    def train(config, examples, output_dir, dev_examples=None):
        calls.append((config, examples, dev_examples))
        (output_dir / "best").mkdir()
        return {"total_steps": 40, "total_epochs": 1, "total_time_seconds": 1.0,
                "eval_metrics_history": [{"step": 10, "eval_loss": 0.5}, {"step": 20, "eval_loss": 0.3},
                                         {"step": 30, "eval_loss": 0.4}]}

    monkeypatch.setattr(finetune, "_train", train)
    summary = finetune.finetune(_config(tmp_path, dev_data=[str(dev)], eval_steps=10))
    out = tmp_path / "artifact"
    assert summary["adapter"] == str(out / "best") and summary["best_step"] == 20
    (_, examples, dev_examples), = calls
    assert len(dev_examples) == 10 and set(dev_examples[0]["entities"]) == set(examples[0]["entities"])
    artifact = json.loads((out / "artifact.json").read_text())
    assert artifact["adapter"] == "best" and artifact["result"]["best_step"] == 20
    assert [c["eval_loss"] for c in artifact["dev_checks"]] == [0.5, 0.3, 0.4]
    assert artifact["dev_data"][0]["documents"] == 10 and "dev_data" not in artifact["config"]


def test_no_best_checkpoint_is_refused(tmp_path, monkeypatch):
    dev = tmp_path / "dev.jsonl"
    datagen.write(dev, 5, 0.0, seed=5, split="dev")
    datagen.write(tmp_path / "train.jsonl", 400, 0.25, seed=2)
    monkeypatch.setattr(finetune, "_train", lambda *args: {"total_steps": 3})
    with pytest.raises(ValueError, match="no best adapter"):
        finetune.finetune(_config(tmp_path, dev_data=[str(dev)]))


# gap T83a: dev data is never trained on, and the dev set is only dev data
def test_dev_and_training_documents_stay_apart(tmp_path):
    dev, train = tmp_path / "dev.jsonl", tmp_path / "t.jsonl"
    datagen.write(dev, 5, 0.0, seed=5, split="dev")
    datagen.write(train, 5, 0.0, seed=5)
    with pytest.raises(ValueError, match="train data holds a dev document: dev.jsonl line 1"):
        finetune.load_examples([dev])
    with pytest.raises(ValueError, match="dev data holds a train document: t.jsonl line 1"):
        finetune.load_examples([train], "dev")
    with pytest.raises(ValueError, match="labels the training data has not"):
        finetune.load_examples([dev], "dev", ["person"])
