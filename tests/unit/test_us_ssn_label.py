"""The US SSN rule needs a label (gap T67, user decision 2026-11-29): the shape NNN-NN-NNNN alone
is also an order or reference number's, and was every benign false positive of the rules. With
"SSN", "social security" or a field or column so named just before it, it is still reported,
with the structure check as before. Invented values."""

import pytest

from pii_app.detectors.detect import RuleDetector
from pii_app.schema import Anchor, Segment


def ssns(text: str) -> list[tuple[str, str]]:
    segment = Segment(id="s", text=text, method="t", anchor=Anchor(path=""))
    return [(text[d.start:d.end], d.validation) for d in RuleDetector().detect(segment)
            if d.entity == "US_SSN"]


@pytest.mark.parametrize("text", [
    "SSN: 123-45-6789", "Social Security Number 123-45-6789", "soc. sec. 123-45-6789",
    "SS# 123-45-6789", "ssn,123-45-6789",                      # a CSV header and its cell
    "customers/*/ssn: 123-45-6789", "social_security_no: 123-45-6789",  # a field's path
])
def test_a_labelled_ssn_is_reported(text):
    assert ssns(text) == [("123-45-6789", "structure_plausible_not_issuance_verified")]


@pytest.mark.parametrize("text", [
    "Order 123-45-6789 shipped.",                 # an order number of the same shape
    "lessons: 123-45-6789",                       # "ss" inside a word is not a label
    "SSN 111, order 123-45-6789",                 # a label does not reach across another number
    "Batch 123-45-6789",
])
def test_an_unlabelled_ssn_shape_is_not(text):
    assert ssns(text) == []


def test_the_structure_check_still_applies_to_a_labelled_value():
    assert ssns("SSN: 000-12-3456") == [("000-12-3456", "invalid_structure_review_possible_ocr")]
