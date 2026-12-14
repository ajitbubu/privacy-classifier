"""The local verifier (gap T28d; engine plan R-DET-7 step 2, R-DET-9, R-TRN-4): its input
format, the training examples (labelled values and the look-alikes the pipeline reports),
the artifact, what is refused, and how scanning loads it. The trainer is replaced here; a
real run needs a local base model (PII_TEST_VERIFIER_BASE)."""

import json
import os
import sys
from pathlib import Path

import pytest

from pii_app.pipeline import Pipeline
from pii_app.resolution.verifier import LocalVerifier, verifier_input
from pii_app.schema import ScanError
from pii_app.settings import Settings
from pii_app.train import datagen
from pii_app.train import verifier as training

DATA = Path(__file__).resolve().parents[2] / "data"  # gap T35b


# gap T28d
def test_the_input_is_the_type_the_span_and_a_bounded_window():
    text = "one two three four Alex Morgan five six seven"
    start = text.index("Alex")
    assert verifier_input(text, start, start + 11, "PERSON", context_words=2) == (
        "PERSON [SEP] three four [SPAN] Alex Morgan [/SPAN] five six")
    assert verifier_input("Alex", 0, 4, "PERSON") == "PERSON [SEP]  [SPAN] Alex [/SPAN] "


def _data(tmp_path, count=60, seed=5) -> Path:
    path = tmp_path / "train.jsonl"
    datagen.write(path, count, 0.25, seed=seed)
    return path


# gap T28d (plan R-TRN-4): real values, and the look-alikes the pipeline reports.
def test_examples_are_labelled_values_and_the_pipelines_look_alikes(tmp_path):
    path = _data(tmp_path)
    documents = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    examples, manifest = training.build_examples([path], Pipeline())
    valid = [e for e in examples if e["label"] == 1]
    not_valid = [e for e in examples if e["label"] == 0]
    assert len(valid) == sum(len(d["spans"]) for d in documents)
    assert not_valid  # e.g. order numbers in the shape of an SSN, an ISBN that passes Luhn
    assert all("[SPAN]" in e["text"] and e["text"].startswith(e["entity"] + " [SEP]")
               for e in examples)
    assert manifest[0]["documents"] == len(documents) and len(manifest[0]["sha256"]) == 64
    # A rule finding on a labelled value is not a negative.
    labelled = {e["text"] for e in valid}
    assert not any(e["text"] in labelled for e in not_valid)


# gap T28d: evaluation data is never trained on (plan R-TRN-3).
def test_evaluation_data_and_bad_lines_are_refused(tmp_path):
    with pytest.raises(ValueError, match="evaluation directory"):
        training.build_examples([DATA / "gold" / "model" / "gold.json"], Pipeline())
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"text": "x", "spans": [{"start": 0, "end": 1, "label": "nope"}]}\n')
    with pytest.raises(ValueError, match="bad.jsonl line 1"):
        training.build_examples([bad], Pipeline())
    plain = tmp_path / "plain.jsonl"
    plain.write_text('{"text": "Nora Verma", "spans": [{"start": 0, "end": 10, "label": "person"}]}\n')
    with pytest.raises(ValueError, match="both real values and look-alikes"):
        training.build_examples([plain], Pipeline())


def _config(tmp_path, **extra):
    base = tmp_path / "base"
    base.mkdir(exist_ok=True)
    data = tmp_path / "train.jsonl"
    if not data.exists():
        datagen.write(data, 40, 0.25, seed=2)
    return training.VerifierConfig(**{"version": 1, "base_model_path": str(base),
                                      "data": [str(data)], "output_dir": str(tmp_path / "artifact"),
                                      **extra})


def _fake_train(calls):
    def train(config, examples, output_dir):
        calls.append(examples)
        (output_dir / "final").mkdir()
        (output_dir / "final" / "model.safetensors").write_bytes(b"weights")
        return {"steps": 3, "last_loss": 0.5}
    return train


# gap T28d
def test_training_writes_one_artifact_and_never_overwrites(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(training, "_train", _fake_train(calls))
    config = _config(tmp_path, epochs=2)
    summary = training.train_verifier(config, Pipeline())
    out = tmp_path / "artifact"
    assert summary["examples"] == len(calls[0]) == summary["valid"] + summary["not_valid"]
    assert summary["model"] == str(out / "final") and summary["steps"] == 3
    artifact = json.loads((out / "artifact.json").read_text())
    assert artifact["input_version"] == 1 and artifact["base_model"] == "base"
    assert artifact["config"]["epochs"] == 2 and "base_model_path" not in artifact["config"]
    assert artifact["detectors"] == [d.name for d in Pipeline().detectors]
    assert str(tmp_path) not in json.dumps(artifact)
    text = (tmp_path / "train.jsonl").read_text(encoding="utf-8")
    assert not any(name in json.dumps(artifact) for name in datagen.FIRST if name in text)
    with pytest.raises(ValueError, match="exists and is not empty"):
        training.train_verifier(config, Pipeline())
    with pytest.raises(ValueError, match="never written under an evaluation directory"):
        training.train_verifier(_config(tmp_path, output_dir=str(DATA / "gold" / "verifier")), Pipeline())
    with pytest.raises(ValueError, match="not a local directory"):
        training.train_verifier(_config(tmp_path, base_model_path=str(tmp_path / "none"),
                                        output_dir=str(tmp_path / "other")), Pipeline())


# gap T28d
def test_the_config_file_names_fields_only(tmp_path):
    path = tmp_path / "verifier.yaml"
    path.write_text("version: 1\nbase_model_path: b\ndata: [d]\noutput_dir: o\n")
    assert training.load_config(path).batch_size == 16
    path.write_text("version: 1\nbase_model_path: b\ndata: []\noutput_dir: o\nsecret: x\n")
    with pytest.raises(ValueError, match="invalid: data, secret"):
        training.load_config(path)


# gap T28d (plan R-DET-9): scanning loads a local directory or fails, never "no verifier".
def test_loading_fails_explicitly(tmp_path, monkeypatch):
    from pii_app.providers import build_verifier

    with pytest.raises(ScanError, match="local_verifier_directory_missing"):
        LocalVerifier(str(tmp_path / "missing"))
    junk = tmp_path / "junk"
    junk.mkdir()
    (junk / "config.json").write_text("{}")
    # without torch and transformers (CI's extras) loading stops earlier, as explicitly
    import importlib.util
    unloadable = ("local_verifier_unloadable" if importlib.util.find_spec("torch")
                  else "verifier_dependencies_missing")
    with pytest.raises(ScanError, match=unloadable):
        LocalVerifier(str(junk))
    assert build_verifier(Settings(provider="none")) is None
    with pytest.raises(ScanError, match="verifier_needs_a_model"):
        build_verifier(Settings(provider="none", verifier_path=str(junk)))
    monkeypatch.setenv("PII_VERIFIER_PATH", str(junk))
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    from pii_app.settings import load_settings

    assert load_settings().verifier_path == str(junk)


# gap T28d
def test_the_command_prints_counts_only(tmp_path, monkeypatch, capsys):
    from pii_app.cli import main

    monkeypatch.setattr(training, "_train", _fake_train([]))
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.delenv("PII_VERIFIER_PATH", raising=False)
    config = _config(tmp_path)
    path = tmp_path / "verifier.yaml"
    path.write_text(json.dumps(config.model_dump()))
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "train-verifier", "--config", str(path)])
    main()
    printed = json.loads(capsys.readouterr().out)
    assert set(printed) == {"examples", "valid", "not_valid", "from_reviews", "steps", "last_loss", "model"}


# gap T28d: a real run, a few steps on CPU, when a local base model is provided.
@pytest.mark.skipif(not os.getenv("PII_TEST_VERIFIER_BASE"), reason="PII_TEST_VERIFIER_BASE not set")
def test_a_real_verifier_trains_loads_and_scores(tmp_path):
    config = _config(tmp_path, base_model_path=os.environ["PII_TEST_VERIFIER_BASE"],
                     max_steps=2, batch_size=4)
    summary = training.train_verifier(config, Pipeline())
    assert summary["steps"] == 2
    verifier = LocalVerifier(summary["model"])
    assert verifier.name.startswith("verifier/v1@")
    text = "Order number 123-45-6789 shipped."
    score = verifier.score(text, 13, 24, "US_SSN")
    assert 0.0 <= score <= 1.0
