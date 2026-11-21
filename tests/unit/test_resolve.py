"""Local resolution of review-band model findings (gap T25): context keywords, repetition,
the verifier slot and the uncertainty policy, in that order; what settled a finding is
its validation code. Fake models stand in."""

import pytest

from pii_app.detectors.detect import DEFAULT_GLINER_LABELS, GLINER_LABELS, GLiNER2Detector
from pii_app.detectors.model_labels import CONTEXT_KEYWORDS
from pii_app.jobs import jobs
from pii_app.pipeline import Pipeline
from pii_app.resolution.resolve import (
    BY_CONTEXT,
    BY_POLICY,
    BY_VERIFIER,
    NEGATIVE_PENALTY,
    POSITIVE_BOOST,
    REVIEW,
    context_adjustment,
)
from pii_app.schema import Anchor, Detection, Document, ScanError, Segment
from pii_app.settings import Settings

pytest.importorskip("torch")


def adjust(text, word, positive=(), negative=()):
    start = text.index(word)
    return context_adjustment(text, start, start + len(word), positive, negative)


# gap T25
def test_context_keywords_raise_or_lower_the_score():
    assert adjust("Passport number: K1234567", "K1234567", ("passport",)) == POSITIVE_BOOST
    assert adjust("K1234567 is the PASSPORT", "K1234567", ("passport",)) == POSITIVE_BOOST
    assert adjust("order K1234567", "K1234567", ("passport",), ("order",)) == -NEGATIVE_PENALTY
    both = adjust("passport order K1234567", "K1234567", ("passport",), ("order",))
    assert both == pytest.approx(POSITIVE_BOOST - NEGATIVE_PENALTY)
    assert adjust("please ship to 4 Elm Street", "4 Elm Street", ("ship to",)) == POSITIVE_BOOST
    # Whole words only; the span's own text is not context; no keywords, no change.
    assert adjust("accounting 12345", "12345", ("account",)) == 0.0
    assert adjust("bulletin 12345", "12345", ("tin",)) == 0.0
    assert adjust("see passport-K1 now", "passport-K1", ("passport",)) == 0.0
    assert adjust("Passport number: K1234567", "K1234567") == 0.0
    # More than ten words away.
    far = "passport " + "word " * 10 + "K1234567"
    assert adjust(far, "K1234567", ("passport",)) == 0.0
    assert adjust("passport " + "word " * 9 + "K1234567", "K1234567", ("passport",)) == POSITIVE_BOOST


# gap T25
def test_built_in_keywords_are_for_trained_labels_only():
    assert set(CONTEXT_KEYWORDS) <= set(GLINER_LABELS.values())
    for item in DEFAULT_GLINER_LABELS:
        expected = CONTEXT_KEYWORDS.get(item.entity, ((), ())) if item.trained else ((), ())
        assert (item.context_positive, item.context_negative) == expected


class FakeGliner:
    def __init__(self, *hits):
        self.hits = hits

    def extract_entities(self, text, labels, threshold, **kwargs):
        entities = {}
        for label, word, score in self.hits:
            if score >= threshold:
                start = text.index(word)
                entities.setdefault(label, []).append(
                    {"start": start, "end": start + len(word), "text": word, "confidence": score})
        return {"entities": entities}


def segment(text):
    return Segment(id="s1", text=text, method="test", anchor=Anchor(path="test"))


# gap T25
def test_the_detector_applies_context_to_review_band_scores_only():
    detector = GLiNER2Detector.__new__(GLiNER2Detector)
    detector.model = FakeGliner(
        ("person", "Asha Rao", 0.45),          # "name" nearby: 0.60 >= 0.55, accepted
        ("phone_number", "5550001111", 0.40),  # "order" nearby: 0.20 < 0.35, dropped
        ("person", "Omar Lee", 0.45),          # no keyword within ten words: stays for review
        ("phone_number", "5552223333", 0.90),  # above the threshold: context not applied
    )
    text = ("Name: Asha Rao. order 5550001111 shipped. " + "filler " * 12 + "Omar Lee "
            + "filler " * 12 + "ticket 5552223333")
    found = {(text[d.start:d.end], d.validation, d.score) for d in detector.detect(segment(text))}
    assert found == {("Asha Rao", BY_CONTEXT, 0.45), ("Omar Lee", REVIEW, 0.45),
                     ("5552223333", "model_candidate", 0.90)}


class FakeModel:
    name = "fake-model/1"

    def __init__(self, *hits):
        self.hits = hits  # (word, entity, validation), every occurrence of the word

    def detect(self, seg):
        found = []
        for word, entity, validation in self.hits:
            start = seg.text.index(word)
            found.append(Detection(segment_id=seg.id, start=start, end=start + len(word),
                                   entity=entity, detector=self.name, score=0.4,
                                   validation=validation))
        return found


class FakeVerifier:
    name = "fake-verifier/1"

    def __init__(self, scores):
        self.scores, self.asked = scores, []

    def score(self, text, start, end, entity):
        self.asked.append(text[start:end])
        return self.scores[text[start:end]]


def scan(text, hits, verifier=None):
    document = Document(filename="t.txt", extension=".txt", segments=[segment(text)])
    pipeline = Pipeline(model_detector=FakeModel(*hits), model_revision="test", verifier=verifier)
    return {(text[f.start:f.end], f.entity): f.validation
            for f in pipeline.scan_document(document) if f.detector == FakeModel.name}


# gap T25
def test_repetition_then_policy_settle_what_context_left():
    text = "Asha Rao wrote. Later ASHA  RAO called. Omar Lee too. Ref K1234567."
    found = scan(text, [("Asha Rao", "PERSON", "model_candidate"),
                        ("ASHA  RAO", "PERSON", REVIEW),      # same normalized value, accepted
                        ("Omar Lee", "PERSON", REVIEW),       # CONFIDENTIAL: stays for review
                        ("K1234567", "PASSPORT", REVIEW)])    # RESTRICTED: accepted by policy
    assert found == {("Asha Rao", "PERSON"): "model_candidate",
                     ("ASHA  RAO", "PERSON"): BY_CONTEXT,
                     ("Omar Lee", "PERSON"): REVIEW,
                     ("K1234567", "PASSPORT"): BY_POLICY}


# gap T25
def test_a_value_that_is_itself_only_for_review_does_not_accept_its_repeats():
    text = "Omar Lee here and Omar  Lee there"
    found = scan(text, [("Omar Lee", "PERSON", REVIEW), ("Omar  Lee", "PERSON", REVIEW)])
    assert set(found.values()) == {REVIEW}


# gap T25
def test_the_verifier_accepts_rejects_or_leaves_it_to_the_policy():
    text = "Asha Rao. Asha  Rao. Omar Lee, Lena Moss, Tom Bell and K1234567."
    hits = [("Asha Rao", "PERSON", "model_candidate"), ("Asha  Rao", "PERSON", REVIEW),
            ("Omar Lee", "PERSON", REVIEW), ("Lena Moss", "PERSON", REVIEW),
            ("Tom Bell", "PERSON", REVIEW), ("K1234567", "PASSPORT", REVIEW)]
    verifier = FakeVerifier({"Omar Lee": 0.70, "Lena Moss": 0.30, "Tom Bell": 0.5, "K1234567": 0.5})
    found = scan(text, hits, verifier)

    assert found == {("Asha Rao", "PERSON"): "model_candidate",
                     ("Asha  Rao", "PERSON"): BY_CONTEXT,     # settled before the verifier
                     ("Omar Lee", "PERSON"): BY_VERIFIER,
                     ("Tom Bell", "PERSON"): REVIEW,          # unsure, CONFIDENTIAL
                     ("K1234567", "PASSPORT"): BY_POLICY}     # unsure, RESTRICTED
    assert ("Lena Moss", "PERSON") not in found               # rejected: dropped
    assert sorted(verifier.asked) == ["K1234567", "Lena Moss", "Omar Lee", "Tom Bell"]

    with pytest.raises(ScanError, match="verifier_output_contract_changed"):
        scan("Omar Lee", [("Omar Lee", "PERSON", REVIEW)], FakeVerifier({"Omar Lee": 1.5}))


# gap T25
def test_resolution_is_part_of_the_scan_configuration_with_a_model(monkeypatch):
    settings = Settings(provider="none")
    rules_only = Pipeline()
    with_model = Pipeline(model_detector=FakeModel(), model_revision="r")
    verified = Pipeline(model_detector=FakeModel(), model_revision="r",
                        verifier=FakeVerifier({}))
    base = [jobs.scan_config_hash(p, settings) for p in (rules_only, with_model, verified)]
    assert base[1] != base[2]  # a verifier changes what is found
    monkeypatch.setattr(jobs, "RESOLUTION_VERSION", jobs.RESOLUTION_VERSION + 1)
    bumped = [jobs.scan_config_hash(p, settings) for p in (rules_only, with_model, verified)]
    assert bumped[0] == base[0] and bumped[1] != base[1] and bumped[2] != base[2]


# web W35: a number-type span without a digit is not settled by any step (a card is
# RESTRICTED, so the policy would otherwise accept it)
def test_a_span_without_digits_is_left_for_a_person():
    from pii_app.resolution.resolve import NO_DIGITS

    text = "Services: Debit card."
    found = scan(text, [("Debit card", "PAYMENT_CARD", NO_DIGITS)])
    assert found == {("Debit card", "PAYMENT_CARD"): NO_DIGITS}
