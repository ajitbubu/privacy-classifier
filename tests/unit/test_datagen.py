"""Synthetic training data (gap T28a): exact span offsets, the asked share of hard
negatives, the same output for the same seed, GLiNER2 label names only, and nothing shared
with the evaluation corpora in data/gold and data/benign."""

import dataclasses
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
            assert value == value.strip()
            assert "\n" not in value or span["label"] == "address"  # gap T109: a card's two lines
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
            assert any(street.upper() in address.upper() for street in datagen.STREETS)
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
    counts = json.loads(printed)
    assert {k: counts[k] for k in ("documents", "hard_negatives", "spans")} == {
        "documents": 40, "hard_negatives": 10, "spans": sum(len(d["spans"]) for d in lines)}
    # gap T82d: counts per label and per family, nothing else
    assert sum(counts["labels"].values()) == counts["spans"]
    assert sum(counts["families"].values()) == 40
    assert counts["labels"]["person"] == sum(s["label"] == "person" for d in lines for s in d["spans"])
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


# --- The held-out dev split (gap T80b) ------------------------------------------------------

def _pool_values(pools: datagen.Pools) -> set[str]:
    values: set[str] = set()
    for field in dataclasses.fields(pools):
        value = getattr(pools, field.name)
        if isinstance(value, tuple):
            value = value[:1]  # a city, not its codes
        values |= {item[0] if isinstance(item, tuple) else item for item in value}
    return values


def _word(value: str):
    import re

    return re.compile(rf"(?<![\w']){re.escape(value)}(?![\w'])", re.IGNORECASE)


# gap T80b: no dev value is a training value, an evaluation value, or in any corpus text
def test_dev_values_are_in_no_training_data_and_no_evaluation_corpus():
    import re

    dev, train = _pool_values(datagen.DEV), _pool_values(datagen.TRAIN)
    assert not dev & train
    builder = _eval_builder()
    evaluation_pools = {value for name in dir(builder) if re.fullmatch(r"[A-Z_]+", name)
                        and isinstance(getattr(builder, name), list)
                        for value in getattr(builder, name) if isinstance(value, str)}
    assert not {v.casefold() for v in dev} & {v.casefold() for v in evaluation_pools}
    texts = [path.read_text(encoding="utf-8")
             for folder in (DATA / "gold" / "rules" / "corpus", DATA / "gold" / "model" / "corpus",
                            DATA / "benign" / "corpus")
             for path in folder.iterdir()]
    texts += [d["text"] for d in datagen.generate(3000, 0.25, seed=11)]
    for value in sorted(dev):
        pattern = _word(value.removeprefix("the "))
        assert not any(pattern.search(text) for text in texts), value


# gap T80b: the dev split has the training families, ids of its own and DEV's values only
def test_the_dev_split_is_marked_and_draws_only_dev_values():
    dev = list(datagen.generate(400, 0.25, seed=3, split="dev"))
    assert all(d["doc_id"].startswith("d-") and d["meta"]["split"] == "dev" for d in dev)
    assert {d["meta"]["family"] for d in dev} == {d["meta"]["family"] for d in DOCS}
    assert all("split" not in d["meta"] for d in DOCS)  # training documents are as before
    for d in dev:
        for span in d["spans"]:
            value = d["text"][span["start"]:span["end"]]
            assert value and value == value.strip()
            if span["label"] == "first_name":  # a card prints names in capitals (gap T109)
                assert value in {name.upper() for name in datagen.DEV.first} | set(datagen.DEV.first)
            if span["label"] == "last_name":
                assert value in {name.upper() for name in datagen.DEV.last} | set(datagen.DEV.last)
            if span["label"] == "city":
                assert value in {datagen.DEV.city_in[0], datagen.DEV.city_us[0],
                                 datagen.DEV.city_uk[0], *(c for c, _, _ in datagen.DEV.card_places)}
    train_texts = "\n".join(d["text"] for d in DOCS)
    assert not any(_word(name).search(train_texts) for name in datagen.DEV.first)


# gap T80b
def test_the_command_writes_the_dev_split_and_never_under_gold(tmp_path, monkeypatch, capsys):
    import sys

    from pii_app.cli import main

    out = tmp_path / "dev.jsonl"
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "datagen", "--dev", "--n", "20",
                                      "--out", str(out)])
    main()
    lines = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert lines == list(datagen.generate(20, 0.25, seed=1, split="dev"))
    assert not any(name in capsys.readouterr().out for name in datagen.DEV.first)
    with pytest.raises(ValueError, match="evaluation directory"):
        datagen.write(DATA / "gold" / "dev.jsonl", 3, split="dev")


# gap T82a: a bank is named beside an account and never labelled; notices name one with no span
def test_banks_are_named_beside_accounts_and_never_labelled():
    documents = list(datagen.generate(1500, 0.3, 9))
    by_family: dict[str, list[dict]] = {}
    for document in documents:
        by_family.setdefault(document["meta"]["family"], []).append(document)
    for family in ("bank_letter", "statement"):
        assert by_family[family]
        for d in by_family[family]:
            bank = next(b for b in datagen.INSTITUTIONS if b in d["text"])
            labelled = [d["text"][s["start"]:s["end"]] for s in d["spans"]]
            assert "account_number" in {s["label"] for s in d["spans"]}
            assert not any(bank in value or value in bank for value in labelled)
    notices = by_family["bank_notice"]
    assert notices and all(d["spans"] == [] and d["meta"]["hard_negative"] for d in notices)
    assert all(any(b in d["text"] for b in datagen.INSTITUTIONS) for d in notices)
    assert len({d["text"].split()[1] for d in notices}) > 1  # more than one layout


# gap T82a: the banks are not the evaluation corpora's (Northwind Savings is the gold letters')
def test_the_banks_are_in_no_evaluation_document():
    from pii_app.eval.evaluate import ROOT

    texts = [path.read_text(encoding="utf-8") for folder in ("data/gold/model/corpus", "data/benign/corpus",
                                                              "data/gold/rules/corpus")
             for path in (ROOT / folder).rglob("*") if path.is_file()]
    names = datagen.INSTITUTIONS + datagen.DEV.institutions
    assert texts and not [name for name in names if any(name in text for text in texts)]
    assert not set(names) & set(_eval_builder().ORGANISATIONS)


# gap T82b: emails in several forms (a birth year, no digits) beside labelled dates
def test_intake_forms_put_emails_beside_dates():
    import re

    intakes = [d for d in datagen.generate(1500, 0.3, 9) if d["meta"]["family"] == "intake"]
    assert intakes
    emails = [d["text"][s["start"]:s["end"]] for d in intakes for s in d["spans"]
              if s["label"] == "email"]
    assert any(re.search(r"(19|20)\d\d@", e) for e in emails)
    assert any(not re.search(r"\d", e) for e in emails)
    for d in intakes:
        assert {"email", "date", "date_of_birth"} <= {s["label"] for s in d["spans"]}


# gap T82c: a password and a card security code in one document, the code by its other names
def test_a_security_code_beside_a_password():
    found = [d for d in datagen.generate(1500, 0.3, 9) if d["meta"]["family"] == "card_and_password"]
    assert found
    for d in found:
        assert {"password", "card_cvv", "card_number"} <= {s["label"] for s in d["spans"]}
    names = {name for d in found for name in ("CVV", "CVC", "CSC", "security code") if name in d["text"]}
    assert len(names) >= 3


# gap T82d: each family's share is explicit; a weight of 0 leaves a family out
def test_family_weights(monkeypatch):
    assert set(datagen.WEIGHTS) == {f.__name__.lstrip("_")
                                   for f in datagen.PERSON_FAMILIES + datagen.NEGATIVE_FAMILIES}
    monkeypatch.setitem(datagen.WEIGHTS, "chat", 0.0)
    monkeypatch.setitem(datagen.WEIGHTS, "intake", 40.0)  # gap T109: more families since
    families = [d["meta"]["family"] for d in datagen.generate(400, 0.0, 2)]
    assert "chat" not in families and families.count("intake") > 200


# --- Identity cards as OCR reads them (gap T109) --------------------------------------------

def _cards(family, count=200, seed=5):
    v = datagen.Values(__import__("random").Random(seed))
    return [family(v)[1] for _ in range(count)]


# gap T109: a licence names its number, both names, birth date, the two dates and an address
# over two lines; values exact, each a whole word, labels often damaged or lost
def test_a_licence_as_ocr_reads_it():
    import re

    lost = 0
    for doc in _cards(datagen._us_licence):
        text = doc.text
        labels = [s["label"] for s in doc.spans]
        for label in ("drivers_license_number", "first_name", "last_name", "date_of_birth",
                      "address", "street_address", "city", "state_or_region", "postal_code",
                      "gender"):
            assert labels.count(label) == 1, label
        assert labels.count("date") == 2
        for span in doc.spans:  # the model takes whole words: no value starts or ends inside one
            assert not re.match(r"\w", text[span["start"] - 1:span["start"]] or " "), span
            assert not re.match(r"\w", text[span["end"]:span["end"] + 1] or " "), span
        address = next(text[s["start"]:s["end"]] for s in doc.spans if s["label"] == "address")
        assert address.count("\n") == 1
        lost += not re.search(r"(?i)\bDOB\b", text)
    assert 20 < lost < 180  # some cards keep the label, some lose it


# gap T109
def test_identity_cards_and_passports_label_their_number_by_kind():
    docs = _cards(datagen._id_document)
    kinds = {"passport_number" if "PASSPORT" in d.text else "national_id_number" for d in docs}
    assert kinds == {"passport_number", "national_id_number"}
    for d in docs:
        labels = [s["label"] for s in d.spans]
        assert {"first_name", "last_name", "date_of_birth", "nationality", "gender"} <= set(labels)
        assert ("passport_number" in labels) == ("PASSPORT" in d.text)


# gap T109: a card's back has no person on it
def test_a_card_back_is_a_negative():
    assert all(not d.spans for d in _cards(datagen._card_back, 30))
    assert datagen._card_back in datagen.NEGATIVE_FAMILIES


# gap T109: the card places are not the evaluation corpora's, the OCR bench's or the specimens'
def test_card_places_are_in_no_evaluation_document():
    bench = (Path(__file__).resolve().parents[2] / "bench" / "ocr" / "small_images.py").read_text()
    texts = [path.read_text(encoding="utf-8").upper()
             for folder in (DATA / "gold" / "rules" / "corpus", DATA / "gold" / "model" / "corpus",
                            DATA / "benign" / "corpus") for path in folder.iterdir()]
    for city, _, _ in datagen.CARD_PLACES + datagen.DEV.card_places:
        assert not _word(city).search(bench) and city not in ("NEW CASTLE", "TRENTON")
        assert not any(_word(city).search(text) for text in texts), city


# gap T109: `datagen --weights` changes some families' shares for one file
def test_weights_for_one_file(tmp_path, monkeypatch, capsys):
    import sys

    from pii_app.cli import main

    with pytest.raises(ValueError, match="unknown families"):
        list(datagen.generate(5, weights={"no_such": 1.0}))
    with pytest.raises(ValueError, match="never negative"):
        list(datagen.generate(5, weights={"chat": -1.0}))
    families = [d["meta"]["family"] for d in datagen.generate(
        300, 0.0, 2, weights={"chat": 0.0, "us_licence": 30.0})]
    assert "chat" not in families and families.count("us_licence") > 100
    assert datagen.WEIGHTS["chat"] == 1.0  # the defaults are unchanged
    out = tmp_path / "t.jsonl"
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "datagen", "--n", "40", "--out", str(out),
                                      "--weights", "bank_letter=0, us_licence=20"])
    main()
    counts = json.loads(capsys.readouterr().out)
    assert "bank_letter" not in counts["families"] and counts["families"]["us_licence"] > 10
