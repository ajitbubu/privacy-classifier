"""The external adjudicator interface (gap T49; engine plan R-DET-10, acceptance C4: a plug-in
interface with a mocked test only). Off by default, no implementation ships, and an
adjudicator is wired only for an allowlisted endpoint. Fakes stand in; nothing is called."""

import pytest

from pii_app.jobs import jobs
from pii_app.pipeline import Pipeline
from pii_app.providers import allow_adjudicator, build_adjudicator
from pii_app.resolution.resolve import (
    BY_ADJUDICATOR,
    BY_CONTEXT,
    BY_POLICY,
    BY_VERIFIER,
    CONTEXT_CHARS,
    REVIEW,
)
from pii_app.schema import Anchor, Detection, Document, ScanError, Segment, resolved_by
from pii_app.settings import Settings, load_settings


class FakeModel:
    name = "fake-model/1"

    def __init__(self, *hits):
        self.hits = hits  # (word, entity, validation)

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
        self.scores = scores

    def score(self, text, start, end, entity):
        return self.scores[text[start:end]]


class FakeAdjudicator:
    endpoint = "https://adjudicator.internal/v1"

    def __init__(self, scores):
        self.scores, self.asked = scores, []

    def adjudicate(self, window, start, end, entity):
        self.asked.append((window, start, end, entity))
        return self.scores[window[start:end]]


def scan(text, hits, verifier=None, adjudicator=None):
    segment = Segment(id="s1", text=text, method="test", anchor=Anchor(path="test"))
    document = Document(filename="t.txt", extension=".txt", segments=[segment])
    pipeline = Pipeline(model_detector=FakeModel(*hits), model_revision="test",
                        verifier=verifier, adjudicator=adjudicator)
    return {(text[f.start:f.end], f.entity): f.validation
            for f in pipeline.scan_document(document) if f.detector == FakeModel.name}


# gap T49
def test_the_adjudicator_accepts_rejects_or_leaves_it_to_the_policy():
    text = "Asha Rao. Asha  Rao. Omar Lee, Lena Moss, Tom Bell and K1234567."
    hits = [("Asha Rao", "PERSON", "model_candidate"), ("Asha  Rao", "PERSON", REVIEW),
            ("Omar Lee", "PERSON", REVIEW), ("Lena Moss", "PERSON", REVIEW),
            ("Tom Bell", "PERSON", REVIEW), ("K1234567", "PASSPORT", REVIEW)]
    adjudicator = FakeAdjudicator({"Omar Lee": 0.9, "Lena Moss": 0.1, "Tom Bell": 0.5,
                                   "K1234567": 0.5})
    found = scan(text, hits, adjudicator=adjudicator)

    assert found == {("Asha Rao", "PERSON"): "model_candidate",
                     ("Asha  Rao", "PERSON"): BY_CONTEXT,     # settled before: not asked
                     ("Omar Lee", "PERSON"): BY_ADJUDICATOR,
                     ("Tom Bell", "PERSON"): REVIEW,          # unsure, CONFIDENTIAL
                     ("K1234567", "PASSPORT"): BY_POLICY}     # unsure, RESTRICTED
    assert ("Lena Moss", "PERSON") not in found               # rejected: dropped
    assert sorted(a[0][a[1]:a[2]] for a in adjudicator.asked) == [
        "K1234567", "Lena Moss", "Omar Lee", "Tom Bell"]
    assert resolved_by(BY_ADJUDICATOR) == "adjudicator"       # engine plan R-DET-11


# gap T49: step 3b runs after the verifier, on what the verifier left unsure.
def test_the_adjudicator_sees_only_what_the_verifier_left_for_review():
    text = "Omar Lee, Lena Moss and Tom Bell."
    hits = [("Omar Lee", "PERSON", REVIEW), ("Lena Moss", "PERSON", REVIEW),
            ("Tom Bell", "PERSON", REVIEW)]
    verifier = FakeVerifier({"Omar Lee": 0.9, "Lena Moss": 0.1, "Tom Bell": 0.5})
    adjudicator = FakeAdjudicator({"Tom Bell": 0.9})
    found = scan(text, hits, verifier, adjudicator)

    assert found == {("Omar Lee", "PERSON"): BY_VERIFIER,
                     ("Tom Bell", "PERSON"): BY_ADJUDICATOR}
    assert [a[0][a[1]:a[2]] for a in adjudicator.asked] == ["Tom Bell"]


# gap T49: what an adjudicator (possibly remote) is given is bounded, not the segment.
def test_the_adjudicator_is_given_a_bounded_window_with_its_own_offsets():
    filler = "x" * (3 * CONTEXT_CHARS)
    text = f"{filler} Omar Lee {filler}"
    adjudicator = FakeAdjudicator({"Omar Lee": 0.9})
    scan(text, [("Omar Lee", "PERSON", REVIEW)], adjudicator=adjudicator)

    ((window, start, end, entity),) = adjudicator.asked
    assert (window[start:end], entity) == ("Omar Lee", "PERSON")
    assert len(window) == 2 * CONTEXT_CHARS + len("Omar Lee") < len(text)
    # At the start of a segment the window is cut there, and the offsets are still right.
    adjudicator = FakeAdjudicator({"Omar Lee": 0.9})
    scan("Omar Lee " + filler, [("Omar Lee", "PERSON", REVIEW)], adjudicator=adjudicator)
    ((window, start, end, _),) = adjudicator.asked
    assert (start, window[start:end]) == (0, "Omar Lee")


# gap T49: a broken adjudicator fails the scan; it never becomes "review" or "dropped".
@pytest.mark.parametrize("answer", [1.5, -0.1, True, "0.9", None])
def test_an_answer_outside_the_contract_fails_explicitly(answer):
    with pytest.raises(ScanError, match="adjudicator_output_contract_changed"):
        scan("Omar Lee", [("Omar Lee", "PERSON", REVIEW)],
             adjudicator=FakeAdjudicator({"Omar Lee": answer}))


def test_an_adjudicator_that_fails_is_not_swallowed():
    class Down(FakeAdjudicator):
        def adjudicate(self, window, start, end, entity):
            raise ScanError("adjudicator_unavailable")

    with pytest.raises(ScanError, match="adjudicator_unavailable"):
        scan("Omar Lee", [("Omar Lee", "PERSON", REVIEW)], adjudicator=Down({}))


# gap T49: an adjudicator changes what is found, so it is part of the scan configuration;
# absent (the default), existing hashes are unchanged.
def test_an_adjudicator_is_part_of_the_scan_configuration():
    settings = Settings(provider="none")
    base = Pipeline(model_detector=FakeModel(), model_revision="r")
    judged = Pipeline(model_detector=FakeModel(), model_revision="r",
                      adjudicator=FakeAdjudicator({}))
    assert jobs.scan_config_hash(base, settings) != jobs.scan_config_hash(judged, settings)
    assert (jobs.scan_config_hash(Pipeline(model_detector=FakeModel(), model_revision="r",
                                           adjudicator=None), settings)
            == jobs.scan_config_hash(base, settings))


def _settings(monkeypatch, **env):
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    for name in ("PII_EXTERNAL_ADJUDICATOR", "PII_EXTERNAL_ADJUDICATOR_ALLOWLIST"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return load_settings()


# gap T49: off unless asked, and on only with an allowlist.
def test_the_setting_is_off_by_default_and_needs_an_allowlist(monkeypatch):
    default = _settings(monkeypatch)
    assert (default.external_adjudicator, default.external_adjudicator_allowlist) == (False, ())
    assert build_adjudicator(default) is None  # nothing is built, nothing leaves the process

    with pytest.raises(ValueError, match="PII_EXTERNAL_ADJUDICATOR_ALLOWLIST"):
        _settings(monkeypatch, PII_EXTERNAL_ADJUDICATOR="on")
    with pytest.raises(ValueError, match="on or off"):
        _settings(monkeypatch, PII_EXTERNAL_ADJUDICATOR="yes")

    on = _settings(monkeypatch, PII_EXTERNAL_ADJUDICATOR="on",
                   PII_EXTERNAL_ADJUDICATOR_ALLOWLIST="https://a.internal/v1, https://b.internal/v1")
    assert on.external_adjudicator_allowlist == ("https://a.internal/v1", "https://b.internal/v1")


# gap T49: this build ships no adjudicator, so turning it on is refused, not ignored.
def test_turning_it_on_is_refused_because_none_ships(monkeypatch):
    on = _settings(monkeypatch, PII_EXTERNAL_ADJUDICATOR="on",
                   PII_EXTERNAL_ADJUDICATOR_ALLOWLIST="https://adjudicator.internal/v1")
    with pytest.raises(ScanError, match="external_adjudicator_not_implemented"):
        build_adjudicator(on)


# gap T49: a plugged-in adjudicator is wired only with the setting on and its endpoint listed,
# matched exactly.
def test_an_adjudicator_is_wired_only_for_an_allowlisted_endpoint():
    adjudicator = FakeAdjudicator({})
    listed = Settings(provider="none", external_adjudicator=True,
                      external_adjudicator_allowlist=(FakeAdjudicator.endpoint,))
    assert allow_adjudicator(adjudicator, listed) is adjudicator

    with pytest.raises(ScanError, match="external_adjudicator_off"):
        allow_adjudicator(adjudicator, Settings(
            provider="none", external_adjudicator_allowlist=(FakeAdjudicator.endpoint,)))
    for allowlist in ((), ("https://other.internal/v1",), ("https://adjudicator.internal",),
                      (FakeAdjudicator.endpoint + "/",)):
        with pytest.raises(ScanError, match="adjudicator_endpoint_not_allowlisted"):
            allow_adjudicator(adjudicator, Settings(provider="none", external_adjudicator=True,
                                                    external_adjudicator_allowlist=allowlist))
