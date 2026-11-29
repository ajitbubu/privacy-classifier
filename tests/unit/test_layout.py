"""The package layout after the engine spec §3.1 (gap T35): the entry points operators and
deploy files use still work, nothing is left at the old flat paths, and the evaluation data
lives in data/ with its gates in config/."""

import importlib
import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "pii_app"
PACKAGES = ("extract", "detectors", "resolution", "policy", "audit", "transform", "api", "store",
            "jobs", "connectors", "train", "eval")
TOP = {"__init__.py", "cli.py", "worker.py", "pipeline.py", "schema.py", "settings.py",
       "providers.py", "server.py"}


# gap T35a
def test_the_entry_points_are_where_operators_call_them():
    from fastapi import FastAPI

    api = importlib.import_module("pii_app.api")
    assert isinstance(api.app, FastAPI)  # `uvicorn pii_app.api:app`
    importlib.import_module("pii_app.worker").main  # `python -m pii_app.worker`
    importlib.import_module("pii_app.cli").main  # `privacy-scan`
    # `uvicorn pii_app.server:create_app --factory` (serve S1)
    importlib.import_module("pii_app.server").create_app
    help_text = subprocess.run([sys.executable, "-m", "pii_app.cli", "migrate", "--help"],
                               capture_output=True, text=True, check=True).stdout
    assert "usage" in help_text


# gap T35a
def test_only_the_entry_points_and_shared_contracts_stay_at_the_top():
    assert {p.name for p in SRC.glob("*.py")} == TOP
    for package in PACKAGES:
        assert (SRC / package / "__init__.py").is_file(), package
    assert (SRC / "store" / "migrations" / "env.py").is_file()
    assert not (SRC / "migrations").exists()


# gap T35b
def test_the_evaluation_data_and_gates_have_their_own_folders():
    from pii_app.eval import evaluate
    from pii_app.train.datagen import in_gold_directory

    for folder in ("gold/rules", "gold/model", "benign"):
        gold = json.loads((ROOT / "data" / folder / "gold.json").read_text())
        corpus = {p.name for p in (ROOT / "data" / folder / "corpus").iterdir()}
        assert gold and set(gold) == corpus, folder
        assert in_gold_directory(ROOT / "data" / folder / "corpus" / "x.txt")
    assert evaluate.GATES == ROOT / "config" / "eval_gates.yaml"
    assert set(yaml.safe_load(evaluate.GATES.read_text())) == {
        "recall_high_risk_min", "precision_all_min", "benign_doc_flag_rate_max",
        "per_source_f1_max_gap",
        "release_regression_tolerance", "release_limits_enforced_from"}  # gap T66: the release gate
    assert not (ROOT / "tests" / "eval").exists()


# gap T35b: the example configurations are what the code reads.
def test_the_example_configurations_load():
    from pii_app.detectors.detect import DEFAULT_GLINER_LABELS
    from pii_app.detectors.model_labels import labels_hash, load_labels
    from pii_app.train import finetune
    from pii_app.train import verifier as verifier_training

    labels = load_labels(str(ROOT / "config/labels.example.yaml"))
    assert labels == DEFAULT_GLINER_LABELS  # the built-in configuration, written out
    assert labels_hash(labels) == labels_hash(DEFAULT_GLINER_LABELS)
    assert finetune.load_config(ROOT / "config/train.example.yaml").lora_r == 8
    assert verifier_training.load_config(ROOT / "config/verifier.example.yaml").reviews == []


# gap T35c: tests in unit/ (in-process) and integration/ (a real model, PostgreSQL, a local
# server or a spawned process), synthetic fixtures in fixtures/.
def test_tests_are_split_by_what_they_reach():
    tests = ROOT / "tests"
    assert sorted(p.name for p in tests.iterdir() if p.name != "__pycache__") == [
        "fixtures", "integration", "unit"]
    unit = {p.name for p in (tests / "unit").glob("test_*.py")}
    integration = {p.name for p in (tests / "integration").glob("test_*.py")}
    assert not unit & integration
    assert {"test_model_integration.py", "test_store.py", "test_sql_connector.py",
            "test_transform.py", "test_scheduler.py", "test_watch.py"} <= integration
    assert (tests / "fixtures" / "extract_baseline.json").is_file()
    from pii_app.train.datagen import in_gold_directory

    assert in_gold_directory(tests / "fixtures" / "x.jsonl")
