"""The regulatory coverage matrix (gap T85): every regulated category has entities and a status,
every detected entity a detector, and "measured" means enough gold to state a precision."""

from collections import Counter

from pii_app.eval import regulatory
from pii_app.policy import policy


# gap T85
def test_the_matrix_has_no_problems():
    assert regulatory.problems(regulatory.load_matrix(), regulatory.emitted_entities(),
                               regulatory.gold_counts()) == []


# gap T85
def test_each_problem_kind_is_reported():
    gdpr = regulatory.Category("GDPR", "x", ("NOPE",), "detected", None, "")
    assert "GDPR x: NOPE is not a policy entity" in regulatory.problems([gdpr], set(), Counter())
    url = regulatory.Category("HIPAA", "URLs", ("PRIVATE_URL",), "detected", None, "")
    assert "HIPAA URLs: PRIVATE_URL has no detector" in regulatory.problems([url], set(), Counter())
    thin = regulatory.Category("GDPR", "y", ("EMAIL",), "measured", None, "")
    assert "GDPR y: EMAIL has 3 gold, measured needs 20" in regulatory.problems(
        [thin], {"EMAIL"}, Counter({"EMAIL": 3}))
    planned = regulatory.Category("GDPR", "z", ("FR_NIR",), "planned", None, "")
    assert "GDPR z: planned needs a task" in regulatory.problems([planned], set(), Counter())
    odd = regulatory.Category("GDPR", "w", ("EMAIL",), "maybe", None, "")
    assert "GDPR w: unknown status maybe" in regulatory.problems([odd], {"EMAIL"}, Counter())
    # a planned entity may be a new name, and needs no detector yet
    later = regulatory.Category("GDPR", "v", ("FR_NIR",), "planned", "T88", "")
    assert regulatory.problems([later], set(), Counter()) == []


# gap T85
def test_every_policy_framework_and_entity_is_in_the_matrix():
    matrix = regulatory.load_matrix()
    assert set(policy.FRAMEWORKS) <= {c.framework for c in matrix}
    listed = {e for c in matrix for e in c.entities}
    assert set(policy.ENTITY_TRAITS) <= listed


# gap T85
def test_the_report_prints_every_framework(capsys):
    assert regulatory.main([]) == 0
    out = capsys.readouterr().out
    for framework in policy.FRAMEWORKS:
        assert framework in out
