"""Merge step (gap T24): where a model finding overlaps another finding of the same
entity, one is kept and the other dropped. Evidence beats the model, then the longer
span, then a rule over the model, then the higher score. Across entities (gap T37) only a
model finding that adds nothing to a rule finding with evidence on the same span goes."""

from pii_app.detectors.merge import merge
from pii_app.jobs import jobs
from pii_app.pipeline import Pipeline
from pii_app.schema import Anchor, Detection, Document, Segment
from pii_app.settings import Settings


def rule(start, end, entity="PHONE", validation="format_candidate"):
    return Detection(segment_id="s1", start=start, end=end, entity=entity,
                     detector="rules/0.6.0", validation=validation)


def model(start, end, entity="PHONE", score=0.9, detector="fake-model/1",
          validation="model_candidate"):
    return Detection(segment_id="s1", start=start, end=end, entity=entity, detector=detector,
                     score=score, validation=validation)


# gap T24
def test_a_rule_finding_with_evidence_beats_a_longer_model_finding():
    for evidence in ("india_mobile_format_and_label", "luhn_pass_not_issuance_verified",
                     "checksum_pass_not_issuance_verified", "dictionary_checksum_pass"):
        labelled = rule(4, 14, validation=evidence)
        assert merge([labelled, model(0, 14)]) == [labelled]
        assert merge([model(0, 14), labelled]) == [labelled]


# gap T24
def test_without_evidence_the_longer_span_wins():
    short_rule, long_model = rule(4, 14), model(0, 14)
    assert merge([short_rule, long_model]) == [long_model]
    long_rule, short_model = rule(0, 14), model(4, 14)
    assert merge([long_rule, short_model]) == [long_rule]
    # A failed checksum is not evidence.
    failed = rule(4, 14, validation="luhn_failed_review_possible_ocr")
    assert merge([failed, long_model]) == [long_model]


# gap T24
def test_at_equal_length_a_rule_beats_the_model_and_the_higher_score_wins():
    same_rule, same_model = rule(0, 10), model(0, 10, score=0.99)
    assert merge([same_model, same_rule]) == [same_rule]
    low, high = model(0, 10, score=0.6), model(2, 12, score=0.8, detector="other-model/1")
    assert merge([low, high]) == [high]
    review = model(0, 10, score=0.3, validation="model_candidate_below_threshold_needs_review")
    assert merge([review, same_rule]) == [same_rule]


# gap T24
def test_other_findings_are_left_alone():
    # Another entity: a scan keeps the selected types later, so neither may be dropped.
    email, address = rule(5, 20, entity="EMAIL"), model(0, 40, entity="ADDRESS")
    assert merge([email, address]) == [email, address]
    # Two rule findings are never merged, also when a model finding is elsewhere.
    one, two, far = rule(0, 10), rule(5, 15), model(30, 40)
    assert merge([one, two, far]) == [one, two, far]
    # No overlap (touching spans do not overlap); the order given is kept.
    left, right = model(0, 10), rule(10, 20)
    assert merge([right, left]) == [right, left]
    # Rules only: nothing to do.
    only = [rule(0, 10), rule(0, 10, entity="EMAIL")]
    assert merge(only) is only


# gap T24
def test_one_winner_drops_every_model_finding_it_overlaps():
    winner = rule(10, 20, validation="format_and_label_only")
    assert merge([model(5, 12), winner, model(18, 30), model(40, 50)]) == [winner, model(40, 50)]


class FakeModel:
    name = "fake-model/1"

    def __init__(self, *spans):
        self.spans = spans

    def detect(self, segment):
        return [model(start, end, entity) for start, end, entity in self.spans]


def scan(text, *spans):
    document = Document(filename="t.txt", extension=".txt", segments=[
        Segment(id="s1", text=text, method="test", anchor=Anchor(path="test"))])
    pipeline = Pipeline(model_detector=FakeModel(*spans), model_revision="test")
    return [(f.entity, text[f.start:f.end], f.detector) for f in pipeline.scan_document(document)]


# gap T24
def test_a_scan_stores_one_finding_per_overlap():
    text = "write to asha.rao7@example.com today"
    start = text.index("asha")
    found = scan(text, (start, start + 21, "EMAIL"), (0, 5, "PERSON"))
    assert found == [("EMAIL", "asha.rao7@example.com", "rules/0.6.0"),
                     ("PERSON", "write", "fake-model/1")]

    # A labelled Indian mobile number survives Strict mode; the model's longer span must
    # not replace it.
    text = "mobile: 9876543210 ok"
    found = scan(text, (0, 18, "PHONE"))
    assert found == [("PHONE", "9876543210", "rules/0.6.0")]


# gap T37
def test_a_model_finding_that_adds_nothing_to_a_certain_rule_finding_is_dropped():
    licence = rule(17, 31, entity="DRIVERS_LICENSE", validation="label_and_us_state_format")
    assert merge([licence, model(17, 31, entity="LICENSE_NUMBER")]) == [licence]
    assert merge([model(17, 31, entity="LICENSE_NUMBER"), licence]) == [licence]
    expiry = rule(5, 10, entity="CARD_EXPIRY", validation="format_and_label_only")
    assert merge([expiry, model(5, 10, entity="PRIVATE_DATE")]) == [expiry]


# gap T37: every other finding of another entity stays.
def test_a_model_finding_of_another_entity_is_kept_when_it_could_matter():
    licence = rule(17, 31, entity="DRIVERS_LICENSE", validation="label_and_us_state_format")
    # The scan does not keep the rule finding's type: the model's is the only one left.
    both = [licence, model(17, 31, entity="LICENSE_NUMBER")]
    assert merge(both, selected={"LICENSE_NUMBER"}) == both
    assert merge(both, selected={"LICENSE_NUMBER", "DRIVERS_LICENSE"}) == [licence]
    # Not exactly the same span.
    for other in (model(13, 31, entity="LICENSE_NUMBER"), model(17, 30, entity="LICENSE_NUMBER")):
        assert merge([licence, other]) == [licence, other]
    # A rule finding without evidence decides nothing.
    bare = rule(17, 31, entity="DRIVERS_LICENSE", validation="format_candidate")
    assert merge([bare, model(17, 31, entity="LICENSE_NUMBER")]) == [
        bare, model(17, 31, entity="LICENSE_NUMBER")]
    # A higher tier, or a policy trait the rule finding's entity lacks, is never dropped.
    name = rule(0, 4, entity="LAST_NAME", validation="label_and_capitalized_token")
    for entity in ("RACIAL_ETHNIC_ORIGIN", "SECRET"):
        assert merge([name, model(0, 4, entity=entity)]) == [name, model(0, 4, entity=entity)]
    gender = rule(0, 4, entity="GENDER", validation="label_and_value_requires_linkage_review")
    assert merge([gender, model(0, 4, entity="GENDER_IDENTITY")]) == [
        gender, model(0, 4, entity="GENDER_IDENTITY")]
    # A custom data type has no policy traits to compare: nothing is dropped for it.
    custom = rule(17, 31, entity="CUSTOM_STAFF_ID", validation="dictionary_label_match")
    assert merge([custom, model(17, 31, entity="LICENSE_NUMBER")]) == [
        custom, model(17, 31, entity="LICENSE_NUMBER")]
    # Two model findings of different entities on one span both stay.
    pair = [model(0, 4, entity="PERSON"), model(0, 4, entity="ALIAS")]
    assert merge(pair) == pair


# gap T37
def test_a_scan_passes_its_selection_to_the_merge_step():
    text = "Driving licence: DL-2112-650649 ok"
    start = text.index("DL-")
    document = Document(filename="t.txt", extension=".txt", segments=[
        Segment(id="s1", text=text, method="test", anchor=Anchor(path="test"))])
    pipeline = Pipeline(model_detector=FakeModel((start, start + 14, "LICENSE_NUMBER")),
                        model_revision="test")

    def entities(scoped):
        return sorted(f.entity for f in scoped.scan_document(document))

    assert entities(pipeline) == ["DRIVERS_LICENSE"]
    assert entities(pipeline.with_selection({"LICENSE_NUMBER"})) == [
        "DRIVERS_LICENSE", "LICENSE_NUMBER"]  # the worker then keeps the selected one
    assert pipeline.selected is None  # the shared pipeline is not changed


# gap T24
def test_the_merge_version_forces_rescans_only_when_a_model_is_configured(monkeypatch):
    settings = Settings(provider="none")
    rules_only, with_model = Pipeline(), Pipeline(model_detector=FakeModel(), model_revision="r")
    before = jobs.scan_config_hash(rules_only, settings), jobs.scan_config_hash(with_model, settings)
    monkeypatch.setattr(jobs, "MERGE_VERSION", jobs.MERGE_VERSION + 1)
    after = jobs.scan_config_hash(rules_only, settings), jobs.scan_config_hash(with_model, settings)
    assert before[0] == after[0] and before[1] != after[1]
