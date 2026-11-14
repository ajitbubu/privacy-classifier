"""India identifier rules (Wave 1, T8). Synthetic values only."""

import pytest

from pii_app.detect import RuleDetector
from pii_app.identifiers import _GSTIN_CHARS, gstin_valid
from pii_app.normalize import normalize
from pii_app.policy import classify
from pii_app.schema import Anchor, Segment


def found(text):
    segment = Segment(id="s", text=text, method="t", anchor=Anchor(path=""))
    return [(d.entity, text[d.start:d.end], d.validation)
            for d in RuleDetector().detect(segment)]


def with_check(stem14: str) -> str:
    total = 0
    for index, char in enumerate(stem14):
        product = _GSTIN_CHARS.index(char) * (2 if index % 2 else 1)
        total += product // 36 + product % 36
    return stem14 + _GSTIN_CHARS[(36 - total % 36) % 36]


VALID_GSTIN = with_check("27AAPFU0939F1Z")


def test_gstin_checksum():
    assert gstin_valid(VALID_GSTIN)
    broken = VALID_GSTIN[:-1] + ("A" if VALID_GSTIN[-1] != "A" else "B")
    assert not gstin_valid(broken)
    assert not gstin_valid("99" + VALID_GSTIN[2:])  # recomputed check would differ
    assert not gstin_valid(with_check("40AAPFU0939F1Z"))  # no state 40


def test_gstin_detected_without_label_when_checksum_passes():
    assert ("IN_GSTIN", VALID_GSTIN, "checksum_pass_not_issuance_verified") in found(
        f"Supplier {VALID_GSTIN} invoiced."
    )


@pytest.mark.parametrize(
    "text,entity,value",
    [
        ("IFSC: HDFC0001234", "ROUTING_NUMBER", "HDFC0001234"),
        ("UPI: asha.rao@okhdfcbank", "IN_UPI_ID", "asha.rao@okhdfcbank"),
        ("UAN 100200300400", "IN_UAN", "100200300400"),
        ("ABHA number 12-3456-7890-1234", "IN_ABHA", "12-3456-7890-1234"),
        ("CKYC: 10020030040050", "IN_CKYC", "10020030040050"),
        ("Vehicle number MH12AB1234", "VEHICLE_ID", "MH12AB1234"),
        ("RC: KA 05 MN 4321", "VEHICLE_ID", "KA 05 MN 4321"),
        ("Ration card WB/12345/678", "IN_RATION_CARD", "WB/12345/678"),
    ],
)
def test_labelled_india_ids_are_detected(text, entity, value):
    assert (entity, value, "structure_and_label_only") in found(text)


@pytest.mark.parametrize(
    "text,entity",
    [
        ("Branch HDFC0001234 opened", "ROUTING_NUMBER"),
        ("Contact asha.rao@okhdfcbank", "IN_UPI_ID"),
        ("Order 100200300400 shipped", "IN_UAN"),
        ("Ref 12-3456-7890-1234", "IN_ABHA"),
        ("Batch 10020030040050", "IN_CKYC"),
        ("Model MH12AB1234 printer", "VEHICLE_ID"),
        ("Code WB/12345/678", "IN_RATION_CARD"),
    ],
)
def test_unlabelled_look_alikes_are_not_detected(text, entity):
    assert entity not in {e for e, _, _ in found(text)}


def test_email_is_not_mistaken_for_upi():
    entities = {e for e, _, _ in found("UPI or email: asha@example.com")}
    assert "IN_UPI_ID" not in entities and "EMAIL" in entities


def test_upi_label_does_not_reach_across_another_value():
    # label_before refuses a label separated from the value by digits.
    assert "IN_UPI_ID" not in {e for e, _, _ in found("UPI 4 accounts: x@ybl")}


def test_unknown_state_code_is_kept_for_review_not_trusted():
    # Labelled values that fail validation are reported for review (possible
    # OCR error), never as structure-validated.
    results = [r for r in found("Vehicle number ZZ12AB1234") if r[0] == "VEHICLE_ID"]
    assert results == [
        ("VEHICLE_ID", "ZZ12AB1234", "validation_failed_review_possible_placeholder_or_ocr")
    ]


def test_placeholder_numbers_with_labels_are_flagged_for_review_not_trusted():
    results = found("UAN 000000000000")
    assert results == [] or all(v != "structure_and_label_only" for _, _, v in results)


@pytest.mark.parametrize(
    "entity,a,b",
    [
        ("IN_ABHA", "12-3456-7890-1234", "12345678901234"),
        ("IN_UPI_ID", "Asha.Rao@OKHDFCBANK", "asha.rao@okhdfcbank"),
        ("IN_GSTIN", VALID_GSTIN.lower(), VALID_GSTIN),
        ("VEHICLE_ID", "KA 05 MN 4321", "KA05MN4321"),
    ],
)
def test_new_ids_normalize_spelling_variants(entity, a, b):
    assert normalize(entity, a) == normalize(entity, b)


def test_new_ids_map_to_dpdp_candidates():
    for entity in ("IN_UAN", "IN_ABHA", "IN_CKYC", "IN_RATION_CARD", "IN_GSTIN", "IN_UPI_ID"):
        _, mappings = classify(entity)
        assert any(m.framework == "DPDP_INDIA" for m in mappings), entity


def test_abha_is_not_labelled_health_data():
    _, mappings = classify("IN_ABHA")
    assert not any("health" in m.category for m in mappings)


def test_gstin_alone_is_not_restricted():
    label, _ = classify("IN_GSTIN")
    assert label != "RESTRICTED"
