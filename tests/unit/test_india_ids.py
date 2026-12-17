"""India identifier rules (Wave 1, gap T8). Synthetic values only."""

import pytest

from pii_app.audit.normalize import normalize
from pii_app.detectors.detect import RuleDetector
from pii_app.detectors.identifiers import _GSTIN_CHARS, gstin_valid
from pii_app.policy.policy import classify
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
        ("MMID: 9012345", "IN_MMID", "9012345"),  # gap T148
        ("Mobile Money Identifier 9012345", "IN_MMID", "9012345"),  # gap T148
        ("UPI: asha.rao@acmecorp", "IN_UPI_ID", "asha.rao@acmecorp"),  # gap T148: label kept
    ],
)
def test_labelled_india_ids_are_detected(text, entity, value):
    assert (entity, value, "structure_and_label_only") in found(text)


@pytest.mark.parametrize(
    "text,entity",
    [
        ("Branch HDFC0001234 opened", "ROUTING_NUMBER"),
        ("Contact asha.rao@acmecorp", "IN_UPI_ID"),  # gap T148: an unknown handle needs the label
        ("Contact 9012345 today", "IN_MMID"),  # gap T148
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
        ("IN_MMID", "901 2345", "9012345"),  # gap T148
        ("IN_GSTIN", VALID_GSTIN.lower(), VALID_GSTIN),
        ("VEHICLE_ID", "KA 05 MN 4321", "KA05MN4321"),
    ],
)
def test_new_ids_normalize_spelling_variants(entity, a, b):
    assert normalize(entity, a) == normalize(entity, b)


def test_new_ids_map_to_dpdp_candidates():
    for entity in ("IN_UAN", "IN_ABHA", "IN_CKYC", "IN_RATION_CARD", "IN_GSTIN", "IN_UPI_ID",
                   "IN_MMID"):  # gap T148
        _, mappings = classify(entity)
        assert any(m.framework == "DPDP_INDIA" for m in mappings), entity


def test_abha_is_not_labelled_health_data():
    _, mappings = classify("IN_ABHA")
    assert not any("health" in m.category for m in mappings)


def test_gstin_alone_is_not_restricted():
    label, _ = classify("IN_GSTIN")
    assert label != "RESTRICTED"



# --- UPI IDs with a known handle, and MMIDs (gap T148). Synthetic values only. ------------------

from pii_app.detectors.merge import has_evidence  # noqa: E402


@pytest.mark.parametrize("text, value", [
    ("Contact asha.rao@okhdfcbank", "asha.rao@okhdfcbank"),
    ("Pay ravi42@ybl for lunch", "ravi42@ybl"),
    ("Refund to k.mehta@PAYTM today", "k.mehta@PAYTM"),
    ("send to 9876543210@upi", "9876543210@upi"),
    ("(meera_s@oksbi)", "meera_s@oksbi"),
    ("asha-k@wahdfcbank, done", "asha-k@wahdfcbank"),
])
def test_a_known_upi_handle_is_reported_without_a_label(text, value):
    # gap T148: the user, 2026-12-17, "Known handle, no label"
    assert ("IN_UPI_ID", value, "standalone_structure_only") in found(text)


def test_an_unlabelled_known_handle_is_not_evidence():
    # gap T148: no label and no checksum, so the Strict level does not keep it
    assert not has_evidence("standalone_structure_only")
    assert has_evidence("structure_and_label_only")


def test_a_labelled_known_handle_is_reported_once_as_labelled():
    # gap T148: both IN_UPI_ID rules match the value; it is reported once, with its label
    assert [r for r in found("UPI: asha.rao@okhdfcbank") if r[0] == "IN_UPI_ID"] == [
        ("IN_UPI_ID", "asha.rao@okhdfcbank", "structure_and_label_only")]


@pytest.mark.parametrize("text", [
    "Write to asha@ybl.com",           # an email: a dot and a domain after the handle
    "Write to x@okaxis.in today",
    "Mail asha@paytm.co.in",
    "Handle x@ybl.",                    # a handle followed by a dot (sentence end or a domain)
    "Follow @ybl and @paytm",          # no name before the @
    "Contact asha.rao@ybl2",           # not the handle: a longer word
    "Contact asha.rao@yblx",
    "Contact asha.rao@ok",
    "Contact a@ybl",                    # a one-character name is not a VPA's shape
    "Image repo@sha256 pinned",
])
def test_known_handle_look_alikes_are_not_upi_ids(text):
    assert "IN_UPI_ID" not in {e for e, _, _ in found(text)}


def test_an_email_with_a_known_handle_word_is_an_email():
    results = found("Contact: asha@ybl.com")
    assert [e for e, _, _ in results] == ["EMAIL"]


@pytest.mark.parametrize("text", [
    "Order 9012345 shipped",                 # an unlabelled 7-digit number
    "Call 98765 43210 or 9012345",           # a phone and a bare 7 digits
    "MMID for 2 accounts: 9012345",          # the label does not reach across another digit
    "MMID: 90123456",                        # 8 digits
    "MMID: 901234",                          # 6 digits
    "MMID: 9012345-1",                       # part of a longer code
    "MMIDX 9012345",                         # not the label word
])
def test_mmid_look_alikes_are_not_reported(text):
    assert "IN_MMID" not in {e for e, _, _ in found(text)}


def test_a_placeholder_mmid_is_for_review_not_trusted():
    assert [r for r in found("MMID: 0000000") if r[0] == "IN_MMID"] == [
        ("IN_MMID", "0000000", "validation_failed_review_possible_placeholder_or_ocr")]


def test_mmid_and_its_mobile_number_are_both_found():
    results = found("MMID 9012345, mobile +91 98765 43210")
    assert ("IN_MMID", "9012345", "structure_and_label_only") in results
    assert "PHONE" in {e for e, _, _ in results}


def test_mmid_maps_like_a_upi_id():
    assert classify("IN_MMID") == classify("IN_UPI_ID")
    _, mappings = classify("IN_MMID")
    assert not any(m.category.startswith("Art. 9") for m in mappings)

# --- Hindi (Devanagari) labels (TODOS.md E6). Synthetic values only. -----------------

from pii_app.detectors.identifiers import ID_RULES, aadhaar_valid, label_before  # noqa: E402


def valid_aadhaar(stem11: str = "23456789012") -> str:
    number = next(stem11 + str(d) for d in range(10) if aadhaar_valid(stem11 + str(d)))
    return f"{number[:4]} {number[4:8]} {number[8:]}"


AADHAAR = valid_aadhaar()


@pytest.mark.parametrize("text, entity, value", [
    (f"आधार संख्या: {AADHAAR}", "IN_AADHAAR", AADHAAR),
    (f"आधार नंबर {AADHAAR}", "IN_AADHAAR", AADHAAR),
    ("पैन: ABCPK1234L", "IN_PAN", "ABCPK1234L"),
    ("स्थायी लेखा संख्या ABCPK1234L", "IN_PAN", "ABCPK1234L"),
    ("मतदाता पहचान पत्र ABC1234567", "IN_VOTER_ID", "ABC1234567"),
    ("भारत निर्वाचन आयोग पहचान पत्र ABC1234567", "IN_VOTER_ID", "ABC1234567"),
    ("ड्राइविंग लाइसेंस MH12 20110012345", "DRIVERS_LICENSE", "MH12 20110012345"),
    ("ड्राइविंग लाइसेन्स MH12 20110012345", "DRIVERS_LICENSE", "MH12 20110012345"),
    ("चालक अनुज्ञप्ति MH12 20110012345", "DRIVERS_LICENSE", "MH12 20110012345"),
    ("वाहन पंजीकरण MH 12 AB 1234", "VEHICLE_ID", "MH 12 AB 1234"),
    ("वाहन संख्या MH 12 AB 1234", "VEHICLE_ID", "MH 12 AB 1234"),
    ("राशन कार्ड MH/2020/123456", "IN_RATION_CARD", "MH/2020/123456"),
    ("आईएफएससी: HDFC0001234", "ROUTING_NUMBER", "HDFC0001234"),
    ("यूपीआई आईडी asha.k@okaxis", "IN_UPI_ID", "asha.k@okaxis"),
    ("स्वास्थ्य खाता 12-3456-7890-1234", "IN_ABHA", "12-3456-7890-1234"),
])
def test_hindi_labels_find_the_same_ids_as_english_ones(text, entity, value):
    assert (entity, value) in [(e, v) for e, v, _validation in found(text)]


def test_a_hindi_label_gives_the_same_validation_as_its_english_label():
    for hindi, english in ((f"आधार {AADHAAR}", f"Aadhaar {AADHAAR}"),
                           ("पैन ABCPK1234L", "PAN ABCPK1234L")):
        assert [(e, v, validation) for e, v, validation in found(hindi)] == found(english)


@pytest.mark.parametrize("text, entity", [
    (f"आधारभूत संख्या {AADHAAR}", "IN_AADHAAR"),        # "आधार" inside a longer word
    (f"निराधार {AADHAAR}", "IN_AADHAAR"),               # ... or at its end
    ("पैनल ABCPK1234L", "IN_PAN"),                      # "पैन" inside "पैनल" (panel)
    ("आभा 12-3456-7890-1234", "IN_ABHA"),               # a given name, deliberately not a label
    ("मतदाताओं ABC1234567", "IN_VOTER_ID"),             # an inflected form is another word here
    (f"संख्या {AADHAAR}", "IN_AADHAAR"),                # "number" alone names nothing
])
def test_hindi_text_that_is_not_the_label_does_not_count(text, entity):
    assert entity not in [e for e, _v, _validation in found(text)]


def test_a_hindi_label_does_not_reach_across_another_value():
    text = f"आधार {AADHAAR}, फोन 9876 5432 1098"
    assert [v for e, v, _validation in found(text) if e == "IN_AADHAAR"] == [AADHAAR]


def test_a_word_ending_in_a_vowel_sign_is_matched_without_a_word_boundary():
    """Why _hi uses script lookarounds: there is no \\b after मतदाता."""
    import re

    rule = next(rule for rule in ID_RULES if rule.entity == "IN_VOTER_ID")
    assert re.search(r"\bमतदाता\b", "मतदाता ABC1234567") is None  # the naive pattern misses it
    assert label_before("मतदाता ABC1234567", 7, rule.label)


def test_aadhaar_in_devanagari_digits_is_found_with_a_hindi_label():
    devanagari = AADHAAR.translate(str.maketrans("0123456789", "०१२३४५६७८९"))
    assert ("IN_AADHAAR", devanagari) in [(e, v) for e, v, _validation in found(f"आधार {devanagari}")]
