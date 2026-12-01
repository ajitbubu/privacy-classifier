"""Gold for what was unmeasured (gap T86): 20 labelled gold per identifier rule in the rules
corpus, and a special-category corpus with linked and unlinked sentences. All generated."""

import json
import random

from pii_app.eval import build_corpus, regulatory
from pii_app.eval.build_corpus import EVAL_CONDITIONS, EVAL_MEDICATIONS, EVAL_RELIGIONS

ROOT = regulatory.ROOT
IDENTIFIER_ENTITIES = ("CA_SIN", "UK_NHS_NUMBER", "UK_NATIONAL_INSURANCE_NUMBER",
                       "AU_MEDICARE_NUMBER", "BR_CPF", "SG_NRIC", "JP_MY_NUMBER", "DEVICE_IMEI",
                       "IN_VOTER_ID", "ROUTING_NUMBER", "DRIVERS_LICENSE", "TAX_ID")


# gap T86
def test_new_documents_do_not_shift_the_existing_ones():
    state = build_corpus.rng.getstate()
    build_corpus.id_docs(random.Random(build_corpus.ID_SEED))
    build_corpus.sensitive_docs()
    assert build_corpus.rng.getstate() == state  # docs 00-39 keep their bytes
    model_gold = json.loads((ROOT / "data/gold/model/gold.json").read_text())
    assert {name: [list(i) for i in sorted(items)] for name, _, items in build_corpus.model_docs()} \
        == model_gold


# gap T86
def test_every_identifier_rule_has_20_gold():
    counts = regulatory.gold_counts()
    for entity in IDENTIFIER_ENTITIES:
        assert counts[entity] >= 20, entity


# gap T86
def test_generated_identifiers_pass_their_checks():
    items = [item for _, _, gold in build_corpus.id_docs(random.Random(build_corpus.ID_SEED))
             for item in gold]
    assert {entity for entity, _ in items} >= set(IDENTIFIER_ENTITIES) | {"BANK_ACCOUNT"}
    assert len(items) == len(set(items))  # no value repeated


# gap T86
def test_sensitive_gold_is_linked_only():
    gold = json.loads((ROOT / "data/gold/sensitive/gold.json").read_text())
    assert sum(len(v) for v in gold.values()) == 16 * 20
    bodies = "".join(p.read_text() for p in (ROOT / "data/gold/sensitive/corpus").iterdir())
    for word in EVAL_CONDITIONS + EVAL_MEDICATIONS + EVAL_RELIGIONS:  # own word lists
        assert word not in bodies, word


# gap T86
def test_the_sensitive_report_scores_every_category(capsys):
    from pii_app.eval import sensitive_eval
    assert sensitive_eval.main([]) == 0
    out = capsys.readouterr().out
    for entity in build_corpus.SENSITIVE_VALUES:
        assert entity in out
