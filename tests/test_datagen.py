"""Synthetic training data (gap T28a): exact span offsets, the asked share of hard
negatives, the same output for the same seed, GLiNER2 label names only, and nothing shared
with the evaluation corpora in tests/eval."""

import importlib.util
import json
from pathlib import Path

import pytest

from pii_app.detectors.detect import _GLINER_ALL
from pii_app.train import datagen

EVAL = Path(__file__).parent / "eval"
ADDRESS_PARTS = {"street_address", "city", "state_or_region", "postal_code"}
# gap T34: the labels no corpus measured before.
MORE_LABELS = {
    "first_name", "last_name", "nationality", "country", "national_id_number",
    "drivers_license_number", "tax_id", "card_expiry", "card_cvv", "iban", "routing_number",
    "password", "api_key", "ip_address", "age", "gender", "ethnicity", "religion",
    "medical_condition", "medication", "trade_union_membership", "veteran_status",
    "political_affiliation", "sexual_orientation", "citizenship_or_immigration_status",
    "criminal_record", "alias"}
DOCS = list(datagen.generate(400, 0.25, seed=3))


def _eval_builder():
    spec = importlib.util.spec_from_file_location("pii_eval_build", EVAL / "build_corpus.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _values(document: dict, label: str) -> list[str]:
    return [document["text"][s["start"]:s["end"]] for s in document["spans"] if s["label"] == label]


# gap T28a
def test_every_span_is_exactly_the_value_it_labels():
    labels = set()
    for document in DOCS:
        text, last_end = document["text"], 0
        whole = [(s["start"], s["end"]) for s in document["spans"] if s["label"] == "address"]
        for span in sorted(document["spans"], key=lambda s: (s["start"], -s["end"])):
            value = text[span["start"]:span["end"]]
            assert 0 <= span["start"] < span["end"] <= len(text)
            assert value == value.strip() and "\n" not in value
            labels.add(span["label"])
            if span["label"] in ADDRESS_PARTS:  # a part lies inside one whole address
                assert any(start <= span["start"] and span["end"] <= end for start, end in whole)
            else:  # everything else is in order and does not overlap
                assert last_end <= span["start"]
                last_end = span["end"]
        for start, end in whole:
            parts = [text[s["start"]:s["end"]] for s in document["spans"]
                     if s["label"] in ADDRESS_PARTS and start <= s["start"] and s["end"] <= end]
            assert len(parts) >= 3 and text[start:end].startswith(parts[0])
        for person in _values(document, "person"):
            first, last = person.split()
            assert first in datagen.FIRST and last in datagen.LAST
        for email in _values(document, "email"):
            assert email.count("@") == 1 and email.split("@")[1] in ("example.org", "example.net")
        for card in _values(document, "card_number"):
            assert datagen._luhn(card.replace(" ", ""))
        for address in _values(document, "address"):
            assert any(street in address for street in datagen.STREETS)
    assert labels <= set(_GLINER_ALL)  # the model's own label names
    assert labels == {"person", "email", "phone_number", "address", "date_of_birth", "date",
                      "account_number", "card_number", "passport_number", "username",
                      *ADDRESS_PARTS, *MORE_LABELS}


# gap T28a
def test_the_asked_share_are_hard_negatives_with_no_span():
    negatives = [d for d in DOCS if d["meta"]["hard_negative"]]
    assert len(DOCS) == 400 and len(negatives) == 100
    assert all(d["spans"] == [] and "@" not in d["text"] for d in negatives)
    assert all(d["spans"] for d in DOCS if not d["meta"]["hard_negative"])
    families = {d["meta"]["family"] for d in DOCS}
    assert families == {f.__name__.lstrip("_")
                        for f in datagen.PERSON_FAMILIES + datagen.NEGATIVE_FAMILIES}
    assert all(d["meta"]["synthetic"] is True and d["meta"]["lang"] == "en" for d in DOCS)
    assert [d["doc_id"] for d in DOCS[:2]] == ["s-000001", "s-000002"]
    # The look-alikes the stock model got wrong are there, unlabelled.
    text = "\n".join(d["text"] for d in negatives)
    assert "status=500" in text and "FEATURE_SEARCH=" in text and "ISBN 978-" in text
    assert "Passwords must have at least" in text  # gap T34: talk of secrets, none present
    assert len(list(datagen.generate(10, 0))) == 10
    assert all(d["meta"]["hard_negative"] for d in datagen.generate(4, 1))


# gap T28a
def test_the_same_seed_gives_the_same_documents():
    assert list(datagen.generate(50, 0.25, seed=3)) == list(datagen.generate(50, 0.25, seed=3))
    assert list(datagen.generate(50, 0.25, seed=3)) != list(datagen.generate(50, 0.25, seed=4))
    for bad in ((0, 0.25), (5, -0.1), (5, 1.5)):
        with pytest.raises(ValueError):
            list(datagen.generate(*bad))


# gap T28a: training data and evaluation data stay apart (plan R-TRN-3)
def test_nothing_is_shared_with_the_evaluation_corpora():
    builder = _eval_builder()
    assert not set(datagen.FIRST) & (set(builder.FIRST) | set(builder.MODEL_FIRST))
    assert not set(datagen.LAST) & (set(builder.LAST) | set(builder.MODEL_LAST))
    assert not set(datagen.STREETS) & set(builder.STREETS)
    assert not set(datagen.ORGANISATIONS) & set(builder.ORGANISATIONS)
    # gap T34: the same for the values of the other labels.
    for ours, theirs in (("NATIONALITIES", "EVAL_NATIONALITIES"), ("COUNTRIES", "EVAL_COUNTRIES"),
                         ("WORDS", "EVAL_WORDS"), ("RELIGIONS", "EVAL_RELIGIONS"),
                         ("ETHNICITIES", "EVAL_ETHNICITIES"), ("CONDITIONS", "EVAL_CONDITIONS"),
                         ("MEDICATIONS", "EVAL_MEDICATIONS"), ("UNIONS", "EVAL_UNIONS"),
                         ("PARTIES", "EVAL_PARTIES"), ("STATUSES", "EVAL_STATUSES"),
                         ("OFFENCES", "EVAL_OFFENCES"), ("ALIASES", "EVAL_ALIASES")):
        assert not set(getattr(datagen, ours)) & set(getattr(builder, theirs)), ours
    evaluation = {path.read_text(encoding="utf-8")
                  for folder in ("corpus", "model_corpus", "benign_corpus")
                  for path in (EVAL / folder).iterdir()}
    assert not evaluation & {d["text"] for d in DOCS}


# gap T28a
def test_training_data_is_never_written_under_an_evaluation_directory(tmp_path):
    for gold in (EVAL / "train.jsonl", EVAL / "model_corpus" / "x.jsonl",
                 Path(__file__).parent / "golden" / "x.jsonl"):
        assert datagen.in_gold_directory(gold)
        with pytest.raises(ValueError, match="evaluation directory"):
            datagen.write(gold, 3)
        assert not gold.exists()
    assert not datagen.in_gold_directory(tmp_path / "train.jsonl")


# gap T28a
def test_the_command_writes_jsonl_and_prints_counts_only(tmp_path, monkeypatch, capsys):
    import sys

    from pii_app.cli import main

    out = tmp_path / "synthetic" / "train.jsonl"
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "datagen", "--n", "40", "--seed", "3",
                                      "--out", str(out)])
    main()
    printed = capsys.readouterr().out
    lines = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert lines == list(datagen.generate(40, 0.25, seed=3))
    assert json.loads(printed) == {"documents": 40, "hard_negatives": 10,
                                   "spans": sum(len(d["spans"]) for d in lines)}
    assert not any(name in printed for name in datagen.FIRST)  # no document text
