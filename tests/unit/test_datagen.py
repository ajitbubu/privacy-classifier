"""Synthetic training data (gap T28a): exact span offsets, the asked share of hard
negatives, the same output for the same seed, GLiNER2 label names only, and nothing shared
with the evaluation corpora in data/gold and data/benign."""

import json
from pathlib import Path

import pytest

from pii_app.detectors.detect import _GLINER_ALL
from pii_app.train import datagen

DATA = Path(__file__).resolve().parents[2] / "data"  # gap T35b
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
    from pii_app.eval import build_corpus

    return build_corpus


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
                  for folder in (DATA / "gold" / "rules" / "corpus",
                                 DATA / "gold" / "model" / "corpus", DATA / "benign" / "corpus")
                  for path in folder.iterdir()}
    assert not evaluation & {d["text"] for d in DOCS}


# gap T28a
def test_training_data_is_never_written_under_an_evaluation_directory(tmp_path):
    for gold in (DATA / "gold" / "train.jsonl", DATA / "benign" / "x.jsonl",
                 Path(__file__).resolve().parents[1] / "fixtures" / "x.jsonl"):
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


# gap T67: an organisation's address, invoice dates and places with no person are taught as
# not personal; the same address forms are labelled when they are a person's
def test_organisations_addresses_dates_and_places_are_negatives():
    documents = list(datagen.generate(600, 0.4, 3))
    by_family: dict[str, list[dict]] = {}
    for document in documents:
        by_family.setdefault(document["meta"]["family"], []).append(document)
    for family in ("supplier", "operations"):
        assert by_family[family] and all(d["spans"] == [] and d["meta"]["hard_negative"]
                                         for d in by_family[family])
    assert all("Registered office:" in d["text"] for d in by_family["supplier"])
    for invoice in by_family["invoice"]:
        first_line = invoice["text"].split("\n")[0]
        assert any(street in first_line for street in datagen.STREETS)  # the supplier's
        assert all(span["start"] > len(first_line) for span in invoice["spans"])
        assert "address" in {span["label"] for span in invoice["spans"]}  # the customer's


def test_the_trade_cities_are_in_no_evaluation_document():
    from pii_app.eval.evaluate import ROOT

    texts = [path.read_text(encoding="utf-8") for folder in ("data/gold/model/corpus", "data/benign/corpus",
                                                              "data/gold/rules/corpus")
             for path in (ROOT / folder).rglob("*") if path.is_file()]
    assert texts and not [city for city in datagen.TRADE_CITIES if any(city in text for text in texts)]


# gap T68: an organisation's premises and trading hours are not personal data
def test_branch_listings_are_negatives_in_several_layouts():
    branches = [d for d in datagen.generate(1500, 0.5, 5) if d["meta"]["family"] == "branches"]
    assert branches and all(d["spans"] == [] and d["meta"]["hard_negative"] for d in branches)
    assert all(any(street in d["text"] for street in datagen.STREETS) for d in branches)
    assert {d["text"].split()[0] for d in branches} >= {"Branch", "Find"}  # more than one layout


# gap T77: the identifiers lora-5 mistyped are taught by the model's own label for their kind;
# a UPI handle, a vehicle number and a reference are left unlabelled; a tax ID is not SSN-shaped
def test_identifiers_are_labelled_by_their_kind():
    import random
    import re

    from pii_app.train.datagen import Values, _fleet, _identity, _india_kyc, _us_tax

    v = Values(random.Random(7))
    for _ in range(20):
        _, kyc = _india_kyc(v)
        labels = [(s["label"], kyc.text[s["start"]:s["end"]]) for s in kyc.spans]
        assert [label for label, _ in labels].count("national_id_number") == 4
        assert not any("@" in value or re.fullmatch(r"[A-Z]{2}\d{2}[A-Z]{2}\d{4}", value)
                       for _, value in labels)
        _, tax = _us_tax(v)
        assert [s["label"] for s in tax.spans] == ["person", "national_id_number", "tax_id"]
        _, fleet = _fleet(v)
        assert fleet.spans == []
        _, ident = _identity(v)
        [taxpayer] = [ident.text[s["start"]:s["end"]] for s in ident.spans if s["label"] == "tax_id"]
        assert not re.fullmatch(r"\d{3}-\d{2}-\d{4}T?", taxpayer)


# gap T77: no unlabelled bare reference number shaped like an account (10-14 digits) beside the
# identifiers, and a chat names an account, labelled
def test_no_account_shaped_reference_is_left_unlabelled_and_chats_name_an_account():
    import random
    import re

    from pii_app.train.datagen import Values, _chat, _india_kyc, _us_tax

    v = Values(random.Random(11))
    for _ in range(20):
        for family in (_india_kyc, _us_tax):
            _, doc = family(v)
            covered = {i for s in doc.spans for i in range(s["start"], s["end"])}
            for match in re.finditer(r"(?<![\d-])\d{10,14}(?![\d-])", doc.text):
                assert match.start() in covered
        _, chat = _chat(v)
        assert "account_number" in [s["label"] for s in chat.spans]
