"""Canada (gap T87): SIN in French, provincial health card numbers, provincial licence formats and
French labels. Every value is built here to pass (or fail) its check; none is real."""

import pytest

from pii_app.detectors import identifiers
from pii_app.detectors.detect import RuleDetector
from pii_app.policy import policy
from pii_app.schema import Anchor, Segment


def seg(text: str) -> Segment:
    return Segment(id="s1", text=text, method="test", anchor=Anchor(path="test"))


def found(text: str) -> set[str]:
    return {d.entity for d in RuleDetector().detect(seg(text))}


def luhn_complete(stem: str) -> str:
    for check in "0123456789":
        if identifiers.luhn_digits([int(c) for c in stem + check]):
            return stem + check
    raise AssertionError(stem)


def bc_phn(stem8: str) -> str:
    """'9' + 8 digits + the mod 11 check digit (weights 2,4,8,5,10,9,7,3 on digits 2-9)."""
    digits = [int(c) for c in "9" + stem8]
    total = sum(w * d for w, d in zip([2, 4, 8, 5, 10, 9, 7, 3], digits[1:9], strict=True))
    check = 11 - total % 11
    assert check < 10, stem8
    return "9" + stem8 + str(check)


SIN = "046 454 286"  # the SIN example Service Canada publishes; passes Luhn
OHIP = luhn_complete("128654436")
PHN = bc_phn("12345679")


def test_sample_values_pass_their_checks():
    assert identifiers.ca_sin_valid(SIN)
    assert identifiers.ohip_valid(OHIP) and identifiers.bc_phn_valid(PHN)
    assert identifiers.ramq_valid("TREM 8503 1512") and identifiers.ramq_valid("TREM 8553 1512")


# gap T87
@pytest.mark.parametrize("text,entity", [
    (f"NAS : {SIN}", "CA_SIN"),
    (f"Numéro d’assurance sociale {SIN.replace(' ', '-')}", "CA_SIN"),
    (f"numero d'assurance sociale: {SIN.replace(' ', '')}", "CA_SIN"),
    (f"N° d’assurance sociale {SIN}", "CA_SIN"),  # Review Focus 3
    (f"OHIP {OHIP[:4]} {OHIP[4:7]} {OHIP[7:]} AB", "CA_HEALTH_CARD"),
    (f"Carte santé : {OHIP}", "CA_HEALTH_CARD"),
    ("RAMQ TREM 8503 1512", "CA_HEALTH_CARD"),
    ("Carte d'assurance maladie : TREM85031512", "CA_HEALTH_CARD"),
    (f"PHN {PHN[:4]} {PHN[4:7]} {PHN[7:]}", "CA_HEALTH_CARD"),
    ("AHCIP 12345-6789", "CA_HEALTH_CARD"),
    ("Permis de conduire : A1234-56789-01234", "DRIVERS_LICENSE"),
    ("Driver's licence: B1234567", "DRIVERS_LICENSE"),
    ("Passeport : AB123456", "PASSPORT"),
    ("passeport n° AB1234567", "PASSPORT"),  # final review: French "n°"
    ("permis de conduire n° A1234-56789-01234", "DRIVERS_LICENSE"),
    ("Numéro de passeport : AB1234567", "PASSPORT"),
    ("Compte bancaire : 004-12345-6789012", "BANK_ACCOUNT"),
])
def test_canadian_identifiers(text, entity):
    assert entity in found(text)


# gap T87
def test_ramq_month_and_day_must_be_possible():
    assert not identifiers.ramq_valid("TREM 8513 1512")  # month 13
    assert not identifiers.ramq_valid("TREM 8503 3212")  # day 32
    assert not identifiers.bc_phn_valid("8" + PHN[1:])  # must start with 9
    assert not identifiers.bc_phn_valid(PHN[:-1] + str((int(PHN[-1]) + 1) % 10))


# gap T87
def test_canadian_licence_formats():
    assert identifiers.ca_dl_provinces("A1234-56789-01234") == ["ON"]
    assert "QC" in identifiers.ca_dl_provinces("B123456789012")
    assert identifiers.ca_dl_provinces("12") == []


# gap T87: a health card number is a government identifier, never health data
def test_a_health_card_number_is_not_health_data():
    traits = policy.ENTITY_TRAITS["CA_HEALTH_CARD"]
    assert "gov_id" in traits and not any(t.startswith("special_") for t in traits)


# gap T87: Review Focus 2
def test_the_label_decides_between_countries():
    assert found(f"SIN {SIN}") == {"CA_SIN"}  # not a routing number, not a TFN


# gap T87: Review Focus 5
def test_placeholders_go_to_review_or_nowhere():
    labelled = [d for d in RuleDetector().detect(seg("OHIP 0000 000 000"))
                if d.entity == "CA_HEALTH_CARD"]
    assert {d.validation for d in labelled} <= {
        "validation_failed_review_possible_placeholder_or_ocr"}
    assert "CA_HEALTH_CARD" not in found(f"ref {OHIP}")
    # final review: RAMQ has no check digit, so placeholders must fail its structure check
    for value in ("AAAA 1111 1111", "XXXX 1111 1111", "TREM 1111 1111"):
        assert not identifiers.ramq_valid(value), value


# gap T87 (final review): the span ends at the card, and the version code is not part of its
# identity, so one card fingerprints one way
def test_the_ohip_span_stops_at_the_number_and_fingerprints_once():
    from pii_app.audit.normalize import normalize

    def spans(text):
        return [text[d.start:d.end] for d in RuleDetector().detect(seg(text))
                if d.entity == "CA_HEALTH_CARD"]
    assert spans(f"OHIP {OHIP} OK, thanks") == [OHIP]
    versioned = f"{OHIP[:4]}-{OHIP[4:7]}-{OHIP[7:]}-AB"
    assert spans(f"OHIP {versioned}") == [versioned]
    assert normalize("CA_HEALTH_CARD", versioned) == normalize("CA_HEALTH_CARD", OHIP) == OHIP
    assert normalize("CA_HEALTH_CARD", "TREM 8503 1512") == "TREM85031512"


# gap T87 (final review): a generic label with no check is not evidence of an Alberta number
def test_a_generic_health_care_label_is_not_an_alberta_number():
    assert "CA_HEALTH_CARD" not in found("health care number 123456789")
