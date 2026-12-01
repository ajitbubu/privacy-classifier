"""Malaysia's MyKad and the Thai national ID (gap T89), with Malay and Thai labels. Every value is
built here to pass (or fail) its check; none is real."""

import pytest

from pii_app.detectors import identifiers
from pii_app.detectors.detect import RuleDetector
from pii_app.policy import policy
from pii_app.schema import Anchor, Segment


def seg(text: str) -> Segment:
    return Segment(id="s1", text=text, method="test", anchor=Anchor(path="test"))


def found(text: str) -> list[str]:
    return [d.entity for d in RuleDetector().detect(seg(text))]


def th_complete(stem12: str) -> str:
    d = [int(c) for c in stem12]
    return stem12 + str((11 - sum(x * (13 - i) for i, x in enumerate(d)) % 11) % 10)


MYKAD = "850315-14-5678"  # 15 March 1985, place-of-birth code 14
TH = th_complete("123456789012")
TH_DASHED = f"{TH[0]}-{TH[1:5]}-{TH[5:10]}-{TH[10:12]}-{TH[12]}"


def test_sample_values_pass_their_checks():
    assert identifiers.mykad_valid(MYKAD) and identifiers.mykad_valid(MYKAD.replace("-", ""))
    assert identifiers.th_id_valid(TH) and identifiers.th_id_valid(TH_DASHED)


# gap T89
@pytest.mark.parametrize("text,entity", [
    (f"IC No: {MYKAD}", "MY_NRIC"),
    (f"Nombor kad pengenalan {MYKAD.replace('-', '')}", "MY_NRIC"),
    (f"MyKad: {MYKAD}", "MY_NRIC"),
    (f"Thai ID {TH_DASHED}", "TH_NATIONAL_ID"),
    (f"ref {TH_DASHED} attached", "TH_NATIONAL_ID"),  # dashed: standalone
    (f"เลขประจำตัวประชาชน {TH}", "TH_NATIONAL_ID"),
    (f"เลขประจำตัวประชาชน{TH}", "TH_NATIONAL_ID"),  # Review Focus 1: no space
    (f"บัตรประจำตัวประชาชน: {TH}", "TH_NATIONAL_ID"),
    ("Pasport: A12345678", "PASSPORT"),
    ("หนังสือเดินทาง AA1234567", "PASSPORT"),
])
def test_my_th_identifiers(text, entity):
    assert entity in found(text)


# gap T89
def test_unlabelled_plain_numbers_are_not_reported():
    assert not set(found(f"order {MYKAD.replace('-', '')} and {TH}")) & {"MY_NRIC", "TH_NATIONAL_ID"}


# gap T89
def test_a_thai_id_is_not_also_a_generic_government_id():
    entities = found(f"Thai national ID {TH}")
    assert entities.count("TH_NATIONAL_ID") == 1 and "GOVERNMENT_ID" not in entities


# gap T89: Review Focus 2
def test_the_label_decides_between_12_digit_ids():
    entities = set(found(f"MyKad {MYKAD.replace('-', '')}"))
    assert "MY_NRIC" in entities and not entities & {"IN_AADHAAR", "JP_MY_NUMBER"}


# gap T89: Review Focus 5
@pytest.mark.parametrize("value", ["000000-00-0000", "851332-14-5678", "850315-00-5678",
                                   "850230-14-5678"])
def test_impossible_mykad_values_are_not_valid(value):
    assert not identifiers.mykad_valid(value)


# gap T89: Review Focus 5
def test_impossible_thai_values_are_not_valid():
    assert not identifiers.th_id_valid("1-1111-11111-11-1")
    assert not identifiers.th_id_valid(TH[:-1] + str((int(TH[-1]) + 1) % 10))
    assert not identifiers.th_id_valid("0" + TH[1:])  # first digit 1-8


# gap T89
def test_both_are_government_identifiers():
    for entity in ("MY_NRIC", "TH_NATIONAL_ID"):
        assert policy.ENTITY_TRAITS[entity] == {"personal", "gov_id"}


# gap T89 (final review): a generic label is not evidence that a number is Thai
def test_a_generic_national_id_label_is_not_thai_evidence():
    invalid = TH[:-1] + str((int(TH[-1]) + 1) % 10)
    for value in (invalid, TH):
        entities = found(f"National ID: {value}")
        assert "TH_NATIONAL_ID" not in entities and "GOVERNMENT_ID" in entities
    assert "TH_NATIONAL_ID" not in found(f"Citizen ID {TH}")


# gap T89 (final review): MyKad has no check digit, so its "IC" label is case-sensitive
def test_a_lowercase_ic_is_not_a_mykad_label():
    assert "MY_NRIC" not in found(f"the ic {MYKAD}")
    assert "MY_NRIC" in found(f"IC {MYKAD}")
